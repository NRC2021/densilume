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
from .saturation_panel import SaturationTool
from .sharpen_tool import SharpenTool

#: The tools in DISPLAY order (plan decision 3): Negative conversion
#: (#88, first: a negative is converted before anything else), Levels card, Curves,
#: Film profile, Colour balance, Saturation, Adaptive contrast,
#: Sharpen, Grain reduction, Smart Heal (+ its note), White balance.
#: The parity round grows this tuple toward the plan's final order
#: (#82 lands Colour balance and Saturation, #85 Adaptive contrast).
#: ``AdjustmentPanel.get_recipe`` re-sorts the ops into
#: ``ops.CANONICAL_ORDER`` whatever this order is.
TOOL_CLASSES = (
    InvertTool,
    LevelsTool,
    CurvesTool,
    FilmLookTool,
    ColorBalanceTool,
    SaturationTool,
    AdaptiveContrastTool,
    SharpenTool,
    GrainTool,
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
    "SaturationTool",
    "SharpenTool",
]
