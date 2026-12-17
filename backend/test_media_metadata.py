import json
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

from backend.media_metadata import (
    PNG_SIGNATURE,
    exif_orientation,
    minimal_exif,
    strip_gif,
    strip_jpeg,
    strip_metadata,
    strip_png,
    strip_webp,
)

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
PROMPT = b'{"6": {"inputs": {"text": "private prompt"}}}'


def png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    chunks, offset = [], len(PNG_SIGNATURE)
    while offset < len(data):
        length, kind = struct.unpack(">I4s", data[offset:offset + 8])
        body = data[offset + 8:offset + 8 + length]
        crc = struct.unpack(">I", data[offset + 8 + length:offset + 12 + length])[0]
        assert zlib.crc32(kind + body) & 0xFFFFFFFF == crc, kind
        chunks.append((kind, body))
        offset += 12 + length
        if kind == b"IEND":
            break
    return chunks


def exif_tiff(orientation: int, *, extra: bytes = b"") -> bytes:
    entries = [(0x0112, 3, 1, struct.pack("<HH", orientation, 0))]
    if extra:
        entries.append((0x010F, 2, len(extra), struct.pack("<I", 8 + 2 + 12 * 2 + 4)))
    ifd = struct.pack("<H", len(entries)) + b"".join(
        struct.pack("<HHI", tag, kind, count) + value for tag, kind, count, value in entries
    ) + b"\x00" * 4
    return b"II*\x00" + struct.pack("<I", 8) + ifd + extra


def sample_png() -> bytes:
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00\xff")
    return PNG_SIGNATURE + b"".join((
        png_chunk(b"IHDR", ihdr),
        png_chunk(b"iCCP", b"icc\x00\x00" + zlib.compress(b"profile")),
        png_chunk(b"tEXt", b"prompt\x00" + PROMPT),
        png_chunk(b"iTXt", b"workflow\x00\x00\x00\x00\x00{}"),
        png_chunk(b"zTXt", b"Comment\x00\x00" + zlib.compress(b"hello")),
        png_chunk(b"tIME", b"\x07\xea\x0c\x11\x05\x00\x00"),
        png_chunk(b"eXIf", exif_tiff(1, extra=b"Phone\x00")),
        png_chunk(b"prVt", b"private"),
        png_chunk(b"IDAT", idat),
        png_chunk(b"IEND", b""),
    )) + b"trailing"


def jpeg_segment(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def sample_jpeg(orientation: int = 1) -> bytes:
    scan = b"\x12\xff\x00\x34\xff\xd0\x56"
    return b"".join((
        b"\xff\xd8",
        jpeg_segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"),
        jpeg_segment(0xE1, b"Exif\x00\x00" + exif_tiff(orientation, extra=b"GPS-ish\x00")),
        jpeg_segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta/>"),
        jpeg_segment(0xE2, b"ICC_PROFILE\x00\x01\x01profile"),
        jpeg_segment(0xE2, b"MPF\x00secondary"),
        jpeg_segment(0xED, b"Photoshop 3.0\x00iptc"),
        jpeg_segment(0xEE, b"Adobe\x00\x64\x00\x00\x00\x00\x01"),
        jpeg_segment(0xFE, b"made with private prompt"),
        jpeg_segment(0xDB, b"\x00" + bytes(64)),
        jpeg_segment(0xDA, b"\x01\x01\x00\x00\x3f\x00"),
        scan,
        jpeg_segment(0xFE, b"comment between scans"),
        jpeg_segment(0xDA, b"\x01\x01\x00\x00\x3f\x00"),
        scan,
        b"\xff\xd9",
        b"\xff\xd8second-image\xff\xd9",
    ))


def webp_chunk(kind: bytes, body: bytes) -> bytes:
    return kind + struct.pack("<I", len(body)) + body + b"\x00" * (len(body) & 1)


def sample_webp(orientation: int = 1) -> bytes:
    flags = 0x20 | 0x08 | 0x04
    vp8x = bytes([flags, 0, 0, 0]) + b"\x00\x00\x00" + b"\x00\x00\x00"
    body = b"WEBP" + b"".join((
        webp_chunk(b"VP8X", vp8x),
        webp_chunk(b"ICCP", b"profile"),
        webp_chunk(b"VP8L", b"\x2f\x00\x00\x00\x00"),
        webp_chunk(b"EXIF", exif_tiff(orientation, extra=b"Phone\x00")),
        webp_chunk(b"XMP ", b"<x:xmpmeta>private prompt</x:xmpmeta>"),
    ))
    return b"RIFF" + struct.pack("<I", len(body)) + body


def sample_gif() -> bytes:
    header = b"GIF89a" + struct.pack("<HH", 1, 1) + bytes([0x80, 0, 0]) + b"\x00\x00\x00\xff\xff\xff"
    loop = b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
    xmp = b"\x21\xff\x0bXMP DataXMP\x05hello\x00"
    comment = b"\x21\xfe\x0eprivate prompt\x00"
    control = b"\x21\xf9\x04\x00\x0a\x00\x00\x00"
    image = b"\x2c\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00"
    return header + loop + xmp + comment + control + image + b"\x3b"


class ImageMetadataTests(unittest.TestCase):
    def test_png_keeps_pixels_and_colour_but_drops_text_exif_time_and_private_chunks(self):
        original = sample_png()
        cleaned = strip_png(original)
        kinds = [kind for kind, _ in png_chunks(cleaned)]
        self.assertEqual(kinds, [b"IHDR", b"iCCP", b"IDAT", b"IEND"])
        self.assertEqual(dict(png_chunks(cleaned))[b"IDAT"], dict(png_chunks(original))[b"IDAT"])
        self.assertNotIn(b"private prompt", cleaned)
        self.assertNotIn(b"Phone", cleaned)

    def test_png_keeps_only_a_non_default_orientation(self):
        rotated = sample_png().replace(
            png_chunk(b"eXIf", exif_tiff(1, extra=b"Phone\x00")), png_chunk(b"eXIf", exif_tiff(6, extra=b"Phone\x00"))
        )
        exif = dict(png_chunks(strip_png(rotated)))[b"eXIf"]
        self.assertEqual(exif, minimal_exif(6))
        self.assertEqual(exif_orientation(exif), 6)

    def test_jpeg_keeps_jfif_icc_adobe_tables_and_scans_only(self):
        cleaned = strip_jpeg(sample_jpeg())
        for private in (b"Exif", b"xap", b"MPF", b"Photoshop", b"private prompt", b"between", b"second-image", b"GPS"):
            self.assertNotIn(private, cleaned)
        for kept in (b"JFIF", b"ICC_PROFILE", b"Adobe", b"\x12\xff\x00\x34\xff\xd0\x56"):
            self.assertIn(kept, cleaned)
        self.assertEqual(cleaned.count(b"\xff\xda"), 2)
        self.assertTrue(cleaned.endswith(b"\xff\xd9"))

    def test_jpeg_orientation_survives_as_a_minimal_exif(self):
        cleaned = strip_jpeg(sample_jpeg(orientation=8))
        self.assertIn(b"Exif\x00\x00" + minimal_exif(8), cleaned)
        self.assertNotIn(b"GPS", cleaned)

    def test_webp_drops_exif_and_xmp_and_clears_their_flags(self):
        cleaned = strip_webp(sample_webp())
        self.assertNotIn(b"EXIF", cleaned)
        self.assertNotIn(b"XMP ", cleaned)
        self.assertIn(b"ICCP", cleaned)
        self.assertEqual(cleaned[20] & 0x0C, 0)
        self.assertEqual(cleaned[20] & 0x20, 0x20)
        self.assertEqual(struct.unpack("<I", cleaned[4:8])[0] + 8, len(cleaned))

    def test_webp_orientation_survives(self):
        cleaned = strip_webp(sample_webp(orientation=3))
        self.assertIn(b"EXIF" + struct.pack("<I", len(minimal_exif(3))) + minimal_exif(3), cleaned)
        self.assertEqual(cleaned[20] & 0x08, 0x08)
        self.assertNotIn(b"Phone", cleaned)

    def test_gif_keeps_loop_and_frames_but_drops_comments_and_xmp(self):
        cleaned = strip_gif(sample_gif())
        self.assertIn(b"NETSCAPE2.0", cleaned)
        self.assertNotIn(b"XMP DataXMP", cleaned)
        self.assertNotIn(b"private prompt", cleaned)
        self.assertIn(b"\x2c\x00\x00\x00\x00\x01\x00\x01\x00", cleaned)
        self.assertTrue(cleaned.endswith(b"\x3b"))

    def test_unknown_files_are_returned_unchanged(self):
        self.assertEqual(strip_metadata(b"plain text", "a.txt"), b"plain text")

    def test_malformed_files_are_returned_unchanged_and_logged(self):
        for data, name in ((PNG_SIGNATURE + b"\x00\x00", "broken.png"), (b"\xff\xd8\xff\xe0", "x.jpg")):
            with self.subTest(name=name), self.assertLogs("backend.media_metadata", "WARNING"):
                self.assertEqual(strip_metadata(data, name), data)

    def test_delivery_and_upload_paths_use_the_cleaner(self):
        main = (Path(__file__).parent / "main.py").read_text(encoding="utf-8")
        fetch = main.split("async def fetch_comfyui_view(", 1)[1].split("\nasync def ", 1)[0]
        upload = main.split("async def upload_comfyui_input(", 1)[1].split("\nasync def ", 1)[0]
        self.assertIn("strip_metadata", fetch)
        self.assertIn("strip_metadata", upload)

    def test_comfyui_starts_without_metadata_unless_configured(self):
        start = (Path(__file__).resolve().parents[1] / "start.sh").read_text(encoding="utf-8")
        self.assertIn("local -a metadata_args=(--disable-metadata)", start)
        self.assertIn("COMFYUI_SAVE_METADATA", start)
        # The systemd unit makes .env inaccessible; reading it unguarded kills start.sh.
        self.assertIn('-r "$ROOT/.env"', start)


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg is not installed")
class RealMediaTests(unittest.TestCase):
    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp(prefix="mydgx-meta-test-"))
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)

    def ffmpeg(self, *args: str) -> None:
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", *args], check=True, timeout=60)

    def pixels(self, path: Path) -> bytes:
        return subprocess.run(
            [FFMPEG, "-nostdin", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
            capture_output=True, check=True, timeout=60,
        ).stdout

    def tags(self, path: Path) -> dict:
        probe = subprocess.run(
            [FFPROBE, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, check=True, timeout=60,
        )
        info = json.loads(probe.stdout)
        tags = dict(info.get("format", {}).get("tags", {}))
        for stream in info.get("streams", []):
            tags.update({f"stream:{key}": value for key, value in stream.get("tags", {}).items()})
        return tags

    def test_real_images_decode_to_identical_pixels(self):
        for suffix in (".png", ".jpg", ".webp", ".gif"):
            with self.subTest(suffix=suffix):
                source = self.scratch / f"in{suffix}"
                try:
                    self.ffmpeg("-f", "lavfi", "-i", "testsrc=size=64x48:duration=1", "-frames:v", "1", str(source))
                except subprocess.CalledProcessError:
                    self.skipTest(f"ffmpeg cannot encode {suffix}")
                data = source.read_bytes()
                if suffix == ".png":
                    after_ihdr = len(PNG_SIGNATURE) + 25
                    data = data[:after_ihdr] + png_chunk(b"tEXt", b"prompt\x00" + PROMPT) + data[after_ihdr:]
                elif suffix == ".jpg":
                    data = data[:2] + jpeg_segment(0xE1, b"Exif\x00\x00" + exif_tiff(1, extra=b"Phone\x00")) + data[2:]
                cleaned_path = self.scratch / f"out{suffix}"
                cleaned_path.write_bytes(strip_metadata(data, source.name))
                tainted = self.scratch / f"tainted{suffix}"
                tainted.write_bytes(data)
                self.assertEqual(self.pixels(cleaned_path), self.pixels(tainted))
                self.assertNotIn(b"private prompt", cleaned_path.read_bytes())
                self.assertNotIn(b"Phone", cleaned_path.read_bytes())

    def test_videos_are_remuxed_without_prompt_encoder_or_title(self):
        for suffix, codec in ((".mp4", "mpeg4"), (".webm", "libvpx-vp9")):
            with self.subTest(suffix=suffix):
                source = self.scratch / f"in{suffix}"
                try:
                    self.ffmpeg("-f", "lavfi", "-i", "testsrc=size=64x48:duration=1:rate=8", "-c:v", codec,
                                "-metadata", "prompt=private prompt", "-metadata", "title=secret",
                                "-metadata:s:v", "handler_name=MyHandler",
                                *(("-movflags", "use_metadata_tags") if suffix == ".mp4" else ()), str(source))
                except subprocess.CalledProcessError:
                    self.skipTest(f"{codec} encoder is not available")
                self.assertIn("private prompt", json.dumps(self.tags(source)).lower())
                cleaned_path = self.scratch / f"out{suffix}"
                cleaned_path.write_bytes(strip_metadata(source.read_bytes(), source.name))
                tags = self.tags(cleaned_path)
                dumped = json.dumps(tags).lower()
                for private in ("private prompt", "secret", "myhandler"):
                    self.assertNotIn(private, dumped)
                self.assertNotRegex(dumped, r"lav[fc]\d", "versioned encoder tags reveal the toolchain")
                self.assertEqual(self.pixels(cleaned_path), self.pixels(source))


if __name__ == "__main__":
    unittest.main()
