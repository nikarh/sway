"""The fades of another lock screen, greetlock with fade = "compositor". Its package comes with GREETLOCK, see run.sh"""

import re, time

import lib
from lib import *
from test_fade import FADES_OUT, NO_RELEASE, both_fade, connect_display, outputs

GREETLOCK_CONFIG = "/etc/greetlock/config.toml"
BACKGROUND = (0x1E, 0x1F, 0x29)
FADE = 800


GREETER_SWAY = """\
xwayland disable
# Long, so that it shows if the picture only goes once the time is up
inherited_frame_timeout 8000
inherited_frame_fade 0
exec sh -c 'greetlock greeter || swaymsg exit'
"""
GREETER_CONFIG = """\
[animation]
greeter_fade_in = { ms = 0, curve = [0.0, 0.0, 1.0, 1.0] }

[[background]]
color = "#1e1f29"
"""
PAINT = """\
printf '\\033[?25l'
python3 -c 'open("/dev/fb0", "wb", 0).write(bytes((0, 0, 255, 0)) * 1280 * 800)'
sleep 1
exec sway -V --unsupported-gpu -c /tmp/greeter.conf
"""
GREETD = """\
[terminal]
vt = 1

[default_session]
command = "systemd-cat --identifier=greeter sh /tmp/greeter.sh"
user = "greeter"
"""


def takes_over():
    """The login screen replaces what was on the screen before sway, at once and with nothing in between"""
    root("systemd-tmpfiles --create greetlock.conf")
    open("/tmp/greeter.conf", "w").write(GREETER_SWAY)
    locker = open(GREETLOCK_CONFIG).read()
    open(GREETLOCK_CONFIG, "w").write(GREETER_CONFIG)
    open("/etc/greetd/config.toml", "w").write(GREETD)
    # Red, as a boot splash would leave its picture there. Only now, since greetd clears the console before it starts the
    # login screen. Without the blinking cursor of the console
    open("/tmp/greeter.sh", "w").write(PAINT)
    root("chmod 666 /dev/fb0")
    ask("SCREEN takeover")
    root("systemctl start greetd")
    time.sleep(5)
    ask("SCREEN takeover over")
    log = root("journalctl -b -t greeter -o cat").stdout
    check("sway keeps the picture from before it", "Inherited a" in log, log[-1500:])
    root("systemctl stop greetd")
    open(GREETLOCK_CONFIG, "w").write(locker)


def run():
    takes_over()
    set_rules(HIDE)
    text = open(GREETLOCK_CONFIG).read()
    text = re.sub(r"^fade = .*", 'fade = "compositor"', text, flags=re.M)
    fade = f"{{ ms = {FADE}, curve = [0.0, 0.0, 1.0, 1.0] }}"
    open(GREETLOCK_CONFIG, "w").write(text + f"\n[animation]\nfade_in = {fade}\nfade_out = {fade}\n")
    check("its config is fine", root("greetlock check").returncode == 0, root("greetlock check").stdout)
    root("systemd-tmpfiles --create greetlock.conf")
    start_sway()
    open_window("secret", "0000ff", 100, 100, 400, 300)
    open_window("other", "00ff00", 800, 200, 300, 200)
    for test in (fades, hangs, crashes, two_displays):
        part(test.__doc__)
        test()
        kill("greetlock")
    check("sway is still running", lib.sway.poll() is None)


def standby():
    start("greetlock", "standby", output=open("/tmp/greetlock.log", "w"))
    time.sleep(2)


def visible(frames):
    return times_visible(frames, lambda c: is_green(c[WINDOW]))


def is_locked(shot):
    return near(shot[DESKTOP], BACKGROUND) and not is_green(shot[WINDOW])


def type_password():
    ask("KEY t e s t ret")


def fades():
    """It locks and unlocks, twice"""
    standby()
    for turn in ("first", "second"):
        log = len(sway_log())
        recording = Recording()
        ask("SCREEN fade in")
        start("greetlock").wait()
        time.sleep(1.2)
        ask("SCREEN locked")
        locked = screenshot()
        time.sleep(0.2)
        check(f"{turn}: it's locked", is_locked(locked), locked)
        ask("SCREEN fade out")
        type_password()
        time.sleep(3)
        frames = recording.stop()
        seen = visible(frames)
        check(f"{turn}: the desktop shows before and after it, and not in between", len(seen) == 2, seen)
        between = [c for _, c in frames if is_green(c[WINDOW]) and not near(c[WINDOW], (0, 255, 0))]
        check(f"{turn}: with many frames of the fades", len(between) > 40, len(between))
        steps = [abs(a[1][WINDOW][1] - b[1][WINDOW][1]) for a, b in zip(frames, frames[1:])]
        check(f"{turn}: none of them black or a jump", max(steps) < 40, max(steps))
        shot = screenshot()
        check(f"{turn}: it unlocks", near(shot[DESKTOP], DESKTOP_COLOR), shot)
        said = sway_log()[log:]
        check(f"{turn}: sway says that it fades out, and has nothing to cover",
              said.count(FADES_OUT) == 1 and NO_RELEASE not in said and "takes too long" not in said)  # fmt: skip


def hangs():
    """It hangs in the middle of the fade out"""
    standby()
    start("greetlock").wait()
    time.sleep(1.2)
    recording = Recording()
    log = len(sway_log())
    type_password()
    for _ in range(300):
        time.sleep(0.01)
        if FADES_OUT in sway_log()[log:]:
            break
    time.sleep(0.2)
    root("pkill -STOP -x greetlock")
    time.sleep(2)
    frames = recording.stop()
    seen = visible(frames)
    check("the desktop shows for a second at most", len(seen) == 1 and seen[0][1] - seen[0][0] < 1.1, seen)
    check("sway says that no release came", NO_RELEASE in sway_log()[log:])
    root("pkill -CONT -x greetlock")
    time.sleep(2)
    shot = screenshot()
    check("it unlocks after it goes on", near(shot[DESKTOP], DESKTOP_COLOR), shot)


def crashes():
    """It crashes in the middle of a fade"""
    for name, unlocks in (("in", False), ("out", True)):
        process = start("greetlock")
        if unlocks:
            process.wait()
            time.sleep(1.2)
            log = len(sway_log())
            type_password()
            for _ in range(300):
                time.sleep(0.01)
                if FADES_OUT in sway_log()[log:]:
                    break
            time.sleep(0.2)
        else:
            time.sleep(0.5)
        half = screenshot()
        check(f"(the fade {name} isn't over)", is_green(half[WINDOW]), half)
        kill("greetlock")
        time.sleep(0.3)
        shot = screenshot()
        check(f"in the fade {name}: red", near(shot[DESKTOP], RED) and near(shot[WINDOW], RED), shot)
        start("greetlock").wait()
        time.sleep(1.2)
        type_password()
        time.sleep(3)
        shot = screenshot()
        check(f"in the fade {name}: the next one unlocks", near(shot[DESKTOP], DESKTOP_COLOR), shot)


def two_displays():
    """With a second display"""
    first = outputs()[0]
    second = connect_display()
    standby()
    both_fade("greetlock", "greetlock", type_password, first, second)
