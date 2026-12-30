"""GTK-free theme model, validator and CSS generator (issue #256, R1-3).

This module holds the part of the theme engine that runs without GTK:
the ``lumenosity.theme/1`` data model, the token vocabulary, the validator
(which raises ``ValueError`` with the reason), and the generator that maps
a theme's tokens onto libadwaita's colour variables.

The theme manager (one style provider, live swapping, fallback, safe-mode)
and the widget integration land in the GUI layer once the Gate G work has
merged; nothing here imports GTK.

Decisions: ADR-0012 (``docs/decisions/ADR-0012-gui-redesign.md``), issue
#256. Token values for the signature look come from the #253 look board.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

#: The format marker stored in every ``theme.json``.
THEME_FORMAT = "lumenosity.theme/1"

#: Colour schemes a theme may declare.
SCHEMES = ("light", "dark", "follow-system")

#: The five layout options a theme may set, and their allowed values.
LAYOUT_OPTIONS = {
    "switcher": ("header-tabs", "sidebar"),
    "tool_side": ("right", "left"),
    "tool_style": ("accordion", "tabs"),
    "filmstrip": ("bottom", "side", "hidden"),
    "density": ("regular", "compact", "comfortable"),
}

#: Layout used when a theme leaves an option out.
DEFAULT_LAYOUT = {
    "switcher": "header-tabs",
    "tool_side": "right",
    "tool_style": "accordion",
    "filmstrip": "bottom",
    "density": "regular",
}

#: Colour tokens that must be present, grouped as in ADR-0012.
COLOR_TOKENS = {
    "surfaces": (
        "background", "surface", "surface-raised",
        "bevel-light", "bevel-dark", "control-border",
    ),
    "text": ("text", "muted", "link", "link-visited"),
    "accent": ("accent", "focus"),
    "status": ("ok", "warn", "error", "idle"),
    "canvas": ("surround",),
    "plot": ("red", "green", "blue"),
}

#: Non-colour token groups and their required keys.
SHAPE_TOKENS = ("radius", "border-width", "bevel", "gloss", "elevation", "texture-chrome")
MOTION_TOKENS = ("fast", "normal", "easing", "led-pulse")
FONT_TOKENS = ("ui", "heading", "readout", "scale", "heading-weight")
STATUS_LED_STYLES = ("flat", "glow")
MOTION_EASINGS = ("ease", "ease-in", "ease-out", "ease-in-out", "linear")

THEME_REQUIRED_FIELDS = (
    "format", "id", "name", "version", "author", "description", "licence",
    "scheme", "tokens", "layout", "supports_high_contrast",
)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_URL_RE = re.compile(r"url\(\s*([^)]*)\s*\)", re.IGNORECASE)

#: CSS declarations a user theme's theme.css may use. Deliberately excludes
#: opacity, font-size, transform, min/max sizes and icon sizes so a theme
#: cannot hide a control or change hit targets.
ALLOWED_CSS_PROPERTIES = frozenset({
    "color",
    "background-color",
    "background-image",
    "border-color",
    "border-radius",
    "border-width",
    "border-style",
    "box-shadow",
    "text-shadow",
    "font-family",
    "font-weight",
    "letter-spacing",
    "padding",
    "padding-top",
    "padding-right",
    "padding-bottom",
    "padding-left",
    "margin",
    "margin-top",
    "margin-right",
    "margin-bottom",
    "margin-left",
    "outline-color",
    "outline-width",
    "outline-style",
    "text-decoration",
    "text-decoration-color",
})

#: CSS colour keywords refused as literal colours in theme.css.
CSS_NAMED_COLOURS = (
    "aliceblue", "antiquewhite", "aqua", "aquamarine", "azure", "beige", "bisque",
    "black", "blanchedalmond", "blue", "blueviolet", "brown", "burlywood",
    "cadetblue", "chartreuse", "chocolate", "coral", "cornflowerblue", "cornsilk",
    "crimson", "cyan", "darkblue", "darkcyan", "darkgoldenrod", "darkgray",
    "darkgreen", "darkgrey", "darkkhaki", "darkmagenta", "darkolivegreen",
    "darkorange", "darkorchid", "darkred", "darksalmon", "darkseagreen",
    "darkslateblue", "darkslategray", "darkslategrey", "darkturquoise",
    "darkviolet", "deeppink", "deepskyblue", "dimgray", "dimgrey", "dodgerblue",
    "firebrick", "floralwhite", "forestgreen", "fuchsia", "gainsboro",
    "ghostwhite", "gold", "goldenrod", "gray", "green", "greenyellow", "grey",
    "honeydew", "hotpink", "indianred", "indigo", "ivory", "khaki", "lavender",
    "lavenderblush", "lawngreen", "lemonchiffon", "lightblue", "lightcoral",
    "lightcyan", "lightgoldenrodyellow", "lightgray", "lightgreen", "lightgrey",
    "lightpink", "lightsalmon", "lightseagreen", "lightskyblue", "lightslategray",
    "lightslategrey", "lightsteelblue", "lightyellow", "lime", "limegreen",
    "linen", "magenta", "maroon", "mediumaquamarine", "mediumblue",
    "mediumorchid", "mediumpurple", "mediumseagreen", "mediumslateblue",
    "mediumspringgreen", "mediumturquoise", "mediumvioletred", "midnightblue",
    "mintcream", "mistyrose", "moccasin", "navajowhite", "navy", "oldlace",
    "olive", "olivedrab", "orange", "orangered", "orchid", "palegoldenrod",
    "palegreen", "paleturquoise", "palevioletred", "papayawhip", "peachpuff",
    "peru", "pink", "plum", "powderblue", "purple", "rebeccapurple", "red",
    "rosybrown", "royalblue", "saddlebrown", "salmon", "sandybrown", "seagreen",
    "seashell", "sienna", "silver", "skyblue", "slateblue", "slategray",
    "slategrey", "snow", "springgreen", "steelblue", "tan", "teal", "thistle",
    "tomato", "turquoise", "violet", "wheat", "white", "whitesmoke", "yellow",
    "yellowgreen",
)

#: A set of clauses that are refused outright in theme CSS.
_REFUSED_CSS_PATTERNS = (
    (re.compile(r"@import", re.IGNORECASE), "@import is not allowed"),
    (re.compile(r"@font-face", re.IGNORECASE), "@font-face is not allowed"),
    (re.compile(r"!important", re.IGNORECASE), "!important is not allowed"),
    (re.compile(r"expression\s*\(", re.IGNORECASE), "expression() is not allowed"),
    (re.compile(r"javascript:", re.IGNORECASE), "javascript: is not allowed"),
)


def normalize_hex(value: str) -> str:
    """Return ``#rrggbb`` lowercase, or raise ``ValueError``."""
    if not isinstance(value, str) or not _HEX_RE.match(value):
        raise ValueError(f"colour must be #rgb or #rrggbb, got {value!r}")
    value = value.lower()
    if len(value) == 4:
        value = "#" + "".join(ch * 2 for ch in value[1:])
    return value


def _rgb(value: str) -> tuple[int, int, int]:
    value = normalize_hex(value)
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


def relative_luminance(colour: str) -> float:
    """WCAG relative luminance of a ``#rgb``/``#rrggbb`` colour."""
    def channel(raw: int) -> float:
        c = raw / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in _rgb(colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(first: str, second: str) -> float:
    """WCAG contrast ratio between two colours (1.0 to 21.0)."""
    la, lb = relative_luminance(first), relative_luminance(second)
    high, low = max(la, lb), min(la, lb)
    return (high + 0.05) / (low + 0.05)


def _require_str(value: Any, what: str, *, max_len: int = 200) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a non-empty string")
    if len(value) > max_len:
        raise ValueError(f"{what} is too long ({max_len} characters max)")
    return value.strip()


def _require_number(value: Any, what: str, *, minimum: float | None = None,
                    maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number")
    if minimum is not None and value < minimum:
        raise ValueError(f"{what} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{what} must be at most {maximum}")
    return float(value)


def _is_neutral_grey(colour: str, tolerance: int = 2) -> bool:
    r, g, b = _rgb(colour)
    return max(r, g, b) - min(r, g, b) <= tolerance


def _check_plot_hues(tokens: dict) -> None:
    red = _rgb(tokens["plot"]["red"])
    green = _rgb(tokens["plot"]["green"])
    blue = _rgb(tokens["plot"]["blue"])
    if not (red[0] > red[1] and red[0] > red[2] and red[0] >= 1.3 * max(red[1], red[2])):
        raise ValueError("plot red must stay near its true hue")
    if not (green[1] > green[0] and green[1] > green[2] and green[1] >= 1.15 * max(green[0], green[2])):
        raise ValueError("plot green must stay near its true hue")
    if not (blue[2] > blue[0] and blue[2] > blue[1] and blue[2] >= 1.3 * max(blue[0], blue[1])):
        raise ValueError("plot blue must stay near its true hue")


def validate_tokens(raw: Any) -> dict:
    """Validate and normalise a token map; raise ``ValueError`` with a reason."""
    if not isinstance(raw, dict):
        raise ValueError("tokens must be an object")

    expected_groups = set(COLOR_TOKENS) | {"shape", "motion", "fonts"}
    unknown = set(raw) - expected_groups
    if unknown:
        raise ValueError(f"unknown token group(s): {', '.join(sorted(unknown))}")
    missing = expected_groups - set(raw)
    if missing:
        raise ValueError(f"missing token group(s): {', '.join(sorted(missing))}")

    tokens: dict[str, Any] = {}
    for group, names in COLOR_TOKENS.items():
        if not isinstance(raw[group], dict):
            raise ValueError(f"tokens.{group} must be an object")
        extra = set(raw[group]) - set(names) - ({"led-style"} if group == "status" else set())
        if extra:
            raise ValueError(f"unknown token(s) in {group}: {', '.join(sorted(extra))}")
        group_out: dict[str, Any] = {}
        for name in names:
            if name not in raw[group]:
                raise ValueError(f"missing token tokens.{group}.{name}")
            group_out[name] = normalize_hex(raw[group][name])
        if group == "status":
            led_style = raw[group].get("led-style", "flat")
            if led_style not in STATUS_LED_STYLES:
                raise ValueError("tokens.status.led-style must be flat or glow")
            group_out["led-style"] = led_style
        tokens[group] = group_out

    # Shape tokens.
    shape_raw = raw["shape"]
    if not isinstance(shape_raw, dict):
        raise ValueError("tokens.shape must be an object")
    if set(shape_raw) != set(SHAPE_TOKENS):
        missing = set(SHAPE_TOKENS) - set(shape_raw)
        extra = set(shape_raw) - set(SHAPE_TOKENS)
        raise ValueError(
            "tokens.shape keys mismatch"
            + (f"; missing: {', '.join(sorted(missing))}" if missing else "")
            + (f"; unknown: {', '.join(sorted(extra))}" if extra else "")
        )
    if not isinstance(shape_raw["bevel"], bool):
        raise ValueError("tokens.shape.bevel must be a boolean")
    tokens["shape"] = {
        "radius": _require_number(shape_raw["radius"], "tokens.shape.radius", minimum=0),
        "border-width": _require_number(shape_raw["border-width"], "tokens.shape.border-width", minimum=0),
        "bevel": shape_raw["bevel"],
        "gloss": _require_number(shape_raw["gloss"], "tokens.shape.gloss", minimum=0, maximum=1),
        "elevation": int(_require_number(shape_raw["elevation"], "tokens.shape.elevation", minimum=0)),
        "texture-chrome": _require_str(shape_raw["texture-chrome"], "tokens.shape.texture-chrome", max_len=32),
    }

    # Motion tokens.
    motion_raw = raw["motion"]
    if not isinstance(motion_raw, dict) or set(motion_raw) != set(MOTION_TOKENS):
        raise ValueError("tokens.motion must contain exactly: " + ", ".join(MOTION_TOKENS))
    if motion_raw["easing"] not in MOTION_EASINGS:
        raise ValueError("tokens.motion.easing must be one of: " + ", ".join(MOTION_EASINGS))
    tokens["motion"] = {
        "fast": _require_number(motion_raw["fast"], "tokens.motion.fast", minimum=0),
        "normal": _require_number(motion_raw["normal"], "tokens.motion.normal", minimum=0),
        "easing": motion_raw["easing"],
        "led-pulse": _require_number(motion_raw["led-pulse"], "tokens.motion.led-pulse", minimum=0),
    }

    # Font tokens: family names only, never font files.
    fonts_raw = raw["fonts"]
    if not isinstance(fonts_raw, dict) or set(fonts_raw) != set(FONT_TOKENS):
        raise ValueError("tokens.fonts must contain exactly: " + ", ".join(FONT_TOKENS))
    for family_key in ("ui", "heading", "readout"):
        family = _require_str(fonts_raw[family_key], f"tokens.fonts.{family_key}", max_len=80)
        if family.lower().endswith((".ttf", ".otf", ".woff", ".woff2")):
            raise ValueError("tokens.fonts may store family names only, never font files")
    weight = fonts_raw["heading-weight"]
    if isinstance(weight, bool) or not isinstance(weight, int) or weight % 100 or not 100 <= weight <= 900:
        raise ValueError("tokens.fonts.heading-weight must be a multiple of 100 from 100 to 900")
    tokens["fonts"] = {
        "ui": fonts_raw["ui"].strip(),
        "heading": fonts_raw["heading"].strip(),
        "readout": fonts_raw["readout"].strip(),
        "scale": _require_number(fonts_raw["scale"], "tokens.fonts.scale", minimum=0.5, maximum=3.0),
        "heading-weight": weight,
    }

    # Neutral canvas surround rule.
    if not _is_neutral_grey(tokens["canvas"]["surround"]):
        raise ValueError("canvas surround must be neutral grey")

    # Plot colours stay near their true hues.
    _check_plot_hues(tokens)

    # Contrast table: text >= 4.5:1; focus, borders and status >= 3:1.
    text_checks = (
        ("text on background", tokens["text"]["text"], tokens["surfaces"]["background"]),
        ("text on surface", tokens["text"]["text"], tokens["surfaces"]["surface"]),
        ("text on surface-raised", tokens["text"]["text"], tokens["surfaces"]["surface-raised"]),
        ("muted text on surface", tokens["text"]["muted"], tokens["surfaces"]["surface"]),
        ("link on surface", tokens["text"]["link"], tokens["surfaces"]["surface"]),
        ("visited link on surface", tokens["text"]["link-visited"], tokens["surfaces"]["surface"]),
        ("accent on background", tokens["accent"]["accent"], tokens["surfaces"]["background"]),
    )
    for label, fg, bg in text_checks:
        ratio = contrast_ratio(fg, bg)
        if ratio < 4.5:
            raise ValueError(f"contrast too low for {label}: {ratio:.2f}:1 (needs 4.5:1)")

    edge_checks = (
        ("focus on surface", tokens["accent"]["focus"], tokens["surfaces"]["surface"]),
        ("control border on surface", tokens["surfaces"]["control-border"], tokens["surfaces"]["surface"]),
        ("status ok on surface", tokens["status"]["ok"], tokens["surfaces"]["surface"]),
        ("status warn on surface", tokens["status"]["warn"], tokens["surfaces"]["surface"]),
        ("status error on surface", tokens["status"]["error"], tokens["surfaces"]["surface"]),
        ("plot red on canvas", tokens["plot"]["red"], tokens["canvas"]["surround"]),
        ("plot green on canvas", tokens["plot"]["green"], tokens["canvas"]["surround"]),
        ("plot blue on canvas", tokens["plot"]["blue"], tokens["canvas"]["surround"]),
    )
    for label, fg, bg in edge_checks:
        ratio = contrast_ratio(fg, bg)
        if ratio < 3.0:
            raise ValueError(f"contrast too low for {label}: {ratio:.2f}:1 (needs 3:1)")

    return tokens


def validate_layout(raw: Any) -> dict:
    """Validate a layout map, filling omitted options from the defaults."""
    if not isinstance(raw, dict):
        raise ValueError("layout must be an object")
    unknown = set(raw) - set(LAYOUT_OPTIONS)
    if unknown:
        raise ValueError(f"unknown layout option(s): {', '.join(sorted(unknown))}")
    layout = dict(DEFAULT_LAYOUT)
    for key, value in raw.items():
        if value not in LAYOUT_OPTIONS[key]:
            allowed = ", ".join(LAYOUT_OPTIONS[key])
            raise ValueError(f"layout.{key} must be one of: {allowed} (got {value!r})")
        layout[key] = value
    return layout


def validate_css(css: Any) -> str:
    """Validate theme.css restrictions; return it stripped or raise ``ValueError``.

    Theme CSS may use token colours only (``@ds_*`` tokens, optionally inside
    ``alpha()``); literal hex, rgb/hsl, named colours and gradients are refused,
    as are all at-rules, unsafe properties and ``url()`` outside ``assets/``.
    """
    if css is None:
        return ""
    if not isinstance(css, str):
        raise ValueError("theme.css must be text")
    if len(css.encode("utf-8")) > 128 * 1024:
        raise ValueError("theme.css is too large (128 KiB max)")
    no_comments = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for pattern, reason in _REFUSED_CSS_PATTERNS:
        if pattern.search(no_comments):
            raise ValueError(reason)

    # No at-rules in theme.css: tokens are the only colours and @define-color
    # is generated from the tokens, not written by a theme.
    if re.search(r"(?:^|[};])\s*@[A-Za-z-]+", no_comments, re.M):
        raise ValueError("CSS at-rules are not allowed in theme.css")

    # Literal colours are refused: theme CSS may use token colours only.
    if re.search(r"#[0-9a-fA-F]{3,8}\b", no_comments):
        raise ValueError("literal hex colours are not allowed in theme.css; use @ds_* tokens")
    if re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", no_comments, re.IGNORECASE):
        raise ValueError("literal rgb/hsl colours are not allowed in theme.css; use @ds_* tokens")
    if re.search(r"\b(?:" + "|".join(CSS_NAMED_COLOURS) + r")\b", no_comments, re.IGNORECASE):
        raise ValueError("named colours are not allowed in theme.css; use @ds_* tokens")
    if re.search(r"gradient\s*\(", no_comments, re.IGNORECASE):
        raise ValueError("gradients are not allowed in theme.css")

    # url() only as assets/<file> (no traversal, no external URLs).
    for match in _URL_RE.finditer(no_comments):
        target = match.group(1).strip().strip("'\"")
        if not re.fullmatch(r"assets/[A-Za-z0-9][A-Za-z0-9._-]*", target):
            raise ValueError("url() may only point at assets/<file> inside the theme")
        if ".." in target or "/" in target.replace("assets/", "", 1):
            raise ValueError("url() may only point at assets/<file> inside the theme")
        lower = target.lower()
        if not lower.endswith((".png", ".jpg", ".jpeg")):
            raise ValueError("url() images must be PNG or JPEG assets")

    # Declarations: allow only the safe property list.
    token_ref = re.compile(r"^(?:@[a-z_][a-z0-9_]*|alpha\(\s*@[a-z_][a-z0-9_]*\s*,\s*[0-9.]+\s*\))$", re.IGNORECASE)
    colour_props = {"color", "background-color", "border-color", "outline-color", "text-decoration-color"}
    for block in re.findall(r"\{([^{}]*)\}", no_comments):
        for raw_decl in block.split(";"):
            decl = raw_decl.strip()
            if not decl:
                continue
            if ":" not in decl:
                raise ValueError(f"invalid CSS declaration: {decl!r}")
            prop, value = decl.split(":", 1)
            prop = prop.strip().lower()
            value = value.strip()
            if prop not in ALLOWED_CSS_PROPERTIES:
                raise ValueError(f"CSS property {prop!r} is not allowed")
            if not value:
                raise ValueError(f"CSS property {prop!r} has an empty value")
            if prop in colour_props and not token_ref.match(value):
                raise ValueError(f"CSS property {prop!r} must use a token colour")
            if prop == "background-image" and not (
                value.lower() == "none" or re.fullmatch(r"url\(\s*['\"]?assets/[^)'\"]+['\"]?\s*\)", value, re.I)
            ):
                raise ValueError("background-image may only use an assets/<file> url() or none")
            if prop in ("box-shadow", "text-shadow") and value.lower() != "none":
                if not re.fullmatch(r"[@a-zA-Z0-9_.,()\s%+-]+", value):
                    raise ValueError(f"CSS property {prop!r} has an unsafe value")
    return css.strip()


def validate_theme(data: Any) -> "Theme":
    """Validate a theme dict and return a :class:`Theme`; raise ``ValueError``."""
    if isinstance(data, Theme):
        return data
    if not isinstance(data, dict):
        raise ValueError("theme must be an object")

    missing = [key for key in THEME_REQUIRED_FIELDS if key not in data]
    if missing:
        raise ValueError("missing required field(s): " + ", ".join(missing))
    if data["format"] != THEME_FORMAT:
        raise ValueError(f"format must be {THEME_FORMAT!r}")

    theme_id = data["id"]
    if not isinstance(theme_id, str) or not _ID_RE.match(theme_id):
        raise ValueError("id must be 2–48 lowercase letters, digits or hyphens")
    for key in ("name", "version", "author", "description", "licence"):
        _require_str(data[key], key)
    if data["scheme"] not in SCHEMES:
        raise ValueError("scheme must be light, dark or follow-system")
    if not isinstance(data["supports_high_contrast"], bool):
        raise ValueError("supports_high_contrast must be a boolean")

    tokens = validate_tokens(data["tokens"])
    layout = validate_layout(data["layout"])
    css = validate_css(data.get("css", ""))

    return Theme(
        id=theme_id,
        name=data["name"].strip(),
        version=data["version"].strip(),
        author=data["author"].strip(),
        description=data["description"].strip(),
        licence=data["licence"].strip(),
        scheme=data["scheme"],
        tokens=tokens,
        layout=layout,
        supports_high_contrast=data["supports_high_contrast"],
        css=css,
    )


@dataclass(frozen=True)
class Theme:
    """A validated theme. Construct through :func:`validate_theme`."""
    id: str
    name: str
    version: str
    author: str
    description: str
    licence: str
    scheme: str
    tokens: dict
    layout: dict
    supports_high_contrast: bool = False
    css: str = ""
    warnings: tuple = field(default=())

    def to_dict(self) -> dict:
        """Return the ``theme.json``-shaped dict (without theme.css)."""
        return {
            "format": THEME_FORMAT,
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "author": self.author,
            "description": self.description,
            "licence": self.licence,
            "scheme": self.scheme,
            "tokens": copy.deepcopy(self.tokens),
            "layout": dict(self.layout),
            "supports_high_contrast": self.supports_high_contrast,
        }


#: Mapping from libadwaita named colours to this module's tokens.
LIBADWAITA_COLOUR_VARIABLES = (
    ("window_bg_color", ("surfaces", "background")),
    ("window_fg_color", ("text", "text")),
    ("view_bg_color", ("surfaces", "surface")),
    ("view_fg_color", ("text", "text")),
    ("headerbar_bg_color", ("surfaces", "surface")),
    ("headerbar_fg_color", ("text", "text")),
    ("card_bg_color", ("surfaces", "surface-raised")),
    ("card_fg_color", ("text", "text")),
    ("popover_bg_color", ("surfaces", "surface-raised")),
    ("popover_fg_color", ("text", "text")),
    ("dialog_bg_color", ("surfaces", "surface")),
    ("dialog_fg_color", ("text", "text")),
    ("accent_bg_color", ("accent", "accent")),
    ("accent_fg_color", ("surfaces", "background")),
    ("accent_color", ("accent", "accent")),
    ("destructive_bg_color", ("status", "error")),
    ("error_color", ("status", "error")),
    ("warning_color", ("status", "warn")),
    ("success_color", ("status", "ok")),
    ("insensitive_fg_color", ("text", "muted")),
)


def generate_css(theme: Theme) -> str:
    """Return the CSS for ``theme``: tokens mapped onto libadwaita's variables.

    The built-in Native theme adds no CSS: it follows the system, so this
    returns ``""`` for it.
    """
    theme = validate_theme(theme)
    if theme.id == "native" and not theme.css:
        return ""

    lines = [f"/* Generated from theme {theme.id!r} — tokens mapped onto libadwaita variables. */"]
    for variable, (group, name) in LIBADWAITA_COLOUR_VARIABLES:
        lines.append(f"@define-color {variable} {theme.tokens[group][name]};")
    for group in COLOR_TOKENS:
        for name in COLOR_TOKENS[group]:
            token_name = "ds_" + group + "_" + name.replace("-", "_")
            lines.append(f"@define-color {token_name} {theme.tokens[group][name]};")
    if theme.css:
        lines.append("")
        lines.append(theme.css)
    return "\n".join(lines) + "\n"


class Tokens:
    """Read-only token view for drawn widgets, running without GTK.

    The GTK theme manager owns the style provider, the ``Gdk.RGBA`` conversion
    and the ``tokens-changed`` signal; this plain model just supplies values.
    """

    def __init__(self, theme: Theme):
        self._theme = validate_theme(theme)

    @property
    def theme(self) -> Theme:
        return self._theme

    def value(self, group: str, name: str) -> Any:
        """Return a token value by group and name."""
        try:
            return self._theme.tokens[group][name]
        except KeyError as exc:
            raise ValueError(f"unknown token {group}.{name}") from exc

    def color(self, group: str, name: str) -> str:
        """Return a colour token as ``#rrggbb``."""
        group_names = COLOR_TOKENS.get(group, ())
        if name not in group_names:
            raise ValueError(f"unknown colour token {group}.{name}")
        return self._theme.tokens[group][name]

    def rgb(self, group: str, name: str) -> tuple[float, float, float]:
        """Return a colour token as ``(r, g, b)`` floats in 0..1."""
        r, g, b = _rgb(self.color(group, name))
        return r / 255.0, g / 255.0, b / 255.0


def native_theme() -> Theme:
    """The built-in Native theme: follows the system and adds no CSS."""
    return validate_theme({
        "format": THEME_FORMAT,
        "id": "native",
        "name": "Native",
        "version": "1.0.0",
        "author": "Lumenosity",
        "description": "Follows the system light/dark scheme and adds no CSS.",
        "licence": "GPL-3.0-or-later",
        "scheme": "follow-system",
        "supports_high_contrast": True,
        "layout": dict(DEFAULT_LAYOUT),
        "css": "",
        "tokens": {
            "surfaces": {
                "background": "#fafafa",
                "surface": "#ffffff",
                "surface-raised": "#f1f1f1",
                "bevel-light": "#e0e0e0",
                "bevel-dark": "#c0c0c0",
                "control-border": "#8a8a8a",
            },
            "text": {
                "text": "#2e3436",
                "muted": "#5e5c64",
                "link": "#1a5fb4",
                "link-visited": "#613583",
            },
            "accent": {"accent": "#1c71d8", "focus": "#1c71d8"},
            "status": {
                "ok": "#1b8553",
                "warn": "#9a6a00",
                "error": "#c01c28",
                "idle": "#5e5c64",
                "led-style": "flat",
            },
            "canvas": {"surround": "#3c3c3c"},
            "plot": {"red": "#e05a5a", "green": "#5ad07a", "blue": "#5a8fe0"},
            "shape": {
                "radius": 8,
                "border-width": 1,
                "bevel": False,
                "gloss": 0.0,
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
    })
