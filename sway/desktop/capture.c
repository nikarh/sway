#include <pixman.h>
#include <wlr/render/allocator.h>
#include <wlr/render/swapchain.h>
#include <wlr/render/wlr_renderer.h>
#include <wlr/types/wlr_buffer.h>
#include <wlr/types/wlr_capture_filter.h>
#include <wlr/types/wlr_output.h>
#include <wlr/types/wlr_scene.h>
#include <wlr/util/region.h>
#include <wlr/util/transform.h>
#include "log.h"
#include "sway/layers.h"
#include "sway/output.h"
#include "sway/permissions.h"
#include "sway/scene_descriptor.h"
#include "sway/tree/root.h"
#include "sway/tree/view.h"
#if WLR_HAS_XWAYLAND
#include "sway/xwayland.h"
#endif

void view_update_hidden(struct sway_view *view) {
	view->hidden = permissions_hide_window(view_get_app_id(view)) ||
		permissions_hide_window(view_get_class(view));
	// This scene is only for captures of the window itself, they get an empty one
	wlr_scene_node_set_enabled(&view->image_capture_scene->tree.node, !view->hidden);
}

void layer_update_hidden(struct sway_layer_surface *layer) {
	// The namespace can't change, only the rules
	layer->desc.hidden = permissions_hide_layer(layer->layer_surface->namespace);
}

// A blur shows what is behind it, up to reach beyond its region: if a hidden
// window is that close, the blur is hidden as well
static void add_hidden_blur(struct wlr_scene_node *node, int reach,
		pixman_region32_t *region) {
	struct wlr_scene_buffer *buffer = wlr_scene_buffer_from_node(node);
	if (reach == 0 || pixman_region32_empty(&buffer->blur_region)) {
		return;
	}
	int lx, ly;
	wlr_scene_node_coords(node, &lx, &ly);
	pixman_region32_t blur;
	pixman_region32_init(&blur);
	pixman_region32_copy(&blur, &buffer->blur_region);
	pixman_region32_translate(&blur, lx, ly);
	pixman_region32_intersect(&blur, &blur, &node->WLR_PRIVATE.visible);

	const pixman_box32_t *ext = pixman_region32_extents(&blur);
	pixman_region32_t near;
	pixman_region32_init(&near);
	pixman_region32_intersect_rect(&near, region, ext->x1 - reach, ext->y1 - reach,
		ext->x2 - ext->x1 + 2 * reach, ext->y2 - ext->y1 + 2 * reach);
	if (!pixman_region32_empty(&blur) && !pixman_region32_empty(&near)) {
		pixman_region32_union(region, region, &blur);
	}
	pixman_region32_fini(&near);
	pixman_region32_fini(&blur);
}

// Adds what is visible of the hidden windows, in layout coordinates. Goes from
// the bottom up: when it gets to a blur, region has all that is behind it.
static void add_hidden_region(struct wlr_scene_node *node, bool hidden,
		const struct wlr_scene_node *ignore, int reach, pixman_region32_t *region) {
	if (!node->enabled || node == ignore) {
		return;
	}

	struct sway_view *view = scene_descriptor_try_get(node, SWAY_SCENE_DESC_VIEW);
	if (view && view->hidden) {
		hidden = true;
		// Never drawn, but as large as the window with its titlebar
		ignore = &view->output_handler->node;
	}
	struct sway_layer_surface *layer =
		scene_descriptor_try_get(node, SWAY_SCENE_DESC_LAYER_SHELL);
	hidden = hidden || (layer && layer->desc.hidden);
	// Popups are in a layer of their own, above all windows and layer surfaces
	struct sway_popup_desc *popup = scene_descriptor_try_get(node, SWAY_SCENE_DESC_POPUP);
	hidden = hidden || (popup && (popup->hidden || (popup->view && popup->view->hidden)));
#if WLR_HAS_XWAYLAND
	struct sway_xwayland_unmanaged *unmanaged =
		scene_descriptor_try_get(node, SWAY_SCENE_DESC_XWAYLAND_UNMANAGED);
	hidden = hidden || (unmanaged &&
		permissions_hide_window(unmanaged->wlr_xwayland_surface->class));
#endif

	if (node->type == WLR_SCENE_NODE_TREE) {
		struct wlr_scene_tree *tree = wlr_scene_tree_from_node(node);
		struct wlr_scene_node *child;
		wl_list_for_each(child, &tree->children, link) {
			add_hidden_region(child, hidden, ignore, reach, region);
		}
		return;
	}

	if (hidden) {
		pixman_region32_union(region, region, &node->WLR_PRIVATE.visible);
	} else if (node->type == WLR_SCENE_NODE_BUFFER) {
		add_hidden_blur(node, reach, region);
	}
}

static struct wlr_buffer *acquire_buffer(struct sway_output *output) {
	struct wlr_swapchain *shown = output->wlr_output->swapchain;
	struct wlr_swapchain *copies = output->capture_swapchain;
	if (shown == NULL) {
		return NULL;
	}
	if (copies == NULL || copies->allocator != output->wlr_output->allocator ||
			copies->width != shown->width || copies->height != shown->height ||
			copies->format.format != shown->format.format) {
		wlr_swapchain_destroy(copies);
		output->capture_swapchain = wlr_swapchain_create(
			output->wlr_output->allocator, shown->width, shown->height,
			&shown->format);
		if (output->capture_swapchain == NULL) {
			return NULL;
		}
	}
	return wlr_swapchain_acquire(output->capture_swapchain);
}

static bool copy_without(struct wlr_renderer *renderer, struct wlr_buffer *dst,
		struct wlr_buffer *src, const pixman_region32_t *hidden) {
	struct wlr_texture *texture = wlr_texture_from_buffer(renderer, src);
	if (texture == NULL) {
		return false;
	}
	bool ok = false;
	struct wlr_render_pass *pass = wlr_renderer_begin_buffer_pass(renderer, dst, NULL);
	if (pass != NULL) {
		wlr_render_pass_add_texture(pass, &(struct wlr_render_texture_options){
			.texture = texture,
			.blend_mode = WLR_RENDER_BLEND_MODE_NONE,
		});
		wlr_render_pass_add_rect(pass, &(struct wlr_render_rect_options){
			.box = { .width = dst->width, .height = dst->height },
			.color = { .a = 1 },
			.clip = hidden,
			.blend_mode = WLR_RENDER_BLEND_MODE_NONE,
		});
		ok = wlr_render_pass_submit(pass);
	}
	wlr_texture_destroy(texture);
	return ok;
}

// Runs while the output is committed, so the scene is the one in the buffer
static struct wlr_buffer *filter_capture(struct wlr_output *wlr_output,
		struct wlr_buffer *buffer, struct wl_client *client) {
	struct sway_output *output = wlr_output->data;
	if (output == NULL || output->scene_output == NULL) {
		return NULL;
	}

	struct wlr_buffer *result = NULL;
	pixman_region32_t hidden;
	pixman_region32_init(&hidden);
	add_hidden_region(&root->root_scene->tree.node, false, NULL,
		wlr_scene_get_blur_reach(root->root_scene, wlr_output->scale), &hidden);

	int width, height;
	wlr_output_transformed_resolution(wlr_output, &width, &height);
	pixman_region32_translate(&hidden, -output->scene_output->x, -output->scene_output->y);
	wlr_region_scale(&hidden, &hidden, wlr_output->scale);
	pixman_region32_intersect_rect(&hidden, &hidden, 0, 0, width, height);
	if (pixman_region32_empty(&hidden)) {
		result = wlr_buffer_lock(buffer);
		goto out;
	}
	wlr_region_transform(&hidden, &hidden,
		wlr_output_transform_invert(wlr_output->transform), width, height);

	result = acquire_buffer(output);
	if (result == NULL || result->width != buffer->width ||
			result->height != buffer->height ||
			!copy_without(wlr_output->renderer, result, buffer, &hidden)) {
		sway_log(SWAY_ERROR, "Failed to hide windows from a capture of %s, "
			"refusing it", wlr_output->name);
		wlr_buffer_unlock(result);
		result = NULL;
		goto out;
	}

	// A client of export-dmabuf reads it after this, so the next one is another
	wlr_buffer_unlock(output->capture_buffer);
	output->capture_buffer = wlr_buffer_lock(result);

out:
	pixman_region32_fini(&hidden);
	return result;
}

void capture_filter_init(void) {
	wlr_capture_set_filter(filter_capture);
}
