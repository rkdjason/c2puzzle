#!/usr/bin/env python3
"""Fail-closed helpers for mechanically materializing scoped Hex-Rays C.

These helpers are intentionally generic. They do not select a function, infer a
frame size, or repair arbitrary decompiler output. Callers must supply the exact
excluded callee name or IDA-reported frame size and retain their own provenance.
"""
from __future__ import annotations

import hashlib
import re


def replace_call_assignment(text: str, callee: str) -> tuple[str, dict[str, object]]:
    """Replace one complete assignment call to an explicitly excluded callee."""
    pattern = re.compile(rf"\b(?P<lhs>[A-Za-z_]\w*)\s*=\s*{re.escape(callee)}\s*\(")
    match = pattern.search(text)
    if match is None:
        raise ValueError(f"excluded callee call not found in root pseudocode: {callee}")
    depth = 1
    index = match.end()
    in_string = False
    escaped = False
    while index < len(text) and depth:
        character = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
        elif character == '"':
            in_string = True
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        index += 1
    if depth:
        raise ValueError(f"unterminated call expression for excluded callee: {callee}")
    while index < len(text) and text[index].isspace():
        index += 1
    if index >= len(text) or text[index] != ";":
        raise ValueError(
            f"excluded callee call is not a complete assignment statement: {callee}")
    end = index + 1
    original = text[match.start():end]
    replacement = f"{match.group('lhs')} = 0;"
    return text[:match.start()] + replacement + text[end:], {
        "callee": callee,
        "lhs": match.group("lhs"),
        "removed_sha256": hashlib.sha256(original.encode("utf-8")).hexdigest(),
        "replacement": replacement,
    }


def materialize_binary_frame(
        text: str, frame_size: int) -> tuple[str, list[dict[str, object]]]:
    """Map supported xsp locals into one byte-addressed IDA stack frame."""
    if frame_size <= 0:
        raise ValueError("frame size must be positive")
    declaration = re.compile(
        r"(?m)^(?P<indent>\s*)(?P<type>char|int)\s+(?P<name>[A-Za-z_]\w*)"
        r"(?P<array>\[(?P<count>\d+)\])?;\s*//\s*\[xsp\+(?P<offset>[0-9A-Fa-f]+)h\]"
        r"[^\n]*$")
    matches = list(declaration.finditer(text))
    if not matches:
        raise ValueError("Hex-Rays root contains no xsp-relative local declarations")
    records: list[dict[str, object]] = []
    replacements: list[tuple[int, int, str]] = []
    frame_declaration_inserted = False
    scalar_names: list[str] = []
    for match in matches:
        offset = int(match.group("offset"), 16)
        type_name = match.group("type")
        count = int(match.group("count") or 1)
        byte_size = count if type_name == "char" else 4 * count
        if offset < 0 or offset + byte_size > frame_size:
            raise ValueError(
                f"stack local {match.group('name')} lies outside IDA frame: "
                f"offset={offset}, size={byte_size}, frame={frame_size}")
        name = match.group("name")
        if match.group("array") is None:
            occurrences = list(re.finditer(rf"\b{re.escape(name)}\b", text))
            address_uses = list(re.finditer(rf"&\s*{re.escape(name)}\b", text))
            if len(occurrences) != 1 + len(address_uses):
                raise ValueError(
                    f"scalar stack local {name} has uses other than address-taking; "
                    "binary-frame rewrite refuses to guess scalar/byte synchronization")
            scalar_names.append(name)
        prefix = ""
        if not frame_declaration_inserted:
            prefix = f"{match.group('indent')}char __ida_stack_frame[{frame_size}];\n"
            frame_declaration_inserted = True
        replacement = (
            prefix + f"{match.group('indent')}char *{name} = "
            f"__ida_stack_frame + {offset};")
        replacements.append((match.start(), match.end(), replacement))
        records.append({
            "name": name,
            "original_type": type_name + (match.group("array") or ""),
            "xsp_offset": offset,
            "byte_size_inferred_from_declaration": byte_size,
            "replacement_type": "char *",
            "frame_size": frame_size,
        })
    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    for name in scalar_names:
        text = re.sub(rf"&\s*{re.escape(name)}\b", name, text)
    return text, records
