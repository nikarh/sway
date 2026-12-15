#include <stdlib.h>
#include "sway/commands.h"
#include "sway/config.h"

struct cmd_results *cmd_inherited_frame_fade(int argc, char **argv) {
	struct cmd_results *error = NULL;
	if ((error = checkarg(argc, "inherited_frame_fade", EXPECTED_EQUAL_TO, 1))) {
		return error;
	}

	char *end;
	long value = strtol(argv[0], &end, 10);
	if (end == argv[0] || *end != '\0' || value < 0 || value > 10000) {
		return cmd_results_new(CMD_INVALID,
			"Expected 'inherited_frame_fade <0-10000 ms>'");
	}
	config->inherited_frame_fade = value;

	return cmd_results_new(CMD_SUCCESS, NULL);
}
