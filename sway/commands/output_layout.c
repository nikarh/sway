#include <string.h>
#include "sway/commands.h"
#include "sway/config.h"

struct cmd_results *cmd_output_layout(int argc, char **argv) {
	struct cmd_results *error = NULL;
	if ((error = checkarg(argc, "output_layout", EXPECTED_EQUAL_TO, 1))) {
		return error;
	}

	if (strcmp(argv[0], "external") == 0) {
		config->output_layout_external = true;
	} else if (strcmp(argv[0], "config") == 0) {
		config->output_layout_external = false;
	} else {
		return cmd_results_new(CMD_INVALID,
			"Expected 'output_layout config|external'");
	}

	return cmd_results_new(CMD_SUCCESS, NULL);
}
