#!/usr/bin/env python3
"""Generate Mini Luffy's cohesive Studio Glass Vinyl Discord Application Emoji pack.

Outputs:
- 31 static transparent 128x128 PNG icons (4x supersampled from 512x512)
- 4 smooth animated 128x128 GIF icons (<256 KiB each, transparent background)
- assets/mini_luffy_emojis.zip (ready for Discord Developer Portal upload)
- Optional Discord dark-theme preview contact sheet (--preview <path>)

Requires only Pillow (already listed in requirements.txt).
"""

import argparse
import math
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "assets" / "emojis"
ZIP_PATH = ROOT / "assets" / "mini_luffy_emojis.zip"

S = 512   # 4x supersample canvas
OUT = 128 # Final Discord recommended emoji size
C = S // 2

# Studio Glass Vinyl Palette (matches mini_luffy/embeds.py)
WHITE = (248, 250, 252, 255)
WHITE_SOFT = (226, 232, 240, 255)
VIOLET = (111, 91, 214)       # #6F5BD6
VIOLET_HI = (158, 134, 255)
EMERALD = (29, 185, 84)       # #1DB954
EMERALD_HI = (74, 222, 128)
AMBER = (245, 166, 35)        # #F5A623
AMBER_HI = (253, 211, 77)
CRIMSON = (231, 76, 60)       # #E74C3C
CRIMSON_HI = (255, 112, 102)
ROSE = (255, 77, 109)         # #FF4D6D
ROSE_HI = (255, 130, 160)
GOLD = (241, 196, 15)         # #F1C40F
GOLD_HI = (254, 232, 115)
SKY = (52, 152, 219)          # #3498DB
SKY_HI = (110, 200, 255)
CYAN = (56, 224, 255)
OBSIDIAN = (26, 28, 38)
OBSIDIAN_LO = (16, 17, 24)


def new_canvas():
    return Image.new("RGBA", (S, S), (0, 0, 0, 0))


def downscale(img: Image.Image) -> Image.Image:
    return img.resize((OUT, OUT), Image.Resampling.LANCZOS)


def mix(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))


def gradient_layer(c_top, c_bot, size=S, diagonal=False):
    grad = Image.new("RGBA", (size, size), (0, 0, 0, 255))
    gd = ImageDraw.Draw(grad)
    if diagonal:
        for y in range(size):
            for x in range(0, size, 4):
                t = (x + y) / max(1, 2 * (size - 1))
                gd.line([(x, y), (x + 3, y)], fill=(*mix(c_top, c_bot, t), 255))
    else:
        for y in range(size):
            t = y / max(1, size - 1)
            gd.line([(0, y), (size, y)], fill=(*mix(c_top, c_bot, t), 255))
    return grad


def apply_gradient_mask(mask: Image.Image, c_top, c_bot, diagonal=True):
    grad = gradient_layer(c_top, c_bot, mask.size[0], diagonal=diagonal)
    out = Image.new("RGBA", mask.size, (0, 0, 0, 0))
    out.paste(grad, (0, 0), mask)
    return out


def round_line(draw: ImageDraw.ImageDraw, pts, width, fill):
    """Polyline with buttery rounded joins and caps."""
    r = width / 2
    for i in range(len(pts) - 1):
        draw.line([pts[i], pts[i + 1]], fill=fill, width=width)
    for x, y in pts:
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def badge_base(c_top, c_bot, pad=44, radius=112):
    """Premium rounded-square glass badge with inner top highlight."""
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, S - pad, S - pad], radius=radius, fill=255)
    img = apply_gradient_mask(mask, c_top, c_bot, diagonal=True)
    # Subtle glass rim
    rim = new_canvas()
    rd = ImageDraw.Draw(rim)
    rd.rounded_rectangle(
        [pad + 3, pad + 3, S - pad - 3, S - pad - 3],
        radius=radius - 2,
        outline=(255, 255, 255, 78),
        width=8,
    )
    # Soft top sheen
    sheen_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(sheen_mask).ellipse([pad - 30, pad - 150, S - pad + 30, C - 10], fill=48)
    sheen = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    sheen.paste(Image.new("RGBA", (S, S), (255, 255, 255, 255)), (0, 0), sheen_mask)
    clipped_sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    clipped_sheen.paste(sheen, (0, 0), mask)
    img.alpha_composite(clipped_sheen)
    img.alpha_composite(rim)
    return img


def rounded_polygon(points, corner_r=26):
    """Generate smooth rounded polygon vertex list."""
    out = []
    n = len(points)
    for i in range(n):
        p0 = points[(i - 1) % n]
        p1 = points[i]
        p2 = points[(i + 1) % n]
        v1 = (p0[0] - p1[0], p0[1] - p1[1])
        v2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1 = math.hypot(*v1) or 1
        l2 = math.hypot(*v2) or 1
        r = min(corner_r, l1 * 0.42, l2 * 0.42)
        a = (p1[0] + v1[0] / l1 * r, p1[1] + v1[1] / l1 * r)
        b = (p1[0] + v2[0] / l2 * r, p1[1] + v2[1] / l2 * r)
        for step in range(9):
            t = step / 8
            x = (1 - t) ** 2 * a[0] + 2 * (1 - t) * t * p1[0] + t ** 2 * b[0]
            y = (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * p1[1] + t ** 2 * b[1]
            out.append((x, y))
    return out


# ---------------- STATIC ICONS ----------------

def icon_play():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    pts = rounded_polygon([(148, 88), (412, 256), (148, 424)], corner_r=40)
    d.polygon(pts, fill=WHITE)
    return img


def icon_pause():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([128, 96, 224, 416], radius=34, fill=WHITE)
    d.rounded_rectangle([288, 96, 384, 416], radius=34, fill=WHITE)
    return img


def icon_skip():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    pts = rounded_polygon([(92, 102), (324, 256), (92, 410)], corner_r=34)
    d.polygon(pts, fill=WHITE)
    d.rounded_rectangle([356, 106, 422, 406], radius=28, fill=WHITE)
    return img


def icon_prev():
    return icon_skip().transpose(Image.Transpose.FLIP_LEFT_RIGHT)


def icon_fwd():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    p1 = rounded_polygon([(64, 118), (258, 256), (64, 394)], corner_r=28)
    p2 = rounded_polygon([(252, 118), (448, 256), (252, 394)], corner_r=28)
    d.polygon(p1, fill=WHITE)
    d.polygon(p2, fill=WHITE)
    return img


def icon_rew():
    return icon_fwd().transpose(Image.Transpose.FLIP_LEFT_RIGHT)


def icon_stop():
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([112, 112, 400, 400], radius=56, fill=255)
    return apply_gradient_mask(mask, CRIMSON_HI, CRIMSON)


def icon_loop():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    w = 40
    r = 46
    # Top rail going right with smooth rounded left corner
    pts_top = [(108, 240)]
    for i in range(13):
        ang = math.radians(180 + i * (90 / 12))
        pts_top.append((108 + r + math.cos(ang) * r, 146 + r + math.sin(ang) * r))
    pts_top.append((356, 146))
    round_line(d, pts_top, w, WHITE)
    d.polygon(rounded_polygon([(326, 76), (424, 146), (326, 216)], corner_r=14), fill=WHITE)

    # Bottom rail going left with smooth rounded right corner
    pts_bot = [(404, 272)]
    for i in range(13):
        ang = math.radians(0 + i * (90 / 12))
        pts_bot.append((404 - r + math.cos(ang) * r, 366 - r + math.sin(ang) * r))
    pts_bot.append((156, 366))
    round_line(d, pts_bot, w, WHITE)
    d.polygon(rounded_polygon([(186, 296), (88, 366), (186, 436)], corner_r=14), fill=WHITE)
    return img


def icon_shuffle():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    w = 40
    # First curve (top-left -> bottom-right)
    round_line(d, [(78, 152), (176, 152), (318, 360), (394, 360)], w, WHITE)
    # Subtle gap behind crossing
    d.line([(204, 316), (288, 192)], fill=(0, 0, 0, 0), width=w + 26)
    # Second curve (bottom-left -> top-right)
    round_line(d, [(78, 360), (176, 360), (318, 152), (394, 152)], w, WHITE)
    # Arrow heads
    d.polygon(rounded_polygon([(346, 88), (440, 152), (346, 216)], corner_r=12), fill=WHITE)
    d.polygon(rounded_polygon([(346, 296), (440, 360), (346, 424)], corner_r=12), fill=WHITE)
    return img


def icon_autoplay():
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    pts = []
    for i in range(180):
        t = (i / 180) * math.tau
        denom = 1 + math.sin(t) ** 2
        x = C + 178 * math.cos(t) / denom
        y = C + 178 * math.sin(t) * math.cos(t) / denom * 1.18
        pts.append((x, y))
    for i in range(len(pts)):
        x, y = pts[i]
        d.ellipse([x - 24, y - 24, x + 24, y + 24], fill=255)
    return apply_gradient_mask(mask, EMERALD_HI, EMERALD)


def _round_arc(draw, cx, cy, r, start_deg, end_deg, width, fill):
    pts = []
    steps = max(24, int(abs(end_deg - start_deg)))
    for i in range(steps + 1):
        ang = math.radians(start_deg + (end_deg - start_deg) * (i / steps))
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    round_line(draw, pts, width, fill)


def icon_volume_up():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Speaker body shifted slightly left for balanced breathing room
    d.rounded_rectangle([54, 188, 148, 324], radius=24, fill=WHITE)
    d.polygon(rounded_polygon([(112, 192), (242, 98), (242, 414), (112, 320)], corner_r=22), fill=WHITE)
    # Smooth rounded wave arcs
    _round_arc(d, 224, 256, 86, -46, 46, 34, WHITE)
    _round_arc(d, 224, 256, 162, -48, 48, 34, WHITE)
    return img


def icon_volume_mute():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([68, 188, 166, 324], radius=24, fill=WHITE)
    d.polygon(rounded_polygon([(128, 192), (258, 96), (258, 416), (128, 320)], corner_r=22), fill=WHITE)
    round_line(d, [(316, 196), (434, 316)], 38, (*CRIMSON_HI, 255))
    round_line(d, [(434, 196), (316, 316)], 38, (*CRIMSON_HI, 255))
    return img


def icon_queue():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    round_line(d, [(86, 134), (424, 134)], 42, WHITE)
    round_line(d, [(86, 256), (424, 256)], 42, WHITE)
    round_line(d, [(86, 378), (272, 378)], 42, WHITE)
    d.polygon(rounded_polygon([(322, 312), (436, 378), (322, 444)], corner_r=14), fill=(*EMERALD_HI, 255))
    return img


def icon_lyrics():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Mic capsule (gradient violet)
    mic_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mic_mask).rounded_rectangle([182, 66, 330, 290], radius=74, fill=255)
    img.alpha_composite(apply_gradient_mask(mic_mask, VIOLET_HI, VIOLET))
    # Subtle grille lines
    for y in (134, 174, 214):
        d.line([(216, y), (296, y)], fill=(255, 255, 255, 95), width=12)
    # U-cradle & stand
    d.arc([124, 128, 388, 362], 0, 180, fill=WHITE, width=36)
    round_line(d, [(256, 360), (256, 442)], 36, WHITE)
    round_line(d, [(172, 442), (340, 442)], 36, WHITE)
    return img


def icon_deck():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    cols = [(122, 198, EMERALD_HI), (256, 318, VIOLET_HI), (390, 152, SKY_HI)]
    for x, knob_y, col in cols:
        round_line(d, [(x, 96), (x, 416)], 30, (255, 255, 255, 195))
        d.ellipse([x - 52, knob_y - 52, x + 52, knob_y + 52], fill=(*col, 255), outline=WHITE, width=14)
    return img


def icon_heart():
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    pts = []
    for i in range(240):
        t = (i / 240) * math.tau
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((C + x * 12.2, C - y * 12.2 - 14))
    d.polygon(pts, fill=255)
    img = apply_gradient_mask(mask, ROSE_HI, ROSE)
    # Glossy highlight
    shine = new_canvas()
    ImageDraw.Draw(shine).ellipse([130, 134, 212, 192], fill=(255, 255, 255, 95))
    shine = shine.filter(ImageFilter.GaussianBlur(10))
    clipped = new_canvas()
    clipped.paste(shine, (0, 0), mask)
    img.alpha_composite(clipped)
    return img


def icon_folder():
    img = new_canvas()
    tab_mask = Image.new("L", (S, S), 0)
    td = ImageDraw.Draw(tab_mask)
    td.rounded_rectangle([58, 108, 256, 232], radius=34, fill=255)
    td.rounded_rectangle([58, 152, 454, 416], radius=48, fill=255)
    img.alpha_composite(apply_gradient_mask(tab_mask, VIOLET_HI, VIOLET))
    front = Image.new("L", (S, S), 0)
    ImageDraw.Draw(front).rounded_rectangle([58, 206, 454, 416], radius=48, fill=255)
    f_col = apply_gradient_mask(front, mix(VIOLET_HI, (255, 255, 255), 0.16), mix(VIOLET, (20, 20, 35), 0.15))
    img.alpha_composite(f_col)
    # Top rim on flap
    ImageDraw.Draw(img).line([(106, 212), (406, 212)], fill=(255, 255, 255, 90), width=8)
    return img


def icon_clock():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    d.ellipse([68, 68, 444, 444], outline=WHITE, width=38)
    round_line(d, [(256, 154), (256, 260), (344, 304)], 38, (*SKY_HI, 255))
    return img


def icon_home():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # House roof + body filled cleanly
    body = rounded_polygon([(112, 234), (256, 114), (400, 234), (400, 424), (112, 424)], corner_r=28)
    d.polygon(body, fill=WHITE)
    # Doorway cutout
    d.rounded_rectangle([212, 294, 300, 428], radius=24, fill=(0, 0, 0, 0))
    # Crisp roof accent overhang
    round_line(d, [(66, 248), (256, 86), (446, 248)], 42, (*VIOLET_HI, 255))
    return img


def icon_search():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    d.ellipse([76, 76, 336, 336], outline=WHITE, width=42)
    round_line(d, [(304, 304), (426, 426)], 46, (*SKY_HI, 255))
    return img


def icon_leave():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Door frame (left C-bracket)
    round_line(d, [(262, 92), (108, 92), (108, 420), (262, 420)], 38, WHITE)
    # Exit arrow pointing right
    round_line(d, [(212, 256), (402, 256)], 38, (*CRIMSON_HI, 255))
    round_line(d, [(334, 174), (422, 256), (334, 338)], 38, (*CRIMSON_HI, 255))
    return img


def icon_robot():
    img = badge_base(VIOLET_HI, mix(VIOLET, OBSIDIAN_LO, 0.35), pad=52, radius=118)
    d = ImageDraw.Draw(img)
    # Antenna
    round_line(d, [(256, 108), (256, 168)], 24, WHITE)
    d.ellipse([226, 72, 286, 128], fill=(*CYAN, 255), outline=WHITE, width=8)
    # Head visor
    d.rounded_rectangle([128, 168, 384, 368], radius=68, fill=WHITE)
    d.rounded_rectangle([158, 206, 354, 326], radius=44, fill=(*OBSIDIAN, 255))
    # Glowing eyes
    d.ellipse([190, 236, 240, 294], fill=(*CYAN, 255))
    d.ellipse([272, 236, 322, 294], fill=(*CYAN, 255))
    # Side ear nubs
    d.rounded_rectangle([94, 232, 134, 304], radius=16, fill=WHITE_SOFT)
    d.rounded_rectangle([378, 232, 418, 304], radius=16, fill=WHITE_SOFT)
    return img


def _four_point_star(draw, cx, cy, r_outer, r_inner, fill):
    pts = []
    for i in range(8):
        ang = i * (math.pi / 4) - math.pi / 2
        r = r_outer if i % 2 == 0 else r_inner
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    # Smooth curved star via quadratic-ish sampling
    smooth = []
    for i in range(8):
        p0 = pts[(i - 1) % 8]
        p1 = pts[i]
        p2 = pts[(i + 1) % 8]
        t_start = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
        t_end = (p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2
        for k in range(10):
            t = k / 10
            x = (1 - t) ** 2 * t_start[0] + 2 * (1 - t) * t * p1[0] + t ** 2 * t_end[0]
            y = (1 - t) ** 2 * t_start[1] + 2 * (1 - t) * t * p1[1] + t ** 2 * t_end[1]
            smooth.append((x, y))
    draw.polygon(smooth, fill=fill)


def icon_sparkles():
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    _four_point_star(d, 226, 276, 174, 52, 255)
    _four_point_star(d, 386, 134, 82, 24, 255)
    _four_point_star(d, 396, 366, 52, 16, 255)
    return apply_gradient_mask(mask, GOLD_HI, VIOLET_HI)


def icon_help():
    img = badge_base(SKY_HI, mix(SKY, (30, 64, 175), 0.45), pad=52, radius=204)
    d = ImageDraw.Draw(img)
    # Smooth question mark drawn with rounded polyline arcs
    _round_arc(d, 256, 198, 66, 185, 395, 44, WHITE)
    # Graceful elbow from arc right edge (310, 236) down to stem (256, 310)
    round_line(d, [(310, 236), (256, 282), (256, 312)], 44, WHITE)
    d.ellipse([228, 354, 284, 410], fill=WHITE)
    return img


def icon_shield():
    img = new_canvas()
    outer_mask = Image.new("L", (S, S), 0)
    pts = [
        (256, 44),
        (434, 112),
        (422, 266),
        (366, 384),
        (256, 466),
        (146, 384),
        (90, 266),
        (78, 112),
    ]
    ImageDraw.Draw(outer_mask).polygon(rounded_polygon(pts, corner_r=30), fill=255)
    img.alpha_composite(apply_gradient_mask(outer_mask, VIOLET_HI, mix(VIOLET, OBSIDIAN_LO, 0.3)))
    # Crisp white rim & check
    d = ImageDraw.Draw(img)
    d.line(rounded_polygon(pts, corner_r=30) + [rounded_polygon(pts, corner_r=30)[0]], fill=(255, 255, 255, 110), width=12)
    round_line(d, [(172, 254), (232, 316), (344, 196)], 44, WHITE)
    return img


def icon_crown():
    mask = Image.new("L", (S, S), 0)
    pts = [
        (68, 168),
        (164, 252),
        (256, 108),
        (348, 252),
        (444, 168),
        (414, 382),
        (98, 382),
    ]
    ImageDraw.Draw(mask).polygon(rounded_polygon(pts, corner_r=20), fill=255)
    img = apply_gradient_mask(mask, GOLD_HI, mix(AMBER, (180, 90, 0), 0.35))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([94, 396, 418, 434], radius=19, fill=(*AMBER_HI, 255))
    # Jewel dots
    for cx, cy, r in ((68, 160, 26), (256, 98, 30), (444, 160, 26)):
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*GOLD_HI, 255))
    return img


def icon_kick():
    img = badge_base(AMBER_HI, mix(AMBER, (180, 70, 0), 0.25), pad=52, radius=118)
    d = ImageDraw.Draw(img)
    # Clean rounded user silhouette
    d.ellipse([156, 134, 264, 242], fill=WHITE)
    d.rounded_rectangle([112, 262, 308, 386], radius=62, fill=WHITE)
    # Exit arrow
    round_line(d, [(320, 256), (402, 256)], 30, WHITE)
    round_line(d, [(362, 210), (408, 256), (362, 302)], 30, WHITE)
    return img


def icon_ban():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    d.ellipse([66, 66, 446, 446], outline=(*CRIMSON_HI, 255), width=54)
    round_line(d, [(140, 140), (372, 372)], 54, (*CRIMSON, 255))
    return img


def icon_lock():
    img = badge_base(AMBER_HI, mix(AMBER, (190, 80, 0), 0.2), pad=52, radius=118)
    d = ImageDraw.Draw(img)
    d.arc([172, 118, 340, 286], 180, 360, fill=WHITE, width=38)
    d.rounded_rectangle([140, 214, 372, 396], radius=42, fill=WHITE)
    d.ellipse([232, 272, 280, 320], fill=(*OBSIDIAN, 255))
    d.rounded_rectangle([244, 302, 268, 352], radius=10, fill=(*OBSIDIAN, 255))
    return img


def icon_unlock():
    img = badge_base(EMERALD_HI, mix(EMERALD, (10, 100, 50), 0.25), pad=52, radius=118)
    d = ImageDraw.Draw(img)
    # Open shackle swung right
    d.arc([226, 110, 392, 272], 180, 360, fill=WHITE, width=36)
    round_line(d, [(244, 190), (244, 224)], 36, WHITE)
    d.rounded_rectangle([126, 222, 358, 400], radius=42, fill=WHITE)
    d.ellipse([218, 280, 266, 328], fill=(*OBSIDIAN, 255))
    d.rounded_rectangle([230, 310, 254, 360], radius=10, fill=(*OBSIDIAN, 255))
    return img


def icon_key():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Ring head
    d.ellipse([74, 154, 274, 354], outline=(*GOLD_HI, 255), width=46)
    # Shaft + teeth
    round_line(d, [(254, 254), (432, 254)], 46, (*GOLD_HI, 255))
    round_line(d, [(352, 254), (352, 338)], 40, (*GOLD, 255))
    round_line(d, [(416, 254), (416, 322)], 40, (*GOLD, 255))
    return img


def icon_check():
    img = badge_base(EMERALD_HI, mix(EMERALD, (10, 95, 45), 0.25), pad=52, radius=204)
    d = ImageDraw.Draw(img)
    round_line(d, [(164, 266), (232, 336), (356, 192)], 48, WHITE)
    return img


def icon_cross():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    round_line(d, [(136, 136), (376, 376)], 56, (*CRIMSON_HI, 255))
    round_line(d, [(376, 136), (136, 376)], 56, (*CRIMSON, 255))
    return img


def icon_arrow_left():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    round_line(d, [(326, 108), (178, 256), (326, 404)], 56, WHITE)
    return img


def icon_arrow_right():
    return icon_arrow_left().transpose(Image.Transpose.FLIP_LEFT_RIGHT)


def icon_volume_down():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([74, 188, 168, 324], radius=24, fill=WHITE)
    d.polygon(rounded_polygon([(132, 192), (262, 98), (262, 414), (132, 320)], corner_r=22), fill=WHITE)
    _round_arc(d, 248, 256, 98, -46, 46, 36, WHITE)
    return img


def icon_trash():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Lid + handle
    round_line(d, [(196, 98), (316, 98)], 32, (*CRIMSON_HI, 255))
    round_line(d, [(102, 146), (410, 146)], 36, (*CRIMSON_HI, 255))
    # Can body
    body_pts = [(134, 184), (378, 184), (350, 428), (162, 428)]
    d.polygon(rounded_polygon(body_pts, corner_r=28), fill=WHITE)
    # Subtle cut ribs
    for x in (208, 256, 304):
        round_line(d, [(x, 242), (x, 368)], 22, (*OBSIDIAN, 255))
    return img


def icon_note():
    img = new_canvas()
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([96, 60, 416, 452], radius=52, fill=255)
    img.alpha_composite(apply_gradient_mask(mask, SKY_HI, mix(SKY, VIOLET, 0.35)))
    d = ImageDraw.Draw(img)
    round_line(d, [(164, 164), (348, 164)], 30, WHITE)
    round_line(d, [(164, 248), (348, 248)], 30, WHITE)
    round_line(d, [(164, 332), (282, 332)], 30, WHITE)
    return img


def icon_timeout():
    img = badge_base(AMBER_HI, mix(AMBER, (190, 75, 0), 0.28), pad=52, radius=118)
    d = ImageDraw.Draw(img)
    # Hourglass bars + bulbs
    round_line(d, [(166, 134), (346, 134)], 32, WHITE)
    round_line(d, [(166, 378), (346, 378)], 32, WHITE)
    d.polygon(rounded_polygon([(180, 146), (332, 146), (256, 258)], corner_r=14), fill=WHITE)
    d.polygon(rounded_polygon([(256, 254), (332, 366), (180, 366)], corner_r=14), fill=WHITE)
    d.polygon([(216, 356), (296, 356), (256, 294)], fill=(*AMBER, 255))
    return img


def icon_fairplay():
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Stand + beam
    round_line(d, [(256, 86), (256, 412)], 32, WHITE)
    round_line(d, [(172, 416), (340, 416)], 36, WHITE)
    round_line(d, [(96, 152), (416, 152)], 30, (*VIOLET_HI, 255))
    # Left & right pans
    for cx in (122, 390):
        d.line([(cx, 152), (cx - 56, 280)], fill=(255, 255, 255, 210), width=16)
        d.line([(cx, 152), (cx + 56, 280)], fill=(255, 255, 255, 210), width=16)
        d.chord([cx - 64, 240, cx + 64, 342], 0, 180, fill=(*EMERALD_HI, 255))
    d.ellipse([226, 72, 286, 132], fill=(*GOLD_HI, 255))
    return img


def icon_ttt_empty():
    """Minimal frosted dark-glass Tic-Tac-Toe slot with subtle rim and center pip."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([64, 64, 448, 448], radius=96, fill=(*OBSIDIAN, 155), outline=(148, 163, 184, 90), width=14)
    # Soft inner specular top rim
    d.arc([88, 88, 424, 260], 200, 340, fill=(255, 255, 255, 55), width=8)
    # Tiny center pip for tactile alignment
    d.ellipse([236, 236, 276, 276], fill=(226, 232, 240, 62))
    return img


def icon_ttt_x():
    """Bold Studio Glass neon coral-crimson X mark for Tic-Tac-Toe."""
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    round_line(d, [(112, 112), (400, 400)], 92, 255)
    round_line(d, [(400, 112), (112, 400)], 92, 255)
    img = apply_gradient_mask(mask, ROSE_HI, CRIMSON, diagonal=True)
    # Crisp inner glossy highlight strokes
    hd = ImageDraw.Draw(img)
    round_line(hd, [(118, 118), (394, 394)], 22, (255, 235, 240, 120))
    round_line(hd, [(394, 118), (118, 394)], 22, (255, 235, 240, 120))
    return img


def icon_ttt_o():
    """Bold Studio Glass electric cyan O ring for Tic-Tac-Toe."""
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse([66, 66, 446, 446], fill=255)
    d.ellipse([154, 154, 358, 358], fill=0)
    img = apply_gradient_mask(mask, CYAN, SKY, diagonal=True)
    # Top-left specular arc for glassy depth
    hd = ImageDraw.Draw(img)
    _round_arc(hd, C, C, 146, 195, 275, 22, (235, 252, 255, 130))
    return img


def icon_ttt_flag():
    """Clean frosted forfeit pennant for Tic-Tac-Toe."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Flag pennant with Rose -> Amber gradient
    mask = Image.new("L", (S, S), 0)
    pd = ImageDraw.Draw(mask)
    pd.polygon(rounded_polygon([(148, 86), (412, 144), (366, 206), (414, 278), (148, 254)], corner_r=18), fill=255)
    flag = apply_gradient_mask(mask, ROSE_HI, AMBER, diagonal=True)
    img.alpha_composite(flag)
    # Pole + finial cap
    round_line(d, [(136, 78), (136, 434)], 34, WHITE)
    d.ellipse([110, 56, 162, 108], fill=(*GOLD_HI, 255))
    return img


def icon_plus():
    """Crisp Studio Glass emerald plus icon."""
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    round_line(d, [(256, 98), (256, 414)], 78, 255)
    round_line(d, [(98, 256), (414, 256)], 78, 255)
    img = apply_gradient_mask(mask, EMERALD_HI, EMERALD, diagonal=True)
    hd = ImageDraw.Draw(img)
    round_line(hd, [(256, 114), (256, 224)], 20, (230, 255, 240, 125))
    round_line(hd, [(114, 256), (224, 256)], 20, (230, 255, 240, 125))
    return img


def icon_broom():
    """Clean angled Studio Glass sweep broom with flared golden bristles."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Angled handle descending from top-right to collar
    round_line(d, [(416, 76), (274, 218)], 36, WHITE)
    d.ellipse([398, 58, 434, 94], fill=(*SKY_HI, 255))
    # Wide flared bristle fan (narrow near collar -> broad swept edge bottom-left)
    br_mask = Image.new("L", (S, S), 0)
    bd = ImageDraw.Draw(br_mask)
    pts = rounded_polygon(
        [(232, 206), (308, 282), (196, 444), (56, 304)],
        corner_r=22,
    )
    bd.polygon(pts, fill=255)
    # Subtle notch cutouts along the sweeping bottom-left edge
    bd.ellipse([78, 356, 108, 386], fill=0)
    bd.ellipse([130, 408, 160, 438], fill=0)
    bristles = apply_gradient_mask(br_mask, AMBER_HI, mix(AMBER, (190, 75, 0), 0.25), diagonal=True)
    img.alpha_composite(bristles)
    # Crisp radiating bristle separation grooves
    d = ImageDraw.Draw(img)
    for (x1, y1), (x2, y2) in (
        ((232, 256), (112, 344)),
        ((254, 278), (166, 396)),
    ):
        round_line(d, [(x1, y1), (x2, y2)], 18, (*OBSIDIAN, 155))
    # Wide violet collar cuff binding handle to bristles
    round_line(d, [(216, 198), (314, 296)], 44, (*VIOLET_HI, 255))
    round_line(d, [(222, 204), (308, 290)], 14, (255, 255, 255, 115))
    return img


def icon_brain():
    """Minimal dual-hemisphere Studio Glass AI brain icon."""
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    # Left hemisphere lobes
    d.ellipse([104, 112, 258, 258], fill=255)
    d.ellipse([80, 184, 248, 344], fill=255)
    d.ellipse([112, 272, 258, 412], fill=255)
    # Right hemisphere lobes
    d.ellipse([254, 112, 408, 258], fill=255)
    d.ellipse([264, 184, 432, 344], fill=255)
    d.ellipse([254, 272, 400, 412], fill=255)
    # Slight vertical bridge
    d.rectangle([226, 146, 286, 376], fill=255)
    img = apply_gradient_mask(mask, ROSE_HI, VIOLET, diagonal=True)
    # Clean centerline & fold highlights
    hd = ImageDraw.Draw(img)
    round_line(hd, [(256, 122), (256, 398)], 20, (*OBSIDIAN, 185))
    _round_arc(hd, 182, 216, 48, 120, 260, 18, (255, 245, 252, 210))
    _round_arc(hd, 330, 216, 48, 280, 60, 18, (255, 245, 252, 210))
    _round_arc(hd, 184, 314, 44, 100, 235, 18, (255, 245, 252, 185))
    _round_arc(hd, 328, 314, 44, 305, 80, 18, (255, 245, 252, 185))
    return img


def icon_bolt():
    """Sharp glossy Studio Glass lightning bolt."""
    mask = Image.new("L", (S, S), 0)
    pts = [
        (308, 52),
        (114, 288),
        (238, 288),
        (202, 460),
        (398, 224),
        (274, 224),
    ]
    ImageDraw.Draw(mask).polygon(rounded_polygon(pts, corner_r=22), fill=255)
    img = apply_gradient_mask(mask, GOLD_HI, AMBER, diagonal=True)
    # Crisp bright core flash
    shine = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shine)
    sd.line([(292, 92), (176, 258)], fill=(255, 255, 230, 120), width=22)
    clipped = new_canvas()
    clipped.paste(shine, (0, 0), mask)
    img.alpha_composite(clipped)
    return img


def icon_globe():
    """Clean Studio Glass globe with crisp meridian/latitude arcs."""
    img = new_canvas()
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse([66, 66, 446, 446], fill=255)
    sphere = apply_gradient_mask(mask, SKY_HI, VIOLET, diagonal=True)
    img.alpha_composite(sphere)
    # Wireframe rings clipped inside sphere
    lines = new_canvas()
    ld = ImageDraw.Draw(lines)
    ld.ellipse([66, 66, 446, 446], outline=WHITE, width=28)
    ld.ellipse([162, 66, 350, 446], outline=WHITE, width=24)
    ld.line([(66, 256), (446, 256)], fill=WHITE, width=24)
    ld.line([(98, 166), (414, 166)], fill=(255, 255, 255, 210), width=20)
    ld.line([(98, 346), (414, 346)], fill=(255, 255, 255, 210), width=20)
    clipped = new_canvas()
    clipped.paste(lines, (0, 0), mask)
    img.alpha_composite(clipped)
    return img


def icon_mic():
    """Tilted live broadcast microphone distinct from upright ml_lyrics."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Angled handle
    round_line(d, [(252, 260), (118, 394)], 56, WHITE)
    # End cap
    d.ellipse([80, 386, 136, 442], fill=(*SKY_HI, 255))
    # Capsule head (emerald -> cyan)
    cap_mask = Image.new("L", (S, S), 0)
    cd = ImageDraw.Draw(cap_mask)
    cd.ellipse([212, 84, 412, 284], fill=255)
    cap = apply_gradient_mask(cap_mask, EMERALD_HI, CYAN, diagonal=True)
    img.alpha_composite(cap)
    # Diagonal band ring across mic head
    d = ImageDraw.Draw(img)
    round_line(d, [(204, 138), (358, 292)], 26, (*OBSIDIAN, 215))
    # Broadcast sound waves on top-left & bottom-right
    _round_arc(d, 312, 184, 144, -65, 20, 26, (*EMERALD_HI, 235))
    _round_arc(d, 312, 184, 188, -58, 12, 20, (*CYAN, 175))
    return img


def icon_radio():
    """Sleek Studio Glass music radio receiver with glowing dial and antenna."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Antenna
    round_line(d, [(134, 166), (366, 70)], 28, WHITE)
    d.ellipse([352, 54, 394, 96], fill=(*EMERALD_HI, 255))
    # Chassis
    body_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(body_mask).rounded_rectangle([62, 158, 450, 424], radius=58, fill=255)
    body = apply_gradient_mask(body_mask, VIOLET_HI, mix(VIOLET, OBSIDIAN_LO, 0.45), diagonal=True)
    img.alpha_composite(body)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([66, 162, 446, 420], radius=56, outline=(255, 255, 255, 95), width=10)
    # Frequency window
    d.rounded_rectangle([106, 204, 406, 272], radius=22, fill=(*OBSIDIAN, 235))
    # Glowing indicator ticks
    for tx in (148, 198, 248, 298, 348):
        col = EMERALD_HI if tx == 248 else (148, 163, 184)
        h = 34 if tx == 248 else 20
        round_line(d, [(tx, 238 - h // 2), (tx, 238 + h // 2)], 12, (*col, 255))
    # Speaker circle on left + tuning knob on right
    d.ellipse([116, 296, 224, 404], fill=(*OBSIDIAN, 210), outline=(255, 255, 255, 160), width=12)
    d.ellipse([152, 332, 188, 368], fill=(*WHITE[:3], 180))
    d.ellipse([288, 304, 388, 404], fill=(*CYAN, 255), outline=WHITE, width=14)
    round_line(d, [(338, 326), (338, 354)], 16, (*OBSIDIAN, 220))
    return img


# ---------------- MENU & ITEM STUDIO GLASS ICONS ----------------

def _orb_dot(c_top, c_bot):
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse([104, 104, 408, 408], fill=255)
    img = apply_gradient_mask(mask, c_top, c_bot, diagonal=True)
    shine = new_canvas()
    ImageDraw.Draw(shine).ellipse([156, 146, 262, 224], fill=(255, 255, 255, 110))
    shine = shine.filter(ImageFilter.GaussianBlur(10))
    clipped = new_canvas()
    clipped.paste(shine, (0, 0), mask)
    img.alpha_composite(clipped)
    ImageDraw.Draw(img).ellipse([108, 108, 404, 404], outline=(255, 255, 255, 70), width=10)
    return img


def icon_dot_green():
    return _orb_dot(EMERALD_HI, EMERALD)


def icon_dot_gold():
    return _orb_dot(GOLD_HI, GOLD)


def icon_dot_orange():
    return _orb_dot(AMBER_HI, (230, 126, 34))


def icon_dot_red():
    return _orb_dot(ROSE_HI, CRIMSON)


def icon_palm():
    """Minimal tropical palm tree for Malayalam."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Curved trunk
    round_line(d, [(228, 434), (242, 336), (262, 224)], 42, (*AMBER_HI, 255))
    round_line(d, [(228, 434), (242, 336), (262, 224)], 18, (*AMBER, 255))
    # Crown fronds radiating from (262, 210)
    fronds = [
        [(262, 210), (168, 128), (78, 174)],
        [(262, 210), (190, 92), (112, 92)],
        [(262, 210), (352, 96), (424, 116)],
        [(262, 210), (366, 152), (442, 220)],
        [(262, 210), (318, 228), (382, 294)],
        [(262, 210), (192, 226), (122, 276)],
    ]
    for pts in fronds:
        round_line(d, pts, 36, (*EMERALD_HI, 255))
        round_line(d, pts, 14, (*EMERALD, 255))
    d.ellipse([236, 186, 288, 238], fill=(*GOLD_HI, 255))
    return img


def icon_clapper():
    """Studio Glass movie clapperboard for Tamil."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Body
    body_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(body_mask).rounded_rectangle([72, 198, 440, 424], radius=40, fill=255)
    img.alpha_composite(apply_gradient_mask(body_mask, VIOLET_HI, mix(VIOLET, OBSIDIAN_LO, 0.4), diagonal=True))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([76, 202, 436, 420], radius=38, outline=(255, 255, 255, 110), width=10)
    # Hinged top bar tilted up slightly
    top_pts = rounded_polygon([(66, 166), (416, 78), (438, 160), (88, 248)], corner_r=16)
    d.polygon(top_pts, fill=WHITE)
    for x0 in (132, 232, 332):
        round_line(d, [(x0, 178 - (x0 - 132) * 0.24), (x0 + 36, 128 - (x0 - 132) * 0.24)], 28, (*OBSIDIAN, 240))
    # Play icon inside body
    d.polygon(rounded_polygon([(214, 258), (326, 314), (214, 370)], corner_r=16), fill=WHITE)
    return img


def icon_drama():
    """Sleek rounded theatre mask icon for Hindi."""
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([104, 72, 408, 438], fill=255)
    img = apply_gradient_mask(mask, GOLD_HI, AMBER, diagonal=True)
    d = ImageDraw.Draw(img)
    d.ellipse([108, 76, 404, 434], outline=(255, 255, 255, 100), width=10)
    # Happy curved eyes & warm grin
    _round_arc(d, 198, 218, 36, 195, 345, 26, (*OBSIDIAN, 235))
    _round_arc(d, 314, 218, 36, 195, 345, 26, (*OBSIDIAN, 235))
    _round_arc(d, 256, 266, 76, 20, 160, 30, (*OBSIDIAN, 235))
    return img


def _petal_flower(c_outer, c_inner, center_col, n_petals=5):
    img = new_canvas()
    for i in range(n_petals):
        ang = math.radians(i * (360 / n_petals) - 90)
        px = C + math.cos(ang) * 116
        py = C + math.sin(ang) * 116
        pm = Image.new("L", (S, S), 0)
        ImageDraw.Draw(pm).ellipse([px - 88, py - 88, px + 88, py + 88], fill=255)
        petal = apply_gradient_mask(pm, c_outer, c_inner, diagonal=True)
        img.alpha_composite(petal)
    d = ImageDraw.Draw(img)
    d.ellipse([C - 60, C - 60, C + 60, C + 60], fill=(*center_col, 255), outline=WHITE, width=10)
    return img


def icon_flower():
    """Vibrant rose-coral hibiscus blossom for Kannada."""
    return _petal_flower(ROSE_HI, CRIMSON, GOLD_HI, n_petals=5)


def icon_sakura():
    """Soft pink cherry blossom for Japanese."""
    return _petal_flower((255, 210, 228), (244, 114, 182), (255, 240, 200), n_petals=5)


def icon_purple_heart():
    """Glossy Violet heart for Korean K-Pop."""
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    pts = []
    for i in range(240):
        t = (i / 240) * math.tau
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((C + x * 12.2, C - y * 12.2 - 14))
    d.polygon(pts, fill=255)
    img = apply_gradient_mask(mask, (216, 180, 254), VIOLET, diagonal=True)
    shine = new_canvas()
    ImageDraw.Draw(shine).ellipse([130, 134, 212, 192], fill=(255, 255, 255, 100))
    shine = shine.filter(ImageFilter.GaussianBlur(10))
    clipped = new_canvas()
    clipped.paste(shine, (0, 0), mask)
    img.alpha_composite(clipped)
    return img


def icon_ship_heart():
    """Radiant Rose -> Gold double-glow heart for Ship compatibility."""
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    pts = []
    for i in range(240):
        t = (i / 240) * math.tau
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((C + x * 12.2, C - y * 12.2 - 14))
    d.polygon(pts, fill=255)
    img = apply_gradient_mask(mask, (255, 160, 200), (255, 45, 100), diagonal=True)
    d2 = ImageDraw.Draw(img)
    _four_point_star(d2, 376, 128, 52, 16, (255, 248, 200, 245))
    return img


def icon_broken_heart():
    """Split rose-violet heart for Sad / Late Night."""
    img = new_canvas()
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    pts = []
    for i in range(240):
        t = (i / 240) * math.tau
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((C + x * 12.2, C - y * 12.2 - 14))
    d.polygon(pts, fill=255)
    # Jagged crack down center
    round_line(d, [(256, 128), (222, 224), (288, 286), (242, 384), (258, 444)], 34, 0)
    return apply_gradient_mask(mask, VIOLET_HI, ROSE, diagonal=True)


def icon_dance():
    """Energetic rose-gold rhythm silhouette for Spanish / Latin."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Spinning flared skirt triangle
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).polygon(rounded_polygon([(248, 210), (396, 420), (112, 412)], corner_r=28), fill=255)
    img.alpha_composite(apply_gradient_mask(mask, ROSE_HI, CRIMSON, diagonal=True))
    d = ImageDraw.Draw(img)
    # Head + curved arms
    d.ellipse([212, 68, 296, 152], fill=WHITE)
    round_line(d, [(126, 148), (212, 198), (308, 178), (396, 112)], 32, WHITE)
    d.ellipse([364, 86, 408, 130], fill=(*GOLD_HI, 255))
    return img


def icon_moon():
    """Sleek glowing crescent moon + star for Lo-Fi & Chill."""
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse([76, 76, 436, 436], fill=255)
    d.ellipse([166, 44, 470, 348], fill=0)
    img = apply_gradient_mask(mask, GOLD_HI, VIOLET_HI, diagonal=True)
    _four_point_star(ImageDraw.Draw(img), 368, 144, 54, 16, (255, 250, 220, 245))
    return img


def icon_guitar():
    """Angled acoustic guitar for Melody & Acoustic."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Neck
    round_line(d, [(256, 256), (414, 98)], 40, WHITE)
    round_line(d, [(392, 74), (440, 122)], 36, (*VIOLET_HI, 255))
    # Body (lower & upper bout)
    bm = Image.new("L", (S, S), 0)
    bd = ImageDraw.Draw(bm)
    bd.ellipse([76, 232, 296, 452], fill=255)
    bd.ellipse([166, 170, 336, 340], fill=255)
    img.alpha_composite(apply_gradient_mask(bm, AMBER_HI, mix(AMBER, CRIMSON, 0.35), diagonal=True))
    d = ImageDraw.Draw(img)
    d.ellipse([178, 252, 256, 330], fill=(*OBSIDIAN, 235), outline=WHITE, width=10)
    round_line(d, [(134, 348), (186, 400)], 22, WHITE)
    return img


def icon_dumbbell():
    """Bold Studio Glass gym dumbbell for Phonk / Workout."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    round_line(d, [(124, 256), (388, 256)], 44, WHITE)
    for x1, x2 in ((62, 114), (118, 174), (338, 394), (398, 450)):
        h = 128 if x1 in (118, 338) else 94
        m = Image.new("L", (S, S), 0)
        ImageDraw.Draw(m).rounded_rectangle([x1, C - h, x2, C + h], radius=24, fill=255)
        img.alpha_composite(apply_gradient_mask(m, CYAN, VIOLET, diagonal=True))
    return img


def _cloud_mask():
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle([84, 230, 428, 366], radius=68, fill=255)
    d.ellipse([128, 152, 276, 300], fill=255)
    d.ellipse([232, 118, 396, 282], fill=255)
    return m


def icon_cloud():
    """Soft dreamy cloud for Indie."""
    return apply_gradient_mask(_cloud_mask(), WHITE[:3], SKY_HI, diagonal=False)


def icon_rain():
    """Cloud with crisp cyan raindrops for Rain ambience."""
    img = new_canvas()
    cm = Image.new("L", (S, S), 0)
    cd = ImageDraw.Draw(cm)
    cd.rounded_rectangle([84, 182, 428, 308], radius=62, fill=255)
    cd.ellipse([128, 112, 270, 254], fill=255)
    cd.ellipse([236, 86, 388, 238], fill=255)
    img.alpha_composite(apply_gradient_mask(cm, WHITE[:3], (180, 210, 240), diagonal=False))
    d = ImageDraw.Draw(img)
    for x in (164, 256, 348):
        round_line(d, [(x + 12, 344), (x - 16, 428)], 28, (*CYAN, 255))
    return img


def icon_thunder():
    """Storm cloud with golden lightning bolt for Thunder ambience."""
    img = new_canvas()
    cm = Image.new("L", (S, S), 0)
    cd = ImageDraw.Draw(cm)
    cd.rounded_rectangle([84, 166, 428, 290], radius=62, fill=255)
    cd.ellipse([128, 96, 270, 238], fill=255)
    cd.ellipse([236, 70, 388, 222], fill=255)
    img.alpha_composite(apply_gradient_mask(cm, (203, 213, 225), (100, 116, 139), diagonal=False))
    bm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(bm).polygon([(284, 256), (186, 366), (256, 366), (222, 456), (332, 336), (264, 336)], fill=255)
    img.alpha_composite(apply_gradient_mask(bm, GOLD_HI, AMBER, diagonal=True))
    return img


def icon_wind():
    """Flowing cyan-white wind gusts for Wind ambience."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    round_line(d, [(72, 174), (318, 174)], 36, WHITE)
    _round_arc(d, 318, 132, 42, -90, 90, 36, WHITE)
    round_line(d, [(64, 268), (398, 268)], 38, (*SKY_HI, 255))
    _round_arc(d, 398, 226, 42, -90, 90, 38, (*SKY_HI, 255))
    round_line(d, [(112, 362), (286, 362)], 34, (*CYAN, 255))
    _round_arc(d, 286, 400, 38, -90, 90, 34, (*CYAN, 255))
    return img


def icon_crickets():
    """Emerald night soundwave bug/moon icon for Crickets ambience."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Soft night moon crescent behind rhythmic chirp waves
    mm = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mm)
    md.ellipse([86, 108, 326, 348], fill=255)
    md.ellipse([156, 82, 360, 286], fill=0)
    img.alpha_composite(apply_gradient_mask(mm, VIOLET_HI, SKY, diagonal=True))
    # Chirp wave bars in bottom-right
    for (cx, h) in ((296, 88), (356, 152), (416, 104)):
        round_line(d, [(cx, 336 - h // 2), (cx, 336 + h // 2)], 30, (*EMERALD_HI, 255))
    return img


def icon_bird():
    """Clean Studio Glass songbird silhouette for Birds ambience."""
    img = new_canvas()
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    # Head
    d.ellipse([268, 102, 386, 220], fill=255)
    # Plump body + chest
    d.ellipse([138, 186, 366, 384], fill=255)
    # Raised tail feather
    d.polygon(rounded_polygon([(164, 276), (62, 376), (112, 424), (222, 348)], corner_r=14), fill=255)
    img.alpha_composite(apply_gradient_mask(mask, CYAN, EMERALD, diagonal=True))
    d2 = ImageDraw.Draw(img)
    # Golden beak
    d2.polygon(rounded_polygon([(374, 148), (446, 174), (374, 198)], corner_r=8), fill=(*GOLD_HI, 255))
    # Wing accent highlight
    wm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(wm).chord([154, 198, 326, 356], 160, 355, fill=255)
    img.alpha_composite(apply_gradient_mask(wm, WHITE[:3], SKY_HI, diagonal=True))
    # Eye
    d2.ellipse([322, 140, 350, 168], fill=(*OBSIDIAN, 255))
    return img


def icon_cafe():
    """Cozy coffee cup with rising steam for Cafe ambience."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Handle
    _round_arc(d, 364, 288, 56, -75, 75, 34, WHITE)
    # Cup body
    cm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(cm).rounded_rectangle([94, 206, 372, 386], radius=54, fill=255)
    img.alpha_composite(apply_gradient_mask(cm, AMBER_HI, mix(AMBER, (120, 53, 15), 0.55), diagonal=True))
    d = ImageDraw.Draw(img)
    # Saucer
    round_line(d, [(80, 418), (392, 418)], 34, WHITE)
    # Steam curls
    for sx in (172, 232, 292):
        round_line(d, [(sx, 162), (sx + 16, 124), (sx - 12, 86)], 22, (255, 255, 255, 215))
    return img


def icon_book():
    """Clean Studio Glass open book for Study / Instrumental."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Left page
    lp = rounded_polygon([(76, 122), (248, 154), (248, 404), (76, 372)], corner_r=20)
    d.polygon(lp, fill=WHITE)
    # Right page
    rm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(rm).polygon(rounded_polygon([(264, 154), (436, 122), (436, 372), (264, 404)], corner_r=20), fill=255)
    img.alpha_composite(apply_gradient_mask(rm, SKY_HI, VIOLET, diagonal=True))
    d = ImageDraw.Draw(img)
    round_line(d, [(118, 210), (206, 226)], 18, (*OBSIDIAN, 175))
    round_line(d, [(118, 272), (206, 288)], 18, (*OBSIDIAN, 175))
    round_line(d, [(306, 226), (394, 210)], 18, (255, 255, 255, 215))
    round_line(d, [(306, 288), (394, 272)], 18, (255, 255, 255, 215))
    return img


def icon_cassette():
    """Retro Studio Glass cassette tape for Retro Classics."""
    img = new_canvas()
    bm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(bm).rounded_rectangle([58, 132, 454, 386], radius=40, fill=255)
    img.alpha_composite(apply_gradient_mask(bm, VIOLET_HI, mix(VIOLET, OBSIDIAN_LO, 0.45), diagonal=True))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([62, 136, 450, 382], radius=38, outline=(255, 255, 255, 110), width=10)
    d.rounded_rectangle([104, 178, 408, 304], radius=24, fill=(*OBSIDIAN, 230))
    for rx in (180, 332):
        d.ellipse([rx - 44, 196, rx + 44, 284], fill=WHITE)
        d.ellipse([rx - 18, 222, rx + 18, 258], fill=(*OBSIDIAN, 255))
    d.polygon([(142, 386), (176, 332), (336, 332), (370, 386)], fill=(*OBSIDIAN, 215))
    return img


def icon_leaf():
    """Serene emerald leaf for Peaceful / Chill Mode."""
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    pts = []
    for i in range(60):
        t = i / 59
        x = 96 + 320 * t
        w = 152 * math.sin(t * math.pi)
        pts.append((x, 256 - w))
    for i in range(59, -1, -1):
        t = i / 59
        x = 96 + 320 * t
        w = 152 * math.sin(t * math.pi)
        pts.append((x, 256 + w * 0.78))
    d.polygon(pts, fill=255)
    img = apply_gradient_mask(mask, EMERALD_HI, EMERALD, diagonal=True)
    # Center vein & stem
    d2 = ImageDraw.Draw(img)
    round_line(d2, [(88, 334), (206, 258), (378, 210)], 24, WHITE)
    return img


def icon_wave():
    """Smooth neon ocean/audio wave for Vaporwave & Tremolo."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    for y_off, col in ((-54, CYAN), (36, VIOLET_HI)):
        pts = []
        for i in range(40):
            t = i / 39
            x = 58 + t * 396
            y = 256 + y_off + math.sin(t * math.tau * 1.5) * 48
            pts.append((x, y))
        round_line(d, pts, 38, (*col, 255))
    return img


def icon_galaxy():
    """Swirling violet-cyan spiral galaxy for Slowed+Reverb & Rotation."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    for arm_off, col in ((0, VIOLET_HI), (180, CYAN)):
        pts = []
        for i in range(48):
            t = i / 47
            ang = math.radians(arm_off + t * 330)
            r = 22 + t * 184
            pts.append((C + math.cos(ang) * r, C + math.sin(ang) * r))
        round_line(d, pts, 30, (*col, 255))
    d.ellipse([C - 40, C - 40, C + 40, C + 40], fill=WHITE)
    return img


def icon_dice():
    """Crisp Studio Glass die for Regenerate button."""
    img = badge_base(VIOLET_HI, mix(VIOLET, SKY, 0.35), pad=64, radius=84)
    d = ImageDraw.Draw(img)
    for px, py in ((168, 168), (344, 168), (256, 256), (168, 344), (344, 344)):
        d.ellipse([px - 32, py - 32, px + 32, py + 32], fill=WHITE)
    return img


def icon_bell():
    """Golden notification bell for Reminders."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    bm = Image.new("L", (S, S), 0)
    bd = ImageDraw.Draw(bm)
    bd.chord([118, 92, 394, 376], 180, 360, fill=255)
    bd.rounded_rectangle([118, 224, 394, 348], radius=24, fill=255)
    bd.rounded_rectangle([74, 326, 438, 386], radius=30, fill=255)
    img.alpha_composite(apply_gradient_mask(bm, GOLD_HI, AMBER, diagonal=True))
    d = ImageDraw.Draw(img)
    d.ellipse([232, 60, 280, 108], fill=(*GOLD_HI, 255))
    d.chord([204, 366, 308, 456], 0, 180, fill=WHITE)
    return img


def _medal(c_top, c_bot, ribbon_top, ribbon_bot, rank_text):
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Two top ribbons
    rm = Image.new("L", (S, S), 0)
    rd = ImageDraw.Draw(rm)
    rd.polygon([(142, 64), (218, 64), (256, 206), (186, 214)], fill=255)
    rd.polygon([(370, 64), (294, 64), (256, 206), (326, 214)], fill=255)
    img.alpha_composite(apply_gradient_mask(rm, ribbon_top, ribbon_bot, diagonal=True))
    # Medal disc
    dm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(dm).ellipse([112, 168, 400, 456], fill=255)
    img.alpha_composite(apply_gradient_mask(dm, c_top, c_bot, diagonal=True))
    d = ImageDraw.Draw(img)
    d.ellipse([118, 174, 394, 450], outline=WHITE, width=12)
    font = load_font(156, bold=True)
    bbox = d.textbbox((0, 0), rank_text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text((C - tw / 2, 312 - th / 2 - bbox[1]), rank_text, font=font, fill=(*OBSIDIAN, 235))
    return img


def icon_medal_gold():
    return _medal(GOLD_HI, AMBER, ROSE_HI, CRIMSON, "1")


def icon_medal_silver():
    return _medal(WHITE[:3], (148, 163, 184), SKY_HI, SKY, "2")


def icon_medal_bronze():
    return _medal((251, 191, 140), (180, 83, 9), VIOLET_HI, VIOLET, "3")


def icon_snail():
    """Minimal Studio Glass snail for Slowmode."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Body
    round_line(d, [(106, 368), (384, 368), (420, 290)], 56, (*EMERALD_HI, 255))
    # Antennae
    round_line(d, [(402, 272), (434, 186)], 18, WHITE)
    round_line(d, [(376, 266), (376, 178)], 18, WHITE)
    # Spiral shell
    sm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(sm).ellipse([92, 134, 336, 378], fill=255)
    img.alpha_composite(apply_gradient_mask(sm, AMBER_HI, ROSE, diagonal=True))
    d = ImageDraw.Draw(img)
    _round_arc(d, 214, 256, 70, 0, 280, 22, (*OBSIDIAN, 175))
    d.ellipse([198, 240, 230, 272], fill=(*OBSIDIAN, 185))
    return img


def icon_thumbsup():
    """Clean Studio Glass thumbs up."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    # Cuff
    d.rounded_rectangle([72, 232, 152, 412], radius=24, fill=(*VIOLET_HI, 255))
    # Hand + raised thumb
    hm = Image.new("L", (S, S), 0)
    hd = ImageDraw.Draw(hm)
    hd.rounded_rectangle([176, 220, 412, 412], radius=56, fill=255)
    hd.rounded_rectangle([210, 86, 304, 268], radius=46, fill=255)
    img.alpha_composite(apply_gradient_mask(hm, GOLD_HI, AMBER, diagonal=True))
    return img


def icon_ping():
    """Crisp Studio Glass ping-pong paddle & ball."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    round_line(d, [(200, 326), (98, 428)], 54, (*AMBER_HI, 255))
    pm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(pm).ellipse([126, 98, 376, 348], fill=255)
    img.alpha_composite(apply_gradient_mask(pm, ROSE_HI, CRIMSON, diagonal=True))
    d = ImageDraw.Draw(img)
    d.ellipse([348, 86, 444, 182], fill=WHITE, outline=(*GOLD_HI, 255), width=8)
    return img


def icon_eightball():
    """Glossy obsidian Magic 8-Ball."""
    img = _orb_dot((71, 85, 105), (15, 23, 42))
    d = ImageDraw.Draw(img)
    d.ellipse([178, 178, 334, 334], fill=WHITE)
    font = load_font(128, bold=True)
    bbox = d.textbbox((0, 0), "8", font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text((C - tw / 2, C - th / 2 - bbox[1]), "8", font=font, fill=(*OBSIDIAN, 255))
    return img


def icon_skull():
    """Minimal Studio Glass skull for Pure Rivals."""
    img = new_canvas()
    d = ImageDraw.Draw(img)
    d.ellipse([104, 72, 408, 344], fill=WHITE)
    d.rounded_rectangle([168, 286, 344, 424], radius=40, fill=WHITE)
    d.ellipse([156, 176, 238, 258], fill=(*OBSIDIAN, 255))
    d.ellipse([274, 176, 356, 258], fill=(*OBSIDIAN, 255))
    d.polygon([(256, 258), (234, 304), (278, 304)], fill=(*OBSIDIAN, 255))
    for tx in (216, 256, 296):
        round_line(d, [(tx, 372), (tx, 420)], 18, (*OBSIDIAN, 220))
    return img


def icon_ice():
    """Faceted electric cyan ice cube for Friendzone Alert."""
    img = new_canvas()
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).rounded_rectangle([84, 84, 428, 428], radius=76, fill=255)
    img.alpha_composite(apply_gradient_mask(m, (224, 247, 255), SKY, diagonal=True))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([88, 88, 424, 424], radius=74, outline=WHITE, width=12)
    round_line(d, [(138, 184), (222, 128)], 24, (255, 255, 255, 195))
    round_line(d, [(154, 280), (318, 168)], 18, (255, 255, 255, 125))
    return img


STATIC_BUILDERS = {
    "ml_play": icon_play,
    "ml_pause": icon_pause,
    "ml_prev": icon_prev,
    "ml_skip": icon_skip,
    "ml_rew": icon_rew,
    "ml_fwd": icon_fwd,
    "ml_stop": icon_stop,
    "ml_loop": icon_loop,
    "ml_shuffle": icon_shuffle,
    "ml_autoplay": icon_autoplay,
    "ml_volume_up": icon_volume_up,
    "ml_volume_down": icon_volume_down,
    "ml_volume_mute": icon_volume_mute,
    "ml_queue": icon_queue,
    "ml_lyrics": icon_lyrics,
    "ml_deck": icon_deck,
    "ml_heart": icon_heart,
    "ml_folder": icon_folder,
    "ml_clock": icon_clock,
    "ml_home": icon_home,
    "ml_search": icon_search,
    "ml_leave": icon_leave,
    "ml_robot": icon_robot,
    "ml_sparkles": icon_sparkles,
    "ml_help": icon_help,
    "ml_shield": icon_shield,
    "ml_crown": icon_crown,
    "ml_kick": icon_kick,
    "ml_ban": icon_ban,
    "ml_lock": icon_lock,
    "ml_unlock": icon_unlock,
    "ml_key": icon_key,
    "ml_check": icon_check,
    "ml_cross": icon_cross,
    "ml_arrow_left": icon_arrow_left,
    "ml_arrow_right": icon_arrow_right,
    "ml_trash": icon_trash,
    "ml_note": icon_note,
    "ml_timeout": icon_timeout,
    "ml_fairplay": icon_fairplay,
    "ml_ttt_empty": icon_ttt_empty,
    "ml_ttt_x": icon_ttt_x,
    "ml_ttt_o": icon_ttt_o,
    "ml_ttt_flag": icon_ttt_flag,
    "ml_plus": icon_plus,
    "ml_broom": icon_broom,
    "ml_brain": icon_brain,
    "ml_bolt": icon_bolt,
    "ml_globe": icon_globe,
    "ml_mic": icon_mic,
    "ml_radio": icon_radio,
    # Menu & item pack (39)
    "ml_palm": icon_palm,
    "ml_clapper": icon_clapper,
    "ml_drama": icon_drama,
    "ml_flower": icon_flower,
    "ml_purple_heart": icon_purple_heart,
    "ml_sakura": icon_sakura,
    "ml_dance": icon_dance,
    "ml_moon": icon_moon,
    "ml_guitar": icon_guitar,
    "ml_dumbbell": icon_dumbbell,
    "ml_cloud": icon_cloud,
    "ml_broken_heart": icon_broken_heart,
    "ml_cassette": icon_cassette,
    "ml_leaf": icon_leaf,
    "ml_book": icon_book,
    "ml_wave": icon_wave,
    "ml_galaxy": icon_galaxy,
    "ml_rain": icon_rain,
    "ml_thunder": icon_thunder,
    "ml_wind": icon_wind,
    "ml_crickets": icon_crickets,
    "ml_bird": icon_bird,
    "ml_cafe": icon_cafe,
    "ml_dot_green": icon_dot_green,
    "ml_dot_gold": icon_dot_gold,
    "ml_dot_orange": icon_dot_orange,
    "ml_dot_red": icon_dot_red,
    "ml_dice": icon_dice,
    "ml_bell": icon_bell,
    "ml_medal_gold": icon_medal_gold,
    "ml_medal_silver": icon_medal_silver,
    "ml_medal_bronze": icon_medal_bronze,
    "ml_snail": icon_snail,
    "ml_thumbsup": icon_thumbsup,
    "ml_ping": icon_ping,
    "ml_eightball": icon_eightball,
    "ml_ship_heart": icon_ship_heart,
    "ml_skull": icon_skull,
    "ml_ice": icon_ice,
}


# ---------------- ANIMATED GIF ICONS ----------------

def save_transparent_gif(frames_rgba, path: Path, duration_ms=75):
    """Save RGBA frames as a crisp transparent animated GIF well under 256 KiB."""
    pal_frames = []
    for im in frames_rgba:
        small = downscale(im)
        alpha = small.getchannel("A")
        rgb = small.convert("RGB")
        # Quantize to 255 colors leaving slot 255 for transparent
        p = rgb.quantize(colors=255, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        mask = Image.eval(alpha, lambda a: 255 if a < 110 else 0)
        p.paste(255, mask=mask)
        p.info["transparency"] = 255
        p.info["disposal"] = 2
        pal_frames.append(p)
    pal_frames[0].save(
        path,
        format="GIF",
        save_all=True,
        append_images=pal_frames[1:],
        duration=duration_ms,
        loop=0,
        transparency=255,
        disposal=2,
        optimize=True,
    )
    size = path.stat().st_size
    assert size < 256 * 1024, f"{path.name} exceeded 256 KiB: {size} bytes"


def anim_equalizer():
    frames = []
    n_frames = 12
    phases = (0.0, 1.5, 3.0, 4.4)
    bar_w = 64
    gap = 38
    start_x = (S - (4 * bar_w + 3 * gap)) // 2
    base_y = 434
    for f in range(n_frames):
        theta = (f / n_frames) * math.tau
        img = new_canvas()
        d = ImageDraw.Draw(img)
        for i, ph in enumerate(phases):
            h = int(112 + 258 * (0.5 + 0.5 * math.sin(theta + ph)))
            x = start_x + i * (bar_w + gap)
            col = mix(EMERALD, EMERALD_HI, i / 3)
            d.rounded_rectangle([x, base_y - h, x + bar_w, base_y], radius=bar_w // 2, fill=(*col, 255))
        frames.append(img)
    return frames, 70


def anim_vinyl_spin():
    frames = []
    n_frames = 16
    for f in range(n_frames):
        ang = (f / n_frames) * 360.0
        img = new_canvas()
        d = ImageDraw.Draw(img)
        # Vinyl outer body
        d.ellipse([36, 36, 476, 476], fill=(22, 24, 34, 255), outline=(255, 255, 255, 190), width=10)
        # Grooves
        for r in (194, 168, 142):
            d.ellipse([C - r, C - r, C + r, C + r], outline=(255, 255, 255, 48), width=4)
        # Rotating specular highlights
        for start in (ang, ang + 180):
            d.arc([78, 78, 434, 434], start, start + 48, fill=(*VIOLET_HI, 220), width=26)
        # Center label
        d.ellipse([C - 94, C - 94, C + 94, C + 94], fill=(*EMERALD, 255), outline=WHITE, width=10)
        # Label marker notch so rotation is unmistakable
        rad = math.radians(ang)
        nx = C + math.cos(rad) * 58
        ny = C + math.sin(rad) * 58
        d.ellipse([nx - 16, ny - 16, nx + 16, ny + 16], fill=WHITE)
        # Spindle
        d.ellipse([C - 26, C - 26, C + 26, C + 26], fill=(16, 17, 24, 255), outline=WHITE, width=6)
        frames.append(img)
    return frames, 65


def anim_live_dot():
    frames = []
    n_frames = 12
    for f in range(n_frames):
        p = f / n_frames
        img = new_canvas()
        d = ImageDraw.Draw(img)
        ring_r = int(124 + p * 108)
        ring_w = max(10, int(30 * (1.0 - p * 0.62)))
        ring_col = mix(CRIMSON_HI, (150, 50, 55), p * 0.55)
        if p < 0.88:
            d.ellipse(
                [C - ring_r, C - ring_r, C + ring_r, C + ring_r],
                outline=(*ring_col, 255),
                width=ring_w,
            )
        core_r = int(80 + 10 * math.sin(p * math.tau))
        d.ellipse([C - core_r, C - core_r, C + core_r, C + core_r], fill=(*CRIMSON, 255))
        d.ellipse([C - core_r // 2, C - core_r // 2 - 10, C + 6, C - 6], fill=(255, 190, 190, 255))
        frames.append(img)
    return frames, 80


def anim_loading():
    frames = []
    n_frames = 12
    for f in range(n_frames):
        start = (f / n_frames) * 360.0
        img = new_canvas()
        d = ImageDraw.Draw(img)
        d.ellipse([76, 76, 436, 436], outline=(98, 102, 118, 255), width=42)
        _round_arc(d, C, C, 159, start, start + 112, 42, (*VIOLET_HI, 255))
        frames.append(img)
    return frames, 65


def anim_note_float():
    """Floating beamed eighth notes gently bobbing in Studio Emerald -> Violet."""
    frames = []
    n_frames = 12
    for f in range(n_frames):
        theta = (f / n_frames) * math.tau
        bob = int(32 * math.sin(theta))
        tilt = int(16 * math.cos(theta))
        img = new_canvas()
        d = ImageDraw.Draw(img)
        # Beamed pair of eighth notes
        l_cx, l_cy = 160, 344 + bob
        r_cx, r_cy = 344, 316 + bob + tilt // 2
        stem_top_l = 126 + bob
        stem_top_r = 98 + bob + tilt // 2
        col_beam = mix(EMERALD_HI, VIOLET_HI, 0.5 + 0.5 * math.sin(theta))
        # Stems
        round_line(d, [(l_cx + 42, l_cy - 10), (l_cx + 42, stem_top_l)], 36, WHITE)
        round_line(d, [(r_cx + 42, r_cy - 10), (r_cx + 42, stem_top_r)], 36, WHITE)
        # Top beam (glowing accent)
        round_line(d, [(l_cx + 42, stem_top_l), (r_cx + 42, stem_top_r)], 44, (*col_beam, 255))
        round_line(d, [(l_cx + 42, stem_top_l + 62), (r_cx + 42, stem_top_r + 62)], 26, (*EMERALD, 255))
        # Tilted oval noteheads
        d.ellipse([l_cx - 64, l_cy - 48, l_cx + 58, l_cy + 46], fill=(*EMERALD_HI, 255))
        d.ellipse([r_cx - 64, r_cy - 48, r_cx + 58, r_cy + 46], fill=(*VIOLET_HI, 255))
        frames.append(img)
    return frames, 75


def anim_lyric_pulse():
    """Sleek 3-bar bouncing lyric cursor in Violet -> Cyan (sits beside active lyric line)."""
    frames = []
    n_frames = 12
    phases = (0.0, 2.0, 4.0)
    bar_w = 78
    gap = 46
    start_x = (S - (3 * bar_w + 2 * gap)) // 2
    for f in range(n_frames):
        theta = (f / n_frames) * math.tau
        img = new_canvas()
        d = ImageDraw.Draw(img)
        for i, ph in enumerate(phases):
            amp = 0.5 + 0.5 * math.sin(theta + ph)
            h = int(118 + 250 * amp)
            y1 = C - h // 2
            y2 = C + h // 2
            x = start_x + i * (bar_w + gap)
            col = mix(VIOLET_HI, CYAN, i / 2)
            d.rounded_rectangle([x, y1, x + bar_w, y2], radius=bar_w // 2, fill=(*col, 255))
        frames.append(img)
    return frames, 70


def anim_sparkle_anim():
    """Twinkling 4-point sparkles alternating Gold <-> Violet."""
    frames = []
    n_frames = 12
    for f in range(n_frames):
        theta = (f / n_frames) * math.tau
        s1 = 0.82 + 0.22 * math.sin(theta)
        s2 = 0.65 + 0.35 * math.sin(theta + 2.1)
        s3 = 0.55 + 0.45 * math.sin(theta + 4.2)
        mask = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(mask)
        _four_point_star(d, 218, 274, int(172 * s1), int(50 * s1), 255)
        _four_point_star(d, 386, 134, int(86 * s2), int(25 * s2), 255)
        _four_point_star(d, 398, 368, int(62 * s3), int(18 * s3), 255)
        t_col = 0.5 + 0.5 * math.sin(theta)
        c_top = mix(GOLD_HI, CYAN, t_col * 0.45)
        c_bot = mix(VIOLET_HI, GOLD, t_col * 0.35)
        frames.append(apply_gradient_mask(mask, c_top, c_bot))
    return frames, 75


def anim_fire_anim():
    """Smooth flickering Inferno -> Gold flame for Cook Mode & hype moments."""
    frames = []
    n_frames = 12
    for f in range(n_frames):
        theta = (f / n_frames) * math.tau
        sway = int(18 * math.sin(theta))
        lift = int(20 * math.cos(theta * 2))
        mask_outer = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(mask_outer)
        d.ellipse([116, 200, 396, 456], fill=255)
        d.polygon([(124, 300), (256 + sway, 58 + lift), (388, 300)], fill=255)
        d.polygon([(140, 260), (192 + sway // 2, 134 - lift // 2), (256, 260)], fill=255)
        d.polygon([(256, 260), (324 - sway // 2, 152 + lift // 2), (376, 260)], fill=255)
        flame = apply_gradient_mask(mask_outer, GOLD_HI, (255, 72, 24))
        # Inner bright core
        core_mask = Image.new("L", (S, S), 0)
        cd = ImageDraw.Draw(core_mask)
        cd.ellipse([178, 286, 334, 434], fill=255)
        cd.polygon([(186, 340), (256 - sway // 2, 198 + lift), (326, 340)], fill=255)
        core = apply_gradient_mask(core_mask, (255, 250, 210), GOLD_HI)
        flame.alpha_composite(core)
        frames.append(flame)
    return frames, 75


def anim_warn_anim():
    """Pulsing Amber warning triangle for moderation warns & node alerts."""
    frames = []
    n_frames = 12
    tri = rounded_polygon([(256, 72), (452, 424), (60, 424)], corner_r=36)
    for f in range(n_frames):
        theta = (f / n_frames) * math.tau
        pulse = 0.5 + 0.5 * math.sin(theta)
        c_top = mix(AMBER_HI, (255, 240, 150), pulse * 0.55)
        c_bot = mix(AMBER, CRIMSON, pulse * 0.25)
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).polygon(tri, fill=255)
        img = apply_gradient_mask(mask, c_top, c_bot)
        d = ImageDraw.Draw(img)
        round_line(d, [(256, 192), (256, 304)], 42, (*OBSIDIAN, 255))
        d.ellipse([231, 344, 281, 394], fill=(*OBSIDIAN, 255))
        frames.append(img)
    return frames, 80


def anim_refresh_anim():
    """Smooth rotating Sky -> White circular refresh arrows."""
    frames = []
    n_frames = 12
    for f in range(n_frames):
        ang = (f / n_frames) * 360.0
        img = new_canvas()
        d = ImageDraw.Draw(img)
        r = 148
        # Two opposing arcs with clean arrow heads
        for offset, col in ((0, SKY_HI), (180, WHITE)):
            a0 = ang + offset
            a1 = a0 + 124
            _round_arc(d, C, C, r, a0, a1, 38, (*col[:3], 255))
            rad = math.radians(a1)
            tx = C + math.cos(rad) * r
            ty = C + math.sin(rad) * r
            # Tangent arrow pointing clockwise
            t_ang = rad + math.pi / 2
            p_tip = (tx + math.cos(t_ang) * 44, ty + math.sin(t_ang) * 44)
            p_out = (tx + math.cos(rad) * 44 - math.cos(t_ang) * 24, ty + math.sin(rad) * 44 - math.sin(t_ang) * 24)
            p_in = (tx - math.cos(rad) * 44 - math.cos(t_ang) * 24, ty - math.sin(rad) * 44 - math.sin(t_ang) * 24)
            d.polygon([p_tip, p_out, p_in], fill=(*col[:3], 255))
        frames.append(img)
    return frames, 70


def anim_ttt_x_win_anim():
    """Animated winning X pulsing between Gold and Emerald with twinkling corner stars."""
    frames = []
    n_frames = 12
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    round_line(md, [(112, 112), (400, 400)], 92, 255)
    round_line(md, [(400, 112), (112, 400)], 92, 255)
    for f in range(n_frames):
        theta = (f / n_frames) * math.tau
        pulse = 0.5 + 0.5 * math.sin(theta)
        c_top = mix(GOLD_HI, WHITE[:3], pulse * 0.45)
        c_bot = mix(EMERALD_HI, GOLD, pulse * 0.65)
        img = apply_gradient_mask(mask, c_top, c_bot, diagonal=True)
        hd = ImageDraw.Draw(img)
        round_line(hd, [(118, 118), (394, 394)], 22, (255, 255, 240, 150))
        round_line(hd, [(394, 118), (118, 394)], 22, (255, 255, 240, 150))
        # Twinkling accent stars at top-center and bottom-center
        s1 = int(52 * (0.55 + 0.45 * math.sin(theta)))
        s2 = int(42 * (0.55 + 0.45 * math.sin(theta + math.pi)))
        if s1 > 12:
            _four_point_star(hd, 256, 76, s1, max(4, s1 // 3), (255, 248, 196, 245))
        if s2 > 12:
            _four_point_star(hd, 256, 436, s2, max(4, s2 // 3), (187, 247, 208, 245))
        frames.append(img)
    return frames, 70


def anim_ttt_o_win_anim():
    """Animated winning O ring pulsing between Gold and Emerald with twinkling stars."""
    frames = []
    n_frames = 12
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([66, 66, 446, 446], fill=255)
    md.ellipse([154, 154, 358, 358], fill=0)
    for f in range(n_frames):
        theta = (f / n_frames) * math.tau
        pulse = 0.5 + 0.5 * math.sin(theta)
        c_top = mix(GOLD_HI, WHITE[:3], pulse * 0.45)
        c_bot = mix(EMERALD_HI, GOLD, pulse * 0.65)
        img = apply_gradient_mask(mask, c_top, c_bot, diagonal=True)
        hd = ImageDraw.Draw(img)
        _round_arc(hd, C, C, 146, 195 + f * 30, 275 + f * 30, 22, (255, 255, 235, 165))
        # Center sparkle
        sc = int(58 * (0.5 + 0.5 * math.sin(theta * 2)))
        if sc > 12:
            _four_point_star(hd, C, C, sc, max(4, sc // 3), (254, 249, 195, 245))
        frames.append(img)
    return frames, 70


def anim_ttt_trophy_anim():
    """Shimmering golden championship trophy with symmetric handles and orbiting sparkle stars."""
    frames = []
    n_frames = 12
    cup_mask = Image.new("L", (S, S), 0)
    cd = ImageDraw.Draw(cup_mask)
    # Symmetric handles joined cleanly into the left and right walls of the bowl
    _round_arc(cd, 150, 178, 66, 95, 265, 28, 255)
    _round_arc(cd, 362, 178, 66, 275, 85, 28, 255)
    # Main cup bowl (top lip + curved body)
    cd.rounded_rectangle([136, 90, 376, 134], radius=22, fill=255)
    cd.rounded_rectangle([146, 100, 366, 232], radius=32, fill=255)
    cd.chord([146, 140, 366, 336], 0, 180, fill=255)
    # Stem and pedestal base
    cd.rounded_rectangle([226, 304, 286, 386], radius=16, fill=255)
    cd.rounded_rectangle([160, 374, 352, 434], radius=24, fill=255)

    for f in range(n_frames):
        theta = (f / n_frames) * math.tau
        pulse = 0.5 + 0.5 * math.sin(theta)
        c_top = mix(GOLD_HI, (255, 252, 224), pulse * 0.65)
        c_bot = mix(AMBER, (217, 119, 6), pulse * 0.25)
        img = apply_gradient_mask(cup_mask, c_top, c_bot, diagonal=True)
        # Moving specular gloss band strictly clipped to cup_mask
        sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sheen)
        gx = 160 + int(192 * (f / n_frames))
        sd.line([(gx, 86), (gx - 34, 326)], fill=(255, 255, 245, 95), width=28)
        sheen_alpha = sheen.getchannel("A")
        clipped_alpha = Image.eval(cup_mask, lambda a: a)
        from PIL import ImageChops
        sheen.putalpha(ImageChops.multiply(sheen_alpha, clipped_alpha))
        img.alpha_composite(sheen)

        d = ImageDraw.Draw(img)
        # Subtle inner star emblem
        _four_point_star(d, C, 198, 42, 14, (255, 255, 240, 220))
        # Orbiting twinkle stars
        s1 = int(48 * (0.45 + 0.55 * math.sin(theta)))
        s2 = int(40 * (0.45 + 0.55 * math.sin(theta + 2.2)))
        if s1 > 10:
            _four_point_star(d, 418, 92, s1, max(4, s1 // 3), (254, 249, 195, 245))
        if s2 > 10:
            _four_point_star(d, 94, 108, s2, max(4, s2 // 3), (255, 255, 255, 235))
        frames.append(img)
    return frames, 75


def anim_party_anim():
    """Animated Studio Glass party popper burst with orbiting colorful confetti."""
    frames = []
    n_frames = 12
    # Cone tilted up-right from bottom-left
    cone_pts = rounded_polygon([(86, 424), (176, 178), (334, 336)], corner_r=24)
    particles = [
        (286, 186, 56, -78, GOLD_HI, 22),
        (232, 132, 14, -84, ROSE_HI, 18),
        (344, 240, 84, -36, EMERALD_HI, 20),
        (320, 142, 76, -86, CYAN, 16),
        (260, 212, 34, -34, VIOLET_HI, 16),
        (376, 186, 70, -18, AMBER_HI, 15),
    ]
    for f in range(n_frames):
        p = f / n_frames
        # Smooth pop pulse
        pulse = math.sin(p * math.pi)
        img = new_canvas()
        # Cone mask
        cm = Image.new("L", (S, S), 0)
        ImageDraw.Draw(cm).polygon(cone_pts, fill=255)
        cone = apply_gradient_mask(cm, GOLD_HI, ROSE, diagonal=True)
        # Diagonal stripes clipped inside cone
        stripes = new_canvas()
        sd = ImageDraw.Draw(stripes)
        sd.line([(106, 306), (218, 418)], fill=(255, 255, 255, 110), width=26)
        sd.line([(134, 238), (274, 378)], fill=(*VIOLET_HI, 170), width=24)
        clipped = new_canvas()
        clipped.paste(stripes, (0, 0), cm)
        cone.alpha_composite(clipped)
        img.alpha_composite(cone)

        d = ImageDraw.Draw(img)
        # Rim opening ellipse
        round_line(d, [(174, 176), (336, 338)], 24, WHITE)
        # Bursting ribbons & confetti
        for bx, by, dx, dy, col, sz in particles:
            t = (p + (bx % 37) / 100.0) % 1.0
            cx = bx + dx * t
            cy = by + dy * t + int(24 * t * t)
            r = max(6, int(sz * (1.0 - 0.55 * t)))
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*col[:3], 255))
        # Starburst spark right above rim
        sc = int(38 * (0.45 + 0.55 * pulse))
        if sc > 10:
            _four_point_star(d, 358, 124, sc, max(4, sc // 3), (255, 250, 210, 245))
        frames.append(img)
    return frames, 70


ANIM_BUILDERS = {
    "ml_equalizer": anim_equalizer,
    "ml_vinyl_spin": anim_vinyl_spin,
    "ml_live_dot": anim_live_dot,
    "ml_loading": anim_loading,
    "ml_note_float": anim_note_float,
    "ml_lyric_pulse": anim_lyric_pulse,
    "ml_sparkle_anim": anim_sparkle_anim,
    "ml_fire_anim": anim_fire_anim,
    "ml_warn_anim": anim_warn_anim,
    "ml_refresh_anim": anim_refresh_anim,
    "ml_ttt_x_win_anim": anim_ttt_x_win_anim,
    "ml_ttt_o_win_anim": anim_ttt_o_win_anim,
    "ml_ttt_trophy_anim": anim_ttt_trophy_anim,
    "ml_party_anim": anim_party_anim,
}


def load_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def build_preview_sheet(items, out_path: Path):
    """Render a Discord dark-mode contact sheet (#313338 + #2B2D31) with 64px + 24px previews."""
    cols = 5
    rows = math.ceil(len(items) / cols)
    cell_w, cell_h = 200, 148
    pad = 28
    header_h = 92
    W = pad * 2 + cols * cell_w
    H = header_h + pad + rows * cell_h + pad

    sheet = Image.new("RGBA", (W, H), (30, 31, 34, 255))
    d = ImageDraw.Draw(sheet)
    title_font = load_font(28, bold=True)
    sub_font = load_font(15, bold=False)
    lbl_font = load_font(13, bold=True)
    tag_font = load_font(10, bold=True)

    d.text((pad, 24), "Mini Luffy — Studio Glass Vinyl Emoji Pack", font=title_font, fill=(248, 250, 252, 255))
    d.text(
        (pad, 60),
        f"{len(items)} custom Discord Application Emojis  •  128×128 px  •  Transparent PNG + Animated GIF (<256 KiB)",
        font=sub_font,
        fill=(148, 155, 164, 255),
    )

    for idx, (name, icon_rgba, is_anim) in enumerate(items):
        r, c = divmod(idx, cols)
        x = pad + c * cell_w + 6
        y = header_h + r * cell_h + 6
        w, h = cell_w - 12, cell_h - 12
        # Discord card bg (#313338)
        d.rounded_rectangle([x, y, x + w, y + h], radius=14, fill=(49, 51, 56, 255), outline=(66, 69, 75, 255), width=1)
        # Main 64px preview
        big = icon_rgba.resize((64, 64), Image.Resampling.LANCZOS)
        sheet.alpha_composite(big, (x + 28, y + 20))
        # Chat-size 24px preview on Discord button surface (#4E5058)
        d.rounded_rectangle([x + 114, y + 32, x + 154, y + 72], radius=8, fill=(78, 80, 88, 255))
        small = icon_rgba.resize((24, 24), Image.Resampling.LANCZOS)
        sheet.alpha_composite(small, (x + 122, y + 40))
        # GIF badge
        if is_anim:
            d.rounded_rectangle([x + w - 42, y + 8, x + w - 8, y + 26], radius=6, fill=(29, 185, 84, 255))
            d.text((x + w - 34, y + 11), "GIF", font=tag_font, fill=(255, 255, 255, 255))
        # Label
        d.text((x + 14, y + 102), f":{name}:", font=lbl_font, fill=(226, 232, 240, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.convert("RGB").save(out_path, format="PNG", optimize=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", type=Path, default=None, help="Optional path for dark-mode contact sheet PNG")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    preview_items = []
    files = []

    for name, fn in ANIM_BUILDERS.items():
        frames, dur = fn()
        out_path = OUT_DIR / f"{name}.gif"
        save_transparent_gif(frames, out_path, duration_ms=dur)
        files.append(out_path)
        preview_items.append((name, downscale(frames[2]), True))
        print(f"  [GIF] {out_path.name:<22} {out_path.stat().st_size / 1024:6.1f} KiB")

    for name, fn in STATIC_BUILDERS.items():
        im = fn()
        out_path = OUT_DIR / f"{name}.png"
        downscale(im).save(out_path, format="PNG", optimize=True)
        files.append(out_path)
        preview_items.append((name, downscale(im), False))
        print(f"  [PNG] {out_path.name:<22} {out_path.stat().st_size / 1024:6.1f} KiB")

    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, arcname=f.name)
    print(f"\nBuilt {len(files)} emojis -> {ZIP_PATH} ({ZIP_PATH.stat().st_size / 1024:.1f} KiB)")

    if args.preview:
        build_preview_sheet(preview_items, args.preview)
        print(f"Preview sheet -> {args.preview}")


if __name__ == "__main__":
    main()
