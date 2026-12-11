"""Converter adapters for Densilume Studio.

Each adapter is a black-box wrapper around one external converter tool: it
invokes the tool via subprocess, captures outputs, and returns a
ConversionResult with hashes, image stats, and a persisted JSON manifest.
The original scan file is never modified.

Use `get_all_adapters()` to instantiate every adapter with its default
tool locations.
"""

from .base import (
    BaseAdapter,
    ConversionResult,
    image_stats,
    run_tool,
    sha256_file,
)
from ._common import new_output_dir
from .darktable import DarktableAdapter
from .filmscankit import FilmScanKitAdapter
from .minilab import MinilabAdapter
from .negpy import NegPyAdapter
from .negative_vibes import NegativeVibesAdapter

__all__ = [
    "BaseAdapter",
    "ConversionResult",
    "DarktableAdapter",
    "FilmScanKitAdapter",
    "MinilabAdapter",
    "NegPyAdapter",
    "NegativeVibesAdapter",
    "get_all_adapters",
    "image_stats",
    "new_output_dir",
    "run_tool",
    "sha256_file",
]

_ADAPTER_CLASSES = (
    NegPyAdapter,
    DarktableAdapter,
    NegativeVibesAdapter,
    MinilabAdapter,
    FilmScanKitAdapter,
)


def get_all_adapters() -> list:
    """Instantiate every adapter with its default tool locations."""
    return [adapter_class() for adapter_class in _ADAPTER_CLASSES]
