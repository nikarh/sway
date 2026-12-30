"""Are hidden windows really hidden, with every way to capture the screen?

Runs a sway of its own, without a screen but with the GPU, and reads the colors of
the test windows in what it hands out. Needs root, for the permissions file. See
run.sh.
"""

import ctypes, json, os, subprocess as sp, time, shutil, sys, collections, signal, threading

BUILD = os.environ.get("BUILD", "/build")
SWAY = BUILD + "/sway/sway"
MSG = BUILD + "/swaymsg/swaymsg"
CAP = "/usr/local/bin/capture"
WIN = "/usr/local/bin/window"
LAYER = "/usr/local/bin/layer"
BLUR = "/usr/local/bin/blur"
ETC = "/etc/sway/permissions"
RED, MAG, GRN = (255, 0, 0), (255, 0, 255), (0, 255, 0)
ok = bad = 0


def check(name, cond, info=""):
    global ok, bad
    ok += bool(cond)
    bad += not cond
    print(
        ("ok    " if cond else "FAIL  ") + name + (f"   {info}" if not cond or "-v" in sys.argv else ""),
        flush=True,
    )


RT = "/tmp/rt"


def user(cmd, env={}, **k):
    e = {
        "XDG_RUNTIME_DIR": RT,
        "HOME": "/tmp/home",
        "PATH": f"/usr/bin:{BUILD}/swaynag:{BUILD}/swaybar",
        # For a build with sanitizers
        **{k: v for k, v in os.environ.items() if k.endswith("SAN_OPTIONS")},
        **env,
    }
    return dict(args=["setpriv", "--reuid", "1000", "--regid", "1000", "--clear-groups", *cmd], env=e, **k)


def rules(text, mode=0o644, owner=0):
    os.makedirs("/etc/sway", exist_ok=True)
    if text is None:
        if os.path.exists(ETC):
            os.unlink(ETC)
        return
    open(ETC, "w").write(text)
    os.chmod(ETC, mode)
    os.chown(ETC, owner, owner)


def x11_sockets():
    """Xwayland's sockets, once they are there: sway may need longer for them than for its own"""
    for _ in range(30):
        if os.path.isdir("/tmp/.X11-unix") and os.listdir("/tmp/.X11-unix"):
            return os.listdir("/tmp/.X11-unix")
        time.sleep(0.1)
    return []


class Sway:
    def __init__(s, cfg="", env={}, debug=False):
        shutil.rmtree("/tmp/.X11-unix", ignore_errors=True)
        shutil.rmtree(RT, ignore_errors=True)
        os.makedirs(RT)
        os.chown(RT, 1000, 1000)
        os.chmod(RT, 0o700)
        os.makedirs("/tmp/home", exist_ok=True)
        os.chown("/tmp/home", 1000, 1000)
        open("/tmp/cfg", "w").write(
            'xwayland enable\noutput * mode --custom 1280x800 bg #204060 solid_color\nfor_window [app_id=".*"] floating enable, border none\nfor_window [class=".*"] floating enable, border none\nno_focus [app_id="cover"]\n'
            + cfg
        )
        s.log = open("/tmp/sway.log", "w")
        s.p = sp.Popen(
            **user(
                [SWAY, "-d" if debug else "-V", "-c", "/tmp/cfg"],
                {
                    "WLR_BACKENDS": "headless",
                    "WLR_LIBINPUT_NO_DEVICES": "1",
                    "WLR_RENDER_DRM_DEVICE": "/dev/dri/renderD128",
                    **env,
                },
                stdout=s.log,
                stderr=s.log,
            )
        )
        for _ in range(80):
            time.sleep(0.1)
            l = [f for f in os.listdir(RT) if f.startswith("wayland-") and not f.endswith("lock")]
            i = [f for f in os.listdir(RT) if f.startswith("sway-ipc")]
            if l and i:
                break
        else:
            print(open("/tmp/sway.log").read()[-3000:])
            sys.exit("sway did not start")
        s.env = {
            "WAYLAND_DISPLAY": l[0],
            "SWAYSOCK": RT + "/" + i[0],
            "DISPLAY": ":" + max(x11_sockets(), default="X0")[1:],
        }
        time.sleep(0.5)
        s.kids = []

    def msg(s, *a):
        r = sp.run(**user([MSG, *a], s.env, capture_output=True, text=True))
        time.sleep(0.25)
        return r.stdout + r.stderr

    def run(s, *a, **k):
        p = sp.Popen(**user(list(a), s.env, stdout=sp.DEVNULL, stderr=sp.DEVNULL))
        s.kids.append(p)
        time.sleep(0.5)
        return p

    def cap(s, how, kind="shm"):
        f = "/tmp/out.ppm"
        if os.path.exists(f):
            os.unlink(f)
        os.close(os.open(f, os.O_CREAT | os.O_WRONLY))
        os.chown(f, 1000, 1000)
        r = sp.run(
            **user(
                [CAP, how, kind, f],
                s.env,
                capture_output=True,
                text=True,
            )
        )
        if r.returncode:
            return None, (r.returncode, r.stdout + r.stderr)
        b = open(f, "rb").read()
        hd, b = b.split(b"\n", 1)
        return collections.Counter(zip(b[0::3], b[1::3], b[2::3])), hd

    def image(s, how="ext"):
        """The capture as (width, height, rgb bytes), or None"""
        c, hd = s.cap(how)
        if c is None:
            return None
        _, w, h, _ = hd.split()
        return int(w), int(h), open("/tmp/out.ppm", "rb").read().split(b"\n", 1)[1]

    def stop(s):
        for k in s.kids:
            k.kill()
        s.p.terminate()
        s.p.wait(10)
        return s.p.returncode


def n(c, color, tol=6):
    return sum(v for k, v in c.items() if all(abs(a - b) <= tol for a, b in zip(k, color))) if c else -1


HIDE = "window org.keepassxc.KeePassXC { deny capture }\n"
METHODS = [
    ("screencopy", "shm"),
    ("screencopy", "dmabuf"),
    ("ext", "shm"),
    ("ext", "dmabuf"),
    ("export", "dmabuf"),
]


def windows(s):
    s.run(WIN, "org.keepassxc.KeePassXC", "ff0000", "ff00ff")
    s.msg('[app_id="org.keepassxc.KeePassXC"] resize set 400 300, move position 100 100')
    s.run(WIN, "cover", "00ff00")
    s.msg('[app_id="cover"] resize set 200 100, move position 50 80')


which = [a for a in sys.argv[1:] if not a.startswith("-")]


def without_rules(s):
    rules(None)
    s.msg("reload")
    time.sleep(0.7)
    c, _ = s.cap("ext")
    rules(HIDE)
    s.msg("reload")
    time.sleep(0.7)
    return c


def there(s, what):
    t = without_rules(s)
    check(
        f"({what}: the window is there)",
        n(t, RED) > 10000 and (n(t, MAG) > 1000 or "menu" not in what),
        t and t.most_common(4),
    )


def part(name):
    r = not which or name in which
    if r:
        print("\n# " + name, flush=True)
    return r


class Live:
    """A capture that goes on, in one session: the frames so far, and the last one"""

    def __init__(s, sway, app, f):
        s.f = f
        if os.path.exists(f):
            os.unlink(f)
        os.chmod(os.path.dirname(f), 0o1777)
        s.p = sp.Popen(**user([CAP, "window:" + app, "shm", f, "0"], sway.env, stdout=sp.PIPE, text=True))
        s.frames = []
        threading.Thread(target=lambda: s.frames.extend(s.p.stdout), daemon=True).start()

    def wait(s, n, secs=2):
        for _ in range(int(secs * 20)):
            if len(s.frames) >= n:
                return True
            time.sleep(0.05)
        return False

    def colors(s):
        b = open(s.f, "rb").read().split(b"\n", 1)[1]
        return collections.Counter(zip(b[0::3], b[1::3], b[2::3]))

    def stop(s):
        s.p.kill()
        s.p.wait()

    def ended(s, secs=3):
        """Its exit code once it ended by itself, and what it printed last"""
        try:
            s.p.wait(secs)
        except sp.TimeoutExpired:
            s.stop()
        time.sleep(0.1)
        return s.p.returncode, [l.strip() for l in s.frames if not l.startswith("frame")]


if part("methods"):
    for title, cfg in (
        ("plain", ""),
        ("scale 1.5", "output * scale 1.5\n"),
        ("rotated 90", "output * transform 90\n"),
        ("flipped, scale 1.25", "output * transform flipped-270 scale 1.25\n"),
    ):
        rules(None)
        s = Sway(cfg)
        windows(s)
        base = {}
        for m in METHODS:
            c, i = s.cap(*m)
            base[m] = c
            check(
                f"{title}: {m[0]}/{m[1]} sees all windows without rules",
                n(c, RED) > 10000 and n(c, MAG) > 1000 and n(c, GRN) > 10000,
                (i, c and c.most_common(5)),
            )
        rules(HIDE)
        s.msg("reload")
        time.sleep(0.7)
        for m in METHODS:
            c, i = s.cap(*m)
            check(
                f"{title}: {m[0]}/{m[1]} hides the window and its menu, not what covers it",
                c
                and n(c, RED) == 0
                and n(c, MAG) == 0
                and abs(n(c, GRN) - n(base[m], GRN)) < 150
                and n(c, (0, 0, 0)) >= n(base[m], RED) + n(base[m], MAG) - 400,
                (i, c and c.most_common(6), base[m] and base[m].most_common(5)),
            )
        c, i = s.cap("window:org.keepassxc.KeePassXC")
        check(
            f"{title}: a capture of only that window is empty",
            c is None or n(c, RED) + n(c, MAG) == 0,
            (i, c and c.most_common(4)),
        )
        c, i = s.cap("window:cover")
        check(f"{title}: a capture of another window works", n(c, GRN) > 10000, (i, c and c.most_common(4)))
        check(f"{title}: sway exits cleanly", s.stop() == 0)
if part("states"):
    rules(HIDE)
    s = Sway()
    windows(s)
    s.msg('[app_id="org.keepassxc.KeePassXC"] fullscreen enable')
    time.sleep(0.4)
    there(s, "fullscreen")
    for m in METHODS:
        c, i = s.cap(*m)
        check(
            f"fullscreen: {m[0]}/{m[1]}", c is None or n(c, RED) + n(c, MAG) == 0, (i, c and c.most_common(5))
        )
    s.msg('[app_id="org.keepassxc.KeePassXC"] fullscreen disable')
    s.msg('[app_id="org.keepassxc.KeePassXC"] opacity 0.5')
    time.sleep(0.3)
    t = without_rules(s)
    check("(half transparent: the window is there)", n(t, (143, 32, 48)) > 10000, t and t.most_common(4))
    c, i = s.cap("ext")
    check(
        "half transparent: nothing of it left",
        c and not [k for k, v in c.items() if k[0] > 60],
        (c and c.most_common(5)),
    )
    s.msg('[app_id="org.keepassxc.KeePassXC"] opacity 1, floating disable')
    s.msg('[app_id="org.keepassxc.KeePassXC"] border normal')
    time.sleep(0.3)
    there(s, "tiled")
    c, i = s.cap("screencopy")
    check(
        "tiled: the window is hidden, its titlebar is not",
        n(c, RED) == 0 and n(c, (40, 85, 119), 3) + n(c, (34, 34, 34), 3) > 10000,
        (c and c.most_common(5)),
    )
    s.msg('[app_id="org.keepassxc.KeePassXC"] layout tabbed')
    s.msg("workspace 2")
    c, i = s.cap("ext")
    check("on another workspace: no black box either", n(c, (0, 0, 0)) < 2000, (c and c.most_common(5)))
    s.msg("workspace 1")
    leaks = 0
    frames = 0
    p = None
    for k in range(12):
        p = sp.Popen(
            **user(
                [
                    MSG,
                    '[app_id="org.keepassxc.KeePassXC"] floating toggle, resize set %d %d'
                    % (300 + k * 20, 250 + k * 15),
                ],
                s.env,
                stdout=sp.DEVNULL,
            )
        )
        for _ in range(3):
            c, i = s.cap("ext")
            if c:
                frames += 1
                leaks += n(c, RED) + n(c, MAG) > 0
        p.wait()
    check(f"while it is resized: {frames} captures", frames > 20 and leaks == 0, leaks)
    there(s, "after resizing")
    s.msg('[app_id="org.keepassxc.KeePassXC"] kill')
    check("sway exits cleanly", s.stop() == 0)
if part("transparent"):
    rules(HIDE)
    s = Sway()
    s.run(WIN, "org.keepassxc.KeePassXC", "ff0000")
    s.msg('[app_id="org.keepassxc.KeePassXC"] resize set 400 300, move position 100 100')
    s.run("env", "ALPHA=1", WIN, "glass", "00ff00")
    s.msg('[app_id="glass"] resize set 300 200, move position 150 150')
    t = without_rules(s)
    c, i = s.cap("ext")
    check("(seen through another window)", [k for k in t if k[0] > 90 and k[1] > 90], t.most_common(4))
    check(
        "nothing shines through a transparent window above it",
        not [k for k in c if k[0] > 60],
        c.most_common(4),
    )
    s.stop()
if part("layers"):
    BLUE, YEL, CYAN, ORA = (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 128, 0)
    LAYERS = HIDE + "layer notifications {\n    deny capture\n}\n"

    def layers_seen(c):
        return [n(c, x) for x in (BLUE, YEL, CYAN, ORA)]

    rules(LAYERS)
    s = Sway()
    windows(s)
    s.run(LAYER, "notifications", "700", "50", "0000ff", "ffff00")
    s.run(LAYER, "bar-panels", "700", "450", "00ffff", "ff8000")
    time.sleep(0.5)
    base = {}
    for m in METHODS:
        rules(None)
        s.msg("reload")
        time.sleep(0.5)
        base[m], i = s.cap(*m)
        check(
            f"{m[0]}/{m[1]}: (without rules all layer surfaces and popups are there)",
            all(v > 10000 for v in layers_seen(base[m])),
            (i, base[m] and base[m].most_common(6)),
        )
        rules(LAYERS)
        s.msg("reload")
        time.sleep(0.5)
        c, i = s.cap(*m)
        seen = layers_seen(c)
        check(
            f"{m[0]}/{m[1]}: hides the layer surface \"notifications\" and its popup, not \"bar-panels\"",
            c
            and seen[0] == 0
            and seen[1] == 0
            and abs(seen[2] - n(base[m], CYAN)) < 150
            and abs(seen[3] - n(base[m], ORA)) < 150
            and n(c, RED) == 0
            and n(c, (0, 0, 0)) >= n(base[m], BLUE) + n(base[m], YEL) + n(base[m], RED) - 400,
            (i, c and c.most_common(8)),
        )
    s.stop()
    rules(LAYERS)
    s = Sway()
    s.run(LAYER, "notifications", "700", "50", "0000ff", "ffff00")
    s.run(LAYER, "bar-panels", "700", "450", "00ffff", "ff8000")
    time.sleep(0.5)
    c, i = s.cap("ext")
    seen = layers_seen(c)
    check(
        "a layer surface that appears after the rules are read",
        seen[0] + seen[1] == 0 and seen[2] > 10000 and seen[3] > 10000,
        (c and c.most_common(6)),
    )
    check("sway exits cleanly", s.stop() == 0)
if part("x11"):
    rules("window Secretx11 { deny capture }\n")
    s = Sway()
    s.run("xmessage", "-name", "secretx11", "-bg", "red", "-fg", "red", "-geometry", "300x200+50+50", "hello")
    time.sleep(1)
    t = s.msg("-t", "get_tree")
    cls = [l.split('"')[3] for l in t.splitlines() if '"class"' in l]
    c, i = s.cap("ext")
    before = n(c, RED)
    rules(f"window {cls[0] if cls else 'x'} {{ deny capture }}")
    s.msg("reload")
    time.sleep(0.6)
    c, i = s.cap("ext")
    check(f"an X11 window by its class {cls}", before > 5000 and n(c, RED) == 0, (before, n(c, RED)))
    check("sway exits cleanly", s.stop() == 0)
if part("cheats"):
    rules(HIDE)
    s = Sway()
    windows(s)
    open("/tmp/home/.p", "w").write("window x {}\n")
    s.msg("include /tmp/home/.p")
    s.msg("reload")
    time.sleep(0.5)
    c, i = s.cap("ext")
    check("reload from a program of the user changes nothing", n(c, RED) == 0)
    r = s.msg("window org.keepassxc.KeePassXC { allow capture }")
    check("the rules are not sway commands", "nknown" in r, r)
    try:
        r = sp.run(
            **user(
                ["sh", "-c", "echo > /etc/sway/permissions || mv /etc/sway/permissions /etc/sway/p"],
                capture_output=True,
                text=True,
            )
        )
        check("the user cannot write the file", open(ETC).read() == HIDE)
    except FileNotFoundError:
        check("the user cannot write the file", False)
    check("sway exits cleanly", s.stop() == 0)
if part("blur"):
    # Stripes 4 px wide behind a transparent layer surface at 100,100 of 400x250 that asks for
    # blur inset 30 px from its edges. Blurred, the stripes are gray.
    def px(img, x, y):
        w, h, b = img
        return tuple(b[(y * w + x) * 3 : (y * w + x) * 3 + 3])

    def area(img, x1, y1, x2, y2):
        return [px(img, x, y) for y in range(y1, y2) for x in range(x1, x2)]

    def gray(p):
        return all(abs(c - 128) <= 24 for c in p)

    def stripes(ps):
        return all(p in ((0, 0, 0), (255, 255, 255)) for p in ps)

    def blurs(s):
        return open("/tmp/sway.log").read().count("Blurring ")

    inside = {}
    rules(None)
    for r in ("gles2", "vulkan"):
        s = Sway("for_window [app_id=gl] floating enable, border none, move position 700 450\n",
                 {"WLR_RENDERER": r}, debug=True)
        if "Failed to create renderer" in open("/tmp/sway.log").read():
            check(f"{r}: renderer", False, "no renderer")
            s.stop()
            continue
        caps = sp.run(**user([BLUR, "caps"], s.env, capture_output=True, text=True)).stdout.strip()
        check(f"{r}: blur is offered", caps == "caps 1", caps)
        s.run(BLUR, "pattern")
        s.run(BLUR, "glass", "glass", "100", "100", "400", "250", "30")
        time.sleep(0.5)
        img = s.image()
        inner = area(img, 140, 140, 460, 310)
        inside[r] = inner
        check(f"{r}: behind the region, blurred", all(gray(p) for p in inner), set(inner) - {(128,) * 3})
        check(f"{r}: the rest of the surface, sharp", stripes(area(img, 102, 102, 128, 348)))
        check(f"{r}: outside of the surface, sharp", stripes(area(img, 600, 100, 700, 300)))

        n0 = blurs(s)
        time.sleep(1.5)
        check(f"{r}: a still screen redoes no blur", n0 > 0 and blurs(s) == n0, (n0, blurs(s)))

        s.run(WIN, "red", "ff0000")
        s.msg("[app_id=red] resize set 100 100, move position 150 150")
        time.sleep(0.3)
        img = s.image()
        r_, g_, b_ = px(img, 200, 200)
        check(f"{r}: a window behind it is blurred in", blurs(s) > n0 and r_ > g_ + 40, (px(img, 200, 200), blurs(s), n0))

        s.run(BLUR, "window", "gl", "200", "100", "0")
        time.sleep(0.3)
        img = s.image()
        check(f"{r}: a window that asks for blur gets it", all(gray(p) for p in area(img, 720, 470, 880, 530)), px(img, 800, 500))
        s.msg("[app_id=gl] blur disable")
        img = s.image()
        check(f"{r}: blur disable, for a window", stripes(area(img, 720, 470, 880, 530)))

        s.msg("blur layer glass disable")
        img = s.image()
        check(f"{r}: blur layer, for a namespace", stripes(area(img, 300, 260, 460, 310)))
        s.msg("blur layer glass enable")
        s.msg("blur passes 0")
        img = s.image()
        check(f"{r}: blur passes 0 turns it off", stripes(area(img, 300, 260, 460, 310)))
        s.msg("blur passes 3")
        img = s.image()
        on = area(img, 300, 260, 460, 310)
        check(f"{r}: and back on", all(gray(p) for p in on), set(on) - {(128,) * 3})

        # A hidden window: a blur that reaches it would show its colors in captures
        rules(HIDE)
        s.msg("reload")
        time.sleep(0.5)
        s.run(WIN, "org.keepassxc.KeePassXC", "ff0000")
        s.msg('[app_id="org.keepassxc.KeePassXC"] resize set 100 100, move position 900 150')
        img = s.image()
        check(f"{r}: a hidden window far from a blur changes nothing", gray(px(img, 300, 200)), px(img, 300, 200))
        s.msg('[app_id="org.keepassxc.KeePassXC"] move position 30 360')
        img = s.image()
        check(f"{r}: a blur that reaches a hidden window is black in captures",
              px(img, 300, 200) == (0, 0, 0) and px(img, 200, 300) == (0, 0, 0), (px(img, 300, 200), px(img, 200, 300)))
        rules(None)
        s.stop()

    if len(inside) == 2:
        d = max(max(abs(a - b) for a, b in zip(p, q)) for p, q in zip(inside["gles2"], inside["vulkan"]))
        check("gles2 and vulkan blur the same", d <= 2, d)

    s = Sway("", {"WLR_RENDERER": "pixman"})
    caps = sp.run(**user([BLUR, "caps"], s.env, capture_output=True, text=True)).stdout.strip()
    check("pixman: no blur offered", caps == "caps 0", caps)
    s.stop()

if part("offscreen"):
    # A window on a workspace that isn't shown: its first frame comes from what it last drew,
    # later changes come too, and it gets frame callbacks while it is captured, only then.
    BLUE = (0, 0, 255)

    def callbacks():
        try:
            return int(open("/tmp/frames").read())
        except (OSError, ValueError):
            return 0

    rules(HIDE)
    os.makedirs("/tmp/live", exist_ok=True)
    if os.path.exists("/tmp/frames"):
        os.unlink("/tmp/frames")
    open("/tmp/frames", "w").close()
    os.chown("/tmp/frames", 1000, 1000)
    s = Sway("output * mode --custom 1280x800@60Hz\nassign [app_id=born] workspace 3\n")
    s.msg("workspace 2")
    still = s.run("env", "SWITCH=0000ff", WIN, "still", "ff0000")
    s.run("env", "FRAMES=/tmp/frames", WIN, "video", "00ff00")
    s.run(WIN, "org.keepassxc.KeePassXC", "ff0000")
    time.sleep(0.3)
    s.msg("workspace 1")
    s.run(WIN, "born", "ff0000")

    for app in ("still", "born"):
        c, i = s.cap("window:" + app)
        check(f"{app}: the first frame, without showing the window", n(c, RED) > 30000, (i, c and c.most_common(3)))

    a = Live(s, "still", "/tmp/live/a.ppm")
    check("a capture that goes on: its first frame", a.wait(1), a.frames)
    c, i = s.cap("window:still")
    check("a second capture of it at the same time: its first frame too", n(c, RED) > 30000, (i, c and c.most_common(3)))
    b = Live(s, "still", "/tmp/live/b.ppm")
    check("and a third one, that goes on", b.wait(1), b.frames)
    k = len(a.frames)
    still.send_signal(signal.SIGUSR1)
    check(
        "a change of the window reaches both",
        a.wait(k + 1) and b.wait(2) and n(a.colors(), BLUE) > 30000 and n(b.colors(), BLUE) > 30000,
        (a.frames[-2:], b.frames[-2:]),
    )
    k = len(a.frames) + len(b.frames)
    time.sleep(1)
    check("then nothing more while it stays as it is", len(a.frames) + len(b.frames) == k, (a.frames, b.frames))
    a.stop()
    b.stop()

    c0 = callbacks()
    time.sleep(1)
    check("a window that draws all the time draws nothing while not shown", callbacks() == c0, (c0, callbacks()))
    v = Live(s, "video", "/tmp/live/v.ppm")
    v.wait(1)
    time.sleep(1)
    v.stop()
    got, frames = callbacks() - c0, len(v.frames)
    check(
        f"while it is captured: {got} frame callbacks, at the pace of the capture ({frames} frames)",
        got > 20 and abs(got - frames) <= 3 and n(v.colors(), GRN) > 30000,
        (got, frames),
    )
    c0 = callbacks()
    time.sleep(1)
    check("and none once the capture stopped", callbacks() - c0 <= 1, (c0, callbacks()))

    c, i = s.cap("window:org.keepassxc.KeePassXC")
    check("a hidden window there: still nothing of it", c is None or n(c, RED) == 0, (i, c and c.most_common(3)))
    h = Live(s, "org.keepassxc.KeePassXC", "/tmp/live/h.ppm")
    time.sleep(0.5)
    c, i = s.cap("window:org.keepassxc.KeePassXC")
    h.stop()
    check(
        "nor in two captures at once",
        (not h.frames or n(h.colors(), RED) == 0) and (c is None or n(c, RED) == 0),
        (h.frames, i, c and c.most_common(3)),
    )
    check("sway exits cleanly", s.stop() == 0)
if part("closed"):
    # A window that is closed while it is captured: sway goes on, and each capture is told
    # that it ended, also a frame it was waiting for.
    os.makedirs("/tmp/live", exist_ok=True)

    def alive(s):
        return s.p.poll() is None and '"human_readable"' in s.msg("-t", "get_version")

    def why(s):
        return open("/tmp/sway.log").read().splitlines()[-2:]

    def close(s, app):
        s.msg(f'[app_id="{app}"] kill')

    def stopped(name, s, *lives, failed=False):
        ends = [l.ended() for l in lives]
        check(
            f"{name}: " + ("each capture is" if len(lives) > 1 else "the capture is") + " told it ended",
            all(e[0] == 3 and e[1][-1:] == ["stopped"] and (not failed or "failed 2" in e[1]) for e in ends),
            ends,
        )
        check(f"{name}: sway goes on", alive(s), why(s))
        check(f"{name}: sway exits cleanly", s.stop() == 0, why(s))

    rules(None)
    s = Sway()
    s.run("env", "FRAMES=/tmp/live/frames", WIN, "gone", "ff0000")
    a = Live(s, "gone", "/tmp/live/a.ppm")
    a.wait(5)
    close(s, "gone")
    stopped("on the screen, while it draws", s, a)

    s = Sway()
    s.msg("workspace 2")
    s.run(WIN, "gone", "ff0000")
    s.msg("workspace 1")
    a = Live(s, "gone", "/tmp/live/a.ppm")
    a.wait(1)
    close(s, "gone")
    stopped("on a workspace that isn't shown", s, a)

    s = Sway()
    s.run(WIN, "gone", "ff0000")
    a = Live(s, "gone", "/tmp/live/a.ppm")
    a.wait(1)
    b = Live(s, "gone", "/tmp/live/b.ppm")
    b.wait(1)
    close(s, "gone")
    stopped("two captures of it", s, a, b)

    s = Sway()
    s.msg("workspace 2")
    s.run(WIN, "gone", "ff0000")
    s.msg("workspace 1")
    a = Live(s, "gone", "/tmp/live/a.ppm")
    a.wait(1)
    b = Live(s, "gone", "/tmp/live/b.ppm")
    b.wait(1)
    a.stop()
    time.sleep(0.3)
    close(s, "gone")
    stopped("two captures, one stopped before", s, b)

    s = Sway()
    s.run(WIN, "gone", "ff0000")
    a = Live(s, "gone", "/tmp/live/a.ppm")
    check("(a capture of it that is stopped got a frame)", a.wait(1), a.frames)
    a.stop()
    time.sleep(0.3)
    close(s, "gone")
    time.sleep(0.5)
    check("a capture stopped, then the window closed: sway goes on", alive(s), why(s))
    check("a capture stopped, then the window closed: sway exits cleanly", s.stop() == 0, why(s))

    s = Sway()
    s.run(WIN, "gone", "ff0000")
    a = Live(s, "gone", "/tmp/live/a.ppm")
    a.wait(1)
    # The window doesn't change: the capture waits for its next frame
    time.sleep(0.5)
    close(s, "gone")
    stopped("while a frame is waited for", s, a, failed=True)
if part("file"):

    def start(text, **k):
        rules(text, **k)
        s = Sway()
        windows(s)
        c, i = s.cap("ext")
        log = open("/tmp/sway.log").read()
        return s, c, [l for l in log.splitlines() if "permissions" in l]

    for name, text, k in (
        ("the user owns it", HIDE, dict(owner=1000)),
        ("others can write it", HIDE, dict(mode=0o666)),
        ("a typo", "windw org.keepassxc.KeePassXC {\n deny capture\n}\n", {}),
        ("no }", "window a {\n deny capture\n", {}),
        ("a wrong rule", "window a {\n allow capture\n}\n", {}),
        ("a wrong rule for a layer", "layer a {\n allow lock\n}\n", {}),
        ("an exception for a program", HIDE + "program /usr/bin/hyprlock {\n allow capture\n}\n", {}),
        ("not text", "window a\0b {", {}),
    ):
        s, c, l = start(text, **k)
        check(
            f"{name}: no window is in captures, and it says why",
            c and n(c, RED) + n(c, GRN) == 0 and l,
            (c and c.most_common(3), l),
        )
        print("        " + (l[0].split("] ", 1)[-1] if l else "-"))
        if name == "a typo":
            rules(HIDE)
            s.msg("reload")
            time.sleep(0.6)
            c, i = s.cap("ext")
            check("   fixed with a reload", n(c, RED) == 0 and n(c, GRN) > 1000)
        s.stop()
    s, c, l = start(HIDE)
    rules("garbage")
    s.msg("reload")
    time.sleep(0.6)
    c, i = s.cap("ext")
    check("an error on reload keeps the rules", n(c, RED) == 0 and n(c, GRN) > 1000, c.most_common(4))
    s.stop()
    s, c, l = start(HIDE + "layer notifications {\n deny capture\n}\n")
    check("with a rule for a layer surface", n(c, RED) == 0 and n(c, GRN) > 1000 and not l, l)
    s.stop()
    s, c, l = start(HIDE + "profile hyprlock {\n allow lock\n}\n")
    check("with a rule for the lock screen", n(c, RED) == 0 and n(c, GRN) > 1000 and not l, l)
    s.stop()
    s, c, l = start(
        '# comment\n\nwindow "org.keepassxc.KeePassXC" { deny capture; } # end\nwindow b\t{\n\n  deny capture # x\n}'
    )
    check("comments, quotes, one line", n(c, RED) == 0 and n(c, GRN) > 1000 and not l, l)
    s.stop()
if part("edges"):
    # With a fractional scale the last pixels can be past the logical size, where no window is. They are black, not
    # what the buffer had before, here the red from scale 1
    rules(None)
    for width, height, scale, transform in (
        (2560, 1600, 1.4, "normal"),
        (2560, 1600, 1.4, "90"),
        (2560, 1600, 1.4, "flipped-270"),
        (2560, 1600, 1.2, "normal"),
        (3840, 2160, 1.2, "normal"),
    ):
        s = Sway(f"output * mode --custom {width}x{height} transform {transform} bg #ff0000 solid_color\n")
        s.run(WIN, "cover", "00ff00")
        for x in range(4):  # a new picture in each buffer
            s.msg(f'[app_id="cover"] move position {x * 40} 100')
        s.msg(f"output * scale {scale}")
        time.sleep(0.5)
        # wlroots calculates with floats: 3840 pixels at 1.2 are 3199
        w, h = (int(a / ctypes.c_float(scale).value) for a in (width, height))
        want = width * height - round(w * scale) * round(h * scale)
        black = []
        for x in range(6):
            s.msg(f'[app_id="cover"] move position {x * 40} 100')
            c, i = s.cap("ext")
            black.append(n(c, (0, 0, 0)))
        check(
            f"{width}x{height} at {scale}, {transform}: the {want} pixels past the end are black",
            all(b == want for b in black) and n(c, RED) > 1000000,
            (black, c and c.most_common(4)),
        )
        s.stop()
if part("reload"):
    # With output_layout external a reload leaves the screens as they are, also for a moment
    rules(None)

    def layout(s):
        r = sp.run(**user([MSG, "-rt", "get_outputs"], s.env, capture_output=True, text=True))
        return {
            o["name"]: (o["active"], o.get("scale"), o.get("transform"), *o["rect"].values(), o.get("current_mode", {}).get("width"))
            for o in json.loads(r.stdout)
        }

    def reload(s, cfg=""):
        """The layouts there were during a reload"""
        if cfg:
            open("/tmp/cfg", "a").write(cfg)
        seen = [layout(s)]
        sp.Popen(**user([MSG, "reload"], s.env, stdout=sp.DEVNULL))
        end = time.time() + 1.5
        while time.time() < end:
            l = layout(s)
            if l != seen[-1]:
                seen.append(l)
        return seen

    A, B = "HEADLESS-1", "HEADLESS-2"
    two = {"WLR_HEADLESS_OUTPUTS": "2"}
    change = f"output {A} scale 1.4 position 0 0; output {B} mode --custom 1920x1080 position 914 50 transform 90"
    for how in ("", "output_layout config\n", "output_layout external\n"):
        s = Sway(f"output {A} scale 1.2\n" + how, two)
        first = layout(s)[A][1]
        s.msg(change)
        seen = reload(s)
        keeps = "external" in how
        check(f"{how.strip() or 'the default'}: a reload {'keeps' if keeps else 'resets'} the layout",
              abs(first - 1.2) < 0.01 and (len(seen) == 1) == keeps and abs(seen[0][A][1] - 1.4) < 0.01, seen)
        s.stop()

    s = Sway("output_layout external\n", two)
    ident = {o["name"]: f'{o["make"]} {o["model"]} {o["serial"]}'
             for o in json.loads(sp.run(**user([MSG, "-rt", "get_outputs"], s.env, capture_output=True, text=True)).stdout)}
    s.msg(change)
    seen = reload(s)
    check("a change that isn't in the config stays", len(seen) == 1, seen)
    seen = reload(s, f'output "{ident[A]}" scale 2 position 300 300 transform 180\noutput * scale 3 mode --custom 800x600\n')
    check("what is added to the config for it doesn't count, by identifier and for all", len(seen) == 1, seen)
    seen = reload(s)
    check("a second reload", len(seen) == 1, seen)
    s.msg(f"output {A} scale 1")
    check("swaymsg output still works", layout(s)[A][1] == 1, layout(s))
    s.msg("output * bg #ff0000 solid_color")
    reload(s, "output * bg #0000ff solid_color\n")
    c, i = s.cap("ext")
    check("the wallpaper comes from the config", n(c, (0, 0, 255)) > 100000 and n(c, RED) == 0, c and c.most_common(3))
    s.msg(f"output {B} disable")
    seen = reload(s)
    check("a disabled screen stays disabled", len(seen) == 1 and not seen[0][B][0], seen)
    s.stop()

    s = Sway("output_layout external\n", two)
    seen = reload(s, f"output {A} scale 2 position 300 300 transform 90 mode --custom 800x600\noutput {B} disable\n")
    check("nor for screens nothing was set for", len(seen) == 1, seen)
    s.stop()
    s = Sway(f"output {A} scale 2 position 10 20\noutput_layout external\n", two)
    check("sway starts with what the config says", layout(s)[A][1] == 2 and layout(s)[A][3:5] == (10, 20), layout(s))
    s.stop()
    s = Sway("")
    reload(s, "output_layout shikane\n")
    check("a wrong word is an error", "Expected 'output_layout config|external'" in open("/tmp/sway.log").read())
    s.stop()
if part("outputs"):
    # What shikane or kanshi sets counts at once, also for a screen the config names by its identifier
    rules(None)
    A, B = "HEADLESS-1", "HEADLESS-2"
    two = {"WLR_HEADLESS_OUTPUTS": "2"}

    def outputs(s):
        r = sp.run(**user([MSG, "-rt", "get_outputs"], s.env, capture_output=True, text=True))
        return {o["name"]: o for o in json.loads(r.stdout)}

    s = Sway("", two)
    ident = {k: f'{o["make"]} {o["model"]} {o["serial"]}' for k, o in outputs(s).items()}
    s.stop()
    for how, name in (("nothing", None), ("its name", A), ("its identifier", ident[A]), ("*", "*")):
        s = Sway(f'output "{name}" scale 1.25 position 0 0\n' if name else "", two)
        r = sp.run(**user(["wlr-randr", "--output", A, "--scale", "1.6", "--pos", "0,0",
                           "--output", B, "--scale", "1", "--pos", "800,0"], s.env, capture_output=True, text=True))
        for when in ("at once", "after another change"):
            o = outputs(s)
            check(f"the config has the scale for {how}: the program's counts {when}, no screens overlap",
                  r.returncode == 0 and abs(o[A]["scale"] - 1.6) < 0.01 and o[A]["rect"]["width"] == 800
                  and o[B]["rect"]["x"] == 800, (r.stderr, {k: (v["scale"], v["rect"]) for k, v in o.items()}))
            s.msg(f"output {B} max_render_time 1")
        s.stop()
print(f"\n{ok} passed, {bad} failed")
sys.exit(bad > 0)
