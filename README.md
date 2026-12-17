# sway

**[English][en]** - [عربي][ar] - [Azərbaycanca][az] - [Česky][cs] - [Deutsch][de] - [Dansk][dk] - [Español][es] - [Français][fr] - [ქართული][ge] - [Ελληνικά][gr] - [हिन्दी][hi] - [Magyar][hu] - [فارسی][ir] - [Italiano][it] - [日本語][ja] - [한국어][ko] - [Nederlands][nl] - [Norsk][no] - [Polski][pl] - [Português][pt] - [Română][ro] - [Русский][ru] - [Српски][sr] - [Svenska][sv] - [Türkçe][tr] - [Українська][uk] - [中文-简体][zh-CN] - [中文-繁體][zh-TW]

sway is an [i3]-compatible [Wayland] compositor. Read the [FAQ]. Join the
[IRC channel] \(#sway on irc.libera.chat).

## This fork

[sway](https://github.com/swaywm/sway) that takes over the screen without a flicker: from the boot splash to the login
screen, and from the login screen to the desktop. `main` is the latest sway release with my commits on top, not
upstream's `master`, which needs an unreleased wlroots.

**Why:** sway's first frame is always black, because the wallpaper comes from `swaybg`, which can only connect once
sway is running. So there was a black flash after every login.

It also turned the screen off and on again when it started right after the boot splash. wlroots lowers the connector's
`max bpc` from the kernel's 12 to 8, and the kernel does a full modeset whenever that property changes.

**What it does:** at startup sway takes over the picture that is still on the screen, from the login screen or the boot
splash. It stays above everything until a lock screen, which a login screen can be, has drawn its first frame. Without
one it fades out once the wallpaper is there, or after 2 seconds. If an output changes its size meanwhile, as kanshi or
shikane do right after the start, the fade pauses until the wallpaper is redrawn.

The mouse pointer only shows up once it's used. It used to appear over that picture as soon as sway started.

`swaymsg reload` also finds fonts that were installed or removed since sway started. The titlebars used to keep the
replacement font until the next login.

`env_file` sets variables for the programs sway starts, and not for sway itself. A login script like `~/.profile` runs
before sway, so any program that can edit it can replace sway at the next login. This file is only read: the login can
start sway without running anything from home, and the programs still get their variables.

| In the config | |
|---|---|
| `env_file <path>` | variables for the programs sway starts, one `NAME=value` per line. Read at the start and with every reload |
| `inherited_frame_fade <ms>` | how long the fade takes, 600 by default, 0 to switch without one |
| `inherited_frame_timeout <ms>` | how long to wait for the wallpaper, 2000 by default. A login screen needs more: its client has to start before the splash fades |

**What it needs:** the previous picture has to survive until sway starts. The kernel replaces it with its console, once
nothing has the GPU open any more or text is printed to the console. A service that keeps `/dev/dri/renderD128` open
prevents the first, sending sway's output to the journal (`systemd-cat sway`) the second.

Plymouth's picture goes away when plymouthd exits, also with `--retain-splash`. So run `plymouth deactivate` before
sway, and `plymouth quit --retain-splash` from an `exec` in sway's config or after it (as root): by then sway has drawn
its first frame.

**wlroots:** built in, from `subprojects/wlroots.wrap`, with one patch in `subprojects/packagefiles`: an output that is
already on keeps its `max bpc` until it's turned off. Without the subproject (`meson subprojects download`),
sway builds with the system's wlroots, and the screen goes off for a moment after the boot splash.

**Installing on Arch:** `sway-nikarh-git` from [my pacman repository](https://github.com/nikarh/arch-repo).

**Syncing with upstream:** for a new release, `1.13` here, the commits are rebased onto it, so `main` is force-pushed.
`revision` in `subprojects/wlroots.wrap` needs an update for every wlroots release too, it doesn't come with the
system's package.

```sh
git fetch --tags upstream
git rebase --onto 1.13 1.12 main
git push --force-with-lease origin main
```

## Release Signatures

Releases are signed with [E88F5E48] and published [on GitHub][GitHub releases].

## Installation

### From Packages

Sway is available in many distributions. Try installing the "sway" package for
yours.

### Compiling from Source

Check out [this wiki page][Development setup] if you want to build the HEAD of
sway and wlroots for testing or development.

Install dependencies:

* meson \*
* [wlroots]
* wayland
* wayland-protocols \*
* pcre2
* json-c
* pango
* cairo
* gdk-pixbuf2 (optional: additional image formats for system tray)
* [swaybg] (optional: wallpaper)
* [scdoc] (optional: man pages) \*
* git (optional: version info) \*

_\* Compile-time dep_

Run these commands:

    meson setup build/
    ninja -C build/
    sudo ninja -C build/ install

## Configuration

If you already use i3, then copy your i3 config to `~/.config/sway/config` and
it'll work out of the box. Otherwise, copy the sample configuration file to
`~/.config/sway/config`. It is usually located at `/etc/sway/config`.
Run `man 5 sway` for information on the configuration.

## Running

Run `sway` from a TTY or from a display manager.

[en]: https://github.com/swaywm/sway#readme
[ar]: README.ar.md
[az]: README.az.md
[cs]: README.cs.md
[de]: README.de.md
[dk]: README.dk.md
[es]: README.es.md
[fr]: README.fr.md
[ge]: README.ge.md
[gr]: README.gr.md
[hi]: README.hi.md
[hu]: README.hu.md
[ir]: README.ir.md
[it]: README.it.md
[ja]: README.ja.md
[ko]: README.ko.md
[nl]: README.nl.md
[no]: README.no.md
[pl]: README.pl.md
[pt]: README.pt.md
[ro]: README.ro.md
[ru]: README.ru.md
[sr]: README.sr.md
[sv]: README.sv.md
[tr]: README.tr.md
[uk]: README.uk.md
[zh-CN]: README.zh-CN.md
[zh-TW]: README.zh-TW.md
[i3]: https://i3wm.org/
[Wayland]: http://wayland.freedesktop.org/
[FAQ]: https://github.com/swaywm/sway/wiki
[IRC channel]: https://web.libera.chat/gamja/?channels=#sway
[E88F5E48]: https://keys.openpgp.org/search?q=34FF9526CFEF0E97A340E2E40FDE7BE0E88F5E48
[GitHub releases]: https://github.com/swaywm/sway/releases
[Development setup]: https://github.com/swaywm/sway/wiki/Development-Setup
[wlroots]: https://gitlab.freedesktop.org/wlroots/wlroots
[swaybg]: https://github.com/swaywm/swaybg/
[scdoc]: https://git.sr.ht/~sircmpwn/scdoc
