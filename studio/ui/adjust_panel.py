"""Reusable AdjustmentPanel: one Recipe, six software ops (issue #73, PAR-03).

The panel edits ONE :class:`studio.recipe.Recipe` and emits ``changed``
on every user edit — never from ``set_recipe``. The Preview window
embeds it now; the Edit workspace (#75) reuses it later. It knows
nothing about exposures, scanners or windows: the window writes the
recipe back into the exposure dict through
``recipe.exposure_settings_from_recipe()`` (plan decision 1).

An op that is in :data:`studio.ops.REGISTRY` but has no panel tool is
not refused: ``set_recipe`` keeps it (issue #75 seam) and
``get_recipe`` hands it back untouched, so a future op without a
panel tool survives a slider move. An op that is not registered still
raises ``ValueError``.

Beginner / Expert (issue #87, PAR-20): the group header carries a
``Beginner`` / ``Expert`` switch. Beginner shows each tool's
``ESSENTIAL_ROWS`` only; Expert shows every row, including the
automatic numeric rows and reset buttons ``Tool.setup_expert_controls``
adds (see ``studio/ui/tools/_common.py``). The mode is a view setting:
switching it never emits "changed" and never alters ``get_recipe()``.
With a ``settings`` object the mode is read from and written to its
``adjust_mode`` key, so it survives a restart — and every panel over
that same settings object follows the key (``_on_settings_changed``),
so the Preview window's panel and the Edit pane's never disagree.

The ``Auto tone`` rows (issue #79), right below ``Negative
conversion`` (River, 2026-12-23: they work on its output), measure the panel's
source image AS LEVELS SEES IT — rendered through the recipe's ops
before ``levels`` (``studio.auto.auto_tone_for_recipe``) — and write
the result into the Levels and Curves tools, where it stays visible
and editable. One click is ONE "changed" emission, so pages record it
as one undo step. The measurement runs at full resolution on a worker
thread (``studio.ui.auto_runner``); a run whose image or settings
changed meanwhile is dropped.

The ``Restore faded colour`` row (issue #86), right after the Levels
rows, works the same way: it measures the source AS CURVES SEES IT
(``studio.auto.restore_faded_for_recipe``) on the same worker-thread
runner, and writes the R/G/B curves, the colour balance and the
saturation into their own tools in ONE "changed" emission. One
measurement runs at a time: while either measures, both buttons are
insensitive.

The ``Saved profiles`` row (issue #91), right above ``Film profile``,
uses, saves and shares film profiles (``studio/ui/profiles_row.py``).
Using one goes through :meth:`AdjustmentPanel.apply_profile_ops`: ONE
"changed" emission, however many tools it sets. Like ``Restore faded colour`` it
sets tools only Expert shows, so the row is Expert-only too.

With ``Negative conversion`` on, every tool after it measures the
converted picture (issue #177): the Levels and Curves histograms follow
the settings before them (``studio.ui.stage_histograms``), and Adaptive
contrast's ``Auto`` runs on the measuring runner like the two above.
With no conversion all three read the source image, as before.

Issue: https://github.com/NRC2021/densilume/issues/73
Issue: https://github.com/NRC2021/densilume/issues/79
Issue: https://github.com/NRC2021/densilume/issues/86
Issue: https://github.com/NRC2021/densilume/issues/87
Issue: https://github.com/NRC2021/densilume/issues/91
Issue: https://github.com/NRC2021/densilume/issues/177

Run from the repo root:

    python3 -m unittest tests.test_adjust_panel -v
    python3 -m unittest tests.test_auto -v
    python3 -m unittest tests.test_restore_faded -v
"""

import copy

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GObject, Gtk  # noqa: E402

from .. import auto, ops  # noqa: E402
from ..ops import adaptive_contrast  # noqa: E402
from ..recipe import DEFAULT_COLOUR, DEFAULT_OUTPUT, Recipe  # noqa: E402
from .auto_runner import AutoToneRunner  # noqa: E402
from .profiles_row import ProfilesRow  # noqa: E402
from .stage_histograms import StageHistograms  # noqa: E402
from .tools import TOOL_CLASSES  # noqa: E402
from .tools._common import set_accessible_label, sync_source_button  # noqa: E402
from .tools.invert_panel import SINGLE_BAND_TOOLTIP as INVERT_SINGLE_BAND  # noqa: E402

#: The group's title (plan §6).
PANEL_TITLE = "Adjustments"

#: The ``adjust_mode`` settings values (issue #87).
MODE_BEGINNER = "beginner"
MODE_EXPERT = "expert"
ADJUST_MODES = (MODE_BEGINNER, MODE_EXPERT)

#: The settings key the mode persists under (``settings.DEFAULTS``).
MODE_SETTINGS_KEY = "adjust_mode"

#: The mode switch's labels and tooltips (documented in the user manual).
MODE_LABELS = {MODE_BEGINNER: "Beginner", MODE_EXPERT: "Expert"}
MODE_TOOLTIPS = {
    MODE_BEGINNER: "Show only the essential controls",
    MODE_EXPERT: "Show every control, each setting with a number field and a reset",
}

#: Auto tone strings (issue #79), documented verbatim in the user manual.
#: The tooltip names Levels and Curves so this Auto cannot be confused
#: with any other tool's automatic suggestion.
AUTO_ROW_TITLE = "Auto tone"
AUTO_ROW_SUBTITLE = (
    "Sets Levels and Curves below from this image — edit them afterwards"
)
AUTO_BUTTON_LABEL = "Auto tone"
AUTO_TOOLTIP = (
    "Set levels and curves automatically: per-channel black and white "
    f"points ({auto.DEFAULT_CLIP:g} % clipped at each end), mid gamma and "
    "colour-cast removal. The values stay editable in Levels and Curves"
)
AUTO_NO_SOURCE_TOOLTIP = (
    "Auto tone needs an image: open a file or select an exposure with a preview"
)
AUTO_STYLE_TITLE = "Auto style"
AUTO_STYLE_TOOLTIP = (
    "Used by the next Auto tone click. Neutral: levels only. Punchy: adds a "
    "gentle S curve. Soft: adds a gentle contrast-reducing curve"
)
AUTO_CAST_TITLE = "Auto cast removal"
AUTO_CAST_TOOLTIP = (
    "Used by the next Auto tone click. Grey world: the picture's average colour "
    "becomes neutral. White patch: its brightest and darkest parts become "
    "neutral"
)
AUTO_FAILED_SUBTITLE = "Auto tone could not measure this image: {message}"
#: Shown while a run measures, when one is dropped because the image or
#: its settings changed, and when the image leaves nothing to write
#: (issue #79's probe fixes).
AUTO_MEASURING_SUBTITLE = "Measuring this image…"
AUTO_CANCELLED_SUBTITLE = (
    "Auto tone was cancelled: the image or its settings changed while it "
    "measured. Click Auto tone again"
)
AUTO_NOTHING_SUBTITLE = "Auto tone found nothing to change in this image"

#: Restore faded colour strings (issue #86), documented verbatim in the
#: user manual. The button carries the row's full name, as ``Auto tone``'s
#: does (River, 2026-12-23), so it cannot be confused with another tool's.
RESTORE_ROW_TITLE = "Restore faded colour"
RESTORE_ROW_SUBTITLE = (
    "Sets Curves and Saturation below from this image and Colour balance to "
    "neutral — edit them afterwards"
)
RESTORE_BUTTON_LABEL = "Restore faded colour"
RESTORE_TOOLTIP = (
    "Restore faded colour: stretches each colour channel between its own "
    f"black and white points ({auto.RESTORE_CLIP:g} % clipped at each end), "
    "straight in between, then lifts saturation as much as the picture has "
    "faded: the more its colours had to be stretched, the bigger the lift. "
    "It does not even out the channels, so a picture's own colours stay, "
    "and it sets Colour balance to neutral. The values stay editable in "
    "Curves, Colour balance and Saturation"
)
RESTORE_NO_SOURCE_TOOLTIP = (
    "Restore faded colour needs an image: open a file or select an "
    "exposure with a preview"
)
RESTORE_SINGLE_BAND_TOOLTIP = (
    "This file has one grey channel, so there is no colour to restore"
)
RESTORE_FAILED_SUBTITLE = "Restore faded colour could not measure this image: {message}"
RESTORE_CANCELLED_SUBTITLE = (
    "Restore faded colour was cancelled: the image or its settings changed "
    "while it measured. Click Restore faded colour again"
)
RESTORE_NOTHING_SUBTITLE = "Restore faded colour found nothing to change in this image"

#: Adaptive contrast's ``Auto`` while it measures a converted negative
#: (issue #177), documented verbatim in the user manual.
ADAPTIVE_FAILED_SUBTITLE = "Auto contrast could not measure this image: {message}"
ADAPTIVE_CANCELLED_SUBTITLE = (
    "Auto contrast was cancelled: the image or its settings changed while it "
    "measured. Click Auto again"
)

#: Preset and cast-method ids in ComboRow order (``studio.auto`` owns
#: the vocabularies and their labels).
AUTO_PRESET_IDS = tuple(auto.PRESETS)
AUTO_CAST_IDS = tuple(auto.CAST_METHODS)

#: The Auto tone rows sit right after this tool's rows: Auto measures
#: the picture the negative conversion produces (River, 2026-12-23).
#: Without that tool in the panel they come first.
AUTO_ROWS_AFTER = "invert"

#: The Restore faded colour row sits right above this tool's rows, the
#: first of the three tools it fills in (Curves, Colour balance,
#: Saturation), and measures the picture that tool receives (issue #86).
#: The Auto tone rows keep their place right above Levels. Without that
#: tool in the panel the row comes before every tool.
RESTORE_ROW_BEFORE = "curves"

#: ``set_source_image``'s default ``histogram``: Levels and Curves count
#: the image themselves (issue #352).
_COUNT_HERE = object()


class AdjustmentPanel(Gtk.Box):
    """Edits ONE Recipe; emits "changed" on every user edit (never on set_recipe)."""

    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        #: A view-only setting changed (the Levels card's clipping
        #: overlay, issue #77; Selective colour's affected-area mask,
        #: issue #83): redraw the last live result. Never a recipe
        #: change, so "changed" does not fire.
        "view-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(
        self,
        settings=None,
        auto_start_worker=None,
        auto_post_to_main=None,
        profiles_dir=None,
        **kwargs,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0, **kwargs)
        self._group = Adw.PreferencesGroup(title=PANEL_TITLE)
        self.append(self._group)
        #: Where the Beginner/Expert mode persists (issue #87); None in
        #: tests and other settings-less hosts.
        self._settings = settings
        self._mode = MODE_EXPERT
        self._mode_loading = False
        #: False while set_editable greys the adjustments out.
        self._editable = True
        #: Carried over by set_recipe; get_recipe puts them on the
        #: recipe it returns (source may be None — it exists before
        #: the capture does).
        self._source = None
        self._output = dict(DEFAULT_OUTPUT)
        self._colour = dict(DEFAULT_COLOUR)
        #: Registered ops with no panel tool, kept by set_recipe and
        #: put back by get_recipe (issue #75 seam). Deep copies in,
        #: deep copies out.
        self._passthrough = []
        #: The unadjusted image the pages feed (set_source_image) and
        #: whether it is a one-channel grey file (set_single_band):
        #: Auto tone's inputs (issue #79).
        self._source_image = None
        self._single_band = False
        #: The counts the page made of the source image, None while they
        #: are not ready, or _COUNT_HERE (set_source_image).
        self._source_histogram = _COUNT_HERE
        #: True while Levels and Curves show the converted picture's
        #: histograms, not the source image's (issue #177).
        self._is_histogram_converted = False
        self._stage_histograms = StageHistograms(self._show_stage_counts)
        #: Auto tone and Restore faded colour measure off-thread (issue
        #: #79's probe: full resolution must not pause the GTK thread),
        #: on ONE runner whose seams are injectable so tests run
        #: synchronously. One measurement at a time.
        self._auto_runner = AutoToneRunner(
            self._on_measure_result,
            self._on_measure_error,
            start_worker=auto_start_worker,
            post_to_main=auto_post_to_main,
        )
        #: Which control's run is in flight: "auto", "restore",
        #: "adaptive" or None.
        self._measuring = None
        self._measure_outcome = False
        self._build_auto_rows()
        self._build_restore_row()
        self._sync_auto_rows()
        auto_rows = (self.auto_row, self.auto_style_row, self.auto_cast_row)
        tool_ids = {tool_class.OP_ID for tool_class in TOOL_CLASSES}
        if AUTO_ROWS_AFTER not in tool_ids:
            for row in auto_rows:
                self._group.add(row)
        if RESTORE_ROW_BEFORE not in tool_ids:
            self._group.add(self.restore_row)
        self.profiles_row = ProfilesRow(
            get_recipe=self.get_recipe,
            apply_ops=self.apply_profile_ops,
            on_looks_changed=self._on_own_looks_changed,
            directory=profiles_dir,
        )
        #: op_id -> Tool, in display order (plan §2.6).
        self.tools = {}
        for tool_class in TOOL_CLASSES:
            tool = tool_class(self._on_tool_changed)
            # Issue #87: automatic numeric rows + reset buttons, built
            # while the tool still shows its off state.
            tool.setup_expert_controls()
            self.tools[tool.OP_ID] = tool
            if tool.OP_ID == RESTORE_ROW_BEFORE:
                self._group.add(self.restore_row)
            if tool.OP_ID == ops.film_look.ID:
                self._group.add(self.profiles_row)
            for row in tool.rows:
                self._group.add(row)
            tool.on_view_changed = self._on_tool_view_changed
            if tool.OP_ID == AUTO_ROWS_AFTER:
                for row in auto_rows:
                    self._group.add(row)
        # Now that the Film profile list it fills exists (issue #91).
        self.profiles_row.refresh()
        if "adaptive_contrast" in self.tools:
            self.tools["adaptive_contrast"].on_measure_request = self._measure_adaptive_auto
        self._build_mode_switch()
        self.set_mode(self._stored_mode(), persist=False)
        # Both windows share one settings object, and the mode is ONE
        # setting: hear it when the other panel (or anything else) moves
        # it (issue #87 probe: the two windows followed it only after a
        # restart).
        if self._settings is not None:
            self._settings.listen(self._on_settings_changed)

    # --- Beginner / Expert (issue #87) ------------------------------------

    def _build_mode_switch(self):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        box.add_css_class("linked")
        box.set_valign(Gtk.Align.CENTER)
        self.mode_buttons = {}
        for mode in ADJUST_MODES:
            button = Gtk.ToggleButton(label=MODE_LABELS[mode])
            button.set_tooltip_text(MODE_TOOLTIPS[mode])
            set_accessible_label(button, f"{MODE_LABELS[mode]} adjustment controls")
            if self.mode_buttons:
                button.set_group(next(iter(self.mode_buttons.values())))
            button.connect("toggled", self._on_mode_toggled, mode)
            box.append(button)
            self.mode_buttons[mode] = button
        self._group.set_header_suffix(box)

    def _stored_mode(self):
        """The persisted mode; Expert when absent, unreadable or unknown."""
        if self._settings is None:
            return MODE_EXPERT
        try:
            mode = self._settings.get(MODE_SETTINGS_KEY, MODE_EXPERT)
        except Exception:
            return MODE_EXPERT
        return mode if mode in ADJUST_MODES else MODE_EXPERT

    def get_mode(self):
        """``"beginner"`` or ``"expert"``."""
        return self._mode

    def set_mode(self, mode, persist=True):
        """Show Beginner or Expert controls; ValueError on another value.

        View only: never emits "changed" and never alters ``get_recipe()``
        — hidden controls keep their values and still render. Writes the
        mode to the settings (when the panel has them) unless
        ``persist`` is False.
        """
        if mode not in ADJUST_MODES:
            raise ValueError(
                f"adjust mode must be one of {', '.join(ADJUST_MODES)}, got {mode!r}"
            )
        self._mode = mode
        self._mode_loading = True
        try:
            self.mode_buttons[mode].set_active(True)
        finally:
            self._mode_loading = False
        for tool in self.tools.values():
            tool.set_expert(mode == MODE_EXPERT)
        # Its results land in Curves and Colour balance, which only Expert
        # shows, so the row is Expert-only too (River, issue #86).
        self.restore_row.set_visible(mode == MODE_EXPERT)
        self.profiles_row.set_visible(mode == MODE_EXPERT)
        if persist and self._settings is not None:
            self._settings.set(MODE_SETTINGS_KEY, mode)

    def _on_mode_toggled(self, button, mode):
        if self._mode_loading or not button.get_active():
            return
        if mode != self._mode:
            self.set_mode(mode)

    def _on_settings_changed(self, key, value):
        """``adjust_mode`` moved somewhere else: follow it (issue #87).

        The Preview window and the Edit pane each hold a panel over the
        SAME settings object, so a toggle in one reaches the other here.
        View only — like any mode switch it never emits "changed" and
        never alters ``get_recipe()`` — and it does not write the setting
        back (``persist=False``), so one toggle is one save.
        """
        if key != MODE_SETTINGS_KEY or value not in ADJUST_MODES:
            return
        if value != self._mode:
            self.set_mode(value, persist=False)

    # --- recipe I/O -------------------------------------------------------

    def set_recipe(self, recipe):
        """Show ``recipe``; ValueError when an op is neither registered
        nor a tool's op. Never emits.

        An op in ``ops.REGISTRY`` whose id has no panel tool is kept
        in ``self._passthrough`` (issue #75 seam) instead of raising;
        ``get_recipe`` puts it back. Tools whose op is absent get
        ``set_params(None)`` (their off state). Every widget update
        runs under the tool's ``_loading`` guard, so no handler can
        echo a change back out.

        An ``Auto tone`` or ``Restore faded colour`` run still measuring
        is dropped before anything is shown: Undo, Redo, Paste and
        presets all land here, and a result measured for the settings
        they replace must not be written over them (PR #306 pre-review). Their own results never
        come through here; ``_on_measure_result`` uses the tools'
        ``set_params``.
        """
        passthrough = []
        for op in recipe.ops:
            if op["op"] in self.tools:
                continue
            if op["op"] in ops.REGISTRY:
                passthrough.append(copy.deepcopy(op))
            else:
                raise ValueError(f"no AdjustmentPanel tool for op {op['op']!r}")
        self._measure_cancel()
        self._source = recipe.source
        kind = (recipe.source or {}).get("kind")
        for tool in self.tools.values():
            # Tools whose starting values depend on the source kind
            # (the negative conversion, issue #88); never emits.
            set_kind = getattr(tool, "set_source_kind", None)
            if callable(set_kind):
                set_kind(kind)
        self._output = dict(recipe.output)
        self._colour = dict(recipe.colour)
        self._passthrough = passthrough
        present = {op["op"]: op for op in recipe.ops}
        for op_id, tool in self.tools.items():
            params = present.get(op_id)
            if params is None:
                tool.load_params(None)
            else:
                tool.load_params(
                    {
                        key: value
                        for key, value in params.items()
                        if key not in ("op", "v")
                    }
                )
        self._sync_histograms()

    def get_recipe(self):
        """NEW Recipe: ops in ops.CANONICAL_ORDER; source/output of set_recipe.

        Tool ops plus the passthrough ops set_recipe kept (issue #75
        seam), sorted into ``ops.CANONICAL_ORDER``.
        """
        ops_list = [
            op
            for op_id in ops.CANONICAL_ORDER
            if op_id in self.tools
            for op in [self.tools[op_id].get_op()]
            if op is not None
        ]
        ops_list.extend(copy.deepcopy(op) for op in self._passthrough)
        ops_list.sort(key=lambda op: ops.CANONICAL_ORDER.index(op["op"]))
        return Recipe(
            ops=ops_list, source=self._source, output=self._output, colour=self._colour
        )

    def apply_profile_ops(self, steps):
        """Set the tools a film profile covers, as ONE "changed" (issue #91).

        ``steps`` are recipe steps (``profile_files.get_profile_ops``);
        every other tool keeps its values. ValueError, with nothing
        changed, for a negative conversion on a grey file: like the
        ``Negative conversion`` switch, it needs a colour scan.
        """
        if self._single_band and any(op["op"] == ops.invert.ID for op in steps):
            raise ValueError(INVERT_SINGLE_BAND)
        for op in steps:
            self.tools[op["op"]].load_params(
                {key: value for key, value in op.items() if key not in ("op", "v")}
            )
        self._on_tool_changed()

    def _on_own_looks_changed(self, looks):
        self.tools[ops.film_look.ID].set_own_looks(looks)

    def passthrough_ops(self):
        """Deep copies of the kept registered ops (issue #75 seam).

        The ops ``set_recipe`` found in ``ops.REGISTRY`` but no panel
        tool owns; mutating the result never touches the panel.
        """
        return [copy.deepcopy(op) for op in self._passthrough]

    def has_tool(self, op_id):
        """True when a panel tool edits ``op_id``."""
        return op_id in self.tools

    def focus_tool(self, op_id):
        """Put the keyboard focus on ``op_id``'s tool; False when there is none.

        Grabs focus on the tool's first row so the enclosing
        ScrolledWindow scrolls to it, and marks that tool's rows with
        the ``guide-focus`` CSS class, removing it from every other
        tool's rows. In Beginner mode the focus goes to the tool's first
        SHOWN row; an Expert-only tool is marked but takes no focus
        (the guide never changes a setting, so it never flips the mode).
        """
        tool = self.tools.get(op_id)
        if tool is None:
            return False
        for other in self.tools.values():
            for row in other.rows:
                row.remove_css_class("guide-focus")
        for row in tool.rows:
            row.add_css_class("guide-focus")
        shown = [row for row in tool.rows if row.get_visible()]
        if shown:
            shown[0].grab_focus()
        return True

    def set_source_image(self, image, histogram=_COUNT_HERE):
        """Feed every histogram-bearing tool (a PIL image or None); never emits.

        Levels and Curves both draw a histogram of the same crop, and
        Selective colour computes its affected-area mask from it (issue
        #83); a tool without ``set_source_image`` is simply skipped. The
        image is also what ``Auto tone`` and ``Restore faded colour``
        measure (issues #79, #86): their buttons are enabled only while
        there is one, and a run measuring the previous image is dropped.

        By default Levels and Curves count ``image`` themselves, on the
        calling thread. A host that counts off the GTK thread passes
        ``histogram`` (``adjust.histogram(image)``, or None while the
        counts are not ready): every tool with ``set_source_histogram``
        then gets those counts instead of the image, and later counts
        arrive through :meth:`set_source_histogram` (issue #352).

        With a negative conversion on, Levels and Curves show no counts
        of ``image``: they stay empty until those of the converted
        picture are ready (issue #177).
        """
        self._source_image = image
        self._source_histogram = histogram
        self._stage_histograms.forget_source()
        self._is_histogram_converted = image is not None and self.is_conversion_on()
        cancelled = self._measure_cancel()
        if cancelled != "auto":
            self._sync_auto_rows()
        if cancelled != "restore":
            self._sync_restore_row()
        for tool in self.tools.values():
            take_counts = getattr(tool, "set_source_histogram", None)
            if callable(take_counts) and (
                histogram is not _COUNT_HERE or self._is_histogram_converted
            ):
                take_counts(None if self._is_histogram_converted else histogram)
                continue
            feed = getattr(tool, "set_source_image", None)
            if callable(feed):
                feed(image)
        self._sync_histograms()

    def set_source_histogram(self, histogram):
        """Show counts made off the GTK thread on Levels and Curves; never emits.

        ``histogram`` is ``adjust.histogram`` of the current source image,
        or None. Only the tools with ``set_source_histogram`` are fed; the
        source image itself is left as it is (issue #352). While they
        show a converted negative the counts are only kept, for when the
        conversion is switched off (issue #177).
        """
        self._source_histogram = histogram
        if not self._is_histogram_converted:
            self._show_histogram(histogram)

    def _show_histogram(self, histogram):
        """The same counts (or None) on every tool with a histogram."""
        for tool in self.tools.values():
            feed = getattr(tool, "set_source_histogram", None)
            if callable(feed):
                feed(histogram)

    # --- measuring a converted negative (issue #177) ----------------------

    def is_conversion_on(self):
        """True while ``Negative conversion`` changes the picture."""
        tool = self.tools.get("invert")
        return tool is not None and tool.get_op() is not None

    def _sync_histograms(self):
        """Have Levels and Curves show the picture they receive; never emits.

        With no negative conversion that stays the source image, whatever
        else is set. With one, it is the picture rendered up to each tool,
        so every change of the settings counts again, off this thread. The
        counts shown stay until the new ones arrive.
        """
        source = self._source_image
        if source is not None and self.is_conversion_on():
            self._is_histogram_converted = True
            self._stage_histograms.request_converted(
                source, self.get_recipe(), self._single_band
            )
            return
        self._stage_histograms.cancel()
        if not self._is_histogram_converted:
            return
        self._is_histogram_converted = False
        if source is not None and self._source_histogram is _COUNT_HERE:
            self._stage_histograms.request_source(source)
        else:
            self._show_histogram(None if source is None else self._source_histogram)

    def _show_stage_counts(self, counts):
        """Main thread: the newest counts, by op id, or None when they failed."""
        if counts is None:
            self._show_histogram(None)
            return
        for op_id, histogram in counts.items():
            self.tools[op_id].set_source_histogram(histogram)

    def set_single_band(self, single_band):
        """Tell the tools the file has ONE grey channel; never emits.

        ``studio.render`` keeps an ``L`` file grey, so per-channel
        values cannot render there. Tools with ``set_single_band`` lock
        their per-channel controls while it is True (issue #78 review),
        and ``Auto tone`` then measures the luma and writes master
        values only (issue #79). ``Restore faded colour`` is greyed out
        there: a grey file has no colour to restore (issue #86). A run
        measuring under the old state is dropped.
        """
        self._single_band = bool(single_band)
        if self._measure_cancel() != "restore":
            self._sync_restore_row()
        for tool in self.tools.values():
            lock = getattr(tool, "set_single_band", None)
            if callable(lock):
                lock(bool(single_band))
        self._sync_histograms()

    def show_clipping(self):
        """True while the Levels card's ``Show clipping`` toggle is on."""
        levels_tool = self.tools.get("levels")
        return bool(levels_tool is not None and levels_tool.show_clipping())

    def show_affected_area(self):
        """True while Selective colour's ``Show affected area`` is on."""
        tool = self.tools.get("selective_color")
        return bool(tool is not None and tool.show_affected_area())

    def live_view(self, recipe=None):
        """What the live-preview worker draws for a result, or None (issue #295).

        Call it on the GTK thread when requesting a render of ``recipe``
        (default: :meth:`get_recipe`) and pass it as the request's
        ``view``. While Selective colour's ``Show affected area`` is on it
        is that tool's mask drawing (a snapshot of the crop, the values,
        the range and ``recipe``); while only ``Show clipping`` is on it
        marks the clipped pixels; otherwise None. The callable touches no
        widget, so it runs on the worker and the GTK thread only makes the
        texture.
        """
        if self.show_affected_area():
            if recipe is None:
                recipe = self.get_recipe()
            return self.tools["selective_color"].affected_area_view(recipe)
        if self.show_clipping():
            return ops.levels.overlay_clipping
        return None

    def decorate_live_result(self, image, shown=None):
        """What a page should DISPLAY for a live render ``image``.

        ``shown`` is what the worker already drew for it from
        :meth:`live_view` (issue #295); when given, it is returned as it
        is and nothing is drawn here. Without it:

        ``image`` itself; or, while Selective colour's ``Show affected
        area`` is on, a NEW grey image of the selected colour range's
        weight (issue #83), which takes precedence; or a NEW image with
        the clipped pixels marked while ``Show clipping`` is on (issue
        #77). Display only: the recipe, the render and every saved file
        are unaffected.

        Every page calls this on the main thread for each live result, so
        it also passes the engines the render recorded (the image's
        ``info[ops.ENGINES_INFO_KEY]``) to each tool with
        ``set_live_engines`` — a label then names the engine that ran,
        not one guessed in advance (issue #85 review).
        """
        if image is None:
            return image
        engines = image.info.get(ops.ENGINES_INFO_KEY) or {}
        for tool in self.tools.values():
            report = getattr(tool, "set_live_engines", None)
            if callable(report):
                report(engines)
        if self.show_affected_area():
            if shown is not None:
                return shown
            return self.live_view()(image)
        if not self.show_clipping():
            return image
        return shown if shown is not None else ops.levels.overlay_clipping(image)

    def apply_local_contrast_check(self, available):
        """Pass the startup check's answer to Adaptive contrast; never emits (issue #180)."""
        self.tools["adaptive_contrast"].apply_local_contrast_check(available)

    def set_pick_handler(self, handler):
        """Route every tool's pipette toggle to ``handler(kind_or_None)`` (issue #80).

        The page owns the canvas, so it arms the pick; the panel only
        forwards the request. None disconnects every pipette.
        """
        for tool in self.tools.values():
            tool.on_pick_request = handler

    def show_armed(self, kind):
        """Show ``kind``'s pipette on and every other off (None: all off); never emits."""
        for tool in self.tools.values():
            tool.show_armed(kind)

    def set_description(self, text):
        """The group's description line."""
        self._group.set_description(text)

    def set_editable(self, editable):
        """Grey every adjustment out (no exposure selected; plan §2.6).

        Greys the boxes that hold the rows, not the panel or its group,
        so the ``Beginner`` / ``Expert`` switch in the group header stays
        usable with no exposure selected (Luz, PR #166 review). The rows'
        own sensitivity (a tool greying a row while it is off) is left
        alone, so it is still right when the panel is editable again.
        """
        self._editable = bool(editable)
        for holder in self._row_holders():
            holder.set_sensitive(self._editable)

    def is_editable(self):
        """False while :meth:`set_editable` has the adjustments greyed out."""
        return self._editable

    def _row_holders(self):
        """The group's boxes that hold the Auto tone and tool rows, once each."""
        rows = [self.auto_row, self.auto_style_row, self.auto_cast_row]
        for tool in self.tools.values():
            rows.extend(tool.rows)
        holders = []
        for row in rows:
            parent = row.get_parent()
            if parent is not None and parent not in holders:
                holders.append(parent)
        return holders

    # --- Auto tone (issue #79) -------------------------------------------

    def _build_auto_rows(self):
        """Build the ``Auto tone`` row (button) plus its style and cast choices."""
        self.auto_row = Adw.ActionRow(title=AUTO_ROW_TITLE)
        self.auto_button = Gtk.Button(label=AUTO_BUTTON_LABEL)
        self.auto_button.set_valign(Gtk.Align.CENTER)
        set_accessible_label(self.auto_button, "Auto tone: set levels and curves")
        self.auto_button.connect("clicked", lambda _button: self.apply_auto_tone())
        self.auto_row.add_suffix(self.auto_button)

        self.auto_style_row = Adw.ComboRow(
            title=AUTO_STYLE_TITLE,
            model=Gtk.StringList.new(
                [auto.PRESETS[key]["label"] for key in AUTO_PRESET_IDS]
            ),
        )
        self.auto_style_row.set_selected(AUTO_PRESET_IDS.index(auto.DEFAULT_PRESET))
        self.auto_style_row.set_tooltip_text(AUTO_STYLE_TOOLTIP)

        self.auto_cast_row = Adw.ComboRow(
            title=AUTO_CAST_TITLE,
            model=Gtk.StringList.new(
                [auto.CAST_METHODS[key] for key in AUTO_CAST_IDS]
            ),
        )
        self.auto_cast_row.set_selected(AUTO_CAST_IDS.index(auto.DEFAULT_CAST))
        self.auto_cast_row.set_tooltip_text(AUTO_CAST_TOOLTIP)

        # The choices only shape the NEXT Auto tone click: never a
        # recipe change, so they emit nothing. __init__ places the rows
        # (after AUTO_ROWS_AFTER's tool).

    def _sync_measure_buttons(self):
        """Both measuring buttons: usable with a source and no run in flight.

        ``Restore`` also needs colour: on a one-channel grey file it is
        insensitive and its tooltip says why. While a measurement runs,
        both buttons are insensitive (one measurement at a time).
        """
        has_source = self._source_image is not None
        sync_source_button(
            self.auto_button, has_source, AUTO_TOOLTIP, AUTO_NO_SOURCE_TOOLTIP
        )
        sync_source_button(
            self.restore_button,
            has_source and not self._single_band,
            RESTORE_TOOLTIP,
            RESTORE_SINGLE_BAND_TOOLTIP if has_source else RESTORE_NO_SOURCE_TOOLTIP,
        )
        if self._measuring is not None:
            self.auto_button.set_sensitive(False)
            self.restore_button.set_sensitive(False)

    def _sync_auto_rows(self, subtitle=None):
        has_source = self._source_image is not None
        self._sync_measure_buttons()
        if subtitle is None:
            subtitle = AUTO_ROW_SUBTITLE if has_source else AUTO_NO_SOURCE_TOOLTIP
        self.auto_row.set_subtitle(subtitle)

    def apply_auto_tone(self):
        """Measure the source image off-thread; True when the run is well.

        Measures the source through the current recipe's ops before
        ``levels`` (``studio.auto.auto_tone_for_recipe``) at FULL
        resolution on a worker thread — the 1200 px copy this used to
        measure clipped 0.7–0.9 % at each end of the saved file against
        the 0.1 % the tooltip promises (issue #79's probe) — then loads
        the result into the Levels and Curves tools (whose
        ``set_params`` never emit) and emits "changed" exactly ONCE on
        the main thread: one undo step.

        While a run measures, the button (and ``Restore``, issue #86:
        one measurement at a time) is insensitive and the row reads
        :data:`AUTO_MEASURING_SUBTITLE`. A run whose image or
        settings changed while it measured is dropped
        (:data:`AUTO_CANCELLED_SUBTITLE`), and a result that is entirely
        identity writes nothing (:data:`AUTO_NOTHING_SUBTITLE`), so
        Auto never clears the levels or a curve already there. With no
        source image nothing happens; a measurement that fails is
        reported in the row's subtitle (:data:`AUTO_FAILED_SUBTITLE`)
        and changes nothing.

        True when a measurement started and — with the synchronous test
        seams — finished without error. Off-thread the answer is True as
        soon as the run starts, and a later failure shows in the row.
        """
        if self._source_image is None:
            return False
        self._measure_cancel()
        try:
            preset = AUTO_PRESET_IDS[self.auto_style_row.get_selected()]
            cast = AUTO_CAST_IDS[self.auto_cast_row.get_selected()]
            recipe = Recipe.from_dict(self.get_recipe().to_dict())
        except ValueError as exc:
            self._sync_auto_rows(AUTO_FAILED_SUBTITLE.format(message=exc))
            return False
        source = self._source_image
        single_band = self._single_band

        def job():
            return auto.auto_tone_for_recipe(
                source, recipe, cast=cast, preset=preset, single_band=single_band
            )

        return self._start_measure("auto", job)

    def _apply_auto_result(self, result):
        """A finished Auto tone run, on the main thread."""
        if not auto.to_ops(result):
            # Nothing to write — a single-colour or pure black-and-white
            # image (issue #79). Say so and leave every setting alone.
            self._sync_auto_rows(AUTO_NOTHING_SUBTITLE)
            return
        self.tools["levels"].set_params(result["levels"])
        self.tools["curves"].set_params(result["curves"])
        self._sync_auto_rows()
        self._sync_histograms()
        self.emit("changed")

    # --- Restore faded colour (issue #86) ---------------------------------

    def _build_restore_row(self):
        """The ``Restore faded colour`` row: a button, like Auto tone's."""
        self.restore_row = Adw.ActionRow(title=RESTORE_ROW_TITLE)
        self.restore_button = Gtk.Button(label=RESTORE_BUTTON_LABEL)
        self.restore_button.set_valign(Gtk.Align.CENTER)
        set_accessible_label(
            self.restore_button,
            "Restore faded colour: set curves and saturation, and colour balance to neutral",
        )
        self.restore_button.connect(
            "clicked", lambda _button: self.apply_restore_faded()
        )
        self.restore_row.add_suffix(self.restore_button)
        # __init__ places the row (right above RESTORE_ROW_BEFORE's tool).
        self._sync_restore_row()

    def _sync_restore_row(self, subtitle=None):
        self._sync_measure_buttons()
        if subtitle is None:
            if self._source_image is None:
                subtitle = RESTORE_NO_SOURCE_TOOLTIP
            elif self._single_band:
                subtitle = RESTORE_SINGLE_BAND_TOOLTIP
            else:
                subtitle = RESTORE_ROW_SUBTITLE
        self.restore_row.set_subtitle(subtitle)

    def apply_restore_faded(self):
        """Measure the source off-thread for faded-colour restoration.

        The ``Auto tone`` rules, for the restoration (issue #86): the
        source is measured through the current recipe's ops before
        ``curves`` (``studio.auto.restore_faded_for_recipe``) at full
        resolution on the worker thread, and the result — the R/G/B
        curves (the master curve kept), the colour balance and the
        saturation — is loaded into those tools (whose ``set_params``
        never emit) with exactly ONE "changed" on the main thread: one
        undo step. The values are ordinary settings, visible and
        editable in their tools.

        While it measures, both measuring buttons are insensitive and
        the row reads :data:`AUTO_MEASURING_SUBTITLE`. A run whose image
        or settings changed meanwhile is dropped
        (:data:`RESTORE_CANCELLED_SUBTITLE`); a result that changes
        nothing writes nothing (:data:`RESTORE_NOTHING_SUBTITLE`); a
        failure is reported (:data:`RESTORE_FAILED_SUBTITLE`) and
        changes nothing. Without a source image, or on a one-channel
        grey file (no colour to restore), nothing happens.

        True when a measurement started and — with the synchronous test
        seams — finished without error.
        """
        if self._source_image is None or self._single_band:
            return False
        self._measure_cancel()
        try:
            recipe = Recipe.from_dict(self.get_recipe().to_dict())
        except ValueError as exc:
            self._sync_restore_row(RESTORE_FAILED_SUBTITLE.format(message=exc))
            return False
        source = self._source_image

        def job():
            return auto.restore_faded_for_recipe(source, recipe)

        return self._start_measure("restore", job)

    def _apply_restore_result(self, result):
        """A finished restoration run, on the main thread."""
        if auto.restore_is_identity(result):
            # Nothing faded to restore: leave every setting alone.
            self._sync_restore_row(RESTORE_NOTHING_SUBTITLE)
            return
        for op_id in ("curves", "color_balance", "saturation"):
            # load_params, so the number fields show the values too (#87).
            self.tools[op_id].load_params(result[op_id])
        self._sync_restore_row()
        self._sync_histograms()
        self.emit("changed")

    # --- Adaptive contrast's Auto on a converted negative (issue #177) ---

    def _measure_adaptive_auto(self):
        """Measure what Adaptive contrast receives; False when it is the source.

        The tool asks this when its ``Auto`` is clicked. With no negative
        conversion the tool measures the source image itself, as before.
        With one, the picture rendered through the ops before
        ``adaptive_contrast`` is measured at full resolution by the
        ``Auto tone`` rules: off-thread, dropped when the image or the
        settings change, and ONE "changed" when it is done.
        """
        if self._source_image is None or not self.is_conversion_on():
            return False
        self._measure_cancel()
        source = self._source_image
        single_band = self._single_band
        recipe = Recipe.from_dict(self.get_recipe().to_dict())

        def job():
            picture = source.convert("L") if single_band else source
            return adaptive_contrast.suggest_params(
                auto.measurement_image(picture, recipe, before=adaptive_contrast.ID)
            )

        self._start_measure("adaptive", job)
        return True

    # --- the shared measuring run (issues #79, #86, #177) ---------------

    def _start_measure(self, kind, job):
        """Run ``job`` off-thread for ``kind`` ("auto", "restore", "adaptive")."""
        self._measuring = kind
        self._measure_outcome = True
        if kind == "auto":
            self._sync_auto_rows(AUTO_MEASURING_SUBTITLE)
        elif kind == "restore":
            self._sync_restore_row(AUTO_MEASURING_SUBTITLE)
        else:
            self._sync_measure_buttons()
            self.tools["adaptive_contrast"].start_measuring(AUTO_MEASURING_SUBTITLE)
        self._auto_runner.request(job)
        return self._measure_outcome

    def _on_measure_result(self, result):
        """A finished measurement, delivered on the main thread.

        The runner delivers only the latest run's result, so
        ``_measuring`` still names the control that started it.
        """
        kind = self._measuring
        self._measuring = None
        self._measure_outcome = True
        if kind == "restore":
            self._apply_restore_result(result)
        elif kind == "adaptive":
            self._sync_measure_buttons()
            self.tools["adaptive_contrast"].stop_measuring()
            self.tools["adaptive_contrast"].apply_suggestion(result)
        else:
            self._apply_auto_result(result)

    def _on_measure_error(self, message):
        """A failed measurement, delivered on the main thread: change nothing."""
        kind = self._measuring
        self._measuring = None
        self._measure_outcome = False
        if kind == "restore":
            self._sync_restore_row(RESTORE_FAILED_SUBTITLE.format(message=message))
        elif kind == "adaptive":
            self._sync_measure_buttons()
            self.tools["adaptive_contrast"].stop_measuring(
                ADAPTIVE_FAILED_SUBTITLE.format(message=message)
            )
        else:
            self._sync_auto_rows(AUTO_FAILED_SUBTITLE.format(message=message))

    def _measure_cancel(self):
        """Drop a run in flight; the kind cancelled (see ``_measuring``) or None.

        Called whenever the image or its settings change (issues #79,
        #86): a measurement taken for settings that no longer hold must
        not overwrite them. The cancelled control's row says so.
        """
        cancelled = self._measuring
        self._measuring = None
        self._auto_runner.cancel()
        if cancelled == "auto":
            self._sync_auto_rows(AUTO_CANCELLED_SUBTITLE)
        elif cancelled == "restore":
            self._sync_restore_row(RESTORE_CANCELLED_SUBTITLE)
        elif cancelled == "adaptive":
            self._sync_measure_buttons()
            self.tools["adaptive_contrast"].stop_measuring(ADAPTIVE_CANCELLED_SUBTITLE)
        return cancelled

    # --- wiring -----------------------------------------------------------

    def _on_tool_changed(self):
        self._measure_cancel()
        self._sync_histograms()
        self.emit("changed")

    def _on_tool_view_changed(self):
        self.emit("view-changed")
