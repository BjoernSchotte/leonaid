"""Logos on generated documents: the club's and the receiving body's.

An uploaded logo is checked and cleaned before it is stored: only PNG and
JPEG, recognised by their bytes, never by the name or the declared type;
the dimensions are read from the file itself; metadata (text chunks, Exif,
XMP, IPTC, comments) is removed. What remains is stored content-addressed:
the SHA-256 of the cleaned bytes names the logo everywhere, in the legal
configuration and in every document snapshot.

Pure standard library: the checks read the container formats only and never
decode pixels, so a hostile file cannot reach an image codec here. Typst
decodes the image when a document is rendered.
"""

from __future__ import annotations

import hashlib
import re
import struct
import zlib
from dataclasses import dataclass

from leonaid.domain.errors import DomainInvariantError

PNG = "image/png"
JPEG = "image/jpeg"
LOGO_MEDIA_TYPES = frozenset({PNG, JPEG})
MAX_LOGO_BYTES = 2 * 1024 * 1024
MAX_LOGO_PIXELS = 4000
SHA256 = re.compile(r"^[0-9a-f]{64}$")

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Chunks that describe the pixels; everything else (tEXt, zTXt, iTXt, tIME,
# eXIf, pHYs, bKGD, APNG frames, private chunks) is dropped.
_PNG_KEPT = frozenset(
    {b"IHDR", b"PLTE", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT"}
)
# Allowed bit depths per colour type (PNG specification, table 11.1).
_PNG_DEPTHS = {
    0: {1, 2, 4, 8, 16},
    2: {8, 16},
    3: {1, 2, 4, 8},
    4: {8, 16},
    6: {8, 16},
}
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
# Baseline, extended sequential and progressive Huffman JPEG. Lossless and
# arithmetic-coded variants are rare and not reliably rendered.
_JPEG_FRAMES = frozenset({0xC0, 0xC1, 0xC2})
_JPEG_UNSUPPORTED_FRAMES = frozenset(
    {0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)


def _invalid(message: str, code: str = "document_logo_invalid") -> DomainInvariantError:
    return DomainInvariantError(code, message)


@dataclass(frozen=True, slots=True)
class DocumentLogo:
    """A stored logo as the legal configuration and the documents name it."""

    sha256: str
    media_type: str
    width: int
    height: int
    size_bytes: int

    def __post_init__(self) -> None:
        if SHA256.fullmatch(self.sha256) is None:
            raise _invalid("Die Prüfsumme des Logos ist ungültig.")
        if self.media_type not in LOGO_MEDIA_TYPES:
            raise _invalid(
                "Ein Logo muss eine PNG- oder JPEG-Datei sein.",
                "document_logo_media_type_unsupported",
            )
        if not (
            1 <= self.width <= MAX_LOGO_PIXELS and 1 <= self.height <= MAX_LOGO_PIXELS
        ):
            raise _invalid(
                f"Ein Logo darf höchstens {MAX_LOGO_PIXELS} × {MAX_LOGO_PIXELS} "
                "Pixel groß sein.",
                "document_logo_dimensions_invalid",
            )
        if not 1 <= self.size_bytes <= MAX_LOGO_BYTES:
            raise _invalid(
                "Ein Logo darf höchstens 2 MiB groß sein.",
                "document_logo_too_large",
            )

    @property
    def extension(self) -> str:
        return "png" if self.media_type == PNG else "jpg"

    def asset_name(self, role: str) -> str:
        """The file name next to the Typst template, e.g. ``issuer-logo.png``."""

        return f"{role}-logo.{self.extension}"

    def payload(self) -> dict[str, object]:
        return {
            "sha256": self.sha256,
            "mediaType": self.media_type,
            "width": self.width,
            "height": self.height,
            "sizeBytes": self.size_bytes,
        }

    @classmethod
    def from_payload(cls, payload: object) -> DocumentLogo:
        if not isinstance(payload, dict):
            raise _invalid("Der gespeicherte Logo-Bezug ist ungültig.")
        try:
            return cls(
                sha256=str(payload["sha256"]),
                media_type=str(payload["mediaType"]),
                width=int(payload["width"]),
                height=int(payload["height"]),
                size_bytes=int(payload["sizeBytes"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise _invalid("Der gespeicherte Logo-Bezug ist ungültig.") from error

    @classmethod
    def optional_from_payload(cls, payload: object) -> DocumentLogo | None:
        return None if payload is None else cls.from_payload(payload)


@dataclass(frozen=True, slots=True)
class CleanedLogo:
    """The bytes to store, without metadata, and what they show."""

    content: bytes
    media_type: str
    width: int
    height: int

    @property
    def logo(self) -> DocumentLogo:
        return DocumentLogo(
            sha256=hashlib.sha256(self.content).hexdigest(),
            media_type=self.media_type,
            width=self.width,
            height=self.height,
            size_bytes=len(self.content),
        )


def clean_logo(content: bytes) -> CleanedLogo:
    """Check an uploaded logo and remove its metadata.

    Raises ``DomainInvariantError`` with a German message for everything
    that is not a well-formed PNG or JPEG within the limits.
    """

    if not content:
        raise _invalid("Die Logo-Datei ist leer.", "document_logo_empty")
    if len(content) > MAX_LOGO_BYTES:
        raise _invalid(
            "Ein Logo darf höchstens 2 MiB groß sein.", "document_logo_too_large"
        )
    if content.startswith(_PNG_SIGNATURE):
        cleaned = _clean_png(content)
    elif content.startswith(b"\xff\xd8\xff"):
        cleaned = _clean_jpeg(content)
    else:
        raise _invalid(
            "Ein Logo muss eine PNG- oder JPEG-Datei sein.",
            "document_logo_media_type_unsupported",
        )
    _require_dimensions(cleaned.width, cleaned.height)
    return cleaned


def _require_dimensions(width: int, height: int) -> None:
    if not (1 <= width <= MAX_LOGO_PIXELS and 1 <= height <= MAX_LOGO_PIXELS):
        raise _invalid(
            f"Ein Logo darf höchstens {MAX_LOGO_PIXELS} × {MAX_LOGO_PIXELS} "
            f"Pixel groß sein (diese Datei: {width} × {height}).",
            "document_logo_dimensions_invalid",
        )


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def _clean_png(content: bytes) -> CleanedLogo:
    broken = "Die PNG-Datei ist beschädigt oder unvollständig."
    offset = len(_PNG_SIGNATURE)
    kept: list[bytes] = []
    idat: list[bytes] = []
    header: tuple[int, int, int, int, int] | None = None
    idat_closed = False
    ended = False
    while offset < len(content):
        if offset + 8 > len(content):
            raise _invalid(broken)
        (length,) = struct.unpack(">I", content[offset : offset + 4])
        kind = content[offset + 4 : offset + 8]
        start = offset + 8
        end = start + length
        if length > 0x7FFFFFFF or end + 4 > len(content):
            raise _invalid(broken)
        data = content[start:end]
        (crc,) = struct.unpack(">I", content[end : end + 4])
        if zlib.crc32(kind + data) & 0xFFFFFFFF != crc:
            raise _invalid(broken)
        offset = end + 4
        if not kind.isalpha():
            raise _invalid(broken)
        if header is None:
            if kind != b"IHDR" or length != 13:
                raise _invalid(broken)
            width, height, depth, colour, compression, filtering, interlace = (
                struct.unpack(">IIBBBBB", data)
            )
            if (
                depth not in _PNG_DEPTHS.get(colour, set())
                or compression != 0
                or filtering != 0
                or interlace not in (0, 1)
            ):
                raise _invalid(broken)
            _require_dimensions(width, height)
            header = (width, height, depth, colour, interlace)
            kept.append(_png_chunk(kind, data))
            continue
        if kind == b"IEND":
            ended = True
            break
        if kind == b"IDAT":
            # The image data is one run of consecutive IDAT chunks.
            if idat_closed:
                raise _invalid(broken)
            idat.append(data)
            continue
        if idat:
            # Chunks after the image data (text, time) are dropped.
            idat_closed = True
            if kind[0:1].isupper():
                raise _invalid(broken)
            continue
        if kind in _PNG_KEPT:
            kept.append(_png_chunk(kind, data))
        elif kind[0:1].isupper():
            # An unknown critical chunk: a viewer must not ignore it.
            raise _invalid(broken)
    if header is None or not idat or not ended:
        raise _invalid(broken)
    width, height, depth, colour, interlace = header
    if colour == 3 and not any(chunk[4:8] == b"PLTE" for chunk in kept):
        raise _invalid(broken)
    image_data = b"".join(idat)
    _require_png_data(image_data, width, height, depth, colour, interlace)
    cleaned = (
        _PNG_SIGNATURE
        + b"".join(kept)
        + _png_chunk(b"IDAT", image_data)
        + _png_chunk(b"IEND", b"")
    )
    return CleanedLogo(content=cleaned, media_type=PNG, width=width, height=height)


def _png_raw_size(
    width: int, height: int, depth: int, colour: int, interlace: int
) -> int:
    bits = depth * _PNG_CHANNELS[colour]

    def size(columns: int, rows: int) -> int:
        if columns == 0 or rows == 0:
            return 0
        return rows * (1 + (columns * bits + 7) // 8)

    if interlace == 0:
        return size(width, height)
    # Adam7: seven passes over sub-images.
    passes = (
        (0, 0, 8, 8),
        (4, 0, 8, 8),
        (0, 4, 4, 8),
        (2, 0, 4, 4),
        (0, 2, 2, 4),
        (1, 0, 2, 2),
        (0, 1, 1, 2),
    )
    return sum(
        size(
            (width - x0 + dx - 1) // dx if width > x0 else 0,
            (height - y0 + dy - 1) // dy if height > y0 else 0,
        )
        for x0, y0, dx, dy in passes
    )


def _require_png_data(
    data: bytes, width: int, height: int, depth: int, colour: int, interlace: int
) -> None:
    """The compressed image data inflates to exactly the size the header
    promises. Streams in slices, so a compression bomb never grows in
    memory beyond the promised size."""

    expected = _png_raw_size(width, height, depth, colour, interlace)
    inflater = zlib.decompressobj()
    produced = 0
    pending = data
    try:
        while pending or not inflater.eof:
            chunk = inflater.decompress(pending, 1 << 20)
            produced += len(chunk)
            if produced > expected:
                break
            pending = inflater.unconsumed_tail
            if not chunk and not pending:
                break
    except zlib.error as error:
        raise _invalid("Die PNG-Datei ist beschädigt oder unvollständig.") from error
    if produced != expected or not inflater.eof:
        raise _invalid("Die PNG-Datei ist beschädigt oder unvollständig.")


def _exif_orientation(segment: bytes) -> int:
    """The Exif orientation tag of an APP1 segment; 1 when absent."""

    if not segment.startswith(b"Exif\x00\x00"):
        return 1
    tiff = segment[6:]
    if tiff[:2] == b"II":
        order = "<"
    elif tiff[:2] == b"MM":
        order = ">"
    else:
        return 1
    try:
        (first,) = struct.unpack(order + "I", tiff[4:8])
        (count,) = struct.unpack(order + "H", tiff[first : first + 2])
        for index in range(count):
            entry = first + 2 + index * 12
            tag, kind, _number = struct.unpack(order + "HHI", tiff[entry : entry + 8])
            if tag == 0x0112 and kind == 3:
                (value,) = struct.unpack(order + "H", tiff[entry + 8 : entry + 10])
                return int(value)
    except struct.error:
        return 1
    return 1


def _clean_jpeg(content: bytes) -> CleanedLogo:
    broken = "Die JPEG-Datei ist beschädigt oder unvollständig."
    output = bytearray(b"\xff\xd8")
    offset = 2
    size: tuple[int, int] | None = None
    while True:
        # Fill bytes (0xFF) may precede a marker.
        while offset < len(content) and content[offset] == 0xFF:
            offset += 1
        if offset >= len(content):
            raise _invalid(broken)
        marker = content[offset]
        offset += 1
        if marker == 0xD9 or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            # EOI before any scan, or a stray restart marker.
            raise _invalid(broken)
        if offset + 2 > len(content):
            raise _invalid(broken)
        (length,) = struct.unpack(">H", content[offset : offset + 2])
        if length < 2 or offset + length > len(content):
            raise _invalid(broken)
        segment = content[offset + 2 : offset + length]
        whole = b"\xff" + bytes([marker]) + content[offset : offset + length]
        offset += length
        if marker in _JPEG_UNSUPPORTED_FRAMES:
            raise _invalid(
                "Dieses JPEG-Verfahren wird nicht unterstützt. Bitte das Logo "
                "als normales JPEG oder als PNG speichern.",
                "document_logo_jpeg_unsupported",
            )
        if marker in _JPEG_FRAMES:
            if len(segment) < 6:
                raise _invalid(broken)
            precision, height, width, components = struct.unpack(">BHHB", segment[:6])
            if precision != 8 or height == 0 or width == 0:
                raise _invalid(broken)
            if components not in (1, 3):
                raise _invalid(
                    "CMYK-JPEGs werden nicht unterstützt. Bitte das Logo als "
                    "RGB-JPEG oder als PNG speichern.",
                    "document_logo_jpeg_unsupported",
                )
            _require_dimensions(width, height)
            size = (width, height)
            output += whole
        elif marker == 0xE1:
            # Exif or XMP: dropped. A rotated photo would turn on the page.
            if _exif_orientation(segment) not in (0, 1):
                raise _invalid(
                    "Das Logo ist nur per Exif-Angabe gedreht. Bitte es "
                    "gerade gedreht speichern und erneut hochladen.",
                    "document_logo_rotated",
                )
        elif marker == 0xE0:
            if segment.startswith((b"JFIF\x00", b"JFXX\x00")):
                # Only the JFIF header, without an embedded thumbnail.
                if segment.startswith(b"JFIF\x00") and len(segment) >= 14:
                    header = segment[:12] + b"\x00\x00"
                    output += b"\xff\xe0" + struct.pack(">H", len(header) + 2) + header
        elif marker == 0xE2:
            if segment.startswith(b"ICC_PROFILE\x00"):
                output += whole
        elif marker == 0xEE:
            # Adobe: the colour transform the decoder needs.
            if segment.startswith(b"Adobe"):
                output += whole
        elif 0xE3 <= marker <= 0xEF or marker == 0xFE:
            # Other application segments (IPTC, …) and comments.
            pass
        elif marker == 0xDA:
            if size is None:
                raise _invalid(broken)
            output += whole
            end = content.rfind(b"\xff\xd9")
            if end < offset:
                raise _invalid(broken)
            # The scan data and every later scan of a progressive file.
            output += content[offset : end + 2]
            break
        elif marker in (0xC4, 0xDB, 0xDD, 0xCC):
            output += whole
        else:
            raise _invalid(broken)
    assert size is not None
    return CleanedLogo(
        content=bytes(output), media_type=JPEG, width=size[0], height=size[1]
    )
