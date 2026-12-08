"""Generate the 2x2 complete logo variant sets (shape x color) into docs/brand/variants/.

Sets: gold-bubble, gold-dots, orange-bubble, orange-dots.
Each set: logo.svg, logo.png (512), apple-touch-icon (180), favicon-32/16, favicon.ico,
logo_black.png, logo_white.png, logo-metal.png.
"""
import os

import render_logo
from render_logo import GOLD_STOPS, render_icon, render_metal

ORANGE_STOPS = [(0.0, "#FFA654"), (0.55, "#F26A1B"), (1.0, "#D95208")]
ORANGE_TILE = [(0.0, "#FF8A3D"), (1.0, "#F25C05")]
GOLD_METAL = ("#FFEDB0", "#F7C948", "#E8A61C", "#B97A08")
ORANGE_METAL = ("#FFD9A8", "#FF9636", "#E56A10", "#B84800")


def svg_text(tile, mark, dots):
    """tile: ('grad', stops) | ('white',). mark: ('grad', stops) | ('solid', hex)."""

    def grad_def(gid, stops):
        lines = "".join(
            f'      <stop offset="{p * 100:.0f}%" stop-color="{c}"/>\n' for p, c in stops
        )
        return f'    <linearGradient id="{gid}" x1="0%" y1="0%" x2="100%" y2="100%">\n{lines}    </linearGradient>'

    defs = []
    if tile[0] == "grad":
        defs.append(grad_def("dw-tile", tile[1]))
        tile_fill = "url(#dw-tile)"
        tile_extra = ""
        bubble_fill = "url(#dw-tile)"
    else:
        tile_fill = "#FFFFFF"
        tile_extra = ' stroke="#EBE4DE" stroke-width="0.35"'
        bubble_fill = "#FFFFFF"
    if mark[0] == "grad":
        defs.append(grad_def("dw-mark", mark[1]))
        mark_fill = "url(#dw-mark)"
    else:
        mark_fill = mark[1]
    dots_svg = (
        '    <circle cx="29" cy="28.8" r="2.2"/>\n'
        '    <circle cx="35" cy="28.8" r="2.2"/>\n'
        '    <circle cx="41" cy="28.8" r="2.2"/>\n'
        if dots
        else ""
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <defs>
{chr(10).join(defs)}
    <clipPath id="dw-disc-clip">
      <rect x="12" y="0" width="52" height="64"/>
    </clipPath>
  </defs>
  <rect width="64" height="64" rx="14" fill="{tile_fill}"{tile_extra}/>
  <!-- 实心 D 剪影：圆弧碗 + 左侧竖笔 -->
  <g fill="{mark_fill}">
    <circle cx="34" cy="32" r="24" clip-path="url(#dw-disc-clip)"/>
    <rect x="12" y="8.5" width="11" height="47" rx="5"/>
{dots_svg}  </g>
  <!-- 负空间对话气泡（问）：椭圆泡体 + 钩形尾巴 -->
  <g fill="{bubble_fill}">
    <ellipse cx="35" cy="28.8" rx="15" ry="12.8"/>
    <path d="M 28.5 38.6 C 25.2 41.8 22.8 45.2 21.8 48.4 C 25.6 45.4 29.6 43 33.6 41.2 Z"/>
  </g>
</svg>
"""


VARIANTS = {
    "gold-bubble": dict(tile=("grad", render_logo.BLUE_STOPS), mark=("grad", GOLD_STOPS), dots=False, metal=GOLD_METAL),
    "gold-dots": dict(tile=("grad", render_logo.BLUE_STOPS), mark=("grad", GOLD_STOPS), dots=True, metal=GOLD_METAL),
    "orange-bubble": dict(tile=("grad", render_logo.BLUE_STOPS), mark=("grad", ORANGE_STOPS), dots=False, metal=ORANGE_METAL),
    "orange-dots": dict(tile=("grad", render_logo.BLUE_STOPS), mark=("grad", ORANGE_STOPS), dots=True, metal=ORANGE_METAL),
    "orangetile-bubble": dict(tile=("grad", ORANGE_TILE), mark=("solid", "#FFFFFF"), dots=False, metal=None),
    "orangetile-dots": dict(tile=("grad", ORANGE_TILE), mark=("solid", "#FFFFFF"), dots=True, metal=None),
    "whitetile-bubble": dict(tile=("white",), mark=("grad", ORANGE_STOPS), dots=False, metal=None),
    "whitetile-dots": dict(tile=("white",), mark=("grad", ORANGE_STOPS), dots=True, metal=None),
}


def generate_set(outdir, tile, mark, dots, metal):
    os.makedirs(outdir, exist_ok=True)
    for name, size in [("logo.png", 512), ("apple-touch-icon.png", 180), ("favicon-32x32.png", 32), ("favicon-16x16.png", 16)]:
        render_logo.render_variant(size, tile=tile, mark=mark, dots=dots).save(os.path.join(outdir, name))
    render_logo.render_variant(48, tile=tile, mark=mark, dots=dots).save(
        os.path.join(outdir, "favicon.ico"), sizes=[(16, 16), (32, 32), (48, 48)]
    )
    render_logo.render_variant(512, tile=None, mark=("solid", "#111111"), dots=dots).save(os.path.join(outdir, "logo_black.png"))
    render_logo.render_variant(512, tile=None, mark=("solid", "#FFFFFF"), dots=dots).save(os.path.join(outdir, "logo_white.png"))
    if metal:
        render_metal(1024, dots=dots, metal_stops=metal).save(os.path.join(outdir, "logo-metal.png"))
    with open(os.path.join(outdir, "logo.svg"), "w", encoding="utf-8") as f:
        f.write(svg_text(tile, mark, dots))
    print("set done:", outdir)


if __name__ == "__main__":
    base = "../docs/brand/variants"
    for name, cfg in VARIANTS.items():
        generate_set(os.path.join(base, name), **cfg)

    # contact sheet: 4 columns x 2 rows for all eight sets
    from PIL import Image

    sheet = Image.new("RGB", (2160, 1120), (245, 246, 250))
    positions = [(24 + col * 536, 24 + row * 560) for row in range(2) for col in range(4)]
    for (name, cfg), pos in zip(VARIANTS.items(), positions):
        img = Image.open(os.path.join(base, name, "logo.png")).convert("RGB")
        sheet.paste(img.resize((512, 512)), pos)
    sheet.save("../docs/brand/variants/contact-sheet.png")
    print("wrote contact sheet")
