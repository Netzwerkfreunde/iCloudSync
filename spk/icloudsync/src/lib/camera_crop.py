"""
The crop the iPhone camera noted in an .AAE file, for Immich.

A photo taken in 16:9 or 1:1 is saved as the full picture of the sensor; Apple
Photos only shows the part noted in the .AAE file. Immich shows all of it, but
can crop without changing the file.
"""
import json
import plistlib
import zlib

_MAX_SIZE = 1024 * 1024  # the files have about 1 KB
_TURNED = ("5", "6", "7", "8")  # EXIF orientations with width and height swapped


def read(path):
    """(x, y, width, height) of the crop in the picture as the sensor took it,
    None if there is none or it is more than a crop (straightened, tilted)."""
    try:
        with open(path, "rb") as f:
            data = plistlib.loads(f.read(_MAX_SIZE))["adjustmentData"]
        try:
            data = zlib.decompressobj(-15).decompress(data, _MAX_SIZE)
        except zlib.error:
            pass  # not compressed
        crops = [a["settings"] for a in json.loads(data)["adjustments"]
                 if a["identifier"] == "Crop" and a.get("enabled", True)]
        if len(crops) != 1 or any(crops[0].get(k) for k in ("straightenAngle", "pitch", "yaw")):
            return None
        return tuple(int(crops[0][k]) for k in ("xOrigin", "yOrigin", "width", "height"))
    except OSError:
        raise
    except Exception:  # Apple's format is not documented
        return None


def for_immich(crop, width, height, orientation):
    """The crop as Immich wants it: {"x", "y", "width", "height"} in the picture
    as it is shown. width, height: of the picture in Immich.

    None if there is nothing to cut off or the crop is not in the middle. The
    camera always crops in the middle, so it does not matter from which side
    Apple counts and how the picture is turned.
    """
    x, y, w, h = crop
    if str(orientation) in _TURNED:
        x, y, w, h = y, x, h, w
    if not (0 < w <= width and 0 < h <= height) or (w, h) == (width, height):
        return None
    if abs(2 * x + w - width) > 4 or abs(2 * y + h - height) > 4:
        return None
    return {"x": (width - w) // 2, "y": (height - h) // 2, "width": w, "height": h}
