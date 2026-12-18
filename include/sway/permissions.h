#ifndef _SWAY_PERMISSIONS_H
#define _SWAY_PERMISSIONS_H
#include <stdbool.h>

struct sway_view;
struct sway_layer_surface;
struct wl_client;
struct wl_display;
struct swaynag_instance;

/**
 * (Re)loads the rules from SYSCONFDIR/sway/permissions. Only root can write
 * that file, so unlike the config they can't be changed by the programs they
 * are for.
 */
void permissions_load(struct swaynag_instance *swaynag);

void permissions_finish(void);

/** Remembers who connects, so it has to be there before the first client */
void permissions_init(struct wl_display *display);

/** May this client lock the session? */
bool permissions_client_may_lock(const struct wl_client *client);

/** Is this app_id or X11 class hidden from captures? */
bool permissions_hide_window(const char *app_id);

/** Is a layer surface with this namespace hidden from captures? */
bool permissions_hide_layer(const char *namespace);

/** Updates whether captures show this view */
void view_update_hidden(struct sway_view *view);

/** Updates whether captures show this layer surface and its popups */
void layer_update_hidden(struct sway_layer_surface *layer);

/** Blacks out the hidden windows in what wlroots hands to clients */
void capture_filter_init(void);

#endif
