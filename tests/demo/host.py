"""The outside of the VM: films its screens over VNC, types on its keyboard, and notes what the scene says.

host.py <vm dir> <work dir> <heads> <width> <height>

Each screen is what the VM's monitor shows, also what programs can't capture. Frames go to <work>/head<N>/, as raw
BGRX, with their times in <work>/head<N>.times; what the scene asked for (see guest/main.py) goes to
<work>/events.json. Times are in seconds from @@ RECORD.
"""

import json, os, re, select, socket, struct, sys, threading, time

DIR, WORK, HEADS = sys.argv[1], sys.argv[2], int(sys.argv[3])
SIZE = int(sys.argv[4]), int(sys.argv[5])  # of each screen

recording = threading.Event()
stopped = threading.Event()
start = 0.0
events = []


def connect(name):
    s = socket.socket(socket.AF_UNIX)
    for _ in range(600):
        try:
            s.connect(f"{DIR}/{name}")
            return s
        except OSError:
            time.sleep(0.05)
    sys.exit(f"The VM didn't start: {open(DIR + '/qemu').read()}")


def film(head):
    """VNC, with only as much of the protocol as it takes to read pixels"""
    s = connect(f"vnc{head}")
    folder = f"{WORK}/head{head}"
    os.makedirs(folder, exist_ok=True)
    times = open(f"{WORK}/head{head}.times", "w")

    def read(n):
        data = bytearray()
        while len(data) < n:
            chunk = s.recv(min(n - len(data), 1 << 22))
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
    s.sendall(struct.pack(">BxHiii", 2, 3, 0, -223, -308))  # raw pixels, and tell me when the size changes
    # A size for the screen: QEMU connects a monitor of the VM only once a display asks for one
    s.sendall(struct.pack(">BxHHBxIHHHHI", 251, *SIZE, 1, 0, 0, 0, *SIZE, 0))
    pixels = bytearray(width * height * 4)
    request(0)
    count, last = 0, None
    while not stopped.is_set():
        # The screen may not change for a while: what it shows when the recording starts is its first frame
        if not select.select([s], [], [], 0.02)[0]:
            if recording.is_set() and last:
                write(folder, times, count, 0.0, *last)
                count, last = count + 1, None
            continue
        kind = read(1)[0]
        if kind == 2:  # bell
            continue
        if kind == 3:  # clipboard
            read(3)
            read(struct.unpack(">I", read(4))[0])
            continue
        if kind != 0:
            raise RuntimeError(f"unknown VNC message {kind}")
        resized = False
        for _ in range(struct.unpack(">xH", read(3))[0]):
            x, y, w, h, encoding = struct.unpack(">HHHHi", read(12))
            if os.environ.get("VNC_DEBUG"):
                print(f"head {head}: {x} {y} {w} {h} {encoding}", flush=True)
            if encoding == -308:  # the answer to the size: the screens, which aren't needed
                screens = read(4)[0]
                read(16 * screens)
                if w and h and (w, h) != (width, height):
                    width, height, resized = w, h, True
                    pixels = bytearray(width * height * 4)
                continue
            if encoding == -223:
                width, height, resized = w, h, True
                pixels = bytearray(width * height * 4)
                continue
            data = read(w * h * 4)
            if x == 0 and w == width:
                pixels[y * width * 4 : (y + h) * width * 4] = data
            else:
                for row in range(h):
                    at = ((y + row) * width + x) * 4
                    pixels[at : at + w * 4] = data[row * w * 4 : (row + 1) * w * 4]
        request(0 if resized else 1)
        now = time.monotonic()
        if not recording.is_set():
            last = (bytes(pixels), width, height)
            continue
        if last:  # what was on the screen when the recording started
            write(folder, times, count, 0.0, *last)
            count, last = count + 1, None
        write(folder, times, count, now - start, pixels, width, height)
        count += 1
    times.close()


def write(folder, times, n, t, pixels, width, height):
    with open(f"{folder}/{n:05d}.raw", "wb") as f:
        f.write(pixels)
    times.write(f"{t:.4f} {width} {height}\n")
    times.flush()


def film_thread(head):
    try:
        film(head)
    except EOFError:
        pass
    except Exception:
        import traceback
        print(f"head {head}:", traceback.format_exc(), flush=True)


monitor = connect("monitor")
for head in range(HEADS):
    threading.Thread(target=film_thread, args=(head,), daemon=True).start()

position, rest, finished, failed = 0, "", False, False
deadline = time.time() + 280
while not finished and time.time() < deadline:
    with open(DIR + "/serial", errors="replace") as f:
        f.seek(position)
        rest += f.read()
        position = f.tell()
    *lines, rest = rest.split("\n")
    for line in lines:
        line = re.sub(r"\x1b\[[0-9;]*m", "", line).rstrip()
        request = re.search(r"@@ (\w+) ?(.*)", line)
        if not request:
            if line.strip():
                print("   ", line, flush=True)
            failed |= line == "FAILED"
            continue
        what, arg = request[1], request[2]
        t = time.monotonic() - start if recording.is_set() else 0.0
        if what == "RECORD":
            start = time.monotonic()
            recording.set()
        elif what == "STOP":
            events.append({"t": t, "what": "STOP", "arg": ""})
            time.sleep(0.2)
            stopped.set()
        elif what == "KEY":
            for key in arg.split():
                monitor.sendall(f"sendkey {key} 60\n".encode())
                time.sleep(0.11)
        elif what == "END":
            finished = True
        else:
            events.append({"t": t, "what": what, "arg": arg})
    time.sleep(0.003)

json.dump(events, open(f"{WORK}/events.json", "w"), indent=1)
if not finished or failed:
    print(open(DIR + "/serial", errors="replace").read()[-3000:] if not finished else "", flush=True)
    sys.exit(1)
