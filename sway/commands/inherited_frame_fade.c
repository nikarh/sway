#include <stdlib.h>
#include "sway/commands.h"
#include "sway/config.h"

static struct cmd_results *parse_ms(int argc, char **argv, const char *name,
		int *result) {
	struct cmd_results *error = NULL;
	if ((error = checkarg(argc, name, EXPECTED_EQUAL_TO, 1))) {
		return error;
	}

	char *end;
	long value = strtol(argv[0], &end, 10);
	if (end == argv[0] || *end != '\0' || value < 0 || value > 10000) {
		return cmd_results_new(CMD_INVALID, "Expected '%s <0-10000 ms>'", name);
	}
	*result = value;

	return cmd_results_new(CMD_SUCCESS, NULL);
}

struct cmd_results *cmd_inherited_frame_fade(int argc, char **argv) {
	return parse_ms(argc, argv, "inherited_frame_fade",
		&config->inherited_frame_fade);
}

struct cmd_results *cmd_inherited_frame_timeout(int argc, char **argv) {
	return parse_ms(argc, argv, "inherited_frame_timeout",
		&config->inherited_frame_timeout);
}
