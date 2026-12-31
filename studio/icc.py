"""ICC profile handling for Densilume Studio (issues #4 and #108).

Resolves the export profile choices (sRGB, Adobe RGB, ProPhoto, custom
file) to validated ICC bytes, converts pictures from one profile to
another, and embeds the matching profile into exported images.

Converting (issue #108) is LittleCMS's work, through Pillow's
``ImageCms``: :func:`convert_image` for a picture in memory,
:func:`convert_icc_profile` for an archived TIFF. A conversion that
can't be done is refused with a reason; a profile is never attached to
numbers that weren't converted to it. ``ImageCms`` holds 8 bits per
channel, so only 8-bit pictures are converted.

Reuse-first (ADR-0003/0005): named profiles come from ICC files already
on this system — ``/usr/share/color/icc`` ships Adobe RGB, ProPhoto and
sRGB profiles — with a user-local override directory searched first:
``~/.local/opt/densilume/share/icc/``. When no sRGB file is
found anywhere, PIL's LittleCMS binding synthesizes a standard sRGB
profile, so the default choice is always available. Adobe RGB and
ProPhoto honestly drop out of the list on systems without their files
(same philosophy as unavailable converter adapters — the app never
claims capabilities the machine cannot deliver).

This module never imports GTK so it stays headless-testable.
"""

import functools
import hashlib
import io
import os
from pathlib import Path
from typing import Optional

#: Named profile choices and where their files may live. The first
#: filename found (searching :func:`profile_search_dirs` in order) wins.
NAMED_PROFILES = {
    "srgb": {
        "label": "sRGB",
        "filenames": [
            "sRGB2014.icc",
            "sRGB-v4.icc",
            "sRGB.icc",
        ],
        "builtin_fallback": True,
    },
    "adobe_rgb": {
        "label": "Adobe RGB (1998)",
        "filenames": [
            "compatibleWithAdobeRGB1998.icc",
            "AdobeCompat-v4.icc",
            "AdobeCompat-v2.icc",
            "colord/AdobeRGB1998.icc",
        ],
    },
    "prophoto": {
        "label": "ProPhoto (ROMM RGB)",
        "filenames": [
            "ProPhoto-RGB.icc",
            "ISO22028-2_ROMM-RGB.icc",
            "ProPhoto-v4.icc",
            "colord/ProPhotoRGB.icc",
        ],
    },
}

#: The named profiles a recipe's numbers can be in while it is edited
#: (issue #108). ProPhoto is left out until editing works in 16 bits: it
#: is so wide that 8-bit steps in it show.
WORKING_SPACES = ("srgb", "adobe_rgb")

DEFAULT_INTENT = "relative_bpc"

#: Rendering intents: what happens to colours the target can't hold.
#: id -> (label, the ICC intent number, LittleCMS flags). 0x2000 is
#: black-point compensation; ``ImageCms.Flags`` needs Pillow 10.3, and
#: Ubuntu 24.04 ships 10.2.
INTENTS = {
    "perceptual": ("Perceptual", 0, 0),
    "relative_bpc": ("Relative colorimetric + black-point compensation", 1, 0x2000),
    "saturation": ("Saturation", 2, 0),
    "absolute": ("Absolute colorimetric", 3, 0),
}

#: The colour space a profile must have for a picture of each mode.
_MODE_SPACES = {"RGB": "RGB", "RGBA": "RGB", "L": "GRAY", "CMYK": "CMYK"}

CUSTOM_CHOICE = "custom"
CUSTOM_LABEL = "Custom profile file"


def profile_search_dirs():
    """Directories searched for named profile files, in priority order."""
    return [
        Path.home() / ".local" / "opt" / "densilume" / "share" / "icc",
        Path("/usr/share/color/icc"),
        Path("/usr/local/share/color/icc"),
    ]


def builtin_srgb_bytes() -> bytes:
    """A standard sRGB profile synthesized by LittleCMS (Pillow)."""
    from PIL import ImageCms

    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def find_profile_file(choice: str) -> Optional[Path]:
    """First existing file for a named choice, or None."""
    spec = NAMED_PROFILES.get(choice)
    if not spec:
        return None
    for directory in profile_search_dirs():
        for name in spec["filenames"]:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    return None


def available_choices():
    """Profile ids selectable right now, in UI order.

    sRGB is always present (built-in fallback); other named profiles
    require their file; custom is always offered.
    """
    ids = []
    for choice, spec in NAMED_PROFILES.items():
        if spec.get("builtin_fallback") or find_profile_file(choice):
            ids.append(choice)
    ids.append(CUSTOM_CHOICE)
    return ids


def available_working_spaces():
    """The :data:`WORKING_SPACES` whose profile is on this computer, in UI order."""
    return [choice for choice in WORKING_SPACES if choice in available_choices()]


def get_working_space(settings) -> str:
    """The working space for new edits and scans (the ``working_space`` setting).

    sRGB without ``settings``, and while the chosen profile is not on this
    computer: a recipe must not promise a profile its files can't carry.
    """
    choice = settings.get("working_space") if settings is not None else None
    return choice if choice in available_working_spaces() else "srgb"


def _validate_profile_bytes(data: bytes) -> str:
    """Parse ICC bytes with LittleCMS; returns the profile name.

    Raises on anything LittleCMS cannot read.
    """
    from PIL import ImageCms

    profile = ImageCms.ImageCmsProfile(io.BytesIO(data))
    return ImageCms.getProfileName(profile).strip()


def get_profile(choice: str, custom_path: Optional[str] = None) -> dict:
    """Resolve a profile choice to validated bytes and metadata.

    Never raises. Result keys: choice, label, description, source,
    available, error, bytes (None when unavailable).
    """
    if choice == CUSTOM_CHOICE:
        try:
            data = Path(custom_path).read_bytes()
        except (OSError, TypeError) as e:
            return {
                "choice": CUSTOM_CHOICE,
                "label": CUSTOM_LABEL,
                "description": None,
                "source": str(custom_path) if custom_path else None,
                "available": False,
                "error": f"custom profile file unreadable: {e}",
                "bytes": None,
            }
        try:
            description = _validate_profile_bytes(data)
        except Exception as e:
            return {
                "choice": CUSTOM_CHOICE,
                "label": CUSTOM_LABEL,
                "description": None,
                "source": str(custom_path),
                "available": False,
                "error": f"not a valid ICC profile: {e}",
                "bytes": None,
            }
        return {
            "choice": CUSTOM_CHOICE,
            "label": CUSTOM_LABEL,
            "description": description,
            "source": str(custom_path),
            "available": True,
            "error": None,
            "bytes": data,
        }

    spec = NAMED_PROFILES.get(choice)
    if not spec:
        return {
            "choice": choice,
            "label": choice,
            "description": None,
            "source": None,
            "available": False,
            "error": f"unknown profile choice {choice!r}",
            "bytes": None,
        }

    found = find_profile_file(choice)
    if found is not None:
        try:
            data = found.read_bytes()
            description = _validate_profile_bytes(data)
        except (OSError, ValueError) as e:
            return {
                "choice": choice,
                "label": spec["label"],
                "description": None,
                "source": str(found),
                "available": False,
                "error": f"profile file unreadable: {e}",
                "bytes": None,
            }
        return {
            "choice": choice,
            "label": spec["label"],
            "description": description,
            "source": str(found),
            "available": True,
            "error": None,
            "bytes": data,
        }

    if spec.get("builtin_fallback"):
        data = builtin_srgb_bytes()
        return {
            "choice": choice,
            "label": spec["label"],
            "description": _validate_profile_bytes(data),
            "source": "built-in sRGB (Pillow/LittleCMS)",
            "available": True,
            "error": None,
            "bytes": data,
        }

    return {
        "choice": choice,
        "label": spec["label"],
        "description": None,
        "source": None,
        "available": False,
        "error": (
            "no profile file found; tried: "
            + ", ".join(spec["filenames"])
        ),
        "bytes": None,
    }


# --- converting (issue #108) ------------------------------------------------


@functools.lru_cache(maxsize=1)
def cms_available() -> bool:
    """True when this Pillow has LittleCMS, so colours can be converted."""
    try:
        from PIL import ImageCms, features  # noqa: F401
    except ImportError:
        return False
    return bool(features.check("littlecms2"))


@functools.lru_cache(maxsize=32)
def profile_space(icc_bytes: bytes) -> str:
    """The colour space a profile describes: ``"RGB"``, ``"GRAY"``, ``"CMYK"``, …

    ValueError when the bytes are not a readable profile, or when
    LittleCMS is missing.
    """
    if not cms_available():
        raise ValueError(NO_CMS_REASON)
    from PIL import ImageCms

    try:
        profile = ImageCms.getOpenProfile(io.BytesIO(icc_bytes))
    except (ImageCms.PyCMSError, OSError, TypeError) as exc:
        raise ValueError(f"not a valid ICC profile: {exc}") from exc
    return profile.profile.xcolor_space.strip()


def is_same_profile(first: bytes, second: bytes) -> bool:
    """True when two profiles describe the same colours, byte for byte.

    Only when they were made may differ (the date in the header, and the
    checksum over it): LittleCMS puts the current time into every sRGB
    profile it makes, so two built-in ones are rarely identical.
    """
    def without_date(data):
        return data[:24] + data[36:84] + data[100:]

    return without_date(first) == without_date(second)


def matches_mode(mode: str, icc_bytes: Optional[bytes]) -> bool:
    """True when a picture of ``mode`` may carry this profile. Never raises."""
    if not icc_bytes:
        return False
    try:
        return profile_space(icc_bytes) == _MODE_SPACES.get(mode)
    except ValueError:
        return False


def get_intent_label(intent: str) -> str:
    """What the photographer reads for ``intent``; ValueError when unknown."""
    return _check_intent(intent)[0]


def _check_intent(intent) -> tuple:
    if not isinstance(intent, str) or intent not in INTENTS:
        raise ValueError(
            f"rendering intent must be one of {', '.join(INTENTS)}; got {intent!r}"
        )
    return INTENTS[intent]


@functools.lru_cache(maxsize=16)
def _build_transform(source: bytes, target: bytes, mode_in: str, mode_out: str, intent: str):
    from PIL import ImageCms

    _label, number, flags = _check_intent(intent)
    try:
        return ImageCms.buildTransform(
            ImageCms.ImageCmsProfile(io.BytesIO(source)),
            ImageCms.ImageCmsProfile(io.BytesIO(target)),
            mode_in,
            mode_out,
            renderingIntent=number,
            flags=flags,
        )
    except (ImageCms.PyCMSError, OSError) as exc:
        raise ValueError(f"these two profiles can't be converted: {exc}") from exc


def convert_image(image, source: bytes, target: bytes, intent: str = DEFAULT_INTENT):
    """``image`` converted from the ``source`` to the ``target`` profile.

    A NEW image in the same mode, with ``target`` as its
    ``info["icc_profile"]``; the input is never changed. Works on 8-bit
    ``"RGB"``, ``"RGBA"`` (transparency is kept as it is) and ``"L"``.
    A grey picture takes a grey ``target`` and stays grey; its
    ``source`` may be an RGB profile, read as that profile's neutral
    greys. Two identical profiles leave every pixel as it is: nothing
    runs. ValueError on another mode, a profile that doesn't fit the
    picture, an unknown intent, or when LittleCMS is missing.
    """
    from PIL import ImageCms

    _check_intent(intent)
    if image.mode not in ("RGB", "RGBA", "L"):
        raise ValueError(f"a {image.mode} picture can't be converted to another profile")
    if not cms_available():
        raise ValueError(NO_CMS_REASON)
    wanted = _MODE_SPACES[image.mode]
    target_space, source_space = profile_space(target), profile_space(source)
    if target_space != wanted:
        raise ValueError(
            f"a {target_space} profile doesn't fit a {image.mode} picture"
        )
    if source_space != wanted and not (image.mode == "L" and source_space == "RGB"):
        raise ValueError(
            f"a {source_space} profile doesn't describe a {image.mode} picture"
        )
    if is_same_profile(source, target):
        converted = image.copy()
    else:
        colours = image
        if image.mode == "RGBA" or source_space != wanted:
            colours = image.convert("RGB")
        mode_out = "L" if image.mode == "L" else "RGB"
        transform = _build_transform(source, target, colours.mode, mode_out, intent)
        try:
            converted = ImageCms.applyTransform(colours, transform)
        except ImageCms.PyCMSError as exc:
            raise ValueError(f"the colours can't be converted: {exc}") from exc
        if image.mode == "RGBA":
            converted.putalpha(image.getchannel("A"))
        converted.info = dict(image.info)
    converted.info["icc_profile"] = target
    return converted


#: Why nothing is converted when Pillow was built without LittleCMS.
NO_CMS_REASON = (
    "This computer's Pillow has no colour management (LittleCMS), so colours "
    "can't be converted"
)


def describe_profile(icc_bytes: bytes) -> dict:
    """``description`` and ``sha256`` of a profile, for a manifest. Never raises."""
    try:
        description = _validate_profile_bytes(icc_bytes)
    except Exception:
        description = None
    return {
        "description": description,
        "sha256": hashlib.sha256(icc_bytes).hexdigest(),
    }


# --- profiles in archived files ----------------------------------------------

#: TIFF compressions PIL can rewrite without changing a pixel (issue #205).
_LOSSLESS_TIFF_COMPRESSIONS = (
    "raw", "tiff_lzw", "tiff_adobe_deflate", "tiff_deflate", "packbits",
)

#: Descriptive TIFF tags carried into the rewritten file (issue #205).
#: PIL's uncompressed TIFF writer keeps only resolution, IPTC, Photoshop
#: and XMP from the source, so these were dropped on a re-save.
_KEPT_TIFF_TAGS = (
    269,    # DocumentName
    270,    # ImageDescription
    271,    # Make
    272,    # Model
    274,    # Orientation
    285,    # PageName
    305,    # Software
    306,    # DateTime
    315,    # Artist
    316,    # HostComputer
    33432,  # Copyright
)


def _embed_skip_reason(im, icc_bytes: bytes) -> Optional[str]:
    """Why ``im`` cannot take ``icc_bytes`` without changing, or None.

    Only an 8-bit RGB/RGBA TIFF with an RGB profile, or an 8-bit
    greyscale TIFF with a GRAY profile, can be rewritten losslessly
    (issue #205). Raises if the profile bytes cannot be parsed.
    """
    unchanged = "so the positive was archived unchanged, without the profile."
    if im.format == "JPEG":
        return (
            "The positive is a JPEG: adding a profile would re-compress it "
            f"and change its pixels, {unchanged}"
        )
    if im.format != "TIFF":
        return (
            f"The positive is a {im.format or 'non-TIFF'} file: a profile is "
            f"only added to an 8-bit TIFF, {unchanged}"
        )
    if getattr(im, "n_frames", 1) != 1:
        return (
            "The positive is a multi-page TIFF: rewriting it would keep only "
            f"the first page, {unchanged}"
        )
    bits = im.tag_v2.get(258, (1,))  # BitsPerSample; TIFF default is 1
    if isinstance(bits, int):
        bits = (bits,)
    if any(b != 8 for b in bits):
        return (
            f"The positive has {max(bits)} bits per channel: adding a profile "
            "would mean re-encoding it, which can lose bit depth and "
            f"metadata, {unchanged}"
        )
    if im.mode not in ("RGB", "RGBA", "L"):
        return (
            f"The positive's pixel layout ({im.mode}) cannot be rewritten "
            f"without changing it, {unchanged}"
        )
    compression = im.info.get("compression") or "raw"
    if compression not in _LOSSLESS_TIFF_COMPRESSIONS:
        return (
            f"The positive is a TIFF with {compression} compression: adding a "
            f"profile would re-compress it and change its pixels, {unchanged}"
        )
    space = profile_space(icc_bytes)
    if space != _MODE_SPACES[im.mode]:
        picture = "greyscale" if im.mode == "L" else "colour"
        return (
            f"The positive is {picture} but the profile's colour space is "
            f"{space}: a mismatched profile breaks colour-managed reading, "
            f"{unchanged}"
        )
    return None


def embed_icc_profile(image_path: str, icc_bytes: bytes) -> dict:
    """Re-save an image with an embedded ICC profile, atomically.

    Only done when it is lossless (issue #205): an 8-bit RGB/RGBA TIFF
    with an RGB profile or an 8-bit greyscale TIFF with a GRAY profile.
    Anything else (16-bit, JPEG, a colour-space mismatch, …) is left
    byte-identical and ``skip_reason`` says why in plain language.

    The image is rewritten in place via a temp file + rename, keeping
    its compression, resolution and descriptive tags (ImageDescription,
    Software, …). Returns {"success": bool, "error": str|None,
    "skip_reason": str|None} and never raises.
    """
    result = {"success": False, "error": None, "skip_reason": None}
    _rewrite_tiff(image_path, icc_bytes, result, lambda im: im)
    return result


def convert_icc_profile(image_path: str, icc_bytes: bytes, intent: str) -> dict:
    """Convert an archived TIFF to a profile and embed it, atomically (#108).

    The picture's own profile is the one embedded in it; without a
    usable one its numbers are read as sRGB. When both profiles are the
    same, no pixel changes and only the embedding happens, exactly as
    :func:`embed_icc_profile` does it. What that function leaves
    byte-identical (16-bit, JPEG, a colour-space mismatch, …) is left
    byte-identical here too, with the same reasons.

    Returns :func:`embed_icc_profile`'s keys plus ``converted`` (did the
    pixels change profile) and ``source_profile``: ``origin``
    (``"embedded"`` or ``"assumed"``), ``description`` and ``sha256``,
    or None when the file was never read that far. Never raises.
    """
    result = {
        "success": False, "error": None, "skip_reason": None,
        "converted": False, "source_profile": None,
    }

    def convert(im):
        embedded = im.info.get("icc_profile")
        if matches_mode(im.mode, embedded):
            source, origin = embedded, "embedded"
        else:
            source, origin = get_profile("srgb")["bytes"], "assumed"
        result["source_profile"] = {"origin": origin, **describe_profile(source)}
        if is_same_profile(source, icc_bytes):
            return im
        converted = convert_image(im, source, icc_bytes, intent)
        result["converted"] = True
        return converted

    if cms_available():
        _rewrite_tiff(image_path, icc_bytes, result, convert)
    else:
        result["skip_reason"] = (
            f"{NO_CMS_REASON}, and the positive was archived unchanged, "
            "without the profile."
        )
    if not result["success"]:
        result["converted"] = False
    return result


def _rewrite_tiff(image_path, icc_bytes, result, get_picture):
    """Re-save ``get_picture(opened image)`` over the file, with the profile.

    Fills ``result``'s ``success``, ``skip_reason`` or ``error``. The
    file is replaced only when the new one is complete, and keeps its
    compression, resolution and descriptive tags. Never raises.
    """
    from PIL import Image, TiffImagePlugin

    tmp_path = Path(image_path).with_name(Path(image_path).name + ".tmp-icc")
    try:
        with Image.open(image_path) as im:
            skip_reason = _embed_skip_reason(im, icc_bytes)
            if skip_reason:
                result["skip_reason"] = skip_reason
                return
            save_kwargs = {"format": im.format, "icc_profile": icc_bytes}
            if im.info.get("compression"):
                save_kwargs["compression"] = im.info["compression"]
            if im.info.get("dpi"):
                save_kwargs["dpi"] = im.info["dpi"]
            kept = TiffImagePlugin.ImageFileDirectory_v2()
            for tag in _KEPT_TIFF_TAGS:
                if tag in im.tag_v2:
                    kept[tag] = im.tag_v2[tag]
                    kept.tagtype[tag] = im.tag_v2.tagtype[tag]
            save_kwargs["tiffinfo"] = kept
            get_picture(im).save(str(tmp_path), **save_kwargs)
        os.replace(str(tmp_path), str(image_path))
        result["success"] = True
    except Exception as e:
        result["error"] = str(e) or repr(e)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
