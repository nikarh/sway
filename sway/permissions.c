#define _GNU_SOURCE // SO_PEERSEC, SO_PEERPIDFD
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>
#include <wayland-server-core.h>
#include "sway/permissions.h"
#include "sway/config.h"
#include "sway/layers.h"
#include "sway/output.h"
#include "sway/swaynag.h"
#include "sway/tree/root.h"
#include "sway/tree/view.h"
#include "list.h"
#include "log.h"
#include "stringop.h"

#define PERMISSIONS_PATH SYSCONFDIR "/sway/permissions"
#define PERMISSIONS_MAX_SIZE (64 * 1024)

struct permissions {
	list_t *hidden_windows; // char *, app_id or X11 class
	list_t *hidden_layers; // char *, namespaces of layer surfaces
	list_t *lockers; // char *, AppArmor profiles. Anyone may lock if it's empty
	bool hide_all; // there are rules, but they can't be read
};

static struct permissions *permissions = NULL;

static struct permissions *permissions_create(void) {
	struct permissions *rules = calloc(1, sizeof(*rules));
	if (rules == NULL) {
		sway_abort("Unable to allocate the permissions");
	}
	rules->hidden_windows = create_list();
	rules->hidden_layers = create_list();
	rules->lockers = create_list();
	return rules;
}

static void permissions_destroy(struct permissions *rules) {
	if (rules == NULL) {
		return;
	}
	list_free_items_and_destroy(rules->hidden_windows);
	list_free_items_and_destroy(rules->hidden_layers);
	list_free_items_and_destroy(rules->lockers);
	free(rules);
}

enum token_type {
	TOKEN_END,
	TOKEN_WORD,
	TOKEN_OPEN,
	TOKEN_CLOSE,
	TOKEN_SEPARATOR, // the end of a line, or ;
	TOKEN_INVALID,
};

struct parser {
	const char *pos;
	int line;
	char word[1024];
};

static enum token_type next_token(struct parser *parser) {
	while (*parser->pos == ' ' || *parser->pos == '\t' || *parser->pos == '\r') {
		++parser->pos;
	}
	if (*parser->pos == '#') {
		parser->pos += strcspn(parser->pos, "\n");
	}

	char c = *parser->pos;
	switch (c) {
	case '\0':
		return TOKEN_END;
	case '{':
		++parser->pos;
		return TOKEN_OPEN;
	case '}':
		++parser->pos;
		return TOKEN_CLOSE;
	case '\n':
	case ';':
		++parser->pos;
		return TOKEN_SEPARATOR;
	}

	size_t length;
	if (c == '"') {
		++parser->pos;
		length = strcspn(parser->pos, "\"\n");
		if (parser->pos[length] != '"') {
			return TOKEN_INVALID;
		}
	} else {
		length = strcspn(parser->pos, " \t\r\n;{}\"#");
	}
	if (length == 0 || length >= sizeof(parser->word)) {
		return TOKEN_INVALID;
	}
	memcpy(parser->word, parser->pos, length);
	parser->word[length] = '\0';
	parser->pos += length + (c == '"');
	return TOKEN_WORD;
}

// Separators count for the line number once the next token is needed
static enum token_type next_word_or_brace(struct parser *parser) {
	enum token_type token;
	do {
		token = next_token(parser);
		if (token == TOKEN_SEPARATOR && parser->pos[-1] == '\n') {
			++parser->line;
		}
	} while (token == TOKEN_SEPARATOR);
	return token;
}

static void report(struct swaynag_instance *swaynag, int line, const char *error,
		const char *result) {
	char *where = line ? format_str(" line %d", line) : strdup("");
	const char *path = &PERMISSIONS_PATH[1]; // SYSCONFDIR starts with two slashes
	sway_log(SWAY_ERROR, "%s%s: %s. %s", path, where, error, result);
	swaynag_log(config->swaynag_command, swaynag, "%s%s: %s. %s\n",
		path, where, error, result);
	free(where);
}

static char *parse_block(struct parser *parser, struct permissions *rules) {
	bool window = strcmp(parser->word, "window") == 0;
	bool layer = strcmp(parser->word, "layer") == 0;
	if (!window && !layer && strcmp(parser->word, "profile") != 0) {
		return format_str("expected \"window\", \"layer\" or \"profile\", "
			"not \"%s\"", parser->word);
	}
	const char *kind = window ? "window" : layer ? "layer" : "profile";
	if (next_token(parser) != TOKEN_WORD) {
		return format_str("expected the %s", window ? "app_id of the window" :
			layer ? "namespace of the layer surface" :
			"name of the AppArmor profile");
	}
	char *name = strdup(parser->word);
	if (name == NULL) {
		return strdup("out of memory");
	}

	char *error = NULL;
	if (next_token(parser) != TOKEN_OPEN) {
		error = format_str("expected { after %s", name);
		goto out;
	}

	// Each kind has one rule so far
	const char *verb = window || layer ? "deny" : "allow";
	const char *what = window || layer ? "capture" : "lock";
	list_t *list = window ? rules->hidden_windows :
		layer ? rules->hidden_layers : rules->lockers;
	while (true) {
		enum token_type token = next_word_or_brace(parser);
		if (token == TOKEN_CLOSE) {
			break;
		}
		if (token != TOKEN_WORD) {
			error = format_str("expected } at the end of %s", name);
			goto out;
		}
		if (strcmp(parser->word, verb) != 0 || next_token(parser) != TOKEN_WORD ||
				strcmp(parser->word, what) != 0) {
			error = format_str("a %s can only have \"%s %s\"", kind, verb, what);
			goto out;
		}

		list_add(list, strdup(name));

		const char *before = parser->pos;
		token = next_token(parser);
		if (token != TOKEN_SEPARATOR && token != TOKEN_CLOSE) {
			error = strdup("expected one rule per line");
			goto out;
		}
		parser->pos = before;
	}

out:
	free(name);
	return error;
}

// Returns NULL if there's no such file
static char *read_permissions(char **error) {
	int fd = open(PERMISSIONS_PATH, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
	if (fd < 0) {
		if (errno != ENOENT) {
			*error = strdup(strerror(errno));
		}
		return NULL;
	}

	char *content = NULL;
	struct stat st;
	if (fstat(fd, &st) != 0) {
		*error = strdup(strerror(errno));
		goto out;
	}
	if (!S_ISREG(st.st_mode) || st.st_uid != 0 || (st.st_mode & (S_IWGRP | S_IWOTH))) {
		*error = strdup("only root may be able to change this file");
		goto out;
	}
	if (st.st_size > PERMISSIONS_MAX_SIZE) {
		*error = strdup("the file is too large");
		goto out;
	}

	content = calloc(1, st.st_size + 1);
	ssize_t length = 0;
	while (content && length < st.st_size) {
		ssize_t count = read(fd, content + length, st.st_size - length);
		if (count < 0 && errno == EINTR) {
			continue;
		}
		if (count <= 0) {
			break;
		}
		length += count;
	}
	if (content == NULL || length != st.st_size || strlen(content) != (size_t)length) {
		*error = strdup("the file can't be read as text");
		free(content);
		content = NULL;
	}

out:
	close(fd);
	return content;
}

static void update_view_iterator(struct sway_container *con, void *data) {
	if (con->view) {
		view_update_hidden(con->view);
	}
}

void permissions_load(struct swaynag_instance *swaynag) {
	struct permissions *rules = permissions_create();
	char *error = NULL;
	char *content = read_permissions(&error);
	struct parser parser = { .pos = content, .line = 1 };
	while (content && !error) {
		enum token_type token = next_word_or_brace(&parser);
		if (token == TOKEN_END) {
			break;
		}
		error = token == TOKEN_WORD ? parse_block(&parser, rules) :
			strdup("expected \"window\", \"layer\" or \"profile\"");
	}

	if (error != NULL) {
		report(swaynag, content ? parser.line : 0, error,
			permissions && !permissions->hide_all ?
			"The previous permissions stay in use" :
			"Until that is fixed, captures show no windows and no layer surfaces");
		free(error);
		permissions_destroy(rules);
		free(content);
		if (permissions) {
			return;
		}
		rules = permissions_create();
		rules->hide_all = true;
	} else {
		free(content);
	}

	permissions_destroy(permissions);
	permissions = rules;
	root_for_each_container(update_view_iterator, NULL);
	for (int i = 0; i < root->outputs->length; ++i) {
		struct sway_output *output = root->outputs->items[i];
		struct sway_layer_surface *layer;
		wl_list_for_each(layer, &output->layer_surfaces, link) {
			layer_update_hidden(layer);
		}
	}
}

void permissions_finish(void) {
	permissions_destroy(permissions);
	permissions = NULL;
}

bool permissions_hide_window(const char *app_id) {
	if (permissions == NULL) {
		return false;
	}
	for (int i = 0; app_id && i < permissions->hidden_windows->length; ++i) {
		if (strcmp(permissions->hidden_windows->items[i], app_id) == 0) {
			return true;
		}
	}
	return permissions->hide_all;
}

bool permissions_hide_layer(const char *namespace) {
	if (permissions == NULL) {
		return false;
	}
	for (int i = 0; namespace && i < permissions->hidden_layers->length; ++i) {
		if (strcmp(permissions->hidden_layers->items[i], namespace) == 0) {
			return true;
		}
	}
	return permissions->hide_all;
}

// What is known about a client since it connected
struct client_identity {
	char label[256]; // of AppArmor with its mode, empty without one
	bool same_mounts;
	struct wl_listener destroy;
};

static void handle_client_destroy(struct wl_listener *listener, void *data) {
	struct client_identity *identity = wl_container_of(listener, identity, destroy);
	wl_list_remove(&identity->destroy.link);
	free(identity);
}

// AppArmor goes by path. In a mount namespace of its own any program can put a
// file at the path of a trusted one, and gets its label. It can't come back from
// there, so the label only counts for a client that sees the same files as sway.
static bool has_same_mounts(int fd, pid_t pid) {
#ifdef __linux__
	int pidfd = -1;
	socklen_t length = sizeof(pidfd);
	if (getsockopt(fd, SOL_SOCKET, SO_PEERPIDFD, &pidfd, &length) != 0) {
		return false;
	}
	char path[64];
	snprintf(path, sizeof(path), "/proc/%d/ns/mnt", (int)pid);
	struct stat own, theirs;
	bool same = stat("/proc/self/ns/mnt", &own) == 0 && stat(path, &theirs) == 0 &&
		own.st_dev == theirs.st_dev && own.st_ino == theirs.st_ino;
	// Readable once it has exited. Then the pid may have been someone else's
	struct pollfd exited = { .fd = pidfd, .events = POLLIN };
	same = same && poll(&exited, 1, 0) == 0;
	close(pidfd);
	return same;
#else
	return false;
#endif
}

static void handle_client_created(struct wl_listener *listener, void *data) {
	struct wl_client *client = data;
	struct client_identity *identity = calloc(1, sizeof(*identity));
	if (identity == NULL) {
		return; // it may not lock then
	}
	// Both as of the moment it connected: the path of the process or its label now
	// prove nothing, it can connect and start a trusted program afterwards
	int fd = wl_client_get_fd(client);
#ifdef __linux__
	socklen_t length = sizeof(identity->label) - 1;
	if (getsockopt(fd, SOL_SOCKET, SO_PEERSEC, identity->label, &length) != 0) {
		identity->label[0] = '\0';
	}
#endif
	identity->label[strcspn(identity->label, "\n")] = '\0';

	pid_t pid;
	wl_client_get_credentials(client, &pid, NULL, NULL);
	identity->same_mounts = has_same_mounts(fd, pid);

	identity->destroy.notify = handle_client_destroy;
	wl_client_add_destroy_listener(client, &identity->destroy);
}

static struct wl_listener client_created = {
	.notify = handle_client_created,
};

void permissions_init(struct wl_display *display) {
	wl_display_add_client_created_listener(display, &client_created);
}

bool permissions_client_may_lock(const struct wl_client *client) {
	if (permissions == NULL || permissions->lockers->length == 0) {
		return true;
	}
	struct wl_listener *listener = wl_client_get_destroy_listener(
		(struct wl_client *)client, handle_client_destroy);
	if (listener == NULL) {
		return false;
	}
	struct client_identity *identity = wl_container_of(listener, identity, destroy);
	// Without AppArmor, or without the profiles, it's better to have a lock screen
	// than none. A program that has a profile can't get rid of it.
	if (identity->label[0] == '\0' || strcmp(identity->label, "unconfined") == 0) {
		return true;
	}
	if (!identity->same_mounts) {
		return false;
	}
	for (int i = 0; i < permissions->lockers->length; ++i) {
		const char *name = permissions->lockers->items[i];
		size_t length = strlen(name);
		// The whole label. It's longer for a program with several profiles
		if (strncmp(identity->label, name, length) == 0 &&
				strcmp(identity->label + length, " (enforce)") == 0) {
			return true;
		}
	}
	return false;
}
