"""Logo uploads: only clean PNG/JPEG within the limits, without metadata.

Every picture here is built in code; no club's logo is part of the tests.
"""

from __future__ import annotations

import hashlib
import struct
import zlib

import fitz  # type: ignore[import-untyped]
import pytest

from leonaid.adapters.typst.document_assets import DocumentAssetError, place_logo
from leonaid.domain.document_logos import (
    JPEG,
    MAX_LOGO_BYTES,
    PNG,
    DocumentLogo,
    clean_logo,
)
from leonaid.domain.errors import DomainInvariantError
from tools.typst.synthetic_logos import body_logo, club_logo, png


def chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def stripes(x: int, y: int) -> tuple[int, int, int]:
    return (x * 8 % 256, y * 8 % 256, 128)


def pixels(content: bytes) -> tuple[int, int, bytes]:
    picture = fitz.Pixmap(content)
    if picture.n != 3 or picture.alpha:
        picture = fitz.Pixmap(fitz.csRGB, picture, 0)
    return picture.width, picture.height, bytes(picture.samples)


def jpeg(width: int = 40, height: int = 20) -> bytes:
    picture = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, width, height), False)
    picture.set_rect(picture.irect, (200, 30, 40))
    return bytes(picture.tobytes("jpg", jpg_quality=90))


def segment(marker: int, data: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(data) + 2) + data


def exif(orientation: int) -> bytes:
    # A little-endian TIFF header with one IFD entry: Orientation (0x0112).
    ifd = struct.pack("<H", 1) + struct.pack("<HHIHH", 0x0112, 3, 1, orientation, 0)
    tiff = b"II*\x00" + struct.pack("<I", 8) + ifd + struct.pack("<I", 0)
    return segment(0xE1, b"Exif\x00\x00" + tiff + b"Kamera Modell X")


def after_soi(content: bytes, *segments: bytes) -> bytes:
    return content[:2] + b"".join(segments) + content[2:]


def code_of(error: pytest.ExceptionInfo[DomainInvariantError]) -> str:
    return error.value.code


# --- PNG ----------------------------------------------------------------------


def test_a_png_keeps_its_pixels_and_reports_its_size() -> None:
    original = png(32, 16, stripes)
    cleaned = clean_logo(original)
    assert cleaned.media_type == PNG == "image/png"
    assert (cleaned.width, cleaned.height) == (32, 16)
    assert pixels(cleaned.content) == pixels(original)
    logo = cleaned.logo
    assert logo.sha256 == hashlib.sha256(cleaned.content).hexdigest()
    assert logo.size_bytes == len(cleaned.content)
    assert (logo.width, logo.height, logo.extension) == (32, 16, "png")
    assert logo.asset_name("issuer") == "issuer-logo.png"
    # Cleaning is idempotent: the stored file is its own clean form.
    assert clean_logo(cleaned.content).content == cleaned.content


def test_png_metadata_is_dropped_and_colour_information_kept() -> None:
    gamma = (b"gAMA", struct.pack(">I", 45455))
    original = png(
        8,
        8,
        stripes,
        extra_chunks=(
            gamma,
            (b"tEXt", b"Author\x00Erika Mustermann"),
            (b"iTXt", b"XML:com.adobe.xmp\x00\x00\x00\x00\x00<x:xmpmeta/>"),
            (b"tIME", struct.pack(">HBBBBB", 2026, 11, 7, 12, 0, 0)),
            (b"eXIf", b"MM\x00*\x00\x00\x00\x08\x00\x00"),
        ),
    )
    trailing = original[:-12] + chunk(b"zTXt", b"Comment\x00\x00x") + original[-12:]
    cleaned = clean_logo(trailing).content
    for dropped in (b"tEXt", b"iTXt", b"tIME", b"eXIf", b"zTXt", b"Erika"):
        assert dropped not in cleaned
    assert chunk(*gamma) in cleaned
    assert pixels(cleaned) == pixels(original)


def test_split_image_data_is_merged() -> None:
    whole = png(16, 16, stripes)
    start = whole.index(b"IDAT") - 4
    (length,) = struct.unpack(">I", whole[start : start + 4])
    data = whole[start + 8 : start + 8 + length]
    split = (
        whole[:start]
        + chunk(b"IDAT", data[:10])
        + chunk(b"IDAT", data[10:])
        + whole[start + 12 + length :]
    )
    assert clean_logo(split).content == clean_logo(whole).content


def broken_png() -> list[bytes]:
    good = png(8, 8, stripes)
    idat = good.index(b"IDAT") - 4
    header = good[8:33]
    return [
        good[:-1],  # cut off
        good[:20] + bytes([good[20] ^ 0xFF]) + good[21:],  # CRC no longer fits
        good[:8] + good[33:],  # no IHDR
        good[:idat] + good[-12:],  # no image data
        good[:-12],  # no IEND
        # An unknown critical chunk a viewer must not skip.
        good[:33] + chunk(b"ABCD", b"x") + good[33:],
        # Two runs of image data with a chunk in between.
        good[:-12] + chunk(b"tEXt", b"a\x00b") + good[idat:-12] + good[-12:],
        # A palette image without a palette.
        good[:8]
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 3, 0, 0, 0))
        + good[33:],
        # Bit depth 7 does not exist.
        good[:8]
        + chunk(b"IHDR", header[8:16] + bytes([7]) + header[17:21])
        + good[33:],
    ]


@pytest.mark.parametrize("content", broken_png())
def test_broken_pngs_are_refused(content: bytes) -> None:
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(content)
    assert code_of(error) == "document_logo_invalid"


def test_image_data_must_match_the_promised_size() -> None:
    # The header promises 8 × 8, the data holds 8 × 4: refused.
    short = png(8, 4, stripes)
    lying = (
        short[:8]
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
        + short[33:]
    )
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(lying)
    assert code_of(error) == "document_logo_invalid"


def test_a_compression_bomb_is_refused_without_inflating_it() -> None:
    # 64 MiB of zeros promised as a 10 × 10 picture.
    bomb = zlib.compress(b"\x00" * (64 << 20), 9)
    content = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 10, 10, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", bomb)
        + chunk(b"IEND", b"")
    )
    assert len(content) < MAX_LOGO_BYTES
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(content)
    assert code_of(error) == "document_logo_invalid"


@pytest.mark.parametrize(("width", "height"), ((4001, 1), (1, 4001), (0, 10), (10, 0)))
def test_pixel_dimensions_are_limited(width: int, height: int) -> None:
    content = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b""))
        + chunk(b"IEND", b"")
    )
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(content)
    assert code_of(error) == "document_logo_dimensions_invalid"


def test_the_largest_allowed_picture_passes() -> None:
    # 4000 × 1 and 1 × 4000: the limits themselves are allowed.
    assert clean_logo(png(4000, 1, lambda x, y: (0, 0, 0))).width == 4000
    assert clean_logo(png(1, 4000, lambda x, y: (0, 0, 0))).height == 4000


def test_files_over_2_mib_are_refused() -> None:
    content = png(8, 8, stripes)
    padded = (
        content[:33] + chunk(b"tEXt", b"x\x00" + b"y" * MAX_LOGO_BYTES) + content[33:]
    )
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(padded)
    assert code_of(error) == "document_logo_too_large"


# --- JPEG ---------------------------------------------------------------------


def test_a_jpeg_keeps_its_pixels_and_loses_its_metadata() -> None:
    original = jpeg()
    tagged = after_soi(
        original,
        exif(1),
        segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta>Erika</x:xmpmeta>"),
        segment(0xED, b"Photoshop 3.0\x00IPTC Erika"),
        segment(0xFE, b"Fotografiert von Erika Mustermann"),
    )
    cleaned = clean_logo(tagged)
    assert cleaned.media_type == JPEG == "image/jpeg"
    assert (cleaned.width, cleaned.height) == (40, 20)
    assert b"Erika" not in cleaned.content
    assert b"Exif" not in cleaned.content and b"Kamera" not in cleaned.content
    assert pixels(cleaned.content) == pixels(original)
    assert cleaned.logo.extension == "jpg"
    assert clean_logo(cleaned.content).content == cleaned.content


def test_a_jfif_thumbnail_is_dropped() -> None:
    original = jpeg()
    assert original[2:4] == b"\xff\xe0"
    (length,) = struct.unpack(">H", original[4:6])
    jfif = original[6 : 4 + length]
    # A 2 × 1 RGB thumbnail inside the JFIF header.
    with_thumbnail = jfif[:12] + bytes((2, 1)) + b"\x11\x22\x33\x44\x55\x66"
    content = original[:2] + segment(0xE0, with_thumbnail) + original[4 + length :]
    cleaned = clean_logo(content).content
    assert b"\x11\x22\x33\x44\x55\x66" not in cleaned
    assert pixels(cleaned) == pixels(original)


@pytest.mark.parametrize("orientation", (3, 6, 8))
def test_a_jpeg_turned_only_by_exif_is_refused(orientation: int) -> None:
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(after_soi(jpeg(), exif(orientation)))
    assert code_of(error) == "document_logo_rotated"


def frame_with(components: int, marker: int = 0xC0) -> bytes:
    original = jpeg()
    # The encoder writes a baseline (C0) or a progressive (C2) frame.
    start = next(
        index
        for index in range(2, len(original) - 1)
        if original[index] == 0xFF and original[index + 1] in (0xC0, 0xC1, 0xC2)
    )
    (length,) = struct.unpack(">H", original[start + 2 : start + 4])
    data = bytearray(original[start + 4 : start + 2 + length])
    data[5] = components
    return (
        original[:start] + segment(marker, bytes(data)) + original[start + 2 + length :]
    )


def test_cmyk_jpegs_are_refused() -> None:
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(frame_with(4))
    assert code_of(error) == "document_logo_jpeg_unsupported"


@pytest.mark.parametrize("marker", (0xC3, 0xC9, 0xCB))
def test_lossless_and_arithmetic_jpegs_are_refused(marker: int) -> None:
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(frame_with(3, marker))
    assert code_of(error) == "document_logo_jpeg_unsupported"


@pytest.mark.parametrize(
    "content",
    (
        b"\xff\xd8\xff\xd9",  # no frame, no scan
        b"\xff\xd8\xff\xe0\x00",  # cut in a segment
        b"\xff\xd8\xff\xda\x00\x02\xff\xd9",  # scan before a frame
    ),
)
def test_broken_jpegs_are_refused(content: bytes) -> None:
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(content)
    assert code_of(error) == "document_logo_invalid"


def test_a_truncated_jpeg_without_end_is_refused() -> None:
    original = jpeg()
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(original[: original.rindex(b"\xff\xd9")])
    assert code_of(error) == "document_logo_invalid"


# --- other files ----------------------------------------------------------------


@pytest.mark.parametrize(
    "content",
    (
        b"GIF89a\x01\x00\x01\x00\x00\x00\x00;",
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        b"%PDF-1.7\n",
        b"RIFF\x00\x00\x00\x00WEBPVP8 ",
    ),
)
def test_only_png_and_jpeg_are_accepted(content: bytes) -> None:
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(content)
    assert code_of(error) == "document_logo_media_type_unsupported"


def test_an_empty_file_is_refused() -> None:
    with pytest.raises(DomainInvariantError) as error:
        clean_logo(b"")
    assert code_of(error) == "document_logo_empty"


def test_a_snapshot_reference_round_trips_and_checks_itself() -> None:
    logo = club_logo().logo
    assert DocumentLogo.from_payload(logo.payload()) == logo
    assert DocumentLogo.optional_from_payload(None) is None
    for wrong in (
        {**logo.payload(), "sha256": "abc"},
        {**logo.payload(), "mediaType": "image/gif"},
        {**logo.payload(), "width": 4001},
        {**logo.payload(), "sizeBytes": MAX_LOGO_BYTES + 1},
        "logo.png",
    ):
        with pytest.raises(DomainInvariantError):
            DocumentLogo.from_payload(wrong)


# --- placing a logo on the page -------------------------------------------------


def test_a_wide_logo_is_limited_by_its_width_and_keeps_its_ratio() -> None:
    cleaned = club_logo()  # 480 × 120
    assets: dict[str, bytes] = {}
    placed = place_logo(
        cleaned.logo,
        role="issuer",
        contents={cleaned.logo.sha256: cleaned.content},
        assets=assets,
        max_width_mm=60,
        max_height_mm=20,
    )
    assert placed == {"file": "issuer-logo.png", "width": 60.0, "height": 15.0}
    assert assets == {"issuer-logo.png": cleaned.content}


def test_a_tall_logo_is_limited_by_its_height() -> None:
    cleaned = body_logo()  # 100 × 160
    assets: dict[str, bytes] = {}
    placed = place_logo(
        cleaned.logo,
        role="body",
        contents={cleaned.logo.sha256: cleaned.content},
        assets=assets,
        max_width_mm=80,
        max_height_mm=20,
    )
    assert placed == {"file": "body-logo.png", "width": 12.5, "height": 20.0}


def test_no_logo_places_nothing() -> None:
    assets: dict[str, bytes] = {}
    assert (
        place_logo(
            None,
            role="issuer",
            contents={},
            assets=assets,
            max_width_mm=60,
            max_height_mm=20,
        )
        is None
    )
    assert assets == {}


def test_a_logo_whose_content_differs_from_the_snapshot_is_refused() -> None:
    cleaned = club_logo()
    other = body_logo()
    for contents in ({}, {cleaned.logo.sha256: other.content}):
        with pytest.raises(DocumentAssetError):
            place_logo(
                cleaned.logo,
                role="issuer",
                contents=contents,
                assets={},
                max_width_mm=60,
                max_height_mm=20,
            )
