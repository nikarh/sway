#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "sway/permissions.h"
#include "sway/config.h"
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
	list_t *capture_groups; // gid_t *, of the programs that see them
	bool hide_all; // there are rules, but they can't be read
};

static struct permissions *permissions = NULL;

static struct permissions *permissions_create(void) {
	struct permissions *rules = calloc(1, sizeof(*rules));
	if (rules == NULL) {
		sway_abort("Unable to allocate the permissions");
	}
	rules->hidden_windows = create_list();
	rules->capture_groups = create_list();
	return rules;
}

static void permissions_destroy(struct permissions *rules) {
	if (rules == NULL) {
		return;
	}
	list_free_items_and_destroy(rules->hidden_windows);
	list_free_items_and_destroy(rules->capture_groups);
	free(rules);
}

// Anyone can start a program with code of their own in it, LD_PRELOAD is enough,
// so its path proves nothing. The kernel drops that for a program that is setgid,
// and tells sway the group of who connects. So the group has to be the program's
// alone.
static char *find_program_group(const char *path, gid_t *group) {
	if (*path != '/') {
		return format_str("%s isn't an absolute path", path);
	}
	struct stat st;
	if (stat(path, &st) != 0) {
		return format_str("%s: %s", path, strerror(errno));
	}
	if (!S_ISREG(st.st_mode) || st.st_uid != 0 || (st.st_mode & (S_IWGRP | S_IWOTH))) {
		return format_str("%s can be changed by others than root", path);
	}
	if ((st.st_mode & (S_ISGID | S_IXGRP)) != (S_ISGID | S_IXGRP)) {
		return format_str("%s isn't setgid, so other programs could "
			"pretend to be it", path);
	}

	bool shared = st.st_gid == 0 || st.st_gid == getgid() || st.st_gid == getegid();
	int count = getgroups(0, NULL);
	gid_t *groups = count > 0 ? calloc(count, sizeof(*groups)) : NULL;
	count = groups ? getgroups(count, groups) : count;
	for (int i = 0; groups && i < count; ++i) {
		shared = shared || groups[i] == st.st_gid;
	}
	free(groups);
	if (shared || count < 0) {
		return format_str("the group of %s isn't its own, other programs "
			"have it too", path);
	}

	*group = st.st_gid;
	return NULL;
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

static char *parse_block(struct parser *parser, struct permissions *rules,
		struct swaynag_instance *swaynag) {
	bool window = strcmp(parser->word, "window") == 0;
	if (!window && strcmp(parser->word, "program") != 0) {
		return format_str("expected \"window\" or \"program\", not \"%s\"",
			parser->word);
	}
	if (next_token(parser) != TOKEN_WORD) {
		return format_str("expected %s", window ?
			"the app_id of the window" : "the path of the program");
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
	const char *verb = window ? "deny" : "allow";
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
				strcmp(parser->word, "capture") != 0) {
			error = format_str("a %s can only have \"%s capture\"",
				window ? "window" : "program", verb);
			goto out;
		}

		if (window) {
			list_add(rules->hidden_windows, strdup(name));
		} else {
			gid_t *group = calloc(1, sizeof(*group));
			if (group == NULL) {
				error = strdup("out of memory");
				goto out;
			}
			char *problem = find_program_group(name, group);
			if (problem == NULL) {
				list_add(rules->capture_groups, group);
			} else {
				report(swaynag, parser->line, problem,
					"It gets no more than other programs");
				free(problem);
				free(group);
			}
		}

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
		error = token == TOKEN_WORD ? parse_block(&parser, rules, swaynag) :
			strdup("expected \"window\" or \"program\"");
	}

	if (error != NULL) {
		report(swaynag, content ? parser.line : 0, error,
			permissions && !permissions->hide_all ?
			"The previous permissions stay in use" :
			"Until that is fixed, captures don't show any window");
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

bool permissions_client_sees_hidden(struct wl_client *client) {
	if (permissions == NULL || permissions->capture_groups->length == 0) {
		return false;
	}
	// As the kernel recorded it when the client connected
	gid_t group;
	wl_client_get_credentials(client, NULL, NULL, &group);
	for (int i = 0; i < permissions->capture_groups->length; ++i) {
		if (*(gid_t *)permissions->capture_groups->items[i] == group) {
			return true;
		}
	}
	return false;
}
