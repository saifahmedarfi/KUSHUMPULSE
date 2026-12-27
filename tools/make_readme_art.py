#!/usr/bin/env python3
"""Build the animated README hero (docs/hero.svg).

Input: docs/kushum-vector.svg and docs/kushum-vector-blink.svg, colour vector
traces of Kushum's cartoon face (the base and blink frames from
tools/make_character.py rendered at 512 x 512, traced with vtracer defaults).
Outputs, each one self-contained SVG with CSS animations (GitHub renders those
in <img>, but never loads files an SVG links to, so images are embedded):
  docs/hero.svg      Kushum floating, blinking and swishing their tail,
                     violet flames behind them, black-and-white flames,
                     glitter, the "! 3" notification badge,
                     and floating glass UI cards (drawn as vectors).
  docs/showcase.svg  the real UI (docs/shots/*.png, screenshots from the
                     headless test shell, tools/devshell.sh) floating over
                     the same colourful glow.

    python3 tools/make_readme_art.py
"""
import base64
import io
import os
import re

from PIL import Image

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DOCS = os.path.join(ROOT, "docs")

W, H = 1200, 560
FONT = "'Inter','Segoe UI','Helvetica Neue',Arial,sans-serif"
HEAD = 250                      # head size on the canvas
HX, HY = 475, 150               # head top-left
K = HEAD / 512.0


def head_paths(name="kushum-vector.svg"):
    svg = open(os.path.join(DOCS, name)).read()
    body = svg[svg.index(">", svg.index("<svg")) + 1:svg.rindex("</svg>")]
    return re.sub(r"\s*\n\s*", "", body)


def flame(cls, x, y, s, delay, dark):
    fill, inner, line, eye = ("#1d1c22", "#45434d", "#ffffff", "#ffffff") if dark else \
        ("#ffffff", "#ffe9f6", "#1d1c22", "#1d1c22")
    return f'''<g transform="translate({x} {y}) scale({s})"><g class="fl" style="animation-delay:{delay}s">
  <g class="flick" style="animation-delay:{delay}s">
    <path d="M0-62C8-44 30-30 29-4C28 16 15 26 0 26C-15 26-28 16-29-4C-30-20-19-28-14-40C-11-30-7-27-4-26C-6-38-5-50 0-62Z"
      fill="{fill}" stroke="{line}" stroke-width="3.2" stroke-linejoin="round"/>
    <path d="M0-30C5-20 15-12 14 2C13 13 7 18 0 18C-7 18-14 13-14 2C-14-8-7-12-5-20C-3-14 0-12 0-30Z" fill="{inner}" opacity=".9"/>
    <ellipse cx="-6.5" cy="0" rx="2.6" ry="3.4" fill="{eye}"/>
    <ellipse cx="6.5" cy="0" rx="2.6" ry="3.4" fill="{eye}"/>
    <path d="M-4 7Q0 11 4 7" fill="none" stroke="{eye}" stroke-width="2" stroke-linecap="round"/>
  </g>
</g></g>'''


def spark(x, y, s, color, delay):
    return (f'<g transform="translate({x} {y}) scale({s})"><path class="sp" style="animation-delay:{delay}s" '
            f'd="M0-14C1.5-4 4-1.5 14 0C4 1.5 1.5 4 0 14C-1.5 4-4 1.5-14 0C-4-1.5-1.5-4 0-14Z" fill="{color}"/></g>')


def card(x, y, w, h, r, inner, cls, delay):
    return f'''<g class="{cls}" style="animation-delay:{delay}s"><g transform="translate({x} {y})">
  <rect width="{w}" height="{h}" rx="{r}" fill="url(#glass)" stroke="url(#rim)" stroke-width="1.4" filter="url(#shadow)"/>
  <rect x="1" y="1" width="{w - 2}" height="{h * 0.45:.0f}" rx="{r - 1}" fill="url(#sheen)"/>
  {inner}
</g></g>'''


def mini_head(x, y, d):
    s = d / 512.0
    return (f'<circle cx="{x + d / 2}" cy="{y + d / 2}" r="{d / 2 + 3}" fill="#ffffff" fill-opacity=".14" stroke="#ffffff" stroke-opacity=".35"/>'
            f'<use href="#kushum" transform="translate({x + d * 0.08} {y + d * 0.06}) scale({s * 0.84})"/>')


def text(x, y, s, t, size, weight=500, color="#ffffff", opacity=1, anchor="start"):
    return (f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" font-weight="{weight}" fill="{color}" '
            f'fill-opacity="{opacity}" text-anchor="{anchor}">{t}</text>')


def pill(x, y, w, h, label, grad="url(#pillGrad)", color="#ffffff", size=13, weight=650):
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{h / 2}" fill="{grad}"/>'
            + text(x + w / 2, y + h / 2 + size * 0.36, 0, label, size, weight, color, anchor="middle"))


def chip(x, y, w, label, on=False):
    fill = 'fill="#ffffff" fill-opacity=".92"' if on else 'fill="#ffffff" fill-opacity=".1" stroke="#ffffff" stroke-opacity=".25"'
    return (f'<rect x="{x}" y="{y}" width="{w}" height="24" rx="12" {fill}/>'
            + text(x + w / 2, y + 16, 0, label, 11.5, 600, "#1d1c22" if on else "#ffffff", anchor="middle"))


def build():
    head = head_paths()
    head_blink = head_paths("kushum-vector-blink.svg")
    tail_base = (HX + 405 * K, HY + 430 * K)

    # --- floating UI cards -------------------------------------------------
    panel = card(838, 46, 326, 318, 26, "".join([
        mini_head(20, 20, 54),
        text(88, 38, 0, "Kushum  |  Sun 27", 12.5, 500, opacity=.7),
        text(88, 62, 0, "Good evening!", 21, 750),
        f'<rect x="88" y="72" width="214" height="22" rx="11" fill="#ffffff" fill-opacity=".1"/>',
        text(98, 87, 0, "3 active · 7 tasks · 12 ideas · 4 done", 11, 600, opacity=.85),
        chip(20, 106, 64, "Gentle", True), chip(90, 106, 56, "Strict"), chip(152, 106, 68, "Chaotic"),
        '<rect x="14" y="144" width="298" height="74" rx="18" fill="#ffffff" fill-opacity=".08" stroke="#ffffff" stroke-opacity=".14"/>',
        text(30, 170, 0, "UP NEXT", 10.5, 750, opacity=.6),
        text(30, 194, 0, "Thesis draft, chapter 3", 15.5, 700),
        pill(222, 166, 76, 30, "▶  Start"),
        '<rect x="14" y="228" width="298" height="76" rx="18" fill="#ffffff" fill-opacity=".06" stroke="#ffffff" stroke-opacity=".12"/>',
        text(30, 252, 0, "ACTIVE PROJECTS", 10.5, 750, opacity=.6),
        '<circle cx="36" cy="273" r="5" fill="#7cf3c0"/>', text(48, 277, 0, "Portfolio site", 13, 600),
        text(296, 277, 0, "today", 11.5, 500, opacity=.6, anchor="end"),
        '<circle cx="36" cy="293" r="5" fill="#ffb86b"/>', text(48, 297, 0, "Saline research", 13, 600),
        text(296, 297, 0, "3 days", 11.5, 500, opacity=.6, anchor="end"),
    ]), "float a", 0)

    toast = card(36, 70, 352, 120, 22, "".join([
        mini_head(16, 18, 40),
        text(68, 34, 0, "Kushum says", 12, 700, opacity=.7),
        text(68, 56, 0, "It's been 3 days since you touched", 14, 600),
        text(68, 75, 0, "Saline research. Restart gently?", 14, 600),
        chip(68, 84, 58, "Start", True), chip(132, 84, 64, "Snooze"),
    ]), "float b", -1.6)

    capture = card(70, 392, 336, 62, 31, "".join([
        mini_head(12, 11, 40),
        text(64, 37, 0, "New idea… Enter to save", 14.5, 500, opacity=.55),
        '<circle cx="303" cy="31" r="19" fill="url(#pillGrad)"/>',
        '<path d="M303 40V23M296 30l7-7 7 7" stroke="#fff" stroke-width="2.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
    ]), "float c", -3.1)

    chat = card(812, 398, 356, 84, 22, "".join([
        '<rect x="16" y="18" width="48" height="48" rx="14" fill="url(#chatGrad)"/>',
        '<path d="M28 34h24M28 42h18M28 50h12" stroke="#fff" stroke-width="3" stroke-linecap="round"/>',
        text(78, 36, 0, "“Saline” in Gemini seems important", 13.5, 650),
        text(78, 56, 0, "to you (6 different days).", 13.5, 500, opacity=.75),
        pill(254, 46, 88, 26, "Make project", size=11.5),
    ]), "float d", -2.2)

    # --- Kushum ------------------------------------------------------------
    # violet flames behind the head, like the companion's fire layer
    tongues = "".join(
        f'<g transform="translate({HX + dx} {HY + dy}) rotate({rot}) scale({sc})"><g class="bf" style="animation-delay:{dl}s">'
        f'<path d="M0 0C-34 0-46-30-38-56C-32-74-18-84-14-104C-6-90-4-80-2-70C4-96 14-112 30-124C24-100 36-84 40-62C46-34 32 0 0 0Z" '
        f'fill="url(#{"flameDark" if dark else "flameLight"})" stroke="#ffffff" stroke-opacity="{.75 if dark else .0}" stroke-width="3"/></g></g>'
        for dx, dy, rot, sc, dl, dark in [
            (84, 98, -18, 0.72, 0.0, True), (112, 64, -8, 1.15, 0.35, False), (160, 58, 4, 1.25, 0.7, False),
            (204, 70, 16, 1.1, 0.2, False), (222, 102, 20, 0.7, 0.55, True)])
    flames = "".join(flame("fl", HX + dx, HY + dy, s, dl, dark) for dx, dy, s, dl, dark in [
        (-45, 175, 0.95, 0.0, False), (290, 50, 0.95, 0.5, True), (40, -15, 0.8, 1.1, True),
        (215, -30, 0.85, 1.6, False), (-15, 262, 0.75, 2.1, True), (295, 185, 0.8, 2.6, False),
        (125, -50, 0.7, 3.0, False)])
    sparks = "".join([
        spark(HX - 80, HY + 20, 1.1, "#ffd36e", 0.2), spark(HX + 330, HY - 10, 0.9, "#7cf3ff", 0.9),
        spark(HX + 350, HY + 250, 0.8, "#ff7ac6", 1.7), spark(HX - 70, HY + 260, 0.9, "#b38cff", 2.4),
        spark(HX + 160, HY - 70, 0.7, "#7cf3c0", 1.2), spark(HX + 60, HY + 300, 0.6, "#ffd36e", 3.0),
    ])
    bubble = f'''<g class="pop"><g transform="translate({HX - 30} {HY + 30})" filter="url(#shadow)">
  <rect x="0" y="0" width="74" height="46" rx="16" fill="url(#badgeGrad)" stroke="#ffffff" stroke-width="3"/>
  <path d="M22 11H30L28.8 28H23.2Z" fill="#fff"/><circle cx="26" cy="35" r="3.6" fill="#fff"/>
  <text x="50" y="33" text-anchor="middle" font-family="{FONT}" font-size="24" font-weight="800" fill="#ffffff">3</text>
</g></g>'''
    kushum = f'''<g class="float k">
  <circle cx="{HX + HEAD / 2}" cy="{HY + HEAD * 0.55}" r="{HEAD * 0.78}" fill="url(#halo)"/>
  <g class="backfire">{tongues}</g>
  <ellipse class="shadow" cx="{HX + HEAD / 2}" cy="{HY + HEAD + 52}" rx="96" ry="12" fill="#1a1530" opacity=".28"/>
  <g class="tail" style="transform-origin:{tail_base[0]:.1f}px {tail_base[1]:.1f}px">
    <path d="M{tail_base[0]:.1f} {tail_base[1]:.1f}C{tail_base[0] + 70:.1f} {tail_base[1] + 6:.1f} {tail_base[0] + 96:.1f} {tail_base[1] - 46:.1f} {tail_base[0] + 82:.1f} {tail_base[1] - 92:.1f}
             C{tail_base[0] + 72:.1f} {tail_base[1] - 124:.1f} {tail_base[0] + 92:.1f} {tail_base[1] - 150:.1f} {tail_base[0] + 118:.1f} {tail_base[1] - 140:.1f}"
      stroke="#ffffff" stroke-opacity=".9" stroke-width="22" fill="none" stroke-linecap="round"/>
    <path d="M{tail_base[0]:.1f} {tail_base[1]:.1f}C{tail_base[0] + 70:.1f} {tail_base[1] + 6:.1f} {tail_base[0] + 96:.1f} {tail_base[1] - 46:.1f} {tail_base[0] + 82:.1f} {tail_base[1] - 92:.1f}
             C{tail_base[0] + 72:.1f} {tail_base[1] - 124:.1f} {tail_base[0] + 92:.1f} {tail_base[1] - 150:.1f} {tail_base[0] + 118:.1f} {tail_base[1] - 140:.1f}"
      stroke="#1d1c22" stroke-width="16" fill="none" stroke-linecap="round"/>
  </g>
  <g class="tilt" style="transform-origin:{HX + HEAD / 2}px {HY + HEAD * 0.9}px">
    <g transform="translate({HX} {HY}) scale({K:.5f})"><use href="#kushum"/><g class="blinkface"><use href="#kushumBlink"/></g></g>
  </g>
</g>'''

    blobs = "".join(
        f'<circle class="blob" style="animation-duration:{d}s;animation-delay:{-dl}s" cx="{x}" cy="{y}" r="{r}" fill="{c}"/>'
        for x, y, r, c, d, dl in [
            (600, 270, 180, "#a98bff", 16, 0), (450, 220, 130, "#ff7ac6", 19, 4), (760, 300, 140, "#5ee7ff", 21, 8),
            (580, 350, 100, "#ffd36e", 17, 2), (690, 200, 110, "#7cf3c0", 23, 11)])

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img"
     aria-label="Kushum, a black-and-white cat, floating on the desktop among glass KushumPulse cards">
<title>KushumPulse: Kushum floating on your desktop</title>
<defs>
  <g id="kushum">{head}</g>
  <g id="kushumBlink">{head_blink}</g>
  <radialGradient id="halo"><stop offset="0" stop-color="#f6e9ff" stop-opacity=".75"/>
    <stop offset=".55" stop-color="#b08cff" stop-opacity=".28"/><stop offset="1" stop-color="#b08cff" stop-opacity="0"/></radialGradient>
  <linearGradient id="flameLight" x1="0" y1="1" x2="0" y2="0">
    <stop offset="0" stop-color="#ffffff"/><stop offset=".55" stop-color="#e2d2ff"/><stop offset="1" stop-color="#b08cff"/></linearGradient>
  <linearGradient id="flameDark" x1="0" y1="1" x2="0" y2="0">
    <stop offset="0" stop-color="#3a3250"/><stop offset="1" stop-color="#16141e"/></linearGradient>
  <linearGradient id="badgeGrad" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#ff7aa8"/><stop offset="1" stop-color="#e8336e"/></linearGradient>
  <linearGradient id="glass" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#3a3550" stop-opacity=".86"/><stop offset="1" stop-color="#1c1a2a" stop-opacity=".9"/>
  </linearGradient>
  <linearGradient id="rim" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#ffffff" stop-opacity=".6"/><stop offset=".5" stop-color="#ffffff" stop-opacity=".12"/>
    <stop offset="1" stop-color="#c7b8ff" stop-opacity=".45"/>
  </linearGradient>
  <linearGradient id="sheen" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#ffffff" stop-opacity=".12"/><stop offset="1" stop-color="#ffffff" stop-opacity="0"/>
  </linearGradient>
  <linearGradient id="pillGrad" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#ff7ac6"/><stop offset=".55" stop-color="#a98bff"/><stop offset="1" stop-color="#5ee7ff"/>
  </linearGradient>
  <linearGradient id="chatGrad" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#ffd36e"/><stop offset="1" stop-color="#ff7ac6"/>
  </linearGradient>
  <filter id="soft" x="-120%" y="-120%" width="340%" height="340%"><feGaussianBlur stdDeviation="46"/></filter>
  <filter id="shadow" x="-20%" y="-20%" width="140%" height="160%">
    <feDropShadow dx="0" dy="10" stdDeviation="12" flood-color="#120e24" flood-opacity=".35"/>
  </filter>
</defs>
<style>
  .float {{ animation: bob 6s ease-in-out infinite; }}
  .a {{ animation-duration: 7s; }} .b {{ animation-duration: 6.2s; }} .c {{ animation-duration: 5.6s; }}
  .d {{ animation-duration: 6.8s; }} .k {{ animation-duration: 4.2s; }}
  @keyframes bob {{ 0%,100% {{ transform: translateY(0); }} 50% {{ transform: translateY(-12px); }} }}
  .shadow {{ animation: shade 4.2s ease-in-out infinite; transform-box: fill-box; transform-origin: center; }}
  @keyframes shade {{ 0%,100% {{ transform: scale(1); opacity: .28; }} 50% {{ transform: translateY(12px) scale(.82); opacity: .18; }} }}
  .tail {{ animation: swish 3.2s ease-in-out infinite; }}
  @keyframes swish {{ 0%,100% {{ transform: rotate(-7deg); }} 50% {{ transform: rotate(9deg); }} }}
  .tilt {{ animation: tilt 9s ease-in-out infinite; }}
  @keyframes tilt {{ 0%,40%,100% {{ transform: rotate(0); }} 50%,62% {{ transform: rotate(-5deg); }} 72% {{ transform: rotate(3deg); }} 80% {{ transform: rotate(0); }} }}
  .blinkface {{ opacity: 0; animation: blink 5s infinite; }}
  @keyframes blink {{ 0%,90%,100% {{ opacity: 0; }} 91%,93.5% {{ opacity: 1; }} 94.5% {{ opacity: 0; }}
                      96%,97.5% {{ opacity: 1; }} 98.5% {{ opacity: 0; }} }}
  .bf {{ transform-box: fill-box; transform-origin: 50% 100%; animation: bflick .9s ease-in-out infinite alternate; }}
  @keyframes bflick {{ from {{ transform: scale(.92,.9) rotate(-4deg); }} to {{ transform: scale(1.04,1.1) rotate(4deg); }} }}
  .fl {{ animation: rise 3.6s ease-out infinite; opacity: 0; transform-box: fill-box; transform-origin: 50% 100%; }}
  @keyframes rise {{ 0% {{ opacity: 0; translate: 0 10px; scale: .3; }} 14% {{ opacity: 1; translate: 0 0; scale: 1.08; }}
                     22% {{ scale: 1; }} 70% {{ opacity: 1; }} 100% {{ opacity: 0; translate: 6px -70px; scale: .55; }} }}
  .flick {{ animation: flick .5s ease-in-out infinite alternate; transform-box: fill-box; transform-origin: 50% 100%; }}
  @keyframes flick {{ from {{ transform: rotate(-9deg); }} to {{ transform: rotate(9deg); }} }}
  .sp {{ transform-box: fill-box; transform-origin: center; animation: tw 2.6s ease-in-out infinite; }}
  @keyframes tw {{ 0%,100% {{ transform: scale(.2) rotate(0); opacity: 0; }} 50% {{ transform: scale(1) rotate(45deg); opacity: 1; }} }}
  .pop {{ transform-box: fill-box; transform-origin: 90% 100%; animation: pop 6s cubic-bezier(.34,1.56,.64,1) infinite; }}
  @keyframes pop {{ 0%,8% {{ transform: scale(0); opacity: 0; }} 16%,78% {{ transform: scale(1); opacity: 1; }}
                    86%,100% {{ transform: scale(0); opacity: 0; }} }}
  .blob {{ filter: url(#soft); opacity: .55; animation: drift 18s ease-in-out infinite alternate; }}
  @keyframes drift {{ 0% {{ transform: translate(0,0); }} 50% {{ transform: translate(40px,-24px); }} 100% {{ transform: translate(-30px,20px); }} }}
  @media (prefers-reduced-motion: reduce) {{ * {{ animation: none !important; }} .fl {{ opacity: 1; }} .blinkface {{ opacity: 0; }} }}
</style>
<g>{blobs}</g>
{toast}
{capture}
{chat}
{panel}
<g>{sparks}</g>
{kushum}
{bubble}
<g>{flames}</g>
</svg>
'''


def embed(name, scale):
    im = Image.open(os.path.join(DOCS, "shots", name + ".png")).convert("RGBA")
    w, h = round(im.width * scale), round(im.height * scale)
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=90, method=6)
    return w, h, "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()


def showcase():
    w, h = 1200, 640
    items = [  # name, scale, x, y, tilt, float period, delay
        ("panel-dark", 0.74, 70, 40, -3, 7.0, 0),
        ("panel-light", 0.74, 808, 34, 3, 7.6, -2.5),
        ("fire", 1.0, 400, 70, 0, 5.2, -1.2),
        ("capture", 1.0, 402, 440, 0, 6.0, -3.4),
    ]
    blobs = "".join(
        f'<circle class="blob" style="animation-duration:{d}s;animation-delay:{-dl}s" cx="{x}" cy="{y}" r="{r}" fill="{c}"/>'
        for x, y, r, c, d, dl in [
            (600, 300, 190, "#a98bff", 16, 0), (300, 260, 150, "#ff7ac6", 19, 4), (900, 300, 160, "#5ee7ff", 21, 8),
            (600, 470, 110, "#ffd36e", 17, 2), (760, 160, 110, "#7cf3c0", 23, 11)])
    cards = []
    for name, sc, x, y, tilt, per, dl in items:
        iw, ih, uri = embed(name, sc)
        cards.append(
            f'<g class="float" style="animation-duration:{per}s;animation-delay:{dl}s">'
            f'<g transform="rotate({tilt} {x + iw / 2} {y + ih / 2})">'
            f'<image href="{uri}" x="{x}" y="{y}" width="{iw}" height="{ih}" filter="url(#shadow)"/></g></g>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img"
     aria-label="Real KushumPulse screenshots: the glass panel in dark and light mode, Kushum sprinkling flames, and the quick idea bar">
<title>KushumPulse interface</title>
<defs>
  <filter id="soft" x="-120%" y="-120%" width="340%" height="340%"><feGaussianBlur stdDeviation="46"/></filter>
  <filter id="shadow" x="-20%" y="-20%" width="140%" height="150%">
    <feDropShadow dx="0" dy="14" stdDeviation="16" flood-color="#120e24" flood-opacity=".4"/>
  </filter>
</defs>
<style>
  .float {{ animation: bob 7s ease-in-out infinite; }}
  @keyframes bob {{ 0%,100% {{ transform: translateY(0); }} 50% {{ transform: translateY(-14px); }} }}
  .blob {{ filter: url(#soft); opacity: .55; animation: drift 18s ease-in-out infinite alternate; }}
  @keyframes drift {{ 0% {{ transform: translate(0,0); }} 50% {{ transform: translate(40px,-24px); }} 100% {{ transform: translate(-30px,20px); }} }}
  @media (prefers-reduced-motion: reduce) {{ * {{ animation: none !important; }} }}
</style>
<g>{blobs}</g>
{"".join(cards)}
</svg>
'''


def main():
    for name, svg in (("hero.svg", build()), ("showcase.svg", showcase())):
        out = os.path.join(DOCS, name)
        open(out, "w").write(svg)
        print(out, os.path.getsize(out) // 1024, "KB")


if __name__ == "__main__":
    main()
