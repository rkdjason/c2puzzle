"""Recursively export IDA/Hex-Rays functions reachable from one root.

Usage from IDA's batch mode::

    idat64 -A -S"ida_export_functions.py 0x401000 3 OUTPUT_DIR [EXCLUDED...]" database.i64

If no output directory is supplied, files are written below the current working
directory. The script does not rename, retype, or patch any function: both the
call graph and pseudocode are whatever the loaded IDA database and Hex-Rays
produce.
"""
from collections import deque
import json
from pathlib import Path

import ida_auto
import ida_funcs
import ida_frame
import ida_hexrays
import ida_segment
import idautils
import idc


arguments = list(idc.ARGV[1:])
ROOT = int(arguments[0], 0) if len(arguments) >= 1 else 0
MAX_INTERNAL_DEPTH = int(arguments[1], 0) if len(arguments) >= 2 else 3
OUTPUT = Path(arguments[2]) if len(arguments) >= 3 else Path.cwd() / "ida_export"
EXCLUDED_CALLEES = {int(value, 0) for value in arguments[3:]}
DECOMPILED = OUTPUT / "recursive_decompile"


def function_name(address: int) -> str:
    name = idc.get_func_name(address) or f"sub_{address:X}"
    return name.replace("/", "_").replace("\\", "_")


OUTPUT.mkdir(parents=True, exist_ok=True)
DECOMPILED.mkdir(parents=True, exist_ok=True)
ida_auto.auto_wait()
if not ida_hexrays.init_hexrays_plugin():
    (OUTPUT / "decompiler_error.txt").write_text(
        "Hex-Rays decompiler is unavailable.\n", encoding="utf-8")
    idc.qexit(2)

queue = deque([(ROOT, 0)])
depths = {ROOT: 0}
edges = []
external_edges = []

while queue:
    start, depth = queue.popleft()
    function = ida_funcs.get_func(start)
    if function is None:
        continue
    for instruction in idautils.FuncItems(start):
        mnemonic = idc.print_insn_mnem(instruction).upper()
        if mnemonic not in {"BL", "BLR"}:
            continue
        references = list(idautils.CodeRefsFrom(instruction, False))
        if not references:
            external_edges.append({
                "caller": start,
                "site": instruction,
                "callee": None,
                "name": "indirect",
            })
            continue
        for reference in references:
            callee = ida_funcs.get_func(reference)
            callee_start = callee.start_ea if callee is not None else reference
            segment = ida_segment.getseg(reference)
            segment_name = idc.get_segm_name(reference) if segment is not None else ""
            edge = {
                "caller": start,
                "site": instruction,
                "callee": callee_start,
                "name": function_name(callee_start),
                "segment": segment_name,
            }
            if segment_name == ".text" and callee is not None:
                if callee_start in EXCLUDED_CALLEES:
                    edge["excluded"] = True
                edges.append(edge)
                if (callee_start not in EXCLUDED_CALLEES
                        and depth < MAX_INTERNAL_DEPTH and callee_start not in depths):
                    depths[callee_start] = depth + 1
                    queue.append((callee_start, depth + 1))
            else:
                external_edges.append(edge)

functions = []
for address, depth in sorted(depths.items(), key=lambda item: (item[1], item[0])):
    function = ida_funcs.get_func(address)
    end = function.end_ea if function is not None else address
    name = function_name(address)
    try:
        cfunc = ida_hexrays.decompile(address)
        text = str(cfunc) if cfunc is not None else "decompile returned None"
    except Exception as error:
        text = f"decompile failed: {error!r}"
    filename = f"{address:08x}_{name}.c"
    (DECOMPILED / filename).write_text(text + "\n", encoding="utf-8")
    functions.append({
        "address": address,
        "end": end,
        "depth": depth,
        "name": name,
        "frame_size": (ida_frame.get_frame_size(function)
                       if function is not None else None),
        "local_frame_size": idc.get_func_attr(address, idc.FUNCATTR_FRSIZE),
        "saved_register_size": idc.get_func_attr(address, idc.FUNCATTR_FRREGS),
        "argument_size": idc.get_func_attr(address, idc.FUNCATTR_ARGSIZE),
        "file": f"recursive_decompile/{filename}",
    })

manifest = {
    "format": "IDA-RECURSIVE-DECOMPILE-1",
    "root": ROOT,
    "max_internal_depth": MAX_INTERNAL_DEPTH,
    "excluded_callees": sorted(EXCLUDED_CALLEES),
    "functions": functions,
    "internal_edges": sorted(edges, key=lambda item: (item["caller"], item["site"])),
    "external_edges": sorted(
        external_edges, key=lambda item: (item["caller"], item["site"])),
}
(OUTPUT / "recursive_call_graph.json").write_text(
    json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
idc.qexit(0)
