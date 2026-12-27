#!/usr/bin/env python3
"""Kushum's character pipeline: expression images -> sprites -> animations.

Kushum's look comes from a set of hand-picked expression images (one per
role: base face, half-closed eyes, closed eyes, happy squint, glances, ear
poses). They all share one framing, so every frame is built as *the base
face plus only the region that changes* (eyes or ears), blended through a
feathered mask. The rest of the face is pixel-identical across frames, which
keeps Kushum's identity stable and avoids shimmer when frames swap.

  make_character.py import ROLES.json     cut each image out of its backdrop
                                          into assets/character/<role>.png
  make_character.py build [--no-previews] sprites + effect pieces + animations

Outputs
  assets/sprites/*.png            face frames (incl. in-betweens and combos),
                                  tail, glow, back flames, glitter, fire
                                  sprinkles, icon; plus animations.json
  assets/animations/<state>/      frames/NNN.png, sheet.png, preview.gif,
                                  anim.json (timings)
  assets/animations/effects/      fire/ and glitter/ previews

Only Pillow and NumPy are needed.
"""
import argparse
import json
import math
import os
import random
import shutil
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHAR = os.path.join(ROOT, "assets", "character")
SPRITES = os.path.join(ROOT, "assets", "sprites")
ANIM = os.path.join(ROOT, "assets", "animations")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import make_sprites as ms  # noqa: E402  (flames/sparks for notification sprinkles)

WORK = 1024          # working resolution of the role images
SIZE = 256           # sprite size
SS = 4

ROLES = ["base", "sleepy", "closed", "sleep", "happy", "look_left", "look_right",
         "ears_perked", "ear_left", "ear_right"]

# where each role differs from the base face (fractions of the 1024 canvas)
EYE_ZONE = (0.18, 0.39, 0.84, 0.66)      # x0, y0, x1, y1
EAR_ZONE = (0.0, 0.0, 1.0, 0.46)
ZONE = {"sleepy": EYE_ZONE, "closed": EYE_ZONE, "sleep": EYE_ZONE, "happy": EYE_ZONE,
        "look_left": EYE_ZONE, "look_right": EYE_ZONE,
        "ears_perked": EAR_ZONE, "ear_left": EAR_ZONE, "ear_right": EAR_ZONE}

# sprite name -> list of (role, weight) applied on top of the base face, in order
RECIPES = {
    "base": [],
    "blink_soft": [("sleepy", 0.5)],
    "blink_half": [("sleepy", 1.0)],
    "blink_deep": [("sleepy", 1.0), ("closed", 0.5)],
    "blink": [("closed", 1.0)],
    "sleep": [("sleep", 1.0)],
    "happy_soft": [("happy", 0.5)],
    "happy": [("happy", 1.0)],
    "look_left_soft": [("look_left", 0.5)],
    "look_left": [("look_left", 1.0)],
    "look_right_soft": [("look_right", 0.5)],
    "look_right": [("look_right", 1.0)],
    "ears_both_soft": [("ears_perked", 0.5)],
    "ears_both": [("ears_perked", 1.0)],
    "ear_left_soft": [("ear_left", 0.5)],
    "ear_left": [("ear_left", 1.0)],
    "ear_right_soft": [("ear_right", 0.5)],
    "ear_right": [("ear_right", 1.0)],
    # combined poses (eyes from one image, ears from another)
    "blink_ear_right": [("closed", 1.0), ("ear_right", 1.0)],
    "happy_ears": [("happy", 1.0), ("ears_perked", 1.0)],
    "look_left_ears": [("look_left", 1.0), ("ears_perked", 1.0)],
    "look_right_ears": [("look_right", 1.0), ("ears_perked", 1.0)],
}


# ------------------------------------------------------------------ import
def cut_out(path):
    """Remove the flat grey studio backdrop (and its soft sticker shadow)."""
    im = Image.open(path).convert("RGB")
    a = np.asarray(im).astype(np.float32)
    h, w, _ = a.shape
    border = np.concatenate([a[:8].reshape(-1, 3), a[-8:].reshape(-1, 3),
                             a[:, :8].reshape(-1, 3), a[:, -8:].reshape(-1, 3)])
    bg = np.median(border, 0)
    sm = np.asarray(im.filter(ImageFilter.MedianFilter(3))).astype(np.float32)
    d = np.abs(sm - bg).max(2)
    darker = sm.mean(2) < bg.mean()
    d = np.where(darker, np.maximum(d - 34, 0) * 1.6, d)     # shadow counts as backdrop
    cand = Image.fromarray(((d < 26) * 255).astype(np.uint8)).copy()
    seeds = [(x, 0) for x in range(0, w, 32)] + [(x, h - 1) for x in range(0, w, 32)] + \
            [(0, y) for y in range(0, h, 32)] + [(w - 1, y) for y in range(0, h, 32)]
    for s in seeds:
        if cand.getpixel(s) == 255:
            ImageDraw.floodfill(cand, s, 128, thresh=0)
    bgm = np.asarray(cand) == 128
    fgimg = Image.fromarray(((~bgm) * 255).astype(np.uint8)).copy()
    ImageDraw.floodfill(fgimg, (w // 2, int(h * 0.6)), 200, thresh=0)   # body + attached whiskers
    fg = np.asarray(fgimg) == 200
    core = np.asarray(Image.fromarray((fg * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(7))) == 255
    soft = np.clip((d - 10) / 24, 0, 1)
    alpha = np.where(core, 1.0, np.where(fg, soft, 0.0))
    alpha = np.asarray(Image.fromarray((alpha * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.6)),
                       dtype=np.float32) / 255 * fg
    al = alpha[..., None]
    col = np.where(al > 0.02, (a - (1 - al) * bg) / np.maximum(al, 1e-3), a)   # un-mix the grey
    out = np.dstack([np.clip(col, 0, 255), alpha * 255]).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def cmd_import(roles_json):
    with open(roles_json) as f:
        spec = json.load(f)
    src_dir = spec["source_dir"]
    os.makedirs(CHAR, exist_ok=True)
    for role, fname in spec["roles"].items():
        img = cut_out(os.path.join(src_dir, fname))
        img = _resize(img, (WORK, WORK))
        img.save(os.path.join(CHAR, f"{role}.png"), optimize=True)
        print("imported", role, "<-", fname)
    if spec.get("motion_reference"):
        shutil.copy(os.path.join(src_dir, spec["motion_reference"]), os.path.join(CHAR, "motion_reference.gif"))
    meta = {"roles": spec["roles"], "motion_reference": spec.get("motion_reference"),
            "note": "Cut-out expression images of Kushum (source of truth for her look)."}
    with open(os.path.join(CHAR, "roles.json"), "w") as f:
        json.dump(meta, f, indent=2)


# ------------------------------------------------------------------ helpers
def _resize(img, size):
    return img.convert("RGBa").resize(size, Image.LANCZOS).convert("RGBA")


def _premul(img):
    a = np.asarray(img).astype(np.float32) / 255.0
    return np.dstack([a[..., :3] * a[..., 3:4], a[..., 3:4]])


def _unpremul(p):
    al = p[..., 3:4]
    rgb = np.where(al > 1e-4, p[..., :3] / np.maximum(al, 1e-4), 0)
    return Image.fromarray((np.dstack([rgb, al]) * 255).clip(0, 255).astype(np.uint8), "RGBA")


def _zone_mask(zone, n):
    x0, y0, x1, y1 = (int(v * n) for v in zone)
    m = Image.new("L", (n, n), 0)
    ImageDraw.Draw(m).rectangle((x0, y0, x1, y1), fill=255)
    return np.asarray(m.filter(ImageFilter.GaussianBlur(n * 0.012)), dtype=np.float32) / 255


def change_mask(base_p, role_p, zone):
    """Where a role image differs from the base, inside its zone, feathered."""
    n = base_p.shape[0]
    blur = lambda p: np.asarray(Image.fromarray((p * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.5)),
                                dtype=np.float32) / 255
    b = blur(base_p)
    r = blur(role_p)
    diff = np.abs(b - r).max(2)
    m = Image.fromarray(((diff > 0.09) * 255).astype(np.uint8))
    m = m.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(4))
    return np.clip(np.asarray(m, dtype=np.float32) / 255 * 1.4, 0, 1) * _zone_mask(zone, n)


# ------------------------------------------------------------------ faces
def build_faces(out_dir):
    roles = {r: Image.open(os.path.join(CHAR, f"{r}.png")).convert("RGBA") for r in ROLES}
    base_p = _premul(roles["base"])
    masks = {r: change_mask(base_p, _premul(roles[r]), ZONE[r])[..., None] for r in ROLES if r != "base"}
    role_p = {r: _premul(img) for r, img in roles.items()}
    big = {}
    for name, steps in RECIPES.items():
        p = base_p.copy()
        for role, w in steps:
            m = masks[role] * w
            p = p * (1 - m) + role_p[role] * m
        big[name] = p
    # one shared square crop around everything any frame draws
    union = np.zeros(base_p.shape[:2], bool)
    for p in big.values():
        union |= p[..., 3] > 0.03
    ys, xs = np.nonzero(union)
    cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
    side = max(xs.max() - xs.min(), ys.max() - ys.min()) * 1.03
    box = (int(cx - side / 2), int(cy - side / 2), int(cx + side / 2), int(cy + side / 2))
    os.makedirs(out_dir, exist_ok=True)
    faces = {}
    for name, p in big.items():
        img = _unpremul(p).crop(box)
        img = _resize(img, (SIZE, SIZE))
        img.save(os.path.join(out_dir, f"{name}.png"), optimize=True)
        faces[name] = img
    faces["base"].save(os.path.join(out_dir, "icon.png"), optimize=True)
    # consistency check: outside the eye/ear zones every frame must equal the base face
    base = np.asarray(faces["base"]).astype(np.int16)
    n = SIZE
    keep = np.ones((n, n), bool)
    for z in (EYE_ZONE, EAR_ZONE):
        # zones in sprite coordinates
        zx0 = int((z[0] * WORK - box[0]) / side * n) - 10
        zy0 = int((z[1] * WORK - box[1]) / side * n) - 10
        zx1 = int((z[2] * WORK - box[0]) / side * n) + 10
        zy1 = int((z[3] * WORK - box[1]) / side * n) + 10
        keep[max(0, zy0):max(0, zy1), max(0, zx0):max(0, zx1)] = False
    worst = 0.0
    for name, img in faces.items():
        diff = np.abs(np.asarray(img).astype(np.int16) - base)[keep].max(initial=0)
        worst = max(worst, float(diff))
    print(f"identity check: max pixel change outside eye/ear zones = {worst:.0f}/255 (0 = identical)")
    return faces


# ------------------------------------------------------------------ effects
def draw_glow(path, n=256):
    yy, xx = (np.mgrid[0:n, 0:n] + 0.5) / n - 0.5
    r = np.hypot(xx, yy * 1.08)
    a = 0.78 * np.exp(-(r / 0.27) ** 2) + 0.22 * np.exp(-(r / 0.42) ** 2)
    a *= np.clip((0.5 - r) / 0.16, 0, 1) ** 1.5      # fade to nothing before the edge: no visible square
    t = np.clip(r / 0.5, 0, 1)[..., None]
    inner, outer = np.array([255, 236, 255]), np.array([176, 140, 255])
    rgb = inner * (1 - t) + outer * t
    Image.fromarray(np.dstack([rgb, a * 255]).clip(0, 255).astype(np.uint8), "RGBA").save(path, optimize=True)


def _teardrop(S, cx, base, w, h, lean):
    """One tongue of fire: round bottom, sides sweeping up into a leaning tip."""
    tip = (S * (cx + lean * h), S * (base - h))
    c = (S * cx, S * (base - w))
    pts = []
    for i in range(0, 181, 6):                       # bottom half circle, right -> left
        a = math.radians(i)
        pts.append((c[0] + S * w * math.cos(a), c[1] + S * w * math.sin(a)))
    pts += ms._bezier([(c[0] - S * w, c[1]), (c[0] - S * w * 1.05, c[1] - S * h * 0.42),
                       (tip[0] - S * w * 0.35 + S * lean * h * 0.2, tip[1] + S * h * 0.35), tip], 40)
    pts += ms._bezier([tip, (tip[0] + S * w * 0.45 + S * lean * h * 0.2, tip[1] + S * h * 0.38),
                       (c[0] + S * w * 1.05, c[1] - S * h * 0.4), (c[0] + S * w, c[1])], 40)
    return pts


def _flame_parts(S, sway=0.0):
    return [_teardrop(S, 0.50, 0.93, 0.20, 0.80, 0.05 + sway * 0.4),
            _teardrop(S, 0.36, 0.90, 0.13, 0.50, -0.30 + sway * 0.3),
            _teardrop(S, 0.65, 0.91, 0.13, 0.58, 0.32 + sway * 0.3)]


def draw_back_flame(path, dark=False, sway=0.0):
    S = 192 * SS
    shape = Image.new("L", (S, S), 0)
    for part in _flame_parts(S, sway):
        ImageDraw.Draw(shape).polygon(part, fill=255)
    core = Image.new("L", (S, S), 0)
    ImageDraw.Draw(core).polygon(_teardrop(S, 0.50, 0.90, 0.12, 0.46, 0.04 + sway * 0.3), fill=255)
    shape = shape.filter(ImageFilter.GaussianBlur(S * 0.006))
    core = core.filter(ImageFilter.GaussianBlur(S * 0.02))
    yy = (np.mgrid[0:S, 0:S][0] / S)[..., None]
    t = np.clip((0.95 - yy) / 0.8, 0, 1)            # 0 at the base, 1 at the tip
    if dark:
        body = np.array([22, 20, 28]) * (1 - t) + np.array([58, 50, 78]) * t
        corec = np.array([120, 104, 160])
        glowc = (245, 240, 255)
    else:
        body = np.array([255, 252, 255]) * (1 - t) + np.array([214, 184, 255]) * t
        corec = np.array([255, 255, 255])
        glowc = (196, 160, 255)
    sa = np.asarray(shape, dtype=np.float32) / 255
    alpha = sa * ((1.0 - 0.15 * t[..., 0]) if dark else (0.95 - 0.35 * t[..., 0]))
    ca = np.asarray(core, dtype=np.float32)[..., None] / 255
    rgb = body * (1 - ca * 0.8) + corec * ca * 0.8
    img = Image.fromarray(np.dstack([rgb, alpha * 255]).clip(0, 255).astype(np.uint8), "RGBA")
    # glowing edge
    edge = Image.fromarray((sa * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(S * 0.03))
    glow = Image.new("RGBA", (S, S), glowc + (0,))
    glow.putalpha(edge.point(lambda v: int(v * 0.75)))
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.alpha_composite(glow)
    out.alpha_composite(img)
    if dark:   # thin bright rim so the dark flame reads on dark wallpapers
        rim = Image.fromarray((sa * 255).astype(np.uint8)).filter(ImageFilter.FIND_EDGES) \
            .filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(2))
        r = Image.new("RGBA", (S, S), (255, 255, 255, 0))
        r.putalpha(rim.point(lambda v: int(min(255, v * 2.2) * 0.85)))
        out.alpha_composite(r)
    _resize(out, (192, 192)).save(path, optimize=True)


def draw_glitter(path, n=64, points=4, color=(255, 255, 255), glowc=(214, 190, 255)):
    S = n * SS
    c = S / 2
    pts = []
    for i in range(points * 2):
        ang = i * math.pi / points - math.pi / 2
        r = c * (0.92 if i % 2 == 0 else 0.16)
        pts.append((c + math.cos(ang) * r, c + math.sin(ang) * r))
    shape = Image.new("L", (S, S), 0)
    ImageDraw.Draw(shape).polygon(pts, fill=255)
    halo = Image.new("L", (S, S), 0)
    ImageDraw.Draw(halo).ellipse((c - S * 0.2, c - S * 0.2, c + S * 0.2, c + S * 0.2), fill=255)
    halo = halo.filter(ImageFilter.GaussianBlur(S * 0.1))
    out = Image.new("RGBA", (S, S), glowc + (0,))
    out.putalpha(halo.point(lambda v: int(v * 0.8)))
    star = Image.new("RGBA", (S, S), color + (0,))
    star.putalpha(shape.filter(ImageFilter.GaussianBlur(SS * 0.6)))
    out.alpha_composite(star)
    _resize(out, (n, n)).save(path, optimize=True)


def draw_cartoon_tail(path):
    """Kushum's tail in the same cartoon style as the face: flat black fur, a soft
    sheen and the dark brown outline. Pivot at (0.20, 0.95) of the image."""
    S = SIZE * SS
    line = ms._bezier([(0.20, 0.95), (0.58, 0.93), (0.88, 0.68), (0.80, 0.34)], 90)[:-1] + \
        ms._bezier([(0.80, 0.34), (0.76, 0.12), (0.58, 0.07), (0.53, 0.22)], 60)
    n = len(line)

    def radius(i):
        t = i / (n - 1)
        return 0.080 - 0.026 * t + 0.016 * max(0.0, (t - 0.8) / 0.2) ** 1.5

    def tube(scale, offset=(0, 0)):
        m = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(m)
        for i, (x, y) in enumerate(line):
            r = radius(i) * S * scale
            ox, oy = offset[0] * radius(i) * S, offset[1] * radius(i) * S
            d.ellipse((x * S + ox - r, y * S + oy - r, x * S + ox + r, y * S + oy + r), fill=255)
        return m

    outline = tube(1.0).filter(ImageFilter.GaussianBlur(SS * 0.5))
    body = tube(0.84).filter(ImageFilter.GaussianBlur(SS * 0.5))
    sheen = tube(0.38, (-0.32, -0.36)).filter(ImageFilter.GaussianBlur(S * 0.012))
    sheen = Image.fromarray((np.asarray(sheen) * (np.asarray(body) / 255.0) * 0.6).astype(np.uint8))
    out = Image.new("RGBA", (S, S), (30, 18, 20, 0))
    out.putalpha(outline)
    fur = Image.new("RGBA", (S, S), (46, 42, 44, 0))
    fur.putalpha(body)
    out.alpha_composite(fur)
    hi = Image.new("RGBA", (S, S), (112, 104, 108, 0))
    hi.putalpha(sheen)
    out.alpha_composite(hi)
    _resize(out, (SIZE, SIZE)).save(path, optimize=True)


def build_effects(out_dir):
    draw_glow(os.path.join(out_dir, "glow.png"))
    draw_back_flame(os.path.join(out_dir, "flame_light.png"))
    draw_back_flame(os.path.join(out_dir, "flame_light_b.png"), sway=0.18)
    draw_back_flame(os.path.join(out_dir, "flame_dark.png"), dark=True, sway=-0.12)
    draw_glitter(os.path.join(out_dir, "glitter.png"))
    draw_glitter(os.path.join(out_dir, "glitter_pink.png"), color=(255, 236, 248), glowc=(255, 170, 214))
    draw_glitter(os.path.join(out_dir, "glitter_dot.png"), n=32, points=6)
    draw_cartoon_tail(os.path.join(out_dir, "tail.png"))
    # cute black-and-white flames + sparks sprinkled on a notification
    ms.draw_flame(os.path.join(out_dir, "fire_white.png"), body=(252, 252, 255, 255), line=(22, 22, 28, 255),
                  inner=(214, 214, 224, 255), eyes=(22, 22, 28, 255))
    ms.draw_flame(os.path.join(out_dir, "fire_black.png"), body=(26, 26, 32, 255), line=(250, 250, 255, 255),
                  inner=(70, 70, 82, 255), eyes=(250, 250, 255, 255))
    ms.draw_spark(os.path.join(out_dir, "spark_white.png"), fill=(255, 255, 255, 255), edge=(24, 24, 30, 255))
    ms.draw_spark(os.path.join(out_dir, "spark_black.png"), fill=(24, 24, 30, 255), edge=(255, 255, 255, 255))


# ------------------------------------------------------------------ animations
def validate(seq, faces):
    missing = sorted({f for steps in seq["sequences"].values() for f, _ in steps if f not in faces})
    for st in seq["states"].values():
        for name in st.get("micro", {}):
            if name not in seq["sequences"]:
                missing.append(f"sequence:{name}")
        if st.get("rest_frame") and st["rest_frame"] not in faces:
            missing.append(st["rest_frame"])
    for v in seq.get("transitions", {}).values():
        if v not in seq["sequences"]:
            missing.append(f"sequence:{v}")
    if missing:
        raise SystemExit(f"animations: unknown frames/sequences {missing}")


def _stage(n=320):
    """Preview backdrop: smoky violet glass, like the panel."""
    yy, xx = np.mgrid[0:n, 0:n] / n
    top, bot = np.array([46, 36, 72]), np.array([22, 18, 34])
    rgb = top * (1 - yy[..., None]) + bot * yy[..., None]
    return Image.fromarray(np.dstack([rgb, np.full((n, n), 255)]).astype(np.uint8), "RGBA")


def compose_preview(face, effects, t, n=240, boost=1.0, sleeping=False):
    """Approximate the shell's layer stack for previews: glow, flames, glitter, tail, face."""
    img = _stage(n)
    head = int(n * 0.62)
    bob = int(math.sin(t * 2 * math.pi / 3.4) * n * 0.015)
    ox, oy = (n - head) // 2, int(n * 0.22) + bob
    g = effects["glow"].resize((int(head * 1.75),) * 2, Image.LANCZOS)
    ga = g.getchannel("A").point(lambda v: int(v * (0.55 if sleeping else 0.7) * boost))
    g.putalpha(ga)
    img.alpha_composite(g, (ox + head // 2 - g.width // 2, oy + int(head * 0.55) - g.height // 2))
    if not sleeping:
        for k, (fx, fy, fs, name, ph) in enumerate([(0.10, 0.12, 0.42, "flame_light", 0.0), (0.30, -0.06, 0.46, "flame_dark", 1.3),
                                                    (0.56, -0.08, 0.48, "flame_light_b", 2.1), (0.78, 0.10, 0.42, "flame_light", 0.7)]):
            s = fs * (1 + 0.06 * math.sin(t * 2 * math.pi / 0.9 + ph)) * boost
            fl = effects[name].resize((int(head * s), int(head * s * (1 + 0.05 * math.sin(t * 7 + ph)))), Image.LANCZOS)
            img.alpha_composite(fl, (ox + int(head * fx) - fl.width // 2 + int(head * 0.08),
                                     oy + int(head * fy) - int(fl.height * 0.35)))
        rng = random.Random(int(t * 3))
        for _ in range(4 if boost <= 1 else 8):
            a = rng.uniform(0, 2 * math.pi)
            r = rng.uniform(0.55, 0.72) * head
            s = int(head * rng.uniform(0.07, 0.14))
            gl = effects["glitter"].resize((s, s), Image.LANCZOS)
            img.alpha_composite(gl, (int(ox + head / 2 + math.cos(a) * r - s / 2), int(oy + head * 0.5 + math.sin(a) * r * 0.8 - s / 2)))
    tail = effects["tail"].resize((int(head * 0.8),) * 2, Image.LANCZOS)
    img.alpha_composite(tail, (ox + int(head * 0.80 - tail.width * 0.20), oy + int(head * 0.84 - tail.height * 0.95)))
    img.alpha_composite(face.resize((head, head), Image.LANCZOS), (ox, oy))
    return img


def build_animations(seq, faces, effects_dir, previews=True):
    effects = {k: Image.open(os.path.join(effects_dir, f"{k}.png")).convert("RGBA")
               for k in ("glow", "flame_light", "flame_light_b", "flame_dark", "glitter", "tail")}
    groups = {
        "idle": ["blink", "glance_left", "reference_cycle", "glance_right", "ear_twitch_right"],
        "blink": ["blink"],
        "curious": ["curious"],
        "attention": ["attention"],
        "working": ["slow_blink", "glance_right"],
        "sleepy": ["sleepy_blink", "sleepy_nod"],
        "sleeping": ["sleep_breath"],
        "happy": ["happy"],
        "wake_up": ["wake_up"],
        "notification": ["notification", "perk"],
        "celebrate": ["celebrate"],
        "fall_asleep": ["fall_asleep"],
    }
    for state, names in groups.items():
        d = os.path.join(ANIM, state)
        fd = os.path.join(d, "frames")
        shutil.rmtree(fd, ignore_errors=True)
        os.makedirs(fd, exist_ok=True)
        steps = []
        for nm in names:
            for f, ms_ in seq["sequences"][nm]:
                steps.append([f, ms_ if ms_ > 0 else (900 if state in ("sleeping",) else 400)])
        frames = []
        for f, _ in steps:
            if not os.path.exists(os.path.join(fd, f"{f}.png")):
                faces[f].save(os.path.join(fd, f"{f}.png"), optimize=True)
            frames.append(faces[f])
        sheet = Image.new("RGBA", (SIZE * len(frames), SIZE), (0, 0, 0, 0))
        for i, fr in enumerate(frames):
            sheet.paste(fr, (i * SIZE, 0))
        sheet.save(os.path.join(d, "sheet.png"), optimize=True)
        meta = {"state": state, "description": seq["states"].get(state, {}).get("description", ""),
                "sequences": names, "steps": steps, "frame_size": SIZE,
                "total_ms": sum(m for _, m in steps)}
        with open(os.path.join(d, "anim.json"), "w") as f:
            json.dump(meta, f, indent=2)
        if previews:
            gif, durs, t = [], [], 0.0
            boost = 1.25 if state in ("notification", "attention", "celebrate") else 1.0
            for f, ms_ in steps:
                # split long holds so the float/flames keep moving in the preview
                parts = max(1, ms_ // 160)
                for _ in range(parts):
                    gif.append(compose_preview(faces[f], effects, t, boost=boost,
                                               sleeping=state in ("sleeping", "fall_asleep")).convert("RGB"))
                    durs.append(max(20, ms_ // parts))
                    t += ms_ / parts / 1000
            gif[0].save(os.path.join(d, "preview.gif"), save_all=True, append_images=gif[1:], duration=durs,
                        loop=0, optimize=True)
    # effect previews: flames flicker and glitter twinkle on their own
    for kind in ("fire", "glitter"):
        d = os.path.join(ANIM, "effects", kind)
        fd = os.path.join(d, "frames")
        shutil.rmtree(fd, ignore_errors=True)
        os.makedirs(fd, exist_ok=True)
        frames = []
        for i in range(24):
            t = i / 12
            img = _stage(192)
            if kind == "fire":
                for k, (fx, name, ph) in enumerate([(0.28, "flame_light", 0), (0.5, "flame_dark", 1.4), (0.72, "flame_light_b", 2.4)]):
                    s = 0.62 * (1 + 0.07 * math.sin(t * 2 * math.pi / 0.85 + ph))
                    fl = effects[name].resize((int(192 * s * 0.8), int(192 * s * (1 + 0.06 * math.sin(t * 8 + ph)))), Image.LANCZOS)
                    img.alpha_composite(fl, (int(192 * fx - fl.width / 2), int(192 * 0.92 - fl.height)))
            else:
                rng = random.Random(7)
                for k in range(9):
                    x, y = rng.uniform(0.15, 0.85), rng.uniform(0.15, 0.85)
                    ph = rng.uniform(0, 1)
                    v = max(0.0, math.sin((t + ph) * math.pi))
                    s = int(192 * 0.16 * (0.3 + v))
                    if s < 3:
                        continue
                    gl = effects["glitter"].resize((s, s), Image.LANCZOS)
                    gl.putalpha(gl.getchannel("A").point(lambda a, v=v: int(a * v)))
                    img.alpha_composite(gl, (int(192 * x - s / 2), int(192 * (y - 0.05 * t) - s / 2)))
            img.save(os.path.join(fd, f"{i:03d}.png"), optimize=True)
            frames.append(img)
        sheet = Image.new("RGBA", (192 * len(frames), 192))
        for i, fr in enumerate(frames):
            sheet.paste(fr, (i * 192, 0))
        sheet.save(os.path.join(d, "sheet.png"), optimize=True)
        frames[0].convert("RGB").save(os.path.join(d, "preview.gif"), save_all=True,
                                      append_images=[f.convert("RGB") for f in frames[1:]], duration=80, loop=0)
        with open(os.path.join(d, "anim.json"), "w") as f:
            json.dump({"effect": kind, "frames": len(frames), "frame_ms": 80,
                       "runtime": seq["effects"]["fire" if kind == "fire" else "glitter"]}, f, indent=2)


def cmd_build(previews=True):
    with open(os.path.join(ANIM, "sequences.json")) as f:
        seq = json.load(f)
    os.makedirs(SPRITES, exist_ok=True)
    faces = build_faces(SPRITES)
    build_effects(SPRITES)
    validate(seq, faces)
    runtime = {k: seq[k] for k in ("version", "states", "sequences", "transitions", "effects")}
    with open(os.path.join(SPRITES, "animations.json"), "w") as f:
        json.dump(runtime, f, separators=(",", ":"))
    build_animations(seq, faces, SPRITES, previews)
    # the old photo-based theme piece is no longer used
    for stale in ("alert.png",):
        p = os.path.join(SPRITES, stale)
        if os.path.exists(p):
            os.remove(p)
    print(f"sprites: {len(faces)} face frames + effects -> {SPRITES}")
    print(f"animations -> {ANIM}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    im = sub.add_parser("import")
    im.add_argument("roles_json")
    b = sub.add_parser("build")
    b.add_argument("--no-previews", action="store_true")
    a = ap.parse_args()
    if a.cmd == "import":
        cmd_import(a.roles_json)
    else:
        cmd_build(not a.no_previews)
    return 0


if __name__ == "__main__":
    sys.exit(main())
