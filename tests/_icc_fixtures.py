"""ICC profiles made with the standard library, for issue #108's tests.

Neither CI nor every computer has an Adobe RGB file, and LittleCMS can
only make sRGB. An RGB profile of this kind is three primaries and one
gamma, so the tests write their own.

Issue: https://github.com/NRC2021/densilume/issues/108

Run from the repo root:

    python3 -m unittest tests.test_icc_convert -v
"""

import struct

#: Adobe RGB (1998)'s red, green and blue, adapted to the D50 white of ICC.
ADOBE_PRIMARIES = (
    (0.60974, 0.31111, 0.01947),
    (0.20528, 0.62567, 0.06087),
    (0.14919, 0.06322, 0.74457),
)
#: Its gamma, 563/256.
ADOBE_GAMMA = 563 / 256


def _pad(body):
    return body + b"\0" * (-len(body) % 4)


def _xyz(values):
    return b"XYZ " + b"\0" * 4 + b"".join(
        struct.pack(">i", round(value * 65536)) for value in values
    )


def make_rgb_profile(name="Test Adobe RGB", primaries=ADOBE_PRIMARIES, gamma=ADOBE_GAMMA):
    """The bytes of an ICC v2 RGB display profile."""
    white = (0.9642, 1.0, 0.8249)
    text = name.encode("ascii") + b"\0"
    curve = b"curv" + b"\0" * 4 + struct.pack(">IH", 1, round(gamma * 256))
    red, green, blue = primaries
    tags = [
        (b"desc", b"desc" + b"\0" * 4 + struct.pack(">I", len(text)) + text + b"\0" * 78),
        (b"cprt", b"text" + b"\0" * 4 + b"No copyright\0"),
        (b"wtpt", _xyz(white)),
        (b"rXYZ", _xyz(red)), (b"gXYZ", _xyz(green)), (b"bXYZ", _xyz(blue)),
        (b"rTRC", curve), (b"gTRC", curve), (b"bTRC", curve),
    ]
    offset = 128 + 4 + 12 * len(tags)
    table, data = struct.pack(">I", len(tags)), b""
    for signature, body in tags:
        table += signature + struct.pack(">II", offset + len(data), len(body))
        data += _pad(body)
    header = (
        struct.pack(">I", offset + len(data)) + b"\0" * 4
        + struct.pack(">I", 0x02100000) + b"mntr" + b"RGB " + b"XYZ "
        + b"\0" * 12 + b"acsp" + b"\0" * 28 + _xyz(white)[8:] + b"\0" * 48
    )
    return header + table + data
