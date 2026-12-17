"""The lock screen fades over the desktop. Does it always end up covered, and is it never uncovered without a password?"""

import os, re, signal, subprocess, time

import lib
from lib import *


def run():
    set_rules(HIDE + ONLY_HYPRLOCK)
    start_sway()
    open_window("secret", "0000ff", 100, 100, 400, 300)
    open_window("other", "00ff00", 800, 200, 300, 200)
    configure()
    for test in (
        captures, hang, crash, bad_lock_screens, without_compositor_fade, early_unlock, typing, screen_off, reload,
        reconnected_monitor, sleep,  # last: the screen of the VM stays black after that
    ):  # fmt: skip
        part(test.__doc__)
        test()
        kill()
    check("sway is still running", lib.sway.poll() is None)


def captures():
    """Screenshots and recordings while it fades"""
    start_standby()
    recording = Recording()
    ask("SCREEN fade in")
    client = start("hyprlock-client")
    time.sleep(0.15)
    shots = [screenshot(p) for p in ("ext", "screencopy", "export", "ext", "screencopy")]
    client.wait()
    time.sleep(0.4)
    ask("SCREEN locked")
    locked = screenshot()
    time.sleep(0.2)
    ask("SCREEN fade out")
    unlock(wait=0.15)
    shots += [screenshot(p) for p in ("ext", "screencopy", "ext", "screencopy")]
    time.sleep(1.2)
    frames = recording.stop()

    between = [c for _, c in frames if not near(c[DESKTOP], DESKTOP_COLOR) and not near(c[DESKTOP], LOCK_COLOR)]
    check("it fades, with many frames in between", len(between) > 20, len(between))
    check("the hidden window is in no frame of a recording", not [c for _, c in frames if is_blue(c[HIDDEN])])
    check("nor in a screenshot, with any protocol", all(s and not is_blue(s[HIDDEN]) for s in shots), shots)
    check("the lock screen is in screenshots", all(near(c, LOCK_COLOR) for c in locked), locked)
    check("it unlocks", not is_running())


def hang():
    """hyprlock hangs in the middle of the fade"""
    start_standby()
    start("hyprlock-client")
    time.sleep(0.35)
    root("pkill -STOP -x hyprlock")
    time.sleep(1.6)
    shot = screenshot()
    check("sway covers the desktop", "takes too long" in tail("/tmp/sway.log", 10**7))
    check("nothing green is left of the window", not is_green(shot[WINDOW]), shot)
    root("pkill -CONT -x hyprlock")
    time.sleep(1.5)
    unlock()
    check("it unlocks after it goes on", not is_running())


def crash():
    """hyprlock crashes"""
    start_standby()
    recording = Recording()
    start("hyprlock-client")
    time.sleep(0.35)
    killed = time.monotonic()
    kill()
    time.sleep(1.5)
    frames = [c for shown, c in recording.stop() if shown > killed + 0.1]
    check("while it fades in: the waiting client starts a new one", is_running() and near(frames[-1][DESKTOP], LOCK_COLOR))
    check("and the desktop doesn't show in between", not [c for c in frames if is_green(c[WINDOW])])
    unlock()

    start_standby()
    start("hyprlock-client")
    time.sleep(0.35)
    root("pkill -9 hyprlock")  # the client as well
    time.sleep(0.5)
    shot = screenshot()
    check("without the client: red", near(shot[DESKTOP], RED) and near(shot[HIDDEN], RED), shot)

    recording = Recording()
    lock()
    time.sleep(0.3)
    frames = recording.stop()
    check("the next one never shows the desktop", not [c for _, c in frames if is_green(c[WINDOW])])
    unlock()
    shot = screenshot()
    check("and unlocks to the desktop", near(shot[DESKTOP], DESKTOP_COLOR), shot)

    start_standby()
    start("hyprlock-client").wait()
    time.sleep(0.2)
    unlock(wait=0.35)
    kill()
    time.sleep(0.3)
    shot = screenshot()
    check("while it fades out: red", near(shot[DESKTOP], RED), shot)
    lock()
    unlock()


def bad_lock_screens():
    """Lock screens that stay transparent"""
    set_rules(HIDE)  # so that they may lock
    for mode, limit, meaning in (
        ("nosurface", 0.5, "never draws"),
        ("glass", 1.0, "stays transparent"),
        ("glassplain", 0.1, "draws transparent pixels"),
        ("blink", None, "opaque once, then transparent for good"),
    ):
        recording = Recording()
        with open("/tmp/locker.log", "w") as log:
            locker = start(TEST + "/locker", mode, output=log)
            time.sleep(2.4)
        second = output(TEST + "/locker", "nosurface")
        frames = recording.stop()
        requested = float(re.search(r"([\d.]+) lock$", open("/tmp/locker.log").read(), re.M)[1])

        seen = [t for t, c in frames if t > requested and is_green(c[WINDOW])]
        took = max(seen, default=requested) - requested
        last = frames[-1][1]
        check(f"{meaning}: covered in the end", not is_green(last[WINDOW]), last)
        if limit:
            check(f"{meaning}: after {limit * 1000:.0f} ms at most", took < limit + 0.12, f"{took * 1000:.0f} ms")
        check(f"{meaning}: nobody else can lock over it", "refused" in second, second)
        locker.kill()
        locker.wait()
        time.sleep(0.3)
        shot = screenshot()
        check(f"{meaning}: red when it's gone", near(shot[DESKTOP], RED), shot)
        lock()
        unlock()
    set_rules(HIDE + ONLY_HYPRLOCK)


def without_compositor_fade():
    """Without compositor_fade, from a picture of the desktop"""
    configure(compositor_fade=False)
    start_standby()
    recording = Recording()
    start("hyprlock-client").wait()
    time.sleep(0.2)
    unlock()
    colors = [c[DESKTOP] for _, c in recording.stop()]
    between = [c for c in colors if not near(c, DESKTOP_COLOR) and not near(c, LOCK_COLOR)]
    check("it fades too", len(between) > 20, len(between))
    check("no black frame", not [c for c in colors if max(c) < 20])
    check("it unlocks", not is_running())
    configure()


def early_unlock():
    """Unlocked before the fade is over"""
    for delay in (0.02, 0.06, 0.15, 0.4):
        start_standby()
        client = start("hyprlock-client")
        time.sleep(delay)
        unlock(wait=0)
        client.wait()
        time.sleep(1.6)
        shot = screenshot()
        check(
            f"after {delay * 1000:.0f} ms: back at the desktop",
            not is_running() and near(shot[DESKTOP], DESKTOP_COLOR),
            shot,
        )
        kill()


def typing():
    """The password is typed while it still fades"""
    typed = lambda: open("/tmp/typed").read()
    start("foot", "-a", "term", "sh", "-c", "cat > /tmp/typed")
    time.sleep(1.5)
    start_standby()
    ask("KEY a b ret")
    time.sleep(0.6)
    check("(keys reach the terminal before)", typed() == "ab\n", typed())
    start("hyprlock-client")
    time.sleep(0.03)
    ask("KEY t e s t ret")
    time.sleep(4)
    check("it unlocks", not is_running())
    check("nothing of it reaches the terminal", typed() == "ab\n", typed())
    swaymsg('[app_id="term"] kill')


def screen_off():
    """The screen is off"""
    start_standby()
    swaymsg("output * power off", wait=0.3)
    begin = time.monotonic()
    start("hyprlock-client").wait()
    took = time.monotonic() - begin
    check("it locks anyway", took < 2.5, f"{took * 1000:.0f} ms")
    recording = Recording()
    swaymsg("output * power on", wait=1.5)
    frames = recording.stop()
    check("no desktop when it's back on", frames and not [c for _, c in frames if is_green(c[WINDOW])])
    unlock()
    check("it unlocks", not is_running())


def reload():
    """sway reload reads the permissions again"""
    swaymsg('[app_id="secret"] move position 100 100', wait=0.3)
    seen = [is_blue(screenshot()[HIDDEN])]
    for rules in (ONLY_HYPRLOCK, HIDE + ONLY_HYPRLOCK):
        set_rules(rules)
        seen.append(is_blue(screenshot()[HIDDEN]))
    check("the window is only visible without its rule", seen == [False, True, False], seen)


def reconnected_monitor():
    """A monitor that is connected while it's locked"""
    start_standby()
    start("hyprlock-client").wait()
    swaymsg("output * disable", wait=0.3)
    swaymsg("output * enable")
    recording = Recording()
    time.sleep(1.5)
    frames = recording.stop()
    check("no desktop on it", frames and not [c for _, c in frames if is_green(c[WINDOW])])
    unlock()
    shot = screenshot()
    check("it unlocks", near(shot[DESKTOP], DESKTOP_COLOR), shot)


def sleep():
    """Locked before sleep"""
    start_standby()
    # Only root can delay the sleep here, there's no login session
    client = " ".join(as_user(["hyprlock-client"]))
    subprocess.Popen(["swayidle", "-w", "before-sleep", client], env=environment, stderr=subprocess.DEVNULL)
    time.sleep(0.7)
    ask("SUSPEND")
    root("systemctl suspend")
    time.sleep(5)
    log = root("journalctl -b -k --no-pager | grep -i 'PM: suspend'").stdout
    check("it slept and woke up", "suspend exit" in log, log)
    check("it's locked", is_running())
    root("pkill swayidle")
    unlock()
