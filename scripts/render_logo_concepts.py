"""Render logo concept drafts for 但问智能 to PNG previews.

Concepts (64x64 grid, 4x supersampling):
  A - refined current mark (centered ring + check, deeper blue, harmonized strokes)
  B - abstract 问: open rounded frame (door = 问 without 口) + check as the answer inside
  C - dialogue-bubble ring + check (但问 = just ask, check = answered)
"""
from PIL import Image, ImageDraw


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def diagonal_gradient(size, stops):
    img = Image.new("RGB", (size, size))
    px = img.load()
    colors = [(p, hex_rgb(c)) for p, c in stops]
    span = 2 * size
    for y in range(size):
        for x in range(size):
            t = (x + y) / span
            for i in range(len(colors) - 1):
                p0, c0 = colors[i]
                p1, c1 = colors[i + 1]
                if p0 <= t <= p1:
                    f = (t - p0) / (p1 - p0) if p1 > p0 else 0
                    px[x, y] = tuple(round(c0[k] + (c1[k] - c0[k]) * f) for k in range(3))
                    break
            else:
                px[x, y] = colors[-1][1] if t > colors[-1][0] else colors[0][1]
    return img


GOLD = [(0.0, "#FFD869"), (0.55, "#F2B731"), (1.0, "#D99A0E")]


def new_canvas(size, bg_stops, radius=14):
    S = size * 4
    u = S / 64.0
    bg = diagonal_gradient(S, bg_stops).convert("RGBA")
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S, S], radius=radius * u, fill=255)
    out.paste(bg, (0, 0), mask)
    gold = diagonal_gradient(S, GOLD).convert("RGBA")
    return out, gold, S, u


def stamp(out, gold, mask, S):
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(gold, (0, 0), mask)
    out.alpha_composite(layer)


def ring_mask(S, u, cx, cy, r, w):
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    cx, cy, r, w = cx * u, cy * u, r * u, w * u
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
    d.ellipse([cx - r + w, cy - r + w, cx + r - w, cy + r - w], fill=0)
    return m


def polyline_mask(S, u, pts, w, cap=2):
    """cap: extra cap extension factor for butt ends (0 = round caps only)."""
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    wpx = round(w * u)
    P = [(x * u, y * u) for x, y in pts]
    for a, b in zip(P, P[1:]):
        d.line([a, b], fill=255, width=wpx)
    for i, p in enumerate(P):
        if cap and i in (0, len(P) - 1) and cap > 0:
            pass
        d.ellipse([p[0] - wpx / 2, p[1] - wpx / 2, p[0] + wpx / 2, p[1] + wpx / 2], fill=255)
    return m


def concept_a(size):
    out, gold, S, u = new_canvas(size, [(0.0, "#2B6BF3"), (1.0, "#173FA8")])
    stamp(out, gold, ring_mask(S, u, 32, 32, 15.5, 5), S)
    stamp(out, gold, polyline_mask(S, u, [(23, 33.5), (29.5, 40), (44.5, 21.5)], 5.5), S)
    return out.resize((size, size), Image.LANCZOS)


def concept_b(size):
    out, gold, S, u = new_canvas(size, [(0.0, "#16265C"), (1.0, "#0B1536")], radius=14)
    # 门: rounded frame, doorway opening at the bottom (27..37). Posts end short
    # of the frame baseline so the gap reads as an open door, not feet.
    frame = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(frame)
    x0, y0, x1, y1, rad, w = 17 * u, 15 * u, 47 * u, 47 * u, 7 * u, 5 * u
    d.rounded_rectangle([x0, y0, x1, y1], radius=rad, outline=255, width=round(w))
    gap = Image.new("L", (S, S), 0)
    ImageDraw.Draw(gap).rectangle([27 * u, 43.2 * u, 37 * u, y1 + w], fill=255)
    from PIL import ImageChops

    frame = ImageChops.subtract(frame, gap)
    stamp(out, gold, frame, S)
    # 口 -> a check (the answer) floating in the doorway
    stamp(out, gold, polyline_mask(S, u, [(24.5, 31), (30.5, 37), (41, 23.5)], 5.5), S)
    return out.resize((size, size), Image.LANCZOS)


def concept_c(size):
    out, gold, S, u = new_canvas(size, [(0.0, "#2B6BF3"), (1.0, "#173FA8")])
    # Q for Question: ring + a clean tail exiting tangentially at bottom-left.
    stamp(out, gold, ring_mask(S, u, 32, 30.5, 15.5, 5), S)
    stamp(out, gold, polyline_mask(S, u, [(23.5, 42.5), (17, 50)], 5), S)
    # check = the answer, kept inside the ring
    stamp(out, gold, polyline_mask(S, u, [(25, 30.5), (30.5, 36), (41, 23)], 5.5), S)
    return out.resize((size, size), Image.LANCZOS)


def arc_mask(S, u, cx, cy, r, w, a0, a1):
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    d.arc(
        [(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u],
        start=a0, end=a1, fill=255, width=round(w * u),
    )
    return m


def dot_mask(S, u, cx, cy, r):
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).ellipse(
        [(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], fill=255
    )
    return m


BLUE = [(0.0, "#2A66F0"), (1.0, "#18358F")]


def concept_d(size):
    """D monogram: spine + open bowl, circuit gap with a node (AI) at the aperture."""
    out, gold, S, u = new_canvas(size, BLUE)
    import math

    cx, cy, r = 26, 32, 19.2
    # bowl with a wider gap from -42°..6° (top-right aperture)
    stamp(out, gold, arc_mask(S, u, cx, cy, r, 5, -118, -42), S)
    stamp(out, gold, arc_mask(S, u, cx, cy, r, 5, 6, 118), S)
    # rounded ends at spine-side junctions and gap edges
    for ang in (-118, 118, -42, 6):
        a = math.radians(ang)
        stamp(out, gold, dot_mask(S, u, cx + r * math.cos(a), cy + r * math.sin(a), 2.5), S)
    # spine
    stamp(out, gold, polyline_mask(S, u, [(16.8, 15.2), (16.8, 48.8)], 5), S)
    # node floating in the gap
    a = math.radians(-18)
    stamp(out, gold, dot_mask(S, u, cx + r * math.cos(a), cy + r * math.sin(a), 3.4), S)
    return out.resize((size, size), Image.LANCZOS)


def concept_e(size):
    """问 character mark: even-stroke arch (门) + centered 口 node."""
    out, gold, S, u = new_canvas(size, BLUE)
    from PIL import ImageChops

    w = 4.6
    # arch = rounded-rect outline with the bottom edge erased — perfect corners
    frame = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(frame)
    d.rounded_rectangle([19 * u, 19 * u, 45 * u, 49 * u], radius=5 * u, outline=255, width=round(w * u))
    cut = Image.new("L", (S, S), 0)
    ImageDraw.Draw(cut).rectangle([19 * u, 46.5 * u, 45 * u, 52 * u], fill=255)
    frame = ImageChops.subtract(frame, cut)
    stamp(out, gold, frame, S)
    # 口 as a rounded-square node, optically centered in the arch
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle(
        [26.5 * u, 32.5 * u, 37.5 * u, 43.5 * u], radius=2.6 * u, outline=255, width=round(4 * u)
    )
    stamp(out, gold, node, S)
    return out.resize((size, size), Image.LANCZOS)


def concept_f(size):
    """Question mark: continuous arc-to-stem stroke, square node dot, one satellite node."""
    out, gold, S, u = new_canvas(size, BLUE)
    import math

    cx, cy, r = 31, 26, 10.5
    # arc runs into the stem at the bottom (90°) — one continuous stroke
    stamp(out, gold, arc_mask(S, u, cx, cy, r, 5, -115, 90), S)
    a = math.radians(-115)
    stamp(out, gold, dot_mask(S, u, cx + r * math.cos(a), cy + r * math.sin(a), 2.5), S)
    stamp(out, gold, polyline_mask(S, u, [(cx, cy + r), (cx, 41.5)], 5), S)
    # dot = square node
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle(
        [(cx - 2.7) * u, 45.8 * u, (cx + 2.7) * u, 51.2 * u], radius=1.5 * u, fill=255
    )
    stamp(out, gold, node, S)
    # satellite node floating off the arc's open end (neural hint)
    stamp(out, gold, dot_mask(S, u, cx + (r + 6.5) * math.cos(a), cy + (r + 6.5) * math.sin(a), 2.3), S)
    return out.resize((size, size), Image.LANCZOS)


def concept_g(size):
    """Bold 问: heavy even strokes, monumental proportions, no gimmicks."""
    out, gold, S, u = new_canvas(size, BLUE)
    from PIL import ImageChops

    w = 7.0
    arch = Image.new("L", (S, S), 0)
    ImageDraw.Draw(arch).rounded_rectangle(
        [15 * u, 13 * u, 49 * u, 53 * u], radius=8 * u, outline=255, width=round(w * u)
    )
    cut = Image.new("L", (S, S), 0)
    ImageDraw.Draw(cut).rectangle([15 * u, 45 * u, 49 * u, 56 * u], fill=255)
    arch = ImageChops.subtract(arch, cut)
    stamp(out, gold, arch, S)
    # 口: heavy rounded-square outline
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle(
        [25.5 * u, 28 * u, 38.5 * u, 41 * u], radius=3.2 * u, outline=255, width=round(6 * u)
    )
    stamp(out, gold, node, S)
    return out.resize((size, size), Image.LANCZOS)


def concept_h(size):
    """Seal (印章): solid gold block, arched doorway knocked out, gold 口 node inside."""
    out, gold, S, u = new_canvas(size, BLUE)
    from PIL import ImageChops

    block = Image.new("L", (S, S), 0)
    ImageDraw.Draw(block).rounded_rectangle([13 * u, 12 * u, 51 * u, 52 * u], radius=9 * u, fill=255)
    # doorway: filled arch-shaped cutout (rounded top, open bottom)
    arch = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(arch)
    d.rounded_rectangle([22 * u, 19 * u, 42 * u, 50 * u], radius=6 * u, fill=255)
    ImageDraw.Draw(arch).rectangle([22 * u, 44 * u, 42 * u, 52 * u], fill=255)
    mask = ImageChops.subtract(block, arch)
    stamp(out, gold, mask, S)
    # 口 node: solid gold square standing in the doorway
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle([27 * u, 30 * u, 37 * u, 40 * u], radius=2.4 * u, fill=255)
    stamp(out, gold, node, S)
    return out.resize((size, size), Image.LANCZOS)


def concept_g_lockup(size):
    """Preview: bold 问 icon + 但问智能 wordmark, horizontal lockup on white."""
    icon = concept_g(256)
    W, H = 512 * 2, 256
    canvas = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    canvas.alpha_composite(icon, (0, 0))
    from PIL import ImageFont

    font = None
    for fp in ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"):
        try:
            font = ImageFont.truetype(fp, 108)
            break
        except OSError:
            continue
    d = ImageDraw.Draw(canvas)
    if font:
        d.text((300, 52), "但问智能", font=font, fill=(24, 53, 143, 255))
        try:
            latin = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 40)
        except OSError:
            latin = font
        d.text((304, 176), "DANWEN AI", font=latin, fill=(140, 150, 175, 255))
    return canvas.resize((W // 2, H // 2), Image.LANCZOS)


def concept_i(size):
    """回: closed bold square frame + solid inner 口 — 有问必回."""
    out, gold, S, u = new_canvas(size, BLUE)
    frame = Image.new("L", (S, S), 0)
    ImageDraw.Draw(frame).rounded_rectangle(
        [15 * u, 14 * u, 49 * u, 50 * u], radius=7 * u, outline=255, width=round(6.5 * u)
    )
    stamp(out, gold, frame, S)
    inner = Image.new("L", (S, S), 0)
    ImageDraw.Draw(inner).rounded_rectangle([26 * u, 26.5 * u, 38 * u, 38.5 * u], radius=2.6 * u, fill=255)
    stamp(out, gold, inner, S)
    return out.resize((size, size), Image.LANCZOS)


def concept_j(size):
    """外圆内方: closed gold ring + square seal core (ancient coin structure)."""
    out, gold, S, u = new_canvas(size, BLUE)
    stamp(out, gold, ring_mask(S, u, 32, 32, 17, 6.5), S)
    inner = Image.new("L", (S, S), 0)
    ImageDraw.Draw(inner).rounded_rectangle([25.5 * u, 25.5 * u, 38.5 * u, 38.5 * u], radius=2.8 * u, fill=255)
    stamp(out, gold, inner, S)
    # blue square hole at the core (coin's square hole / chip core)
    hole = Image.new("L", (S, S), 0)
    ImageDraw.Draw(hole).rectangle([30 * u, 30 * u, 34 * u, 34 * u], fill=255)
    from PIL import ImageChops

    # punch the hole by stamping bg-colored square
    bg_px = diagonal_gradient(S, BLUE).convert("RGBA")
    hole_layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hole_layer.paste(bg_px, (0, 0), hole)
    out.alpha_composite(hole_layer)
    return out.resize((size, size), Image.LANCZOS)


def concept_k(size):
    """Closed ring embracing a bold question mark."""
    out, gold, S, u = new_canvas(size, BLUE)
    stamp(out, gold, ring_mask(S, u, 32, 32, 17.5, 6), S)
    import math

    cx, cy, r = 32, 27.5, 6.3
    stamp(out, gold, arc_mask(S, u, cx, cy, r, 4.4, -115, 90), S)
    a = math.radians(-115)
    stamp(out, gold, dot_mask(S, u, cx + r * math.cos(a), cy + r * math.sin(a), 2.2), S)
    stamp(out, gold, polyline_mask(S, u, [(cx, cy + r), (cx, 36.5)], 4.4), S)
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle(
        [(cx - 2.4) * u, 40 * u, (cx + 2.4) * u, 44.8 * u], radius=1.3 * u, fill=255
    )
    stamp(out, gold, node, S)
    return out.resize((size, size), Image.LANCZOS)


def _bold_d(out, gold, S, u):
    """Closed bold D: spine + arc bowl, stroke 8, ends merged into the spine."""
    import math

    cx, cy, r, w = 30, 32, 19, 8
    a = math.degrees(math.acos(-12 / 19))  # endpoints land on the spine centerline
    stamp(out, gold, arc_mask(S, u, cx, cy, r, w, -a, a), S)
    stamp(out, gold, polyline_mask(S, u, [(18, 16), (18, 48)], w), S)
    return cx, cy, r, w


def _punch_bg(out, mask, S):
    bg_px = diagonal_gradient(S, BLUE).convert("RGBA")
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(bg_px, (0, 0), mask)
    out.alpha_composite(layer)


def concept_l1(size):
    """Pure geometric D, closed and bold."""
    out, gold, S, u = new_canvas(size, BLUE)
    _bold_d(out, gold, S, u)
    return out.resize((size, size), Image.LANCZOS)


def concept_l2(size):
    """D with a square counter — 外D内口 (Danwen x 问). D is solid gold, hole is navy."""
    out, gold, S, u = new_canvas(size, BLUE)
    from PIL import ImageChops

    # solid D silhouette: disc clipped flat at the spine plane + spine rect
    outer = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(outer)
    cx, cy, r = 30, 32, 19
    d.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], fill=255)
    d.rectangle([0, 0, 14 * u, S], fill=0)
    d.rounded_rectangle([14 * u, 16 * u, 22 * u, 48 * u], radius=4 * u, fill=255)
    # D counter: inner disc clipped at the spine's inner edge
    inner = Image.new("L", (S, S), 0)
    di = ImageDraw.Draw(inner)
    ri = r - 8
    di.ellipse([(cx - ri) * u, (cy - ri) * u, (cx + ri) * u, (cy + ri) * u], fill=255)
    di.rectangle([0, 0, 22 * u, S], fill=0)
    stamp(out, gold, ImageChops.subtract(outer, inner), S)
    # square hole as the counter's core: navy punch into the gold bowl...
    # instead: keep counter navy and add a gold square frame inside it (回 structure)
    sq = Image.new("L", (S, S), 0)
    ImageDraw.Draw(sq).rounded_rectangle(
        [26.5 * u, 26 * u, 37.5 * u, 38 * u], radius=2.4 * u, outline=255, width=round(4.2 * u)
    )
    stamp(out, gold, sq, S)
    return out.resize((size, size), Image.LANCZOS)


def concept_l3(size):
    """Closed D holding a solid square seal/chip core."""
    out, gold, S, u = new_canvas(size, BLUE)
    _bold_d(out, gold, S, u)
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle([26.5 * u, 26.5 * u, 37.5 * u, 37.5 * u], radius=2.6 * u, fill=255)
    stamp(out, gold, node, S)
    return out.resize((size, size), Image.LANCZOS)


def _np():
    import numpy as np

    return np


def radial_bg(size, inner, outer, center=(0.5, 0.40)):
    """Deep navy radial vignette background."""
    np = _np()
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float64)
    dx = (xx / size - center[0]) * 1.0
    dy = (yy / size - center[1]) * 1.15
    t = np.clip(np.sqrt(dx * dx + dy * dy) / 0.72, 0, 1)
    c0 = np.array(hex_rgb(inner), dtype=np.float64)
    c1 = np.array(hex_rgb(outer), dtype=np.float64)
    arr = c0[None, None, :] * (1 - t[..., None]) + c1[None, None, :] * t[..., None]
    return Image.fromarray(arr.astype("uint8"), "RGB").convert("RGBA")


def vertical_gradient(size, stops):
    np = _np()
    t = np.linspace(0, 1, size)
    cols = np.zeros((size, 3))
    ps = [p for p, _ in stops]
    cs = np.array([hex_rgb(c) for _, c in stops], dtype=np.float64)
    for k in range(3):
        cols[:, k] = np.interp(t, ps, cs[:, k])
    arr = np.repeat(cols[:, None, :], size, axis=1)
    return Image.fromarray(arr.astype("uint8"), "RGB").convert("RGBA")


def stamp_metal(out, mask, S, u):
    """Metallic gold: vertical multi-stop gradient + chiseled top/bottom edges."""
    from PIL import ImageChops

    base = vertical_gradient(
        S, [(0.0, "#FFEDB0"), (0.30, "#F7C948"), (0.62, "#E8A61C"), (1.0, "#B97A08")]
    )
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(base, (0, 0), mask)
    out.alpha_composite(layer)

    e = max(1, round(0.7 * u))
    shifted_down = mask.transform((S, S), Image.AFFINE, (1, 0, 0, 0, 1, -e))
    shifted_up = mask.transform((S, S), Image.AFFINE, (1, 0, 0, 0, 1, e))
    top_edge = ImageChops.subtract(mask, shifted_down)
    bot_edge = ImageChops.subtract(mask, shifted_up)
    hi = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hi.paste(Image.new("RGBA", (S, S), (255, 246, 200, 255)), (0, 0), top_edge)
    out.alpha_composite(hi)
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sh.paste(Image.new("RGBA", (S, S), (120, 74, 4, 255)), (0, 0), bot_edge)
    out.alpha_composite(sh)


def _fullbleed_d_masks(S, u):
    """Full-bleed D怀回 masks: (d_ring_mask, kou_ring_mask). Mark spans x10..58."""
    from PIL import ImageChops

    cx, cy, r, w = 34, 32, 24, 9
    outer = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(outer)
    d.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], fill=255)
    d.rectangle([0, 0, 10 * u, S], fill=0)
    d.rounded_rectangle([10 * u, 12 * u, 21.5 * u, 52 * u], radius=4.5 * u, fill=255)
    inner = Image.new("L", (S, S), 0)
    di = ImageDraw.Draw(inner)
    ri = r - w
    di.ellipse([(cx - ri) * u, (cy - ri) * u, (cx + ri) * u, (cy + ri) * u], fill=255)
    di.rectangle([0, 0, 19 * u, S], fill=0)
    d_ring = ImageChops.subtract(outer, inner)
    kou = Image.new("L", (S, S), 0)
    ImageDraw.Draw(kou).rounded_rectangle(
        [27 * u, 24.5 * u, 41 * u, 39.5 * u], radius=3 * u, outline=255, width=round(5 * u)
    )
    return d_ring, kou


def concept_m1(size):
    """Full-bleed metallic D怀回 on radial navy — presentation render."""
    S = size * 4
    u = S / 64.0
    out = radial_bg(S, "#24479E", "#0E1A47")
    d_ring, kou = _fullbleed_d_masks(S, u)
    stamp_metal(out, d_ring, S, u)
    stamp_metal(out, kou, S, u)
    return out.resize((size, size), Image.LANCZOS)


def concept_m2(size):
    """Lockup: metallic D怀回 mark on white + 但问智能 wordmark."""
    S = 256 * 4
    u = S / 64.0
    mark = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d_ring, kou = _fullbleed_d_masks(S, u)
    stamp_metal(mark, d_ring, S, u)
    stamp_metal(mark, kou, S, u)
    mark = mark.resize((256, 256), Image.LANCZOS)

    W, H = 1024, 512
    canvas = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    canvas.alpha_composite(mark, (40, 128))
    from PIL import ImageFont

    font = None
    for fp in ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"):
        try:
            font = ImageFont.truetype(fp, 150)
            break
        except OSError:
            continue
    d = ImageDraw.Draw(canvas)
    if font:
        d.text((330, 130), "但问智能", font=font, fill=(16, 30, 74, 255))
        try:
            latin = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 52)
        except OSError:
            latin = font
        d.text((336, 320), "DANWEN AI", font=latin, fill=(150, 160, 185, 255))
    return canvas.resize((W // 2, H // 2), Image.LANCZOS)


def _catmull_rom(points, samples=12):
    """Smooth polyline through control points."""
    pts = [points[0]] + list(points) + [points[-1]]
    out = []
    for i in range(len(pts) - 3):
        p0, p1, p2, p3 = pts[i], pts[i + 1], pts[i + 2], pts[i + 3]
        for j in range(samples):
            t = j / samples
            t2, t3 = t * t, t * t * t
            x = 0.5 * (
                (2 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3
            )
            out.append((x, y))
    out.append(points[-1])
    return out


PROFILE = [
    (29.5, 17.2),  # forehead top
    (26.8, 18.8),
    (25.2, 21.8),  # brow
    (25.6, 24.8),
    (26.8, 26.3),  # nose bridge
    (24.8, 28.6),  # nose tip
    (26.4, 30.0),
    (27.8, 30.9),  # philtrum
    (26.6, 32.0),  # upper lip
    (27.6, 33.0),  # mouth notch
    (26.8, 34.4),  # lower lip
    (28.2, 35.8),
    (27.6, 38.0),  # chin
    (30.0, 40.8),  # jaw
    (32.5, 43.8),
    (34.5, 46.6),
]


def concept_n(size, smile=True, name=""):
    """Solid silhouette D, negative-space face profile in the counter (blue-gold)."""
    from PIL import ImageChops

    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    cx, cy, r = 34, 32, 24
    # solid D silhouette
    outer = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(outer)
    d.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], fill=255)
    d.rectangle([0, 0, 12 * u, S], fill=0)
    d.rounded_rectangle([12 * u, 10 * u, 23 * u, 54 * u], radius=5 * u, fill=255)
    # counter = inner disc minus region left of the face profile
    inner = Image.new("L", (S, S), 0)
    di = ImageDraw.Draw(inner)
    ri = r - 8.5
    di.ellipse([(cx - ri) * u, (cy - ri) * u, (cx + ri) * u, (cy + ri) * u], fill=255)
    face_side = Image.new("L", (S, S), 0)
    prof = [(x * u, y * u) for x, y in _catmull_rom(PROFILE)]
    poly = [(0, 0), (prof[0][0], 0)] + prof + [(prof[-1][0], S), (0, S)]
    ImageDraw.Draw(face_side).polygon(poly, fill=255)
    counter = ImageChops.subtract(inner, face_side)
    stamp(out, gold, ImageChops.subtract(outer, counter), S)
    if smile:
        smile_m = Image.new("L", (S, S), 0)
        ds = ImageDraw.Draw(smile_m)
        ds.arc([(26 * u, 30.5 * u), (38 * u, 40.5 * u)], start=25, end=155, fill=255, width=round(1.9 * u))
        for ex, ey in [(27.1, 37.9), (36.9, 37.9)]:
            ds.ellipse([(ex - 0.95) * u, (ey - 0.95) * u, (ex + 0.95) * u, (ey + 0.95) * u], fill=255)
        # smile only inside the counter (face area)
        stamp(out, gold, ImageChops.multiply(smile_m, counter), S)
    return out.resize((size, size), Image.LANCZOS)


def concept_n1(size):
    return concept_n(size, smile=True)


def concept_n2(size):
    return concept_n(size, smile=False)


def _solid_d_mask(S, u):
    outer = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(outer)
    cx, cy, r = 34, 32, 24
    d.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], fill=255)
    d.rectangle([0, 0, 12 * u, S], fill=0)
    d.rounded_rectangle([12 * u, 10 * u, 23 * u, 54 * u], radius=5 * u, fill=255)
    return outer


def _glyph_mask(S, u, char, fonts, size_grid, center=(35, 32)):
    """Render a bold glyph as a mask, centered (anchor=mm)."""
    from PIL import ImageFont

    font = None
    for fp in fonts:
        try:
            font = ImageFont.truetype(fp, round(size_grid * u))
            break
        except OSError:
            continue
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).text((center[0] * u, center[1] * u), char, font=font, fill=255, anchor="mm")
    return m


def concept_o1(size):
    """Solid gold D with the character 问 carved out (negative space)."""
    from PIL import ImageChops

    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    d_mask = _solid_d_mask(S, u)
    wen = _glyph_mask(S, u, "问", ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf"], 30, center=(35.5, 32))
    stamp(out, gold, ImageChops.subtract(d_mask, wen), S)
    return out.resize((size, size), Image.LANCZOS)


def concept_o2(size):
    """Solid gold D with a bold ? carved out (negative space)."""
    from PIL import ImageChops

    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    d_mask = _solid_d_mask(S, u)
    q = _glyph_mask(S, u, "?", ["C:/Windows/Fonts/ariblk.ttf", "C:/Windows/Fonts/arialbd.ttf"], 32, center=(35.5, 32.5))
    stamp(out, gold, ImageChops.subtract(d_mask, q), S)
    return out.resize((size, size), Image.LANCZOS)


def concept_o3(size):
    """Solid gold D with 楷体 问 carved out (classical, seal-like)."""
    from PIL import ImageChops

    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    d_mask = _solid_d_mask(S, u)
    wen = _glyph_mask(
        S, u, "问",
        ["C:/Windows/Fonts/simkai.ttf", "C:/Windows/Fonts/kaiu.ttf", "C:/Windows/Fonts/msyhbd.ttc"],
        31, center=(35.5, 32),
    )
    stamp(out, gold, ImageChops.subtract(d_mask, wen), S)
    return out.resize((size, size), Image.LANCZOS)


def _geom_q_masks(S, u, cx=36, cy=27, r=8, w=4.6, octagonal=False):
    """Constructed question-mark curve mask (no dot). Returns mask."""
    import math

    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    if octagonal:
        R = r * 1.045  # octagon vertices
        pts = []
        for ang in (180, 225, 270, 315, 360, 405, 450):
            a = math.radians(ang)
            pts.append((cx + R * math.cos(a), cy + R * math.sin(a)))
        pts.append((cx, cy + r - 1.5))  # overlap into the arc bottom for a seamless join
        pts.append((cx, cy + r + 5.5))  # stem
        P = [(x * u, y * u) for x, y in pts]
        for a_, b_ in zip(P, P[1:]):
            d.line([a_, b_], fill=255, width=round(w * u))
        for i, p in enumerate(P):
            if i == len(P) - 2:
                continue  # no cap at the junction — it merges into the arc
            d.ellipse([p[0] - w * u / 2, p[1] - w * u / 2, p[0] + w * u / 2, p[1] + w * u / 2], fill=255)
    else:
        d.arc([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], start=180, end=450, fill=255, width=round(w * u))
        d.line([cx * u, (cy + r - 1.5) * u, cx * u, (cy + r + 5.5) * u], fill=255, width=round(w * u))
        # round caps: arc start + stem end (junction merges into the arc, no cap there)
        d.ellipse([(cx - r - w / 2) * u, (cy - w / 2) * u, (cx - r + w / 2) * u, (cy + w / 2) * u], fill=255)
        d.ellipse([(cx - w / 2) * u, (cy + r + 5.5 - w / 2) * u, (cx + w / 2) * u, (cy + r + 5.5 + w / 2) * u], fill=255)
    return m


def concept_v1(size):
    """Constructed geometric ? (compass-and-ruler) carved in the solid D."""
    from PIL import ImageChops

    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    carve = _geom_q_masks(S, u)
    dot = Image.new("L", (S, S), 0)
    ImageDraw.Draw(dot).rectangle([33.7 * u, 42.2 * u, 38.3 * u, 46.8 * u], fill=255)
    stamp(out, gold, ImageChops.subtract(_solid_d_mask(S, u), ImageChops.lighter(carve, dot)), S)
    return out.resize((size, size), Image.LANCZOS)


def concept_v2(size):
    """Octagonal chamfered ? carved in the solid D — circuit/tech flavor."""
    from PIL import ImageChops

    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    carve = _geom_q_masks(S, u, octagonal=True)
    dot = Image.new("L", (S, S), 0)
    ImageDraw.Draw(dot).rectangle([33.7 * u, 42.2 * u, 38.3 * u, 46.8 * u], fill=255)
    stamp(out, gold, ImageChops.subtract(_solid_d_mask(S, u), ImageChops.lighter(carve, dot)), S)
    return out.resize((size, size), Image.LANCZOS)


def concept_v3(size):
    """Geometric ? carved, but the dot stays GOLD — a core beneath the question."""
    from PIL import ImageChops

    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    carve = _geom_q_masks(S, u)
    stamp(out, gold, ImageChops.subtract(_solid_d_mask(S, u), carve), S)
    # gold square seal where the ? dot would be
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle([33.4 * u, 42 * u, 38.6 * u, 47.2 * u], radius=1.2 * u, fill=255)
    stamp(out, gold, node, S)
    return out.resize((size, size), Image.LANCZOS)


def concept_w1(size):
    """Concentric echo: ? arc runs parallel to the D bowl; gold square dot."""
    from PIL import ImageChops

    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    d_mask = _solid_d_mask(S, u)
    carve = Image.new("L", (S, S), 0)
    dc = ImageDraw.Draw(carve)
    cx, cy, r, w = 34, 29.5, 12, 4.6
    dc.arc([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], start=185, end=450, fill=255, width=round(w * u))
    import math

    a = math.radians(185)
    dc.ellipse(
        [(cx + r * math.cos(a) - w / 2) * u, (cy + r * math.sin(a) - w / 2) * u,
         (cx + r * math.cos(a) + w / 2) * u, (cy + r * math.sin(a) + w / 2) * u],
        fill=255,
    )
    dc.line([cx * u, (cy + r - 1.5) * u, cx * u, 45 * u], fill=255, width=round(w * u))
    stamp(out, gold, ImageChops.subtract(d_mask, carve), S)
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle([31.6 * u, 47.6 * u, 36.4 * u, 52.4 * u], radius=1.1 * u, fill=255)
    stamp(out, gold, node, S)
    return out.resize((size, size), Image.LANCZOS)


def concept_w2(size):
    """One-stroke line-art D whose base curve sprouts a question hook."""
    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    import math

    # D outline: spine + big bowl arc (endpoints land on the spine)
    stamp(out, gold, polyline_mask(S, u, [(14, 13), (14, 51)], 7.5), S)
    cx, cy, r = 30, 32, 20
    a = math.degrees(math.acos((14 - cx) / r))  # 143.1°
    stamp(out, gold, arc_mask(S, u, cx, cy, r, 7.5, -a, a), S)
    # question hook sprouting from the bowl's bottom curve
    hx, hy, hr, hw = 34, 33.5, 6, 5
    stamp(out, gold, arc_mask(S, u, hx, hy, hr, hw, 195, 450), S)
    b = math.radians(195)
    stamp(out, gold, dot_mask(S, u, hx + hr * math.cos(b), hy + hr * math.sin(b), hw / 2), S)
    stamp(out, gold, polyline_mask(S, u, [(hx, hy + hr - 1.5), (hx, 41)], hw), S)
    # gold square dot beneath the hook
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle([32 * u, 43.6 * u, 36 * u, 47.6 * u], radius=1 * u, fill=255)
    stamp(out, gold, node, S)
    return out.resize((size, size), Image.LANCZOS)


def concept_w3(size):
    """Dialogue-bubble counter inside the solid D; gold dot completes the '?'."""
    from PIL import ImageChops

    out, gold, S, u = new_canvas(size, [(0.0, "#2A66F0"), (1.0, "#18358F")])
    d_mask = _solid_d_mask(S, u)
    carve = Image.new("L", (S, S), 0)
    dc = ImageDraw.Draw(carve)
    cx, cy, r = 35, 29.5, 14
    dc.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], fill=255)
    # bubble tail: thick wedge pointing down-left
    tail = [(28.5, 40), (23.5, 48), (33.5, 43)]
    P = [(x * u, y * u) for x, y in tail]
    for a_, b_ in zip(P, P[1:]):
        dc.line([a_, b_], fill=255, width=round(5 * u))
    for p in P:
        dc.ellipse([p[0] - 2.5 * u, p[1] - 2.5 * u, p[0] + 2.5 * u, p[1] + 2.5 * u], fill=255)
    stamp(out, gold, ImageChops.subtract(d_mask, carve), S)
    node = Image.new("L", (S, S), 0)
    ImageDraw.Draw(node).rounded_rectangle([32.3 * u, 47.4 * u, 36.7 * u, 51.8 * u], radius=1.1 * u, fill=255)
    stamp(out, gold, node, S)
    return out.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    import os

    os.makedirs("docs/brand/concepts", exist_ok=True)
    for name, fn in [
        ("concept-w1-concentric", concept_w1),
        ("concept-w2-one-stroke", concept_w2),
        ("concept-w3-bubble", concept_w3),
    ]:
        fn(512).save(f"docs/brand/concepts/{name}.png")
        print("wrote", name)
