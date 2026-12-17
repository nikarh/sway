"""hyprlock as the login screen of greetd, then the session, its lock screen, and back. Twice.

With AppArmor, and as "no-apparmor" on a kernel without it.
"""

import os, time

import lib
from lib import *

SESSION = "/usr/local/bin/test-session"
# So it's known where the session is, to start programs in it
SESSION_ENV = "/tmp/session.env"


def run():
    root("systemctl mask --now plymouth-end.path; systemctl daemon-reload; systemd-tmpfiles --create")
    root("mkdir -p /var/cache/hyprlock-greeter && chown greeter:greeter /var/cache/hyprlock-greeter")
    root("usermod --home /var/cache/hyprlock-greeter greeter")
    root("rm -f /usr/share/wayland-sessions/* && mkdir -p /usr/share/wayland-sessions /var/lib/hyprlock-greeter")
    root("chown greeter:greeter /var/lib/hyprlock-greeter")
    open("/usr/share/wayland-sessions/test.desktop", "w").write(
        f"[Desktop Entry]\nName=Test\nExec={SESSION}\nType=Application\n"
    )
    open("/tmp/session.conf", "w").write(
        f"xwayland disable\noutput * bg #204060 solid_color\nexec sh -c 'env > {SESSION_ENV}'\n"
    )
    open(SESSION, "w").write("#!/bin/sh\nexec sway -c /tmp/session.conf\n")
    os.chmod(SESSION, 0o755)
    configure()
    for name in ("The first login", "The second login"):
        part(name)
        login()


def find(user, program):
    return root(f"pgrep -u {user} -x {program} | head -n 1").stdout.strip()


def profile_of(pid):
    try:
        return open(f"/proc/{pid}/attr/current").read().strip()
    except OSError:  # no AppArmor
        return None


def wait_for(condition, seconds=12):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.1)
    return condition()


def login():
    root(f"rm -f {SESSION_ENV}; systemctl restart greetd")
    greeter = wait_for(lambda: find("greeter", "hyprlock"))
    time.sleep(2)
    check("the login screen is there", greeter and find("greeter", "hyprlock") == greeter)
    if lib.profile:
        check("in the profile of hyprlock", profile_of(greeter) == "hyprlock (enforce)", profile_of(greeter))
    shaders = root("find /var/cache/hyprlock-greeter/.cache -type f | wc -l").stdout.strip()
    check("it keeps its shaders", int(shaders) > 0 or not lib.profile, shaders)

    ask("KEY x ret")
    time.sleep(4)
    check("a wrong password doesn't log in", find("greeter", "hyprlock") and not find("me", "sway"))
    ask("KEY t e s t ret")
    check("the right one does", wait_for(lambda: find("me", "sway") and os.path.exists(SESSION_ENV)))
    time.sleep(1.5)
    check("the login screen is gone", not find("greeter", "hyprlock") and not find("greeter", "sway"))
    if lib.profile:
        label = profile_of(find("me", "sway"))
        check("the session is in its profile", label == f"{lib.profile} (enforce)", label)

    for line in open(SESSION_ENV).read().splitlines():
        name, _, value = line.partition("=")
        if name in ("WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "SWAYSOCK"):
            environment[name] = value
    lock()
    time.sleep(0.5)
    check("the session locks", find("me", "hyprlock"))
    ask("KEY t e s t ret")
    time.sleep(2.5)
    check("and unlocks with the password", not find("me", "hyprlock"))
    swaymsg("exit", wait=1)
