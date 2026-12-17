#!/usr/bin/env python3
"""Backend-neutral control-flow IR lowered from PUZZLE-DSL-1.

Puzzle Core IR deliberately removes the recursive statement tree from the
execution layer.  Functions contain basic blocks; blocks contain flat
operations and end in an explicit control-flow terminator.  Source metadata is
retained only as a ledger link, not as execution structure.

This module implements the closed schema, fail-closed validation, deterministic
text rendering, and lowering from the current source-oriented Puzzle DSL.  The
concrete byte-addressed executor lives in ``puzzle_core_runtime.py``.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any

import puzzle_dsl


FORMAT = "PUZZLE-CORE-IR-2"
TERMINATORS = {"branch", "jump", "return", "unreachable"}
OPERATIONS = {
    "alloc", "load", "store", "address_field", "address_index",
    "unary", "binary", "phi", "call", "input", "free",
    *TERMINATORS,
}
OPERAND_KINDS = {"temp", "argument", "integer", "text", "sizeof"}


class CoreValidationError(ValueError):
    """The supplied JSON is outside the closed Puzzle Core IR schema."""


class CoreLoweringError(ValueError):
    """The source-oriented DSL cannot be represented by the current Core subset."""


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise CoreValidationError(message)


def _strip_qualifiers(type_name: str) -> str:
    return re.sub(r"\b(?:const|volatile|restrict)\b", "", type_name).strip()


def _array_type(type_name: str) -> tuple[str, int] | None:
    match = re.fullmatch(r"(.+?)\s*\[(\d+)\]", _strip_qualifiers(type_name))
    return (match.group(1).strip(), int(match.group(2))) if match else None


def _pointer_element(type_name: str) -> str | None:
    match = re.fullmatch(r"(.+?)\s*\*", _strip_qualifiers(type_name))
    return match.group(1).strip() if match else None


def _record_name(type_name: str) -> str | None:
    match = re.fullmatch(r"struct\s+(\w+)", _strip_qualifiers(type_name))
    return match.group(1) if match else None


def _source_string(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    return value


def _scanf_spec(call: dict[str, Any]) -> tuple[str, int | None] | None:
    arguments = call.get("arguments", [])
    if call.get("name") != "scanf" or not arguments:
        return None
    if arguments[0].get("kind") != "text":
        return None
    match = re.fullmatch(
        r"\s*%(\d*)([ds])\s*", _source_string(arguments[0].get("value", "")))
    if match is None:
        return None
    width_text, conversion = match.groups()
    width = int(width_text) if width_text else None
    return None if width is not None and width <= 0 else (conversion, width)


def _integer(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _text(value: str) -> dict[str, Any]:
    return {"kind": "text", "value": value}


def _temp(name: str) -> dict[str, Any]:
    return {"kind": "temp", "name": name}


def _argument(name: str) -> dict[str, Any]:
    return {"kind": "argument", "name": name}


def _validate_operand(operand: object, context: str) -> None:
    _need(isinstance(operand, dict), f"{context} must be an operand object")
    kind = operand.get("kind")
    _need(kind in OPERAND_KINDS, f"{context} has unsupported operand kind: {kind}")
    if kind in {"temp", "argument"}:
        _need(isinstance(operand.get("name"), str) and bool(operand["name"]),
              f"{context} {kind} needs a name")
    elif kind == "integer":
        _need(isinstance(operand.get("value"), int), f"{context} integer needs a value")
    elif kind == "text":
        _need(isinstance(operand.get("value"), str), f"{context} text needs a value")
    elif kind == "sizeof":
        _need(isinstance(operand.get("type"), str), f"{context} sizeof needs a type")


def validate_program(model: dict[str, Any]) -> None:
    """Validate structure and CFG closure without guessing missing semantics."""
    _need(model.get("format") == FORMAT, f"expected {FORMAT}")
    _need(model.get("entry") == "main", "Puzzle Core currently needs main as entry")
    _need(isinstance(model.get("records"), dict), "records must be an object")
    _need(isinstance(model.get("functions"), list), "functions must be a list")
    _need(isinstance(model.get("data_layout"), dict), "data_layout must be an object")
    _need(model["data_layout"].get("pointer_bits") == 64,
          "Puzzle Core currently requires 64-bit pointers")
    _need(model["data_layout"].get("endianness") == "little",
          "Puzzle Core currently requires little-endian layout")

    function_names = [function.get("name") for function in model["functions"]]
    _need(None not in function_names, "every function needs a name")
    _need(len(function_names) == len(set(function_names)), "duplicate function name")
    _need("main" in function_names, "main function is missing")

    operation_ids: set[str] = set()
    for function in model["functions"]:
        _need(isinstance(function.get("parameters"), list), "parameters must be a list")
        _need(isinstance(function.get("blocks"), list) and function["blocks"],
              f"function {function['name']} needs blocks")
        block_ids = [block.get("id") for block in function["blocks"]]
        _need(None not in block_ids, f"function {function['name']} has unnamed block")
        _need(len(block_ids) == len(set(block_ids)),
              f"function {function['name']} has duplicate block ids")
        _need(function.get("entry") in block_ids,
              f"function {function['name']} entry block is missing")
        block_set = set(block_ids)
        results: set[str] = set()

        for block in function["blocks"]:
            operations = block.get("operations")
            _need(isinstance(operations, list) and operations,
                  f"block {block['id']} needs operations")
            _need(operations[-1].get("op") in TERMINATORS,
                  f"block {block['id']} needs a final terminator")
            _need(not any(op.get("op") in TERMINATORS for op in operations[:-1]),
                  f"block {block['id']} has an early terminator")
            for operation in operations:
                op_id = operation.get("id")
                opcode = operation.get("op")
                _need(isinstance(op_id, str), f"operation in {block['id']} needs an id")
                _need(op_id not in operation_ids, f"duplicate operation id: {op_id}")
                operation_ids.add(op_id)
                _need(opcode in OPERATIONS, f"unsupported Core operation: {opcode}")
                _need(isinstance(operation.get("source"), dict),
                      f"{op_id} needs source metadata")
                if "result" in operation:
                    result = operation["result"]
                    _need(isinstance(result, str) and result.startswith("%v"),
                          f"{op_id} has invalid result name")
                    _need(result not in results, f"duplicate temporary: {result}")
                    results.add(result)

                for key in ("extent", "address", "value", "base", "index", "condition",
                            "destination", "left", "right"):
                    if key in operation:
                        _validate_operand(operation[key], f"{op_id}.{key}")
                if "arguments" in operation:
                    _need(isinstance(operation["arguments"], list),
                          f"{op_id}.arguments must be a list")
                    for index, operand in enumerate(operation["arguments"]):
                        _validate_operand(operand, f"{op_id}.arguments[{index}]")
                if "incoming" in operation:
                    _need(isinstance(operation["incoming"], list),
                          f"{op_id}.incoming must be a list")
                    for index, incoming in enumerate(operation["incoming"]):
                        _need(isinstance(incoming, dict),
                              f"{op_id}.incoming[{index}] must be an object")
                        _need(incoming.get("block") in block_set,
                              f"{op_id}.incoming[{index}] block is not in the function")
                        _validate_operand(incoming.get("value"),
                                          f"{op_id}.incoming[{index}].value")

                if opcode == "alloc":
                    _need(operation.get("storage") in {"stack", "heap"},
                          f"{op_id} alloc needs stack or heap storage")
                    _need("result" in operation and "extent" in operation,
                          f"{op_id} alloc needs result and extent")
                elif opcode == "load":
                    _need("result" in operation and "address" in operation,
                          f"{op_id} load needs result and address")
                elif opcode == "store":
                    _need("address" in operation and "value" in operation,
                          f"{op_id} store needs address and value")
                elif opcode in {"address_field", "address_index"}:
                    _need("result" in operation and "base" in operation,
                          f"{op_id} address operation needs result and base")
                elif opcode in {"unary", "binary", "phi", "call", "input"}:
                    _need("result" in operation, f"{op_id} {opcode} needs a result")
                    if opcode == "unary":
                        _need("value" in operation, f"{op_id} unary needs a value")
                    elif opcode == "binary":
                        _need("left" in operation and "right" in operation,
                              f"{op_id} binary needs left and right operands")
                    elif opcode == "phi":
                        _need(len(operation.get("incoming", [])) >= 2,
                              f"{op_id} phi needs at least two incoming values")
                    elif opcode == "input":
                        _need("destination" in operation,
                              f"{op_id} input needs a destination")
                elif opcode == "free":
                    _need("address" in operation, f"{op_id} free needs an address")
                elif opcode == "branch":
                    _need(operation.get("true") in block_set,
                          f"{op_id} true target is not a block")
                    _need(operation.get("false") in block_set,
                          f"{op_id} false target is not a block")
                elif opcode == "jump":
                    _need(operation.get("target") in block_set,
                          f"{op_id} jump target is not a block")
                elif opcode == "return" and "value" in operation:
                    _validate_operand(operation["value"], f"{op_id}.value")


@dataclass(frozen=True)
class Value:
    operand: dict[str, Any]
    type: str


class CoreLowerer:
    def __init__(self, model: dict[str, Any], target: str):
        puzzle_dsl.validate_program(model)
        self.model = model
        self.target = target
        self.records = model["records"]
        self.function_types = {
            function["name"]: function["return_type"] for function in model["functions"]
        }
        self._operation_counter = 0
        self._temporary_counter = 0

    def operation_id(self) -> str:
        self._operation_counter += 1
        return f"CoreOp-{self._operation_counter:04d}"

    def temporary(self) -> str:
        self._temporary_counter += 1
        return f"%v{self._temporary_counter:04d}"

    def sizeof(self, type_name: str) -> int:
        name = _strip_qualifiers(type_name)
        if array := _array_type(name):
            return self.sizeof(array[0]) * array[1]
        if name.endswith("*"):
            return 8
        primitive = {
            "char": 1, "signed char": 1, "unsigned char": 1,
            "short": 2, "short int": 2, "signed short": 2,
            "signed short int": 2, "unsigned short": 2,
            "unsigned short int": 2, "int": 4, "signed": 4,
            "signed int": 4, "unsigned": 4, "unsigned int": 4,
            "long": 8, "long int": 8, "signed long": 8,
            "signed long int": 8, "unsigned long": 8,
            "unsigned long int": 8, "long long": 8,
            "long long int": 8, "unsigned long long": 8,
            "unsigned long long int": 8,
        }
        if name in primitive:
            return primitive[name]
        if record := _record_name(name):
            if record in self.records:
                return self.records[record]["size"]
        raise CoreLoweringError(f"cannot compute Core size of {type_name}")

    def lower(self) -> dict[str, Any]:
        functions = [FunctionLowerer(self, function).lower()
                     for function in self.model["functions"]]
        result = {
            "format": FORMAT,
            "source_format": self.model["format"],
            "source_sha256": self.model.get("source_sha256", ""),
            "target": self.target,
            "data_layout": {"pointer_bits": 64, "endianness": "little"},
            "entry": "main",
            "records": self.records,
            "globals": [],
            "functions": functions,
            "external_symbols": list(self.model.get("external_calls", [])),
            "semantics": {
                "cfg": "each basic block executes operations in order and ends in one terminator",
                "evaluation_order": "left-to-right, inherited from PUZZLE-DSL-1",
                "memory": "Pointer(object_id, offset) over byte arrays with per-byte initialization",
                "source_metadata": "ledger only; it does not control execution",
            },
        }
        validate_program(result)
        return result


class FunctionLowerer:
    def __init__(self, module: CoreLowerer, function: dict[str, Any]):
        self.module = module
        self.function = function
        self.name = function["name"]
        self.types: dict[str, str] = {
            parameter["name"]: parameter["type"] for parameter in function["parameters"]
        }
        self.slots: dict[str, Value] = {}
        self.blocks: list[dict[str, Any]] = []
        self._block_counter = 0
        self.current = self.new_block("entry", exact=True)
        self.synthetic_source = {
            "statement_id": None, "move": None,
            "line": function.get("line"), "ast_kind": "FunctionEntry",
        }

    def new_block(self, role: str, *, exact: bool = False) -> dict[str, Any]:
        if exact:
            block_id = f"{self.name}.entry"
        else:
            self._block_counter += 1
            block_id = f"{self.name}.{role}.{self._block_counter:03d}"
        block = {"id": block_id, "operations": []}
        self.blocks.append(block)
        return block

    @staticmethod
    def source(statement: dict[str, Any]) -> dict[str, Any]:
        return {
            "statement_id": statement.get("id"),
            "move": statement.get("public_id"),
            "line": statement.get("line"),
            "ast_kind": statement.get("ast_kind"),
        }

    def emit(self, opcode: str, source: dict[str, Any], *,
             result_type: str | None = None, **fields: Any) -> Value | None:
        operation: dict[str, Any] = {
            "id": self.module.operation_id(), "op": opcode, **fields,
            "source": source,
        }
        value: Value | None = None
        if result_type is not None:
            result = self.module.temporary()
            operation["result"] = result
            operation["result_type"] = result_type
            value = Value(_temp(result), result_type)
        self.current["operations"].append(operation)
        return value

    def terminated(self) -> bool:
        operations = self.current["operations"]
        return bool(operations and operations[-1]["op"] in TERMINATORS)

    def emit_jump(self, target: dict[str, Any], source: dict[str, Any]) -> None:
        if not self.terminated():
            self.emit("jump", source, target=target["id"])

    def lower(self) -> dict[str, Any]:
        for parameter in self.function["parameters"]:
            source = {
                "statement_id": None, "move": None,
                "line": self.function.get("line"), "ast_kind": "ParmVarDecl",
            }
            slot = self.emit(
                "alloc", source, result_type=f"{parameter['type']} *",
                storage="stack", extent=_integer(self.module.sizeof(parameter["type"])),
                source_type=parameter["type"], variable=parameter["name"],
            )
            assert slot is not None
            self.slots[parameter["name"]] = slot
            self.emit(
                "store", source, address=slot.operand,
                value=_argument(parameter["name"]), value_type=parameter["type"],
                width=self.module.sizeof(parameter["type"]),
            )

        self.lower_statements(self.function["body"])
        for block in self.blocks:
            self.current = block
            if not self.terminated():
                source = dict(self.synthetic_source)
                source["ast_kind"] = "ImplicitFunctionEnd"
                if self.function["return_type"] == "void":
                    self.emit("return", source)
                elif self.name == "main":
                    self.emit("return", source, value=_integer(0), value_type="int")
                else:
                    self.emit("unreachable", source, reason="non-void function reached its end")

        return {
            "name": self.name,
            "parameters": self.function["parameters"],
            "return_type": self.function["return_type"],
            "entry": f"{self.name}.entry",
            "blocks": self.blocks,
        }

    def lower_statements(self, statements: list[dict[str, Any]]) -> None:
        for statement in statements:
            if self.terminated():
                self.current = self.new_block("dead")
            self.lower_statement(statement)

    def lower_statement(self, statement: dict[str, Any]) -> None:
        kind = statement["kind"]
        source = self.source(statement)
        if kind == "declare":
            type_name = statement["type"]
            slot = self.emit(
                "alloc", source, result_type=f"{type_name} *",
                storage="stack", extent=_integer(self.module.sizeof(type_name)),
                source_type=type_name, variable=statement["name"],
            )
            assert slot is not None
            self.types[statement["name"]] = type_name
            self.slots[statement["name"]] = slot
            if statement.get("initial") is not None:
                value = self.value(statement["initial"], source)
                self.emit(
                    "store", source, address=slot.operand, value=value.operand,
                    value_type=type_name, width=self.module.sizeof(type_name),
                )
            return
        if kind == "action":
            self.value(statement["expression"], source)
            return
        if kind == "return":
            if statement.get("value") is None:
                self.emit("return", source)
            else:
                value = self.value(statement["value"], source)
                self.emit("return", source, value=value.operand, value_type=value.type)
            return
        if kind == "if":
            condition = self.value(statement["condition"], source)
            then_block = self.new_block("if.then")
            else_block = self.new_block("if.else")
            merge_block = self.new_block("if.merge")
            branch_block = self.current
            self.current = branch_block
            self.emit("branch", source, condition=condition.operand,
                      true=then_block["id"], false=else_block["id"])
            self.current = then_block
            self.lower_statements(statement["then"])
            self.emit_jump(merge_block, source)
            self.current = else_block
            self.lower_statements(statement["else"])
            self.emit_jump(merge_block, source)
            self.current = merge_block
            return
        if kind == "while":
            condition_block = self.new_block("while.condition")
            body_block = self.new_block("while.body")
            exit_block = self.new_block("while.exit")
            self.emit_jump(condition_block, source)
            self.current = condition_block
            condition = self.value(statement["condition"], source)
            self.emit("branch", source, condition=condition.operand,
                      true=body_block["id"], false=exit_block["id"])
            self.current = body_block
            self.lower_statements(statement["body"])
            self.emit_jump(condition_block, source)
            self.current = exit_block
            return
        if kind == "for":
            self.lower_statements(statement["init"])
            condition_block = self.new_block("for.condition")
            body_block = self.new_block("for.body")
            step_block = self.new_block("for.step")
            exit_block = self.new_block("for.exit")
            self.emit_jump(condition_block, source)
            self.current = condition_block
            condition = self.value(statement["condition"], source)
            self.emit("branch", source, condition=condition.operand,
                      true=body_block["id"], false=exit_block["id"])
            self.current = body_block
            self.lower_statements(statement["body"])
            self.emit_jump(step_block, source)
            self.current = step_block
            self.value(statement["step"], source)
            self.emit_jump(condition_block, source)
            self.current = exit_block
            return
        raise CoreLoweringError(f"unsupported Puzzle DSL statement: {kind}")

    def expression_type(self, expression: dict[str, Any]) -> str:
        kind = expression["kind"]
        if kind == "integer":
            return "int"
        if kind == "text":
            return "const char *"
        if kind == "name":
            if expression["name"] not in self.types:
                raise CoreLoweringError(f"unknown local name: {expression['name']}")
            return self.types[expression["name"]]
        if kind == "size_of":
            return "unsigned long"
        if kind == "unary":
            if expression["op"] == "&":
                return f"{self.expression_type(expression['value'])} *"
            if expression["op"] == "*":
                element = _pointer_element(self.expression_type(expression["value"]))
                if element is None:
                    raise CoreLoweringError("dereference of non-pointer expression")
                return element
            return "int" if expression["op"] == "!" else self.expression_type(expression["value"])
        if kind == "binary":
            if expression["op"] in {"==", "!=", "<", "<=", ">", ">=", "&&", "||"}:
                return "int"
            left_type = self.expression_type(expression["left"])
            right_type = self.expression_type(expression["right"])
            left_array = _array_type(left_type)
            right_array = _array_type(right_type)
            left_element = _pointer_element(left_type) or (left_array[0] if left_array else None)
            right_element = _pointer_element(right_type) or (right_array[0] if right_array else None)
            if expression["op"] in {"+", "-"} and left_element and not (
                    _pointer_element(right_type) or right_array):
                return left_type if _pointer_element(left_type) else f"{left_element} *"
            if expression["op"] == "+" and right_element and not (
                    _pointer_element(left_type) or left_array):
                return right_type if _pointer_element(right_type) else f"{right_element} *"
            return left_type
        if kind == "assignment":
            return self.expression_type(expression["target"])
        if kind == "call":
            name = expression["name"]
            if name in self.module.function_types:
                return self.module.function_types[name]
            if name == "scanf":
                return "int"
            if name == "malloc":
                return "void *"
            if name == "free":
                return "void"
            if name == "write":
                return "long"
            if name == "strlen":
                return "unsigned long"
            if name == "getpid":
                return "unsigned int"
            if name in {"memset", "memcpy", "strcpy"} and expression["arguments"]:
                return self.expression_type(expression["arguments"][0])
            return "int"
        if kind == "field":
            _, field = self.field_layout(expression)
            return field["type"]
        if kind == "slot":
            row_type = self.expression_type(expression["row"])
            element = (_array_type(row_type) or (_pointer_element(row_type), 0))[0]
            if not element:
                raise CoreLoweringError(f"subscript of non-array type: {row_type}")
            return element
        raise CoreLoweringError(f"cannot infer Core type for expression: {kind}")

    def field_layout(self, expression: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        base_type = self.expression_type(expression["base"])
        record_type = _pointer_element(base_type) if expression.get("arrow") else base_type
        record = _record_name(record_type or "")
        if record is None or record not in self.module.records:
            raise CoreLoweringError(f"field base is not a known record: {base_type}")
        field = next((item for item in self.module.records[record]["fields"]
                      if item["name"] == expression["name"]), None)
        if field is None:
            raise CoreLoweringError(f"unknown field: {record}.{expression['name']}")
        return record, field

    def lvalue(self, expression: dict[str, Any], source: dict[str, Any]) -> Value:
        kind = expression["kind"]
        if kind == "name":
            name = expression["name"]
            if name not in self.slots:
                raise CoreLoweringError(f"name has no Core storage slot: {name}")
            return self.slots[name]
        if kind == "unary" and expression.get("op") == "*":
            pointer = self.value(expression["value"], source)
            element = _pointer_element(pointer.type)
            if element is None:
                raise CoreLoweringError("dereference needs a pointer")
            return Value(pointer.operand, f"{element} *")
        if kind == "field":
            record, field = self.field_layout(expression)
            if expression.get("arrow"):
                base = self.value(expression["base"], source)
            else:
                base = self.lvalue(expression["base"], source)
            result = self.emit(
                "address_field", source, result_type=f"{field['type']} *",
                base=base.operand, record=record, field=field["name"],
                byte_offset=field["offset"], field_type=field["type"],
            )
            assert result is not None
            return result
        if kind == "slot":
            row_type = self.expression_type(expression["row"])
            array = _array_type(row_type)
            if array:
                base = self.lvalue(expression["row"], source)
                element_type = array[0]
            else:
                element_type = _pointer_element(row_type)
                if element_type is None:
                    raise CoreLoweringError(f"subscript base is not a pointer: {row_type}")
                base = self.value(expression["row"], source)
            index = self.value(expression["position"], source)
            result = self.emit(
                "address_index", source, result_type=f"{element_type} *",
                base=base.operand, index=index.operand,
                element_type=element_type, scale=self.module.sizeof(element_type),
            )
            assert result is not None
            return result
        raise CoreLoweringError(f"expression is not a Core lvalue: {kind}")

    def value(self, expression: dict[str, Any], source: dict[str, Any]) -> Value:
        kind = expression["kind"]
        if kind == "integer":
            return Value(_integer(expression["value"]), "int")
        if kind == "text":
            return Value(_text(_source_string(expression["value"])), "const char *")
        if kind == "size_of":
            return Value(_integer(self.module.sizeof(expression["type"])), "unsigned long")
        if kind == "unary" and expression["op"] == "&":
            return self.lvalue(expression["value"], source)
        if kind in {"name", "field", "slot"} or (kind == "unary" and expression["op"] == "*"):
            type_name = self.expression_type(expression)
            address = self.lvalue(expression, source)
            if array := _array_type(type_name):
                return Value(address.operand, f"{array[0]} *")
            result = self.emit(
                "load", source, result_type=type_name, address=address.operand,
                value_type=type_name, width=self.module.sizeof(type_name),
            )
            assert result is not None
            return result
        if kind == "unary":
            operand = self.value(expression["value"], source)
            result_type = self.expression_type(expression)
            result = self.emit(
                "unary", source, result_type=result_type,
                operator=expression["op"], value=operand.operand,
            )
            assert result is not None
            return result
        if kind == "binary":
            if expression["op"] in {"&&", "||"}:
                return self.logical_value(expression, source)
            left_type = self.expression_type(expression["left"])
            right_type = self.expression_type(expression["right"])
            left_array = _array_type(left_type)
            right_array = _array_type(right_type)
            left_element = _pointer_element(left_type) or (left_array[0] if left_array else None)
            right_element = _pointer_element(right_type) or (right_array[0] if right_array else None)
            pointer_base = None
            pointer_element = None
            index_expression = None
            negate_index = False
            if (expression["op"] in {"+", "-"} and left_element
                    and not (_pointer_element(right_type) or right_array)):
                pointer_base = expression["left"]
                pointer_element = left_element
                index_expression = expression["right"]
                negate_index = expression["op"] == "-"
            elif (expression["op"] == "+" and right_element
                  and not (_pointer_element(left_type) or left_array)):
                pointer_base = expression["right"]
                pointer_element = right_element
                index_expression = expression["left"]
            if pointer_base is not None and pointer_element is not None \
                    and index_expression is not None:
                base = self.value(pointer_base, source)
                index = self.value(index_expression, source)
                if negate_index:
                    negated = self.emit(
                        "unary", source, result_type=index.type,
                        operator="-", value=index.operand,
                    )
                    assert negated is not None
                    index = negated
                result = self.emit(
                    "address_index", source, result_type=f"{pointer_element} *",
                    base=base.operand, index=index.operand,
                    element_type=pointer_element,
                    scale=self.module.sizeof(pointer_element),
                )
                assert result is not None
                return result
            left = self.value(expression["left"], source)
            right = self.value(expression["right"], source)
            result_type = self.expression_type(expression)
            result = self.emit(
                "binary", source, result_type=result_type,
                operator=expression["op"], left=left.operand, right=right.operand,
            )
            assert result is not None
            return result
        if kind == "assignment":
            address = self.lvalue(expression["target"], source)
            assigned = self.value(expression["value"], source)
            target_type = self.expression_type(expression["target"])
            self.emit(
                "store", source, address=address.operand, value=assigned.operand,
                value_type=target_type, width=self.module.sizeof(target_type),
            )
            return Value(assigned.operand, target_type)
        if kind == "call":
            return self.call(expression, source)
        raise CoreLoweringError(f"unsupported Core expression: {kind}")

    def logical_value(self, expression: dict[str, Any],
                      source: dict[str, Any]) -> Value:
        """Lower C short-circuit logic to explicit CFG and a temporary slot."""
        operator = expression["op"]
        left = self.value(expression["left"], source)
        rhs_block = self.new_block("logic.rhs")
        short_block = self.new_block("logic.short")
        merge_block = self.new_block("logic.merge")
        branch_block = self.current
        self.current = branch_block
        if operator == "&&":
            true_target, false_target = rhs_block, short_block
            short_value = 0
        else:
            true_target, false_target = short_block, rhs_block
            short_value = 1
        self.emit(
            "branch", source, condition=left.operand,
            true=true_target["id"], false=false_target["id"],
        )

        self.current = short_block
        short_predecessor = self.current["id"]
        self.emit_jump(merge_block, source)

        self.current = rhs_block
        right = self.value(expression["right"], source)
        negated = self.emit(
            "unary", source, result_type="int", operator="!", value=right.operand,
        )
        assert negated is not None
        truth = self.emit(
            "unary", source, result_type="int", operator="!", value=negated.operand,
        )
        assert truth is not None
        rhs_predecessor = self.current["id"]
        self.emit_jump(merge_block, source)

        self.current = merge_block
        result = self.emit(
            "phi", source, result_type="int", incoming=[
                {"block": short_predecessor, "value": _integer(short_value)},
                {"block": rhs_predecessor, "value": truth.operand},
            ],
        )
        assert result is not None
        return result

    def call(self, expression: dict[str, Any], source: dict[str, Any]) -> Value:
        name = expression["name"]
        arguments = expression.get("arguments", [])
        if name == "scanf":
            spec = _scanf_spec(expression)
            if spec is None or len(arguments) < 2:
                raise CoreLoweringError("Core input needs one supported scanf conversion")
            destination = self.value(arguments[-1], source)
            result = self.emit(
                "input", source, result_type="int", stream="stdin",
                conversion=spec[0], width=spec[1], destination=destination.operand,
                format=_source_string(arguments[0]["value"]),
            )
            assert result is not None
            return result
        if name == "malloc":
            if len(arguments) != 1:
                raise CoreLoweringError("malloc needs one extent")
            extent = self.value(arguments[0], source)
            result = self.emit(
                "alloc", source, result_type="void *", storage="heap",
                extent=extent.operand, source_type="raw bytes", zeroed=False,
            )
            assert result is not None
            return result
        if name == "free":
            if len(arguments) != 1:
                raise CoreLoweringError("free needs one pointer")
            address = self.value(arguments[0], source)
            self.emit("free", source, address=address.operand)
            return Value(_integer(0), "void")
        lowered_arguments = [self.value(argument, source).operand for argument in arguments]
        result_type = self.expression_type(expression)
        result = self.emit(
            "call", source, result_type=result_type,
            target=name, arguments=lowered_arguments,
            linkage="internal" if name in self.module.function_types else "external",
        )
        assert result is not None
        return result


def lower_program(model: dict[str, Any], *,
                  target: str = "x86_64-unknown-linux-gnu") -> dict[str, Any]:
    """Lower a validated PUZZLE-DSL-1 program into Puzzle Core IR."""
    return CoreLowerer(model, target).lower()


def operation_ledger(model: dict[str, Any]) -> list[dict[str, Any]]:
    validate_program(model)
    return [
        {
            "operation_id": operation["id"],
            "function": function["name"],
            "block": block["id"],
            **operation["source"],
        }
        for function in model["functions"]
        for block in function["blocks"]
        for operation in block["operations"]
    ]


def _operand_text(operand: dict[str, Any]) -> str:
    kind = operand["kind"]
    if kind in {"temp", "argument"}:
        return operand["name"] if kind == "temp" else f"${operand['name']}"
    if kind == "integer":
        return str(operand["value"])
    if kind == "text":
        return json.dumps(operand["value"], ensure_ascii=False)
    if kind == "sizeof":
        return f"sizeof({operand['type']})"
    raise CoreValidationError(f"unknown operand kind: {kind}")


def render_text(model: dict[str, Any]) -> str:
    """Render a stable inspection syntax; JSON remains the canonical form."""
    validate_program(model)
    lines = [
        "puzzle-core-ir 2;",
        f"target {model['target']};",
        f"layout little-endian pointer-bits {model['data_layout']['pointer_bits']};",
        f"entry {model['entry']};",
        "",
    ]
    for function in model["functions"]:
        parameters = ", ".join(
            f"{parameter['name']} : {parameter['type']}"
            for parameter in function["parameters"]
        )
        lines.append(
            f"function {function['name']}({parameters}) -> {function['return_type']} "
            f"entry {function['entry']} {{"
        )
        for block in function["blocks"]:
            lines.append(f"  block {block['id']}:")
            for operation in block["operations"]:
                prefix = (f"{operation['result']} = " if "result" in operation else "")
                opcode = operation["op"]
                if opcode == "alloc":
                    body = (f"alloc {operation['storage']} {_operand_text(operation['extent'])} "
                            f"as {operation['source_type']}")
                elif opcode == "load":
                    body = f"load {operation['value_type']} from {_operand_text(operation['address'])}"
                elif opcode == "store":
                    body = (f"store {operation['value_type']} {_operand_text(operation['value'])} "
                            f"to {_operand_text(operation['address'])}")
                elif opcode == "address_field":
                    body = (f"address-field {_operand_text(operation['base'])} "
                            f"+{operation['byte_offset']} ({operation['record']}.{operation['field']})")
                elif opcode == "address_index":
                    body = (f"address-index {_operand_text(operation['base'])} "
                            f"[{_operand_text(operation['index'])}] scale {operation['scale']}")
                elif opcode == "unary":
                    body = f"unary {operation['operator']} {_operand_text(operation['value'])}"
                elif opcode == "binary":
                    body = (f"binary {_operand_text(operation['left'])} {operation['operator']} "
                            f"{_operand_text(operation['right'])}")
                elif opcode == "phi":
                    incoming = ", ".join(
                        f"[{item['block']}: {_operand_text(item['value'])}]"
                        for item in operation["incoming"]
                    )
                    body = f"phi {incoming}"
                elif opcode == "call":
                    args = ", ".join(_operand_text(x) for x in operation["arguments"])
                    body = f"call {operation['target']}({args})"
                elif opcode == "input":
                    width = "" if operation.get("width") is None else str(operation["width"])
                    body = (f"input {operation['stream']} %{width}{operation['conversion']} "
                            f"to {_operand_text(operation['destination'])}")
                elif opcode == "free":
                    body = f"free {_operand_text(operation['address'])}"
                elif opcode == "branch":
                    body = (f"branch {_operand_text(operation['condition'])} "
                            f"? {operation['true']} : {operation['false']}")
                elif opcode == "jump":
                    body = f"jump {operation['target']}"
                elif opcode == "return":
                    body = "return" + (
                        f" {_operand_text(operation['value'])}" if "value" in operation else "")
                elif opcode == "unreachable":
                    body = f"unreachable {json.dumps(operation.get('reason', ''))}"
                else:
                    raise CoreValidationError(f"cannot render Core operation: {opcode}")
                move = operation["source"].get("move") or "synthetic"
                lines.append(f"    {operation['id']}: {prefix}{body};  # {move}")
        lines.extend(["}", ""])
    return "\n".join(lines).rstrip() + "\n"


def statistics(model: dict[str, Any]) -> dict[str, int]:
    validate_program(model)
    blocks = sum(len(function["blocks"]) for function in model["functions"])
    operations = sum(
        len(block["operations"])
        for function in model["functions"] for block in function["blocks"]
    )
    return {"functions": len(model["functions"]), "blocks": blocks,
            "operations": operations}
