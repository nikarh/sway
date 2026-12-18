#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <wlr/types/wlr_scene.h>
#include "sway/commands.h"
#include "sway/config.h"
#include "sway/layers.h"
#include "sway/output.h"
#include "sway/tree/root.h"
#include "sway/tree/view.h"
#include "list.h"
#include "log.h"
#include "util.h"

static const char usage[] = "Expected 'blur passes <0-8>', 'blur offset <px>', "
	"'blur layer <namespace> enable|disable' or 'blur enable|disable'";

void apply_blur_config(void) {
	if (root == NULL || root->root_scene == NULL) {
		return;
	}
	wlr_scene_set_blur(root->root_scene, config->blur_passes, config->blur_offset);

	for (int i = 0; i < root->outputs->length; i++) {
		struct sway_output *output = root->outputs->items[i];
		struct sway_layer_surface *layer;
		wl_list_for_each(layer, &output->layer_surfaces, link) {
			bool allowed = config_layer_blur_allowed(layer->layer_surface->namespace);
			wlr_scene_node_set_blur_allowed(&layer->scene->tree->node, allowed);
			wlr_scene_node_set_blur_allowed(&layer->popups->node, allowed);
		}
	}
}

bool config_layer_blur_allowed(const char *namespace) {
	if (config == NULL || namespace == NULL) {
		return true;
	}
	// The last rule for a namespace wins
	for (int i = config->blur_layer_rules->length - 1; i >= 0; i--) {
		struct blur_layer_rule *rule = config->blur_layer_rules->items[i];
		if (strcmp(rule->namespace, namespace) == 0) {
			return rule->enabled;
		}
	}
	return true;
}

static struct cmd_results *apply_now(void) {
	if (!config->reading && !config->validating) {
		apply_blur_config();
	}
	return cmd_results_new(CMD_SUCCESS, NULL);
}

struct cmd_results *cmd_blur(int argc, char **argv) {
	struct cmd_results *error = NULL;
	if ((error = checkarg(argc, "blur", EXPECTED_AT_LEAST, 1))) {
		return error;
	}

	if (strcasecmp(argv[0], "passes") == 0) {
		if ((error = checkarg(argc, "blur", EXPECTED_EQUAL_TO, 2))) {
			return error;
		}
		char *end;
		long passes = strtol(argv[1], &end, 10);
		if (*end || passes < 0 || passes > 8) {
			return cmd_results_new(CMD_INVALID,
				"blur passes: expected a number from 0 to 8: %s", argv[1]);
		}
		config->blur_passes = passes;
		return apply_now();
	}

	if (strcasecmp(argv[0], "offset") == 0) {
		if ((error = checkarg(argc, "blur", EXPECTED_EQUAL_TO, 2))) {
			return error;
		}
		char *end;
		float offset = strtof(argv[1], &end);
		if (*end || !isfinite(offset) || offset < 0 || offset > 20) {
			return cmd_results_new(CMD_INVALID,
				"blur offset: expected a number from 0 to 20: %s", argv[1]);
		}
		config->blur_offset = offset;
		return apply_now();
	}

	if (strcasecmp(argv[0], "layer") == 0) {
		if ((error = checkarg(argc, "blur", EXPECTED_EQUAL_TO, 3))) {
			return error;
		}
		bool enabled;
		if (strcasecmp(argv[2], "enable") == 0) {
			enabled = true;
		} else if (strcasecmp(argv[2], "disable") == 0) {
			enabled = false;
		} else {
			return cmd_results_new(CMD_INVALID, usage);
		}
		struct blur_layer_rule *rule = calloc(1, sizeof(*rule));
		if (rule == NULL || (rule->namespace = strdup(argv[1])) == NULL) {
			free(rule);
			return cmd_results_new(CMD_FAILURE, "Unable to allocate a blur rule");
		}
		rule->enabled = enabled;
		list_add(config->blur_layer_rules, rule);
		return apply_now();
	}

	if (argc == 1 && (strcasecmp(argv[0], "enable") == 0 ||
			strcasecmp(argv[0], "disable") == 0)) {
		struct sway_container *con = config->handler_context.container;
		if (con == NULL || con->view == NULL) {
			return cmd_results_new(CMD_FAILURE,
				"blur enable|disable is for windows: use it with criteria or for_window");
		}
		struct sway_view *view = con->view;
		view->blur_disabled = strcasecmp(argv[0], "disable") == 0;
		// The whole view: also the copy of its buffers kept during transactions
		wlr_scene_node_set_blur_allowed(&view->scene_tree->node, !view->blur_disabled);
		return cmd_results_new(CMD_SUCCESS, NULL);
	}

	return cmd_results_new(CMD_INVALID, usage);
}
