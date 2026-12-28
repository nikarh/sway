// watch [output] x,y [x,y ...]: records a display, the first one without its name. A line for each frame: when it was shown
// (CLOCK_MONOTONIC), and the colors at these points
#define _GNU_SOURCE
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include "screencopy.h"

#define MAX_POINTS 8

static struct wl_shm *shm;
static struct wl_output *output;
static const char *output_name;
static struct zwlr_screencopy_manager_v1 *manager;

static struct wl_buffer *buffer;
static uint8_t *pixels;
static uint32_t format, width, height, stride;
static int points[MAX_POINTS][2], point_count;

static void capture_next(void);

static void handle_buffer(void *data, struct zwlr_screencopy_frame_v1 *frame,
		uint32_t f, uint32_t w, uint32_t h, uint32_t s) {
	format = f;
	width = w;
	height = h;
	stride = s;
}

static void handle_buffer_done(void *data, struct zwlr_screencopy_frame_v1 *frame) {
	if (buffer != NULL) {
		zwlr_screencopy_frame_v1_copy_with_damage(frame, buffer);
		return;
	}
	size_t size = stride * height;
	int fd = memfd_create("watch", MFD_CLOEXEC);
	ftruncate(fd, size);
	pixels = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, size);
	buffer = wl_shm_pool_create_buffer(pool, 0, width, height, stride, format);
	zwlr_screencopy_frame_v1_copy(frame, buffer);
}

static void handle_ready(void *data, struct zwlr_screencopy_frame_v1 *frame,
		uint32_t sec_hi, uint32_t sec_lo, uint32_t nsec) {
	bool bgr = format == WL_SHM_FORMAT_XRGB8888 || format == WL_SHM_FORMAT_ARGB8888;
	printf("%.4f", (((uint64_t)sec_hi << 32) | sec_lo) + nsec / 1e9);
	for (int i = 0; i < point_count; i++) {
		uint8_t *pixel = pixels + points[i][1] * stride + points[i][0] * 4;
		printf(" %d,%d,%d", pixel[bgr ? 2 : 0], pixel[1], pixel[bgr ? 0 : 2]);
	}
	puts("");
	fflush(stdout);
	zwlr_screencopy_frame_v1_destroy(frame);
	capture_next();
}

static void handle_failed(void *data, struct zwlr_screencopy_frame_v1 *frame) {
	zwlr_screencopy_frame_v1_destroy(frame);
	usleep(3000);
	capture_next();
}

static void handle_flags(void *data, struct zwlr_screencopy_frame_v1 *frame, uint32_t flags) {
}

static void handle_damage(void *data, struct zwlr_screencopy_frame_v1 *frame,
		uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
}

static void handle_dmabuf(void *data, struct zwlr_screencopy_frame_v1 *frame,
		uint32_t f, uint32_t w, uint32_t h) {
}

static const struct zwlr_screencopy_frame_v1_listener frame_listener = {
	.buffer = handle_buffer,
	.flags = handle_flags,
	.ready = handle_ready,
	.failed = handle_failed,
	.damage = handle_damage,
	.linux_dmabuf = handle_dmabuf,
	.buffer_done = handle_buffer_done,
};

static void capture_next(void) {
	zwlr_screencopy_frame_v1_add_listener(
		zwlr_screencopy_manager_v1_capture_output(manager, 0, output),
		&frame_listener, NULL);
}

static void handle_name(void *data, struct wl_output *candidate, const char *name) {
	if (output_name != NULL && strcmp(name, output_name) == 0) {
		output = candidate;
	}
}

static void handle_geometry(void *data, struct wl_output *candidate, int32_t x, int32_t y,
		int32_t w, int32_t h, int32_t subpixel, const char *make, const char *model,
		int32_t transform) {
}

static void handle_mode(void *data, struct wl_output *candidate, uint32_t flags,
		int32_t w, int32_t h, int32_t refresh) {
}

static void handle_done(void *data, struct wl_output *candidate) {
}

static void handle_scale(void *data, struct wl_output *candidate, int32_t scale) {
}

static void handle_description(void *data, struct wl_output *candidate, const char *text) {
}

static const struct wl_output_listener output_listener = {
	.geometry = handle_geometry,
	.mode = handle_mode,
	.done = handle_done,
	.scale = handle_scale,
	.name = handle_name,
	.description = handle_description,
};

static void handle_global(void *data, struct wl_registry *registry, uint32_t name,
		const char *interface, uint32_t version) {
	if (strcmp(interface, wl_shm_interface.name) == 0) {
		shm = wl_registry_bind(registry, name, &wl_shm_interface, 1);
	} else if (strcmp(interface, wl_output_interface.name) == 0) {
		struct wl_output *candidate =
			wl_registry_bind(registry, name, &wl_output_interface, 4);
		wl_output_add_listener(candidate, &output_listener, NULL);
		if (output == NULL && output_name == NULL) {
			output = candidate;
		}
	} else if (strcmp(interface, zwlr_screencopy_manager_v1_interface.name) == 0) {
		manager = wl_registry_bind(registry, name,
			&zwlr_screencopy_manager_v1_interface, 3);
	}
}

static void handle_global_remove(void *data, struct wl_registry *registry, uint32_t name) {
}

static const struct wl_registry_listener registry_listener = {
	.global = handle_global,
	.global_remove = handle_global_remove,
};

int main(int argc, char **argv) {
	int first = 1;
	if (argc > 1 && strchr(argv[1], ',') == NULL) {
		output_name = argv[first++];
	}
	for (int i = first; i < argc && point_count < MAX_POINTS; i++) {
		sscanf(argv[i], "%d,%d", &points[point_count][0], &points[point_count][1]);
		point_count++;
	}
	struct wl_display *display = wl_display_connect(NULL);
	if (display == NULL) {
		return 1;
	}
	wl_registry_add_listener(wl_display_get_registry(display), &registry_listener, NULL);
	wl_display_roundtrip(display);
	wl_display_roundtrip(display);
	if (output == NULL) {
		return 1;
	}
	capture_next();
	while (wl_display_dispatch(display) >= 0) {
	}
	return 0;
}
