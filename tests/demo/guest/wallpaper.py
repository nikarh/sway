"""Draws the wallpaper of the recordings: a night landscape of flat shapes. Flat colors keep lossless WebP small.

wallpaper.py <file> <width> <height>
"""

import random, sys

from PIL import Image, ImageDraw

path, width, height = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
S = 2  # drawn larger, then scaled down: smooth edges
W, H = width * S, height * S
rand = random.Random(7)

image = Image.new("RGB", (W, H), "#1b1a2b")
d = ImageDraw.Draw(image)

# The sky in a few bands, darker at the top
bands = ["#1b1a2b", "#1f1d33", "#24213b", "#2a2644", "#302b4d"]
for i, color in enumerate(bands):
    d.rectangle((0, H * (0.09 * i), W, H), fill=color)

for _ in range(90):
    x, y, r = rand.uniform(0, W), rand.uniform(0, H * 0.5), rand.choice([1.2, 1.6, 2.2]) * S
    d.ellipse((x - r, y - r, x + r, y + r), fill=rand.choice(["#6d6a92", "#8a86b3", "#b7b3d9"]))

# The moon, with a halo of two flat rings
mx, my, mr = W * 0.72, H * 0.27, H * 0.085
for scale, color in ((2.3, "#2c2848"), (1.6, "#363157"), (1.0, "#e9e4c9")):
    d.ellipse((mx - mr * scale, my - mr * scale, mx + mr * scale, my + mr * scale), fill=color)
for dx, dy, r in ((-0.3, -0.2, 0.18), (0.25, 0.3, 0.12), (0.35, -0.35, 0.08)):
    x, y = mx + dx * mr, my + dy * mr
    d.ellipse((x - r * mr, y - r * mr, x + r * mr, y + r * mr), fill="#d8d2b4")


def ridge(base, amplitude, steps, color, seed):
    rnd = random.Random(seed)
    points, x, y = [(0, H)], 0.0, H * base
    while x <= W:
        points.append((x, y))
        x += W / steps * rnd.uniform(0.6, 1.4)
        y = H * base + rnd.uniform(-amplitude, amplitude) * H
    points += [(W, y), (W, H)]
    d.polygon(points, fill=color)


ridge(0.58, 0.09, 9, "#3b3460", 1)
ridge(0.68, 0.07, 12, "#2f2a4f", 2)
ridge(0.78, 0.05, 16, "#25213f", 3)
ridge(0.88, 0.035, 22, "#1b182f", 4)

image.resize((width, height), Image.LANCZOS).save(path)
