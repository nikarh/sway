"""Composes the films of host.py into a lossless animated WebP: the screens, framed on a dark backdrop, a caption under
them, and a console strip with what was run.

compose.py <work dir> <scene> <out.webp>
"""

import json, os, shutil, subprocess, sys, tempfile
from bisect import bisect_right

from PIL import ImageChops, Image, ImageDraw, ImageFilter, ImageFont

WORK, SCENE, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
FPS = 25
MOVE = 0.6  # seconds the camera takes to a new place
LOGICAL = (1280, 800)  # the screens' size in the scenes' coordinates
BG = (16, 17, 23)
TEXT = (236, 238, 244)
MUTED = (128, 133, 152)
ACCENT = (189, 147, 249)
MARGIN = 28
CAPTION = 76  # the row under the screens
CONSOLE = 132  # the strip under that

INTER = "/usr/share/fonts/inter/InterVariable.ttf"
MONO = "/usr/share/fonts/TTF/JetBrainsMono-Regular.ttf"


def font(size, weight="Medium", path=INTER):
    f = ImageFont.truetype(path, size)
    if path == INTER:
        f.set_variation_by_name(weight)
    return f


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


class Film:
    """The frames of one screen, by time"""

    def __init__(self, folder, head, shift=0.0):
        self.folder = f"{folder}/head{head}"
        rows = [line.split() for line in open(f"{folder}/head{head}.times")]
        self.times = [float(r[0]) - shift for r in rows]
        self.sizes = [(int(r[1]), int(r[2])) for r in rows]
        self.cached = (None, None)

    def at(self, t):
        i = max(bisect_right(self.times, t) - 1, 0)
        if self.cached[0] != i:
            raw = open(f"{self.folder}/{i:05d}.raw", "rb").read()
            self.cached = (i, Image.frombuffer("RGB", self.sizes[i], raw, "raw", "BGRX"))
        return self.cached[1]


class Run:
    def __init__(self, name, heads=1, shift=0.0):
        folder = f"{WORK}/{name}"
        self.events = json.load(open(f"{folder}/events.json"))
        for e in self.events:
            e["t"] -= shift
        self.films = [Film(folder, h, shift) for h in range(heads)]
        self.end = next(e["t"] for e in self.events if e["what"] == "STOP")

    def mark(self, name):
        return next(e["t"] for e in self.events if e["what"] == "MARK" and e["arg"] == name)

    def last(self, what, t):
        found = [e for e in self.events if e["what"] == what and e["t"] <= t]
        return found[-1] if found else None


def fit(rect, aspect):
    """rect grown to the screen's aspect ratio, inside the screen"""
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    if w / h < aspect:
        w = h * aspect
    else:
        h = w / aspect
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = min(w, LOGICAL[0]), min(h, LOGICAL[1])
    x0 = min(max(cx - w / 2, 0), LOGICAL[0] - w)
    y0 = min(max(cy - h / 2, 0), LOGICAL[1] - h)
    return (x0, y0, x0 + w, y0 + h)


def camera(run, t):
    """Where the camera looks at t, in logical pixels: it moves to each new place over MOVE seconds"""
    full = (0, 0, *LOGICAL)
    moves = [(e["t"], full if e["arg"] == "none" else fit(tuple(map(float, e["arg"].split())), 1.6))
             for e in run.events if e["what"] == "CAMERA"]
    rect, prev, since = full, full, -10.0
    for at, target in moves:
        if at > t:
            break
        k = ease((at - since) / MOVE)
        prev = tuple(a + (b - a) * k for a, b in zip(prev, rect))
        rect, since = target, at
    k = ease((t - since) / MOVE)
    return tuple(a + (b - a) * k for a, b in zip(prev, rect))


class Layout:
    """Screens side by side, each with a label above it, then the caption row and the console"""

    def __init__(self, labels, screen):
        self.labels, self.screen = labels, screen
        n = len(labels)
        label = 40 if any(labels) else 0
        self.width = MARGIN * 2 + n * screen[0] + (n - 1) * MARGIN
        self.top = MARGIN + label
        self.height = self.top + screen[1] + CAPTION + CONSOLE
        self.boxes = [(MARGIN + i * (screen[0] + MARGIN), self.top) for i in range(n)]
        self.radius = 14
        self.mask = Image.new("L", screen, 0)
        ImageDraw.Draw(self.mask).rounded_rectangle((0, 0, screen[0] - 1, screen[1] - 1), self.radius, fill=255)
        # The backdrop with the screens' shadows and labels, drawn once
        back = Image.new("RGB", (self.width, self.height), BG)
        shadow = Image.new("L", back.size, 0)
        sd = ImageDraw.Draw(shadow)
        for x, y in self.boxes:
            sd.rounded_rectangle((x, y + 10, x + screen[0], y + screen[1] + 10), self.radius, fill=150)
        back.paste((0, 0, 0), mask=shadow.filter(ImageFilter.GaussianBlur(18)))
        d = ImageDraw.Draw(back)
        for (x, y), text in zip(self.boxes, labels):
            if text:
                d.text((x + screen[0] / 2, y - 20), text, font=font(19, "SemiBold"), fill=(196, 199, 212), anchor="mm")
        self.back = back

    def frame(self, screens, caption, alpha, console):
        out = self.back.copy()
        d = ImageDraw.Draw(out)
        for (x, y), screen in zip(self.boxes, screens):
            out.paste(screen, (x, y), self.mask)
            d.rounded_rectangle((x, y, x + self.screen[0] - 1, y + self.screen[1] - 1), self.radius,
                                outline=(58, 62, 80), width=1)
        if caption:
            self.caption(out, *caption, alpha)
        self.console(out, console)
        return out

    def caption(self, out, text, badge, alpha):
        layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        big, small = font(22), font(16, "SemiBold")
        tw = d.textlength(text, font=big)
        bw = d.textlength(badge, font=small) + 28 if badge else 0
        gap = 16 if badge else 0
        w, h = tw + bw + gap + 48, 50
        x, y = (out.width - w) / 2, self.top + self.screen[1] + (CAPTION - h) / 2 + 2
        a = lambda v: int(v * alpha)
        d.rounded_rectangle((x, y, x + w, y + h), 25, fill=(28, 30, 39, a(255)), outline=(58, 63, 82, a(255)))
        d.text((x + 24, y + h / 2), text, font=big, fill=TEXT + (a(255),), anchor="lm")
        if badge:
            bx = x + 24 + tw + gap
            d.rounded_rectangle((bx, y + 11, bx + bw, y + h - 11), 14, fill=ACCENT + (a(255),))
            d.text((bx + 14, y + h / 2), badge, font=small, fill=(22, 20, 34, a(255)), anchor="lm")
        out.paste(layer, (0, 0), layer)

    def console(self, out, lines):
        """The newest line bright, older ones dim"""
        y0 = self.height - CONSOLE
        d = ImageDraw.Draw(out)
        d.rectangle((0, y0, self.width, self.height), fill=(11, 12, 16))
        d.line((0, y0, self.width, y0), fill=(42, 45, 58))
        mono = font(17, path=MONO)
        y = y0 + 30
        for n, line in enumerate(lines[-3:]):
            newest = n == len(lines[-3:]) - 1
            while d.textlength(line, font=mono) > self.width - 2 * MARGIN - 8:
                line = line[:-2] + "…"
            d.text((MARGIN + 4, y), line, font=mono, fill=TEXT if newest else (104, 109, 128), anchor="lm")
            y += 34


def render(layout, runs_at, end, captions_of, out, replay=None):
    """runs_at(t) gives the screens and the run whose captions and console are shown. replay: (start, end, speed,
    caption) shows that part again, slower, with that caption"""
    times = [(n / FPS, None) for n in range(int(end * FPS) + 1)]
    if replay:
        start, stop, speed, text = replay
        times += [(start + n * speed / FPS, text) for n in range(int((stop - start) / speed * FPS) + 1)]
    frames, since = [], 0
    for n, (t, override) in enumerate(times):
        screens, run = runs_at(t)
        caption, alpha = None, 1.0
        if override:
            since = since if n and times[n - 1][1] == override else n
            caption, alpha = (override, ""), ease((n - since) / FPS / 0.3)
        elif current := captions_of(run, t):
            badge, _, text = current["arg"].partition("|")
            caption, alpha = (text, badge), ease((t - current["t"]) / 0.3)
        console = [e["arg"] for e in run.events if e["what"] == "CMD" and e["t"] <= t]
        frames.append(layout.frame(screens, caption, alpha, console))
    save(frames, out)
    print(f"{os.path.basename(out)}: {len(frames)} frames, {layout.width}x{layout.height}, "
          f"{os.path.getsize(out) / 1e6:.1f} MB", flush=True)


def save(frames, out):
    """Animated WebP, put together frame by frame with cwebp and webpmux. What the eye rests on, a frame shown longer
    than one step, is lossless. The frames of a movement, each gone after 40 ms, are cheaper: MOTION is "near:<0-100>"
    (near-lossless, rounds pixel values where there's detail, no blocks or banding) or "lossy:<quality>".

    libwebp's own animation encoder compares each frame with the previous one as given, not as it was encoded, so what
    a lossy frame got wrong stays on screen under the still frames after it. Here a still frame is compared with what
    the viewer has on screen at that point, so it replaces every pixel a movement left wrong"""
    folder = tempfile.mkdtemp(dir=os.path.dirname(out))
    shown = []  # [frame, steps]
    for frame in frames:
        if shown and frame.tobytes() == shown[-1][0].tobytes():
            shown[-1][1] += 1
        else:
            shown.append([frame, 1])
    shown[-1][1] += 2000 * FPS // 1000  # a moment before it starts over
    kind, _, level = os.environ.get("MOTION", "lossy:92").partition(":")
    motion = ["-near_lossless", level, "-lossless", "-z", "3"] if kind == "near" else \
        ["-q", level, "-m", "6", "-sharp_yuv", "-af"]
    screen, previous, parts = None, None, []  # what the viewer sees; the frame before; [file, steps, x, y]
    for n, (frame, steps) in enumerate(shown):
        still = steps > 1 or screen is None
        # A still frame against what the viewer sees: it puts right everything the movement left wrong. A frame of a
        # movement against the frame before it, as libwebp does: against the screen, what the lossy frames before it got
        # wrong would make each as large as all of them together
        if screen is None:
            box = (0, 0, *frame.size)
        else:
            box = changed(screen if still else previous, frame)
        previous = frame
        if box is None:
            parts[-1][1] += steps
            continue
        box = (box[0] // 2 * 2, box[1] // 2 * 2, box[2], box[3])  # WebP places frames at even offsets
        png, webp = f"{folder}/{n:05d}.png", f"{folder}/{n:05d}.webp"
        frame.crop(box).save(png, compress_level=1)
        subprocess.run(["cwebp", "-quiet", *(["-lossless", "-z", "6"] if still else motion), png, "-o", webp],
                       check=True)
        if screen is None:
            screen = frame.copy()
        with Image.open(webp) as encoded:
            screen.paste(encoded.convert("RGB"), box[:2])
        parts.append([webp, steps, box[0], box[1]])
    args = []
    for webp, steps, x, y in parts:
        args += ["-frame", webp, f"+{steps * 1000 // FPS}+{x}+{y}+0-b"]
    subprocess.run(["webpmux", *args, "-loop", "0", "-o", out], check=True, stdout=subprocess.DEVNULL)
    shutil.rmtree(folder)


def changed(a, b):
    """The box around the pixels that differ, or None"""
    return ImageChops.difference(a, b).getbbox()


def shown(film, t, cam, size):
    frame = film.at(t)
    k = frame.width / LOGICAL[0]
    return frame.crop(tuple(round(c * k) for c in cam)).resize(size, Image.LANCZOS)


def captions(run, t):
    return run.last("CAPTION", t)


if SCENE == "start":
    # Both runs lined up at the moment Enter is pressed in the login screen
    old, new = Run("start-upstream"), Run("start")
    before = min(old.mark("login"), new.mark("login"))
    old, new = Run("start-upstream", shift=old.mark("login") - before), Run("start", shift=new.mark("login") - before)
    end = min(old.end, new.end)
    layout = Layout(["sway 1.12", "This fork"], (768, 480))
    full = (0, 0, *LOGICAL)
    login = new.mark("login")
    render(layout, lambda t: ([shown(r.films[0], t, full, layout.screen) for r in (old, new)], new), end, captions,
           OUT, replay=(login - 0.1, login + 1.0, 0.5, "The hand-over again, half as fast"))
else:
    run = Run(SCENE)
    layout = Layout([""], LOGICAL)
    render(layout, lambda t: ([shown(run.films[0], t, camera(run, t), layout.screen)], run), run.end, captions, OUT)
