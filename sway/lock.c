#include <assert.h>
#include <wayland-server-core.h>
#include <wlr/types/wlr_alpha_modifier_v1.h>
#include <wlr/types/wlr_scene.h>
#include <wlr/types/wlr_session_lock_v1.h>
#include "log.h"
#include "sway/input/cursor.h"
#include "sway/input/keyboard.h"
#include "sway/input/seat.h"
#include "sway/layers.h"
#include "sway/output.h"
#include "sway/permissions.h"
#include "sway/server.h"
#include "sway/tree/root.h"
#include "sway/lock.h"
#include "sway/desktop/transaction.h"

// The lock screen can fade from the desktop and back with wp_alpha_modifier_v1. It
// needs no picture of the desktop for that: the desktop itself stays visible behind
// it, for as long as this at most. Nothing but the lock screen gets any input then.
//
// That happens once in each direction. The fade in ends on each output with its first
// opaque frame, and for good with `locked`. The fade out begins with the first frame
// after `locked` that is less opaque than the one before. Whether the session really is
// about to be unlocked isn't known then, unlock_and_destroy only comes after the fade.
// If it doesn't come in time, the desktop stays covered for the rest of the lock.
#define FIRST_FRAME_TIMEOUT_MS 500
#define FADE_TIMEOUT_MS 1000

struct sway_session_lock_output {
	struct wlr_scene_tree *tree;
	// Covers the desktop, disabled while that may be seen
	struct wlr_scene_rect *background;
	struct wl_event_source *cover_timer; // for the fade in
	// The surface was opaque before the fade out began, so it can take part in it
	bool may_fade_out;
	double opacity; // of the last frame in the fade out
	struct sway_session_lock *lock;

	struct sway_output *output;

	struct wl_list link; // sway_session_lock::outputs

	struct wl_listener destroy;

	struct wlr_session_lock_surface_v1 *surface;

	// invalid if surface is NULL
	struct wl_listener surface_destroy;
	struct wl_listener surface_map;
	struct wl_listener surface_commit;
};

static bool is_covered(struct sway_session_lock_output *output) {
	return output->background->node.enabled;
}

// Clients may let the system sleep after this, so nothing of the desktop may be
// visible any more
static void send_locked_if_covered(struct sway_session_lock *lock) {
	if (lock->sent_locked || lock->abandoned) {
		return;
	}
	struct sway_session_lock_output *output;
	wl_list_for_each(output, &lock->outputs, link) {
		if (!is_covered(output)) {
			return;
		}
	}
	lock->sent_locked = true;
	wlr_session_lock_v1_send_locked(lock->lock);
}

static void cover_desktop(struct sway_session_lock_output *output) {
	wl_event_source_timer_update(output->cover_timer, 0);
	wlr_scene_node_set_enabled(&output->background->node, true);
	send_locked_if_covered(output->lock);
}

static void show_desktop(struct sway_session_lock_output *output) {
	wlr_scene_node_set_enabled(&output->background->node, false);
}

static void end_fade_out(struct sway_session_lock *lock) {
	wl_event_source_timer_update(lock->fade_out_timer, 0);
	struct sway_session_lock_output *output;
	wl_list_for_each(output, &lock->outputs, link) {
		output->may_fade_out = false;
		cover_desktop(output);
	}
	sway_log(SWAY_INFO, "The session wasn't unlocked after the lock screen faded out, "
		"covering the desktop until it is");
}

static int handle_fade_out_timer(void *data) {
	end_fade_out(data);
	return 0;
}

static void fade_out(struct sway_session_lock_output *output, double opacity) {
	struct sway_session_lock *lock = output->lock;
	if (!lock->faded_out) {
		sway_log(SWAY_INFO, "The lock screen fades out, the desktop becomes visible");
		lock->faded_out = true;
		wl_event_source_timer_update(lock->fade_out_timer, FADE_TIMEOUT_MS);
	}
	output->may_fade_out = false;
	output->opacity = opacity;
	show_desktop(output);
}

static int handle_cover_timer(void *data) {
	struct sway_session_lock_output *output = data;
	sway_log(SWAY_INFO, "The lock screen on %s takes too long, covering the desktop",
		output->output->wlr_output->name);
	cover_desktop(output);
	return 0;
}

static void handle_surface_commit(struct wl_listener *listener, void *data) {
	struct sway_session_lock_output *output =
		wl_container_of(listener, output, surface_commit);
	struct sway_session_lock *lock = output->lock;
	struct wlr_surface *surface = output->surface->surface;
	if (!surface->mapped) {
		return;
	}

	const struct wlr_alpha_modifier_surface_v1_state *alpha =
		wlr_alpha_modifier_v1_get_surface_state(surface);
	double opacity = alpha == NULL ? 1 : alpha->multiplier;

	if (!lock->sent_locked) {
		if (opacity >= 1) {
			output->may_fade_out = true;
			cover_desktop(output);
		}
	} else if (!is_covered(output)) {
		// Only ever towards the desktop: anything else isn't an unlock
		if (opacity > output->opacity) {
			end_fade_out(lock);
		}
		output->opacity = opacity;
	} else if (opacity < 1 && output->may_fade_out) {
		fade_out(output, opacity);
	} else if (opacity >= 1 && !lock->faded_out) {
		output->may_fade_out = true;
	}
}

static void focus_surface(struct sway_session_lock *lock,
		struct wlr_surface *focused) {
	lock->focused = focused;

	struct sway_seat *seat;
	wl_list_for_each(seat, &server.input->seats, link) {
		seat_set_focus_surface(seat, focused, false);
	}
}

static void refocus_output(struct sway_session_lock_output *output) {
	// Move the seat focus to another surface if one is available
	if (output->lock->focused == output->surface->surface) {
		struct wlr_surface *next_focus = NULL;

		struct sway_session_lock_output *candidate;
		wl_list_for_each(candidate, &output->lock->outputs, link) {
			if (candidate == output || !candidate->surface) {
				continue;
			}

			if (candidate->surface->surface->mapped) {
				next_focus = candidate->surface->surface;
				break;
			}
		}

		focus_surface(output->lock, next_focus);
	}
}

static void handle_surface_map(struct wl_listener *listener, void *data) {
	struct sway_session_lock_output *surf = wl_container_of(listener, surf, surface_map);
	output_drop_inherited_frame(surf->output);
	if (!is_covered(surf)) {
		// The first frame is here in time, now it has to fade in in time
		wl_event_source_timer_update(surf->cover_timer, FADE_TIMEOUT_MS);
	}
	if (surf->lock->focused == NULL) {
		focus_surface(surf->lock, surf->surface->surface);
	}
	cursor_rebase_all();
}

static void handle_surface_destroy(struct wl_listener *listener, void *data) {
	struct sway_session_lock_output *output =
		wl_container_of(listener, output, surface_destroy);
	refocus_output(output);
	cover_desktop(output);

	sway_assert(output->surface, "Trying to destroy a surface that the lock doesn't think exists");
	output->surface = NULL;
	wl_list_remove(&output->surface_destroy.link);
	wl_list_remove(&output->surface_map.link);
	wl_list_remove(&output->surface_commit.link);
}

static void lock_output_reconfigure(struct sway_session_lock_output *output) {
	int width = output->output->width;
	int height = output->output->height;

	wlr_scene_rect_set_size(output->background, width, height);

	if (output->surface) {
		wlr_session_lock_surface_v1_configure(output->surface, width, height);
	}
}

void arrange_locks(void) {
	if (server.session_lock.lock == NULL) {
		return;
	}

	struct sway_session_lock_output *lock_output;
	wl_list_for_each(lock_output, &server.session_lock.lock->outputs, link) {
		struct sway_output *output = lock_output->output;
		if (output->enabled) {
			// The transaction does this too, but it may wait for clients first
			struct wlr_scene_node *node = &output->layers.session_lock->node;
			wlr_scene_node_reparent(node, root->layers.session_lock);
			wlr_scene_node_set_position(node, output->lx, output->ly);
		}
		lock_output_reconfigure(lock_output);
	}
}

struct wlr_scene_rect *session_lock_cover_area(int x, int y, int width, int height) {
	if (server.session_lock.lock == NULL) {
		return NULL;
	}
	struct wlr_scene_rect *rect = wlr_scene_rect_create(root->layers.session_lock,
		width, height, (float[4]){ 0.f, 0.f, 0.f, 1.f });
	// Better no sway than the desktop of a locked session
	if (rect == NULL) {
		sway_log(SWAY_ERROR, "aborting: failed to cover an output while locked");
		abort();
	}
	wlr_scene_node_set_position(&rect->node, x, y);
	// Not over lock screens that are there already
	wlr_scene_node_lower_to_bottom(&rect->node);
	return rect;
}

static void handle_new_surface(struct wl_listener *listener, void *data) {
	struct sway_session_lock *lock = wl_container_of(listener, lock, new_surface);
	struct wlr_session_lock_surface_v1 *lock_surface = data;
	struct sway_output *output = lock_surface->output->data;

	sway_log(SWAY_DEBUG, "new lock layer surface");

	struct sway_session_lock_output *current_lock_output, *lock_output = NULL;
	wl_list_for_each(current_lock_output, &lock->outputs, link) {
		if (current_lock_output->output == output) {
			lock_output = current_lock_output;
			break;
		}
	}
	sway_assert(lock_output, "Couldn't find output to lock");
	sway_assert(!lock_output->surface, "Tried to reassign a surface to an existing output");

	lock_output->surface = lock_surface;
	lock_output->may_fade_out = false;

	wlr_scene_subsurface_tree_create(lock_output->tree, lock_surface->surface);

	lock_output->surface_destroy.notify = handle_surface_destroy;
	wl_signal_add(&lock_surface->events.destroy, &lock_output->surface_destroy);
	lock_output->surface_map.notify = handle_surface_map;
	wl_signal_add(&lock_surface->surface->events.map, &lock_output->surface_map);
	lock_output->surface_commit.notify = handle_surface_commit;
	wl_signal_add(&lock_surface->surface->events.commit, &lock_output->surface_commit);

	lock_output_reconfigure(lock_output);
}

static void sway_session_lock_output_destroy(struct sway_session_lock_output *output) {
	if (output->surface) {
		refocus_output(output);
		wl_list_remove(&output->surface_destroy.link);
		wl_list_remove(&output->surface_map.link);
		wl_list_remove(&output->surface_commit.link);
	}

	struct sway_session_lock *lock = output->lock;
	wl_event_source_remove(output->cover_timer);
	wl_list_remove(&output->destroy.link);
	wl_list_remove(&output->link);

	free(output);

	// It may have been the last one that wasn't covered
	if (server.session_lock.lock == lock) {
		send_locked_if_covered(lock);
	}
}

static void lock_node_handle_destroy(struct wl_listener *listener, void *data) {
	struct sway_session_lock_output *output =
		wl_container_of(listener, output, destroy);
	sway_session_lock_output_destroy(output);
}

static struct sway_session_lock_output *session_lock_output_create(
		struct sway_session_lock *lock, struct sway_output *output) {
	struct sway_session_lock_output *lock_output = calloc(1, sizeof(*lock_output));
	if (!lock_output) {
		sway_log(SWAY_ERROR, "failed to allocate a session lock output");
		return NULL;
	}

	struct wlr_scene_tree *tree = wlr_scene_tree_create(output->layers.session_lock);
	if (!tree) {
		sway_log(SWAY_ERROR, "failed to allocate a session lock output scene tree");
		free(lock_output);
		return NULL;
	}

	struct wlr_scene_rect *background = wlr_scene_rect_create(tree, 0, 0, (float[4]){
		lock->abandoned ? 1.f : 0.f,
		0.f,
		0.f,
		1.f,
	});
	if (!background) {
		sway_log(SWAY_ERROR, "failed to allocate a session lock output scene background");
		wlr_scene_node_destroy(&tree->node);
		free(lock_output);
		return NULL;
	}

	lock_output->cover_timer = wl_event_loop_add_timer(server.wl_event_loop,
		handle_cover_timer, lock_output);
	if (!lock_output->cover_timer) {
		sway_log(SWAY_ERROR, "failed to allocate a session lock output timer");
		wlr_scene_node_destroy(&tree->node);
		free(lock_output);
		return NULL;
	}

	lock_output->output = output;
	lock_output->tree = tree;
	lock_output->background = background;
	lock_output->lock = lock;

	lock_output->destroy.notify = lock_node_handle_destroy;
	wl_signal_add(&tree->node.events.destroy, &lock_output->destroy);

	lock_output_reconfigure(lock_output);

	wl_list_insert(&lock->outputs, &lock_output->link);

	return lock_output;
}

static void sway_session_lock_destroy(struct sway_session_lock* lock) {
	lock->sent_locked = true; // too late for it
	struct sway_session_lock_output *lock_output, *tmp_lock_output;
	wl_list_for_each_safe(lock_output, tmp_lock_output, &lock->outputs, link) {
		// destroying the node will also destroy the whole lock output
		wlr_scene_node_destroy(&lock_output->tree->node);
	}

	if (server.session_lock.lock == lock) {
		server.session_lock.lock = NULL;
	}
	wl_event_source_remove(lock->fade_out_timer);

	if (!lock->abandoned) {
		wl_list_remove(&lock->destroy.link);
		wl_list_remove(&lock->unlock.link);
		wl_list_remove(&lock->new_surface.link);
	}

	free(lock);
}

static void handle_unlock(struct wl_listener *listener, void *data) {
	struct sway_session_lock *lock = wl_container_of(listener, lock, unlock);
	sway_log(SWAY_DEBUG, "session unlocked");

	sway_session_lock_destroy(lock);

	struct sway_seat *seat;
	wl_list_for_each(seat, &server.input->seats, link) {
		// copied from seat_set_focus_layer -- deduplicate?
		struct sway_node *previous = seat_get_focus_inactive(seat, &root->node);
		if (previous) {
			// Hack to get seat to re-focus the return value of get_focus
			seat_set_focus(seat, NULL);
			seat_set_focus(seat, previous);
		}
	}

	// Triggers a refocus of the topmost surface layer if necessary
	// TODO: Make layer surface focus per-output based on cursor position
	for (int i = 0; i < root->outputs->length; ++i) {
		struct sway_output *output = root->outputs->items[i];
		arrange_layers(output);
	}

	// Views are now visible, so check if we need to activate inhibition again.
	sway_idle_inhibit_v1_check_active();

	transaction_commit_dirty();
}

static void handle_abandon(struct wl_listener *listener, void *data) {
	struct sway_session_lock *lock = wl_container_of(listener, lock, destroy);
	sway_log(SWAY_INFO, "session lock abandoned");

	lock->abandoned = true;
	wl_event_source_timer_update(lock->fade_out_timer, 0);
	struct sway_session_lock_output *lock_output;
	wl_list_for_each(lock_output, &lock->outputs, link) {
		lock_output->may_fade_out = false;
		cover_desktop(lock_output);
		wlr_scene_rect_set_color(lock_output->background,
			(float[4]){ 1.f, 0.f, 0.f, 1.f });
	}

	wl_list_remove(&lock->destroy.link);
	wl_list_remove(&lock->unlock.link);
	wl_list_remove(&lock->new_surface.link);
}

static void handle_session_lock(struct wl_listener *listener, void *data) {
	struct wlr_session_lock_v1 *lock = data;
	struct wl_client *client = wl_resource_get_client(lock->resource);

	// It isn't offered to others, but the rules can change after they got it
	if (!permissions_client_may_lock(client)) {
		sway_log(SWAY_ERROR, "This program may not lock the session");
		wlr_session_lock_v1_destroy(lock);
		return;
	}

	bool was_locked = server.session_lock.lock != NULL;
	if (was_locked) {
		if (server.session_lock.lock->abandoned) {
			sway_log(SWAY_INFO, "Replacing abandoned lock");
			sway_session_lock_destroy(server.session_lock.lock);
		} else {
			sway_log(SWAY_ERROR, "Cannot lock an already locked session");
			wlr_session_lock_v1_destroy(lock);
			return;
		}
	}

	struct sway_session_lock *sway_lock = calloc(1, sizeof(*sway_lock));
	if (!sway_lock) {
		sway_log(SWAY_ERROR, "failed to allocate a session lock object");
		wlr_session_lock_v1_destroy(lock);
		return;
	}

	sway_lock->fade_out_timer = wl_event_loop_add_timer(server.wl_event_loop,
		handle_fade_out_timer, sway_lock);
	if (!sway_lock->fade_out_timer) {
		sway_log(SWAY_ERROR, "failed to allocate a session lock timer");
		free(sway_lock);
		wlr_session_lock_v1_destroy(lock);
		return;
	}

	sway_lock->lock = lock;
	wl_list_init(&sway_lock->outputs);

	sway_log(SWAY_DEBUG, "session locked");

	struct sway_seat *seat;
	wl_list_for_each(seat, &server.input->seats, link) {
		seat_unfocus_unless_client(seat, client);
	}

	struct sway_output *output;
	wl_list_for_each(output, &root->all_outputs, link) {
		sway_session_lock_add_output(sway_lock, output);
	}

	sway_lock->new_surface.notify = handle_new_surface;
	wl_signal_add(&lock->events.new_surface, &sway_lock->new_surface);
	sway_lock->unlock.notify = handle_unlock;
	wl_signal_add(&lock->events.unlock, &sway_lock->unlock);
	sway_lock->destroy.notify = handle_abandon;
	wl_signal_add(&lock->events.destroy, &sway_lock->destroy);

	server.session_lock.lock = sway_lock;

	// Not if it was locked already, and not on an output that is connected later
	struct sway_session_lock_output *lock_output;
	wl_list_for_each(lock_output, &sway_lock->outputs, link) {
		if (!was_locked && lock_output->output->wlr_output->enabled) {
			show_desktop(lock_output);
			wl_event_source_timer_update(lock_output->cover_timer, FIRST_FRAME_TIMEOUT_MS);
		}
	}
	send_locked_if_covered(sway_lock);

	// The lock screen covers everything, so check if any active inhibition got
	// deactivated due to lost visibility.
	sway_idle_inhibit_v1_check_active();
}

static void handle_session_lock_destroy(struct wl_listener *listener, void *data) {
	// if the server shuts down while a lock is active, destroy the lock
	if (server.session_lock.lock) {
		sway_session_lock_destroy(server.session_lock.lock);
	}

	wl_list_remove(&server.session_lock.new_lock.link);
	wl_list_remove(&server.session_lock.manager_destroy.link);

	server.session_lock.manager = NULL;
}

void sway_session_lock_add_output(struct sway_session_lock *lock,
		struct sway_output *output) {
	struct sway_session_lock_output *lock_output =
		session_lock_output_create(lock, output);

	// if we run out of memory while trying to lock the screen, the best we
	// can do is kill the sway process. Security conscious users will have
	// the sway session fall back to a login shell.
	if (!lock_output) {
		sway_log(SWAY_ERROR, "aborting: failed to allocate a lock output");
		abort();
	}
}

bool sway_session_lock_has_surface(struct sway_session_lock *lock,
		struct wlr_surface *surface) {
	struct sway_session_lock_output *lock_output;
	wl_list_for_each(lock_output, &lock->outputs, link) {
		if (lock_output->surface && lock_output->surface->surface == surface) {
			return true;
		}
	}

	return false;
}

bool sway_session_lock_init(void) {
	server.session_lock.manager = wlr_session_lock_manager_v1_create(server.wl_display);
	if (!server.session_lock.manager) {
		sway_log(SWAY_ERROR, "Failed to create session lock manager");
		return false;
	}

	server.session_lock.new_lock.notify = handle_session_lock;
	server.session_lock.manager_destroy.notify = handle_session_lock_destroy;
	wl_signal_add(&server.session_lock.manager->events.new_lock,
		&server.session_lock.new_lock);
	wl_signal_add(&server.session_lock.manager->events.destroy,
		&server.session_lock.manager_destroy);
	return true;
}
