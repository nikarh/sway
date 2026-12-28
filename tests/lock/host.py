"""The outside of the VM: types on its keyboard, wakes it up, and looks at its screen.

The tests run inside, see guest/. They ask for things with lines on the serial port:

    @@ KEY t e s t ret     type this
    @@ SUSPEND             about to sleep, wake up again in a while
    @@ SCREEN <name>       remember the colors on the screen under this name from now on, and with PICTURES
                           each frame of it, in files that have the milliseconds in their name
"""

import os, re, socket, struct, sys, threading, time

DIR, VERBOSE, PICTURES = sys.argv[1], sys.argv[2] == "1", sys.argv[3]
# Where the tests look at the screen, as in guest/lib.py: the hidden window, the desktop, the other window
POINTS = [(300, 250), (1000, 600), (950, 300)]
WAKE_UP_AFTER = 6

colors = {}  # name -> list of the colors at POINTS
section, section_start = None, 0.0
current = None  # the colors at the moment
failed = []


def check(name, ok, info=""):
    if not ok:
        failed.append(name)
    print(("ok    " if ok else "FAIL  ") + name + (f"   [{info}]" if VERBOSE or not ok else ""), flush=True)


def connect(name):
    s = socket.socket(socket.AF_UNIX)
    for _ in range(400):
        try:
            s.connect(f"{DIR}/{name}")
            return s
        except OSError:
            time.sleep(0.05)
    sys.exit(f"The VM didn't start: {open(DIR + '/qemu').read()}")


def record_screen():
    """VNC, with only as much of the protocol as it takes to read pixels"""
    global current
    s = connect("vnc")

    def read(n):
        data = bytearray()
        while len(data) < n:
            chunk = s.recv(min(n - len(data), 1 << 20))
            if not chunk:
                raise EOFError
            data += chunk
        return bytes(data)

    def request(incremental):
        s.sendall(struct.pack(">BBHHHH", 3, incremental, 0, 0, width, height))

    read(12)
    s.sendall(b"RFB 003.008\n")
    read(read(1)[0])
    s.sendall(b"\1")  # no password
    read(4)
    s.sendall(b"\1")
    hello = read(24)
    width, height = struct.unpack(">HH", hello[:4])
    read(struct.unpack(">I", hello[20:])[0])
    s.sendall(b"\0\0\0\0" + struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0))
    s.sendall(struct.pack(">BxHii", 2, 2, 0, -223))  # raw pixels, and tell me when the size changes
    pixels = bytearray(width * height * 4)
    request(0)
    while True:
        kind = read(1)[0]
        if kind == 2:  # bell
            continue
        if kind == 3:  # clipboard
            read(3)
            read(struct.unpack(">I", read(4))[0])
            continue
        resized = False
        for _ in range(struct.unpack(">xH", read(3))[0]):
            x, y, w, h, encoding = struct.unpack(">HHHHi", read(12))
            if encoding == -223:
                width, height, resized = w, h, True
                pixels = bytearray(width * height * 4)
                continue
            data = read(w * h * 4)
            for row in range(h):
                start = ((y + row) * width + x) * 4
                pixels[start : start + w * 4] = data[row * w * 4 : (row + 1) * w * 4]
        request(0 if resized else 1)
        if width > 1000:
            current = [tuple(pixels[(y * width + x) * 4 + i] for i in (2, 1, 0)) for x, y in POINTS]
            name = section
            if name:
                colors[name].append(current)
                if name.startswith("fade") and os.environ.get("PICTURES"):
                    save_picture(name, width, height, pixels)


def save_picture(name, width, height, pixels):
    """At half the size"""
    rgb = bytearray(width // 2 * (height // 2) * 3)
    for y in range(height // 2):
        row = pixels[y * 2 * width * 4 : (y * 2 + 1) * width * 4]
        start = y * (width // 2) * 3
        for i, channel in enumerate((2, 1, 0)):
            rgb[start + i : start + width // 2 * 3 : 3] = row[channel::8]
    milliseconds = (time.monotonic() - section_start) * 1000
    with open(f"{PICTURES}/{name.replace(' ', '-')}-{milliseconds:05.0f}.ppm", "wb") as f:
        f.write(b"P6 %d %d 255\n" % (width // 2, height // 2) + rgb)


def screen_thread():
    try:
        record_screen()
    except (EOFError, OSError):
        pass


def blue(color):
    return color[2] > color[0] + 40 and color[2] > color[1] + 40


def check_screen():
    """What only someone in front of the screen can see"""
    if "takeover" in colors:
        red, login = (255, 0, 0), (0x1E, 0x1F, 0x29)
        seen = [c[0] for c in colors["takeover"]]
        # Before that the screen is whatever it was
        seen = seen[next((i for i, c in enumerate(seen) if c == red), len(seen)):]
        near = lambda a, b: all(abs(x - y) <= 6 for x, y in zip(a, b))
        check(
            "on the screen, the picture from before sway stays until the login screen replaces it",
            seen and near(seen[0], red) and all(near(c, red) or near(c, login) for c in seen),
            [c for i, c in enumerate(seen) if i == 0 or c != seen[i - 1]],
        )
        check("which it does long before the timeout", seen and near(seen[-1], login), seen[-1:])
    if "fade in" in colors:
        seen = [c[0] for c in colors["fade in"]]
        check(
            "on the screen, the hidden window shows while the lock screen fades in",
            any(blue(c) and c[2] < 240 for c in seen),
            seen[:6],
        )
        seen = [c[0] for c in colors["locked"]]
        check("and not any more when it's locked", seen and not blue(seen[-1]), seen[-1:])


monitor = connect("monitor")
threading.Thread(target=screen_thread, daemon=True).start()

position, rest, finished = 0, "", False
deadline = time.time() + 380
while not finished and time.time() < deadline:
    with open(DIR + "/serial", errors="replace") as f:
        f.seek(position)
        rest += f.read()
        position = f.tell()
    *lines, rest = rest.split("\n")
    for line in lines:
        line = re.sub(r"\x1b\[[0-9;]*m", "", line).rstrip()
        request = re.match(r"@@ (\w+) ?(.*)", line)
        if not request:
            if re.match(r"(ok   |FAIL |#|    )", line) or VERBOSE:
                print(line if VERBOSE else re.sub(r"^(ok .*?)   \[.*", r"\1", line), flush=True)
            if line.startswith("FAIL"):
                failed.append(line)
        elif request[1] == "KEY":
            for key in request[2].split():
                monitor.sendall(f"sendkey {key} 20\n".encode())
                time.sleep(0.04)
        elif request[1] == "SCREEN":
            # Only changes are sent, and there may be none any more
            colors.setdefault(request[2], [current] if current else [])
            section, section_start = request[2], time.monotonic()
        elif request[1] == "SUSPEND":
            threading.Timer(WAKE_UP_AFTER, lambda: monitor.sendall(b"system_wakeup\n")).start()
        elif request[1] == "END":
            finished = True
    time.sleep(0.005)

check_screen()
if not finished:
    check("the tests ran to the end", False, open(DIR + "/serial", errors="replace").read()[-1500:])
print(f"{len(failed)} failed" if failed else "all passed", flush=True)
sys.exit(bool(failed))
