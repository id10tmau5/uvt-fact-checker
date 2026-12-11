#!/usr/bin/env python3
# ==============================================================================
#  Script Name      : build_brand.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Developer tool. Generates every logo, icon, favicon and
#                     banner in assets/brand/ from one set of shapes and the
#                     colour palette in assets/brand/palette.json. Lettering is
#                     converted to vector outlines, so the files look the same
#                     on every device whatever fonts it has.
#  Requirements     : Python 3.10+, fontTools and Pillow (pip), rsvg-convert
#                     (librsvg), the Inter font (SIL Open Font License 1.1)
#  Associated Files : assets/brand/palette.json (input), assets/brand/*.svg,
#                     *.png, favicon.ico (output), src/uvt/brand/ (copies the
#                     app ships: favicon.svg, widget icon)
# ==============================================================================
"""Generate UVT Fact Checker's logo, icons, favicons and banners.

Run from the repository root:  python3 scripts/build_brand.py
The generated files are committed, so only people changing the artwork need
this script and its tools.
"""

import io
import json
import math
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "brand")
APP_BRAND = os.path.join(ROOT, "src", "uvt", "brand")
FONT_DIRS = ("/usr/share/fonts/opentype/inter", "/usr/share/fonts/truetype/inter",
             os.path.expanduser("~/.local/share/fonts"), "/Library/Fonts", "C:/Windows/Fonts")
RING_TEXT = "FACT \u00b7 CHECKED \u00b7 FACT \u00b7 CHECKED \u00b7 "


# -- inputs ------------------------------------------------------------------------------
def load_palette():
    """Return the brand colours (the 'brand' block of palette.json)."""
    with open(os.path.join(OUT, "palette.json"), encoding="utf-8") as handle:
        return json.load(handle)["brand"]


def find_font(name):
    """Return the path of an Inter font file, or exit with a clear message."""
    for folder in FONT_DIRS:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    sys.exit("Font %s not found. Install Inter (https://rsms.me/inter/) and try again." % name)


def require_tools():
    """Stop early when rsvg-convert, fontTools or Pillow is missing."""
    if not shutil.which("rsvg-convert"):
        sys.exit("rsvg-convert is required (Debian/Ubuntu: apt-get install librsvg2-bin).")
    try:
        import fontTools  # noqa: F401
        import PIL  # noqa: F401
    except ImportError as exc:
        sys.exit("Missing Python package (%s). Install with: pip install fonttools pillow" % exc.name)


# -- lettering as outlines ----------------------------------------------------------------------
class Lettering:
    """Turns text into SVG path data with one font, so no font is needed to view the result."""

    def __init__(self, font_file):
        from fontTools.ttLib import TTFont

        self.font = TTFont(font_file)
        self.glyphs = self.font.getGlyphSet()
        self.cmap = self.font.getBestCmap()
        self.units = self.font["head"].unitsPerEm

    def glyph(self, char):
        """Return (path data in font units with y up, advance width) for one character."""
        from fontTools.pens.svgPathPen import SVGPathPen

        name = self.cmap.get(ord(char))
        if name is None:
            return "", self.units * 0.3
        pen = SVGPathPen(self.glyphs)
        self.glyphs[name].draw(pen)
        return pen.getCommands(), self.glyphs[name].width

    def width(self, text, size):
        """Return the width of a text line at a font size."""
        return sum(self.glyph(c)[1] for c in text) * size / self.units

    def line(self, text, x, baseline, size, fill, spacing=0.0):
        """Return an SVG group drawing one line of text starting at (x, baseline)."""
        scale = size / self.units
        parts, cursor = [], x
        for char in text:
            data, advance = self.glyph(char)
            if data:
                parts.append('<path transform="translate(%.2f %.2f) scale(%.5f %.5f)" d="%s"/>'
                             % (cursor, baseline, scale, -scale, data))
            cursor += advance * scale + spacing
        return '<g fill="%s">%s</g>' % (fill, "".join(parts))

    def ring(self, text, cx, cy, radius, size, fill, start_deg=-90.0):
        """Return an SVG group setting text around a circle, letters upright from the outside."""
        scale = size / self.units
        total = sum(self.glyph(c)[1] for c in text) * scale
        angle_per_unit = 360.0 / total
        parts, along = [], 0.0
        for char in text:
            data, advance = self.glyph(char)
            width = advance * scale
            centre_deg = start_deg + (along + width / 2) * angle_per_unit
            if data:
                rad = math.radians(centre_deg)
                x, y = cx + radius * math.cos(rad), cy + radius * math.sin(rad)
                # Rotate so the letter's baseline is tangent to the circle and its top points outwards.
                parts.append('<path transform="translate(%.2f %.2f) rotate(%.3f) translate(%.2f %.2f) scale(%.5f %.5f)" d="%s"/>'
                             % (x, y, centre_deg + 90, -width / 2, size * 0.36, scale, -scale, data))
            along += width
        return '<g fill="%s">%s</g>' % (fill, "".join(parts))


# -- shapes ----------------------------------------------------------------------------------
def centre_defs(colors, ident="c"):
    """Gradient and mask used by the seal's centre (play button cut by a check)."""
    return ('<linearGradient id="%sg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="%s"/>'
            '<stop offset="1" stop-color="%s"/></linearGradient>'
            '<mask id="%sm"><rect width="512" height="512" fill="#fff"/>'
            '<path d="M210 262 L252 304 L352 192" fill="none" stroke="#000" stroke-width="72" '
            'stroke-linecap="round" stroke-linejoin="round"/></mask>'
            % (ident, colors["indigo_light"], colors["indigo_deep"], ident))


def centre_shapes(colors, ident="c", radius=166):
    """The seal's centre: indigo disc, white play button, teal check."""
    return ('<circle cx="256" cy="256" r="%d" fill="url(#%sg)"/>'
            '<path mask="url(#%sm)" d="M196 168 Q196 146 216 157 L346 236 Q364 256 346 276 L216 355 '
            'Q196 366 196 344 Z" fill="#FFFFFF"/>'
            '<path d="M210 262 L252 304 L352 192" fill="none" stroke="%s" stroke-width="40" '
            'stroke-linecap="round" stroke-linejoin="round"/>'
            % (radius, ident, ident, colors["teal_bright"]))


def seal_svg(colors, lettering, title="UVT Fact Checker"):
    """The full logo: navy ring with FACT · CHECKED lettering around the centre mark."""
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" role="img" aria-label="%s">'
            '<title>%s</title><defs>%s</defs>'
            '<circle cx="256" cy="256" r="240" fill="%s"/>%s'
            '<circle cx="256" cy="256" r="176" fill="none" stroke="%s" stroke-width="5"/>%s</svg>'
            % (title, title, centre_defs(colors), colors["navy"], centre_shapes(colors), colors["teal"],
               lettering.ring(RING_TEXT, 256, 256, 207, 38, "#FFFFFF")))


def mark_svg(colors, title="UVT Fact Checker"):
    """The small-size mark: only the centre, filling the square (favicons, app icons)."""
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="56 56 400 400" role="img" aria-label="%s">'
            '<title>%s</title><defs>%s</defs>%s</svg>'
            % (title, title, centre_defs(colors), centre_shapes(colors, radius=198)))


def banner_svg(colors, lettering, bold, dark=True, width=1280, height=640):
    """Wide banner: logo, name and tagline (README header, GitHub social preview)."""
    bg1, bg2 = (colors["navy"], colors["indigo_deep"]) if dark else ("#FFFFFF", "#EEF2FA")
    ink = "#FFFFFF" if dark else colors["navy"]
    sub = colors["teal_bright"] if dark else colors["teal_text"]
    soft = "#A9B4C6" if dark else "#4A5568"
    # A faint waveform across the background, kept well below text contrast.
    wave = []
    for i in range(64):
        x = 20 + i * 20
        h = 30 + 90 * abs(math.sin(i * 0.45)) * abs(math.cos(i * 0.13))
        wave.append('<rect x="%d" y="%.1f" width="8" height="%.1f" rx="4"/>' % (x, height - 70 - h, h))
    seal = seal_svg(colors, lettering)
    inner = seal[seal.index("<defs>"):seal.rindex("</svg>")].replace('id="c', 'id="s').replace("url(#c", "url(#s")
    # Size each line to the space right of the logo (from x=490 to 64 px before the edge).
    room = width - 490 - 64
    title_size = min(88, room / bold.width("UVT Fact Checker", 1))
    tag_size = min(40, room / lettering.width("Transcribe any video. Check every claim.", 1))
    note_size = min(30, room / lettering.width("On-device Whisper \u00b7 live sources \u00b7 cited verdicts", 1))
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" role="img" aria-label="UVT Fact Checker: '
            'transcribe any video, check every claim"><title>UVT Fact Checker</title>'
            '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="%s"/>'
            '<stop offset="1" stop-color="%s"/></linearGradient></defs>'
            '<rect width="%d" height="%d" fill="url(#bg)"/>'
            '<g fill="%s" opacity="%s">%s</g>'
            '<g transform="translate(96 152) scale(0.66)">%s</g>'
            '%s%s%s</svg>'
            % (width, height, bg1, bg2, width, height, colors["indigo_light"], "0.18" if dark else "0.10", "".join(wave),
               inner,
               bold.line("UVT Fact Checker", 490, 300, title_size, ink),
               lettering.line("Transcribe any video. Check every claim.", 494, 372, tag_size, sub),
               lettering.line("On-device Whisper \u00b7 live sources \u00b7 cited verdicts", 494, 430, note_size, soft)))


# -- output --------------------------------------------------------------------------------
def write(name, text):
    """Write one generated text file into assets/brand/."""
    with open(os.path.join(OUT, name), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def render(svg_name, png_name, width, height=None):
    """Rasterise an SVG from assets/brand/ to a PNG of the given size."""
    subprocess.run(["rsvg-convert", "-w", str(width), "-h", str(height or width),
                    os.path.join(OUT, svg_name), "-o", os.path.join(OUT, png_name)], check=True)


def make_ico():
    """Build favicon.ico (16, 32 and 48 px) from the mark."""
    from PIL import Image

    images = []
    for size in (16, 32, 48):
        data = subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size), os.path.join(OUT, "uvt-mark.svg")],
                              check=True, capture_output=True).stdout
        images.append(Image.open(io.BytesIO(data)).convert("RGBA"))
    images[-1].save(os.path.join(OUT, "favicon.ico"), sizes=[(s, s) for s in (16, 32, 48)], append_images=images[:-1])


def main():
    """Generate everything and copy the files the app itself ships."""
    require_tools()
    os.makedirs(OUT, exist_ok=True)
    colors = load_palette()
    regular = Lettering(find_font("Inter-SemiBold.otf"))
    ring_font = Lettering(find_font("Inter-ExtraBold.otf"))
    bold = Lettering(find_font("Inter-ExtraBold.otf"))
    write("uvt-logo.svg", seal_svg(colors, ring_font))
    write("uvt-mark.svg", mark_svg(colors))
    write("uvt-banner-dark.svg", banner_svg(colors, regular, bold, dark=True))
    write("uvt-banner-light.svg", banner_svg(colors, regular, bold, dark=False))
    for size in (128, 256, 512, 1024):
        render("uvt-logo.svg", "uvt-logo-%d.png" % size, size)
    for size in (16, 32, 48, 64, 96, 128, 180, 192, 256, 512):
        render("uvt-mark.svg", "uvt-mark-%d.png" % size, size)
    render("uvt-banner-dark.svg", "uvt-banner-dark.png", 1280, 640)
    render("uvt-banner-light.svg", "uvt-banner-light.png", 1280, 640)
    render("uvt-banner-dark.svg", "social-preview.png", 1280, 640)
    make_ico()
    os.makedirs(APP_BRAND, exist_ok=True)
    shutil.copy(os.path.join(OUT, "uvt-mark.svg"), os.path.join(APP_BRAND, "favicon.svg"))
    shutil.copy(os.path.join(OUT, "uvt-mark-192.png"), os.path.join(APP_BRAND, "widget-icon.png"))
    shutil.copy(os.path.join(OUT, "favicon.ico"), os.path.join(APP_BRAND, "favicon.ico"))
    print("Brand assets written to %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
