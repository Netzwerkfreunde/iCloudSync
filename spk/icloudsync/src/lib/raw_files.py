"""
RAW Files — is a photo a RAW file, and which camera made it?

Apple's type names the maker of most formats. DNG does not: iPhones, Leica,
Google and DJI all use it, so the maker is read from the file itself.
"""
import os
import re
import struct

UNKNOWN = "?"

# "photo", "video", "raw:<maker>", "pair:<maker>" (RAW and JPEG in one photo)
GROUP = re.compile(r"(photo|video|(raw|pair):(\?|[A-Za-z0-9][A-Za-z0-9 -]{0,29}))\Z")

# By the first word, as cameras write it or as in Apple's type "com.<maker>.…"
_MAKERS = {"apple": "Apple", "canon": "Canon", "dji": "DJI", "epson": "Epson", "fuji": "Fujifilm",
           "fujifilm": "Fujifilm", "google": "Google", "gopro": "GoPro", "hasselblad": "Hasselblad",
           "kodak": "Kodak", "konicaminolta": "Minolta", "leaf": "Leaf", "leafamerica": "Leaf",
           "leica": "Leica", "minolta": "Minolta", "nikon": "Nikon", "olympus": "Olympus", "om": "OM System",
           "panasonic": "Panasonic", "pentax": "Pentax", "phase": "Phase One", "phaseone": "Phase One",
           "ricoh": "Ricoh", "samsung": "Samsung", "sigma": "Sigma", "sony": "Sony"}

# Only for photos whose type Apple does not know
_EXTENSIONS = {"dng": "", "arw": "Sony", "sr2": "Sony", "srf": "Sony", "cr2": "Canon", "cr3": "Canon",
               "crw": "Canon", "nef": "Nikon", "nrw": "Nikon", "raf": "Fujifilm", "rw2": "Panasonic",
               "orf": "Olympus", "pef": "Pentax", "3fr": "Hasselblad", "fff": "Hasselblad",
               "iiq": "Phase One", "rwl": "Leica", "srw": "Samsung", "x3f": "Sigma", "gpr": "GoPro",
               "mrw": "Minolta", "dcr": "Kodak", "erf": "Epson"}
_VIDEO_EXTENSIONS = ("mov", "mp4", "m4v", "avi", "mpg", "mpeg", "mts", "m2ts", "3gp", "mkv")

_MAX_ENTRIES = 512  # of the first directory of a TIFF file; usually about 50


def _raw_maker(kind, name=""):
    """None if it is no RAW file, "" if the maker is not known."""
    kind = (kind or "").lower()
    if "raw-image" in kind:
        part = (kind.split(".") + [""])[1]
        return _MAKERS.get(part, "")
    if kind.startswith("public.") and kind != "public.data":
        return None
    return _EXTENSIONS.get(os.path.splitext(name or "")[1][1:].lower())


def group(photo):
    """The group of a photo by Apple's records. "raw:" or "pair:" without a
    maker: it has to be read from the file, see maker."""
    master = photo._master.get("fields", {})
    kind = (photo.item_type or "").lower()
    maker = _raw_maker(kind, photo.filename)
    if "resOriginalAltRes" in master:
        # Either of the two files can be the RAW
        other = _raw_maker((master.get("resOriginalAltFileType") or {}).get("value"))
        if maker is not None or other is not None:
            return "pair:" + (maker or other or "")
    if maker is not None:
        return "raw:" + maker
    if (photo.is_video or kind.startswith("public.mpeg")
            or os.path.splitext(photo.filename or "")[1][1:].lower() in _VIDEO_EXTENSIONS):
        return "video"
    return "photo"


def maker(path):
    """Maker of the camera from a TIFF based file such as DNG, "" if unknown."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
            order = {b"II": "<", b"MM": ">"}.get(head[:2])
            if not order or len(head) < 8:
                return ""
            f.seek(struct.unpack(order + "I", head[4:])[0])
            entries = f.read(2 + 12 * _MAX_ENTRIES)
            for i in range(min(struct.unpack(order + "H", entries[:2])[0], _MAX_ENTRIES)):
                tag, kind, count, value = struct.unpack(order + "HHI4s", entries[2 + 12 * i:14 + 12 * i])
                if (tag, kind) == (0x010F, 2):  # Make, text
                    if count > 4:
                        f.seek(struct.unpack(order + "I", value)[0])
                        value = f.read(min(count, 64))
                    return _clean(value.split(b"\0")[0].decode("ascii", "replace"))
    except (OSError, struct.error):
        pass
    return ""


def _clean(name):
    words = re.sub(r"[^A-Za-z0-9 -]", " ", name).split()
    if not words:
        return ""
    # "NIKON CORPORATION" and "Nikon" are the same maker
    name = _MAKERS.get(words[0].lower()) or words[0].lstrip("-")[:30].capitalize()
    return name if GROUP.match("raw:" + name) else ""
