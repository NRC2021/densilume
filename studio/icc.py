"""ICC profile handling for Pickle Negatives Studio (issue #4).

Resolves the export profile choices (sRGB, Adobe RGB, ProPhoto, custom
file) to validated ICC bytes and embeds them into exported images.

Reuse-first (ADR-0003/0005): named profiles come from ICC files already
on this system — ``/usr/share/color/icc`` ships Adobe RGB, ProPhoto and
sRGB profiles — with a user-local override directory searched first:
``~/.local/opt/pickle-negatives/share/icc/``. When no sRGB file is
found anywhere, PIL's LittleCMS binding synthesizes a standard sRGB
profile, so the default choice is always available. Adobe RGB and
ProPhoto honestly drop out of the list on systems without their files
(same philosophy as unavailable converter adapters — the app never
claims capabilities the machine cannot deliver).

This module never imports GTK so it stays headless-testable.
"""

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
        ],
    },
    "prophoto": {
        "label": "ProPhoto (ROMM RGB)",
        "filenames": [
            "ProPhoto-RGB.icc",
            "ISO22028-2_ROMM-RGB.icc",
            "ProPhoto-v4.icc",
        ],
    },
}

CUSTOM_CHOICE = "custom"
CUSTOM_LABEL = "Custom profile file"


def profile_search_dirs():
    """Directories searched for named profile files, in priority order."""
    return [
        Path.home() / ".local" / "opt" / "pickle-negatives" / "share" / "icc",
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


def embed_icc_profile(image_path: str, icc_bytes: bytes) -> dict:
    """Re-save an image with an embedded ICC profile, atomically.

    The image is rewritten in place via a temp file + rename. Format,
    compression and (for JPEG) quality are preserved from the source
    where PIL exposes them. Returns {"success": bool, "error": str|None}
    and never raises.
    """
    from PIL import Image

    result = {"success": False, "error": None}
    tmp_path = Path(image_path).with_name(Path(image_path).name + ".tmp-icc")
    try:
        with Image.open(image_path) as im:
            save_kwargs = {"format": im.format, "icc_profile": icc_bytes}
            if im.format == "TIFF" and im.info.get("compression"):
                save_kwargs["compression"] = im.info["compression"]
            if im.info.get("dpi"):
                save_kwargs["dpi"] = im.info["dpi"]
            if im.format == "JPEG":
                save_kwargs["quality"] = im.info.get("quality", 95)
            im.save(str(tmp_path), **save_kwargs)
        os.replace(str(tmp_path), str(image_path))
        result["success"] = True
    except Exception as e:
        result["error"] = str(e)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return result
