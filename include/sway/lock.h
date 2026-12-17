#ifndef _SWAY_LOCK_H
#define _SWAY_LOCK_H

struct wlr_scene_rect;

void arrange_locks(void);

/**
 * Covers an area for a frame that is drawn before its output has a place in the
 * layout, and so before the lock screen covers it. Returns NULL if the session isn't
 * locked. The caller destroys it once the frame is drawn.
 */
struct wlr_scene_rect *session_lock_cover_area(int x, int y, int width, int height);

#endif
