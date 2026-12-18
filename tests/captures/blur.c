// blur pattern: a background layer surface over the whole output, with vertical
//   stripes 4 pixels wide, black and white
// blur glass <namespace> <x> <y> <w> <h> <inset>: a transparent layer surface in the
//   overlay layer at x,y that asks for blur behind itself, inset pixels from its edges
// blur window <app_id> <w> <h> <inset>: the same as a window
// blur caps: prints what the compositor offers (ext-background-effect-v1) and exits
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include "layershell.h"
#include "xdg-shell.h"
#include "background-effect.h"

static struct wl_compositor *comp;
static struct wl_shm *shm;
static struct zwlr_layer_shell_v1 *shell;
static struct xdg_wm_base *wm;
static int win_w, win_h;
static struct ext_background_effect_manager_v1 *effects;
static uint32_t caps;
static int got_caps;
static struct wl_surface *s;
static struct zwlr_layer_surface_v1 *ls;
static int pattern, inset;

static void fill(int w, int h) {
	int fd = memfd_create("b", 0);
	size_t n = (size_t)w * h * 4;
	ftruncate(fd, n);
	uint32_t *p = mmap(0, n, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	for (int y = 0; y < h; y++) {
		for (int x = 0; x < w; x++) {
			// Glass: fully transparent, only the blur behind it shows
			p[y * w + x] = pattern ? ((x / 4) % 2 ? 0xffffffff : 0xff000000) : 0;
		}
	}
	struct wl_shm_pool *pl = wl_shm_create_pool(shm, fd, n);
	struct wl_buffer *b = wl_shm_pool_create_buffer(pl, 0, w, h, w * 4, WL_SHM_FORMAT_ARGB8888);
	wl_shm_pool_destroy(pl);
	munmap(p, n);
	close(fd);
	wl_surface_attach(s, b, 0, 0);
	wl_surface_damage(s, 0, 0, w, h);
	static struct ext_background_effect_surface_v1 *e;
	if (!pattern && effects) {
		if (!e) {
			e = ext_background_effect_manager_v1_get_background_effect(effects, s);
		}
		struct wl_region *r = wl_compositor_create_region(comp);
		wl_region_add(r, inset, inset, w - 2 * inset, h - 2 * inset);
		ext_background_effect_surface_v1_set_blur_region(e, r);
		wl_region_destroy(r);
	}
	wl_surface_commit(s);
}

static void ls_conf(void *d, struct zwlr_layer_surface_v1 *l, uint32_t ser, uint32_t w, uint32_t h) {
	zwlr_layer_surface_v1_ack_configure(l, ser);
	fill(w, h);
}

static void ls_closed(void *d, struct zwlr_layer_surface_v1 *l) {
	exit(0);
}
static const struct zwlr_layer_surface_v1_listener lsl = {ls_conf, ls_closed};

static void xs_conf(void *d, struct xdg_surface *x, uint32_t ser) {
	xdg_surface_ack_configure(x, ser);
	fill(win_w, win_h);
}
static const struct xdg_surface_listener xsl = {xs_conf};

static void wm_ping(void *d, struct xdg_wm_base *w, uint32_t ser) {
	xdg_wm_base_pong(w, ser);
}
static const struct xdg_wm_base_listener wml = {wm_ping};

static void effect_caps(void *d, struct ext_background_effect_manager_v1 *m, uint32_t c) {
	caps = c;
	got_caps = 1;
}
static const struct ext_background_effect_manager_v1_listener el = {effect_caps};

static void reg(void *d, struct wl_registry *r, uint32_t name, const char *i, uint32_t v) {
	if (!strcmp(i, "wl_compositor")) {
		comp = wl_registry_bind(r, name, &wl_compositor_interface, 4);
	} else if (!strcmp(i, "wl_shm")) {
		shm = wl_registry_bind(r, name, &wl_shm_interface, 1);
	} else if (!strcmp(i, "xdg_wm_base")) {
		wm = wl_registry_bind(r, name, &xdg_wm_base_interface, 1);
	} else if (!strcmp(i, "zwlr_layer_shell_v1")) {
		shell = wl_registry_bind(r, name, &zwlr_layer_shell_v1_interface, 1);
	} else if (!strcmp(i, ext_background_effect_manager_v1_interface.name)) {
		effects = wl_registry_bind(r, name, &ext_background_effect_manager_v1_interface, 1);
		ext_background_effect_manager_v1_add_listener(effects, &el, NULL);
	}
}

static void unreg(void *d, struct wl_registry *r, uint32_t n) {
}
static const struct wl_registry_listener rl = {reg, unreg};

int main(int argc, char **argv) {
	if (argc < 2) {
		return 2;
	}
	struct wl_display *dpy = wl_display_connect(NULL);
	if (!dpy) {
		return 1;
	}
	wl_registry_add_listener(wl_display_get_registry(dpy), &rl, NULL);
	wl_display_roundtrip(dpy);
	wl_display_roundtrip(dpy);

	if (!strcmp(argv[1], "caps")) {
		if (!effects) {
			printf("no manager\n");
		} else {
			printf("caps %u%s\n", caps, got_caps ? "" : " (none sent)");
		}
		return 0;
	}

	s = wl_compositor_create_surface(comp);
	pattern = !strcmp(argv[1], "pattern");
	if (!strcmp(argv[1], "window") && argc == 6) {
		win_w = atoi(argv[3]);
		win_h = atoi(argv[4]);
		inset = atoi(argv[5]);
		xdg_wm_base_add_listener(wm, &wml, NULL);
		struct xdg_surface *xs = xdg_wm_base_get_xdg_surface(wm, s);
		xdg_surface_add_listener(xs, &xsl, NULL);
		struct xdg_toplevel *t = xdg_surface_get_toplevel(xs);
		xdg_toplevel_set_app_id(t, argv[2]);
		wl_surface_commit(s);
		while (wl_display_dispatch(dpy) != -1) {
		}
		return 0;
	} else if (pattern) {
		ls = zwlr_layer_shell_v1_get_layer_surface(shell, s, NULL,
			ZWLR_LAYER_SHELL_V1_LAYER_BOTTOM, "pattern");
		zwlr_layer_surface_v1_set_anchor(ls, 15);
		zwlr_layer_surface_v1_set_size(ls, 0, 0);
		zwlr_layer_surface_v1_set_exclusive_zone(ls, -1);
	} else if (argc == 8) {
		inset = atoi(argv[7]);
		ls = zwlr_layer_shell_v1_get_layer_surface(shell, s, NULL,
			ZWLR_LAYER_SHELL_V1_LAYER_OVERLAY, argv[2]);
		zwlr_layer_surface_v1_set_anchor(ls,
			ZWLR_LAYER_SURFACE_V1_ANCHOR_TOP | ZWLR_LAYER_SURFACE_V1_ANCHOR_LEFT);
		zwlr_layer_surface_v1_set_margin(ls, atoi(argv[4]), 0, 0, atoi(argv[3]));
		zwlr_layer_surface_v1_set_size(ls, atoi(argv[5]), atoi(argv[6]));
	} else {
		return 2;
	}
	zwlr_layer_surface_v1_add_listener(ls, &lsl, NULL);
	wl_surface_commit(s);
	while (wl_display_dispatch(dpy) != -1) {
	}
	return 0;
}
