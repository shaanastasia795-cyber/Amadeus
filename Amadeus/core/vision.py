"""Bounded, in-memory camera input. Never dereference caller-supplied URLs."""
import base64
import binascii


PREFIX = "data:image/jpeg;base64,"
MAX_BYTES = 512 * 1024
MAX_URL = len(PREFIX) + 4 * ((MAX_BYTES + 2) // 3)


def valid_frame(url) -> bool:
    """Check the browser JPEG envelope and dimensions without decoding pixels."""
    if not isinstance(url, str) or len(url) > MAX_URL or not url.startswith(PREFIX):
        return False
    try:
        raw = base64.b64decode(url[len(PREFIX):], validate=True)
    except (ValueError, binascii.Error):
        return False
    if len(raw) > MAX_BYTES or not raw.startswith(b"\xff\xd8") or not raw.endswith(b"\xff\xd9"):
        return False
    # Canvas emits a baseline or progressive JPEG, with length-prefixed segments
    # between SOI and SOS. Only inspect headers, never search in compressed data.
    pos, sized = 2, False
    while pos + 4 <= len(raw) and raw[pos] == 0xff:
        marker = raw[pos + 1]
        size = int.from_bytes(raw[pos + 2:pos + 4], "big")
        pos += 2
        if size < 2 or pos + size >= len(raw) - 2:
            return False
        if marker in (0xc0, 0xc2):
            if sized or size < 11:
                return False
            h = int.from_bytes(raw[pos + 3:pos + 5], "big")
            w = int.from_bytes(raw[pos + 5:pos + 7], "big")
            if not (0 < w <= 960 and 0 < h <= 960):
                return False
            sized = True
        if marker == 0xda:
            return sized and size >= 8
        pos += size
    return False
