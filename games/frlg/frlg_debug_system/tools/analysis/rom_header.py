#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GBA ROM ヘッダ（0x00-0xBF）を解析して表示する。

使い方: python rom_header.py <rom> [<rom> ...]
"""
import sys, hashlib, os

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

FIELDS = [
    ("entry_point",      0x00, 4),
    ("nintendo_logo",    0x04, 156),
    ("game_title",       0xA0, 12),
    ("game_code",        0xAC, 4),
    ("maker_code",       0xB0, 2),
    ("fixed_0x96",       0xB2, 1),
    ("main_unit_code",   0xB3, 1),
    ("device_type",      0xB4, 1),
    ("reserved_1",       0xB5, 7),
    ("software_version", 0xBC, 1),
    ("complement_check", 0xBD, 1),
    ("reserved_2",       0xBE, 2),
]


def header_checksum(hdr: bytes) -> int:
    """0xA0-0xBC の総和から算出する complement check（0xBD の正解値）。"""
    s = 0
    for b in hdr[0xA0:0xBD]:
        s += b
    return (-(0x19 + s)) & 0xFF


def analyze(path: str) -> dict:
    with open(path, "rb") as f:
        hdr = f.read(0xC0)
        f.seek(0)
        h1 = hashlib.sha1()
        h2 = hashlib.sha256()
        size = 0
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            h1.update(chunk)
            h2.update(chunk)
    out = {
        "path": path,
        "size": size,
        "sha1": h1.hexdigest(),
        "sha256": h2.hexdigest(),
        "logo_sha1": hashlib.sha1(hdr[0x04:0x04 + 156]).hexdigest(),
        "checksum_stored": hdr[0xBD],
        "checksum_calc": header_checksum(hdr),
    }
    for name, off, ln in FIELDS:
        raw = hdr[off:off + ln]
        if name == "nintendo_logo":
            continue
        if name in ("game_title", "game_code", "maker_code"):
            out[name] = raw.decode("ascii", "replace")
        elif ln == 1:
            out[name] = raw[0]
        else:
            out[name] = raw.hex()
    return out


def main(argv):
    for p in argv:
        if not os.path.exists(p):
            print("見つからない: %s" % p)
            continue
        a = analyze(p)
        print("=" * 72)
        print("file          : %s" % a["path"])
        print("size          : %d (0x%X)" % (a["size"], a["size"]))
        print("sha1          : %s" % a["sha1"])
        print("sha256        : %s" % a["sha256"])
        print("entry_point   : %s" % a["entry_point"])
        print("logo sha1     : %s" % a["logo_sha1"])
        print("game_title    : %r" % a["game_title"])
        print("game_code     : %r" % a["game_code"])
        print("maker_code    : %r" % a["maker_code"])
        print("fixed_0x96    : 0x%02X (%s)" % (a["fixed_0x96"], "OK" if a["fixed_0x96"] == 0x96 else "NG"))
        print("main_unit     : 0x%02X" % a["main_unit_code"])
        print("device_type   : 0x%02X" % a["device_type"])
        print("reserved_1    : %s" % a["reserved_1"])
        print("sw_version    : 0x%02X" % a["software_version"])
        print("checksum      : stored 0x%02X / calc 0x%02X (%s)" % (
            a["checksum_stored"], a["checksum_calc"],
            "OK" if a["checksum_stored"] == a["checksum_calc"] else "NG"))
        print("reserved_2    : %s" % a["reserved_2"])


if __name__ == "__main__":
    main(sys.argv[1:])
