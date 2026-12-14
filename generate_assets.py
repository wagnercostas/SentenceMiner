"""Generate official geometric brand assets for Sentence Miner.

Creates:
  - static/logo.svg (terracotta primary symbol)
  - static/favicon.png (32x32) and static/favicon-128.png (128x128)
  - assets/app.ico (multi-resolution: 16, 32, 48, 64, 128, 256)
  - assets/tray-dark.png (64x64 dark variant for Windows System Tray)
  - extension/icons/icon16.png, icon48.png, icon128.png
"""

from pathlib import Path
from PIL import Image, ImageDraw

BASE_DIR = Path(__file__).resolve().parent

TERRACOTTA = (223, 115, 55, 255)      # #DF7337
DARK_SLATE = (26, 32, 44, 255)        # #1A202C
OFF_WHITE = (245, 243, 238, 255)      # #F5F3EE
WARM_ACCENT = (242, 155, 94, 255)     # #F29B5E
TRANSPARENT = (0, 0, 0, 0)

LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" fill="none">
  <rect x="4" y="4" width="120" height="120" rx="28" fill="#DF7337"/>
  <!-- Row 1: Medium pill aligned left -->
  <rect x="24" y="30" width="54" height="15" rx="7.5" fill="#1A202C"/>
  <!-- Row 2: Short dark pill + highlighted mined word pill (off-white) + short dark dot/pill -->
  <rect x="24" y="56.5" width="18" height="15" rx="7.5" fill="#1A202C"/>
  <rect x="48" y="56.5" width="38" height="15" rx="7.5" fill="#F5F3EE"/>
  <rect x="92" y="56.5" width="14" height="15" rx="7.5" fill="#1A202C"/>
  <!-- Row 3: Long pill aligned left -->
  <rect x="24" y="83" width="76" height="15" rx="7.5" fill="#1A202C"/>
</svg>
"""


def render_brand_icon(size: int, dark_variant: bool = False) -> Image.Image:
    """Render the geometric Sentence Miner symbol with 4x supersampling."""
    scale = 4
    canvas = size * scale
    img = Image.new("RGBA", (canvas, canvas), TRANSPARENT)
    draw = ImageDraw.Draw(img)

    def sc(val: float) -> float:
        return (val / 128.0) * canvas

    bg_color = DARK_SLATE if dark_variant else TERRACOTTA
    pill_color = WARM_ACCENT if dark_variant else DARK_SLATE
    mined_color = OFF_WHITE

    # Outer rounded square (rx ~22%)
    pad = sc(4)
    radius = sc(28)
    draw.rounded_rectangle(
        [(pad, pad), (canvas - pad, canvas - pad)],
        radius=radius,
        fill=bg_color,
        outline=(242, 155, 94, 220) if dark_variant else None,
        width=max(1, int(round(sc(3)))) if dark_variant else 0,
    )

    def draw_pill(x: float, y: float, w: float, h: float, color: tuple[int, int, int, int]) -> None:
        r = sc(h / 2.0)
        draw.rounded_rectangle(
            [(sc(x), sc(y)), (sc(x + w), sc(y + h))],
            radius=r,
            fill=color,
        )

    # Row 1 (top): 1 medium pill aligned left
    draw_pill(24, 30, 54, 15, pill_color)

    # Row 2 (middle): short pill + highlighted mined word pill (off-white) + short dot/pill
    draw_pill(24, 56.5, 18, 15, pill_color)
    draw_pill(48, 56.5, 38, 15, mined_color)
    draw_pill(92, 56.5, 14, 15, pill_color)

    # Row 3 (bottom): 1 long pill aligned left
    draw_pill(24, 83, 76, 15, pill_color)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    static_dir = BASE_DIR / "static"
    assets_dir = BASE_DIR / "assets"
    ext_icons_dir = BASE_DIR / "extension" / "icons"

    static_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)
    ext_icons_dir.mkdir(parents=True, exist_ok=True)

    # 1. static/logo.svg and favicons
    (static_dir / "logo.svg").write_text(LOGO_SVG, encoding="utf-8")
    render_brand_icon(32, dark_variant=False).save(static_dir / "favicon.png", format="PNG")
    render_brand_icon(128, dark_variant=False).save(static_dir / "favicon-128.png", format="PNG")

    # 2. assets/app.ico (multi-resolution) and tray dark icon
    ico_sizes = [16, 32, 48, 64, 128, 256]
    base_256 = render_brand_icon(256, dark_variant=False)
    base_256.save(
        assets_dir / "app.ico",
        format="ICO",
        sizes=[(s, s) for s in ico_sizes],
    )
    render_brand_icon(64, dark_variant=True).save(assets_dir / "tray-dark.png", format="PNG")
    render_brand_icon(64, dark_variant=False).save(assets_dir / "tray-light.png", format="PNG")

    # 3. extension/icons/icon16.png, icon48.png, icon128.png
    for ext_size in (16, 48, 128):
        render_brand_icon(ext_size, dark_variant=False).save(
            ext_icons_dir / f"icon{ext_size}.png",
            format="PNG",
        )

    print("Brand assets generated successfully:")
    for rel in [
        "static/logo.svg",
        "static/favicon.png",
        "static/favicon-128.png",
        "assets/app.ico",
        "assets/tray-dark.png",
        "extension/icons/icon16.png",
        "extension/icons/icon48.png",
        "extension/icons/icon128.png",
    ]:
        p = BASE_DIR / rel
        print(f"  - {rel} ({p.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
