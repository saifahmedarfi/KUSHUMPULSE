#!/usr/bin/env python3
"""Generate Kushum's animation frames from the source photograph.

The photo is never replaced or redrawn: every frame is the real photo with a
small, local edit (eyelids, ear rotation, pupil shift) so the cat stays
recognisable. Kushum's head is cut out of the studio backdrop (ears, fur
edge and a rounded jaw line) so it floats on the desktop with no background.
Frames are square RGBA PNGs the shell extension swaps without any clipping
work at runtime.

The same run also draws the theme pieces that are not part of the photo:
Kushum's fluffy black tail, the black-and-white flames sprinkled on a
notification, sparkles, and the glass "!" bubble.

Usage: make_sprites.py SOURCE_PHOTO OUT_DIR [--geometry geometry.json]

If no geometry file is given, the defaults below (measured on the original
photo) are used. For a different photo, `kushum set-photo` falls back to a
plain circular crop with lightweight overlay-only animations.
"""
import argparse
import json
import math
import os
import random
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance

SIZE = 256          # output frame size (px); shown at <=128 logical px
SS = 4              # supersampling for drawn strokes

# Geometry measured on assets/source/kushum.png (1200x1600)
DEFAULT_GEOMETRY = {
    "crop": [351, 219, 791, 659],            # square head crop (room for ear twitches + shadow)
    "eyes": [
        {"cx": 490, "cy": 478, "rx": 33, "ry": 30},
        {"cx": 630, "cy": 492, "rx": 34, "ry": 29},
    ],
    "ears": [
        # pivot (ear base centre), polygon covering the ear, twitch angle
        {"pivot": [470, 385], "poly": [[395, 400], [418, 245], [455, 250], [540, 360], [520, 420]], "angle": 9},
        {"pivot": [690, 395], "poly": [[620, 370], [735, 282], [770, 290], [775, 330], [740, 430]], "angle": -9},
    ],
    "cutout": {
        # jaw: ellipse (cx, cy, rx, ry) closing the head below the cheek line;
        # seed: a pixel inside the head; bg: rectangles that are pure backdrop
        "jaw": [563, 470, 186, 158],
        "seed": [560, 450],
        "bg": [[0, 0, 1200, 200], [0, 0, 280, 900], [1000, 0, 1200, 900]],
    },
}


# ---------------------------------------------------------------- cut-out
def _fit_background(rgb, rects):
    """Fit a smooth quadratic colour field to the studio backdrop."""
    h, w, _ = rgb.shape
    yy, xx = np.mgrid[0:h, 0:w]
    X, Y = xx / w, yy / h
    sel = np.zeros((h, w), bool)
    for x0, y0, x1, y1 in rects:
        sel[y0:y1, x0:x1] = True
    basis = np.stack([np.ones_like(X), X, Y, X * X, Y * Y, X * Y], -1)
    bg = np.zeros_like(rgb)
    for c in range(3):
        coef, *_ = np.linalg.lstsq(basis[sel], rgb[..., c][sel], rcond=None)
        bg[..., c] = basis @ coef
    return bg


def _flood(mask_u8, seed, value=128):
    img = Image.fromarray(mask_u8).copy()   # copy: fromarray may share a read-only buffer
    ImageDraw.floodfill(img, tuple(seed), value)
    return np.asarray(img) == value


def cut_out_head(src, geom):
    """Return src (RGBA) with alpha = Kushum's head and edge colours un-mixed from the backdrop."""
    cut = geom["cutout"]
    rgb = np.asarray(src.convert("RGB")).astype(np.float32)
    h, w, _ = rgb.shape
    bg = _fit_background(rgb, cut["bg"])
    diff = np.abs(rgb - bg).max(-1)

    core = Image.fromarray(((diff > 22) * 255).astype(np.uint8))
    core = core.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9))
    outside = _flood(np.asarray(core), (0, 0))
    core = np.where(outside, 0, 255).astype(np.uint8)          # holes filled

    cx, cy, rx, ry = cut["jaw"]
    shape = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(shape)
    d.rectangle((0, 0, w, cy), fill=255)
    d.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=255)
    shape = np.asarray(shape.filter(ImageFilter.GaussianBlur(2.5))).astype(np.float32)

    head = _flood(((np.minimum(core, shape) > 128) * 255).astype(np.uint8), cut["seed"])
    head_u8 = Image.fromarray((head * 255).astype(np.uint8))
    inner = np.asarray(head_u8.filter(ImageFilter.MinFilter(5))) > 0
    near = np.asarray(head_u8.filter(ImageFilter.MaxFilter(5))) > 0
    soft = np.clip((diff - 8) / 22, 0, 1)
    alpha = np.where(inner, 1.0, np.where(near, soft, 0.0)) * (shape / 255.0)
    alpha = np.asarray(Image.fromarray((alpha * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.7))) / 255.0

    # fill bites where shadowed fur matches the backdrop (closing, limited to the head shape)
    closed = Image.fromarray(((alpha > 0.5) * 255).astype(np.uint8))
    closed = closed.filter(ImageFilter.MaxFilter(31)).filter(ImageFilter.MinFilter(31)).filter(ImageFilter.MinFilter(3))
    solid = np.minimum(np.asarray(closed), shape).astype(np.uint8)
    solid = np.asarray(Image.fromarray(solid).filter(ImageFilter.GaussianBlur(2.0))) / 255.0
    alpha = np.maximum(alpha, solid)
    alpha = np.clip((alpha - 0.12) / 0.88, 0, 1)

    # un-mix the grey backdrop out of the semi-transparent fur edge
    A = alpha[..., None]
    fg = np.clip((rgb - (1 - A) * bg) / np.maximum(A, 0.2), 0, 255)
    fg = np.where(A > 0.97, rgb, fg)
    fg = np.where(A < 0.02, np.array([38, 38, 44], np.float32), fg)  # neutral colour under transparency
    return Image.fromarray(np.dstack([fg, A * 255]).astype(np.uint8), "RGBA")


# ---------------------------------------------------------------- face edits
def eyelid(img, eye, cover, curve="down", lash=(28, 26, 30)):
    """Close an eye by sliding the fur above it down over the eyeball.

    cover: 0..1 fraction of the eye covered by the lid.
    curve: 'down' (relaxed/sleepy lid line) or 'up' (happy ^ ^ squint).
    """
    cx, cy, rx, ry = eye["cx"], eye["cy"], eye["rx"], eye["ry"]
    px = img.load()
    src = img.copy().load()
    top = cy - ry
    lid_edge = top + cover * 2 * ry
    band = int(ry * 1.1)  # fur band above the eye used as lid texture
    for y in range(int(top) - 2, int(cy + ry) + 3):
        for x in range(int(cx - rx) - 2, int(cx + rx) + 3):
            dx = (x - cx) / rx
            dy = (y - cy) / ry
            d = dx * dx + dy * dy
            if d > 1.08:
                continue
            if y > lid_edge:
                continue
            # map y in [top, lid_edge] -> [top-band, top) (stretch fur down)
            t = (y - top) / max(1.0, lid_edge - top)
            sy = int(top - band + t * band)
            sx = x
            r, g, b = src[sx, max(0, sy)][:3]
            if d > 0.92:  # feather the rim
                a = (1.08 - d) / 0.16
                o = src[x, y]
                r = int(r * a + o[0] * (1 - a))
                g = int(g * a + o[1] * (1 - a))
                b = int(b * a + o[2] * (1 - a))
            px[x, y] = (r, g, b, 255)

    if cover >= 0.98:
        # soft fur blur over the closed lid so it reads as one surface
        box = (int(cx - rx - 4), int(cy - ry - 4), int(cx + rx + 4), int(cy + ry + 4))
        region = img.crop(box).filter(ImageFilter.GaussianBlur(2.2))
        m = Image.new("L", region.size, 0)
        ImageDraw.Draw(m).ellipse((4, 4, region.size[0] - 4, region.size[1] - 4), fill=200)
        m = m.filter(ImageFilter.GaussianBlur(3))
        img.paste(region, box[:2], m)

    # lash line along the lid edge
    w, h = img.size
    layer = Image.new("RGBA", (w * SS // 4, h * SS // 4), (0, 0, 0, 0))
    # draw at SS/4 scale relative to full image (full image is already big)
    scale = SS / 4
    d = ImageDraw.Draw(layer)
    pts = []
    steps = 24
    if cover >= 0.98:
        base_y = cy + ry * 0.15
        for i in range(steps + 1):
            u = -1 + 2 * i / steps
            x = cx + u * rx * 0.95
            bend = (1 - u * u) * ry * 0.38
            y = base_y + bend if curve == "down" else base_y - bend * 1.25
            pts.append((x * scale, y * scale))
    else:
        for i in range(steps + 1):
            u = -1 + 2 * i / steps
            x = cx + u * rx * math.sqrt(max(0.0, 1 - ((lid_edge - cy) / ry) ** 2)) * 0.98
            y = lid_edge + (1 - u * u) * ry * 0.10
            pts.append((x * scale, y * scale))
    d.line(pts, fill=lash + (235,), width=max(2, int(4.5 * scale)), joint="curve")
    layer = layer.resize((w, h), Image.LANCZOS) if scale != 1 else layer
    img.alpha_composite(layer)


def shift_pupils(img, eye, dx):
    """Look sideways: shift the eyeball contents horizontally inside the eye."""
    cx, cy, rx, ry = eye["cx"], eye["cy"], eye["rx"], eye["ry"]
    box = (cx - rx, cy - ry, cx + rx, cy + ry)
    region = img.crop(box)
    moved = Image.new("RGBA", region.size)
    moved.paste(region, (dx, 0))
    # fill the vacated strip with the iris edge colour
    edge_x = 0 if dx > 0 else region.size[0] - 1
    for x in range(abs(dx)):
        col = region.crop((edge_x, 0, edge_x + 1, region.size[1]))
        moved.paste(col, (x if dx > 0 else region.size[0] - 1 - x, 0))
    m = Image.new("L", region.size, 0)
    ImageDraw.Draw(m).ellipse((5, 5, region.size[0] - 5, region.size[1] - 5), fill=255)
    m = m.filter(ImageFilter.GaussianBlur(2.5))
    img.paste(moved, box[:2], m)


def twitch_ear(img, ear, factor=1.0):
    pivot = tuple(ear["pivot"])
    rotated = img.rotate(ear["angle"] * factor, resample=Image.BICUBIC, center=pivot)
    m = Image.new("L", img.size, 0)
    ImageDraw.Draw(m).polygon([tuple(p) for p in ear["poly"]], fill=255)
    # The mask must fully cover the ear at both angles: a soft edge across the
    # ear outline would leave a half-transparent ghost of the old ear on the
    # cut-out. Its short soft edge lands on backdrop (clear in both) or fur.
    m = m.filter(ImageFilter.MaxFilter(41)).filter(ImageFilter.GaussianBlur(4))
    img.paste(rotated, (0, 0), m)


def _resize(img, size):
    # premultiplied resampling: no dark/grey fringes around transparent edges
    return img.convert("RGBa").resize(size, Image.LANCZOS).convert("RGBA")


def finish(img, geom, out_path, sleepy=False, cutout=False):
    x0, y0, x1, y1 = geom["crop"]
    head = _resize(img.crop((x0, y0, x1, y1)), (SIZE * 2, SIZE * 2))
    if sleepy:
        a = head.getchannel("A")
        head = ImageEnhance.Brightness(head.convert("RGB")).enhance(0.88)
        head = ImageEnhance.Color(head).enhance(0.75).convert("RGBA")
        head.putalpha(a)
    head = _resize(head, (SIZE, SIZE))
    if cutout:
        # a faint contact shadow so white fur still reads on white windows
        a = head.getchannel("A")
        shadow = Image.new("RGBA", (SIZE, SIZE), (8, 8, 16, 0))
        sa = a.filter(ImageFilter.GaussianBlur(3.5)).point(lambda v: int(v * 0.30))
        shadow.putalpha(Image.new("L", (SIZE, SIZE), 0))
        shifted = Image.new("L", (SIZE, SIZE), 0)
        shifted.paste(sa, (0, 3))
        shadow.putalpha(shifted)
        shadow.alpha_composite(head)
        shadow.save(out_path, optimize=True)
        return
    mask = Image.new("L", (SIZE * SS, SIZE * SS), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, SIZE * SS - 1, SIZE * SS - 1), fill=255)
    mask = mask.resize((SIZE, SIZE), Image.LANCZOS)
    out = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    out.paste(head, (0, 0), mask)
    out.save(out_path, optimize=True)


def plain_frames(src_path, out_dir):
    """Fallback for an arbitrary photo: centred circular crop, no local edits."""
    img = Image.open(src_path).convert("RGBA")
    w, h = img.size
    s = min(w, h)
    geom = {"crop": [(w - s) // 2, max(0, (h - s) // 3), (w - s) // 2 + s, max(0, (h - s) // 3) + s]}
    for name in FRAMES:
        finish(img.copy(), geom, os.path.join(out_dir, f"{name}.png"), sleepy=name == "sleep")
    theme_assets(out_dir)


FRAMES = ["base", "blink_half", "blink", "happy", "sleep", "ear_left", "ear_right",
          "ears_both", "look_left", "look_right"]


# ---------------------------------------------------------------- theme pieces
def _bezier(pts, n):
    out = []
    k = len(pts) - 1
    for i in range(n + 1):
        t = i / n
        x = y = 0.0
        for j, (px, py) in enumerate(pts):
            c = math.comb(k, j) * (t ** j) * ((1 - t) ** (k - j))
            x += c * px
            y += c * py
        out.append((x, y))
    return out


def draw_tail(path):
    """Kushum's tail: black, fluffy, rising from the base and curling over at the tip.

    Pivot for the shell animation is the base, at (0.20, 0.94) of the image.
    """
    S = SIZE * SS
    rng = random.Random(7)
    line = _bezier([(0.20, 0.95), (0.58, 0.93), (0.88, 0.68), (0.80, 0.34)], 70)[:-1] + \
        _bezier([(0.80, 0.34), (0.76, 0.12), (0.58, 0.07), (0.53, 0.22)], 50)
    n = len(line)

    def radius(i):
        t = i / (n - 1)
        return 0.088 - 0.024 * t + 0.022 * max(0.0, (t - 0.78) / 0.22) ** 1.5   # fluffier tip

    body = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(body)
    for i, (x, y) in enumerate(line):
        r = radius(i) * S
        d.ellipse((x * S - r, y * S - r, x * S + r, y * S + r), fill=255)
    # fur: short strands bristling out of the outline
    for i in range(0, n, 1):
        x, y = line[i]
        r = radius(i) * S
        for _ in range(9):
            a = rng.uniform(0, 2 * math.pi)
            l0 = r * 0.75
            l1 = r * rng.uniform(1.02, 1.22)
            d.line((x * S + math.cos(a) * l0, y * S + math.sin(a) * l0,
                    x * S + math.cos(a) * l1, y * S + math.sin(a) * l1), fill=255, width=int(S * 0.006))
    body = body.filter(ImageFilter.GaussianBlur(S * 0.0025))

    # shading: a soft sheen along the upper-left side of the tube
    sheen = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(sheen)
    for i, (x, y) in enumerate(line):
        r = radius(i) * S * 0.55
        ox, oy = -0.35 * radius(i) * S, -0.38 * radius(i) * S
        d.ellipse((x * S + ox - r, y * S + oy - r, x * S + ox + r, y * S + oy + r), fill=255)
    sheen = sheen.filter(ImageFilter.GaussianBlur(S * 0.018))
    sheen = Image.fromarray((np.asarray(sheen) * (np.asarray(body) / 255.0) * 0.55).astype(np.uint8))

    fur = Image.new("RGBA", (S, S), (20, 19, 24, 255))
    hi = Image.new("RGBA", (S, S), (110, 104, 118, 255))
    fur = Image.composite(hi, fur, sheen)
    # fine hair texture
    tex = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(tex)
    for i in range(0, n, 1):
        x, y = line[i]
        r = radius(i) * S
        for _ in range(6):
            a = rng.uniform(0, 2 * math.pi)
            rr = rng.uniform(0, r)
            px_, py_ = x * S + math.cos(a) * rr, y * S + math.sin(a) * rr
            j = min(n - 1, i + 2)
            tx, ty = (line[j][0] - x), (line[j][1] - y)
            ln = math.hypot(tx, ty) or 1
            tx, ty = tx / ln * S * 0.03, ty / ln * S * 0.03
            d.line((px_, py_, px_ + tx, py_ + ty), fill=rng.randint(40, 110), width=int(S * 0.004))
    tex = tex.filter(ImageFilter.GaussianBlur(S * 0.0015))
    fur = Image.composite(Image.new("RGBA", (S, S), (120, 116, 128, 255)), fur,
                          Image.fromarray((np.asarray(tex) * 0.35).astype(np.uint8)))
    fur.putalpha(body)
    out = _resize(fur, (SIZE, SIZE))
    # contact shadow, like the head
    a = out.getchannel("A").filter(ImageFilter.GaussianBlur(3)).point(lambda v: int(v * 0.25))
    sh = Image.new("RGBA", (SIZE, SIZE), (8, 8, 16, 0))
    shifted = Image.new("L", (SIZE, SIZE), 0)
    shifted.paste(a, (0, 3))
    sh.putalpha(shifted)
    sh.alpha_composite(out)
    sh.save(path, optimize=True)


def _catmull(points, per=14):
    pts = points
    n = len(pts)
    out = []
    for i in range(n):
        p0, p1, p2, p3 = pts[(i - 1) % n], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
        for k in range(per):
            t = k / per
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * ((2 * p1[c]) + (-p0[c] + p2[c]) * t + (2 * p0[c] - 5 * p1[c] + 4 * p2[c] - p3[c]) * t2
                                    + (-p0[c] + 3 * p1[c] - 3 * p2[c] + p3[c]) * t3) for c in range(2)))
    return out


FLAME = [(64, 120), (36, 108), (24, 84), (30, 60), (38, 44), (42, 30), (52, 46), (60, 26), (66, 6),
         (78, 30), (86, 46), (94, 30), (100, 48), (104, 66), (106, 88), (94, 110)]


def draw_flame(path, body, line, inner, eyes):
    """A cute little flame: body colour, outline, inner flame and two dot eyes."""
    S = 128 * SS
    sc = SS
    outer = [(x * sc, y * sc) for x, y in _catmull(FLAME)]
    cx, cy = 64 * sc, 84 * sc
    core = [(cx + (x - cx) * 0.48, cy + 8 * sc + (y - cy) * 0.48) for x, y in outer]
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.polygon(outer, fill=line)
    shrunk = [(cx + (x - cx) * 0.9, cy + 3 * sc + (y - cy) * 0.9) for x, y in outer]
    d.polygon(shrunk, fill=body)
    d.polygon(core, fill=inner)
    for ex in (52, 76):
        d.ellipse(((ex - 4.2) * sc, 80 * sc, (ex + 4.2) * sc, 92 * sc), fill=eyes)
        d.ellipse(((ex - 1.6) * sc, 82 * sc, (ex + 0.8) * sc, 85.4 * sc), fill=body)   # catch-light
    d.arc((58 * sc, 88 * sc, 70 * sc, 98 * sc), 20, 160, fill=eyes, width=int(2.2 * sc))  # smile
    out = _resize(img, (128, 128))
    glow = out.getchannel("A").filter(ImageFilter.GaussianBlur(5)).point(lambda v: int(v * 0.35))
    g = Image.new("RGBA", (128, 128), line[:3] + (0,))
    g.putalpha(glow)
    g.alpha_composite(out)
    g.save(path, optimize=True)


def draw_spark(path, fill, edge):
    S = 64 * SS
    c = S / 2
    pts = []
    for i in range(8):
        a = i * math.pi / 4 - math.pi / 2
        r = c * (0.95 if i % 2 == 0 else 0.28)
        pts.append((c + math.cos(a) * r, c + math.sin(a) * r))
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.polygon(pts, fill=edge)
    d.polygon([(c + (x - c) * 0.78, c + (y - c) * 0.78) for x, y in pts], fill=fill)
    _resize(img, (64, 64)).save(path, optimize=True)


def draw_alert(path):
    """Glass speech bubble with a '!' (the unread / attention marker)."""
    S = 128 * SS
    sc = SS
    shape = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(shape)
    d.ellipse((10 * sc, 10 * sc, 112 * sc, 100 * sc), fill=255)
    d.polygon([(76 * sc, 88 * sc), (104 * sc, 122 * sc), (96 * sc, 80 * sc)], fill=255)
    shape = shape.filter(ImageFilter.GaussianBlur(sc * 1.2)).point(lambda v: 255 if v > 128 else 0)
    # translucent lavender glass with a top-left light
    yy, xx = np.mgrid[0:S, 0:S] / S
    t = np.clip((xx * 0.6 + yy * 0.9) / 1.2, 0, 1)
    top, bot = np.array([214, 214, 255]), np.array([118, 112, 186])
    rgb = top * (1 - t[..., None]) + bot * t[..., None]
    a = np.asarray(shape) / 255.0 * (0.62 - 0.18 * t)
    img = Image.fromarray(np.dstack([rgb, a * 255]).astype(np.uint8), "RGBA")
    # bright rim + outer glow
    edge = Image.fromarray(np.asarray(shape)).filter(ImageFilter.FIND_EDGES).filter(ImageFilter.MaxFilter(9))
    rim = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    rim.putalpha(edge.point(lambda v: int(v * 0.9)))
    glow = Image.new("RGBA", (S, S), (235, 235, 255, 0))
    glow.putalpha(edge.filter(ImageFilter.GaussianBlur(sc * 4)).point(lambda v: min(255, int(v * 1.4))))
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.alpha_composite(glow)
    out.alpha_composite(img)
    out.alpha_composite(rim)
    # the '!'
    d = ImageDraw.Draw(out)
    d.rounded_rectangle((55 * sc, 24 * sc, 69 * sc, 66 * sc), radius=7 * sc, fill=(255, 255, 255, 250))
    d.ellipse((54.5 * sc, 72 * sc, 69.5 * sc, 87 * sc), fill=(255, 255, 255, 250))
    _resize(out, (128, 128)).save(path, optimize=True)


def theme_assets(out_dir):
    draw_tail(os.path.join(out_dir, "tail.png"))
    draw_flame(os.path.join(out_dir, "fire_white.png"), body=(252, 252, 255, 255), line=(22, 22, 28, 255),
               inner=(214, 214, 224, 255), eyes=(22, 22, 28, 255))
    draw_flame(os.path.join(out_dir, "fire_black.png"), body=(26, 26, 32, 255), line=(250, 250, 255, 255),
               inner=(70, 70, 82, 255), eyes=(250, 250, 255, 255))
    draw_spark(os.path.join(out_dir, "spark_white.png"), fill=(255, 255, 255, 255), edge=(24, 24, 30, 255))
    draw_spark(os.path.join(out_dir, "spark_black.png"), fill=(24, 24, 30, 255), edge=(255, 255, 255, 255))
    draw_alert(os.path.join(out_dir, "alert.png"))


def build(src_path, out_dir, geom):
    src = Image.open(src_path).convert("RGBA")
    cutout = "cutout" in geom
    if cutout:
        src = cut_out_head(src, geom)
    os.makedirs(out_dir, exist_ok=True)
    eyes, ears = geom["eyes"], geom["ears"]

    def frame(name, fn=None, sleepy=False):
        img = src.copy()
        if fn:
            fn(img)
        finish(img, geom, os.path.join(out_dir, f"{name}.png"), sleepy=sleepy, cutout=cutout)

    frame("base")
    frame("blink_half", lambda im: [eyelid(im, e, 0.55) for e in eyes])
    frame("blink", lambda im: [eyelid(im, e, 1.0, "down") for e in eyes])
    frame("happy", lambda im: [eyelid(im, e, 1.0, "up") for e in eyes])
    frame("sleep", lambda im: [eyelid(im, e, 1.0, "down") for e in eyes], sleepy=True)
    frame("ear_left", lambda im: twitch_ear(im, ears[0]))
    frame("ear_right", lambda im: twitch_ear(im, ears[1]))
    frame("ears_both", lambda im: [twitch_ear(im, e, 0.8) for e in ears])
    frame("look_left", lambda im: [shift_pupils(im, e, -7) for e in eyes])
    frame("look_right", lambda im: [shift_pupils(im, e, 7) for e in eyes])

    # app / tray / notification icon: the floating head itself (no ring, no background)
    Image.open(os.path.join(out_dir, "base.png")).save(os.path.join(out_dir, "icon.png"), optimize=True)
    theme_assets(out_dir)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("out_dir")
    ap.add_argument("--geometry")
    ap.add_argument("--plain", action="store_true", help="plain crop, no facial edits")
    a = ap.parse_args()
    if a.plain:
        os.makedirs(a.out_dir, exist_ok=True)
        plain_frames(a.source, a.out_dir)
        return 0
    geom = DEFAULT_GEOMETRY
    if a.geometry:
        with open(a.geometry) as f:
            geom = json.load(f)
    build(a.source, a.out_dir, geom)
    return 0


if __name__ == "__main__":
    sys.exit(main())
