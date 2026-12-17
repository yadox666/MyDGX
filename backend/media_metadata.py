"""Lossless removal of embedded metadata from images and videos.

Images are rewritten at container level: pixel data is copied byte for byte and only the
blocks that carry text, EXIF, XMP, IPTC, comments or timestamps are dropped. Blocks that
change how the image renders (colour profile, transparency, palette, animation) are kept.
Videos are remuxed with ffmpeg without re-encoding.
"""

from __future__ import annotations

import logging
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

logger = logging.getLogger(__name__)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Ancillary PNG chunks that affect rendering or animation. Everything else that is
# ancillary (tEXt, zTXt, iTXt, eXIf, tIME, private chunks...) is dropped.
PNG_KEEP = frozenset({
    b"PLTE", b"tRNS", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB", b"cICP", b"mDCv", b"cLLi",
    b"bKGD", b"pHYs", b"sPLT", b"hIST", b"acTL", b"fcTL", b"fdAT",
})
# JPEG APPn segments kept only when they start with these identifiers.
JPEG_KEEP_APP = {
    0xE0: (b"JFIF\x00",),
    0xE2: (b"ICC_PROFILE\x00",),
    0xEE: (b"Adobe",),
}
WEBP_DROP = frozenset({b"EXIF", b"XMP "})
WEBP_FLAG_EXIF = 0x08
WEBP_FLAG_XMP = 0x04
GIF_KEEP_APPLICATIONS = (b"NETSCAPE2.0", b"ANIMEXTS1.0")
VIDEO_SUFFIXES = {".mp4": "mp4", ".m4v": "mp4", ".mov": "mov", ".webm": "webm", ".mkv": "matroska"}
VIDEO_TIMEOUT_SECONDS = 120


class MetadataError(ValueError):
    """The file is not a well-formed container of the expected type."""


def exif_orientation(tiff: bytes) -> int:
    """Orientation tag (1-8) from a TIFF/EXIF block, or 1 when absent or unreadable."""
    if tiff.startswith(b"Exif\x00\x00"):
        tiff = tiff[6:]
    if len(tiff) < 8 or tiff[:2] not in (b"II", b"MM"):
        return 1
    order = "<" if tiff[:2] == b"II" else ">"
    try:
        ifd = struct.unpack(order + "I", tiff[4:8])[0]
        count = struct.unpack(order + "H", tiff[ifd:ifd + 2])[0]
        for index in range(count):
            entry = ifd + 2 + 12 * index
            tag, kind = struct.unpack(order + "HH", tiff[entry:entry + 4])
            if tag == 0x0112 and kind == 3:
                value = struct.unpack(order + "H", tiff[entry + 8:entry + 10])[0]
                return value if 1 <= value <= 8 else 1
    except struct.error:
        return 1
    return 1


def minimal_exif(orientation: int) -> bytes:
    """A TIFF block holding only the Orientation tag."""
    return b"II*\x00" + struct.pack("<IH", 8, 1) + struct.pack("<HHIHH", 0x0112, 3, 1, orientation, 0) + b"\x00" * 4


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def strip_png(data: bytes) -> bytes:
    if not data.startswith(PNG_SIGNATURE):
        raise MetadataError("not a PNG")
    out = [PNG_SIGNATURE]
    offset = len(PNG_SIGNATURE)
    seen_end = False
    while offset < len(data):
        if offset + 12 > len(data):
            raise MetadataError("truncated PNG chunk")
        length, kind = struct.unpack(">I4s", data[offset:offset + 8])
        end = offset + 12 + length
        if end > len(data):
            raise MetadataError("truncated PNG chunk")
        critical = not (kind[0] & 0x20)
        if critical or kind in PNG_KEEP:
            out.append(data[offset:end])
        elif kind == b"eXIf":
            orientation = exif_orientation(data[offset + 8:offset + 8 + length])
            if orientation != 1:
                out.append(_png_chunk(b"eXIf", minimal_exif(orientation)))
        offset = end
        if kind == b"IEND":
            seen_end = True
            break
    if not seen_end:
        raise MetadataError("PNG without IEND")
    return b"".join(out)


def strip_jpeg(data: bytes) -> bytes:
    if not data.startswith(b"\xff\xd8"):
        raise MetadataError("not a JPEG")
    out = [b"\xff\xd8"]
    offset = 2
    while True:
        if offset + 4 > len(data) or data[offset] != 0xFF:
            raise MetadataError("malformed JPEG marker")
        marker = data[offset + 1]
        if marker == 0xFF:
            offset += 1
            continue
        length = struct.unpack(">H", data[offset + 2:offset + 4])[0]
        end = offset + 2 + length
        if length < 2 or end > len(data):
            raise MetadataError("truncated JPEG segment")
        segment = data[offset:end]
        payload = data[offset + 4:end]
        if 0xE0 <= marker <= 0xEF:
            if any(payload.startswith(prefix) for prefix in JPEG_KEEP_APP.get(marker, ())):
                out.append(segment)
            elif marker == 0xE1 and payload.startswith(b"Exif\x00\x00"):
                orientation = exif_orientation(payload)
                if orientation != 1:
                    body = b"Exif\x00\x00" + minimal_exif(orientation)
                    out.append(b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body)
        elif marker != 0xFE:
            out.append(segment)
        offset = end
        if marker == 0xDA:
            break
    # Entropy-coded data and any further scans run until the EOI marker. Bytes after it
    # (MPF secondary images, vendor trailers) are dropped.
    position = offset
    while True:
        position = data.find(b"\xff", position)
        if position < 0 or position + 1 >= len(data):
            raise MetadataError("JPEG without EOI")
        following = data[position + 1]
        if following == 0xD9:
            out.append(data[offset:position + 2])
            return b"".join(out)
        if following in (0x00, 0xFF) or 0xD0 <= following <= 0xD7:
            position += 1
            continue
        if 0xE0 <= following <= 0xEF or following == 0xFE:
            # Metadata segments between progressive scans.
            if position + 4 > len(data):
                raise MetadataError("truncated JPEG segment")
            length = struct.unpack(">H", data[position + 2:position + 4])[0]
            out.append(data[offset:position])
            offset = position + 2 + length
            if offset > len(data):
                raise MetadataError("truncated JPEG segment")
            position = offset
            continue
        position += 1


def strip_webp(data: bytes) -> bytes:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise MetadataError("not a WebP")
    declared = struct.unpack("<I", data[4:8])[0] + 8
    if declared > len(data):
        raise MetadataError("truncated WebP")
    chunks = []
    orientation = 1
    offset = 12
    while offset < declared:
        if offset + 8 > declared:
            raise MetadataError("truncated WebP chunk")
        kind = data[offset:offset + 4]
        size = struct.unpack("<I", data[offset + 4:offset + 8])[0]
        end = offset + 8 + size + (size & 1)
        if end > declared:
            raise MetadataError("truncated WebP chunk")
        if kind == b"EXIF":
            orientation = exif_orientation(data[offset + 8:offset + 8 + size])
        if kind not in WEBP_DROP:
            chunks.append(data[offset:end])
        offset = end
    if orientation != 1:
        exif = minimal_exif(orientation)
        chunks.append(b"EXIF" + struct.pack("<I", len(exif)) + exif + b"\x00" * (len(exif) & 1))
    for index, chunk in enumerate(chunks):
        if chunk[:4] == b"VP8X" and len(chunk) >= 18:
            flags = chunk[8] & ~(WEBP_FLAG_EXIF | WEBP_FLAG_XMP)
            if orientation != 1:
                flags |= WEBP_FLAG_EXIF
            chunks[index] = chunk[:8] + bytes([flags]) + chunk[9:]
    body = b"WEBP" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _gif_sub_blocks_end(data: bytes, offset: int) -> int:
    while True:
        if offset >= len(data):
            raise MetadataError("truncated GIF block")
        size = data[offset]
        offset += 1 + size
        if size == 0:
            return offset


def strip_gif(data: bytes) -> bytes:
    if data[:6] not in (b"GIF87a", b"GIF89a") or len(data) < 13:
        raise MetadataError("not a GIF")
    flags = data[10]
    offset = 13 + (3 * (2 << (flags & 0x07)) if flags & 0x80 else 0)
    out = [data[:offset]]
    while True:
        if offset >= len(data):
            raise MetadataError("GIF without trailer")
        introducer = data[offset]
        if introducer == 0x3B:
            out.append(b"\x3b")
            return b"".join(out)
        if introducer == 0x2C:
            if offset + 10 > len(data):
                raise MetadataError("truncated GIF image")
            local = data[offset + 9]
            start = offset
            offset += 10 + (3 * (2 << (local & 0x07)) if local & 0x80 else 0)
            offset = _gif_sub_blocks_end(data, offset + 1)
            out.append(data[start:offset])
            continue
        if introducer != 0x21 or offset + 2 > len(data):
            raise MetadataError("malformed GIF block")
        label = data[offset + 1]
        start = offset
        end = _gif_sub_blocks_end(data, offset + 2)
        if label == 0xFE:
            pass
        elif label == 0xFF:
            identifier = data[offset + 3:offset + 14] if data[offset + 2] == 11 else b""
            if identifier in GIF_KEEP_APPLICATIONS:
                out.append(data[start:end])
        else:
            out.append(data[start:end])
        offset = end


def strip_video(data: bytes, suffix: str) -> bytes:
    muxer = VIDEO_SUFFIXES.get(suffix)
    ffmpeg = shutil.which("ffmpeg")
    if not muxer or not ffmpeg:
        raise MetadataError("video metadata removal needs ffmpeg")
    with tempfile.TemporaryDirectory(prefix="mydgx-meta-") as scratch:
        source = Path(scratch) / f"in{suffix}"
        target = Path(scratch) / f"out{suffix}"
        source.write_bytes(data)
        command = [
            ffmpeg, "-nostdin", "-v", "error", "-i", str(source),
            "-map", "0", "-c", "copy", "-map_metadata", "-1", "-map_chapters", "-1",
            "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact",
            *(("-movflags", "+faststart") if muxer in ("mp4", "mov") else ()),
            "-f", muxer, "-y", str(target),
        ]
        result = subprocess.run(command, capture_output=True, timeout=VIDEO_TIMEOUT_SECONDS, check=False)
        if result.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
            raise MetadataError("ffmpeg could not remux the video")
        return target.read_bytes()


def sniff_kind(data: bytes, name: str = "") -> str:
    if data.startswith(PNG_SIGNATURE):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    suffix = Path(name).suffix.lower()
    if suffix in VIDEO_SUFFIXES and (data[4:8] == b"ftyp" or data[:4] == b"\x1a\x45\xdf\xa3"):
        return "video"
    return ""


def strip_metadata(data: bytes, name: str = "") -> bytes:
    """Return the file without embedded metadata, or unchanged if the format is unknown.

    A malformed or unsupported file is returned unchanged and logged, so a delivery never
    fails because of the cleaner; ComfyUI also runs with --disable-metadata.
    """
    kind = sniff_kind(data, name)
    if not kind:
        return data
    try:
        if kind == "png":
            return strip_png(data)
        if kind == "jpeg":
            return strip_jpeg(data)
        if kind == "webp":
            return strip_webp(data)
        if kind == "gif":
            return strip_gif(data)
        return strip_video(data, Path(name).suffix.lower())
    except (MetadataError, OSError, subprocess.SubprocessError, struct.error) as exc:
        logger.warning("Metadata not removed from %s file: %s", kind, exc)
        return data
