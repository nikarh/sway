// Shows what the previous KMS client (boot splash, greeter) left on the screen
// until the wallpaper is there, then fades it out. Otherwise the first frame
// would be black.
#include <assert.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#include <wlr/config.h>
#include <wlr/interfaces/wlr_buffer.h>
#include <wlr/render/dmabuf.h>
#include <wlr/types/wlr_scene.h>
#include "log.h"
#include "sway/config.h"
#include "sway/output.h"
#include "sway/server.h"
#include "sway/tree/root.h"

#if WLR_HAS_DRM_BACKEND
#include <drm_fourcc.h>
#include <fcntl.h>
#include <wlr/backend/drm.h>
#include <xf86drm.h>
#include <xf86drmMode.h>

// Output management clients (kanshi, shikane) can change the scale right after
// the start. The fade pauses while the wallpaper is redrawn for it.
#define INHERITED_FRAME_SETTLE_MS 150
#define INHERITED_FRAME_STEP_MS 5

struct inherited_buffer {
	struct wlr_buffer base;
	struct wlr_dmabuf_attributes dmabuf;
};

static void buffer_destroy(struct wlr_buffer *wlr_buffer) {
	struct inherited_buffer *buffer = wl_container_of(wlr_buffer, buffer, base);
	wlr_buffer_finish(wlr_buffer);
	wlr_dmabuf_attributes_finish(&buffer->dmabuf);
	free(buffer);
}

static bool buffer_get_dmabuf(struct wlr_buffer *wlr_buffer,
		struct wlr_dmabuf_attributes *attribs) {
	struct inherited_buffer *buffer = wl_container_of(wlr_buffer, buffer, base);
	*attribs = buffer->dmabuf;
	return true;
}

static const struct wlr_buffer_impl buffer_impl = {
	.destroy = buffer_destroy,
	.get_dmabuf = buffer_get_dmabuf,
};

static drmModeCrtc *get_crtc(int fd, uint32_t connector_id) {
	drmModeCrtc *crtc = NULL;
	drmModeConnector *conn = drmModeGetConnectorCurrent(fd, connector_id);
	drmModeEncoder *enc = conn ? drmModeGetEncoder(fd, conn->encoder_id) : NULL;
	if (enc && enc->crtc_id) {
		crtc = drmModeGetCrtc(fd, enc->crtc_id);
	}
	drmModeFreeEncoder(enc);
	drmModeFreeConnector(conn);
	return crtc;
}

static struct wlr_buffer *import_fb(int fd, uint32_t fb_id) {
	drmModeFB2 *fb = drmModeGetFB2(fd, fb_id);
	if (!fb) {
		return NULL;
	}

	struct wlr_dmabuf_attributes dmabuf = {
		.width = fb->width,
		.height = fb->height,
		.format = fb->pixel_format,
		.modifier = fb->flags & DRM_MODE_FB_MODIFIERS ?
			fb->modifier : DRM_FORMAT_MOD_INVALID,
	};
	bool ok = true;
	for (int i = 0; i < 4 && fb->handles[i]; i++) {
		int prime_fd = -1;
		if (drmPrimeHandleToFD(fd, fb->handles[i], DRM_CLOEXEC, &prime_fd) != 0) {
			ok = false;
			break;
		}
		dmabuf.fd[i] = prime_fd;
		dmabuf.offset[i] = fb->offsets[i];
		dmabuf.stride[i] = fb->pitches[i];
		dmabuf.n_planes++;
	}
	for (int i = 0; i < 4; i++) {
		bool seen = fb->handles[i] == 0;
		for (int j = 0; j < i; j++) {
			seen |= fb->handles[j] == fb->handles[i];
		}
		if (!seen) {
			drmCloseBufferHandle(fd, fb->handles[i]);
		}
	}
	drmModeFreeFB2(fb);

	struct inherited_buffer *buffer = NULL;
	if (ok && dmabuf.n_planes > 0) {
		buffer = calloc(1, sizeof(*buffer));
	}
	if (!buffer) {
		wlr_dmabuf_attributes_finish(&dmabuf);
		return NULL;
	}
	wlr_buffer_init(&buffer->base, &buffer_impl, dmabuf.width, dmabuf.height);
	buffer->dmabuf = dmabuf;
	return &buffer->base;
}

static int64_t now_ms(void) {
	struct timespec now;
	clock_gettime(CLOCK_MONOTONIC, &now);
	return now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static int handle_timer(void *data) {
	struct sway_output *output = data;
	int64_t now = now_ms();
	if (now < output->inherited_frame_hold_until) {
		wl_event_source_timer_update(output->inherited_frame_timer,
			output->inherited_frame_hold_until - now);
		return 0;
	}
	if (output->inherited_frame_fade_start == 0) {
		output->inherited_frame_fade_start = now;
	}

	int64_t elapsed = now - output->inherited_frame_fade_start;
	if (elapsed >= config->inherited_frame_fade) {
		output_drop_inherited_frame(output);
		return 0;
	}
	float progress = (float)elapsed / config->inherited_frame_fade;

	// Slow at both ends
	output->inherited_frame_opacity = 1 - progress * progress * (3 - 2 * progress);
	wlr_scene_buffer_set_opacity(output->inherited_frame,
		output->inherited_frame_opacity);
	wl_event_source_timer_update(output->inherited_frame_timer,
		INHERITED_FRAME_STEP_MS);
	return 0;
}

void output_fade_inherited_frame(struct sway_output *output) {
	if (output->inherited_frame && output->inherited_frame_fade_start == 0) {
		handle_timer(output);
	}
}

static void hold_inherited_frame(struct sway_output *output) {
	int64_t now = now_ms();
	if (now > output->inherited_frame_deadline) {
		return;
	}
	int64_t from = output->inherited_frame_hold_until > now ?
		output->inherited_frame_hold_until : now;
	output->inherited_frame_hold_until = now + INHERITED_FRAME_SETTLE_MS;
	if (output->inherited_frame_fade_start != 0) {
		// Go on from the same opacity afterwards
		output->inherited_frame_fade_start +=
			output->inherited_frame_hold_until - from;
	}
}

void output_inherit_frame(struct sway_output *output) {
	struct wlr_output *wlr_output = output->wlr_output;
	if (!wlr_output->enabled || !wlr_output_is_drm(wlr_output)) {
		return;
	}

	int fd = wlr_backend_get_drm_fd(wlr_output->backend);
	drmModeCrtc *crtc = get_crtc(fd, wlr_drm_connector_get_id(wlr_output));
	struct wlr_buffer *buffer = crtc && crtc->mode_valid && crtc->buffer_id ?
		import_fb(fd, crtc->buffer_id) : NULL;
	if (!buffer) {
		sway_log(SWAY_INFO, "No frame to inherit on %s", wlr_output->name);
		drmModeFreeCrtc(crtc);
		return;
	}

	// Above everything, also the black background of a lock screen. The first lock
	// surface replaces it.
	output->inherited_frame = wlr_scene_buffer_create(
		root->layers.inherited_frame, buffer);
	if (output->inherited_frame) {
		struct wlr_fbox src = { crtc->x, crtc->y, crtc->width, crtc->height };
		wlr_scene_buffer_set_source_box(output->inherited_frame, &src);
		output->inherited_frame_opacity = 1;
		output->inherited_frame_deadline = now_ms() + config->inherited_frame_timeout;
		output->inherited_frame_timer = wl_event_loop_add_timer(
			server.wl_event_loop, handle_timer, output);
		// In case the wallpaper never shows up. 0 would disarm the timer
		wl_event_source_timer_update(output->inherited_frame_timer,
			config->inherited_frame_timeout > 0 ? config->inherited_frame_timeout : 1);
		sway_log(SWAY_INFO, "Inherited a %dx%d frame on %s",
			crtc->width, crtc->height, wlr_output->name);
	}
	wlr_buffer_drop(buffer);
	drmModeFreeCrtc(crtc);
}
#else
void output_inherit_frame(struct sway_output *output) {
	// Only KMS has a previous frame
}

static void hold_inherited_frame(struct sway_output *output) {
}

void output_fade_inherited_frame(struct sway_output *output) {
}
#endif

void output_place_inherited_frame(struct sway_output *output,
		int x, int y, int width, int height) {
	if (!output->inherited_frame) {
		return;
	}
	wlr_scene_node_set_position(&output->inherited_frame->node, x, y);
	wlr_scene_buffer_set_dest_size(output->inherited_frame, width, height);
	wlr_scene_node_set_enabled(&output->inherited_frame->node, true);
}

void output_hide_inherited_frame(struct sway_output *output) {
	if (output->inherited_frame) {
		wlr_scene_node_set_enabled(&output->inherited_frame->node, false);
	}
}

void output_drop_inherited_frame(struct sway_output *output) {
	if (output->inherited_frame_timer) {
		wl_event_source_remove(output->inherited_frame_timer);
		output->inherited_frame_timer = NULL;
	}
	if (output->inherited_frame) {
		wlr_scene_node_destroy(&output->inherited_frame->node);
		output->inherited_frame = NULL;
	}
}

void output_resize_inherited_frame(struct sway_output *output) {
	if (!output->inherited_frame) {
		return;
	}
	bool first = output->inherited_frame_width == 0;
	if (!first && (output->inherited_frame_width != output->width ||
			output->inherited_frame_height != output->height)) {
		hold_inherited_frame(output);
	}
	output->inherited_frame_width = output->width;
	output->inherited_frame_height = output->height;
	output_place_inherited_frame(output, output->lx, output->ly,
		output->width, output->height);
}
