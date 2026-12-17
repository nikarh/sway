sway-permissions(5)

# NAME

sway-permissions - what programs may do with the windows of others

# SYNOPSIS

/etc/sway/permissions

# DESCRIPTION

Every program of a user can change the sway config of that user and reload it, so
the config can't hold rules for these programs. They are in a file that only
root can change. Its place can't be configured, and nothing in the config can
weaken it. Without the file there are no rules.

It's read when sway starts and with *reload*. If it has an error, the previous
rules stay in use. If it has one when sway starts, captures don't show any
window until it's fixed. The same goes for a file that others than root can
change.

# SYNTAX

	```
	# The passwords stay out of screenshots and shared screens
	window org.keepassxc.KeePassXC {
		deny capture
	}

	# Fades from a picture of the desktop, so it needs all of it
	program /usr/bin/hyprlock {
		allow capture
	}
	```

Rules end with the line or a semicolon, comments start with #. A name with
spaces goes in double quotes.

*window* <name> { deny capture }
	Windows with this app_id, or this class for an X11 program, are black in
	screenshots, recordings and shared screens. That includes their menus, and
	captures of only that window. What covers the window stays visible, unless it
	is transparent. The titlebar that sway draws isn't hidden. *swaymsg -t get_tree* lists the names.

*program* <path> { allow capture }
	This program sees the hidden windows. Its own windows are hidden from all
	other programs, as they may show what it has captured.

	The program has to be setgid, with a group that no user is in and no other
	program has. Otherwise it's refused: any program could start it with code of
	its own in it. For _/usr/bin/hyprlock_:

		```
		groupadd --system hyprlock
		chown root:hyprlock /usr/bin/hyprlock
		chmod 2755 /usr/bin/hyprlock
		```

	Only do this for a program that is written for it. It must not load code
	that its environment or its config points to while it has the group or the
	connection to sway.

# SEE ALSO

*sway*(5)
