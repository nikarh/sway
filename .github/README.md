# sway, with my patches

This is [sway](https://github.com/swaywm/sway), the tiling Wayland compositor, with a few features I wanted for my own
desktop. Everything about sway itself is in [its README](../README.md) and its [wiki](https://github.com/swaywm/sway/wiki).
Please don't report problems with this fork there.

It's based on the latest sway **release**, now 1.12, not on upstream's `master`.

| Feature | In short |
|---|---|
| [Hidden windows](#hidden-windows) | a password manager is black in screenshots and shared screens |
| [Hidden notifications](#hidden-notifications) | the same for layer surfaces of one namespace, such as notification popups |
| [Permissions in a file of root](#permissions-in-a-file-of-root) | no program can change its own rights |
| [Only one lock screen](#only-one-lock-screen) | no other program can lock the session and ask for the password |
| [A lock screen that fades](#a-lock-screen-that-fades) | from the live desktop and back, without a screenshot |
| [Blur behind glass](#blur-behind-glass) | translucent panels and notifications blur what is behind them |
| [No flicker at the start](#no-flicker-at-the-start) | boot splash, login screen and desktop fade into each other |
| [`env_file`](#env_file) | variables for programs, without a script at the login |
| [`output_layout external`](#output_layout-external) | a reload leaves the screens as they are |
| [Small things](#small-things) | pointer, fonts, fixes from upstream |

On Arch it's `sway-nikarh-git` in [my pacman repository](https://github.com/nikarh/arch-repo).

## Hidden windows

**Why:** every program on a Wayland desktop with sway can take a screenshot whenever it likes, and nothing shows that it
did. When I share my screen, the password manager shouldn't be in the picture either.

<img src="https://raw.githubusercontent.com/nikarh/sway/media/share.webp" width="880" alt="A meeting in Chromium starts sharing the screen: the share picker shows it with KeePassXC black, and in the meeting KeePassXC and a notification popup are black too">

```
# /etc/sway/permissions
window org.keepassxc.KeePassXC {
    deny capture
}
```

The window is black in screenshots, recordings and shared screens, along with its menus. You still see it on the screen.
It works the same for all the ways to capture a screen (`wlr-screencopy`, `ext-image-copy-capture`,
`wlr-export-dmabuf`) and for a capture of only that window. The titlebar that sway draws stays visible.

A window in front of it that may be transparent is black too where they overlap, as the hidden one could shine through.

## Hidden notifications

**Why:** notifications show the beginning of messages, and sometimes a login code. They pop up whenever they like, also
while I share my screen.

```
# /etc/sway/permissions
layer notifications {
    deny capture
}
```

A layer surface (a panel, a dock, notification popups) whose namespace is exactly `notifications` is black in
screenshots, recordings and shared screens, along with its popups, the same way as a hidden window. Other layer surfaces
of the same program stay in the picture: my notifications are drawn by Quickshell, and so is the bar, in the namespaces
`bar-panels` and `bar-panels-outside`. The program picks the namespace when it creates the surface, and can't change it
afterwards. `sway -d` logs it as `new layer surface: namespace …`. The animation under
[Hidden windows](#hidden-windows) shows a popup on the screen and in a shared one.

## Permissions in a file of root

**Why:** the sway config belongs to the user, so every program of the user can edit it and reload it. Rules for programs
can't be in there.

They are in `/etc/sway/permissions`. Only root can change it, its place is fixed, and nothing in the config can weaken
it. Sway reads it at the start and with `reload`.

- Without the file, sway works like upstream's.
- If it has an error, the previous rules stay. If it has one at the start, captures show no window and no layer surface
  at all until it's fixed. Sway shows what is wrong, with the line.
- If others than root can change it, it counts as an error.

`man 5 sway-permissions` has the details.

**What it doesn't do:** a program can still start KeePassXC inside another compositor, or draw a window that looks like
it. Every program can also still read the clipboard, type and press keys. Rules for those are the next thing I want to add.

## Only one lock screen

**Why:** any program can lock the session, and what it shows then is the lock screen. Mine could be replaced by one that
looks the same and keeps the password.

```
# /etc/sway/permissions
profile hyprlock {
    allow lock
}
```

Only a program with the AppArmor profile `hyprlock` can lock the session then. The path of a program wouldn't do:

- `LD_PRELOAD` loads other code into the real one. AppArmor's `Px` prevents that.
- A program can connect to sway first and then turn into `/usr/bin/hyprlock`. So what counts is the label that the kernel
  recorded for the connection.
- In a mount namespace of its own, a program can put its own file at `/usr/bin/hyprlock` and gets the label. So sway also
  checks that the program sees the same file system as itself.

It takes a profile for the whole session too, which its programs can't leave. Programs without any profile can still
lock, so that there's a lock screen when AppArmor is off. The least that is needed:

```
# The session starts in this one, such as with AppArmorProfile=session in greetd.service and user@.service
profile session flags=(attach_disconnected) {
  /{,**} rwlkm, capability, network, unix, dbus, mount, umount, pivot_root, userns, signal, ptrace,
  /{,**} ix,
  /usr/bin/hyprlock Px -> hyprlock,
  deny ptrace trace peer=hyprlock,
  deny signal send set=(usr1) peer=hyprlock,    # unlocks it
}
profile hyprlock flags=(attach_disconnected.path=/disconnected) {
  /{,**} rwlkm, capability, network, unix, dbus, signal, ptrace,
  /{,**} px -> session,                         # the commands in its config
  /usr/bin/unix_chkpwd ix,
  deny /{[^u],u[^s],us[^r],usr[^/]}** m,        # no code from outside of /usr
}
```

**What it doesn't do:** a normal window in fullscreen can look like the lock screen. But it can't lock, so sway's key
bindings still work over it. Pressing the one that locks before typing the password brings up the real lock screen. With
`bindsym --inhibited` no window can turn it off.

## A lock screen that fades

<img src="https://raw.githubusercontent.com/nikarh/sway/media/lock.webp" width="880" alt="hyprlock fading in over the live desktop, KeePassXC included, and out again after the password">

**Why:** sway shows nothing but black as soon as it's asked to lock. A lock screen that wants to fade from the desktop has
to take a screenshot of it first, and windows that are hidden from those are black in the fade.

Here the desktop stays visible until the lock screen has drawn its first frame, and behind it for as long as it's
transparent. The lock screen sets its opacity with `wp_alpha_modifier_v1`, a standard protocol.
[My fork of hyprlock](https://github.com/nikarh/hyprlock#no-black-flash) does that with `compositor_fade`. Others
go from the desktop straight to their first frame.

It locks no later than before: from the request on, no other program gets any input. And the desktop can't stay visible:

- It's covered after 500 ms without a first frame, and after 1 s of fading, also when the lock screen hangs.
- It's covered when the lock screen crashes.
- Only then does sway report the session as locked, which is what programs wait for before sleep. From there on the lock
  screen can't fade in any more, on any monitor.
- It can fade out once for each lock, for 1 s at most. If it doesn't unlock the session by then, or gets more opaque
  again, the desktop is covered until it does. Sway logs both, at `INFO`.

What sway can't know is whether the lock screen is about to unlock when it starts to fade out: it only says so
afterwards.

## Blur behind glass

**Why:** my notifications and panels are translucent cards. Without blur, the text of the window behind them shows
through and mixes with theirs, so they had to be nearly opaque.

<img src="https://raw.githubusercontent.com/nikarh/sway/media/blur.webp" width="880" alt="A notification card over the moon, with blur, without it, and with it again while a terminal slides behind it">

A program asks for blur behind a part of its window or layer surface with `ext-background-effect-v1`, a standard
protocol. It gives the shape, such as a card with rounded corners, and sway blurs what is behind exactly that. Quickshell
does it with `BackgroundEffect.blurRegion`. Programs that don't ask get no blur.

```
blur passes 3                  # how widely: 1 to 8, 0 turns it off. The default
blur offset 3                  # the distance of the samples in each pass. The default
blur layer bar-panels disable  # none behind the layer surfaces of this namespace
for_window [app_id="foot"] blur disable
```

It's a dual Kawase blur, my own, in both renderers of wlroots, GLES2 and Vulkan, with the same shader: they look the
same. Under Vulkan it blurs in half floats, which keeps HDR content. With the pixman renderer, sway tells programs that
it can't blur, so they stay opaque.

A blur is only redone when something changed behind it, so a still screen costs nothing. A blur close enough to a window
hidden from captures would show its colors there: in screenshots, such a blur is black too.

## No flicker at the start

<img src="https://raw.githubusercontent.com/nikarh/sway/media/start.webp" width="880" alt="The login screen hands over to the desktop: with sway 1.12 there is black in between, with this fork it fades">

**Why:** sway's first frame is always black, because the wallpaper comes from `swaybg`, which can only connect once sway
is running. And the screen turned off and on when sway started after the boot splash: wlroots lowers the connector's
`max bpc`, and the kernel does a full modeset whenever that changes.

Sway takes over the picture that is on the screen, from the boot splash or the login screen. It fades out once the
wallpaper is there, or goes away when a lock screen has drawn its first frame, which a login screen can be.

```
inherited_frame_fade 600       # ms, 0 for no fade
inherited_frame_timeout 2000   # ms to wait for the wallpaper. A login screen needs more, I use 10000
```

<details>
<summary>What has to be set up for it</summary>

The previous picture has to survive until sway starts. The kernel replaces it with its console once nothing has the GPU
open any more, or when text is printed to the console. A service that keeps `/dev/dri/renderD128` open prevents the
first, sending sway's output to the journal (`systemd-cat sway`) the second.

Plymouth's picture goes away when plymouthd exits, also with `--retain-splash`. So run `plymouth deactivate` before sway,
and `plymouth quit --retain-splash` from an `exec` in sway's config or after it, as root: by then sway has drawn its
first frame.

</details>

## env_file

**Why:** variables like `EDITOR` usually come from `~/.profile`, which runs before sway. So any program that can edit it
can start something else in place of sway at the next login.

```
env_file ~/.config/session-env
```

```sh
# ~/.config/session-env
EDITOR=nvim
PATH="$HOME/.local/bin:$PATH"
```

The variables go to the programs that sway starts, and not to sway itself. The file is only read, nothing in it is
executed, and a shell can load the same one. It's read again with `reload`.

## output_layout external

**Why:** shikane or kanshi sets the scale and the position of each screen. A reload of sway's config forgets that and
goes back to what the config says, until the other program is told to do it again: every window changes its size twice.

```
output_layout external
```

A reload then leaves the connected screens as they are: on or off, mode, position, scale, rotation, adaptive sync.
Changes made with `swaymsg output` stay too. `output` commands in the config still count when sway starts and for a
screen connected later, and everything else in them, such as the wallpaper, on a reload too.

What such a program sets also counts at once, whether the config names the screen `eDP-1` or by its make, model and
serial. With the latter sway used to take the config's scale together with the program's position, so that two screens
overlapped and one showed a part of the other, until the next change.

## Small things

- **The mouse pointer shows up once it's used.** It used to appear over the boot splash as soon as sway started.
- **`reload` finds new fonts.** The titlebars kept the replacement font until the next login.
- **Fixes from upstream that aren't released yet**, mostly crashes, and two for the lock screen: an X11 menu could keep
  the keyboard, and other programs could take it while the screen was locked.
- **A monitor that is connected while the screen is locked** never shows the desktop. It could, for a moment.
- **A window that isn't on the screen can be shared.** A capture of a window that started while another one of it was
  running got no picture until the window changed. A window on a workspace that isn't shown never did: it only draws for
  the captures.

## How this fork is kept

There's a branch for each sway release, `nikarh/1.12` now. It starts at upstream's tag, then come fixes picked from
upstream's `master`, then one commit for each feature. A new release gets a new branch, and the old ones stay:

```sh
git fetch --tags upstream
git switch -c nikarh/1.13 nikarh/1.12
git rebase --onto 1.13 1.12      # leave out the fixes that are in 1.13
tests/captures/run.sh            # are hidden windows and layer surfaces still hidden?
tests/lock/run.sh                # and the lock screen, in a VM
```

The animations here are recorded from real runs in the same VM, filmed from its monitors: `tests/demo/record.sh`.

wlroots is built in, as a subproject: a release, 0.20.3 now, with the patches in `subprojects/packagefiles`. So the
system doesn't need it, and an update of the system's wlroots changes nothing here. Six of the patches are mine, the
others are fixes from its `master`, or on their way there:

| | |
|---|---|
| `wlroots-11-capture-…` | one place to filter what captures get |
| `wlroots-12-ext-background-effect-…` | the protocol for blur, from wlroots' `master` |
| `wlroots-13-render-…`, `wlroots-14-scene-…` | the blur itself |
| `wlroots-15-ext-image-capture-source-v1-scene-…` | the last frame for a capture of a window that asks for one |
| `wlroots-16-scene-clear-…` | no blinking line at the edge of a screen with a fractional scale |
| `wlroots-17-backend-drm-avoid-…` | no dropped frames while the pointer is hidden, [not merged there yet](https://gitlab.freedesktop.org/wlroots/wlroots/-/merge_requests/5454) |
| `wlroots-keep-max-bpc` | no modeset after the boot splash |

To build it, follow [upstream's instructions](../README.md#compiling-from-source), after
`meson subprojects download`. It doesn't build with the system's wlroots.
