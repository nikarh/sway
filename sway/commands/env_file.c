#include <ctype.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "sway/commands.h"
#include "sway/config.h"
#include "list.h"
#include "log.h"
#include "stringop.h"

// Set by sway for its clients
static const char *const reserved[] = {
	"DISPLAY", "I3SOCK", "SWAYSOCK", "WAYLAND_DISPLAY", "WAYLAND_SOCKET",
};

static size_t name_length(const char *str) {
	if (!isalpha((unsigned char)*str) && *str != '_') {
		return 0;
	}
	size_t length = 1;
	while (isalnum((unsigned char)str[length]) || str[length] == '_') {
		++length;
	}
	return length;
}

static int find_variable(list_t *env, const char *name, size_t length) {
	for (int i = 0; env && i < env->length; ++i) {
		const char *item = env->items[i];
		if (strncmp(item, name, length) == 0 && item[length] == '=') {
			return i;
		}
	}
	return -1;
}

static const char *get_variable(list_t *env, const char *name, size_t length) {
	int i = find_variable(env, name, length);
	if (i >= 0) {
		return (const char *)env->items[i] + length + 1;
	}
	char *copy = strndup(name, length);
	const char *value = copy ? getenv(copy) : NULL;
	free(copy);
	return value ? value : "";
}

// Writes the value the way a shell would read it. Whatever would mean something
// else to a shell is refused, so that both can load the same file.
static bool write_value(FILE *out, list_t *env, const char *value) {
	size_t length = strlen(value);
	char quote = '\0';
	if (*value == '"' || *value == '\'') {
		quote = *value;
		if (length < 2 || value[length - 1] != quote) {
			return false;
		}
		++value;
		length -= 2;
	}

	for (size_t i = 0; i < length; ++i) {
		char c = value[i];
		if (c == quote) {
			return false;
		}
		if (quote != '\'') {
			if (c == '\\' || c == '`') {
				return false;
			}
			if (c == '$') {
				bool braces = value[i + 1] == '{';
				const char *name = &value[i + 1 + braces];
				size_t name_len = name_length(name);
				if (name_len == 0 || (braces && name[name_len] != '}')) {
					return false;
				}
				fputs(get_variable(env, name, name_len), out);
				i += name_len + 2 * braces;
				continue;
			}
		}
		if (quote == '\0') {
			if (isspace((unsigned char)c) || strchr("\"';&|<>()", c)) {
				return false;
			}
			if (c == '~' && (i == 0 || value[i - 1] == ':')) {
				return false;
			}
		}
		fputc(c, out);
	}
	return true;
}

// Returns false if the line can't be used. *variable stays NULL for an empty
// line or a comment.
static bool parse_line(list_t *env, char *line, char **variable) {
	strip_whitespace(line);
	if (*line == '\0' || *line == '#') {
		return true;
	}

	size_t name_len = name_length(line);
	if (name_len == 0 || line[name_len] != '=') {
		return false;
	}
	for (size_t i = 0; i < sizeof(reserved) / sizeof(reserved[0]); ++i) {
		if (strlen(reserved[i]) == name_len &&
				strncmp(reserved[i], line, name_len) == 0) {
			return false;
		}
	}

	char *result = NULL;
	size_t size = 0;
	FILE *out = open_memstream(&result, &size);
	if (!out) {
		return false;
	}
	fwrite(line, 1, name_len + 1, out);
	bool ok = write_value(out, env, &line[name_len + 1]);
	if (fclose(out) != 0 || !ok) {
		free(result);
		return false;
	}
	*variable = result;
	return true;
}

static FILE *open_regular_file(const char *path) {
	// Opening a pipe would wait for its other end
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
	if (fd < 0) {
		return NULL;
	}
	struct stat st;
	FILE *file = NULL;
	if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode)) {
		file = fdopen(fd, "r");
	}
	if (!file) {
		close(fd);
	}
	return file;
}

struct cmd_results *cmd_env_file(int argc, char **argv) {
	struct cmd_results *error = NULL;
	if ((error = checkarg(argc, "env_file", EXPECTED_AT_LEAST, 1))) {
		return error;
	}

	char *path = join_args(argv, argc);
	if (!expand_path(&path) || *path != '/') {
		error = cmd_results_new(CMD_INVALID,
			"env_file needs an absolute path: %s", path ? path : argv[0]);
		free(path);
		return error;
	}

	FILE *file = open_regular_file(path);
	if (!file) {
		error = cmd_results_new(CMD_FAILURE, "Unable to read env_file %s", path);
		free(path);
		return error;
	}

	if (!config->env) {
		config->env = create_list();
	}

	char *line = NULL;
	size_t line_size = 0;
	for (int number = 1; getline(&line, &line_size, file) != -1; ++number) {
		char *variable = NULL;
		if (!parse_line(config->env, line, &variable)) {
			// Without the value, it may be a secret
			sway_log(SWAY_ERROR, "%s:%d is skipped", path, number);
			if (!error) {
				error = cmd_results_new(CMD_FAILURE, "%s:%d is skipped: only "
					"NAME=value with quotes and $NAME works here, and not for "
					"what sway sets itself", path, number);
			}
			continue;
		}
		if (!variable) {
			continue;
		}
		int i = find_variable(config->env, variable, strcspn(variable, "="));
		if (i >= 0) {
			free(config->env->items[i]);
			config->env->items[i] = variable;
		} else {
			list_add(config->env, variable);
		}
	}
	free(line);
	fclose(file);
	free(path);

	return error ? error : cmd_results_new(CMD_SUCCESS, NULL);
}

void apply_env_in_child(void) {
	for (int i = 0; config && config->env && i < config->env->length; ++i) {
		char *name = config->env->items[i];
		char *value = strchr(name, '=');
		*value++ = '\0';
		setenv(name, value, true);
	}
}
