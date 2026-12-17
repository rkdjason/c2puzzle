#!/usr/bin/env python3
"""Puzzle DSL validation, text rendering, and concrete operational semantics.

The canonical machine representation is ``PUZZLE-DSL-1`` JSON.  Its tree
shape deliberately stays close to the complete source-AST model so the
existing natural-language renderer can consume the same program.  This
module adds the pieces that make the representation a language rather than
only an ad-hoc JSON file: a closed grammar, fail-closed validation, a stable
text syntax, and an executable state-transition semantics.

The interpreter is a reference semantics for the documented capstone subset,
not a replacement for running the frozen C source under AddressSanitizer.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import argparse
import json
import re
from pathlib import Path
from typing import Any


FORMAT = "PUZZLE-DSL-1"
ALLOWED_EXTERNALS = {
    "scanf", "malloc", "free", "memset", "memcpy", "strcpy", "write",
    "strlen", "getpid",
}
MODELED_PROCESS_ID = 1
EXPRESSION_KINDS = {
    "integer", "text", "name", "size_of", "unary", "binary",
    "call", "field", "slot", "assignment",
}
STATEMENT_KINDS = {"declare", "if", "while", "for", "return", "action"}
UNARY_OPERATORS = {"!", "-", "+", "&", "*"}
BINARY_OPERATORS = {
    "+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=",
    "&&", "||", "&", "|", "^", "<<", ">>",
}


class DSLValidationError(ValueError):
    """The JSON tree is outside the closed Puzzle DSL grammar."""


class DSLExecutionError(RuntimeError):
    """The program uses a construct whose concrete semantics is unavailable."""


class _ReturnSignal(Exception):
    def __init__(self, value: Any):
        self.value = value


class _BrokenSignal(Exception):
    def __init__(self, kind: str, move: str, detail: dict[str, Any]):
        self.kind = kind
        self.move = move
        self.detail = detail


class _Uninitialized:
    pass


UNINITIALIZED = _Uninitialized()


@dataclass(frozen=True)
class Pointer:
    object_id: int
    byte_offset: int = 0


@dataclass(frozen=True)
class VariableLocation:
    name: str


@dataclass(frozen=True)
class HeapLocation:
    object_id: int
    field_name: str
    index: int | None = None


@dataclass(frozen=True)
class BufferLocation:
    object_id: int
    index: int


@dataclass
class HeapObject:
    record_name: str | None = None
    storage: str = "heap"
    alive: bool = True
    values: dict[str, Any] = field(default_factory=dict)
    elements: list[Any] | None = None
    element_type: str | None = None
    byte_size: int | None = None


def _source_string(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    return value


def _scanf_spec(call: dict[str, Any]) -> tuple[str, int | None] | None:
    if call.get("kind") != "call" or call.get("name") != "scanf":
        return None
    arguments = call.get("arguments", [])
    if not arguments or arguments[0].get("kind") != "text":
        return None
    format_text = _source_string(arguments[0]["value"])
    match = re.fullmatch(r"\s*%(\d*)([ds])\s*", format_text)
    if match is None:
        return None
    width_text, kind = match.groups()
    width = int(width_text) if width_text else None
    return None if width is not None and width <= 0 else (kind, width)


def from_program_model(model: dict[str, Any]) -> dict[str, Any]:
    """Promote a complete normalized AST model to the canonical DSL AST."""
    result = deepcopy(model)
    result["format"] = FORMAT
    result["source_kind"] = "typed source-AST program represented in Puzzle DSL"
    result["semantics"] = {
        "entry": "main",
        "input": "one successful integer or nonempty whitespace-free ASCII token supplied to scanf",
        "allocation": "malloc succeeds and returns a fresh live record or raw buffer object",
        "integer_model": "C-like fixed-width scalar assignments and operations",
        "memory_errors": ["OOB", "UseAfterFree", "DoubleFree"],
        "first_broken_move_stops_execution": True,
    }
    validate_program(result)
    return result


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise DSLValidationError(message)


def _validate_expression(expr: dict[str, Any], functions: set[str]) -> None:
    _need(isinstance(expr, dict), "expression must be an object")
    kind = expr.get("kind")
    _need(kind in EXPRESSION_KINDS, f"unsupported DSL expression: {kind}")
    if kind == "integer":
        _need(isinstance(expr.get("value"), int), "integer needs an integer value")
    elif kind == "text":
        _need(isinstance(expr.get("value"), str), "text needs a string value")
    elif kind == "name":
        _need(isinstance(expr.get("name"), str) and bool(expr["name"]),
              "name expression needs an identifier")
    elif kind == "size_of":
        _need(isinstance(expr.get("type"), str), "size_of needs a source type")
    elif kind == "unary":
        _need(expr.get("op") in UNARY_OPERATORS,
              f"unsupported DSL unary operator: {expr.get('op')}")
        _validate_expression(expr.get("value"), functions)
    elif kind == "binary":
        _need(expr.get("op") in BINARY_OPERATORS,
              f"unsupported DSL binary operator: {expr.get('op')}")
        _validate_expression(expr.get("left"), functions)
        _validate_expression(expr.get("right"), functions)
    elif kind == "call":
        name = expr.get("name")
        _need(name in functions or name in ALLOWED_EXTERNALS,
              f"unmodelled external call in Puzzle DSL: {name}")
        _need(isinstance(expr.get("arguments"), list), "call arguments must be a list")
        if name == "scanf":
            _need(_scanf_spec(expr) is not None,
                  "scanf currently needs exactly one %d, %s, or width-limited %Ns conversion")
        if name == "write":
            _need(len(expr.get("arguments", [])) == 3,
                  "write needs descriptor, buffer, and count")
        if name == "strlen":
            _need(len(expr.get("arguments", [])) == 1,
                  "strlen needs one string pointer")
        if name == "getpid":
            _need(len(expr.get("arguments", [])) == 0,
                  "getpid takes no arguments")
        for argument in expr["arguments"]:
            _validate_expression(argument, functions)
    elif kind == "field":
        _need(isinstance(expr.get("name"), str), "field needs a name")
        _validate_expression(expr.get("base"), functions)
    elif kind == "slot":
        _validate_expression(expr.get("row"), functions)
        _validate_expression(expr.get("position"), functions)
    elif kind == "assignment":
        _validate_expression(expr.get("target"), functions)
        _validate_expression(expr.get("value"), functions)


def _validate_statements(statements: list[dict[str, Any]], functions: set[str],
                         seen_moves: set[str]) -> None:
    _need(isinstance(statements, list), "statement block must be a list")
    for statement in statements:
        _need(isinstance(statement, dict), "statement must be an object")
        kind = statement.get("kind")
        _need(kind in STATEMENT_KINDS, f"unsupported DSL statement: {kind}")
        move = statement.get("public_id")
        _need(isinstance(move, str) and move.startswith("Move-"),
              "every DSL statement needs a Move id")
        _need(move not in seen_moves, f"duplicate Move id: {move}")
        seen_moves.add(move)
        if kind == "declare":
            _need(isinstance(statement.get("name"), str), "declare needs a name")
            _need(isinstance(statement.get("type"), str), "declare needs a type")
            if statement.get("initial") is not None:
                _validate_expression(statement["initial"], functions)
        elif kind == "if":
            _validate_expression(statement.get("condition"), functions)
            _validate_statements(statement.get("then"), functions, seen_moves)
            _validate_statements(statement.get("else"), functions, seen_moves)
        elif kind == "while":
            _validate_expression(statement.get("condition"), functions)
            _validate_statements(statement.get("body"), functions, seen_moves)
        elif kind == "for":
            _validate_statements(statement.get("init"), functions, seen_moves)
            _validate_expression(statement.get("condition"), functions)
            _validate_expression(statement.get("step"), functions)
            _validate_statements(statement.get("body"), functions, seen_moves)
        elif kind == "return":
            if statement.get("value") is not None:
                _validate_expression(statement["value"], functions)
        elif kind == "action":
            _validate_expression(statement.get("expression"), functions)


def validate_program(model: dict[str, Any]) -> None:
    """Reject incomplete programs instead of silently approximating them."""
    _need(model.get("format") == FORMAT, f"expected {FORMAT}")
    _need(isinstance(model.get("records"), dict), "records must be an object")
    _need(isinstance(model.get("functions"), list), "functions must be a list")
    function_names = {item.get("name") for item in model["functions"]}
    _need("main" in function_names, "Puzzle DSL needs a main entry function")
    _need(None not in function_names, "every function needs a name")
    _need(len(function_names) == len(model["functions"]), "duplicate function name")
    for name, record in model["records"].items():
        _need(isinstance(record.get("size"), int) and record["size"] >= 0,
              f"record {name} needs a nonnegative size")
        _need(isinstance(record.get("fields"), list), f"record {name} needs fields")
        for item in record["fields"]:
            _need(isinstance(item.get("name"), str), f"record {name} has unnamed field")
            _need(isinstance(item.get("offset"), int), f"field {name}.{item.get('name')} needs offset")
            _need(isinstance(item.get("size"), int), f"field {name}.{item.get('name')} needs size")
    seen_moves: set[str] = set()
    for function in model["functions"]:
        _need(isinstance(function.get("parameters"), list), "function parameters must be a list")
        _need(isinstance(function.get("return_type"), str), "function needs return type")
        _validate_statements(function.get("body"), function_names, seen_moves)


def _expr_text(expr: dict[str, Any]) -> str:
    kind = expr["kind"]
    if kind == "integer":
        return str(expr["value"])
    if kind == "text":
        value = expr["value"]
        # Clang's StringLiteral value is retained with its source quotes by
        # the normalizer.  Do not quote that representation a second time.
        if len(value) >= 2 and value[0] == value[-1] == '"':
            return value
        return json.dumps(value, ensure_ascii=False)
    if kind == "name":
        return expr["name"]
    if kind == "size_of":
        return f"sizeof({expr['type']})"
    if kind == "unary":
        return f"({expr['op']}{_expr_text(expr['value'])})"
    if kind == "binary":
        return f"({_expr_text(expr['left'])} {expr['op']} {_expr_text(expr['right'])})"
    if kind == "call":
        return f"{expr['name']}({', '.join(_expr_text(x) for x in expr['arguments'])})"
    if kind == "field":
        separator = "->" if expr.get("arrow") else "."
        return f"{_expr_text(expr['base'])}{separator}{expr['name']}"
    if kind == "slot":
        return f"{_expr_text(expr['row'])}[{_expr_text(expr['position'])}]"
    if kind == "assignment":
        return f"{_expr_text(expr['target'])} = {_expr_text(expr['value'])}"
    raise DSLValidationError(f"cannot render expression kind: {kind}")


def _record_pointer(type_name: str) -> str | None:
    match = re.fullmatch(r"struct\s+(\w+)\s*\*", type_name.strip())
    return match.group(1) if match else None


def _statement_text(statement: dict[str, Any], indent: int = 1) -> list[str]:
    prefix = "    " * indent
    move = statement["public_id"]
    kind = statement["kind"]
    if kind == "declare":
        initial = statement.get("initial")
        record = _record_pointer(statement["type"])
        if (record and initial and initial.get("kind") == "call"
                and initial.get("name") == "malloc"):
            return [f"{prefix}move {move}: alloc {statement['name']} : {record};"]
        suffix = f" = {_expr_text(initial)}" if initial is not None else ""
        return [f"{prefix}move {move}: let {statement['name']} : {statement['type']}{suffix};"]
    if kind == "return":
        suffix = f" {_expr_text(statement['value'])}" if statement.get("value") is not None else ""
        return [f"{prefix}move {move}: return{suffix};"]
    if kind == "action":
        expression = statement["expression"]
        if expression.get("kind") == "call" and expression.get("name") == "free":
            return [f"{prefix}move {move}: free {_expr_text(expression['arguments'][0])};"]
        if expression.get("kind") == "assignment":
            target = expression["target"]
            keyword = "set" if target.get("kind") == "name" else "store"
            return [f"{prefix}move {move}: {keyword} {_expr_text(target)} = {_expr_text(expression['value'])};"]
        return [f"{prefix}move {move}: eval {_expr_text(expression)};"]
    if kind == "if":
        lines = [f"{prefix}move {move}: if {_expr_text(statement['condition'])} {{"]
        for child in statement["then"]:
            lines.extend(_statement_text(child, indent + 1))
        if statement["else"]:
            lines.append(f"{prefix}}} else {{")
            for child in statement["else"]:
                lines.extend(_statement_text(child, indent + 1))
        lines.append(f"{prefix}}}")
        return lines
    if kind == "while":
        lines = [f"{prefix}move {move}: while {_expr_text(statement['condition'])} {{"]
        for child in statement["body"]:
            lines.extend(_statement_text(child, indent + 1))
        lines.append(f"{prefix}}}")
        return lines
    if kind == "for":
        lines = [f"{prefix}move {move}: for {{"]
        lines.append(f"{prefix}    init {{")
        for child in statement["init"]:
            lines.extend(_statement_text(child, indent + 2))
        lines.append(f"{prefix}    }}")
        lines.append(f"{prefix}    condition {_expr_text(statement['condition'])};")
        lines.append(f"{prefix}    step {_expr_text(statement['step'])};")
        lines.append(f"{prefix}    body {{")
        for child in statement["body"]:
            lines.extend(_statement_text(child, indent + 2))
        lines.extend([f"{prefix}    }}", f"{prefix}}}"])
        return lines
    raise DSLValidationError(f"cannot render statement kind: {kind}")


def render_text(model: dict[str, Any]) -> str:
    """Render a stable, human-readable surface syntax for the DSL AST."""
    validate_program(model)
    lines = [
        "puzzle-dsl 1;",
        f"source-sha256 {json.dumps(model.get('source_sha256', ''))};",
        "assume input-success;",
        "assume allocation-success;",
        "error OOB | UseAfterFree | DoubleFree;",
        "",
    ]
    for name, record in model["records"].items():
        lines.append(f"record {name} size {record['size']} align {record.get('alignment', 1)} {{")
        for item in record["fields"]:
            lines.append(
                f"    field {item['name']} : {item['type']} offset {item['offset']} size {item['size']};"
            )
        lines.extend(["}", ""])
    for function in model["functions"]:
        parameters = ", ".join(
            f"{x['name']} : {x['type']}" for x in function["parameters"]
        )
        lines.append(
            f"function {function['name']}({parameters}) -> {function['return_type']} {{"
        )
        for statement in function["body"]:
            lines.extend(_statement_text(statement))
        lines.extend(["}", ""])
    return "\n".join(lines).rstrip() + "\n"


def _strip_qualifiers(type_name: str) -> str:
    return re.sub(r"\b(?:const|volatile|restrict)\b", "", type_name).strip()


def _integer_type(type_name: str | None) -> tuple[int, bool] | None:
    if not type_name:
        return None
    name = _strip_qualifiers(type_name)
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
    return table.get(name)


def _array_element(type_name: str) -> str | None:
    match = re.fullmatch(r"(.+?)\s*\[\d+\]", _strip_qualifiers(type_name))
    return match.group(1).strip() if match else None


def _array_type(type_name: str) -> tuple[str, int] | None:
    match = re.fullmatch(r"(.+?)\s*\[(\d+)\]", _strip_qualifiers(type_name))
    return (match.group(1).strip(), int(match.group(2))) if match else None


def _pointer_element(type_name: str) -> str | None:
    match = re.fullmatch(r"(.+?)\s*\*", _strip_qualifiers(type_name))
    return match.group(1).strip() if match else None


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
    """Concrete small-step-equivalent executor for the closed DSL subset."""

    def __init__(self, model: dict[str, Any], input_value: int | str):
        validate_program(model)
        self.model = model
        self.input_value = input_value
        self.records = model["records"]
        self.functions = {x["name"]: x for x in model["functions"]}
        self.heap: dict[int, HeapObject] = {}
        self.next_object_id = 1
        self.trace: list[str] = []
        self.current_move = "<none>"

    def execute(self) -> dict[str, Any]:
        try:
            value = self._call_function("main", [])
            return {
                "status": "returned",
                "return_value": value,
                "first_broken_move": None,
                "error_kind": None,
                "trace": self.trace,
            }
        except _BrokenSignal as broken:
            return {
                "status": "broken",
                "return_value": None,
                "first_broken_move": broken.move,
                "error_kind": broken.kind,
                "detail": broken.detail,
                "trace": self.trace,
            }

    def _call_function(self, name: str, arguments: list[Any]) -> Any:
        function = self.functions[name]
        if len(arguments) != len(function["parameters"]):
            raise DSLExecutionError(f"argument count mismatch for {name}")
        environment: dict[str, Any] = {}
        types: dict[str, str] = {}
        preexisting_stack = {
            object_id for object_id, item in self.heap.items()
            if item.storage == "stack"
        }
        for parameter, value in zip(function["parameters"], arguments):
            types[parameter["name"]] = parameter["type"]
            environment[parameter["name"]] = self._coerce(value, parameter["type"])
        result: Any = 0
        try:
            self._execute_block(function["body"], environment, types)
        except _ReturnSignal as returned:
            result = self._coerce(returned.value, function["return_type"])
        finally:
            for object_id, item in self.heap.items():
                if item.storage == "stack" and object_id not in preexisting_stack:
                    item.alive = False
        return result

    def _execute_block(self, statements: list[dict[str, Any]], environment: dict[str, Any],
                       types: dict[str, str]) -> None:
        for statement in statements:
            self.current_move = statement["public_id"]
            self.trace.append(self.current_move)
            kind = statement["kind"]
            if kind == "declare":
                name = statement["name"]
                types[name] = statement["type"]
                initial = statement.get("initial")
                record = _record_pointer(statement["type"])
                array = _array_type(statement["type"])
                pointer_element = _pointer_element(statement["type"])
                if array:
                    if initial is not None:
                        raise DSLExecutionError("local array initializers are outside this DSL subset")
                    environment[name] = self._allocate_buffer(
                        array[0], array[1] * self._size_of(array[0]), storage="stack")
                elif (record and initial and initial.get("kind") == "call"
                        and initial.get("name") == "malloc"):
                    environment[name] = self._allocate_record(record)
                elif (pointer_element and initial and initial.get("kind") == "call"
                      and initial.get("name") == "malloc"):
                    arguments = initial.get("arguments", [])
                    if len(arguments) != 1:
                        raise DSLExecutionError("malloc needs one byte-size argument")
                    byte_size = int(self._evaluate(arguments[0], environment, types))
                    environment[name] = self._allocate_buffer(
                        pointer_element, byte_size, storage="heap")
                elif initial is None:
                    environment[name] = UNINITIALIZED
                else:
                    environment[name] = self._coerce(
                        self._evaluate(initial, environment, types), statement["type"]
                    )
            elif kind == "action":
                self._evaluate(statement["expression"], environment, types)
            elif kind == "if":
                condition = self._evaluate(statement["condition"], environment, types)
                branch = statement["then"] if self._truth(condition) else statement["else"]
                self._execute_block(branch, environment, types)
            elif kind == "while":
                iterations = 0
                while self._truth(self._evaluate(statement["condition"], environment, types)):
                    iterations += 1
                    if iterations > 100_000:
                        raise DSLExecutionError("loop iteration limit exceeded")
                    self._execute_block(statement["body"], environment, types)
                    self.current_move = statement["public_id"]
                    self.trace.append(self.current_move)
            elif kind == "for":
                self._execute_block(statement["init"], environment, types)
                iterations = 0
                while self._truth(self._evaluate(statement["condition"], environment, types)):
                    iterations += 1
                    if iterations > 100_000:
                        raise DSLExecutionError("loop iteration limit exceeded")
                    self._execute_block(statement["body"], environment, types)
                    self.current_move = statement["public_id"]
                    self._evaluate(statement["step"], environment, types)
                    self.trace.append(self.current_move)
            elif kind == "return":
                value = (self._evaluate(statement["value"], environment, types)
                         if statement.get("value") is not None else None)
                raise _ReturnSignal(value)
            else:
                raise DSLExecutionError(f"unknown statement: {kind}")

    def _allocate_record(self, record_name: str) -> Pointer:
        if record_name not in self.records:
            raise DSLExecutionError(f"unknown record: {record_name}")
        object_id = self.next_object_id
        self.next_object_id += 1
        values: dict[str, Any] = {}
        for item in self.records[record_name]["fields"]:
            if item.get("count") is not None:
                values[item["name"]] = [UNINITIALIZED] * item["count"]
            else:
                values[item["name"]] = UNINITIALIZED
        self.heap[object_id] = HeapObject(record_name=record_name, storage="heap", values=values)
        return Pointer(object_id)

    def _allocate_buffer(self, element_type: str, byte_size: int, *, storage: str) -> Pointer:
        if byte_size < 0:
            raise DSLExecutionError("buffer size cannot be negative")
        element_size = self._size_of(element_type)
        count = byte_size // element_size
        object_id = self.next_object_id
        self.next_object_id += 1
        self.heap[object_id] = HeapObject(
            storage=storage,
            elements=[UNINITIALIZED] * count,
            element_type=element_type,
            byte_size=byte_size,
        )
        return Pointer(object_id)

    def _free(self, pointer: Any) -> int:
        if not isinstance(pointer, Pointer) or pointer.object_id not in self.heap:
            raise DSLExecutionError("free needs a live object base pointer")
        if pointer.byte_offset != 0:
            raise _BrokenSignal("InvalidFree", self.current_move,
                                {"object_id": pointer.object_id,
                                 "byte_offset": pointer.byte_offset})
        item = self.heap[pointer.object_id]
        if item.storage != "heap":
            raise DSLExecutionError("free only accepts heap objects")
        if not item.alive:
            raise _BrokenSignal("DoubleFree", self.current_move,
                                {"object_id": pointer.object_id})
        item.alive = False
        return 0

    def _evaluate(self, expr: dict[str, Any], environment: dict[str, Any],
                  types: dict[str, str]) -> Any:
        kind = expr["kind"]
        if kind == "integer":
            return expr["value"]
        if kind == "text":
            return _source_string(expr["value"])
        if kind == "name":
            value = environment.get(expr["name"], UNINITIALIZED)
            if value is UNINITIALIZED:
                raise DSLExecutionError(f"read of uninitialized variable: {expr['name']}")
            return value
        if kind == "size_of":
            return self._size_of(expr["type"])
        if kind == "unary":
            op = expr["op"]
            if op == "&":
                location = self._resolve_location(expr["value"], environment, types)
                if isinstance(location, BufferLocation):
                    item = self.heap.get(location.object_id)
                    if item is None or item.element_type is None:
                        raise DSLExecutionError("address-of needs a known buffer")
                    return Pointer(location.object_id,
                                   location.index * self._size_of(item.element_type))
                return location
            if op == "*":
                return self._read_location(
                    self._resolve_location(expr, environment, types), environment, types)
            value = self._evaluate(expr["value"], environment, types)
            if op == "!": return 0 if self._truth(value) else 1
            if op == "+": return +int(value)
            if op == "-": return -int(value)
        if kind == "binary":
            return self._evaluate_binary(expr, environment, types)
        if kind == "call":
            name = expr["name"]
            if name == "scanf":
                if not expr["arguments"]:
                    raise DSLExecutionError("scanf needs a destination")
                spec = _scanf_spec(expr)
                if spec is None:
                    raise DSLExecutionError("unsupported scanf format")
                conversion, width = spec
                destination = self._evaluate(expr["arguments"][-1], environment, types)
                if conversion == "d":
                    if not isinstance(destination, (VariableLocation, HeapLocation, BufferLocation)):
                        raise DSLExecutionError("%d needs an addressable destination")
                    try:
                        value = int(self.input_value)
                    except (TypeError, ValueError) as error:
                        raise DSLExecutionError("input is not a decimal integer") from error
                    self._write_location(destination, value, environment, types)
                else:
                    if not isinstance(destination, Pointer):
                        raise DSLExecutionError("%s needs a byte-buffer destination")
                    destination_item = self.heap.get(destination.object_id)
                    if (destination_item is None or destination_item.elements is None
                            or self._size_of(destination_item.element_type or "") != 1):
                        raise DSLExecutionError("%s currently supports one-byte buffers")
                    token = str(self.input_value)
                    if (not token or not token.isascii() or "\x00" in token
                            or any(character.isspace() for character in token)):
                        raise DSLExecutionError(
                            "%s input must be one nonempty whitespace-free ASCII token")
                    encoded = token.encode("ascii")
                    if width is not None:
                        encoded = encoded[:width]
                    for index, byte in enumerate(encoded + b"\x00"):
                        self._write_location(
                            self._byte_buffer_location(destination, index), byte,
                                             environment, types)
                return 1
            if name == "free":
                return self._free(self._evaluate(expr["arguments"][0], environment, types))
            if name == "getpid":
                if expr["arguments"]:
                    raise DSLExecutionError("getpid takes no arguments")
                return MODELED_PROCESS_ID
            if name == "strlen":
                if len(expr["arguments"]) != 1:
                    raise DSLExecutionError("strlen needs one string pointer")
                source = self._evaluate(expr["arguments"][0], environment, types)
                if isinstance(source, str):
                    return len(source.split("\x00", 1)[0].encode("utf-8"))
                if not isinstance(source, Pointer):
                    raise DSLExecutionError("strlen needs a byte-buffer source")
                item = self.heap.get(source.object_id)
                if (item is None or item.elements is None or item.element_type is None
                        or self._size_of(item.element_type) != 1):
                    raise DSLExecutionError("strlen currently supports one-byte buffers")
                for index in range(100_001):
                    if index == 100_000:
                        raise DSLExecutionError("strlen scan limit exceeded")
                    location = self._byte_buffer_location(source, index)
                    scanned = self._read_location(location, environment, types)
                    if int(scanned) == 0:
                        return index
            if name == "write":
                if len(expr["arguments"]) != 3:
                    raise DSLExecutionError("write needs descriptor, buffer, and count")
                descriptor = int(self._evaluate(expr["arguments"][0], environment, types))
                source = self._evaluate(expr["arguments"][1], environment, types)
                count = int(self._evaluate(expr["arguments"][2], environment, types))
                if count < 0:
                    raise DSLExecutionError("write needs a nonnegative count")
                if descriptor < 0:
                    return -1
                if not isinstance(source, Pointer):
                    raise DSLExecutionError("write needs an object source")
                item = self.heap.get(source.object_id)
                if item is None:
                    raise DSLExecutionError("write source selects an unknown object")
                if not item.alive:
                    raise _BrokenSignal("UseAfterFree", self.current_move, {
                        "object_id": source.object_id,
                        "storage": item.storage,
                        "byte_offset": source.byte_offset,
                        "width": count,
                        "access": "read",
                    })
                object_size = (
                    item.byte_size
                    if item.byte_size is not None
                    else self.records[item.record_name]["size"]
                    if item.record_name in self.records
                    else None
                )
                if object_size is None:
                    raise DSLExecutionError("write source has no known byte extent")
                if (source.byte_offset < 0
                        or source.byte_offset + count > object_size):
                    raise _BrokenSignal("OOB", self.current_move, {
                        "object_id": source.object_id,
                        "storage": item.storage,
                        "byte_offset": source.byte_offset,
                        "width": count,
                        "byte_size": object_size,
                        "access": "read",
                    })
                return count
            if name == "memset":
                if len(expr["arguments"]) != 3:
                    raise DSLExecutionError("memset needs destination, value, and count")
                destination = self._evaluate(expr["arguments"][0], environment, types)
                value = self._evaluate(expr["arguments"][1], environment, types)
                count = int(self._evaluate(expr["arguments"][2], environment, types))
                if not isinstance(destination, Pointer) or count < 0:
                    raise DSLExecutionError("memset needs a buffer and nonnegative count")
                item = self.heap.get(destination.object_id)
                if item is None or item.elements is None or self._size_of(item.element_type or "") != 1:
                    raise DSLExecutionError("memset currently supports one-byte buffers")
                for index in range(count):
                    self._write_location(self._byte_buffer_location(destination, index), value,
                                         environment, types)
                return destination
            if name == "memcpy":
                if len(expr["arguments"]) != 3:
                    raise DSLExecutionError("memcpy needs destination, source, and count")
                destination = self._evaluate(expr["arguments"][0], environment, types)
                source = self._evaluate(expr["arguments"][1], environment, types)
                count = int(self._evaluate(expr["arguments"][2], environment, types))
                if not isinstance(destination, Pointer) or not isinstance(source, Pointer) or count < 0:
                    raise DSLExecutionError("memcpy needs two buffers and nonnegative count")
                destination_item = self.heap.get(destination.object_id)
                source_item = self.heap.get(source.object_id)
                if any(item is None or item.elements is None
                       or self._size_of(item.element_type or "") != 1
                       for item in (destination_item, source_item)):
                    raise DSLExecutionError("memcpy currently supports one-byte buffers")
                assert destination_item is not None and source_item is not None
                for index in range(count):
                    source_location = self._byte_buffer_location(source, index)
                    destination_location = self._byte_buffer_location(destination, index)
                    self._checked_buffer_location(source_location)
                    self._checked_buffer_location(destination_location)
                    assert source_item.elements is not None and destination_item.elements is not None
                    destination_item.elements[destination_location.index] = \
                        source_item.elements[source_location.index]
                return destination
            if name == "strcpy":
                if len(expr["arguments"]) != 2:
                    raise DSLExecutionError("strcpy needs destination and source")
                destination = self._evaluate(expr["arguments"][0], environment, types)
                source = self._evaluate(expr["arguments"][1], environment, types)
                if not isinstance(destination, Pointer):
                    raise DSLExecutionError("strcpy destination must be a byte buffer")
                destination_item = self.heap.get(destination.object_id)
                if (destination_item is None or destination_item.elements is None
                        or self._size_of(destination_item.element_type or "") != 1):
                    raise DSLExecutionError("strcpy currently supports one-byte buffers")
                if isinstance(source, str):
                    if not source.isascii():
                        raise DSLExecutionError("strcpy literal source must be ASCII")
                    source_bytes = list(source.split("\x00", 1)[0].encode("ascii") + b"\x00")
                elif isinstance(source, Pointer):
                    if source.object_id == destination.object_id:
                        raise DSLExecutionError("overlapping strcpy is outside this DSL subset")
                    source_item = self.heap.get(source.object_id)
                    if (source_item is None or source_item.elements is None
                            or self._size_of(source_item.element_type or "") != 1):
                        raise DSLExecutionError("strcpy currently supports one-byte buffers")
                    source_bytes = []
                    for index in range(100_001):
                        if index == 100_000:
                            raise DSLExecutionError("strcpy source has no end marker")
                        location = self._byte_buffer_location(source, index)
                        item = self._checked_buffer_location(location)
                        assert item.elements is not None
                        value = item.elements[location.index]
                        if value is UNINITIALIZED:
                            raise DSLExecutionError("strcpy read an uninitialized byte")
                        source_bytes.append(int(value))
                        if int(value) == 0:
                            break
                else:
                    raise DSLExecutionError("strcpy source must be a string or byte buffer")
                for index, byte in enumerate(source_bytes):
                    self._write_location(self._byte_buffer_location(destination, index), byte,
                                         environment, types)
                return destination
            if name == "malloc":
                raise DSLExecutionError("malloc must initialize a typed record pointer")
            arguments = [self._evaluate(x, environment, types) for x in expr["arguments"]]
            return self._call_function(name, arguments)
        if kind in {"field", "slot"}:
            return self._read_location(
                self._resolve_location(expr, environment, types), environment, types
            )
        if kind == "assignment":
            location = self._resolve_location(expr["target"], environment, types)
            source = expr["value"]
            if source.get("kind") == "call" and source.get("name") == "malloc":
                arguments = source.get("arguments", [])
                if len(arguments) != 1:
                    raise DSLExecutionError("malloc needs one byte-size argument")
                target_type = self._expression_type(expr["target"], types)
                record = _record_pointer(target_type)
                pointer_element = _pointer_element(target_type)
                if record:
                    value = self._allocate_record(record)
                elif pointer_element:
                    byte_size = int(self._evaluate(arguments[0], environment, types))
                    value = self._allocate_buffer(
                        pointer_element, byte_size, storage="heap")
                else:
                    raise DSLExecutionError(
                        "malloc assignment needs a typed pointer destination")
                self._write_location(location, value, environment, types)
                return value
            value = self._evaluate(source, environment, types)
            self._write_location(location, value, environment, types)
            return value
        raise DSLExecutionError(f"unknown expression: {kind}")

    def _evaluate_binary(self, expr: dict[str, Any], environment: dict[str, Any],
                         types: dict[str, str]) -> Any:
        op = expr["op"]
        left = self._evaluate(expr["left"], environment, types)
        if op == "&&":
            return int(self._truth(left) and self._truth(
                self._evaluate(expr["right"], environment, types)))
        if op == "||":
            return int(self._truth(left) or self._truth(
                self._evaluate(expr["right"], environment, types)))
        right = self._evaluate(expr["right"], environment, types)
        if isinstance(left, Pointer) or isinstance(right, Pointer):
            if op == "==": return int(left == right)
            if op == "!=": return int(left != right)
            left_type = self._expression_type(expr["left"], types)
            right_type = self._expression_type(expr["right"], types)
            left_element = (_pointer_element(left_type or "")
                            or _array_element(left_type or ""))
            right_element = (_pointer_element(right_type or "")
                             or _array_element(right_type or ""))
            if op == "+" and isinstance(left, Pointer) and not isinstance(right, Pointer):
                if left_element is None:
                    raise DSLExecutionError("pointer addition needs a typed pointer base")
                return Pointer(left.object_id,
                               left.byte_offset + int(right) * self._size_of(left_element))
            if op == "+" and isinstance(right, Pointer) and not isinstance(left, Pointer):
                if right_element is None:
                    raise DSLExecutionError("pointer addition needs a typed pointer base")
                return Pointer(right.object_id,
                               right.byte_offset + int(left) * self._size_of(right_element))
            if op == "-" and isinstance(left, Pointer) and not isinstance(right, Pointer):
                if left_element is None:
                    raise DSLExecutionError("pointer subtraction needs a typed pointer base")
                return Pointer(left.object_id,
                               left.byte_offset - int(right) * self._size_of(left_element))
            raise DSLExecutionError(f"unsupported pointer operator: {op}")
        left_i, right_i = int(left), int(right)
        if op == "+": result = left_i + right_i
        elif op == "-": result = left_i - right_i
        elif op == "*": result = left_i * right_i
        elif op == "/":
            if right_i == 0: raise DSLExecutionError("division by zero")
            result = int(left_i / right_i)
        elif op == "%":
            if right_i == 0: raise DSLExecutionError("remainder by zero")
            quotient = int(left_i / right_i)
            result = left_i - quotient * right_i
        elif op == "&": result = left_i & right_i
        elif op == "|": result = left_i | right_i
        elif op == "^": result = left_i ^ right_i
        elif op == "<<": result = left_i << right_i
        elif op == ">>": result = left_i >> right_i
        elif op == "==": return int(left_i == right_i)
        elif op == "!=": return int(left_i != right_i)
        elif op == "<": return int(left_i < right_i)
        elif op == "<=": return int(left_i <= right_i)
        elif op == ">": return int(left_i > right_i)
        elif op == ">=": return int(left_i >= right_i)
        else: raise DSLExecutionError(f"unknown binary operator: {op}")
        result_type = self._expression_type(expr, types)
        return _normalize_integer(result, result_type)

    def _resolve_location(self, expr: dict[str, Any], environment: dict[str, Any],
                          types: dict[str, str]) -> VariableLocation | HeapLocation | BufferLocation:
        kind = expr["kind"]
        if kind == "name":
            return VariableLocation(expr["name"])
        if kind == "field":
            base = self._evaluate(expr["base"], environment, types)
            if not isinstance(base, Pointer):
                raise DSLExecutionError("field base is not a pointer")
            if base.byte_offset != 0:
                raise DSLExecutionError("record field access needs an object base pointer")
            return HeapLocation(base.object_id, expr["name"])
        if kind == "slot":
            index = int(self._evaluate(expr["position"], environment, types))
            if expr["row"].get("kind") == "field":
                row = self._resolve_location(expr["row"], environment, types)
                if not isinstance(row, HeapLocation):
                    raise DSLExecutionError("record array field did not resolve to storage")
                return HeapLocation(row.object_id, row.field_name, index)
            base = self._evaluate(expr["row"], environment, types)
            if not isinstance(base, Pointer):
                raise DSLExecutionError("array base is not a buffer")
            row_type = self._expression_type(expr["row"], types) or ""
            element_type = _array_element(row_type) or _pointer_element(row_type)
            if element_type is None:
                raise DSLExecutionError("array base needs an element type")
            return self._buffer_location(
                Pointer(base.object_id,
                        base.byte_offset + index * self._size_of(element_type)))
        if kind == "unary" and expr.get("op") == "*":
            pointer = self._evaluate(expr["value"], environment, types)
            if not isinstance(pointer, Pointer):
                raise DSLExecutionError("dereference needs a pointer")
            return self._buffer_location(pointer)
        raise DSLExecutionError(f"expression is not an lvalue: {kind}")

    def _buffer_location(self, pointer: Pointer) -> BufferLocation:
        item = self.heap.get(pointer.object_id)
        if item is None or item.elements is None or item.element_type is None:
            raise DSLExecutionError("pointer does not select a raw buffer object")
        element_size = self._size_of(item.element_type)
        if pointer.byte_offset % element_size:
            raise DSLExecutionError("unaligned pointer dereference is outside this DSL subset")
        return BufferLocation(pointer.object_id, pointer.byte_offset // element_size)

    def _byte_buffer_location(self, pointer: Pointer, byte_delta: int = 0) -> BufferLocation:
        item = self.heap.get(pointer.object_id)
        if (item is None or item.elements is None or item.element_type is None
                or self._size_of(item.element_type) != 1):
            raise DSLExecutionError("operation needs a one-byte buffer")
        return BufferLocation(pointer.object_id, pointer.byte_offset + byte_delta)

    def _read_location(self, location: VariableLocation | HeapLocation | BufferLocation,
                       environment: dict[str, Any], types: dict[str, str]) -> Any:
        if isinstance(location, VariableLocation):
            value = environment.get(location.name, UNINITIALIZED)
            if value is UNINITIALIZED:
                raise DSLExecutionError(f"read of uninitialized variable: {location.name}")
            return value
        if isinstance(location, BufferLocation):
            item = self._checked_buffer_location(location)
            assert item.elements is not None
            value = item.elements[location.index]
            if value is UNINITIALIZED:
                raise DSLExecutionError("read of uninitialized buffer value")
            return value
        item, field_info = self._checked_heap_location(location)
        value = item.values[location.field_name]
        if location.index is not None:
            value = value[location.index]
        if value is UNINITIALIZED:
            raise DSLExecutionError("read of uninitialized heap value")
        return value

    def _write_location(self, location: VariableLocation | HeapLocation | BufferLocation, value: Any,
                        environment: dict[str, Any], types: dict[str, str]) -> None:
        if isinstance(location, VariableLocation):
            environment[location.name] = self._coerce(value, types.get(location.name))
            return
        if isinstance(location, BufferLocation):
            item = self._checked_buffer_location(location)
            assert item.elements is not None
            item.elements[location.index] = self._coerce(value, item.element_type)
            return
        item, field_info = self._checked_heap_location(location)
        target_type = field_info["type"]
        if location.index is not None:
            target_type = _array_element(target_type) or target_type
            item.values[location.field_name][location.index] = self._coerce(value, target_type)
        else:
            item.values[location.field_name] = self._coerce(value, target_type)

    def _checked_heap_location(self, location: HeapLocation) -> tuple[HeapObject, dict[str, Any]]:
        item = self.heap.get(location.object_id)
        if item is None:
            raise DSLExecutionError("unknown heap object")
        if not item.alive:
            raise _BrokenSignal("UseAfterFree", self.current_move,
                                {"object_id": location.object_id,
                                 "field": location.field_name})
        if item.record_name is None:
            raise DSLExecutionError("field access requires a record object")
        record = self.records[item.record_name]
        field_info = next((x for x in record["fields"]
                           if x["name"] == location.field_name), None)
        if field_info is None:
            raise DSLExecutionError(f"unknown field: {item.record_name}.{location.field_name}")
        count = field_info.get("count")
        if location.index is not None and (count is None or not 0 <= location.index < count):
            raise _BrokenSignal("OOB", self.current_move,
                                {"object_id": location.object_id,
                                 "field": location.field_name,
                                 "index": location.index,
                                 "valid_range": [0, count - 1] if count is not None else None})
        return item, field_info

    def _checked_buffer_location(self, location: BufferLocation) -> HeapObject:
        item = self.heap.get(location.object_id)
        if item is None or item.elements is None:
            raise DSLExecutionError("unknown buffer object")
        if not item.alive:
            raise _BrokenSignal("UseAfterFree", self.current_move,
                                {"object_id": location.object_id,
                                 "storage": item.storage,
                                 "index": location.index})
        count = len(item.elements)
        if not 0 <= location.index < count:
            raise _BrokenSignal("OOB", self.current_move,
                                {"object_id": location.object_id,
                                 "storage": item.storage,
                                 "index": location.index,
                                 "valid_range": [0, count - 1],
                                 "byte_size": item.byte_size})
        return item

    def _expression_type(self, expr: dict[str, Any], types: dict[str, str]) -> str | None:
        kind = expr["kind"]
        if kind == "integer": return "int"
        if kind == "name": return types.get(expr["name"])
        if kind == "size_of": return "unsigned long"
        if kind == "unary":
            value_type = self._expression_type(expr["value"], types)
            if expr["op"] == "!":
                return "int"
            if expr["op"] == "&":
                return f"{value_type} *" if value_type else None
            if expr["op"] == "*":
                return _pointer_element(value_type or "")
            return value_type
        if kind == "binary":
            if expr["op"] in {"==", "!=", "<", "<=", ">", ">=", "&&", "||"}:
                return "int"
            left = self._expression_type(expr["left"], types)
            right = self._expression_type(expr["right"], types)
            left_element = _pointer_element(left or "") or _array_element(left or "")
            right_element = _pointer_element(right or "") or _array_element(right or "")
            if expr["op"] in {"+", "-"} and left_element and _integer_type(right):
                return left if _pointer_element(left or "") else f"{left_element} *"
            if expr["op"] == "+" and right_element and _integer_type(left):
                return right if _pointer_element(right or "") else f"{right_element} *"
            return self._usual_integer_type(left, right)
        if kind == "call":
            if expr["name"] in self.functions:
                return self.functions[expr["name"]]["return_type"]
            if expr["name"] == "scanf":
                return "int"
            if expr["name"] == "write":
                return "long"
            if expr["name"] == "strlen":
                return "unsigned long"
            if expr["name"] == "getpid":
                return "unsigned int"
            return None
        if kind == "field":
            base_type = self._expression_type(expr["base"], types) or ""
            record_name = _record_pointer(base_type)
            if record_name and record_name in self.records:
                field_info = next((x for x in self.records[record_name]["fields"]
                                   if x["name"] == expr["name"]), None)
                return field_info["type"] if field_info else None
        if kind == "slot":
            row_type = self._expression_type(expr["row"], types)
            return _array_element(row_type or "") or _pointer_element(row_type or "")
        if kind == "assignment": return self._expression_type(expr["target"], types)
        return None

    @staticmethod
    def _usual_integer_type(left: str | None, right: str | None) -> str | None:
        left_info, right_info = _integer_type(left), _integer_type(right)
        if left_info is None: return right
        if right_info is None: return left
        left_bits, left_signed = left_info
        right_bits, right_signed = right_info
        bits = max(32, left_bits, right_bits)
        signed = left_signed and right_signed
        if left_bits == right_bits and left_signed != right_signed:
            signed = False
        prefix = "" if signed else "unsigned "
        base = "int" if bits == 32 else "long long"
        return prefix + base

    def _size_of(self, type_name: str) -> int:
        name = _strip_qualifiers(type_name)
        if name.startswith("struct "):
            record = name.removeprefix("struct ")
            if record in self.records:
                return self.records[record]["size"]
        if name.endswith("*"): return 8
        info = _integer_type(name)
        if info: return info[0] // 8
        match = re.fullmatch(r"(.+?)\s*\[(\d+)\]", name)
        if match: return self._size_of(match.group(1)) * int(match.group(2))
        raise DSLExecutionError(f"cannot compute sizeof({type_name})")

    @staticmethod
    def _truth(value: Any) -> bool:
        if isinstance(value, Pointer): return True
        return bool(value)

    @staticmethod
    def _coerce(value: Any, type_name: str | None) -> Any:
        if isinstance(value, Pointer) or value is None or type_name is None:
            return value
        if _integer_type(type_name):
            return _normalize_integer(int(value), type_name)
        return value


def execute(model: dict[str, Any], input_value: int | str) -> dict[str, Any]:
    return Interpreter(model, input_value).execute()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path,
                        help="converter output containing private/program_dsl.json")
    parser.add_argument("input", help="one concrete integer or whitespace-free text input")
    args = parser.parse_args()
    path = args.run_dir / "private" / "program_dsl.json"
    if path.is_file():
        model = json.loads(path.read_text(encoding="utf-8"))
    else:
        legacy = args.run_dir / "private" / "program_ast.json"
        if not legacy.is_file():
            raise SystemExit("run directory has no Puzzle DSL or complete AST model")
        model = from_program_model(json.loads(legacy.read_text(encoding="utf-8")))
    print(json.dumps(execute(model, args.input), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
