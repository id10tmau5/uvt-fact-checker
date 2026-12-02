#!/usr/bin/env python3
# ==============================================================================
#  Script Name      : test_brand.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Guards the colour palette and brand assets: every text
#                     colour meets WCAG 2.2 AA contrast (4.5:1) on every
#                     background, focus and borders meet 3:1, the web page uses
#                     exactly the colours in palette.json, verdict badges are
#                     readable, and the files the app ships exist.
#  Requirements     : Python 3.10+ (standard library only)
#  Associated Files : assets/brand/palette.json, src/uvt/webui.html,
#                     src/uvt/brand/ (favicon.svg, favicon.ico, widget-icon.png)
# ==============================================================================
"""Palette contrast and brand asset checks."""

import json
import os
import re
import unittest

import helpers  # noqa: F401  (puts src/ on the import path)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PALETTE = json.load(open(os.path.join(ROOT, "assets", "brand", "palette.json"), encoding="utf-8"))
PAGE = open(os.path.join(ROOT, "src", "uvt", "webui.html"), encoding="utf-8").read()
CSS_NAMES = {"accentink": "accent-ink", "ok_soft": "ok-soft", "warn_soft": "warn-soft", "bad_soft": "bad-soft", "info_soft": "info-soft"}


def luminance(hex_color):
    """Relative luminance as defined by WCAG."""
    value = hex_color.lstrip("#")
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a, b):
    """WCAG contrast ratio between two colours."""
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class PaletteTests(unittest.TestCase):
    def test_text_colours_meet_aa_on_every_background(self):
        for theme in ("light", "dark"):
            p = PALETTE[theme]
            for fg in ("ink", "muted", "faint", "accent", "ok", "warn", "bad", "info"):
                for bg in ("bg", "panel", "panel2"):
                    self.assertGreaterEqual(contrast(p[fg], p[bg]), 4.5, "%s %s on %s" % (theme, fg, bg))
            self.assertGreaterEqual(contrast(p["accentink"], p["accent"]), 4.5, theme + " button text")
            for kind in ("ok", "warn", "bad", "info"):
                self.assertGreaterEqual(contrast(p[kind], p[kind + "_soft"]), 4.5, "%s %s chip" % (theme, kind))

    def test_focus_ring_and_controls_meet_3_to_1(self):
        for theme in ("light", "dark"):
            p = PALETTE[theme]
            for bg in ("bg", "panel", "panel2"):
                self.assertGreaterEqual(contrast(p["focus"], p[bg]), 3, "%s focus on %s" % (theme, bg))
            self.assertGreaterEqual(contrast(p["grey"], p["panel"]), 3, theme + " grey")

    def test_verdict_badges_are_readable_white_text(self):
        for verdict, color in PALETTE["verdicts"].items():
            self.assertGreaterEqual(contrast("#FFFFFF", color), 4.5, verdict)
            css = re.search(r"\.v-%s[,{][^}]*?--v:(#[0-9A-Fa-f]{6})" % re.escape(verdict), PAGE)
            if css:
                self.assertEqual(css.group(1).upper(), color.upper(), verdict)

    def test_page_uses_exactly_the_palette(self):
        light = re.search(r":root\[data-theme=light\]\{color-scheme:light;([^}]*)\}", PAGE).group(1)
        dark = re.search(r":root\[data-theme=dark\]\{color-scheme:dark;([^}]*)\}", PAGE).group(1)
        for theme, block in (("light", light), ("dark", dark)):
            for key, value in PALETTE[theme].items():
                name = CSS_NAMES.get(key, key)
                self.assertIn("--%s:%s" % (name, value), block, "%s --%s" % (theme, name))


class AssetTests(unittest.TestCase):
    def test_app_ships_its_icons(self):
        for name in ("favicon.svg", "favicon.ico", "widget-icon.png"):
            path = os.path.join(ROOT, "src", "uvt", "brand", name)
            self.assertTrue(os.path.getsize(path) > 100, name)
        svg = open(os.path.join(ROOT, "src", "uvt", "brand", "favicon.svg"), encoding="utf-8").read()
        self.assertNotIn("<text", svg)                                # lettering is outlines, no font needed
        self.assertNotIn("<script", svg)

    def test_repository_assets_exist(self):
        for name in ("uvt-logo.svg", "uvt-mark.svg", "uvt-logo-512.png", "uvt-mark-192.png", "favicon.ico",
                     "uvt-banner-dark.png", "uvt-banner-light.png", "social-preview.png"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "assets", "brand", name)), name)

    def test_page_embeds_the_logo(self):
        from uvt import standby

        page = standby.page_bytes()
        self.assertNotIn(b"__UVT_LOGO__", page)
        self.assertIn(b"data:image/svg+xml;base64,", page)
        self.assertTrue(standby.favicon_bytes().startswith(b"\x00\x00\x01\x00"))   # ICO header


if __name__ == "__main__":
    unittest.main()
