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
rules stay in use. If it has one when sway starts, captures show no window and
no layer surface until it's fixed. The same goes for a file that others than
root can change.

# SYNTAX

	```
	# The passwords stay out of screenshots and shared screens
	window org.keepassxc.KeePassXC {
		deny capture
	}

	# Notifications too, which can show messages and codes
	layer notifications {
		deny capture
	}

	# Nothing else can show a lock screen and ask for the password
	profile hyprlock {
		allow lock
	}
	```

Rules end with the line or a semicolon, comments start with #. A name with
spaces goes in double quotes.

*window* <name> { deny capture }
	Windows with this app_id, or this class for an X11 program, are black in
	screenshots, recordings and shared screens. That includes their menus, and
	captures of only that window. What covers the window stays visible, unless it
	is transparent. The titlebar that sway draws isn't hidden. *swaymsg -t get_tree* lists the names.

*layer* <namespace> { deny capture }
	Layer surfaces with exactly this namespace, such as notifications, panels or
	docks, are black in screenshots, recordings and shared screens, like a window
	with *deny capture*. That includes their popups. Other layer surfaces of the
	same program stay visible. The program chooses the namespace when it creates
	the surface, and can't change it later. With *sway -d*, the log has a line
	"new layer surface: namespace ..." for each one.

*profile* <name> { allow lock }
	Only programs with this AppArmor profile can lock the session, all others don't
	get *ext_session_lock_manager_v1*. Without such a rule every program can.

	The profile has to be enforced, and has to be the only one of the program.
	Sway reads it when the program connects. The program also has to be in the mount
	namespace of sway: in one of its own, any program can put a file at the path that
	the profile belongs to.

	The profile has to keep code of others out, so switch to it with *Px*, and only
	allow *m* for files of root. Other programs must not be able to *ptrace* it.

	Programs without any profile can lock too. So there's still a lock screen when
	AppArmor is off or its profiles didn't load. The same goes for all programs when
	this file has an error at the start of sway. For the rule to have an effect, the
	programs of the session need a profile that they can't leave.

# SEE ALSO

*sway*(5)
