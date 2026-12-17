// Another program that locks the session. It prints its AppArmor profile, whether sway
// offers it the lock protocol, and what sway answers, with the time.
//
//   locker offered     only looks whether it's offered
//   locker become      connects, then turns into /usr/bin/hyprlock and lets its child go on
//   locker wait        takes the protocol, and only uses it after 3 seconds
//   locker nosurface   locks and never draws anything
//   locker glass       stays at opacity 0
//   locker glassplain  draws transparent pixels, without the opacity protocol
//   locker blink       opaque once, then at opacity 0 again and again
#define _GNU_SOURCE
#include <fcntl.h>
#include <poll.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include "alpha.h"
#include "lock.h"

static struct wl_compositor *compositor;
static struct wl_shm *shm;
static struct wl_output *output;
static struct ext_session_lock_manager_v1 *manager;
static struct wp_alpha_modifier_v1 *alpha_modifier;

static const char *mode;
static struct wl_surface *surface;
static struct wp_alpha_modifier_surface_v1 *alpha;
static int width, height;

static bool is(const char *name) {
	return strcmp(mode, name) == 0;
}

static double now(void) {
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec / 1e9;
}

static void say(const char *what) {
	printf("%.4f %s\n", now(), what);
	fflush(stdout);
}

static void handle_locked(void *data, struct ext_session_lock_v1 *lock) {
	say("locked");
}

static void handle_finished(void *data, struct ext_session_lock_v1 *lock) {
	say("refused");
	exit(0);
}

static const struct ext_session_lock_v1_listener lock_listener = {
	.locked = handle_locked,
	.finished = handle_finished,
};

static void draw(uint32_t color, uint32_t opacity) {
	size_t size = width * height * 4;
	int fd = memfd_create("locker", MFD_CLOEXEC);
	ftruncate(fd, size);
	uint32_t *pixels = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	for (size_t i = 0; i < size / 4; i++) {
		pixels[i] = color;
	}
	munmap(pixels, size);

	struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, size);
	struct wl_buffer *buffer = wl_shm_pool_create_buffer(pool, 0, width, height,
		width * 4, WL_SHM_FORMAT_ARGB8888);
	wl_shm_pool_destroy(pool);
	close(fd);
	wl_surface_attach(surface, buffer, 0, 0);
	wl_surface_damage(surface, 0, 0, width, height);
	if (alpha != NULL) {
		wp_alpha_modifier_surface_v1_set_multiplier(alpha, opacity);
	}
	wl_surface_commit(surface);
}

static void handle_configure(void *data, struct ext_session_lock_surface_v1 *lock_surface,
		uint32_t serial, uint32_t w, uint32_t h) {
	width = w;
	height = h;
	ext_session_lock_surface_v1_ack_configure(lock_surface, serial);
	draw(is("glassplain") ? 0 : 0xff808080, is("blink") ? UINT32_MAX : 0);
}

static const struct ext_session_lock_surface_v1_listener surface_listener = {
	.configure = handle_configure,
};

static void handle_global(void *data, struct wl_registry *registry, uint32_t name,
		const char *interface, uint32_t version) {
	if (strcmp(interface, wl_shm_interface.name) == 0) {
		shm = wl_registry_bind(registry, name, &wl_shm_interface, 1);
	} else if (strcmp(interface, wl_compositor_interface.name) == 0) {
		compositor = wl_registry_bind(registry, name, &wl_compositor_interface, 4);
	} else if (strcmp(interface, wl_output_interface.name) == 0 && output == NULL) {
		output = wl_registry_bind(registry, name, &wl_output_interface, 2);
	} else if (strcmp(interface, ext_session_lock_manager_v1_interface.name) == 0) {
		manager = wl_registry_bind(registry, name,
			&ext_session_lock_manager_v1_interface, 1);
	} else if (strcmp(interface, wp_alpha_modifier_v1_interface.name) == 0) {
		alpha_modifier = wl_registry_bind(registry, name,
			&wp_alpha_modifier_v1_interface, 1);
	}
}

static void handle_global_remove(void *data, struct wl_registry *registry, uint32_t name) {
}

static const struct wl_registry_listener registry_listener = {
	.global = handle_global,
	.global_remove = handle_global_remove,
};

static void print_profile(void) {
	char label[256] = "none";
	int fd = open("/proc/self/attr/current", O_RDONLY);
	if (fd >= 0) {
		ssize_t length = read(fd, label, sizeof(label) - 1);
		label[length > 0 ? length : 0] = '\0';
		label[strcspn(label, "\n")] = '\0';
		close(fd);
	}
	printf("profile: %s\n", label);
	fflush(stdout);
}

int main(int argc, char **argv) {
	// As a fake /usr/bin/hyprlock it's started without an argument
	mode = argc > 1 ? argv[1] : "offered";
	print_profile();

	struct wl_display *display = wl_display_connect(NULL);
	if (display == NULL) {
		say("no connection");
		return 1;
	}
	if (is("become")) {
		if (fork() != 0) {
			execl("/usr/bin/hyprlock", "hyprlock", "--version", NULL);
			return 1;
		}
		usleep(300 * 1000); // until the process that has connected is hyprlock
	}
	wl_registry_add_listener(wl_display_get_registry(display), &registry_listener, NULL);
	wl_display_roundtrip(display);
	say(manager ? "offered" : "not offered");
	if (manager == NULL || is("offered")) {
		return 0;
	}
	if (is("wait")) {
		wl_display_roundtrip(display);
		sleep(3);
	}

	say("lock");
	struct ext_session_lock_v1 *lock = ext_session_lock_manager_v1_lock(manager);
	ext_session_lock_v1_add_listener(lock, &lock_listener, NULL);
	if (!is("nosurface")) {
		surface = wl_compositor_create_surface(compositor);
		if (!is("glassplain")) {
			alpha = wp_alpha_modifier_v1_get_surface(alpha_modifier, surface);
		}
		ext_session_lock_surface_v1_add_listener(
			ext_session_lock_v1_get_lock_surface(lock, surface, output),
			&surface_listener, NULL);
	}

	double start = now(), last = 0;
	while (true) {
		while (wl_display_prepare_read(display) != 0) {
			wl_display_dispatch_pending(display);
		}
		wl_display_flush(display);
		struct pollfd fd = { .fd = wl_display_get_fd(display), .events = POLLIN };
		if (poll(&fd, 1, 30) > 0) {
			wl_display_read_events(display);
		} else {
			wl_display_cancel_read(display);
		}
		if (wl_display_dispatch_pending(display) < 0) {
			return 1;
		}
		// Keeps asking for a transparent lock screen
		if ((is("blink") || is("glass")) && width > 0 &&
				now() - start > 0.5 && now() - last > 0.03) {
			last = now();
			draw(0xff808080, 0);
		}
	}
}
