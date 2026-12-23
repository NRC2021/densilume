"""AdjustmentPanel tools, one module per recipe op (issue #73, PAR-03)."""

from .adaptive_contrast_panel import AdaptiveContrastTool
from .color_balance_panel import ColorBalanceTool
from .curves_panel import CurvesTool
from .film_look_tool import FilmLookTool
from .grain_tool import GrainTool
from .heal_tool import HealTool
from .invert_panel import InvertTool
from .levels_tool import LevelsTool
from .neutral_tool import NeutralTool
from .noise_reduction_tool import NoiseReductionTool
from .saturation_panel import SaturationTool
from .selective_color_panel import SelectiveColorTool
from .sharpen_tool import SharpenTool
from .to_grey_panel import ToGreyTool

#: The tools in DISPLAY order (plan decision 3): Negative conversion
#: (issue #88, first: a negative is converted before anything else),
#: Levels card, Curves, Selective colour (issue #83), Colour to grey
#: (issue #84), Film profile, Colour balance, Saturation (issue #82),
#: Adaptive contrast (issue #85), Sharpen, Grain reduction, Noise
#: reduction (issue #97), Smart Heal (+ its note), White balance. The
#: parity round grows this tuple toward the plan's final order.
#: ``AdjustmentPanel.get_recipe`` re-sorts the ops into
#: ``ops.CANONICAL_ORDER`` whatever this order is.
TOOL_CLASSES = (
    InvertTool,
    LevelsTool,
    CurvesTool,
    SelectiveColorTool,
    ToGreyTool,
    FilmLookTool,
    ColorBalanceTool,
    SaturationTool,
    AdaptiveContrastTool,
    SharpenTool,
    GrainTool,
    NoiseReductionTool,
    HealTool,
    NeutralTool,
)

__all__ = [
    "TOOL_CLASSES",
    "AdaptiveContrastTool",
    "ColorBalanceTool",
    "CurvesTool",
    "FilmLookTool",
    "GrainTool",
    "HealTool",
    "InvertTool",
    "LevelsTool",
    "NeutralTool",
    "NoiseReductionTool",
    "SaturationTool",
    "SelectiveColorTool",
    "SharpenTool",
    "ToGreyTool",
]
