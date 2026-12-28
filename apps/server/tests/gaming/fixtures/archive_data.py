"""Two tiny uncompressed RAR fixtures. No proprietary tool or external files.

Each stores the same test program and asset as build_api. Changing a payload
leaves the checksums in its header intact so the reader must reject it.
"""

from struct import pack
from zlib import crc32

FILES = [(b"game", b"\x7fELFdemo"), (b"asset.dat", b"asset")]


def rar4(volume=False):
    # The low 16 bits of the header CRC precede the header in RAR 4.
    def header(kind, flags=0, fields=b""):
        body = pack("<BHH", kind, flags, 7 + len(fields)) + fields
        return pack("<H", crc32(body) & 0xFFFF) + body

    data = b"Rar!\x1a\x07\x00" + header(0x73, int(volume), bytes(6))
    for name, payload in FILES:
        fields = pack(
            "<IIBIIBBHI",
            len(payload),
            len(payload),
            3,
            crc32(payload),
            0,
            20,
            0x30,
            len(name),
            0o100644,
        )
        data += header(0x74, 0x8000, fields + name) + payload
    return data + header(0x7B, 0x4000)


def rar5(volume=False):
    # All variable-length fields here fit in a single byte.
    def header(fields):
        body = bytes([len(fields)]) + fields
        return pack("<I", crc32(body)) + body

    data = b"Rar!\x1a\x07\x01\x00" + header(bytes([1, 0, int(volume)]))
    for name, payload in FILES:
        fields = (
            bytes([2, 2, len(payload), 4, len(payload), 32])
            + pack("<I", crc32(payload))
            + bytes([0, 0, len(name)])
            + name
        )
        data += header(fields) + payload
    return data + header(b"\x05\x04\x00")
