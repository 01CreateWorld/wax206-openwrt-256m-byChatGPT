#!/usr/bin/env python3
"""Patch the upstream OpenWrt WAX206 target to use a large UBI region.

The patch intentionally changes only the WAX206 device target:
  * firmware partition: 0xb200000 bytes (178 MiB)
  * kernel sub-partition: 0x600000 bytes (6 MiB)
  * UBI sub-partition: 0xac00000 bytes (172 MiB)

All stock top-level partitions that followed the original firmware partition
are removed from the DTS, because they would overlap the expanded firmware
partition. The unused NAND tail remains physically unpartitioned.
"""

from __future__ import annotations

import pathlib
import re
import sys

FIRMWARE_SIZE_HEX = "0xb200000"
FIRMWARE_SIZE_K = "182272k"  # 178 MiB
KERNEL_SIZE_HEX = "0x600000"
UBI_SIZE_HEX = "0xac00000"  # 172 MiB


def node_range(text: str, token: str) -> tuple[int, int]:
    """Return [start, end) of a DTS node beginning with token."""
    start = text.find(token)
    if start < 0:
        raise RuntimeError(f"DTS node not found: {token}")
    brace = text.find("{", start)
    if brace < 0:
        raise RuntimeError(f"Opening brace not found for: {token}")

    depth = 0
    in_string = False
    escape = False
    in_line_comment = False
    in_block_comment = False
    i = brace
    while i < len(text):
        c = text[i]
        n = text[i + 1] if i + 1 < len(text) else ""

        if in_line_comment:
            if c == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_block_comment:
            if c == "*" and n == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue

        if in_string:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_string = False
            i += 1
            continue

        if c == "/" and n == "/":
            in_line_comment = True
            i += 2
            continue
        if c == "/" and n == "*":
            in_block_comment = True
            i += 2
            continue
        if c == '"':
            in_string = True
            i += 1
            continue

        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                # Include the following semicolon and one trailing newline.
                while end < len(text) and text[end] in " \t":
                    end += 1
                if end < len(text) and text[end] == ";":
                    end += 1
                if end < len(text) and text[end] == "\n":
                    end += 1
                return start, end
        i += 1

    raise RuntimeError(f"Unbalanced DTS node: {token}")


def direct_partition_nodes(text: str, block_start: int, block_end: int) -> list[tuple[int, int, str]]:
    """Find immediate child partition@... nodes inside a partitions block."""
    # Scan from the opening brace and track nesting. A direct child node is at
    # depth 1 relative to the partitions block.
    brace = text.find("{", block_start, block_end)
    if brace < 0:
        raise RuntimeError("partitions block has no opening brace")

    results: list[tuple[int, int, str]] = []
    depth = 0
    pos = brace
    pattern = re.compile(r"partition@[0-9a-fA-F]+\s*\{")

    while pos < block_end:
        # Search next direct child candidate.
        m = pattern.search(text, pos, block_end)
        if not m:
            break
        # Count braces between current scanner position and candidate to know depth.
        # For WAX206 DTS, partition child nodes are simple and this is sufficient.
        segment = text[pos:m.start()]
        depth += segment.count("{") - segment.count("}")
        if depth == 0:
            s, e = node_range(text, m.group(0))
            results.append((s, e, m.group(0).split()[0]))
            pos = e
            depth = 0
        else:
            pos = m.end()
    return results


def patch_dts(path: pathlib.Path) -> None:
    text = path.read_text(encoding="utf-8")

    firmware_token = "partition@2c0000"
    fw_start, fw_end = node_range(text, firmware_token)

    # Find the enclosing fixed-partitions node before firmware.
    partitions_pos = text.rfind("partitions", 0, fw_start)
    if partitions_pos < 0:
        raise RuntimeError("Cannot find WAX206 partitions node")
    part_start, part_end = node_range(text, "partitions")
    if not (part_start < fw_start < part_end):
        raise RuntimeError("partition@2c0000 is not inside the expected partitions node")

    new_firmware = f'''partition@2c0000 {{
\tlabel = "firmware";
\treg = <0x2c0000 {FIRMWARE_SIZE_HEX}>;
\tcompatible = "fixed-partitions";
\t#address-cells = <1>;
\t#size-cells = <1>;

\tpartition@0 {{
\t\tlabel = "kernel";
\t\treg = <0x0 {KERNEL_SIZE_HEX}>;
\t}};

\tpartition@600000 {{
\t\tlabel = "ubi";
\t\treg = <0x600000 {UBI_SIZE_HEX}>;
\t}};
}};\n'''

    text = text[:fw_start] + new_firmware + text[fw_end:]

    # Recompute all positions after replacing firmware. Remove every top-level
    # partition that follows it, because each would overlap the expanded range.
    part_start, part_end = node_range(text, "partitions")
    fw_start, fw_end = node_range(text, firmware_token)
    children = direct_partition_nodes(text, part_start, part_end)
    targets = [(s, e) for s, e, name in children if s > fw_start]

    # Remove from bottom to top to keep offsets valid.
    for s, e in reversed(targets):
        text = text[:s] + text[e:]

    path.write_text(text, encoding="utf-8")

    # Strong postconditions: exactly one firmware partition, no backup node,
    # and the intended child sizes are present.
    patched = path.read_text(encoding="utf-8")
    if patched.count("partition@2c0000") != 1:
        raise RuntimeError("Postcondition failed: firmware node count")
    if "partition@28c0000" in patched:
        raise RuntimeError("Postcondition failed: firmware_backup still present")
    if f"reg = <0x2c0000 {FIRMWARE_SIZE_HEX}>;" not in patched:
        raise RuntimeError("Postcondition failed: firmware size")
    if f"reg = <0x600000 {UBI_SIZE_HEX}>;" not in patched:
        raise RuntimeError("Postcondition failed: UBI size")


def patch_mk(path: pathlib.Path) -> None:
    text = path.read_text(encoding="utf-8")
    token = "define Device/netgear_wax206"
    start = text.find(token)
    if start < 0:
        raise RuntimeError("WAX206 image definition not found")
    end = text.find("endef", start)
    if end < 0:
        raise RuntimeError("WAX206 image definition has no endef")

    block = text[start:end]
    new_block, count = re.subn(
        r"(?m)^\s*IMAGE_SIZE\s*:=\s*[^\n]+$",
        f"  IMAGE_SIZE := {FIRMWARE_SIZE_K}",
        block,
        count=1,
    )
    if count != 1:
        raise RuntimeError("Could not replace WAX206 IMAGE_SIZE")

    text = text[:start] + new_block + text[end:]
    path.write_text(text, encoding="utf-8")

    verify = path.read_text(encoding="utf-8")
    start = verify.find(token)
    end = verify.find("endef", start)
    if f"IMAGE_SIZE := {FIRMWARE_SIZE_K}" not in verify[start:end]:
        raise RuntimeError("Postcondition failed: WAX206 IMAGE_SIZE")


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} /path/to/openwrt", file=sys.stderr)
        return 2

    root = pathlib.Path(sys.argv[1]).resolve()
    dts = root / "target/linux/mediatek/dts/mt7622-netgear-wax206.dts"
    mk = root / "target/linux/mediatek/image/mt7622.mk"
    for p in (dts, mk):
        if not p.is_file():
            raise SystemExit(f"Missing upstream file: {p}")

    patch_dts(dts)
    patch_mk(mk)
    print("WAX206 full-NAND patch applied")
    print(f"  firmware = {FIRMWARE_SIZE_HEX} ({FIRMWARE_SIZE_K})")
    print(f"  kernel   = {KERNEL_SIZE_HEX}")
    print(f"  ubi      = {UBI_SIZE_HEX}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
