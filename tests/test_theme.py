"""Issue #256 (R1-3): the GTK-free theme model, validator and CSS generator.

Headless and scanner-free: no GTK import, no display needed.

Issue: https://github.com/NRC2021/densilume/issues/256

Run from the repo root:

    python3 -m unittest tests.test_theme -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import theme  # noqa: E402


def film_gate_data():
    """The proposed Film Gate tokens from the #253 look board."""
    return {
        "format": theme.THEME_FORMAT,
        "id": "film-gate",
        "name": "Film Gate",
        "version": "1.0.0",
        "author": "Lumenosity",
        "description": "Signature retro-scanner look.",
        "licence": "GPL-3.0-or-later",
        "scheme": "dark",
        "supports_high_contrast": False,
        "layout": {
            "switcher": "header-tabs",
            "tool_side": "right",
            "tool_style": "accordion",
            "filmstrip": "bottom",
            "density": "regular",
        },
        "css": "",
        "tokens": {
            "surfaces": {
                "background": "#1E1B18",
                "surface": "#2A2622",
                "surface-raised": "#35302A",
                "bevel-light": "#4A4239",
                "bevel-dark": "#15120F",
                "control-border": "#8A7F70",
            },
            "text": {
                "text": "#F2E9DC",
                "muted": "#B8AC9C",
                "link": "#8CC8FF",
                "link-visited": "#C79BFF",
            },
            "accent": {"accent": "#E0A458", "focus": "#7FD1E8"},
            "status": {
                "ok": "#6FCF97",
                "warn": "#F2C94C",
                "error": "#F07171",
                "idle": "#B8AC9C",
                "led-style": "glow",
            },
            "canvas": {"surround": "#3C3C3C"},
            "plot": {"red": "#E05A5A", "green": "#5AD07A", "blue": "#5A8FE0"},
            "shape": {
                "radius": 8,
                "border-width": 1.2,
                "bevel": True,
                "gloss": 0.25,
                "elevation": 1,
                "texture-chrome": "none",
            },
            "motion": {"fast": 120, "normal": 200, "easing": "ease-out", "led-pulse": 1.2},
            "fonts": {
                "ui": "system-ui",
                "heading": "system-ui",
                "readout": "monospace",
                "scale": 1.0,
                "heading-weight": 700,
            },
        },
    }


class ThemeModelTests(unittest.TestCase):
    def test_native_theme_validates_with_zero_warnings(self):
        native = theme.native_theme()
        self.assertEqual(native.id, "native")
        self.assertEqual(native.scheme, "follow-system")
        self.assertEqual(native.warnings, ())
        self.assertTrue(native.supports_high_contrast)

    def test_native_adds_no_css(self):
        self.assertEqual(theme.generate_css(theme.native_theme()), "")

    def test_film_gate_proposed_tokens_validate(self):
        film_gate = theme.validate_theme(film_gate_data())
        self.assertEqual(film_gate.warnings, ())
        self.assertEqual(film_gate.tokens["text"]["text"], "#f2e9dc")
        self.assertEqual(film_gate.tokens["status"]["led-style"], "glow")
        self.assertEqual(film_gate.layout, theme.DEFAULT_LAYOUT)

    def test_look_board_contrast_values(self):
        self.assertAlmostEqual(theme.contrast_ratio("#F2E9DC", "#1E1B18"), 14.25, places=2)
        self.assertAlmostEqual(theme.contrast_ratio("#F2E9DC", "#2A2622"), 12.49, places=2)
        self.assertAlmostEqual(theme.contrast_ratio("#7FD1E8", "#2A2622"), 8.71, places=2)
        self.assertAlmostEqual(theme.contrast_ratio("#F07171", "#2A2622"), 5.22, places=2)
        self.assertAlmostEqual(theme.contrast_ratio("#8A7F70", "#2A2622"), 3.82, places=2)

    def test_to_dict_round_trips(self):
        film_gate = theme.validate_theme(film_gate_data())
        again = theme.validate_theme(film_gate.to_dict())
        self.assertEqual(again.tokens, film_gate.tokens)
        self.assertEqual(again.layout, film_gate.layout)

    def test_short_hex_is_normalised(self):
        data = film_gate_data()
        data["tokens"]["accent"]["accent"] = "#FA0"
        film_gate = theme.validate_theme(data)
        self.assertEqual(film_gate.tokens["accent"]["accent"], "#ffaa00")

    def test_layout_omitted_options_use_defaults(self):
        data = film_gate_data()
        data["layout"] = {"switcher": "sidebar"}
        film_gate = theme.validate_theme(data)
        self.assertEqual(film_gate.layout["switcher"], "sidebar")
        self.assertEqual(film_gate.layout["tool_side"], "right")

    def test_missing_required_field_is_refused(self):
        data = film_gate_data()
        del data["licence"]
        with self.assertRaises(ValueError) as ctx:
            theme.validate_theme(data)
        self.assertIn("licence", str(ctx.exception))

    def test_wrong_format_is_refused(self):
        data = film_gate_data()
        data["format"] = "lumenosity.theme/2"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_old_name_format_is_refused(self):
        # ADR-0013: theme files carry the new name from the start. No theme
        # file was ever written under the old name, so none is read.
        data = film_gate_data()
        data["format"] = "densilume.theme/1"
        with self.assertRaises(ValueError) as ctx:
            theme.validate_theme(data)
        self.assertIn("lumenosity.theme/1", str(ctx.exception))

    def test_bad_id_is_refused(self):
        for bad in ("A", "UPPER", "has space", "x"):
            data = film_gate_data()
            data["id"] = bad
            with self.assertRaises(ValueError):
                theme.validate_theme(data)

    def test_bad_scheme_is_refused(self):
        data = film_gate_data()
        data["scheme"] = "sepia"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_bad_hex_is_refused(self):
        data = film_gate_data()
        data["tokens"]["text"]["text"] = "cream"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_unknown_token_group_is_refused(self):
        data = film_gate_data()
        data["tokens"]["extra"] = {}
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_missing_token_is_refused(self):
        data = film_gate_data()
        del data["tokens"]["plot"]["blue"]
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_bad_led_style_is_refused(self):
        data = film_gate_data()
        data["tokens"]["status"]["led-style"] = "blink"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_bad_layout_value_is_refused(self):
        data = film_gate_data()
        data["layout"]["density"] = "cozy"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_unknown_layout_option_is_refused(self):
        data = film_gate_data()
        data["layout"]["sidebar_width"] = 200
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_font_file_is_refused(self):
        data = film_gate_data()
        data["tokens"]["fonts"]["heading"] = "MyFont.ttf"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_bad_font_weight_is_refused(self):
        data = film_gate_data()
        data["tokens"]["fonts"]["heading-weight"] = 650
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_gloss_out_of_range_is_refused(self):
        data = film_gate_data()
        data["tokens"]["shape"]["gloss"] = 1.5
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_missing_shape_token_is_refused(self):
        data = film_gate_data()
        del data["tokens"]["shape"]["bevel"]
        with self.assertRaises(ValueError):
            theme.validate_theme(data)


class ThemeContrastRuleTests(unittest.TestCase):
    def test_low_text_contrast_is_refused(self):
        data = film_gate_data()
        data["tokens"]["text"]["text"] = "#333333"
        with self.assertRaises(ValueError) as ctx:
            theme.validate_theme(data)
        self.assertIn("contrast too low", str(ctx.exception))

    def test_low_focus_contrast_is_refused(self):
        data = film_gate_data()
        data["tokens"]["accent"]["focus"] = "#2E2A26"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_low_border_contrast_is_refused(self):
        data = film_gate_data()
        data["tokens"]["surfaces"]["control-border"] = "#3A3530"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_low_status_contrast_is_refused(self):
        data = film_gate_data()
        data["tokens"]["status"]["error"] = "#7A3B3B"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)

    def test_non_neutral_canvas_surround_is_refused(self):
        data = film_gate_data()
        data["tokens"]["canvas"]["surround"] = "#3C3C48"
        with self.assertRaises(ValueError) as ctx:
            theme.validate_theme(data)
        self.assertIn("neutral grey", str(ctx.exception))

    def test_plot_hue_rule_is_refused(self):
        data = film_gate_data()
        data["tokens"]["plot"]["red"] = "#00FF00"
        with self.assertRaises(ValueError) as ctx:
            theme.validate_theme(data)
        self.assertIn("plot", str(ctx.exception))

    def test_low_plot_contrast_is_refused(self):
        data = film_gate_data()
        data["tokens"]["plot"]["blue"] = "#3F4750"
        with self.assertRaises(ValueError):
            theme.validate_theme(data)


class ThemeCssTests(unittest.TestCase):
    def test_generated_css_maps_libadwaita_variables(self):
        css = theme.generate_css(theme.validate_theme(film_gate_data()))
        self.assertIn("@define-color window_bg_color #1e1b18;", css)
        self.assertIn("@define-color window_fg_color #f2e9dc;", css)
        self.assertIn("@define-color accent_bg_color #e0a458;", css)
        self.assertIn("@define-color ds_accent_focus #7fd1e8;", css)
        self.assertIn("@define-color ds_canvas_surround #3c3c3c;", css)

    def test_custom_css_is_included(self):
        data = film_gate_data()
        data["css"] = ".ds-header { background-color: @ds_surfaces_surface; }"
        film_gate = theme.validate_theme(data)
        css = theme.generate_css(film_gate)
        self.assertIn(".ds-header { background-color: @ds_surfaces_surface; }", css)

    def test_allowed_value_functions_pass(self):
        css = ".ds-header { background-color: alpha(@ds_surfaces_surface, 0.9); }"
        self.assertEqual(theme.validate_css(css), css)

    def test_refused_css_patterns(self):
        cases = [
            "@import url('x.css');",
            "@font-face { font-family: X; }",
            ".a { color: #fff !important; }",
            ".a { background-image: url(https://example.com/x.png); }",
            ".a { background-image: url(../secret.png); }",
            ".a { background-image: url(assets/../secret.png); }",
            ".a { background-image: url(assets/logo.svg); }",
            ".a { opacity: 0; }",
            ".a { font-size: 1px; }",
            ".a { transform: scale(0); }",
            ".a { -gtk-icon-size: 0; }",
            "@media screen { .a { color: @ds_text_text; } }",
            "@define-color x #fff;",
            ".a { color: #fff; }",
            ".a { background-color: rgb(1, 2, 3); }",
            ".a { color: red; }",
            ".a { color: hsl(0, 0%, 0%); }",
            ".a { background-image: linear-gradient(#fff, #000); }",
        ]
        for css in cases:
            with self.subTest(css=css):
                with self.assertRaises(ValueError):
                    theme.validate_css(css)

    def test_allowed_css_is_accepted(self):
        css = (
            ".ds-banner { color: @ds_text_text; background-color: @ds_surfaces_surface; "
            "border-radius: 8px; border-color: @ds_surfaces_control_border; }\n"
            ".ds-logo { background-image: url(assets/logo.png); }"
        )
        self.assertEqual(theme.validate_css(css), css.strip())


class TokensTests(unittest.TestCase):
    def test_tokens_read_colours_and_values(self):
        tokens = theme.Tokens(theme.validate_theme(film_gate_data()))
        self.assertEqual(tokens.color("accent", "accent"), "#e0a458")
        self.assertEqual(tokens.value("status", "led-style"), "glow")
        self.assertEqual(tokens.rgb("canvas", "surround"), (0x3C / 255.0, 0x3C / 255.0, 0x3C / 255.0))

    def test_unknown_token_raises(self):
        tokens = theme.Tokens(theme.validate_theme(film_gate_data()))
        with self.assertRaises(ValueError):
            tokens.color("accents", "accent")
        with self.assertRaises(ValueError):
            tokens.color("accent", "background")

    def test_tokens_view_is_plain_no_signal(self):
        tokens = theme.Tokens(theme.native_theme())
        self.assertFalse(hasattr(tokens, "connect"))
        self.assertFalse(hasattr(tokens, "set_theme"))


if __name__ == "__main__":
    unittest.main()
