"""Save the photos of the item on a page: a listing, a product, an article.

The model points at the main photo (x, y). From that element Stealthbox climbs to
the nearest container holding several images, which is the gallery, so photos
from "similar items" carousels further down the page stay out. Without a point
it takes the page's structured data (JSON-LD `image`) and every image on the page.

Candidates come from everything a gallery uses to hold a photo before it is shown:
`src`, `srcset` (largest entry), lazy-load `data-*` attributes, `<source>`, and
links straight to image files. Each comes from the browser itself: the bytes it already
loaded, read through CDP, and the ones it has not loaded yet loaded by the page as images,
so the site sees its own visitor's browser and nothing else. Never this computer or its
network (page.web_address): a page chooses these addresses. Each is kept only if it
decodes to a real photo size. The same photo at several sizes is kept once, at its largest.

Some pages never put the real photos in the DOM. A car seller draws its gallery on a
canvas; the DOM holds only a blurred placeholder (`?blur=10`, 1024 px wide, so it
passes the size check) and 180 px thumbnails, while the full gallery sits in the
page's hydration data. So Stealthbox also reads the JSON in inline scripts
(including JSON nested in script strings, like Next.js `self.__next_f`), finds the
smallest object that holds every photo the page shows (matched on host and path,
since the DOM copy differs only in its size query), and takes the image URLs on
the same host inside it. URLs that ask the CDN to blur the image are skipped.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import struct
from pathlib import Path
from urllib.parse import urlparse

from patchright.sync_api import Error as PlaywrightError
from patchright.sync_api import Page

from stealthbox.agent.page import AddressRefused, cdp, script, web_address
from stealthbox.config import Config

MIN_WIDTH = 400
MIN_HEIGHT = 250
# The fewest images a container holds to be the gallery the model pointed into.
GALLERY_IMAGES = 3
# A low-quality placeholder is usually the real photo with a blur requested from the image
# CDN: `?blur=10` (Fastly, imgix) or `e_blur` (Cloudinary).
PLACEHOLDER = re.compile(r"[?&]blur=|[/,]e_blur\b", re.IGNORECASE)


def safe_folder(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")
    return cleaned[:60] or "images"


def image_type(blob: bytes) -> tuple[str, int, int] | None:
    """(file extension, width, height) of a JPEG, PNG, GIF or WebP, else None."""
    size = image_size(blob)
    if size is None:
        return None
    extension = (".png" if blob[:4] == b"\x89PNG" else ".gif" if blob[:3] == b"GIF"
                 else ".webp" if blob[:4] == b"RIFF" else ".jpg")
    return extension, *size


def image_size(blob: bytes) -> tuple[int, int] | None:
    """(width, height) of a JPEG, PNG, GIF or WebP, else None."""
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", blob[16:24])
    if blob[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", blob[6:10])
    if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        chunk = blob[12:16]
        if chunk == b"VP8 ":
            width, height = struct.unpack("<HH", blob[26:30])
            return width & 0x3FFF, height & 0x3FFF
        if chunk == b"VP8L":
            bits = int.from_bytes(blob[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if chunk == b"VP8X":
            return int.from_bytes(blob[24:27], "little") + 1, int.from_bytes(blob[27:30], "little") + 1
        return None
    if blob[:2] == b"\xff\xd8":
        index = 2
        while index + 9 < len(blob):
            if blob[index] != 0xFF:
                index += 1
                continue
            marker = blob[index + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                height, width = struct.unpack(">HH", blob[index + 5:index + 9])
                return width, height
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            index += 2 + struct.unpack(">H", blob[index + 2:index + 4])[0]
    return None


def photo_key(url: str) -> str:
    """Same photo, different size: CDNs put the size in the path or query and keep
    the file name, so the file name without its extension identifies the photo."""
    name = os.path.basename(urlparse(url).path).lower()
    return os.path.splitext(name)[0] or url


def _loaded_image(page: Page, frame_id: str, url: str) -> bytes | None:
    """The bytes the page's frame loaded for `url`, from the browser; None when it holds none."""
    try:
        content = cdp(page, "Page.getResourceContent", {"frameId": frame_id, "url": url})
    except PlaywrightError:  # never loaded, or it failed: one dead image URL is not a failure
        return None
    return base64.b64decode(content["content"]) if content["base64Encoded"] else content["content"].encode()


def _loadable(url: str, allow_local_sites: bool) -> bool:
    try:
        web_address(url, allow_local_sites)
    except AddressRefused:
        return False
    return True


def save_images(page: Page, folder: Path, config: Config, x: int | None = None, y: int | None = None) -> list[str]:
    """Save the item's photos on `page` into `folder`. Returns the file names."""
    found = page.evaluate(script("harvest_images"), [x, y, GALLERY_IMAGES])
    urls = [url for url in found["urls"][:config.image_candidates]
            if not PLACEHOLDER.search(url) and _loadable(url, config.allow_local_sites)]
    # The Page domain on our own session, for its resource reads (a page cannot see it), and
    # off again after, so the session is not sent the page's events from then on.
    cdp(page, "Page.enable")
    try:
        tree = cdp(page, "Page.getResourceTree")["frameTree"]
        loaded = {resource["url"] for resource in tree["resources"]}
        missing = [url for url in urls if url not in loaded]
        if missing:
            page.evaluate(script("load_images"), [missing, config.image_load_seconds * 1000])
        blobs = [(url, _loaded_image(page, tree["frame"]["id"], url)) for url in urls]
    finally:
        cdp(page, "Page.disable")
    best = {}
    order = []
    seen_content = set()
    for url, blob in blobs:
        kind = image_type(blob) if blob else None
        if kind is None or kind[1] < MIN_WIDTH or kind[2] < MIN_HEIGHT:
            continue
        extension, width, height = kind
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen_content:
            continue
        seen_content.add(digest)
        key = photo_key(url)
        if key not in best:
            order.append(key)
        elif best[key]["area"] >= width * height:
            continue
        best[key] = {"blob": blob, "ext": extension, "area": width * height}

    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    names = []
    for number, key in enumerate(order, start=1):
        name = f"{number:02d}{best[key]['ext']}"
        (folder / name).write_bytes(best[key]["blob"])
        names.append(name)
    return names
