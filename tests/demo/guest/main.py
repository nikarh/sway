"""Started by systemd in the VM: plays one scene of the recordings, named on the kernel command line (demo=<scene>).

Asks host.py for things with lines on the serial port:

    @@ RECORD / @@ STOP       keep the frames of the screen from now on / no more
    @@ KEY t e s t ret        type this
    @@ CAPTION <badge>|<text> the caption from now on, the badge may be empty
    @@ CMD <line>             a line of the console under the screen: what is run, and why things happen
    @@ CAMERA x0 y0 x1 y1     where the camera looks from now on, or "none" for the whole screen
    @@ MARK <name>            a moment to line up recordings at
    @@ END
"""

import os, re, shutil, subprocess, time, traceback

DEMO = "/opt/demo"
RUNTIME = "/run/me"
SESSION_ENV = "/tmp/session.env"
PASSWORD = "test"

environment = {
    "XDG_RUNTIME_DIR": RUNTIME,
    "XDG_SESSION_TYPE": "wayland",
    "XDG_CURRENT_DESKTOP": "sway",
    "HOME": "/home/me",
    "USER": "me",
    "LOGNAME": "me",
    "LANG": "C.UTF-8",
    "PATH": "/usr/bin",
    "LIBSEAT_BACKEND": "seatd",
}


def ask(*what):
    print("@@", *what, flush=True)


def caption(text, badge=""):
    ask("CAPTION", f"{badge}|{text}")


def cmd(line):
    ask("CMD", line)


def root(command):
    return subprocess.run(command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout


def as_user(command):
    return ["setpriv", "--reuid", "me", "--regid", "me", "--init-groups", *command]


def start(*command, env={}, stdin=None, log=None):
    return subprocess.Popen(as_user(command), env={**environment, **env}, stdin=stdin,
                            stdout=open(log, "w") if log else subprocess.DEVNULL, stderr=subprocess.STDOUT)


def run(*command, env={}):
    return subprocess.run(as_user(command), env={**environment, **env}, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True).stdout


def swaymsg(command):
    return run("swaymsg", command)


def wait_for(condition, seconds=20, what="it"):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise RuntimeError(f"waited for {what} in vain")
        time.sleep(0.1)


def window_count():
    return len(re.findall(r'"pid": \d+', run("swaymsg", "-t", "get_tree")))


def place(criteria, x, y, width, height):
    swaymsg(f"{criteria} floating enable, resize set {width} {height}, move absolute position {x} {y}")


def open_window(criteria, *command, place_at=None, env={}, stdin=None, seconds=20):
    before = window_count()
    process = start(*command, env=env, stdin=stdin, log=f"/tmp/{os.path.basename(command[0])}.log")
    wait_for(lambda: window_count() > before, seconds, command[0])
    time.sleep(0.5)
    if place_at:
        place(criteria, *place_at)
    return process


# The desktop

DESKTOP = """
xwayland disable
output * bg /usr/share/backgrounds/demo.png fill
font pango:Inter SemiBold 10
title_align center
titlebar_padding 12 7
titlebar_border_thickness 0
default_border normal 0
default_floating_border normal 0
#                       border  background text    indicator child_border
client.focused          #30313b #30313b    #f2f3f7 #30313b   #30313b
client.focused_inactive #24252d #24252d    #a3a6b8 #24252d   #24252d
client.unfocused        #24252d #24252d    #a3a6b8 #24252d   #24252d
seat seat0 hide_cursor 100
focus_follows_mouse no
for_window [app_id=".*"] floating enable
exec sh -c 'env > /tmp/session.env'
"""


def start_session(extra="", env={}):
    """Sway as a user would start it, in a D-Bus session of its own"""
    subprocess.Popen(["seatd", "-u", "me"], stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    shutil.rmtree(RUNTIME, ignore_errors=True)
    os.makedirs(RUNTIME, 0o700)
    shutil.chown(RUNTIME, "me", "me")
    root(f"rm -f {SESSION_ENV}")
    open("/tmp/sway.conf", "w").write(DESKTOP + extra)
    start("dbus-run-session", "--", "sway", "-c", "/tmp/sway.conf", env=env, log="/tmp/sway.log")
    wait_for(lambda: os.path.exists(SESSION_ENV) and "SWAYSOCK" in open(SESSION_ENV).read(), what="sway")
    for line in open(SESSION_ENV).read().splitlines():
        name, _, value = line.partition("=")
        if name in ("WAYLAND_DISPLAY", "SWAYSOCK", "DBUS_SESSION_BUS_ADDRESS"):
            environment[name] = value
    time.sleep(1)


def start_notifications(env={}):
    start("quickshell", "-p", f"{DEMO}/notifications/shell.qml", env=env, log="/tmp/quickshell.log")
    wait_for(lambda: "org.freedesktop.Notifications" in run(
        "busctl", "--user", "list", "--no-pager"), what="the notification daemon")


def notify(app, summary, body):
    cmd(f'$ notify-send -a {app} "{summary}" "{body}"')
    run("notify-send", "-a", app, summary, body)


def make_passwords():
    """A database with a few entries, opened with PASSWORD. keepassxc-cli can't save in a rootless container"""
    db = "/home/me/Passwords.kdbx"
    print(run("sh", "-c", f"printf '{PASSWORD}\\n{PASSWORD}\\n' | keepassxc-cli db-create -q -p -t 100 {db}"))
    for title, user, url in (("GitHub", "alex.morgan", "https://github.com"), ("Bank", "4471 0098", "https://bank.example"),
                             ("Mail", "alex@example.org", "https://mail.example.org"),
                             ("Router", "admin", "http://192.168.1.1"),
                             ("Cloud console", "alex.morgan", "https://console.example.com"),
                             ("Wi-Fi at home", "Morgan-5G", "")):
        url = ["--url", url] if url else []
        r = subprocess.run(as_user(["keepassxc-cli", "add", "-q", "-g", "-L", "24", "-u", user, *url, db, title]),
                           env=environment, input=PASSWORD + "\n", text=True, capture_output=True)
        print(r.stdout, r.stderr, flush=True)


def open_keepassxc(x, y, width, height):
    make_passwords()
    return open_window('[app_id="org.keepassxc.KeePassXC"]', "keepassxc", "--pw-stdin",
                       "/home/me/Passwords.kdbx", place_at=(x, y, width, height),
                       stdin=open(f"{DEMO}/password"))


def open_terminal(x, y, width, height, script, title="foot"):
    """foot, running a script that shows commands as if typed, and what they print"""
    return open_window(f'[app_id="{title}"]', "foot", "--app-id", title, "-T", title, "-c", f"{DEMO}/foot.ini",
                       "bash", f"{DEMO}/{script}", place_at=(x, y, width, height))


def hyprlock_config(path, fade_in, compositor_fade, name, placeholder):
    text = open(f"{DEMO}/hyprlock.conf").read()
    text = (text.replace("COMPOSITOR_FADE", str(compositor_fade).lower()).replace("FADE_IN", str(fade_in))
            .replace("NAME", name).replace("PLACEHOLDER", placeholder))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write(text)


# Scenes


MEETING = "https://meet.example.com/wkd-qbzr-hfn"


def serve_meeting():
    """The meeting page at its address, over HTTPS with the certificate of the disk's own CA"""
    import http.server, ssl, threading

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/favicon"):
                self.send_error(404)
                return
            body = open(f"{DEMO}/web/meeting.html", "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 443), Page)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/etc/demo-tls/site.pem", "/etc/demo-tls/site.key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()


pointer = [640, 400]


def point(x, y, seconds=0.5):
    """Moves the pointer there, eased, as a hand would"""
    x0, y0 = pointer
    steps = max(1, round(seconds * 60))
    for k in range(1, steps + 1):
        e = k / steps
        e = 3 * e ** 2 - 2 * e ** 3
        swaymsg(f"seat seat0 cursor set {round(x0 + (x - x0) * e)} {round(y0 + (y - y0) * e)}")
        time.sleep(1 / 60)
    pointer[:] = [x, y]


def click(x, y, what, seconds=0.5):
    cmd(f"click: {what}")
    point(x, y, seconds)
    time.sleep(0.12)
    swaymsg("seat seat0 cursor press button1")
    time.sleep(0.08)
    swaymsg("seat seat0 cursor release button1")


def scene_share():
    """A meeting in Chromium starts sharing the screen: KeePassXC and a notification are black in it"""
    start_session("""
seat seat0 hide_cursor 0
seat seat0 xcursor_theme Adwaita 24
exec pipewire
exec wireplumber
exec dbus-update-activation-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP
# Chromium's "… is sharing your screen" bar: under the terminal, not over KeePassXC
for_window [title="sharing your screen"] move position 40 738
""", env={
        "WLR_NO_HARDWARE_CURSORS": "1",  # the pointer in the picture: QEMU's display leaves out a cursor plane
        # As on my desktop: Chromium previews the choice, then opens a new session at Share with the preview's token.
        # The choice is reused while Chromium runs, instead of the picker coming back
        "XDPW_PERSIST_MODE": "transient",
    })
    start_notifications()
    serve_meeting()
    open_keepassxc(24, 24, 430, 400)
    open_terminal(24, 448, 430, 328, "permissions.sh", title="foot")
    open_window('[app_id="^chrom"]', "chromium", "--ozone-platform=wayland", "--user-data-dir=/tmp/chromium",
                "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--disable-gpu",
                "--enable-features=WebRTCPipeWireCapturer", "--hide-crash-restore-bubble",
                "--disable-search-engine-choice-screen", "--disable-features=Translate", MEETING,
                place_at=(478, 24, 778, 752), seconds=40)
    time.sleep(4)
    swaymsg("seat seat0 cursor set 700 560")
    pointer[:] = [700, 560]

    ask("RECORD")
    caption("A meeting in Chromium, KeePassXC next to it")
    time.sleep(1.2)
    click(884, 736, "Present now")
    caption("Chromium asks the portal for a screen, and the portal asks my picker", "xdg-desktop-portal-wlr")
    time.sleep(1.6)
    caption("The picker shows the screen live: KeePassXC is already black in it", "window … deny capture")
    point(640, 420, 0.6)
    time.sleep(1.2)
    click(1123, 613, "Share")
    time.sleep(0.9)
    caption("Chromium shows what it got, and asks once more")
    time.sleep(1.0)
    click(1106, 614, "Share", 0.25)
    time.sleep(0.6)
    caption("Shared: KeePassXC is black in the meeting, the rest of the screen is there", "window … deny capture")
    time.sleep(2.4)
    notify("Bank", "Your sign-in code", "481 516. Don't tell it to anyone, also not to us.")
    time.sleep(0.4)
    caption("So is a notification popup", "layer notifications deny capture")
    time.sleep(2.6)
    ask("STOP")




def scene_blur():
    """A notification over the moon and a terminal, with and without blur, then the terminal moves behind it"""
    # Scale 3.2, 800x500: the card half as wide as the screen, legible at the README's width without zooming. The
    # terminal starts mostly off the screen, on the right, and sweeps behind the whole card
    start_session("output * scale 3.2\n", env={"CARD_OPACITY": "0.7"})
    start_notifications(env={"CARD_OPACITY": "0.7", "NOTIFICATION_TOP": "70"})
    open_terminal(690, 0, 420, 500, "scroll.sh", title="foot")
    time.sleep(1)

    ask("RECORD")
    caption("A notification card asks sway to blur behind it", "ext-background-effect-v1")
    time.sleep(0.4)
    notify("Build", "Build finished", "sway-nikarh-git 1.12 is in the release.")
    time.sleep(2.2)
    cmd("$ swaymsg blur layer notifications disable")
    swaymsg("blur layer notifications disable")
    caption("Without blur, the moon and the code show through its text", "blur disable")
    time.sleep(2.0)
    cmd("$ swaymsg blur layer notifications enable")
    swaymsg("blur layer notifications enable")
    caption("With blur, redone whenever what's behind it changes", "blur enable")
    time.sleep(1.0)
    cmd("$ swaymsg move position … (the terminal, behind the card)")
    for k in range(1, 37):
        x = 690 - 360 * (3 * (k / 36) ** 2 - 2 * (k / 36) ** 3)
        swaymsg(f'[app_id="foot"] move position {round(x)} 0')
        time.sleep(1 / 30)
    time.sleep(1.2)
    ask("STOP")


def scene_lock():
    """hyprlock fades over the live desktop, KeePassXC included, and back after the password"""
    start_session()
    start_notifications()
    hyprlock_config("/home/me/.config/hypr/hyprlock.conf", fade_in=9, compositor_fade=True, name="Alex Morgan",
                    placeholder="Password")
    open_terminal(748, 380, 484, 360, "permissions.sh", title="foot")
    open_keepassxc(48, 92, 660, 430)
    time.sleep(1)

    ask("RECORD")
    caption("The desktop, with KeePassXC hidden from screenshots")
    time.sleep(1.6)
    cmd("$ hyprlock")
    start("hyprlock", log="/tmp/hyprlock.log")
    caption("hyprlock fades in over the live desktop: no screenshot of it", "compositor_fade")
    time.sleep(2.2)
    caption("Locked. Nothing but hyprlock gets the keyboard")
    time.sleep(1.2)
    cmd("⌨ the password")
    ask("KEY", *PASSWORD)
    time.sleep(0.5)
    cmd("⌨ Enter")
    caption("The right password: it fades out to the desktop again")
    ask("KEY ret")
    time.sleep(2.0)
    ask("STOP")


def scene_start(upstream):
    """greetd's login screen, hyprlock in a sway of its own, hands over to the session"""
    session = "/usr/local/bin/demo-session"
    sway = "env LD_LIBRARY_PATH=/opt/upstream/usr/lib /opt/upstream/usr/bin/sway" if upstream else "sway"
    open("/tmp/session.conf", "w").write(
        "xwayland disable\noutput * bg /usr/share/backgrounds/demo.png fill\n"
        + ("" if upstream else "inherited_frame_fade 300\n") +
        f"exec quickshell -p {DEMO}/notifications/shell.qml\n"
        f"exec sh -c 'sleep 1.2; notify-send -a Mail \"Welcome back\" \"3 new messages since yesterday.\"'\n")
    open(session, "w").write(f"#!/bin/sh\nexec systemd-cat --identifier=sway {sway} -c /tmp/session.conf\n")
    os.chmod(session, 0o755)
    root("rm -f /usr/share/wayland-sessions/*; mkdir -p /usr/share/wayland-sessions")
    open("/usr/share/wayland-sessions/sway.desktop", "w").write(
        f"[Desktop Entry]\nName=Sway\nExec={session}\nType=Application\n")
    hyprlock_config("/etc/greetd/hyprlock.conf", fade_in=6, compositor_fade=False, name="$DESC",
                    placeholder="Password")
    root("mkdir -p /var/cache/hyprlock-greeter /var/lib/hyprlock-greeter /run/hyprlock-greeter && "
         "chown greeter:greeter /var/cache/hyprlock-greeter /var/lib/hyprlock-greeter /run/hyprlock-greeter && "
         "usermod --home /var/cache/hyprlock-greeter greeter")
    root("systemctl start keep-display; systemctl start greetd")
    wait_for(lambda: root("pgrep -u greeter -x hyprlock").strip(), 30, "the login screen")
    time.sleep(3)

    ask("RECORD")
    caption("The login screen: hyprlock in a sway of its own, from greetd")
    time.sleep(1.2)
    cmd("⌨ the password")
    ask("KEY", *PASSWORD)
    time.sleep(0.4)
    ask("MARK login")
    cmd("⌨ Enter: greetd starts the session, sway with swaybg")
    ask("KEY ret")
    time.sleep(0.3)
    caption("sway 1.12: black, then the wallpaper at once. This one fades over", "inherited_frame_fade 300")
    time.sleep(2.8)
    ask("STOP")


scene = re.search(r"demo=(\S+)", open("/proc/cmdline").read())[1]
try:
    {"share": scene_share, "blur": scene_blur, "lock": scene_lock,
     "start-upstream": lambda: scene_start(True), "start": lambda: scene_start(False)}[scene]()
except BaseException:
    print(traceback.format_exc(), flush=True)
    for log in ("/tmp/sway.log", "/tmp/quickshell.log", "/tmp/chromium.log", "/tmp/hyprlock.log"):
        if os.path.exists(log):
            print(f"--- {log}\n" + open(log, errors="replace").read()[-3000:], flush=True)
    print("FAILED", flush=True)
ask("END")
time.sleep(1)
subprocess.run(["systemctl", "poweroff", "-ff"])
