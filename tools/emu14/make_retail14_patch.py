#!/usr/bin/env python3
"""Make shadowmountplus-1.7beta13-kit14.elf from the official 1.7beta13 file.

One byte changes: in the payload's own ShellCore table, the "14.00" row is
marked Retail (0). This console answers the system's "genuine TestKit" check
with yes (the jailbreak's Debug Settings change does that), so the payload
looks for a TestKit row for 14.00, finds none, and installs no hooks. The row
is re-marked TestKit (2) so that the same retail 14.00 addresses are used.
The payload still checks the original bytes in ShellCore before it writes.
"""
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "shadowmountplus-1.7beta13.elf")
DST = os.path.join(HERE, "shadowmountplus-1.7beta13-kit14.elf")
SRC_SHA = "726728b27aa1954e6bc1bf5a7559da0c5c7981abc890cb517c219700ceab37cb"
ROW = 0x244AC0          # file offset of the 14.00 row
ROW_BYTES = struct.pack("<HHIQQQQ", 0x1400, 0, 0, 0, 0x19844B0, 0x3B50, 0x197E1B0) \
    + b"".join(struct.pack("<QB7x", off, n) for off, n in
               ((0x68AD10, 12), (0x6D8477, 5), (0x31CF30, 12), (0x31A1A0, 12)))

data = bytearray(open(SRC, "rb").read())
if hashlib.sha256(data).hexdigest() != SRC_SHA:
    sys.exit("the source file is not the official 1.7beta13 file")
if bytes(data[ROW:ROW + len(ROW_BYTES)]) != ROW_BYTES or data.count(ROW_BYTES) != 1:
    sys.exit("the 14.00 row is not where it is expected")
data[ROW + 4] = 2       # kit: Retail (0) -> TestKit (2)
with open(DST, "wb") as f:
    f.write(data)
print(hashlib.sha256(data).hexdigest(), DST)
