// layer <namespace> <x> <y> <rrggbb> [<rrggbb>]: a layer surface of one color in the
// overlay layer, 300x200 at x,y, and a popup of another one that sticks out of it
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include "xdg-shell.h"
#include "layershell.h"
static struct wl_compositor *comp;
static struct wl_shm *shm;
static struct xdg_wm_base *wm;
static struct zwlr_layer_shell_v1 *shell;
static uint32_t color, pcolor;
static int has_popup;
static const int W = 300, H = 200;
static struct wl_surface *s, *ps;
static struct zwlr_layer_surface_v1 *ls;
static struct xdg_surface *pxs;

static void fill(struct wl_surface *sf, int w, int h, uint32_t c) {
	int fd = memfd_create("b", 0);
	size_t n = w * h * 4;
	ftruncate(fd, n);
	uint32_t *p = mmap(0, n, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	for (size_t i = 0; i < n / 4; i++) {
		p[i] = 0xff000000 | c;
	}
	struct wl_shm_pool *pl = wl_shm_create_pool(shm, fd, n);
	struct wl_buffer *b = wl_shm_pool_create_buffer(pl, 0, w, h, w * 4, WL_SHM_FORMAT_XRGB8888);
	wl_shm_pool_destroy(pl);
	munmap(p, n);
	close(fd);
	wl_surface_attach(sf, b, 0, 0);
	wl_surface_damage(sf, 0, 0, w, h);
	wl_surface_commit(sf);
}

static void pop_conf(void *d, struct xdg_popup *p, int x, int y, int w, int h) {
}

static void pop_done(void *d, struct xdg_popup *p) {
}

static void pop_rep(void *d, struct xdg_popup *p, uint32_t t) {
}
static const struct xdg_popup_listener pl = {pop_conf, pop_done, pop_rep};

static void pxs_conf(void *d, struct xdg_surface *x, uint32_t ser) {
	xdg_surface_ack_configure(x, ser);
	fill(ps, 120, 120, pcolor);
}
static const struct xdg_surface_listener pxl = {pxs_conf};

static void ls_conf(void *d, struct zwlr_layer_surface_v1 *l, uint32_t ser, uint32_t w, uint32_t h) {
	zwlr_layer_surface_v1_ack_configure(l, ser);
	fill(s, W, H, color);
	if (has_popup && !ps) {
		ps = wl_compositor_create_surface(comp);
		pxs = xdg_wm_base_get_xdg_surface(wm, ps);
		xdg_surface_add_listener(pxs, &pxl, 0);
		struct xdg_positioner *po = xdg_wm_base_create_positioner(wm);
		xdg_positioner_set_size(po, 120, 120);
		xdg_positioner_set_anchor_rect(po, W - 20, H - 20, 10, 10);
		xdg_positioner_set_anchor(po, XDG_POSITIONER_ANCHOR_BOTTOM_RIGHT);
		xdg_positioner_set_gravity(po, XDG_POSITIONER_GRAVITY_BOTTOM_RIGHT);
		struct xdg_popup *pop = xdg_surface_get_popup(pxs, NULL, po);
		xdg_popup_add_listener(pop, &pl, 0);
		zwlr_layer_surface_v1_get_popup(l, pop);
		wl_surface_commit(ps);
	}
}

static void ls_closed(void *d, struct zwlr_layer_surface_v1 *l) {
	exit(0);
}
static const struct zwlr_layer_surface_v1_listener lsl = {ls_conf, ls_closed};

static void ping(void *d, struct xdg_wm_base *w, uint32_t s) {
	xdg_wm_base_pong(w, s);
}
static const struct xdg_wm_base_listener wl = {ping};

static void g(void *d, struct wl_registry *r, uint32_t n, const char *i, uint32_t v) {
	if (!strcmp(i, "wl_compositor")) {
		comp = wl_registry_bind(r, n, &wl_compositor_interface, 4);
	} else if (!strcmp(i, "wl_shm")) {
		shm = wl_registry_bind(r, n, &wl_shm_interface, 1);
	} else if (!strcmp(i, "xdg_wm_base")) {
		wm = wl_registry_bind(r, n, &xdg_wm_base_interface, 3);
		xdg_wm_base_add_listener(wm, &wl, 0);
	} else if (!strcmp(i, "zwlr_layer_shell_v1")) {
		shell = wl_registry_bind(r, n, &zwlr_layer_shell_v1_interface, 2);
	}
}

static void gr(void *d, struct wl_registry *r, uint32_t n) {
}
static const struct wl_registry_listener rl = {g, gr};

int main(int c, char **v) {
	color = strtoul(v[4], 0, 16);
	if (c > 5) {
		has_popup = 1;
		pcolor = strtoul(v[5], 0, 16);
	}
	struct wl_display *d = wl_display_connect(0);
	if (!d) {
		return 1;
	}
	wl_registry_add_listener(wl_display_get_registry(d), &rl, 0);
	wl_display_roundtrip(d);
	if (!shell) {
		return 1;
	}
	s = wl_compositor_create_surface(comp);
	ls = zwlr_layer_shell_v1_get_layer_surface(shell, s, NULL, ZWLR_LAYER_SHELL_V1_LAYER_OVERLAY, v[1]);
	zwlr_layer_surface_v1_add_listener(ls, &lsl, 0);
	zwlr_layer_surface_v1_set_size(ls, W, H);
	zwlr_layer_surface_v1_set_anchor(ls, ZWLR_LAYER_SURFACE_V1_ANCHOR_TOP | ZWLR_LAYER_SURFACE_V1_ANCHOR_LEFT);
	zwlr_layer_surface_v1_set_margin(ls, atoi(v[3]), 0, 0, atoi(v[2]));
	wl_surface_commit(s);
	while (wl_display_dispatch(d) >= 0)
		;
	return 1;
}
