// window <app_id> <rrggbb> [<rrggbb>]: a window of one color, and a menu of
// another one that sticks out of it. Half transparent with ALPHA=1. With
// SWITCH=<rrggbb> it takes that color on SIGUSR1. With FRAMES=<file> it draws
// again on every frame callback, like a video, and counts them in the file.
#define _GNU_SOURCE
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include "xdg-shell.h"
static struct wl_compositor *comp;
static struct wl_shm *shm;
static struct xdg_wm_base *wm;
static uint32_t color, pcolor;
static int has_popup;
static int W = 200, H = 200;
static struct wl_surface *s, *ps;
static struct xdg_surface *xs, *pxs;
static struct xdg_popup *pop;
static volatile sig_atomic_t switched;
static unsigned long frames;
static int waiting;
static void fill(struct wl_surface *sf, int w, int h, uint32_t c);

static void frame_done(void *d, struct wl_callback *cb, uint32_t t) {
	wl_callback_destroy(cb);
	waiting = 0;
	FILE *f = fopen(getenv("FRAMES"), "w");
	if (f) {
		fprintf(f, "%lu\n", ++frames);
		fclose(f);
	}
	fill(s, W, H, color);
}
static const struct wl_callback_listener fcl = {frame_done};

static void buffer_release(void *d, struct wl_buffer *b) {
	wl_buffer_destroy(b);
}
static const struct wl_buffer_listener bl = {buffer_release};

static void fill(struct wl_surface *sf, int w, int h, uint32_t c) {
	int fd = memfd_create("b", 0);
	size_t n = w * h * 4;
	ftruncate(fd, n);
	uint32_t *p = mmap(0, n, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	for (size_t i = 0; i < n / 4; i++) {
		p[i] = getenv("ALPHA") ? 0x80000000 | ((c >> 1) & 0x7f7f7f) : 0xff000000 | c;
	}
	struct wl_shm_pool *pl = wl_shm_create_pool(shm, fd, n);
	struct wl_buffer *b = wl_shm_pool_create_buffer(
	    pl, 0, w, h, w * 4, getenv("ALPHA") ? WL_SHM_FORMAT_ARGB8888 : WL_SHM_FORMAT_XRGB8888);
	wl_shm_pool_destroy(pl);
	wl_buffer_add_listener(b, &bl, 0);
	munmap(p, n);
	close(fd);
	wl_surface_attach(sf, b, 0, 0);
	wl_surface_damage(sf, 0, 0, w, h);
	if (sf == s && getenv("FRAMES") && !waiting) {
		waiting = 1;
		wl_callback_add_listener(wl_surface_frame(sf), &fcl, 0);
	}
	wl_surface_commit(sf);
}

static void pop_conf(void *d, struct xdg_popup *p, int x, int y, int w, int h) {
}

static void pop_done(void *d, struct xdg_popup *p) {
	xdg_popup_destroy(pop);
	xdg_surface_destroy(pxs);
	wl_surface_destroy(ps);
	has_popup = 0;
}

static void pop_rep(void *d, struct xdg_popup *p, uint32_t t) {
}
static const struct xdg_popup_listener pl = {pop_conf, pop_done, pop_rep};

static void pxs_conf(void *d, struct xdg_surface *x, uint32_t ser) {
	xdg_surface_ack_configure(x, ser);
	fill(ps, 120, 120, pcolor);
}
static const struct xdg_surface_listener pxl = {pxs_conf};

static void xs_conf(void *d, struct xdg_surface *x, uint32_t ser) {
	xdg_surface_ack_configure(x, ser);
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
		pop = xdg_surface_get_popup(pxs, xs, po);
		xdg_popup_add_listener(pop, &pl, 0);
		wl_surface_commit(ps);
	}
}
static const struct xdg_surface_listener xl = {xs_conf};

static void tl_conf(void *d, struct xdg_toplevel *t, int w, int h, struct wl_array *a) {
	if (w > 0) {
		W = w;
	}
	if (h > 0) {
		H = h;
	}
}

static void tl_close(void *d, struct xdg_toplevel *t) {
	exit(0);
}

static void tl_b(void *d, struct xdg_toplevel *t, int w, int h) {
}

static void tl_c(void *d, struct xdg_toplevel *t, struct wl_array *a) {
}
static const struct xdg_toplevel_listener tl = {tl_conf, tl_close, tl_b, tl_c};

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
	}
}

static void gr(void *d, struct wl_registry *r, uint32_t n) {
}
static const struct wl_registry_listener rl = {g, gr};

static void on_usr1(int sig) {
	switched = 1;
}

int main(int c, char **v) {
	color = strtoul(v[2], 0, 16);
	if (c > 3) {
		has_popup = 1;
		pcolor = strtoul(v[3], 0, 16);
	}
	struct wl_display *d = wl_display_connect(0);
	if (!d) {
		return 1;
	}
	wl_registry_add_listener(wl_display_get_registry(d), &rl, 0);
	wl_display_roundtrip(d);
	s = wl_compositor_create_surface(comp);
	xs = xdg_wm_base_get_xdg_surface(wm, s);
	xdg_surface_add_listener(xs, &xl, 0);
	struct xdg_toplevel *t = xdg_surface_get_toplevel(xs);
	xdg_toplevel_add_listener(t, &tl, 0);
	xdg_toplevel_set_app_id(t, v[1]);
	xdg_toplevel_set_title(t, v[1]);
	wl_surface_commit(s);
	sigaction(SIGUSR1, &(struct sigaction){.sa_handler = on_usr1}, 0);
	struct pollfd p = {.fd = wl_display_get_fd(d), .events = POLLIN};
	while (1) {
		while (wl_display_prepare_read(d) != 0) {
			wl_display_dispatch_pending(d);
		}
		wl_display_flush(d);
		if (poll(&p, 1, -1) < 0) {
			wl_display_cancel_read(d);
		} else if (wl_display_read_events(d) < 0) {
			return 1;
		}
		wl_display_dispatch_pending(d);
		if (switched) {
			switched = 0;
			color = strtoul(getenv("SWITCH"), 0, 16);
			fill(s, W, H, color);
		}
	}
}
