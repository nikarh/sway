// capture <screencopy|ext|export|window:app_id> <shm|dmabuf> <file.ppm> [<frames>]:
// takes a picture of the screen, or of one window (by app_id or title), with
// exactly that protocol.
// With ext and a number of frames (0: until it is stopped), it goes on in the
// same session, puts each frame in the file and prints "frame <n>". When the
// session ends it prints "failed 2" for a frame it waited for, then "stopped".
#define _GNU_SOURCE
#include <fcntl.h>
#include <gbm.h>
#include <drm_fourcc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include "screencopy.h"
#include "copycapture.h"
#include "capsource.h"
#include "toplist.h"
#include "export.h"
#include "dmabuf.h"
static struct wl_shm *shm;
static struct wl_output *out;
static struct zwlr_screencopy_manager_v1 *sc;
static struct ext_image_copy_capture_manager_v1 *ec;
static struct ext_output_image_capture_source_manager_v1 *es;
static struct ext_foreign_toplevel_image_capture_source_manager_v1 *ts;
static struct ext_foreign_toplevel_list_v1 *tli;
static struct zwlr_export_dmabuf_manager_v1 *ex;
static struct zwp_linux_dmabuf_v1 *dm;
static struct wl_display *d;
static struct gbm_device *gbm;
static int w, h, stride, done, use_dma;
static uint32_t fmt;
static struct wl_buffer *buf;
static void *px;
static size_t mapped;
static struct gbm_bo *bo;
static const char *outf;
static const char *want;
static struct ext_foreign_toplevel_handle_v1 *tlh;
static int frames = 1, got;
static struct ext_image_copy_capture_session_v1 *session;

static void save(void) {
	struct gbm_bo *m = bo;
	void *md = 0;
	uint32_t st = stride;
	uint8_t *p = px;
	if (m) {
		p = gbm_bo_map(m, 0, 0, w, h, GBM_BO_TRANSFER_READ, &st, &md);
		if (!p) {
			puts("map failed");
			exit(2);
		}
	}
	char tmp[4096];
	snprintf(tmp, sizeof(tmp), "%s.new", outf);
	FILE *f = fopen(tmp, "wb");
	fprintf(f, "P6 %d %d 255\n", w, h);
	int bgr = (fmt == WL_SHM_FORMAT_ARGB8888 || fmt == WL_SHM_FORMAT_XRGB8888 ||
		   fmt == DRM_FORMAT_XRGB8888 || fmt == DRM_FORMAT_ARGB8888);
	int rgb = (fmt == DRM_FORMAT_XBGR8888 || fmt == DRM_FORMAT_ABGR8888);
	int x30 = (fmt == DRM_FORMAT_XRGB2101010 || fmt == DRM_FORMAT_XBGR2101010);
	if (!bgr && !rgb && !x30) {
		printf("format %x\n", fmt);
		exit(2);
	}
	for (int y = 0; y < h; y++) {
		for (int x = 0; x < w; x++) {
			uint32_t v = *(uint32_t *)(p + y * st + x * 4);
			uint8_t o[3];
			if (x30) {
				o[0] = v >> 22;
				o[1] = v >> 12;
				o[2] = v >> 2;
				if (fmt == DRM_FORMAT_XBGR2101010) {
					uint8_t t = o[0];
					o[0] = o[2];
					o[2] = t;
				}
			} else {
				o[0] = bgr ? v >> 16 : v;
				o[1] = v >> 8;
				o[2] = bgr ? v : v >> 16;
			}
			fwrite(o, 3, 1, f);
		}
	}
	fclose(f);
	rename(tmp, outf);
	if (m) {
		gbm_bo_unmap(m, md);
	}
}

static void write_out(void) {
	save();
	exit(0);
}

static void mk(void) {
	if (use_dma) {
		uint64_t mod = DRM_FORMAT_MOD_LINEAR;
		uint32_t f = fmt == WL_SHM_FORMAT_XRGB8888   ? DRM_FORMAT_XRGB8888
			     : fmt == WL_SHM_FORMAT_ARGB8888 ? DRM_FORMAT_ARGB8888
							     : fmt;
		fmt = f;
		bo = gbm_bo_create_with_modifiers2(gbm, w, h, f, &mod, 1,
						   GBM_BO_USE_RENDERING | GBM_BO_USE_LINEAR);
		if (!bo) {
			bo = gbm_bo_create(gbm, w, h, f, GBM_BO_USE_RENDERING | GBM_BO_USE_LINEAR);
		}
		if (!bo) {
			puts("no bo");
			exit(2);
		}
		mod = gbm_bo_get_modifier(bo);
		struct zwp_linux_buffer_params_v1 *pa = zwp_linux_dmabuf_v1_create_params(dm);
		int fd = gbm_bo_get_fd(bo);
		zwp_linux_buffer_params_v1_add(pa, fd, 0, 0, gbm_bo_get_stride(bo), mod >> 32,
					       mod & 0xffffffff);
		buf = zwp_linux_buffer_params_v1_create_immed(pa, w, h, f, 0);
	} else {
		int fd = memfd_create("c", 0);
		ftruncate(fd, stride * h);
		mapped = stride * h;
		px = mmap(0, mapped, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
		struct wl_shm_pool *p = wl_shm_create_pool(shm, fd, stride * h);
		buf = wl_shm_pool_create_buffer(p, 0, w, h, stride, fmt);
	}
}

static void s_buf(void *a, struct zwlr_screencopy_frame_v1 *f, uint32_t fo, uint32_t W, uint32_t H,
		  uint32_t st) {
	if (!use_dma) {
		fmt = fo;
		w = W;
		h = H;
		stride = st;
	}
}

static void s_fl(void *a, struct zwlr_screencopy_frame_v1 *f, uint32_t x) {
}

static void s_rd(void *a, struct zwlr_screencopy_frame_v1 *f, uint32_t x, uint32_t y, uint32_t z) {
	write_out();
}

static void s_fa(void *a, struct zwlr_screencopy_frame_v1 *f) {
	puts("failed");
	exit(3);
}

static void s_da(void *a, struct zwlr_screencopy_frame_v1 *f, uint32_t x, uint32_t y, uint32_t W,
		 uint32_t H) {
}

static void s_dm(void *a, struct zwlr_screencopy_frame_v1 *f, uint32_t fo, uint32_t W, uint32_t H) {
	if (use_dma) {
		fmt = fo;
		w = W;
		h = H;
	}
}

static void s_bd(void *a, struct zwlr_screencopy_frame_v1 *f) {
	mk();
	zwlr_screencopy_frame_v1_copy(f, buf);
}
static const struct zwlr_screencopy_frame_v1_listener sl = {s_buf, s_fl, s_rd, s_fa,
							    s_da,  s_dm, s_bd};

static void c_sz(void *a, struct ext_image_copy_capture_session_v1 *s, uint32_t W, uint32_t H) {
	w = W;
	h = H;
}

static void c_sh(void *a, struct ext_image_copy_capture_session_v1 *s, uint32_t f) {
	if (!use_dma && !fmt) {
		fmt = f;
	}
}

static void c_dd(void *a, struct ext_image_copy_capture_session_v1 *s, struct wl_array *x) {
}

static void c_df(void *a, struct ext_image_copy_capture_session_v1 *s, uint32_t f,
		 struct wl_array *x) {
	if (use_dma && !fmt) {
		fmt = f;
	}
}

static void c_dn(void *a, struct ext_image_copy_capture_session_v1 *s) {
	stride = w * 4;
	done = 1;
}

static void c_st(void *a, struct ext_image_copy_capture_session_v1 *s) {
	puts("stopped");
	fflush(stdout);
	exit(3);
}
static const struct ext_image_copy_capture_session_v1_listener cl = {c_sz, c_sh, c_dd,
								     c_df, c_dn, c_st};

static void f_t(void *a, struct ext_image_copy_capture_frame_v1 *f, uint32_t t) {
}

static void f_d(void *a, struct ext_image_copy_capture_frame_v1 *f, int x, int y, int W, int H) {
}

static void f_p(void *a, struct ext_image_copy_capture_frame_v1 *f, uint32_t x, uint32_t y,
		uint32_t z) {
}

static const struct ext_image_copy_capture_frame_v1_listener fl;

static void next_frame(struct ext_image_copy_capture_frame_v1 *f, int fresh) {
	ext_image_copy_capture_frame_v1_destroy(f);
	f = ext_image_copy_capture_session_v1_create_frame(session);
	ext_image_copy_capture_frame_v1_add_listener(f, &fl, 0);
	ext_image_copy_capture_frame_v1_attach_buffer(f, buf);
	if (fresh) {
		ext_image_copy_capture_frame_v1_damage_buffer(f, 0, 0, w, h);
	}
	ext_image_copy_capture_frame_v1_capture(f);
}

static void f_r(void *a, struct ext_image_copy_capture_frame_v1 *f) {
	save();
	printf("frame %d %dx%d\n", ++got, w, h);
	fflush(stdout);
	if (got == frames) {
		exit(0);
	}
	next_frame(f, 0);
}

static void f_f(void *a, struct ext_image_copy_capture_frame_v1 *f, uint32_t r) {
	if (frames != 1 && r == EXT_IMAGE_COPY_CAPTURE_FRAME_V1_FAILURE_REASON_STOPPED) {
		// The session ends too: "stopped" follows
		printf("failed %u\n", r);
		fflush(stdout);
		ext_image_copy_capture_frame_v1_destroy(f);
		return;
	}
	if (frames == 1 || r != EXT_IMAGE_COPY_CAPTURE_FRAME_V1_FAILURE_REASON_BUFFER_CONSTRAINTS) {
		printf("failed %u\n", r);
		exit(3);
	}
	// The size changed, as the session said before: a new buffer, as a client
	// of a screen cast does
	wl_buffer_destroy(buf);
	if (bo) {
		gbm_bo_destroy(bo);
		bo = 0;
	} else {
		munmap(px, mapped);
	}
	mk();
	next_frame(f, 1);
}
static const struct ext_image_copy_capture_frame_v1_listener fl = {f_t, f_d, f_p, f_r, f_f};
static struct gbm_import_fd_modifier_data im;

static void e_fr(void *a, struct zwlr_export_dmabuf_frame_v1 *f, uint32_t W, uint32_t H,
		 uint32_t ox, uint32_t oy, uint32_t bf, uint32_t fla, uint32_t fo, uint32_t mh,
		 uint32_t ml, uint32_t n) {
	w = im.width = W;
	h = im.height = H;
	fmt = im.format = fo;
	im.modifier = ((uint64_t)mh << 32) | ml;
	im.num_fds = n;
}

static void e_ob(void *a, struct zwlr_export_dmabuf_frame_v1 *f, uint32_t i, int fd, uint32_t sz,
		 uint32_t off, uint32_t st, uint32_t pi) {
	im.fds[i] = fd;
	im.offsets[i] = off;
	im.strides[i] = st;
}

static void e_rd(void *a, struct zwlr_export_dmabuf_frame_v1 *f, uint32_t x, uint32_t y,
		 uint32_t z) {
	bo = gbm_bo_import(gbm, GBM_BO_IMPORT_FD_MODIFIER, &im, GBM_BO_USE_RENDERING);
	if (!bo) {
		puts("import failed");
		exit(2);
	}
	write_out();
}

static void e_ca(void *a, struct zwlr_export_dmabuf_frame_v1 *f, uint32_t r) {
	printf("cancelled %u\n", r);
	exit(3);
}
static const struct zwlr_export_dmabuf_frame_v1_listener el = {e_fr, e_ob, e_rd, e_ca};

static void h_c(void *a, struct ext_foreign_toplevel_handle_v1 *t) {
}

static void h_dn(void *a, struct ext_foreign_toplevel_handle_v1 *t) {
}

// By its app_id, or its title: X11 windows have no app_id there
static void h_t(void *a, struct ext_foreign_toplevel_handle_v1 *t, const char *s) {
	if (want && !strcmp(s, want)) {
		tlh = t;
	}
}

static void h_a(void *a, struct ext_foreign_toplevel_handle_v1 *t, const char *s) {
	if (want && !strcmp(s, want)) {
		tlh = t;
	}
}

static void h_i(void *a, struct ext_foreign_toplevel_handle_v1 *t, const char *s) {
}
static const struct ext_foreign_toplevel_handle_v1_listener hl = {h_c, h_dn, h_t, h_a, h_i};

static void l_t(void *a, struct ext_foreign_toplevel_list_v1 *l,
		struct ext_foreign_toplevel_handle_v1 *t) {
	ext_foreign_toplevel_handle_v1_add_listener(t, &hl, 0);
}

static void l_f(void *a, struct ext_foreign_toplevel_list_v1 *l) {
}
static const struct ext_foreign_toplevel_list_v1_listener ll = {l_t, l_f};
#define B(n_, var, iface, ver)                                                                     \
	else if (!strcmp(i, #iface)) var = wl_registry_bind(r, n, &iface##_interface, ver);

static void g(void *a, struct wl_registry *r, uint32_t n, const char *i, uint32_t v) {
	if (!strcmp(i, "wl_shm")) {
		shm = wl_registry_bind(r, n, &wl_shm_interface, 1);
	} else if (!strcmp(i, "wl_output")) {
		if (!out) {
			out = wl_registry_bind(r, n, &wl_output_interface, 2);
		}
	}
	B(, sc, zwlr_screencopy_manager_v1, 3)
	B(, ec, ext_image_copy_capture_manager_v1, 1)
	    B(, es, ext_output_image_capture_source_manager_v1, 1)
		B(, ts, ext_foreign_toplevel_image_capture_source_manager_v1, 1)
		    B(, tli, ext_foreign_toplevel_list_v1, 1)
			B(, ex, zwlr_export_dmabuf_manager_v1, 1) B(, dm, zwp_linux_dmabuf_v1, 3)
}

static void gr(void *a, struct wl_registry *r, uint32_t n) {
}
static const struct wl_registry_listener rl = {g, gr};

int main(int c, char **v) {
	outf = v[3];
	if (c > 4) {
		frames = atoi(v[4]);
	}
	use_dma = !strcmp(v[2], "dmabuf");
	d = wl_display_connect(0);
	if (!d) {
		puts("no display");
		return 1;
	}
	wl_registry_add_listener(wl_display_get_registry(d), &rl, 0);
	wl_display_roundtrip(d);
	int fd = open(getenv("RN") ? getenv("RN") : "/dev/dri/renderD128", O_RDWR);
	gbm = gbm_create_device(fd);
	if (frames == 1) {
		alarm(5);
	}
	if (!strcmp(v[1], "screencopy")) {
		zwlr_screencopy_frame_v1_add_listener(
		    zwlr_screencopy_manager_v1_capture_output(sc, 0, out), &sl, 0);
	} else if (!strcmp(v[1], "export")) {
		zwlr_export_dmabuf_frame_v1_add_listener(
		    zwlr_export_dmabuf_manager_v1_capture_output(ex, 0, out), &el, 0);
	} else {
		struct ext_image_capture_source_v1 *so;
		if (!strcmp(v[1], "ext")) {
			so = ext_output_image_capture_source_manager_v1_create_source(es, out);
		} else {
			want = v[1] + 7;
			ext_foreign_toplevel_list_v1_add_listener(tli, &ll, 0);
			wl_display_roundtrip(d);
			wl_display_roundtrip(d);
			if (!tlh) {
				puts("no window");
				return 1;
			}
			so = ext_foreign_toplevel_image_capture_source_manager_v1_create_source(
			    ts, tlh);
		}
		struct ext_image_copy_capture_session_v1 *s = session =
		    ext_image_copy_capture_manager_v1_create_session(ec, so, 0);
		ext_image_copy_capture_session_v1_add_listener(s, &cl, 0);
		while (!done && wl_display_dispatch(d) >= 0)
			;
		mk();
		struct ext_image_copy_capture_frame_v1 *f =
		    ext_image_copy_capture_session_v1_create_frame(s);
		ext_image_copy_capture_frame_v1_add_listener(f, &fl, 0);
		ext_image_copy_capture_frame_v1_attach_buffer(f, buf);
		ext_image_copy_capture_frame_v1_damage_buffer(f, 0, 0, w, h);
		ext_image_copy_capture_frame_v1_capture(f);
	}
	while (wl_display_dispatch(d) >= 0)
		;
	puts("disconnected");
	return 1;
}
