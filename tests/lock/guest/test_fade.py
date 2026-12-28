"""The lock screen fades over the desktop. Does it always end up covered, and is it never uncovered without a password?"""

import json, os, re, signal, subprocess, time

import lib
from lib import *

# What sway says, both at INFO
FADES_OUT = "The lock screen fades out"
NO_RELEASE = "The session wasn't unlocked after the lock screen faded out"


def run():
    set_rules(HIDE + ONLY_HYPRLOCK)
    start_sway()
    open_window("secret", "0000ff", 100, 100, 400, 300)
    open_window("other", "00ff00", 800, 200, 300, 200)
    configure()
    for test in (
        captures, hang, hang_while_unlocking, crash, bad_lock_screens, repeated_fades, second_display, without_compositor_fade, early_unlock, typing, screen_off, reload,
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


def hang_while_unlocking():
    """hyprlock hangs in the middle of the fade out"""
    start_standby()
    start("hyprlock-client").wait()
    time.sleep(0.2)
    recording = Recording()
    log = len(sway_log())
    unlock(wait=0.35)
    root("pkill -STOP -x hyprlock")
    time.sleep(2)
    frames = recording.stop()
    seen = times_visible(frames, lambda c: is_green(c[WINDOW]))
    check("the desktop shows for a second at most", len(seen) == 1 and seen[0][1] - seen[0][0] < 1.1, seen)
    check("and is covered then", not is_green(frames[-1][1][WINDOW]), frames[-1])
    said = sway_log()[log:]
    check("sway says when it becomes visible", FADES_OUT in said)
    check("and that no release came", NO_RELEASE in said)
    root("pkill -CONT -x hyprlock")
    time.sleep(1.5)
    shot = screenshot()
    check("it unlocks after it goes on", not is_running() and near(shot[DESKTOP], DESKTOP_COLOR), shot)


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
        second = output("timeout", "3", TEST + "/locker", "nosurface")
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


class Locker:
    """clients/locker.c, which records the displays meanwhile. It's gray, so any color is the desktop"""

    def __init__(self, mode, *outputs):
        self.log = len(sway_log())
        self.recordings = [Recording(o, ["1000,600"]) for o in outputs or [None]]
        self.process = start(TEST + "/locker", mode, output=open("/tmp/locker.log", "w"))

    def stop_recording(self):
        """For each display when the desktop was visible, in seconds after `locked`"""
        frames = [r.stop() for r in self.recordings]
        said = open("/tmp/locker.log").read()
        self.requested, self.locked = (
            float(re.search(rf"([\d.]+) {what}$", said, re.M)[1]) for what in ("lock", "locked")
        )
        self.last = [f[-1][1][0] for f in frames]
        return [
            [(a - self.locked, b - self.locked) for a, b in times_visible(f, self.shows_desktop) if b > self.requested]
            for f in frames
        ]

    @staticmethod
    def shows_desktop(colors):
        return max(colors[0]) - min(colors[0]) > 5

    def unlock(self):
        self.process.send_signal(signal.SIGUSR1)
        self.process.wait()
        time.sleep(0.5)

    def said(self, what):
        return sway_log()[self.log :].count(what)


# What is on the screen when `locked` is sent is there until the next frame
A_FRAME = 0.05


def rounded(periods):
    return [[(round(a, 3), round(b, 3)) for a, b in p] for p in periods]


def repeated_fades():
    """Lock screens that show the desktop more than once"""
    set_rules(HIDE)
    for mode, limit, meaning in (
        ("repeat", 1.0, "fades out again and again"),
        ("flicker", 0.2, "the same with short fades"),
        ("remake", 0.3, "the same with a new surface"),
        ("late", 0.04, "fades in after it's locked"),
    ):
        locker = Locker(mode)
        time.sleep(5)
        (seen,) = locker.stop_recording()
        after = [p for p in seen if p[1] > A_FRAME]
        check(f"{meaning}: the desktop shows once after `locked`", len(after) == 1, rounded([seen]))
        longest = max((b - a for a, b in after), default=0)
        check(f"{meaning}: for {limit * 1000:.0f} ms at most", longest < limit + 0.08, f"{longest * 1000:.0f} ms")
        check(f"{meaning}: sway says so once", locker.said(FADES_OUT) == 1, locker.said(FADES_OUT))
        check(f"{meaning}: and once that it's covered again", locker.said(NO_RELEASE) == 1, locker.said(NO_RELEASE))
        locker.unlock()
        shot = screenshot()
        check(f"{meaning}: it can still unlock", near(shot[DESKTOP], DESKTOP_COLOR), shot)
        client = Locker("blink")
        time.sleep(1.8)
        (seen,) = client.stop_recording()
        check(f"{meaning}: the next lock may fade out again", len([p for p in seen if p[1] > A_FRAME]) == 1, rounded([seen]))
        client.unlock()
    set_rules(HIDE + ONLY_HYPRLOCK)


def outputs():
    return [o["name"] for o in json.loads(output("swaymsg", "-r", "-t", "get_outputs"))]


def connect_display(wait=1.5):
    before = outputs()
    swaymsg("create_output", wait=wait)
    (new,) = set(outputs()) - set(before)
    return new


def both_fade(name, client, unlock, *displays):
    """A real lock screen on two displays"""
    log = len(sway_log())
    recordings = [Recording(d, ["1000,600"]) for d in displays]
    start(client).wait()
    time.sleep(1.2)
    unlock()
    time.sleep(1.5)
    for display, recording in zip(displays, recordings):
        blues = [c[0][2] for _, c in recording.stop()]
        locked = blues.index(min(blues))
        steps = [abs(a - b) for a, b in zip(blues, blues[1:])]
        partly = [sum(min(blues) + 4 < b < 92 for b in part) for part in (blues[:locked], blues[locked:])]
        check(f"{name} fades in and out on {display}", min(partly) > 10 and blues[-1] == 96, partly)
        check(f"{name}: without a jump", max(steps) < 20, max(steps))
    said = sway_log()[log:]
    check(f"{name}: sway has nothing to cover", said.count(FADES_OUT) == 1 and NO_RELEASE not in said)


def second_display():
    """With a second display"""
    set_rules(HIDE)
    first = outputs()[0]
    second = connect_display()

    configure()
    start_standby()
    both_fade("hyprlock", "hyprlock-client", unlock, first, second)

    locker = Locker("uneven", first, second)
    time.sleep(3)
    seen = locker.stop_recording()
    before = [p for p in seen[1] if p[0] < 0]
    check("one that is covered stays so while the other one fades in", len(before) == 1, rounded(seen))
    check("and that is when its first frame came", before and before[0][1] < -0.6, rounded(seen))
    locker.unlock()

    locker = Locker("repeat", first, second)
    time.sleep(4.5)
    seen = locker.stop_recording()
    after = [[p for p in s if p[1] > A_FRAME] for s in seen]
    check("both fade out once", [len(p) for p in after] == [1, 1], rounded(seen))
    check("at the same time", all(p and abs(p[0][0] - after[0][0][0]) < 0.1 for p in after), rounded(after))
    check("sway says so once", locker.said(FADES_OUT) == 1 and locker.said(NO_RELEASE) == 1)
    locker.unlock()
    swaymsg(f"output {second} unplug", wait=0.5)

    # The lock screen's first and only fade out was over before
    locker = Locker("repeat", first)
    time.sleep(2.2)
    second = connect_display(wait=0)
    late = Recording(second, ["1000,600"])
    time.sleep(4)
    frames = late.stop()
    seen = times_visible(frames, locker.shows_desktop)
    check("one connected after the fade out never shows the desktop", frames and not seen, seen)
    check("(the lock screen is on it)", any(near(c[0], (128, 128, 128)) for _, c in frames), frames[-1:])
    locker.stop_recording()
    locker.unlock()
    swaymsg(f"output {second} unplug", wait=0.5)

    # And while it still fades in
    locker = Locker("uneven", first)
    second = connect_display(wait=0)
    late = Recording(second, ["1000,600"])
    time.sleep(2.5)
    frames = late.stop()
    locker.stop_recording()
    seen = [p for p in times_visible(frames, locker.shows_desktop) if p[0] < locker.locked]
    started = frames[0][0] - locker.locked
    check("nor one connected in the fade in, before `locked`", started < 0 and not seen, (started, seen))
    locker.unlock()
    swaymsg(f"output {second} unplug", wait=0.5)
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
