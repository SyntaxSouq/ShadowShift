"""Generate ShadowShift branding assets (logo + sanitized demo GIF).

Every IP in the demo comes from the RFC 5737 documentation ranges
(192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24), so no real Tor exit or
user address ever ends up in the repository.

    python scripts/make_assets.py --version 2.0.1

Requires: rich, cairosvg, Pillow.

Outputs:
  assets/logo.svg
  assets/logo.png
  assets/demo.gif
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path

import cairosvg
from PIL import Image
from rich.console import Console

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
FRAMES = ROOT / ".asset-frames"

WIDTH = 92
PNG_WIDTH = 1400

LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#1e1b4b"/>
      <stop offset="1" stop-color="#0f172a"/>
    </linearGradient>
    <linearGradient id="ring" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#a78bfa"/>
      <stop offset="1" stop-color="#22d3ee"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="112" fill="url(#bg)"/>
  <!-- rotation arcs -->
  <path d="M256 92 A164 164 0 0 1 412 210" fill="none" stroke="url(#ring)" stroke-width="26" stroke-linecap="round"/>
  <path d="M256 420 A164 164 0 0 1 100 302" fill="none" stroke="url(#ring)" stroke-width="26" stroke-linecap="round"/>
  <path d="M398 168 L420 222 L366 214 Z" fill="#22d3ee"/>
  <path d="M114 344 L92 290 L146 298 Z" fill="#a78bfa"/>
  <!-- shadow moon -->
  <circle cx="256" cy="256" r="96" fill="#e2e8f0"/>
  <circle cx="292" cy="230" r="88" fill="#1e1b4b"/>
</svg>
"""

# (log level, message) pairs mirroring shadowshift.sh output
DEMO_LOG = [
    ("info", "Configuring system-wide proxy settings..."),
    ("info", "Detected GNOME-compatible environment (ubuntu:gnome). Configuring via gsettings..."),
    ("success", "Proxy configuration applied (127.0.0.1:9050)"),
    ("info", "Starting rotation every 15 seconds..."),
    ("success", "New Tor IP: 203.0.113.42"),
    ("success", "New Tor IP: 198.51.100.17"),
    ("success", "New Tor IP: 192.0.2.205"),
]
STYLE = {
    "info": ("blue", "[*]"),
    "success": ("green", "[+]"),
    "warn": ("yellow", "[!]"),
    "error": ("red", "[x]"),
}


def _svg_to_png(svg_path: Path, png_path: Path, width: int) -> None:
    text = svg_path.read_text()
    text = text.replace(
        "font-family: Fira Code, monospace;", 'font-family: "DejaVu Sans Mono", monospace;'
    )
    svg_path.write_text(text)
    cairosvg.svg2png(url=str(svg_path), write_to=str(png_path), output_width=width)


def make_logo() -> None:
    svg = ASSETS / "logo.svg"
    svg.write_text(LOGO_SVG)
    cairosvg.svg2png(url=str(svg), write_to=str(ASSETS / "logo.png"), output_width=256)


def _render(stage: int, version: str, png_path: Path) -> None:
    console = Console(record=True, width=WIDTH, highlight=False, file=io.StringIO())
    console.print("[bold]$[/] sudo shadowshift run 15")
    for level, msg in DEMO_LOG[:stage]:
        colour, prefix = STYLE[level]
        console.print(f"[{colour}]{prefix} {msg}[/{colour}]")
    if stage > len(DEMO_LOG):
        console.print()
        console.print("[bold]$[/] tracezero scan --profile tor --persist   [dim]# verify, don't assume[/]")
        console.print("  [cyan]cross-session linkability 0.82[/] — TLS fingerprint unchanged across 3 exits")
    svg = png_path.with_suffix(".svg")
    console.save_svg(str(svg), title=f"ShadowShift v{version} — sanitized demo")
    _svg_to_png(svg, png_path, PNG_WIDTH)


def make_gif(version: str) -> None:
    FRAMES.mkdir(exist_ok=True)
    stages = list(range(1, len(DEMO_LOG) + 2))
    durations = [600, 400, 400, 700, 1100, 1100, 1100, 3200]
    images = []
    for stage in stages:
        png = FRAMES / f"frame{stage:02d}.png"
        _render(stage, version, png)
        images.append(Image.open(png).convert("RGB"))
    max_w = max(im.width for im in images)
    max_h = max(im.height for im in images)
    bg = images[0].getpixel((2, 2))
    padded = []
    for im in images:
        canvas = Image.new("RGB", (max_w, max_h), bg)
        canvas.paste(im, (0, 0))
        padded.append(canvas.quantize(colors=64))
    gif = ASSETS / "demo.gif"
    padded[0].save(
        gif, save_all=True, append_images=padded[1:], duration=durations, loop=0, optimize=True
    )
    print(f"wrote {gif} ({len(padded)} frames, {max_w}x{max_h})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True, help="version label rendered into the demo")
    args = parser.parse_args()
    ASSETS.mkdir(exist_ok=True)
    make_logo()
    make_gif(args.version)
    print("wrote", ASSETS / "logo.svg", ASSETS / "logo.png")
