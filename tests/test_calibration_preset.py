"""Issue #218 — Calibration's Save darktable XMP preset stores the measured Dmin.

Save looked for ``darktable:iop_params``, which the installed negadoctor
template does not have (it uses ``darktable:params``), so it always
failed. Past that check it would only have written the measured Dmin
into a comment, leaving darktable's negadoctor settings on the
template's Dmin.

``NegadoctorXmpTests`` are pure (no display): they splice Dmin into a
synthetic template in the installed file's layout (hex
``darktable:params``, negadoctor modversion 2, 76-byte struct: int32
film_stock then Dmin[4] ...) and pin that layout.
``CalibrationSaveTests`` drive the real pane's Save button with
``Path.home()`` pointed at a scratch folder; they never read the
user's installed template. The template sits in the converter-tools
folder from before the rename, as on an existing install, and the
measured preset goes to the new tools folder (issue #420).

Issue: https://github.com/NRC2021/densilume/issues/218

Run from the repo root:

    python3 -m unittest tests.test_calibration_preset -v
"""

import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import negadoctor_xmp  # noqa: E402
from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

# The installed negadoctor_color_base.xmp's params, in its layout: film
# stock 1 (colour), Dmin 0.2105 / 0.2318 / 0.2643 (+ unused 1.0),
# wb_high, wb_low, D_max, offset, black, gamma, soft_clip, exposure.
TEMPLATE_VALUES = (
    1,
    0.21051649749279022, 0.2317766398191452, 0.2642522156238556, 1.0,
    1.0, 1.0, 1.0, 0.0,
    1.0, 1.0, 1.0, 0.0,
    1.6, -0.05, 0.0755, 4.0, 0.75, 0.9245,
)
TEMPLATE_PARAMS_HEX = struct.pack("<i18f", *TEMPLATE_VALUES).hex()

BLENDOP_HEX = "00000000030000001800000000000000ffffffff00000000"


def template_xml(params_hex=TEMPLATE_PARAMS_HEX, operation="negadoctor",
                 modversion="2"):
    return (
        '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 4.4.0-Exiv2">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:xmp="http://ns.adobe.com/xap/1.0/"\n'
        '    xmlns:darktable="http://darktable.sf.net/"\n'
        '    darktable:xmp_version="4"\n'
        '    darktable:history_end="1"\n'
        '    darktable:version_name="negadoctor trial">\n'
        '   <darktable:history>\n'
        '    <rdf:Seq>\n'
        '     <rdf:li\n'
        '      darktable:num="0"\n'
        f'      darktable:operation="{operation}"\n'
        '      darktable:enabled="1"\n'
        f'      darktable:modversion="{modversion}"\n'
        f'      darktable:params="{params_hex}"\n'
        '      darktable:multi_name=""\n'
        '      darktable:blendop_version="14"\n'
        f'      darktable:blendop_params="{BLENDOP_HEX}"/>\n'
        '    </rdf:Seq>\n'
        '   </darktable:history>\n'
        '  </rdf:Description>\n'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>\n'
        '<?xpacket end="w"?>\n'
    )


def f32(v):
    return struct.unpack("<f", struct.pack("<f", v))[0]


MEASURED = (0.183421, 0.207893, 0.251178)


class NegadoctorXmpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dsl218_", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.template = self.tmp / "negadoctor_color_base.xmp"
        self.template.write_text(template_xml(), encoding="utf-8")

    def test_layout_reads_template_dmin(self):
        (dmin,) = negadoctor_xmp.read_dmin(template_xml())
        self.assertEqual(dmin, tuple(f32(v) for v in TEMPLATE_VALUES[1:4]))
        self.assertEqual(negadoctor_xmp.PARAMS_SIZE, 76)

    def test_save_writes_measured_dmin_and_keeps_everything_else(self):
        before = self.template.read_bytes()
        out = self.tmp / "negadoctor_measured.xmp"
        stored = negadoctor_xmp.save_measured_preset(self.template, out, MEASURED)

        expected = tuple(f32(v) for v in MEASURED)
        self.assertEqual(stored, expected)
        text = out.read_text(encoding="utf-8")
        self.assertEqual(negadoctor_xmp.read_dmin(text), [expected])
        # Only the three Dmin floats changed in the params ...
        new_hex = text.split('darktable:params="')[1].split('"')[0]
        new_values = struct.unpack("<i18f", bytes.fromhex(new_hex))
        old_values = struct.unpack("<i18f", bytes.fromhex(TEMPLATE_PARAMS_HEX))
        self.assertEqual(new_values[1:4], expected)
        self.assertEqual(new_values[0], old_values[0])
        self.assertEqual(new_values[4:], old_values[4:])
        # ... and nothing else in the file.
        self.assertEqual(
            text.replace(new_hex, TEMPLATE_PARAMS_HEX), template_xml()
        )
        self.assertNotIn("<!--", text)
        # The template is untouched.
        self.assertEqual(self.template.read_bytes(), before)

    def test_template_without_negadoctor_entry_writes_nothing(self):
        self.template.write_text(template_xml(operation="exposure"))
        out = self.tmp / "negadoctor_measured.xmp"
        with self.assertRaisesRegex(ValueError, "no negadoctor entry"):
            negadoctor_xmp.save_measured_preset(self.template, out, MEASURED)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()),
                         ["negadoctor_color_base.xmp"])

    def test_unknown_layout_is_refused(self):
        cases = {
            "version": template_xml(modversion="3"),
            "bytes": template_xml(params_hex=TEMPLATE_PARAMS_HEX[:-8]),
            "compressed": template_xml(params_hex="gz12eJxjYGBgAAAABAAB"),
            "hex": template_xml(params_hex="zz" + TEMPLATE_PARAMS_HEX[2:]),
        }
        for name, xml in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    negadoctor_xmp.set_dmin(xml, MEASURED)

    def test_bad_dmin_is_refused(self):
        for bad in [(0.2, 0.2), (0.2, 0.0, 0.2), (0.2, float("nan"), 0.2),
                    (-0.1, 0.2, 0.2), ("a", 0.2, 0.2)]:
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    negadoctor_xmp.set_dmin(template_xml(), bad)

    def test_refuses_to_write_over_template(self):
        with self.assertRaises(ValueError):
            negadoctor_xmp.save_measured_preset(
                self.template, self.template, MEASURED
            )
        self.assertEqual(self.template.read_text(encoding="utf-8"),
                         template_xml())


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

if GTK_AVAILABLE:
    from studio.ui.calibration_page import CalibrationPage


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class CalibrationSaveTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="dsl218_home_",
                                          dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.home, True)
        # The tools folder an existing install has, from before the rename,
        # and the new one the measured preset goes to (issue #420).
        self.xmp_dir = self.home / ".local" / "opt" / "densilume" / "share" / "xmp"
        self.xmp_dir.mkdir(parents=True)
        self.new_xmp_dir = self.home / ".local" / "opt" / "lumenosity" / "share" / "xmp"
        self.template = self.xmp_dir / "negadoctor_color_base.xmp"
        patcher = mock.patch.object(Path, "home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.page = CalibrationPage()
        self.page._measured_dmin = MEASURED

    def _saved(self):
        return sorted(self.new_xmp_dir.glob("negadoctor_measured_*.xmp"))

    def test_save_stores_measured_dmin_and_reports_success(self):
        self.template.write_text(template_xml(), encoding="utf-8")
        self.page._save_button.emit("clicked")

        saved = self._saved()
        self.assertEqual(len(saved), 1)
        dmin = negadoctor_xmp.read_dmin(saved[0].read_text(encoding="utf-8"))
        self.assertEqual(dmin, [tuple(f32(v) for v in MEASURED)])
        label = self.page._preset_label.get_text()
        self.assertTrue(label.startswith(f"Saved: {saved[0]}"), label)
        self.assertIn("Dmin: (0.183421, 0.207893, 0.251178)", label)
        # Nothing new in the old tools folder (issue #420).
        self.assertEqual(sorted(p.name for p in self.xmp_dir.iterdir()),
                         ["negadoctor_color_base.xmp"])

    def test_template_without_negadoctor_gives_error_and_no_file(self):
        self.template.write_text(template_xml(operation="exposure"),
                                 encoding="utf-8")
        self.page._save_button.emit("clicked")

        self.assertEqual(self._saved(), [])
        self.assertEqual(sorted(p.name for p in self.xmp_dir.iterdir()),
                         ["negadoctor_color_base.xmp"])
        [banner] = harness.banner_texts(self.page)
        self.assertIn("Save failed", banner)
        self.assertIn("no negadoctor entry", banner)
        self.assertFalse(any("Saved:" in t for t in harness.visible_texts(self.page)))


if __name__ == "__main__":
    unittest.main()
