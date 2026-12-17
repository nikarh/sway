#ifndef _SWAY_PERMISSIONS_H
#define _SWAY_PERMISSIONS_H
#include <stdbool.h>
#include <wayland-server-core.h>

struct sway_view;
struct swaynag_instance;

/**
 * (Re)loads the rules from SYSCONFDIR/sway/permissions. Only root can write
 * that file, so unlike the config they can't be changed by the programs they
 * are for.
 */
void permissions_load(struct swaynag_instance *swaynag);

void permissions_finish(void);

/** Is this app_id or X11 class hidden from captures? */
bool permissions_hide_window(const char *app_id);

/** May this client see the hidden windows in its captures? */
bool permissions_client_sees_hidden(struct wl_client *client);

/** Updates whether captures show this view */
void view_update_hidden(struct sway_view *view);

/** Blacks out the hidden windows in what wlroots hands to clients */
void capture_filter_init(void);

#endif
