"""Synthetic logos for document tests.

No club's real logo may live in the repository: tests draw their own. Each
picture is built from plain PNG chunks, so the pixels are fixed by the code
and not by an image library.
"""

from __future__ import annotations

import struct
import zlib

from leonaid.domain.document_logos import CleanedLogo, clean_logo


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def png(
    width: int,
    height: int,
    pixel: object,
    *,
    extra_chunks: tuple[tuple[bytes, bytes], ...] = (),
) -> bytes:
    """An RGB PNG; ``pixel(x, y)`` returns the (r, g, b) of each pixel.

    ``extra_chunks`` are inserted before the image data, for metadata tests.
    """

    rows = []
    for y in range(height):
        row = bytearray(b"\x00")
        for x in range(width):
            row += bytes(pixel(x, y))  # type: ignore[operator]
        rows.append(bytes(row))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + b"".join(_chunk(kind, data) for kind, data in extra_chunks)
        + _chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
        + _chunk(b"IEND", b"")
    )


def _club(x: int, y: int) -> tuple[int, int, int]:
    """A wide mark: a blue bar with a gold ring on the left."""

    dx, dy = x - 60, y - 60
    if 1600 <= dx * dx + dy * dy <= 2500:
        return (242, 201, 76)
    if 130 <= x <= 470 and 40 <= y <= 80:
        return (0, 51, 141)
    return (255, 255, 255)


def _body(x: int, y: int) -> tuple[int, int, int]:
    """A tall mark: a red heart-like diamond above a green bar."""

    if abs(x - 50) + abs(y - 60) <= 40:
        return (200, 40, 60)
    if 20 <= x <= 80 and 130 <= y <= 150:
        return (40, 140, 80)
    return (255, 255, 255)


def club_logo() -> CleanedLogo:
    """The synthetic "Logo des Vereins": wide, 480 × 120 px."""

    return clean_logo(png(480, 120, _club))


def body_logo() -> CleanedLogo:
    """The synthetic "Logo des Zuwendungsempfängers": tall, 100 × 160 px."""

    return clean_logo(png(100, 160, _body))
