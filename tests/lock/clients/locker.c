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
//   locker repeat      fades out again and again, opaque in between
//   locker flicker     the same, with fades so short that no time limit ends them
//   locker late        its first picture is transparent but doesn't say so, then it fades in
//   locker remake      fades out, and again with a new surface
//   locker uneven      fades in on the first display, meanwhile repeats on the others
//
// It covers every display, also one that is connected later. SIGUSR1 unlocks.
#define _GNU_SOURCE
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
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
static struct ext_session_lock_manager_v1 *manager;
static struct wp_alpha_modifier_v1 *alpha_modifier;

static const char *mode;
static struct ext_session_lock_v1 *lock;
static volatile sig_atomic_t unlock;

struct screen {
	struct wl_output *output;
	uint32_t name;
	struct wl_surface *surface;
	struct ext_session_lock_surface_v1 *lock_surface;
	struct wp_alpha_modifier_surface_v1 *alpha;
	int width, height;
	double since; // it has a size
	bool remade;
};

#define MAX_SCREENS 8
static struct screen screens[MAX_SCREENS];
static int screen_count;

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

static void handle_release(void *data, struct wl_buffer *buffer) {
	wl_buffer_destroy(buffer);
}

static const struct wl_buffer_listener buffer_listener = {
	.release = handle_release,
};

static void draw(struct screen *screen, uint32_t color, double opacity) {
	int width = screen->width, height = screen->height;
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
	wl_surface_attach(screen->surface, buffer, 0, 0);
	wl_buffer_add_listener(buffer, &buffer_listener, NULL);
	wl_surface_damage(screen->surface, 0, 0, width, height);
	if (screen->alpha != NULL) {
		wp_alpha_modifier_surface_v1_set_multiplier(screen->alpha, opacity * UINT32_MAX);
	}
	wl_surface_commit(screen->surface);
}

// Opaque for a while, then a fade of this many seconds, and again
static double repeat(double t, double opaque, double fade) {
	t = fmod(t, opaque + fade);
	return t < opaque ? 1 : 0.5 * (1 - (t - opaque) / fade);
}

static double opacity_at(struct screen *screen, double t) {
	if (is("blink")) {
		return t < 0.5 ? 1 : 0;
	} else if (is("repeat")) {
		return repeat(t, 0.5, 1.3);
	} else if (is("flicker")) {
		return repeat(t, 0.1, 0.2);
	} else if (is("remake")) {
		return repeat(t, 0.3, 0.5);
	} else if (is("late")) {
		return t < 0.3 ? 1 : fmin(0.15 + (t - 0.3), 1);
	} else if (is("uneven")) {
		return screen != &screens[0] ? repeat(t, 0.1, 0.2) : t < 0.9 ? 0.3 : 1;
	}
	return 0;
}

static void draw_now(struct screen *screen) {
	double t = now() - screen->since;
	bool empty = is("glassplain") || (is("late") && t < 0.3);
	draw(screen, empty ? 0 : 0xff808080, opacity_at(screen, t));
}

static void handle_configure(void *data, struct ext_session_lock_surface_v1 *lock_surface,
		uint32_t serial, uint32_t w, uint32_t h) {
	struct screen *screen = data;
	if (screen->width == 0) {
		screen->since = now();
	}
	screen->width = w;
	screen->height = h;
	ext_session_lock_surface_v1_ack_configure(lock_surface, serial);
	draw_now(screen);
}

static const struct ext_session_lock_surface_v1_listener surface_listener = {
	.configure = handle_configure,
};

static void cover(struct screen *screen) {
	screen->width = 0;
	screen->surface = wl_compositor_create_surface(compositor);
	if (!is("glassplain")) {
		screen->alpha = wp_alpha_modifier_v1_get_surface(alpha_modifier, screen->surface);
	}
	screen->lock_surface =
		ext_session_lock_v1_get_lock_surface(lock, screen->surface, screen->output);
	ext_session_lock_surface_v1_add_listener(screen->lock_surface, &surface_listener, screen);
}

static void uncover(struct screen *screen) {
	if (screen->surface == NULL) {
		return;
	}
	if (screen->alpha != NULL) {
		wp_alpha_modifier_surface_v1_destroy(screen->alpha);
	}
	ext_session_lock_surface_v1_destroy(screen->lock_surface);
	wl_surface_destroy(screen->surface);
	screen->alpha = NULL;
	screen->surface = NULL;
}

static void handle_global(void *data, struct wl_registry *registry, uint32_t name,
		const char *interface, uint32_t version) {
	if (strcmp(interface, wl_shm_interface.name) == 0) {
		shm = wl_registry_bind(registry, name, &wl_shm_interface, 1);
	} else if (strcmp(interface, wl_compositor_interface.name) == 0) {
		compositor = wl_registry_bind(registry, name, &wl_compositor_interface, 4);
	} else if (strcmp(interface, wl_output_interface.name) == 0 && screen_count < MAX_SCREENS) {
		struct screen *screen = &screens[screen_count++];
		screen->name = name;
		screen->output = wl_registry_bind(registry, name, &wl_output_interface, 2);
		if (lock != NULL && !is("nosurface")) {
			cover(screen);
		}
	} else if (strcmp(interface, ext_session_lock_manager_v1_interface.name) == 0) {
		manager = wl_registry_bind(registry, name,
			&ext_session_lock_manager_v1_interface, 1);
	} else if (strcmp(interface, wp_alpha_modifier_v1_interface.name) == 0) {
		alpha_modifier = wl_registry_bind(registry, name,
			&wp_alpha_modifier_v1_interface, 1);
	}
}

static void handle_global_remove(void *data, struct wl_registry *registry, uint32_t name) {
	for (int i = 0; i < screen_count; i++) {
		if (screens[i].name == name) {
			uncover(&screens[i]);
			screens[i].name = 0;
		}
	}
}

static const struct wl_registry_listener registry_listener = {
	.global = handle_global,
	.global_remove = handle_global_remove,
};

static void handle_signal(int signal) {
	unlock = 1;
}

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
	signal(SIGUSR1, handle_signal);
	lock = ext_session_lock_manager_v1_lock(manager);
	ext_session_lock_v1_add_listener(lock, &lock_listener, NULL);
	for (int i = 0; i < screen_count && !is("nosurface"); i++) {
		cover(&screens[i]);
	}

	bool draws = !is("nosurface") && !is("glassplain");
	double last = 0;
	while (!unlock) {
		while (wl_display_prepare_read(display) != 0) {
			wl_display_dispatch_pending(display);
		}
		wl_display_flush(display);
		struct pollfd fd = { .fd = wl_display_get_fd(display), .events = POLLIN };
		if (poll(&fd, 1, 15) > 0) {
			wl_display_read_events(display);
		} else {
			wl_display_cancel_read(display);
		}
		if (wl_display_dispatch_pending(display) < 0) {
			return 1;
		}
		// Not waiting for sway to ask for frames
		if (!draws || now() - last < 0.03) {
			continue;
		}
		last = now();
		for (int i = 0; i < screen_count; i++) {
			struct screen *screen = &screens[i];
			if (screen->surface == NULL || screen->width == 0) {
				continue;
			}
			if (is("remake") && !screen->remade && now() - screen->since > 0.55) {
				screen->remade = true;
				uncover(screen);
				cover(screen);
				continue;
			}
			draw_now(screen);
		}
	}
	say("unlock");
	ext_session_lock_v1_unlock_and_destroy(lock);
	wl_display_roundtrip(display);
	return 0;
}
