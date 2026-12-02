"""AdjustmentPanel tools, one module per recipe op (issue #73, PAR-03)."""

from .film_look_tool import FilmLookTool
from .grain_tool import GrainTool
from .heal_tool import HealTool
from .levels_tool import LevelsTool
from .neutral_tool import NeutralTool
from .sharpen_tool import SharpenTool

#: The six tools in DISPLAY order (plan decision 3): levels card, Film
#: profile, Sharpen, Grain reduction, Smart Heal (+ its note), White
#: balance. ``AdjustmentPanel.get_recipe`` re-sorts the ops into
#: ``ops.CANONICAL_ORDER`` whatever this order is.
TOOL_CLASSES = (
    LevelsTool,
    FilmLookTool,
    SharpenTool,
    GrainTool,
    HealTool,
    NeutralTool,
)

__all__ = [
    "TOOL_CLASSES",
    "FilmLookTool",
    "GrainTool",
    "HealTool",
    "LevelsTool",
    "NeutralTool",
    "SharpenTool",
]
