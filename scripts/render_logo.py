"""Rasterize the final 但问智能 logo (solid D silhouette + dialogue-bubble counter).

Design (64x64 grid):
  - navy rounded-square tile, diagonal gradient #2A66F0 -> #18358F
  - solid gold D: disc center (34,32) r24 clipped at x>=12, plus spine rect 12..23 x 10..54 (r5)
  - negative-space dialogue bubble: disc center (35,29.5) r14, tapered tail pointing down-left
Outputs app icons, favicons, monochrome variants and a metallic display render.
"""
from PIL import Image, ImageChops, ImageDraw


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def diagonal_gradient(size, stops):
    import numpy as np

    ps = [p for p, _ in stops]
    cs = np.array([hex_rgb(c) for _, c in stops], dtype=np.float64)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float64)
    t = np.clip((xx + yy) / (2 * size), 0, 1)
    cols = np.stack([np.interp(t, ps, cs[:, k]) for k in range(3)], axis=-1)
    return Image.fromarray(cols.astype("uint8"), "RGB").convert("RGBA")


BLUE_STOPS = [(0.0, "#2A66F0"), (1.0, "#18358F")]
GOLD_STOPS = [(0.0, "#FFD869"), (0.55, "#F2B731"), (1.0, "#D99A0E")]


def d_silhouette_mask(S, u):
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    cx, cy, r = 34, 32, 24
    d.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], fill=255)
    d.rectangle([0, 0, 12 * u, S], fill=0)
    d.rounded_rectangle([12 * u, 8.5 * u, 23 * u, 55.5 * u], radius=5 * u, fill=255)
    return m


def _catmull_rom(points, samples=16):
    pts = [points[0]] + list(points) + [points[-1]]
    out = []
    for i in range(len(pts) - 3):
        p0, p1, p2, p3 = pts[i], pts[i + 1], pts[i + 2], pts[i + 3]
        for j in range(samples):
            t = j / samples
            t2, t3 = t * t, t * t * t
            out.append(
                (
                    0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3),
                    0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3),
                    t if False else (i + t) / (len(pts) - 3),
                )
            )
    out.append((points[-1][0], points[-1][1], 1.0))
    return out


def _cr_xy(points, samples=16):
    return [(x, y) for x, y, _ in _catmull_rom(points, samples)]


def bubble_mask(S, u):
    """Chat bubble: squat ellipse + hooked tail (convex outer edge, concave inner edge)."""
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    cx, cy, rx, ry = 35, 28.8, 15, 12.8
    d.ellipse([(cx - rx) * u, (cy - ry) * u, (cx + rx) * u, (cy + ry) * u], fill=255)
    # outer edge sweeps down-left to the tip; inner edge curves back up into the body
    outer = _cr_xy([(28.5, 38.6), (25.2, 41.8), (22.8, 45.2), (21.8, 48.4)])
    inner = _cr_xy([(21.8, 48.4), (25.6, 45.4), (29.6, 43), (33.6, 41.2)])
    d.polygon([(x * u, y * u) for x, y in outer + inner], fill=255)
    return m


def dots_mask(S, u):
    """Three typing dots (…) centered in the bubble."""
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    for x in (29, 35, 41):
        d.ellipse([(x - 2.2) * u, (28.8 - 2.2) * u, (x + 2.2) * u, (28.8 + 2.2) * u], fill=255)
    return m


def render_variant(size, tile=("grad", BLUE_STOPS), mark=("grad", GOLD_STOPS), dots=False):
    """Generic renderer. tile: ('grad', stops) | ('white',) | None. mark: ('grad', stops) | ('solid', hex)."""
    S = size * 4
    u = S / 64.0
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if tile:
        if tile[0] == "grad":
            bg = diagonal_gradient(S, tile[1])
            mask = Image.new("L", (S, S), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, S, S], radius=14 * u, fill=255)
            out.paste(bg, (0, 0), mask)
        elif tile[0] == "white":
            tile_img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            ImageDraw.Draw(tile_img).rounded_rectangle(
                [0, 0, S - 1, S - 1], radius=14 * u, fill=(255, 255, 255, 255),
                outline=(235, 228, 222, 255), width=max(1, round(0.35 * u)),
            )
            out.alpha_composite(tile_img)
    d_mask = ImageChops.subtract(d_silhouette_mask(S, u), bubble_mask(S, u))
    if dots:
        d_mask = ImageChops.lighter(d_mask, dots_mask(S, u))
    fill = (
        diagonal_gradient(S, mark[1])
        if mark[0] == "grad"
        else Image.new("RGBA", (S, S), (*hex_rgb(mark[1]), 255))
    )
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(fill, (0, 0), d_mask)
    out.alpha_composite(layer)
    return out.resize((size, size), Image.LANCZOS)


def render_icon(size, mono=None, tile=True, dots=False):
    """mono=None -> gold on navy tile; mono='#111'/'#fff' -> flat mark, no tile."""
    S = size * 4
    u = S / 64.0
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if mono is None and tile:
        bg = diagonal_gradient(S, BLUE_STOPS)
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, S, S], radius=14 * u, fill=255)
        out.paste(bg, (0, 0), mask)
    fill = (
        Image.new("RGBA", (S, S), (*hex_rgb(mono), 255))
        if mono
        else diagonal_gradient(S, GOLD_STOPS)
    )
    # punch the bubble out of the D, then add the typing dots back in
    d_mask = ImageChops.subtract(d_silhouette_mask(S, u), bubble_mask(S, u))
    if dots:
        d_mask = ImageChops.lighter(d_mask, dots_mask(S, u))
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(fill, (0, 0), d_mask)
    out.alpha_composite(layer)
    return out.resize((size, size), Image.LANCZOS)


def render_metal(size, dots=False, metal_stops=("#FFEDB0", "#F7C948", "#E8A61C", "#B97A08")):
    """Display version: metallic mark + radial navy vignette (presentations, print)."""
    import numpy as np

    S = size * 4
    u = S / 64.0
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float64)
    t = np.clip(np.sqrt(((xx / S - 0.5)) ** 2 + ((yy / S - 0.40) * 1.15) ** 2) / 0.72, 0, 1)
    c0, c1 = np.array(hex_rgb("#24479E")), np.array(hex_rgb("#0E1A47"))
    bg = Image.fromarray((c0[None, None, :] * (1 - t[..., None]) + c1[None, None, :] * t[..., None]).astype("uint8"), "RGB").convert("RGBA")
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S, S], radius=14 * u, fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(bg, (0, 0), mask)

    d_mask = ImageChops.subtract(d_silhouette_mask(S, u), bubble_mask(S, u))
    if dots:
        d_mask = ImageChops.lighter(d_mask, dots_mask(S, u))
    # metallic vertical gradient + chiseled edges
    tcol = np.linspace(0, 1, S)
    ps = [0.0, 0.30, 0.62, 1.0]
    cs = np.array([hex_rgb(c) for c in metal_stops], dtype=np.float64)
    cols = np.stack([np.interp(tcol, ps, cs[:, k]) for k in range(3)], axis=-1)
    gold = Image.fromarray(np.repeat(cols[:, None, :], S, axis=1).astype("uint8"), "RGB").convert("RGBA")
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(gold, (0, 0), d_mask)
    out.alpha_composite(layer)
    e = max(1, round(0.7 * u))
    top = ImageChops.subtract(d_mask, d_mask.transform((S, S), Image.AFFINE, (1, 0, 0, 0, 1, -e)))
    bot = ImageChops.subtract(d_mask, d_mask.transform((S, S), Image.AFFINE, (1, 0, 0, 0, 1, e)))
    hi = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hi.paste(Image.new("RGBA", (S, S), (255, 246, 200, 255)), (0, 0), top)
    out.alpha_composite(hi)
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sh.paste(Image.new("RGBA", (S, S), (120, 74, 4, 255)), (0, 0), bot)
    out.alpha_composite(sh)

    return out.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    jobs = {
        "web/public/logo.png": 512,
        "web/public/apple-touch-icon.png": 180,
        "web/public/favicon-32x32.png": 32,
        "web/public/favicon-16x16.png": 16,
        "assets/figs/logo/logo.png": 512,
    }
    for path, size in jobs.items():
        render_icon(size).save(path)
        print("wrote", path, size)

    render_icon(48).save("web/app/favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    print("wrote web/app/favicon.ico")

    render_icon(512, mono="#111111", tile=False).save("assets/figs/logo/logo_black.png")
    render_icon(512, mono="#FFFFFF", tile=False).save("assets/figs/logo/logo_white.png")
    print("wrote mono variants")

    render_metal(1024).save("docs/brand/logo-metal.png")
    print("wrote docs/brand/logo-metal.png")
