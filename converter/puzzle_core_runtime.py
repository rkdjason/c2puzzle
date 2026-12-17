#!/usr/bin/env python3
"""Concrete byte-addressed executor for Puzzle Core IR."""
from __future__ import annotations

from dataclasses import dataclass, field
import argparse
import json
from pathlib import Path
import re
from typing import Any

import puzzle_core


MAX_ALLOCATION = 16 * 1024 * 1024
MAX_STEPS = 1_000_000
POINTER_WIDTH = 8


class CoreExecutionError(RuntimeError):
    """The Core program requests behavior outside the executable subset."""


class _BrokenSignal(Exception):
    def __init__(self, kind: str, operation: dict[str, Any], detail: dict[str, Any]):
        self.kind = kind
        self.operation = operation
        self.detail = detail


@dataclass(frozen=True)
class Pointer:
    object_id: int
    offset: int = 0


@dataclass
class MemoryObject:
    size: int
    storage: str
    alive: bool = True
    data: bytearray = field(default_factory=bytearray)
    initialized: list[bool] = field(default_factory=list)
    pointer_cells: dict[int, Pointer | None] = field(default_factory=dict)
    source_type: str = "raw bytes"
    allocation_operation: str = ""


@dataclass
class Frame:
    function: dict[str, Any]
    arguments: dict[str, Any]
    temporaries: dict[str, Any] = field(default_factory=dict)
    stack_objects: list[int] = field(default_factory=list)


def _strip_qualifiers(type_name: str) -> str:
    return re.sub(r"\b(?:const|volatile|restrict)\b", "", type_name).strip()


def _is_pointer(type_name: str | None) -> bool:
    return bool(type_name and _strip_qualifiers(type_name).endswith("*"))


def _integer_type(type_name: str | None) -> tuple[int, bool] | None:
    if not type_name:
        return None
    table = {
        "char": (8, True), "signed char": (8, True), "unsigned char": (8, False),
        "short": (16, True), "short int": (16, True),
        "signed short": (16, True), "signed short int": (16, True),
        "unsigned short": (16, False), "unsigned short int": (16, False),
        "int": (32, True), "signed": (32, True), "signed int": (32, True),
        "unsigned": (32, False), "unsigned int": (32, False),
        "long": (64, True), "long int": (64, True),
        "signed long": (64, True), "signed long int": (64, True),
        "unsigned long": (64, False), "unsigned long int": (64, False),
        "long long": (64, True), "long long int": (64, True),
        "unsigned long long": (64, False), "unsigned long long int": (64, False),
    }
    return table.get(_strip_qualifiers(type_name))


def _normalize_integer(value: int, type_name: str | None) -> int:
    info = _integer_type(type_name)
    if info is None:
        return value
    bits, signed = info
    modulus = 1 << bits
    value %= modulus
    if signed and value >= 1 << (bits - 1):
        value -= modulus
    return value


class Interpreter:
    """Execute Core CFG operations over byte arrays and provenance-carrying pointers."""

    def __init__(self, model: dict[str, Any], input_value: int | str):
        puzzle_core.validate_program(model)
        self.model = model
        self.input_value = input_value
        self.functions = {function["name"]: function for function in model["functions"]}
        self.memory: dict[int, MemoryObject] = {}
        self.next_object_id = 1
        self.trace: list[str] = []
        self.move_trace: list[str] = []
        self.current_operation: dict[str, Any] | None = None
        self.steps = 0

    def execute(self) -> dict[str, Any]:
        try:
            value = self._call_function(self.model["entry"], [])
            return {
                "status": "returned",
                "return_value": value,
                "first_broken_operation": None,
                "first_broken_move": None,
                "error_kind": None,
                "detail": None,
                "trace": self.trace,
                "move_trace": self.move_trace,
                "memory_objects": len(self.memory),
            }
        except _BrokenSignal as broken:
            source = broken.operation.get("source", {})
            return {
                "status": "broken",
                "return_value": None,
                "first_broken_operation": broken.operation["id"],
                "first_broken_move": source.get("move"),
                "error_kind": broken.kind,
                "detail": broken.detail,
                "trace": self.trace,
                "move_trace": self.move_trace,
                "memory_objects": len(self.memory),
            }

    def _call_function(self, name: str, arguments: list[Any]) -> Any:
        if name not in self.functions:
            raise CoreExecutionError(f"unknown Core function: {name}")
        function = self.functions[name]
        parameters = function["parameters"]
        if len(arguments) != len(parameters):
            raise CoreExecutionError(f"argument count mismatch for {name}")
        frame = Frame(
            function=function,
            arguments={parameter["name"]: value
                       for parameter, value in zip(parameters, arguments)},
        )
        blocks = {block["id"]: block for block in function["blocks"]}
        current_block = function["entry"]
        previous_block: str | None = None
        result: Any = 0
        try:
            while True:
                block = blocks[current_block]
                next_block: str | None = None
                for operation in block["operations"]:
                    self.steps += 1
                    if self.steps > MAX_STEPS:
                        raise CoreExecutionError("Core execution step limit exceeded")
                    self.current_operation = operation
                    self.trace.append(operation["id"])
                    move = operation.get("source", {}).get("move")
                    if move and (not self.move_trace or self.move_trace[-1] != move):
                        self.move_trace.append(move)
                    action, value = self._execute_operation(operation, frame, previous_block)
                    if action == "jump":
                        next_block = str(value)
                        break
                    if action == "return":
                        result = value
                        return result
                if next_block is None:
                    raise CoreExecutionError(f"block did not transfer control: {current_block}")
                previous_block, current_block = current_block, next_block
        finally:
            for object_id in frame.stack_objects:
                self.memory[object_id].alive = False

    def _execute_operation(self, operation: dict[str, Any], frame: Frame,
                           previous_block: str | None) -> tuple[str | None, Any]:
        opcode = operation["op"]
        if opcode == "alloc":
            extent = int(self._operand(operation["extent"], frame))
            pointer = self._allocate(
                extent, operation["storage"], operation.get("source_type", "raw bytes"),
                operation["id"], frame,
            )
            frame.temporaries[operation["result"]] = pointer
        elif opcode == "load":
            address = self._as_pointer(self._operand(operation["address"], frame), "read")
            frame.temporaries[operation["result"]] = self._load(
                address, int(operation["width"]), operation["value_type"])
        elif opcode == "store":
            address = self._as_pointer(self._operand(operation["address"], frame), "write")
            value = self._operand(operation["value"], frame)
            self._store(address, value, int(operation["width"]), operation["value_type"])
        elif opcode == "address_field":
            base = self._as_pointer(self._operand(operation["base"], frame), "address")
            frame.temporaries[operation["result"]] = Pointer(
                base.object_id, base.offset + int(operation["byte_offset"]))
        elif opcode == "address_index":
            base = self._as_pointer(self._operand(operation["base"], frame), "address")
            index = int(self._operand(operation["index"], frame))
            frame.temporaries[operation["result"]] = Pointer(
                base.object_id, base.offset + index * int(operation["scale"]))
        elif opcode == "unary":
            value = self._operand(operation["value"], frame)
            frame.temporaries[operation["result"]] = self._unary(
                operation["operator"], value, operation.get("result_type"))
        elif opcode == "binary":
            left = self._operand(operation["left"], frame)
            right = self._operand(operation["right"], frame)
            frame.temporaries[operation["result"]] = self._binary(
                operation["operator"], left, right, operation.get("result_type"))
        elif opcode == "phi":
            incoming = next((item for item in operation["incoming"]
                             if item["block"] == previous_block), None)
            if incoming is None:
                raise CoreExecutionError(
                    f"phi {operation['id']} has no value for predecessor {previous_block}")
            frame.temporaries[operation["result"]] = self._operand(incoming["value"], frame)
        elif opcode == "input":
            destination = self._as_pointer(
                self._operand(operation["destination"], frame), "write")
            self._input(operation, destination)
            frame.temporaries[operation["result"]] = 1
        elif opcode == "call":
            arguments = [self._operand(item, frame) for item in operation["arguments"]]
            if operation["linkage"] == "internal":
                value = self._call_function(operation["target"], arguments)
            else:
                value = self._external(operation["target"], arguments)
            frame.temporaries[operation["result"]] = value
        elif opcode == "free":
            self._free(self._operand(operation["address"], frame))
        elif opcode == "branch":
            condition = self._operand(operation["condition"], frame)
            return "jump", operation["true"] if self._truth(condition) else operation["false"]
        elif opcode == "jump":
            return "jump", operation["target"]
        elif opcode == "return":
            value = self._operand(operation["value"], frame) if "value" in operation else None
            return "return", value
        elif opcode == "unreachable":
            raise CoreExecutionError(
                f"reached unreachable Core operation: {operation.get('reason', '')}")
        else:
            raise CoreExecutionError(f"unsupported Core operation: {opcode}")
        return None, None

    def _allocate(self, size: int, storage: str, source_type: str,
                  operation_id: str, frame: Frame) -> Pointer:
        if size < 0 or size > MAX_ALLOCATION:
            raise CoreExecutionError(f"invalid allocation extent: {size}")
        object_id = self.next_object_id
        self.next_object_id += 1
        self.memory[object_id] = MemoryObject(
            size=size,
            storage=storage,
            data=bytearray(size),
            initialized=[False] * size,
            source_type=source_type,
            allocation_operation=operation_id,
        )
        if storage == "stack":
            frame.stack_objects.append(object_id)
        return Pointer(object_id, 0)

    def _operand(self, operand: dict[str, Any], frame: Frame) -> Any:
        kind = operand["kind"]
        if kind == "integer":
            return operand["value"]
        if kind == "text":
            return operand["value"]
        if kind == "temp":
            if operand["name"] not in frame.temporaries:
                raise CoreExecutionError(f"undefined temporary: {operand['name']}")
            return frame.temporaries[operand["name"]]
        if kind == "argument":
            if operand["name"] not in frame.arguments:
                raise CoreExecutionError(f"undefined argument: {operand['name']}")
            return frame.arguments[operand["name"]]
        if kind == "sizeof":
            return self._sizeof(operand["type"])
        raise CoreExecutionError(f"unknown operand kind: {kind}")

    def _sizeof(self, type_name: str) -> int:
        name = _strip_qualifiers(type_name)
        if match := re.fullmatch(r"(.+?)\s*\[(\d+)\]", name):
            return self._sizeof(match.group(1)) * int(match.group(2))
        if name.endswith("*"):
            return POINTER_WIDTH
        info = _integer_type(name)
        if info:
            return info[0] // 8
        if match := re.fullmatch(r"struct\s+(\w+)", name):
            record = self.model["records"].get(match.group(1))
            if record:
                return int(record["size"])
        raise CoreExecutionError(f"cannot compute sizeof({type_name})")

    def _as_pointer(self, value: Any, action: str) -> Pointer:
        if value is None or value == 0:
            self._broken("NullDeref", {"access": action})
        if not isinstance(value, Pointer):
            raise CoreExecutionError(f"{action} needs a pointer, got {value!r}")
        return value

    def _check(self, pointer: Pointer, width: int, access: str) -> MemoryObject:
        item = self.memory.get(pointer.object_id)
        if item is None:
            self._broken("InvalidPointer", {
                "object_id": pointer.object_id, "offset": pointer.offset,
                "width": width, "access": access,
            })
        assert item is not None
        if not item.alive:
            self._broken("UseAfterFree", {
                "object_id": pointer.object_id, "offset": pointer.offset,
                "width": width, "access": access, "storage": item.storage,
            })
        if width < 0 or pointer.offset < 0 or pointer.offset + width > item.size:
            self._broken("OOB", {
                "object_id": pointer.object_id, "offset": pointer.offset,
                "width": width, "object_size": item.size,
                "valid_range": [0, item.size - 1], "access": access,
                "storage": item.storage,
            })
        return item

    @staticmethod
    def _overlaps(start: int, width: int, other: int, other_width: int) -> bool:
        return start < other + other_width and other < start + width

    def _clear_pointer_cells(self, item: MemoryObject, offset: int, width: int) -> None:
        for start in list(item.pointer_cells):
            if self._overlaps(offset, width, start, POINTER_WIDTH):
                del item.pointer_cells[start]

    def _read_bytes(self, pointer: Pointer, width: int) -> bytes:
        item = self._check(pointer, width, "read")
        if not all(item.initialized[pointer.offset:pointer.offset + width]):
            first = next(index for index in range(pointer.offset, pointer.offset + width)
                         if not item.initialized[index])
            self._broken("UninitializedRead", {
                "object_id": pointer.object_id, "offset": first,
                "width": width, "storage": item.storage,
            })
        return bytes(item.data[pointer.offset:pointer.offset + width])

    def _write_bytes(self, pointer: Pointer, data: bytes) -> None:
        item = self._check(pointer, len(data), "write")
        self._clear_pointer_cells(item, pointer.offset, len(data))
        item.data[pointer.offset:pointer.offset + len(data)] = data
        item.initialized[pointer.offset:pointer.offset + len(data)] = [True] * len(data)

    def _load(self, pointer: Pointer, width: int, type_name: str) -> Any:
        data = self._read_bytes(pointer, width)
        item = self.memory[pointer.object_id]
        if _is_pointer(type_name):
            if pointer.offset in item.pointer_cells:
                return item.pointer_cells[pointer.offset]
            raw = int.from_bytes(data, "little", signed=False)
            if raw == 0:
                return None
            object_id = raw >> 32
            offset = raw & 0xFFFFFFFF
            if offset >= 1 << 31:
                offset -= 1 << 32
            return Pointer(object_id, offset)
        raw = int.from_bytes(data, "little", signed=False)
        info = _integer_type(type_name)
        if info and info[1] and raw >= 1 << (width * 8 - 1):
            raw -= 1 << (width * 8)
        return _normalize_integer(raw, type_name)

    def _store(self, pointer: Pointer, value: Any, width: int, type_name: str) -> None:
        if _is_pointer(type_name):
            if value == 0:
                value = None
            if value is not None and not isinstance(value, Pointer):
                raise CoreExecutionError(f"cannot store non-pointer {value!r} as {type_name}")
            if value is None:
                raw = 0
            else:
                raw = (value.object_id << 32) | (value.offset & 0xFFFFFFFF)
            data = raw.to_bytes(width, "little", signed=False)
            self._write_bytes(pointer, data)
            self.memory[pointer.object_id].pointer_cells[pointer.offset] = value
            return
        if isinstance(value, Pointer) or value is None or isinstance(value, str):
            raise CoreExecutionError(f"cannot store {value!r} as scalar {type_name}")
        normalized = int(value) % (1 << (width * 8))
        self._write_bytes(pointer, normalized.to_bytes(width, "little", signed=False))

    def _input(self, operation: dict[str, Any], destination: Pointer) -> None:
        conversion = operation["conversion"]
        if conversion == "d":
            try:
                value = int(self.input_value)
            except (TypeError, ValueError) as error:
                raise CoreExecutionError("Core integer input is not decimal") from error
            self._store(destination, value, 4, "int")
            return
        token = str(self.input_value)
        if (not token or not token.isascii() or "\x00" in token
                or any(character.isspace() for character in token)):
            raise CoreExecutionError(
                "Core text input must be one nonempty whitespace-free ASCII token")
        data = token.encode("ascii")
        if operation.get("width") is not None:
            data = data[:int(operation["width"])]
        for index, byte in enumerate(data + b"\x00"):
            self._write_bytes(Pointer(destination.object_id, destination.offset + index),
                              bytes([byte]))

    def _external(self, name: str, arguments: list[Any]) -> Any:
        if name == "getpid" and not arguments:
            return 1
        if name == "strlen" and len(arguments) == 1:
            source = arguments[0]
            if isinstance(source, str):
                return len(source.split("\x00", 1)[0].encode("utf-8"))
            pointer = self._as_pointer(source, "read")
            for index in range(MAX_ALLOCATION + 1):
                byte = self._read_bytes(
                    Pointer(pointer.object_id, pointer.offset + index), 1)[0]
                if byte == 0:
                    return index
            raise CoreExecutionError("strlen scan limit exceeded")
        if name == "write" and len(arguments) == 3:
            descriptor = int(arguments[0])
            count = int(arguments[2])
            if count < 0:
                raise CoreExecutionError("negative write count")
            if descriptor < 0:
                return -1
            source = self._as_pointer(arguments[1], "read")
            self._check(source, count, "read")
            return count
        if name == "memset" and len(arguments) == 3:
            destination = self._as_pointer(arguments[0], "write")
            byte = int(arguments[1]) & 0xFF
            count = int(arguments[2])
            if count < 0:
                raise CoreExecutionError("negative memset count")
            for index in range(count):
                self._write_bytes(Pointer(destination.object_id, destination.offset + index),
                                  bytes([byte]))
            return destination
        if name == "memcpy" and len(arguments) == 3:
            destination = self._as_pointer(arguments[0], "write")
            source = self._as_pointer(arguments[1], "read")
            count = int(arguments[2])
            if count < 0:
                raise CoreExecutionError("negative memcpy count")
            if (source.object_id == destination.object_id
                    and self._overlaps(source.offset, count, destination.offset, count)):
                raise CoreExecutionError("overlapping memcpy is outside the Core subset")
            data = bytes(
                self._read_bytes(Pointer(source.object_id, source.offset + index), 1)[0]
                for index in range(count)
            )
            for index, byte in enumerate(data):
                self._write_bytes(Pointer(destination.object_id, destination.offset + index),
                                  bytes([byte]))
            return destination
        if name == "strcpy" and len(arguments) == 2:
            destination = self._as_pointer(arguments[0], "write")
            source = arguments[1]
            if isinstance(source, str):
                if not source.isascii():
                    raise CoreExecutionError("strcpy literal must be ASCII")
                data = source.split("\x00", 1)[0].encode("ascii") + b"\x00"
            else:
                source_pointer = self._as_pointer(source, "read")
                if source_pointer.object_id == destination.object_id:
                    raise CoreExecutionError("overlapping strcpy is outside the Core subset")
                collected = bytearray()
                for index in range(MAX_ALLOCATION + 1):
                    byte = self._read_bytes(
                        Pointer(source_pointer.object_id, source_pointer.offset + index), 1)[0]
                    collected.append(byte)
                    if byte == 0:
                        break
                else:
                    raise CoreExecutionError("strcpy source has no terminator")
                data = bytes(collected)
            for index, byte in enumerate(data):
                self._write_bytes(Pointer(destination.object_id, destination.offset + index),
                                  bytes([byte]))
            return destination
        raise CoreExecutionError(f"unmodelled Core external call: {name}")

    def _free(self, value: Any) -> None:
        if value is None or value == 0:
            return
        if not isinstance(value, Pointer):
            self._broken("InvalidFree", {"value": repr(value)})
        assert isinstance(value, Pointer)
        item = self.memory.get(value.object_id)
        if item is None or item.storage != "heap" or value.offset != 0:
            self._broken("InvalidFree", {
                "object_id": value.object_id, "offset": value.offset,
            })
        assert item is not None
        if not item.alive:
            self._broken("DoubleFree", {"object_id": value.object_id})
        item.alive = False

    @staticmethod
    def _truth(value: Any) -> bool:
        if isinstance(value, Pointer):
            return True
        return bool(value)

    def _unary(self, operator: str, value: Any, result_type: str | None) -> Any:
        if operator == "!":
            return 0 if self._truth(value) else 1
        if isinstance(value, Pointer) or value is None:
            raise CoreExecutionError(f"unary {operator} does not accept a pointer")
        if operator == "+":
            result = +int(value)
        elif operator == "-":
            result = -int(value)
        else:
            raise CoreExecutionError(f"unsupported unary operator: {operator}")
        return _normalize_integer(result, result_type)

    def _binary(self, operator: str, left: Any, right: Any,
                result_type: str | None) -> Any:
        if isinstance(left, Pointer) or isinstance(right, Pointer) or left is None or right is None:
            left_cmp = None if left == 0 else left
            right_cmp = None if right == 0 else right
            if operator == "==":
                return int(left_cmp == right_cmp)
            if operator == "!=":
                return int(left_cmp != right_cmp)
            raise CoreExecutionError(f"unsupported pointer operator: {operator}")
        a, b = int(left), int(right)
        if operator == "+": result = a + b
        elif operator == "-": result = a - b
        elif operator == "*": result = a * b
        elif operator == "/":
            if b == 0: raise CoreExecutionError("division by zero")
            result = int(a / b)
        elif operator == "%":
            if b == 0: raise CoreExecutionError("remainder by zero")
            quotient = int(a / b)
            result = a - quotient * b
        elif operator == "&": result = a & b
        elif operator == "|": result = a | b
        elif operator == "^": result = a ^ b
        elif operator == "<<": result = a << b
        elif operator == ">>": result = a >> b
        elif operator == "==": return int(a == b)
        elif operator == "!=": return int(a != b)
        elif operator == "<": return int(a < b)
        elif operator == "<=": return int(a <= b)
        elif operator == ">": return int(a > b)
        elif operator == ">=": return int(a >= b)
        else: raise CoreExecutionError(f"unsupported binary operator: {operator}")
        return _normalize_integer(result, result_type)

    def _broken(self, kind: str, detail: dict[str, Any]) -> None:
        if self.current_operation is None:
            raise CoreExecutionError(f"{kind} outside an operation")
        raise _BrokenSignal(kind, self.current_operation, detail)


def execute(model: dict[str, Any], input_value: int | str) -> dict[str, Any]:
    return Interpreter(model, input_value).execute()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("input", help="one concrete integer or whitespace-free ASCII token")
    args = parser.parse_args()
    path = args.run_dir / "private" / "program_core.json"
    if not path.is_file():
        raise SystemExit("run directory has no private/program_core.json")
    model = json.loads(path.read_text(encoding="utf-8"))
    print(json.dumps(execute(model, args.input), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
