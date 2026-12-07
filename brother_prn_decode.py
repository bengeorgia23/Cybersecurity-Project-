#!/usr/bin/env python3
"""
brother_prn_decode.py - turn a Brother laser print job (.prn) into PNG images.

Usage:
    python3 brother_prn_decode.py packet.prn            # writes packet-1.png, packet-2.png, ...
    python3 brother_prn_decode.py packet.prn myoutput   # writes myoutput-1.png, ...

No third-party libraries needed (Python 3.6+).

What it does
------------
Brother's low-cost laser printers (e.g. HL-L2xxx series) take print jobs in a
PJL wrapper around a proprietary raster format. The job looks like PCL
("ESC*b1030m ... 1030M") but is NOT standard PCL, so normal PCL renderers fail.
The raster data is only compressed, not encrypted: each page is a series of
blocks ("<size>w" + data), each block holds rows, and each row is stored as
a list of "edits" against the previous row (repeat runs / literal bytes).

Credit
------
The file format was reverse-engineered by Peter De Wachter in the open-source
brlaser project (https://github.com/pdewacht/brlaser, GPL v2+). This script is
a Python port of that project's src/brdecode.cc, so it is distributed under
the same license (GPL v2 or later).

Only use this on print jobs you own or are authorized to analyze.
"""

import struct
import sys
import zlib

MAX_LINE_SIZE = 2000  # bytes per row (same safety limit as brdecode.cc)


class DecodeError(Exception):
    pass


class Reader:
    def __init__(self, data):
        self.d = data
        self.i = 0

    def get(self):
        if self.i >= len(self.d):
            raise DecodeError("Unexpected end of file")
        b = self.d[self.i]
        self.i += 1
        return b

    def read_overflow(self):
        total = 0
        while True:
            ch = self.get()
            total += ch
            if ch != 255:
                return total


def decode_pages(data):
    """Yield each page as a list of rows (each row is a bytearray, 1 bit/pixel, 1 = black)."""
    r = Reader(data)
    while True:
        page = []
        line = bytearray()
        in_esc = False
        seen_any = False
        while r.i < len(data):
            ch = r.get()
            if ch == 0x0C:  # form feed = end of page
                break
            elif ch == 0x1B:  # ESC
                in_esc = True
            elif in_esc and ch == ord("w"):
                # raster block: 2-byte row count, then that many rows
                count = (r.get() << 8) | r.get()
                for _ in range(count):
                    line = read_line(r, line)
                    page.append(bytearray(line))
                    seen_any = True
            elif in_esc and ord("A") <= ch <= ord("Z"):
                in_esc = False
        if not page:
            return
        yield page


def read_line(r, line):
    num_edits = r.get()
    if num_edits == 255:
        return bytearray()  # blank row
    line = bytearray(line)  # start from the previous row
    offset = 0
    for _ in range(num_edits):
        cmd = r.get()
        if cmd & 0x80:
            # "repeat" edit: skip some bytes, then fill a run with one byte value
            skip = (cmd >> 5) & 3
            if skip == 3:
                skip += r.read_overflow()
            count = cmd & 31
            if count == 31:
                count += r.read_overflow()
            count += 2
            value = r.get()
            end = offset + skip + count
            if end > MAX_LINE_SIZE:
                raise DecodeError("Unreasonably long line")
            if end > len(line):
                line.extend(bytes(end - len(line)))
            offset += skip
            line[offset:offset + count] = bytes([value]) * count
            offset += count
        else:
            # "substitute" edit: skip some bytes, then copy literal bytes
            skip = (cmd >> 3) & 15
            if skip == 15:
                skip += r.read_overflow()
            count = cmd & 7
            if count == 7:
                count += r.read_overflow()
            count += 1
            end = offset + skip + count
            if end > MAX_LINE_SIZE:
                raise DecodeError("Unreasonably long line")
            if end > len(line):
                line.extend(bytes(end - len(line)))
            offset += skip
            for k in range(count):
                line[offset + k] = r.get()
            offset += count
    return line


def write_png(path, page):
    """Write a 1-bit grayscale PNG (no external libraries)."""
    width_bytes = max(len(row) for row in page)
    width = width_bytes * 8
    height = len(page)
    raw = bytearray()
    for row in page:
        raw.append(0)  # PNG filter type: none
        padded = bytes(row) + bytes(width_bytes - len(row))
        # Printer data: 1 = black. PNG 1-bit grayscale: 0 = black. So invert.
        raw.extend(b ^ 0xFF for b in padded)

    def chunk(tag, body):
        c = struct.pack(">I", len(body)) + tag + body
        return c + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)
    return width, height


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    src = sys.argv[1]
    prefix = sys.argv[2] if len(sys.argv) > 2 else src.rsplit(".", 1)[0]
    with open(src, "rb") as f:
        data = f.read()
    n = 0
    try:
        for n, page in enumerate(decode_pages(data), start=1):
            out = "%s-%d.png" % (prefix, n)
            w, h = write_png(out, page)
            print("Wrote %s (%d x %d pixels)" % (out, w, h))
    except DecodeError as e:
        print("Decode error:", e)
        sys.exit(1)
    if n == 0:
        print("No Brother raster pages found. This file may use a different format.")
        sys.exit(1)


if __name__ == "__main__":
    main()
