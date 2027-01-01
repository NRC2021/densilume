"""Shared "Recovery" settings group for the Convert and Queue pages.

Exposes the issue-2 recovery knobs (max retries, backoff,
per-adapter timeout) and turns them into the options dict consumed
by ``studio.adapters.recovery.run_with_recovery``. Built once per
page; ``get_options()`` is read on the GTK main thread when a run
starts, never from a worker thread.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk

from ..adapters.recovery import (
    DEFAULT_BACKOFF_SECONDS,
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SECONDS,
)
from . import kit


def make_recovery_group():
    """Build the Recovery preferences group.

    Returns ``(group, get_options)``; ``get_options()`` returns the
    options dict for ``run_with_recovery()``:
    ``{"max_retries": int, "retry_backoff": float, "timeout": int}``.
    """
    group = Adw.PreferencesGroup(
        title="Recovery",
        description="Retry a failed converter run before giving up on it.",
    )

    retries_row = Adw.ActionRow(
        title="Max retries",
        subtitle="Retries after a failed attempt (0 = try once)",
    )
    retries = kit.leave_wheel_to_pane(Gtk.SpinButton.new_with_range(0, 5, 1))
    retries.set_value(DEFAULT_MAX_RETRIES)
    retries.set_valign(Gtk.Align.CENTER)
    retries_row.add_suffix(retries)
    group.add(retries_row)

    backoff_row = Adw.ActionRow(
        title="Retry backoff (seconds)",
        subtitle="Wait before the first retry; doubles each retry (max 30)",
    )
    backoff = kit.leave_wheel_to_pane(Gtk.SpinButton.new_with_range(0.0, 30.0, 0.5))
    backoff.set_digits(1)
    backoff.set_value(DEFAULT_BACKOFF_SECONDS)
    backoff.set_valign(Gtk.Align.CENTER)
    backoff_row.add_suffix(backoff)
    group.add(backoff_row)

    timeout_row = Adw.ActionRow(
        title="Timeout per adapter (seconds)",
        subtitle="Tool runs longer than this are stopped and retried",
    )
    timeout = kit.leave_wheel_to_pane(Gtk.SpinButton.new_with_range(60, 3600, 30))
    timeout.set_value(DEFAULT_TIMEOUT_SECONDS)
    timeout.set_valign(Gtk.Align.CENTER)
    timeout_row.add_suffix(timeout)
    group.add(timeout_row)

    def get_options():
        return {
            "max_retries": int(retries.get_value_as_int()),
            "retry_backoff": round(float(backoff.get_value()), 1),
            "timeout": int(timeout.get_value_as_int()),
        }

    return group, get_options
