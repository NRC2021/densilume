"""AdjustmentPanel tools, one module per recipe op (issue #73, PAR-03)."""

from .curves_panel import CurvesTool
from .film_look_tool import FilmLookTool
from .grain_tool import GrainTool
from .heal_tool import HealTool
from .levels_tool import LevelsTool
from .neutral_tool import NeutralTool
from .selective_color_panel import SelectiveColorTool
from .sharpen_tool import SharpenTool
from .to_grey_panel import ToGreyTool

#: The tools in DISPLAY order (plan decision 3): levels card, curves,
#: Selective colour (issue #83), Colour to grey (issue #84), Film
#: profile, Sharpen, Grain reduction, Smart Heal (+ its note), White
#: balance. ``AdjustmentPanel.get_recipe`` re-sorts the ops into
#: ``ops.CANONICAL_ORDER`` whatever this order is.
TOOL_CLASSES = (
    LevelsTool,
    CurvesTool,
    SelectiveColorTool,
    ToGreyTool,
    FilmLookTool,
    SharpenTool,
    GrainTool,
    HealTool,
    NeutralTool,
)

__all__ = [
    "TOOL_CLASSES",
    "CurvesTool",
    "FilmLookTool",
    "GrainTool",
    "HealTool",
    "LevelsTool",
    "NeutralTool",
    "SelectiveColorTool",
    "SharpenTool",
    "ToGreyTool",
]
