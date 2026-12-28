"""Starts sway and hyprlock as a user would, and looks at the screen."""

import os, re, shutil, subprocess, time

TEST = "/opt/test"
RUNTIME = "/run/me"
PERMISSIONS = "/etc/sway/permissions"
CONFIG = "/home/me/.config/hypr/hyprlock.conf"

# Where the tests look at the screen: in the window that is hidden from captures, at the bare desktop, in a normal window
POINTS = ["300,250", "1000,600", "950,300"]
HIDDEN, DESKTOP, WINDOW = 0, 1, 2
DESKTOP_COLOR, LOCK_COLOR, RED = (0x20, 0x40, 0x60), (0x46, 0x35, 0x23), (255, 0, 0)

HIDE = "window secret {\n    deny capture\n}\n"
ONLY_HYPRLOCK = "profile hyprlock {\n    allow lock\n}\n"

environment = {
    "XDG_RUNTIME_DIR": RUNTIME,
    "XDG_SESSION_TYPE": "wayland",
    "HOME": "/home/me",
    "USER": "me",
    "LOGNAME": "me",
    "LANG": "C.UTF-8",
    "PATH": "/usr/bin",
    "LIBSEAT_BACKEND": "seatd",
    # The mount command uses the old system calls, which AppArmor can tell apart
    "LIBMOUNT_FORCE_MOUNT2": "always",
}
profile = None  # of the session, None without AppArmor
sway = None


def ask(*what):
    """Asks host.py for something"""
    print("@@", *what, flush=True)


def check(name, ok, info=""):
    info = str(info).replace("\n", " | ")
    print(("ok    " if ok else "FAIL  ") + name + (f"   [{info[-300:]}]" if info else ""), flush=True)


def part(name):
    print("\n# " + name, flush=True)


def tail(path, size=2000):
    return open(path, errors="replace").read()[-size:] if os.path.exists(path) else ""


def load_profiles(expected):
    global profile
    # A profile can need the name of the user
    if os.path.isdir("/etc/apparmor.d/own"):
        open("/etc/apparmor.d/own/user", "w").write("@{me}=me\n")
    if not expected:
        return
    r = root("apparmor_parser --replace --skip-cache /etc/apparmor.own.d")
    check("the AppArmor profiles load", r.returncode == 0, r.stdout)
    unit = open("/etc/systemd/system/greetd.service.d/apparmor.conf").read()
    profile = re.search(r"^AppArmorProfile=-?(\S+)", unit, re.M)[1]


# Programs


def root(command):
    return subprocess.run(command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def as_user(command, confined=True):
    confine = ["aa-exec", "-p", profile, "--"] if profile and confined else []
    return [*confine, "setpriv", "--reuid", "me", "--regid", "me", "--init-groups", *command]


def start(*command, output=subprocess.DEVNULL, env={}):
    return subprocess.Popen(
        as_user(command), env={**environment, **env}, stdout=output, stderr=subprocess.STDOUT
    )


def output(*command, confined=True):
    """Runs it and returns what it prints"""
    return subprocess.run(
        as_user(command, confined), env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        errors="replace",
    ).stdout  # fmt: skip


def shell(command, confined=True):
    return output("bash", "-c", command, confined=confined)


def swaymsg(command, wait=0.0):
    output("swaymsg", command)
    time.sleep(wait)


def set_rules(text):
    """Sway reads them at its start or with a reload"""
    open(PERMISSIONS, "w").write(text)
    if sway:
        swaymsg("reload", wait=0.8)


def start_sway():
    global sway
    start_seatd()
    shutil.rmtree(RUNTIME, ignore_errors=True)
    os.makedirs(RUNTIME, 0o700)
    shutil.chown(RUNTIME, "me", "me")
    open("/tmp/sway.conf", "w").write(
        "xwayland disable\n"
        "output * bg #204060 solid_color\n"
        "default_border none\n"
        'for_window [app_id=".*"] floating enable, border none\n'
        "seat seat0 hide_cursor 100\n"
    )
    process = start("sway", "-d", "-c", "/tmp/sway.conf", output=open("/tmp/sway.log", "w"))
    for _ in range(100):
        time.sleep(0.1)
        files = os.listdir(RUNTIME)
        displays = [f for f in files if re.fullmatch(r"wayland-\d+", f)]
        sockets = [f for f in files if f.startswith("sway-ipc")]
        if displays and sockets:
            break
    else:
        raise RuntimeError("sway didn't start")
    environment["WAYLAND_DISPLAY"] = displays[0]
    environment["SWAYSOCK"] = f"{RUNTIME}/{sockets[0]}"
    sway = process
    time.sleep(1)


def start_seatd():
    subprocess.Popen(["seatd", "-u", "me"], stderr=subprocess.DEVNULL)
    time.sleep(0.5)


def open_window(app_id, color, x, y, width, height):
    start(TEST + "/window", app_id, color)
    time.sleep(0.5)
    swaymsg(f'[app_id="{app_id}"] resize set {width} {height}, move position {x} {y}')


# The lock screen


def configure(fade=8, compositor_fade=True):
    """fade is in tenths of a second"""
    text = open(TEST + "/hyprlock.conf").read()
    text = text.replace("COMPOSITOR_FADE", str(compositor_fade).lower()).replace("FADE", str(fade))
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    open(CONFIG, "w").write(text)
    root("chown -R me:me /home/me")


def start_standby():
    """hyprlock that waits for hyprlock-client"""
    process = start("hyprlock", "--standby", output=open("/tmp/standby.log", "w"))
    for _ in range(100):
        time.sleep(0.05)
        if "Standing by" in tail("/tmp/standby.log", 100000):
            break
    else:
        raise RuntimeError("hyprlock doesn't stand by: " + tail("/tmp/standby.log"))
    time.sleep(0.6)
    return process


def lock():
    """Returns once it's locked"""
    start("hyprlock", "--daemonize").wait()


def unlock(wait=1.5):
    """Root may do that"""
    root("pkill -USR1 -x hyprlock")
    time.sleep(wait)


def is_running(program="hyprlock"):
    return root(f"pgrep -r R,S,D,T -x {program}").returncode == 0


def kill(program="hyprlock"):
    root(f"pkill -9 -x {program}")
    time.sleep(0.2)


# The screen


def near(a, b, tolerance=8):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def is_blue(color):
    """The hidden window, also half covered"""
    return color[2] > color[0] + 40 and color[2] > color[1] + 40


def is_green(color):
    """The normal window, also half covered"""
    return color[1] > color[0] + 20 and color[1] > color[2] + 20


def screenshot(protocol="ext"):
    """The colors at POINTS, as a program gets them"""
    path = "/tmp/screenshot.ppm"
    root(f"rm -f {path}")
    output(TEST + "/capture", protocol, "shm", path)
    if not os.path.exists(path):
        return None
    header, pixels = open(path, "rb").read().split(b"\n", 1)
    width = int(header.split()[1])
    points = [map(int, p.split(",")) for p in POINTS]
    return [tuple(pixels[(y * width + x) * 3 :][:3]) for x, y in points]


class Recording:
    """Every frame, as a program gets them: (time, colors at POINTS)"""

    def __init__(self, output=None, points=POINTS):
        self.path = f"/tmp/recording-{output or 'first'}"
        self.points = points
        self.process = start(
            TEST + "/watch", *([output] if output else []), *points, output=open(self.path, "w")
        )
        time.sleep(0.25)

    def stop(self):
        self.process.kill()
        self.process.wait()
        frames = []
        for line in open(self.path):
            shown, *colors = line.split()
            if len(colors) == len(self.points):
                frames.append((float(shown), [tuple(map(int, c.split(","))) for c in colors]))
        return frames


def times_visible(frames, shows):
    """When something was visible: [(from, until)], by what `shows` says of the colors of a frame"""
    periods, since = [], None
    for shown, colors in frames:
        if shows(colors) and since is None:
            since = shown
        elif not shows(colors) and since is not None:
            periods.append((since, shown))
            since = None
    if since is not None:
        periods.append((since, float("inf")))
    return periods


def sway_log():
    return tail("/tmp/sway.log", 10**8)
