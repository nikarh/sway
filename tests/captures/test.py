"""Are hidden windows really hidden, with every way to capture the screen?

Runs a sway of its own, without a screen but with the GPU, and reads the colors of
the test windows in what it hands out. Needs root, for the permissions file. See
run.sh.
"""

import os, subprocess as sp, time, shutil, sys, collections, signal

BUILD = os.environ.get("BUILD", "/build")
SWAY = BUILD + "/sway/sway"
MSG = BUILD + "/swaymsg/swaymsg"
CAP = "/usr/local/bin/capture"
WIN = "/usr/local/bin/window"
ETC = "/etc/sway/permissions"
RED, MAG, GRN, BLU = (255, 0, 0), (255, 0, 255), (0, 255, 0), (0, 0, 255)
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


class Sway:
    def __init__(s, cfg="", env={}):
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
                [SWAY, "-V", "-c", "/tmp/cfg"],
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
            "DISPLAY": ":" + max(os.listdir("/tmp/.X11-unix"), default="X0")[1:],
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

    def cap(s, how, kind="shm", prog=CAP, env={}):
        f = "/tmp/out.ppm"
        if os.path.exists(f):
            os.unlink(f)
        os.close(os.open(f, os.O_CREAT | os.O_WRONLY))
        os.chown(f, 1000, 1000)
        r = sp.run(
            **user(
                ["env", *[f"{k}={v}" for k, v in env.items()], prog, how, kind, f],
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

    def stop(s):
        for k in s.kids:
            k.kill()
        s.p.terminate()
        s.p.wait(10)
        return s.p.returncode


def n(c, color, tol=6):
    return sum(v for k, v in c.items() if all(abs(a - b) <= tol for a, b in zip(k, color))) if c else -1


HIDE = "window org.keepassxc.KeePassXC { deny capture }\n"
TR = "/usr/local/bin/trusted"
sp.run(["groupadd", "-r", "captrust"])
shutil.copy(CAP, TR)
os.chown(TR, 0, int(sp.getoutput("getent group captrust").split(":")[2]))
os.chmod(TR, 0o2755)
ALLOW = f"program {TR} {{\n    allow capture\n}}\n"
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


def there(s, what):
    t, _ = s.cap("ext", prog=TR)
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
        rules(HIDE + ALLOW)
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
            t, i = s.cap(*m, prog=TR)
            check(
                f"{title}: {m[0]}/{m[1]} shows it to the exception",
                t and n(t, RED) == n(base[m], RED) and n(t, MAG) == n(base[m], MAG),
                (i, t and t.most_common(5)),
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
    rules(HIDE + ALLOW)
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
    t, _ = s.cap("ext", prog=TR)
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
    rules(HIDE + ALLOW)
    s = Sway()
    s.run(WIN, "org.keepassxc.KeePassXC", "ff0000")
    s.msg('[app_id="org.keepassxc.KeePassXC"] resize set 400 300, move position 100 100')
    s.run("env", "ALPHA=1", WIN, "glass", "00ff00")
    s.msg('[app_id="glass"] resize set 300 200, move position 150 150')
    t, _ = s.cap("ext", prog=TR)
    c, i = s.cap("ext")
    check("(seen through another window)", [k for k in t if k[0] > 90 and k[1] > 90], t.most_common(4))
    check(
        "nothing shines through a transparent window above it",
        not [k for k in c if k[0] > 60],
        c.most_common(4),
    )
    s.stop()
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
    rules(HIDE + ALLOW)
    s = Sway()
    windows(s)
    shutil.copy(CAP, "/tmp/trusted")
    os.chown("/tmp/trusted", 1000, 1000)
    os.chmod("/tmp/trusted", 0o755)
    c, i = s.cap("ext", prog="/tmp/trusted")
    check("a copy of the trusted program", n(c, RED) == 0, i)
    open("/tmp/evil.c", "w").write(
        '#include <stdio.h>\n#include <unistd.h>\n__attribute__((constructor)) static void x(void){FILE*f=fopen("/tmp/home/loaded","a");if(f){fprintf(f,"%d %d\\n",getgid(),getegid());fclose(f);}}\n'
    )
    sp.run(["cc", "-shared", "-fPIC", "-o", "/tmp/evil.so", "/tmp/evil.c"], check=True)
    c, i = s.cap("ext", prog=TR, env={"LD_PRELOAD": "/tmp/evil.so", "LD_LIBRARY_PATH": "/tmp"})
    check(
        "LD_PRELOAD into the trusted program is ignored",
        n(c, RED) > 0 and not os.path.exists("/tmp/home/loaded"),
    )
    c, i = s.cap("ext", prog=CAP, env={"LD_PRELOAD": "/tmp/evil.so"})
    check("(it does load into any other program)", os.path.exists("/tmp/home/loaded") and n(c, RED) == 0)
    there(s, "cheats, with menu")
    os.unlink("/tmp/out.ppm")
    r = sp.run(
        **user(
            ["setpriv", "--no-new-privs", TR, "ext", "shm", "/tmp/out.ppm"],
            s.env,
            capture_output=True,
            text=True,
        )
    )
    b = open("/tmp/out.ppm", "rb").read().split(b"\n", 1)[1]
    check(
        "without new privileges it is no exception",
        r.returncode == 0 and n(collections.Counter(zip(b[0::3], b[1::3], b[2::3])), RED) == 0,
        (r.returncode, r.stdout, r.stderr),
    )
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
        check("the user cannot write the file", open(ETC).read() == HIDE + ALLOW)
    except FileNotFoundError:
        check("the user cannot write the file", False)
    # what an exception shows itself
    shutil.copy(WIN, "/usr/local/bin/trustwin")
    os.chown("/usr/local/bin/trustwin", 0, os.stat(TR).st_gid)
    os.chmod("/usr/local/bin/trustwin", 0o2755)
    s.run("/usr/local/bin/trustwin", "lockscreen", "0000ff")
    time.sleep(0.3)
    c, i = s.cap("ext")
    t, _ = s.cap("ext", prog=TR)
    check(
        "windows of an exception are hidden from the others",
        n(c, BLU) == 0 and n(t, BLU) > 1000,
        (n(c, BLU), n(t, BLU)),
    )
    check("sway exits cleanly", s.stop() == 0)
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
    for name, prep in (
        ("not setgid", lambda: os.chmod(TR, 0o755)),
        ("a group of the user", lambda: (os.chown(TR, 0, 1000), os.chmod(TR, 0o2755))),
        ("writable by others", lambda: os.chmod(TR, 0o2757)),
    ):
        g = os.stat(TR).st_gid
        prep()
        s, c, l = start(HIDE + ALLOW)
        t, _ = s.cap("ext", prog=TR)
        check(f"exception refused: {name}", n(c, RED) == 0 and n(c, GRN) > 1000 and n(t, RED) == 0 and l, l)
        print("        " + (l[0].split("] ", 1)[-1] if l else "-"))
        s.stop()
        os.chown(TR, 0, g)
        os.chmod(TR, 0o2755)
    s, c, l = start(
        '# comment\n\nwindow "org.keepassxc.KeePassXC" { deny capture; } # end\nwindow b\t{\n\n  deny capture # x\n}'
    )
    check("comments, quotes, one line", n(c, RED) == 0 and n(c, GRN) > 1000 and not l, l)
    s.stop()
print(f"\n{ok} passed, {bad} failed")
sys.exit(bad > 0)
