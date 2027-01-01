"""Which engine an op used for one render (issue #85 review, option 3).

Most ops render the same bytes everywhere. A few pick an engine at render
time: ``adaptive_contrast`` runs its local contrast as CLAHE in the
filmscan venv when it can and as an in-process unsharp when it cannot,
and the two look different. Such an op calls :func:`record_engine`, and
whoever renders wraps the render in :func:`recording_engines` to learn
what actually ran, so it can be recorded (a TIFF description, an archive
fingerprint) and shown (the panel note) instead of guessed.

The log is thread-local: the live preview and a save render on different
threads and never see each other's engines. Outside
:func:`recording_engines`, :func:`record_engine` does nothing.

Issue: https://github.com/NRC2021/densilume/issues/85
"""

import contextlib
import threading

#: Key under which the live preview attaches the engines dict to the
#: image it delivers (``PIL.Image.Image.info``); display code reads it.
ENGINES_INFO_KEY = "lumenosity.engines"

_LOG = threading.local()


@contextlib.contextmanager
def recording_engines():
    """Collect ``{op_id: engine}`` for the renders run inside the block.

    Yields the dict, which fills as ops record. Nested blocks each get
    their own dict; the outer one is restored afterwards.
    """
    previous = getattr(_LOG, "current", None)
    log = {}
    _LOG.current = log
    try:
        yield log
    finally:
        _LOG.current = previous


def record_engine(op_id, engine):
    """Note that ``op_id`` rendered with ``engine`` (a short string)."""
    log = getattr(_LOG, "current", None)
    if log is not None:
        log[op_id] = engine


def describe_engines(engines):
    """``"op=engine, ..."`` sorted by op id, or ``""`` for none."""
    return ", ".join(f"{op_id}={engines[op_id]}" for op_id in sorted(engines))


def engine_notes(engines):
    """User-facing sentences for the engines a render really ran.

    Each op module maps the engine ids that need SAYING — the weaker
    ones — to the sentence the UI shows (its ``ENGINE_NOTES``). Returns
    those sentences in sorted op order: the words a save message needs
    when a fallback ran (issue #85, River's decision on PR #154: a save
    writes with the fallback and says so). An op without the mapping
    contributes nothing.
    """
    from . import REGISTRY

    notes = []
    for op_id in sorted(engines or {}):
        module = REGISTRY.get(op_id)
        note = getattr(module, "ENGINE_NOTES", {}).get(engines[op_id])
        if note:
            notes.append(note)
    return notes
