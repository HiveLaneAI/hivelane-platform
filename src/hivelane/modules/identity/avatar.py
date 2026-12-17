"""Accept a small JPEG thumbnail from the browser, never a URL or active document."""

import base64
import re

from hivelane.errors import DomainError


def thumbnail(value):
    prefix = "data:image/jpeg;base64,"
    invalid = DomainError(422, "Use a JPEG avatar up to 256 × 256 pixels.")
    if not value.startswith(prefix) or len(value) > 46000:
        raise invalid
    try:
        image = base64.b64decode(value[len(prefix) :], validate=True)
    except ValueError:
        raise invalid from None
    if not image.startswith(b"\xff\xd8") or not image.endswith(b"\xff\xd9"):
        raise invalid
    # Only accept bounded baseline/progressive frames. Strip metadata segments
    # before storing the image or sharing it with other people in the network.
    output = bytearray(image[:2])
    offset = 2
    frame = False
    scan = False
    while offset + 4 < len(image) and image[offset] == 255:
        marker = image[offset + 1]
        size = int.from_bytes(image[offset + 2 : offset + 4])
        end = offset + 2 + size
        if size < 2 or end > len(image) - 2:
            break
        if marker in (0xC0, 0xC2):
            if frame or size < 11 or image[offset + 4] != 8:
                raise invalid
            frame = True
            for n in (offset + 5, offset + 7):
                if not 1 <= int.from_bytes(image[n : n + 2]) <= 256:
                    raise invalid
        elif marker == 0xDA:
            if not frame or size < 8 or end >= len(image) - 2:
                break
            scan = True
            # Escaped FF bytes and restart markers are part of the scan. Resume
            # header parsing at the next segment, including progressive scans.
            following = re.search(rb"\xff[^\x00\xd0-\xd7\xff]", image[end:])
            if not following:
                raise invalid
            end += following.start()
        elif marker not in (0xC4, 0xDB, 0xDD, 0xFE) and not 0xE0 <= marker <= 0xEF:
            break
        if marker != 0xFE and not 0xE0 <= marker <= 0xEF:
            output.extend(image[offset:end])
        offset = end
        if scan and offset == len(image) - 2:
            output.extend(image[-2:])
            return prefix + base64.b64encode(output).decode("ascii")
    raise invalid
