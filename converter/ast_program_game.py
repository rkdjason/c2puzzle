#!/usr/bin/env python3
"""Translate a complete supported source AST into a neutral game program.

This module performs no property-directed slicing and
does not construct safety, violation, candidate, or witness formulae.  Every
supported source statement in every defined function is normalized in source
order and rendered under the same game rules.  Finding an invalid action is a
downstream solver task.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import random
import re
from pathlib import Path
from typing import Any


WRAPPERS = {
    "ImplicitCastExpr", "ParenExpr", "CStyleCastExpr",
    "MaterializeTemporaryExpr", "ExprWithCleanups",
}

DISPLAY_BINARY = {
    "+": "+", "-": "−", "*": "×", "/": "÷", "%": "remainder",
    "==": "=", "!=": "≠", "<": "<", "<=": "≤", ">": ">", ">=": "≥",
    "&&": "AND", "||": "OR", "|": "MERGE", "^": "TOGGLE",
    "<<": "MOVE-LEFT", ">>": "MOVE-RIGHT",
}


def _unwrap(node: dict[str, Any]) -> dict[str, Any]:
    while node.get("kind") in WRAPPERS and len(node.get("inner", [])) == 1:
        node = node["inner"][0]
    return node


def _decl_name(node: dict[str, Any]) -> str | None:
    node = _unwrap(node)
    if node.get("kind") == "DeclRefExpr":
        return node.get("referencedDecl", {}).get("name")
    return None


def _call_parts(node: dict[str, Any]) -> tuple[str | None, list[dict[str, Any]]]:
    node = _unwrap(node)
    if node.get("kind") != "CallExpr" or not node.get("inner"):
        return None, []
    return _decl_name(node["inner"][0]), node["inner"][1:]


class CompleteASTNormalizer:
    def __init__(self, ast: dict[str, Any], source: str, source_sha256: str):
        self.ast = ast
        self.source = source
        self.source_sha256 = source_sha256
        self.typedefs: dict[str, str] = {}
        self.records: dict[str, dict[str, Any]] = {}
        self.functions: dict[str, dict[str, Any]] = {}
        self.ledger: list[dict[str, Any]] = []
        self.node_counts: dict[str, int] = {}
        self.external_calls: set[str] = set()
        self._statement_id = 0
        for node in ast.get("inner", []):
            if node.get("kind") == "TypedefDecl" and node.get("name"):
                location = node.get("loc", {})
                line = location.get("line")
                if (location.get("includedFrom") or not isinstance(line, int)
                        or not 1 <= line <= len(source.splitlines())):
                    continue
                underlying = node.get("type", {}).get("qualType")
                if isinstance(underlying, str) and underlying != node["name"]:
                    self.typedefs[node["name"]] = underlying
        for node in ast.get("inner", []):
            if node.get("kind") == "RecordDecl" and node.get("completeDefinition"):
                self.records[node.get("name", "")] = self._record(node)
            if node.get("kind") == "FunctionDecl" and self._body(node) is not None:
                self.functions[node.get("name", "")] = node

    def _canonical_type(self, qual: str) -> str:
        result = qual
        for _ in range(len(self.typedefs) + 1):
            changed = result
            for alias, underlying in sorted(
                    self.typedefs.items(), key=lambda item: len(item[0]), reverse=True):
                changed = re.sub(rf"\b{re.escape(alias)}\b", underlying, changed)
            if changed == result:
                return result
            result = changed
        raise ValueError(f"cyclic source typedef: {qual}")

    def line(self, node: dict[str, Any]) -> int | None:
        for where in (node.get("loc", {}), node.get("range", {}).get("begin", {})):
            if isinstance(where.get("line"), int):
                return where["line"]
            if isinstance(where.get("offset"), int):
                return self.source.count("\n", 0, where["offset"]) + 1
        return None

    @staticmethod
    def _body(fn: dict[str, Any]) -> dict[str, Any] | None:
        return next((x for x in fn.get("inner", []) if x.get("kind") == "CompoundStmt"), None)

    @staticmethod
    def _params(fn: dict[str, Any]) -> list[dict[str, Any]]:
        return [x for x in fn.get("inner", []) if x.get("kind") == "ParmVarDecl"]

    def _type_layout(self, qual: str) -> tuple[int, int, int | None, int | None]:
        qual = self._canonical_type(qual)
        qual = re.sub(r"\b(?:const|volatile|restrict)\b", "", qual).strip()
        if m := re.fullmatch(r"(.+?)\s*\[(\d+)\]", qual):
            element_size, element_align, _, _ = self._type_layout(m.group(1).strip())
            count = int(m.group(2))
            return element_size * count, element_align, count, element_size
        if qual.endswith("*"):
            return 8, 8, None, None
        primitives = {
            "char": (1, 1), "signed char": (1, 1), "unsigned char": (1, 1),
            "short": (2, 2), "unsigned short": (2, 2),
            "int": (4, 4), "unsigned int": (4, 4),
            "long": (8, 8), "unsigned long": (8, 8),
            "long long": (8, 8), "unsigned long long": (8, 8),
        }
        if qual in primitives:
            size, alignment = primitives[qual]
            return size, alignment, None, None
        if qual.startswith("struct ") and qual.removeprefix("struct ") in self.records:
            record = self.records[qual.removeprefix("struct ")]
            return record["size"], record["alignment"], None, None
        raise ValueError(f"unsupported source type: {qual}")

    def _record(self, node: dict[str, Any]) -> dict[str, Any]:
        fields = []
        offset = 0
        max_alignment = 1
        for field in node.get("inner", []):
            if field.get("kind") != "FieldDecl":
                continue
            field_type = self._canonical_type(field["type"]["qualType"])
            size, alignment, count, element_size = self._type_layout(field_type)
            offset = (offset + alignment - 1) // alignment * alignment
            fields.append({"name": field.get("name"), "type": field_type,
                           "offset": offset, "size": size, "count": count,
                           "element_size": element_size, "line": self.line(field)})
            offset += size
            max_alignment = max(max_alignment, alignment)
        total = (offset + max_alignment - 1) // max_alignment * max_alignment
        return {"name": node.get("name"), "size": total, "alignment": max_alignment,
                "fields": fields, "line": self.line(node)}

    def expression(self, node: dict[str, Any]) -> dict[str, Any]:
        node = _unwrap(node)
        kind = node.get("kind")
        if kind in {"IntegerLiteral", "CharacterLiteral"}:
            raw_value = node["value"]
            return {"kind": "integer",
                    "value": int(raw_value, 0) if isinstance(raw_value, str)
                    else int(raw_value)}
        if kind == "StringLiteral":
            return {"kind": "text", "value": node.get("value", "")}
        if kind == "DeclRefExpr":
            name = node.get("referencedDecl", {}).get("name")
            if not name:
                raise ValueError("unnamed reference")
            return {"kind": "name", "name": name}
        if kind == "UnaryExprOrTypeTraitExpr" and node.get("name") == "sizeof":
            return {"kind": "size_of", "type": self._canonical_type(
                node.get("argType", {}).get("qualType", ""))}
        if kind == "UnaryOperator":
            opcode = node.get("opcode")
            if opcode in {"++", "--"}:
                target = self.expression(node["inner"][0])
                return {"kind": "assignment", "target": target,
                        "value": {"kind": "binary",
                                  "op": "+" if opcode == "++" else "-",
                                  "left": deepcopy(target),
                                  "right": {"kind": "integer", "value": 1}}}
            if opcode not in {"!", "-", "+", "&", "*"}:
                raise ValueError(f"unsupported unary operator: {opcode}")
            return {"kind": "unary", "op": opcode,
                    "value": self.expression(node["inner"][0])}
        if kind == "BinaryOperator":
            opcode = node.get("opcode")
            if opcode == "=":
                return {"kind": "assignment",
                        "target": self.expression(node["inner"][0]),
                        "value": self.expression(node["inner"][1])}
            if opcode not in set(DISPLAY_BINARY) | {"&"}:
                raise ValueError(f"unsupported binary operator: {opcode}")
            return {"kind": "binary", "op": opcode,
                    "left": self.expression(node["inner"][0]),
                    "right": self.expression(node["inner"][1])}
        if kind == "CallExpr":
            name, arguments = _call_parts(node)
            if not name:
                raise ValueError("indirect calls are unsupported")
            if name not in self.functions:
                self.external_calls.add(name)
            return {"kind": "call", "name": name,
                    "arguments": [self.expression(x) for x in arguments]}
        if kind == "MemberExpr":
            return {"kind": "field", "base": self.expression(node["inner"][0]),
                    "name": node.get("name"), "arrow": bool(node.get("isArrow"))}
        if kind == "ArraySubscriptExpr":
            return {"kind": "slot", "row": self.expression(node["inner"][0]),
                    "position": self.expression(node["inner"][1])}
        raise ValueError(f"unsupported AST expression: {kind}")

    def _record_statement(self, node: dict[str, Any], function: str,
                          normalized: dict[str, Any]) -> dict[str, Any]:
        self._statement_id += 1
        statement_id = f"S{self._statement_id:03d}"
        public_id = f"Move-{self._statement_id:02d}"
        normalized["id"] = statement_id
        normalized["public_id"] = public_id
        normalized["line"] = self.line(node)
        normalized["ast_kind"] = node.get("kind")
        self.node_counts[node.get("kind", "UNKNOWN")] = self.node_counts.get(
            node.get("kind", "UNKNOWN"), 0) + 1
        self.ledger.append({"id": statement_id, "public_id": public_id, "function": function,
                            "line": self.line(node), "ast_kind": node.get("kind")})
        return normalized

    def statement(self, node: dict[str, Any], function: str) -> list[dict[str, Any]]:
        kind = node.get("kind")
        if kind == "CompoundStmt":
            result: list[dict[str, Any]] = []
            for child in node.get("inner", []):
                result.extend(self.statement(child, function))
            return result
        if kind == "DeclStmt":
            result = []
            for decl in node.get("inner", []):
                if decl.get("kind") != "VarDecl":
                    raise ValueError(f"unsupported declaration child: {decl.get('kind')}")
                item = {"kind": "declare", "name": decl.get("name"),
                        "type": self._canonical_type(
                            decl.get("type", {}).get("qualType", "")),
                        "initial": self.expression(decl["inner"][-1]) if decl.get("inner") else None}
                result.append(self._record_statement(decl, function, item))
            return result
        if kind == "IfStmt":
            children = node.get("inner", [])
            if len(children) not in {2, 3}:
                raise ValueError("unsupported if statement shape")
            item = {"kind": "if", "condition": self.expression(children[0]),
                    "then": [], "else": []}
            item = self._record_statement(node, function, item)
            item["then"] = self.statement(children[1], function)
            item["else"] = self.statement(children[2], function) if len(children) == 3 else []
            return [item]
        if kind == "WhileStmt":
            children = node.get("inner", [])
            if len(children) != 2:
                raise ValueError("unsupported while statement shape")
            item = {"kind": "while", "condition": self.expression(children[0]),
                    "body": []}
            item = self._record_statement(node, function, item)
            item["body"] = self.statement(children[1], function)
            return [item]
        if kind == "ForStmt":
            children = node.get("inner", [])
            if len(children) != 5 or not children[0].get("kind"):
                raise ValueError("supported for loop needs an initializer")
            if children[1].get("kind"):
                raise ValueError("for-loop condition variables are unsupported")
            if not all(children[index].get("kind") for index in (2, 3, 4)):
                raise ValueError("supported for loop needs condition, step, and body")
            item = {"kind": "for", "init": [],
                    "condition": self.expression(children[2]),
                    "step": self.expression(children[3]), "body": []}
            item = self._record_statement(node, function, item)
            item["init"] = self.statement(children[0], function)
            item["body"] = self.statement(children[4], function)
            return [item]
        if kind == "ReturnStmt":
            item = {"kind": "return",
                    "value": self.expression(node["inner"][0]) if node.get("inner") else None}
            return [self._record_statement(node, function, item)]
        if kind in {"BinaryOperator", "CallExpr", "UnaryOperator"}:
            item = {"kind": "action", "expression": self.expression(node)}
            return [self._record_statement(node, function, item)]
        raise ValueError(f"unsupported source statement: {kind}")

    def normalize(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        functions = []
        for name, function in self.functions.items():
            body = self._body(function)
            assert body is not None
            functions.append({
                "name": name,
                "parameters": [{"name": x.get("name"),
                                "type": self._canonical_type(
                                    x.get("type", {}).get("qualType", ""))}
                               for x in self._params(function)],
                "return_type": self._canonical_type(
                    function.get("type", {}).get("qualType", "")).split(" (")[0],
                "body": self.statement(body, name),
                "line": self.line(function),
            })
        model = {
            "format": "AST-PROGRAM-GAME-V2",
            "source_sha256": self.source_sha256,
            "source_kind": "complete supported Clang source AST; no property-directed slice",
            "records": self.records,
            "typedefs": dict(sorted(self.typedefs.items())),
            "functions": functions,
            "external_calls": sorted(self.external_calls),
            "coverage": {"statements": len(self.ledger),
                         "statement_kinds": dict(sorted(self.node_counts.items())),
                         "source_functions": len(functions),
                         "source_records": len(self.records),
                         "unsupported_nodes": []},
            "analysis": {"paths_searched": 0, "slices_computed": 0,
                         "suspicious_accesses_selected": 0,
                         "safety_predicates_generated": 0,
                         "witnesses_generated": 0},
            "scope": {"whole_program_equivalence_proved": False,
                      "native_binary_input": False,
                      "note": "all supported source statements are translated; libc and compiler lowering remain external"},
        }
        return model, self.ledger


def normalize_program(ast: dict[str, Any], source: str,
                      source_sha256: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return CompleteASTNormalizer(ast, source, source_sha256).normalize()


def _function_labels(model: dict[str, Any]) -> dict[str, str]:
    labels = {}
    number = 1
    for function in model["functions"]:
        if function["name"] == "main":
            labels[function["name"]] = "FESTIVAL JOURNEY"
        else:
            labels[function["name"]] = ({1: "GATE SCROLL", 2: "COMPASS SCROLL"}
                                               .get(number, f"RULE SCROLL {number}"))
            number += 1
    return labels


def _record_labels(model: dict[str, Any]) -> dict[str, str]:
    return {name: ("GARDEN PAVILION PLAN" if index == 1 else f"PAVILION PLAN {index}")
            for index, name in enumerate(model["records"], 1)}


def _strip_record_pointer(qual: str | None) -> str | None:
    if not qual:
        return None
    match = re.fullmatch(r"struct\s+(\w+)\s*\*", qual.strip())
    return match.group(1) if match else None


def _fixed_array_type(qual: str | None) -> tuple[str, int] | None:
    if not qual:
        return None
    cleaned = re.sub(r"\b(?:const|volatile|restrict)\b", "", qual).strip()
    match = re.fullmatch(r"(.+?)\s*\[(\d+)\]", cleaned)
    return (match.group(1).strip(), int(match.group(2))) if match else None


def _raw_pointer_type(qual: str | None) -> str | None:
    if not qual or _strip_record_pointer(qual):
        return None
    cleaned = re.sub(r"\b(?:const|volatile|restrict)\b", "", qual).strip()
    match = re.fullmatch(r"(.+?)\s*\*", cleaned)
    return match.group(1).strip() if match else None


def _source_string(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    return value


def _walk_statements(statements: list[dict[str, Any]]):
    for statement in statements:
        yield statement
        if statement.get("kind") == "if":
            yield from _walk_statements(statement.get("then", []))
            yield from _walk_statements(statement.get("else", []))
        elif statement.get("kind") == "while":
            yield from _walk_statements(statement.get("body", []))
        elif statement.get("kind") == "for":
            yield from _walk_statements(statement.get("init", []))
            yield from _walk_statements(statement.get("body", []))


def _walk_nodes(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_nodes(child)


def _scanf_spec(call: dict[str, Any]) -> tuple[str, int | None] | None:
    if call.get("kind") != "call" or call.get("name") != "scanf":
        return None
    arguments = call.get("arguments", [])
    if not arguments or arguments[0].get("kind") != "text":
        return None
    match = re.fullmatch(
        r"\s*%(\d*)([ds])\s*", _source_string(arguments[0]["value"]))
    if match is None:
        return None
    width_text, conversion = match.groups()
    width = int(width_text) if width_text else None
    return None if width is not None and width <= 0 else (conversion, width)


def _pointer_names(function: dict[str, Any]) -> set[str]:
    names = {
        parameter["name"] for parameter in function["parameters"]
        if (_strip_record_pointer(parameter.get("type"))
            or _raw_pointer_type(parameter.get("type")))
    }
    names.update(
        statement["name"] for statement in _walk_statements(function["body"])
        if statement.get("kind") == "declare"
        and (_strip_record_pointer(statement.get("type"))
             or _raw_pointer_type(statement.get("type")))
    )
    return names


def _uses_pointer_aliasing(model: dict[str, Any]) -> bool:
    """Whether the public board needs an explicit shared-object rule."""
    for function in model["functions"]:
        names = _pointer_names(function)
        if any((_strip_record_pointer(parameter.get("type"))
                or _raw_pointer_type(parameter.get("type")))
               for parameter in function["parameters"]):
            return True
        for statement in _walk_statements(function["body"]):
            if statement.get("kind") == "declare":
                initial = statement.get("initial") or {}
                if ((_strip_record_pointer(statement.get("type"))
                     or _raw_pointer_type(statement.get("type")))
                        and initial.get("kind") == "name"
                        and initial.get("name") in names):
                    return True
            if statement.get("kind") == "action":
                expression = statement.get("expression") or {}
                target = expression.get("target") or {}
                value = expression.get("value") or {}
                if (expression.get("kind") == "assignment"
                        and target.get("kind") == "name"
                        and value.get("kind") == "name"
                        and target.get("name") in names
                        and value.get("name") in names):
                    return True
    return False


class GameRenderer:
    def __init__(self, model: dict[str, Any], presentation: str = "standard"):
        if presentation not in {"standard", "opaque"}:
            raise ValueError(f"unknown presentation profile: {presentation}")
        self.model = model
        self.presentation = presentation
        self.opaque = presentation == "opaque"
        self.input_spec = next((
            spec for node in _walk_nodes(model["functions"])
            if (spec := _scanf_spec(node)) is not None
        ), ("d", None))
        self.explicit_aliasing = model.get("format") == "PUZZLE-DSL-1"
        self.function_labels = _function_labels(model)
        self.record_labels = _record_labels(model)
        self.opaque_names = self._opaque_name_map() if self.opaque else {}
        self.opaque_fields = self._opaque_field_map() if self.opaque else {}
        self.raw_buffer_names = {
            statement["name"]
            for function in model["functions"]
            for statement in _walk_statements(function["body"])
            if statement.get("kind") == "declare"
            and _raw_pointer_type(statement.get("type"))
            and (statement.get("initial") or {}).get("kind") == "call"
            and statement["initial"].get("name") == "malloc"
        }

    def _opaque_name_map(self) -> dict[str, str]:
        variables: list[str] = []
        for function in self.model["functions"]:
            for parameter in function["parameters"]:
                if parameter["name"] not in variables:
                    variables.append(parameter["name"])
            for statement in _walk_statements(function["body"]):
                if (statement.get("kind") == "declare"
                        and statement["name"] not in variables):
                    variables.append(statement["name"])
        inputs: set[str] = set()
        for node in _walk_nodes(self.model["functions"]):
            if node.get("kind") != "call" or node.get("name") != "scanf":
                continue
            arguments = node.get("arguments", [])
            if arguments:
                destination = arguments[-1]
                if (destination.get("kind") == "unary"
                        and destination.get("op") == "&"
                        and destination.get("value", {}).get("kind") == "name"):
                    inputs.add(destination["value"]["name"])
        palette = [
            "AMBER", "BIRCH", "CORAL", "DUSK", "EMBER", "FERN",
            "GOLD", "HAZEL", "IVORY", "JADE", "KITE", "LILAC",
            "MOSS", "NACRE", "OCHRE", "PEARL", "QUARTZ", "REED",
        ]
        result: dict[str, str] = {}
        cursor = 0
        for variable in variables:
            if variable in inputs:
                result[variable] = "WORD" if self.input_spec[0] == "s" else "EMERALDS"
            else:
                result[variable] = (palette[cursor] if cursor < len(palette)
                                    else f"CARD-{cursor + 1}")
                cursor += 1
        return result

    def _opaque_field_map(self) -> dict[str, str]:
        scalar_names = [
            "bronze dais", "silver dais", "sun dial", "moon dial",
            "amber plinth", "ivory plinth",
        ]
        array_names = [
            "moon flower bed", "sun flower bed", "mist flower bed",
            "dawn flower bed", "twilight flower bed",
        ]
        result: dict[str, str] = {}
        scalar_index = 0
        array_index = 0
        for record in self.model["records"].values():
            for item in record["fields"]:
                if item["name"] in result:
                    continue
                if item.get("count") is not None:
                    label = (array_names[array_index] if array_index < len(array_names)
                             else f"flower bed {array_index + 1}")
                    array_index += 1
                else:
                    label = (scalar_names[scalar_index] if scalar_index < len(scalar_names)
                             else f"stone dais {scalar_index + 1}")
                    scalar_index += 1
                result[item["name"]] = label
        return result

    def name(self, value: str) -> str:
        if self.opaque:
            return self.opaque_names.get(value, value.upper())
        aliases = {"x": "EMERALDS", "y": "STEPS", "n": "DESTINATION", "p": "PAVILION"}
        return aliases.get(value, value.upper())

    def field_name(self, value: str) -> str:
        if self.opaque:
            return self.opaque_fields.get(value, "garden feature")
        if value.startswith("tiles_"):
            return value.removeprefix("tiles_").replace("_", " ") + " flower bed"
        return {"flag": "crest pedestal", "tiles": "flower bed"}.get(value, value.replace("_", " "))

    def expression(self, expr: dict[str, Any], parent: int = 0) -> str:
        kind = expr["kind"]
        if kind == "integer": return str(expr["value"])
        if kind == "text": return "the number-entry card"
        if kind == "name": return self.name(expr["name"])
        if kind == "size_of":
            record = (expr.get("type") or "").removeprefix("struct ")
            return f"the ground required by {self.record_labels.get(record, record)}"
        if kind == "unary":
            raw_value = expr["value"]
            if (expr["op"] == "*" and raw_value.get("kind") == "binary"
                    and raw_value.get("op") in {"+", "-"}):
                direction = "advancing" if raw_value["op"] == "+" else "retreating"
                return (f"the plot reached from the waypoint on "
                        f"{self.expression(raw_value['left'])} after {direction} "
                        f"{self.expression(raw_value['right'])} plots")
            value = self.expression(raw_value, 90)
            return {"!": f"NOT {value}", "-": f"−{value}", "+": value,
                    "&": f"the place holding {value}", "*": f"the item at {value}"}[expr["op"]]
        if kind == "binary":
            op = expr["op"]
            left, right = expr["left"], expr["right"]
            if (op == "==" and right == {"kind": "integer", "value": 0}
                    and left.get("kind") == "binary" and left.get("op") == "&"
                    and left["right"].get("kind") == "integer"):
                group_size = left["right"]["value"] + 1
                if group_size > 0 and group_size & (group_size - 1) == 0:
                    return (f"whether {self.expression(left['left'])} emeralds form complete "
                            f"groups of {group_size} with none left over")
            # Low-bit masks become ordinary game actions, not function notation.
            if op == "&" and right.get("kind") == "integer":
                modulus = right["value"] + 1
                if modulus > 0 and modulus & (modulus - 1) == 0:
                    return (f"the landing space after {self.expression(left)} steps "
                            f"on a {modulus}-space circular trail")
            precedence = 20 if op in {"&&", "||"} else 40 if op in {"==", "!=", "<", "<=", ">", ">="} else 60
            text = f"{self.expression(left, precedence)} {DISPLAY_BINARY.get(op, op)} {self.expression(right, precedence)}"
            return f"({text})" if precedence < parent else text
        if kind == "field":
            if self.opaque and expr["base"].get("kind") == "name":
                return (f"the {self.field_name(expr['name'])} at the pavilion marked "
                        f"by the {self.expression(expr['base'])} card")
            return f"{self.expression(expr['base'])}'s {self.field_name(expr['name'])}"
        if kind == "slot":
            return f"plot {self.expression(expr['position'])} in {self.expression(expr['row'])}"
        if kind == "call":
            arguments = ", ".join(self.expression(x) for x in expr["arguments"])
            if expr["name"] in self.function_labels:
                return f"the answer from {self.function_labels[expr['name']]} using {arguments}"
            if expr["name"] == "scanf":
                destination = None
                if expr["arguments"]:
                    last = expr["arguments"][-1]
                    if last.get("kind") == "unary" and last.get("op") == "&":
                        destination = self.expression(last["value"])
                    elif last.get("kind") == "name":
                        destination = self.expression(last)
                spec = _scanf_spec(expr) or ("d", None)
                if spec[0] == "s":
                    limit = (f" of at most {spec[1]} symbols" if spec[1] is not None
                             else "")
                    suffix = (f" and placing its symbols followed by an end marker into {destination}"
                              if destination else "")
                    return "the Oracle's attempt to receive one festival word" + limit + suffix
                suffix = f" and writing it on the {destination} card" if destination else ""
                return "the Oracle's attempt to receive one whole emerald number" + suffix
            if expr["name"] == "malloc":
                return f"a newly raised garden pavilion using {arguments}"
            if expr["name"] == "free":
                return f"pack away {arguments}"
            if expr["name"] == "memset" and len(expr["arguments"]) == 3:
                destination, value, count = expr["arguments"]
                return (f"fill the first {self.expression(count)} plots of "
                        f"{self.expression(destination)} with marker {self.expression(value)}")
            if expr["name"] == "memcpy" and len(expr["arguments"]) == 3:
                destination, source, count = expr["arguments"]
                return (f"copy the first {self.expression(count)} plots from "
                        f"{self.expression(source)} into {self.expression(destination)}")
            if expr["name"] == "strcpy" and len(expr["arguments"]) == 2:
                destination, source = expr["arguments"]
                return (f"copy every symbol from {self.expression(source)} through its end marker "
                        f"into {self.expression(destination)}, starting at plot 0")
            if expr["name"] == "write" and len(expr["arguments"]) == 3:
                descriptor, source, count = expr["arguments"]
                return (f"ask channel {self.expression(descriptor)} to observe "
                        f"{self.expression(count)} consecutive tiles beginning at "
                        f"{self.expression(source)}, returning that tile count when the channel "
                        "is nonnegative and −1 otherwise")
            if expr["name"] == "strlen" and len(expr["arguments"]) == 1:
                return (f"count consecutive symbols beginning at {self.expression(expr['arguments'][0])} "
                        "before the first end marker, observing every visited symbol")
            if expr["name"] == "getpid" and not expr["arguments"]:
                return "the stable festival identity value 1"
            return f"the answer from a world ritual using {arguments}"
        if kind == "assignment":
            return f"put {self.expression(expr['value'])} into {self.expression(expr['target'])}"
        raise ValueError(f"unknown normalized expression: {kind}")

    def statement(self, stmt: dict[str, Any], indent: int = 0,
                  pointer_names: set[str] | None = None) -> list[str]:
        pointer_names = pointer_names or set()
        prefix = "  " * indent
        label = f"{stmt.get('public_id', 'Move-' + stmt['id'][1:])} "
        kind = stmt["kind"]
        if kind == "declare":
            record = _strip_record_pointer(stmt.get("type"))
            fixed_array = _fixed_array_type(stmt.get("type"))
            raw_pointer = _raw_pointer_type(stmt.get("type"))
            if stmt.get("initial") is None:
                if fixed_array:
                    text = (f"Lay out a flower bed named {self.name(stmt['name'])} with "
                            f"{fixed_array[1]} plots numbered 0 through {fixed_array[1] - 1}.")
                else:
                    text = f"Set out a blank card named {self.name(stmt['name'])}."
            elif record and stmt["initial"].get("kind") == "call" and stmt["initial"].get("name") == "malloc":
                if self.opaque:
                    text = (f"Raise one pavilion according to {self.record_labels.get(record, record)}; "
                            f"give it a fresh crest and place that crest on the {self.name(stmt['name'])} card.")
                else:
                    text = (f"Raise {self.name(stmt['name'])} according to {self.record_labels.get(record, record)}; "
                            "if it is raised, its name card now refers to that pavilion.")
            elif (raw_pointer and stmt["initial"].get("kind") == "call"
                  and stmt["initial"].get("name") == "malloc"):
                extent = self.expression(stmt["initial"]["arguments"][0])
                if self.opaque:
                    text = (f"Lay out a new flower bed using {extent} plots, give it a fresh crest, "
                            f"and place that crest on the {self.name(stmt['name'])} card.")
                else:
                    text = (f"Lay out {self.name(stmt['name'])} as a new flower bed using "
                            f"{extent} plots.")
            elif (self.explicit_aliasing and record
                  and stmt["initial"].get("kind") == "name"
                  and stmt["initial"].get("name") in pointer_names):
                if self.opaque:
                    text = (f"Copy the crest on the {self.expression(stmt['initial'])} card "
                            f"onto the {self.name(stmt['name'])} card; raise no new pavilion.")
                else:
                    text = (f"Make {self.name(stmt['name'])} refer to the same pavilion as "
                            f"{self.expression(stmt['initial'])}; do not raise a new pavilion.")
            else:
                text = f"Write {self.expression(stmt['initial'])} on the {self.name(stmt['name'])} card."
            return [prefix + label + text]
        if kind == "return":
            text = "Close this scroll."
            if stmt.get("value") is not None:
                text = f"Close this scroll and announce {self.expression(stmt['value'])}."
            return [prefix + label + text]
        if kind == "action":
            expr = stmt["expression"]
            if expr.get("kind") == "call" and expr.get("name") == "free":
                if (self.opaque and expr["arguments"][0].get("kind") == "name"
                        and expr["arguments"][0].get("name") in self.raw_buffer_names):
                    text = ("Roll up the flower bed bearing the crest shown on the "
                            f"{self.expression(expr['arguments'][0])} card.")
                elif self.opaque and expr["arguments"][0].get("kind") == "name":
                    text = ("Pack away the pavilion bearing the crest shown on the "
                            f"{self.expression(expr['arguments'][0])} card.")
                else:
                    text = f"Pack away {self.expression(expr['arguments'][0])}."
            elif expr.get("kind") == "assignment":
                target = expr["target"]
                value = expr["value"]
                if (self.explicit_aliasing
                        and target.get("kind") == "name" and value.get("kind") == "name"
                        and target.get("name") in pointer_names
                        and value.get("name") in pointer_names):
                    if self.opaque:
                        text = (f"Copy the crest on the {self.expression(value)} card "
                                f"onto the {self.expression(target)} card; raise no new pavilion.")
                    else:
                        text = (f"Make {self.expression(target)} refer to the same pavilion as "
                                f"{self.expression(value)}; do not raise a new pavilion.")
                elif target.get("kind") == "slot" and value == {"kind": "integer", "value": 42}:
                    text = f"Plant one golden flower in {self.expression(target)}."
                elif (target.get("kind") == "field" and target.get("name") == "flag"
                      and value == {"kind": "integer", "value": 1}):
                    text = f"Place one crest stone on {self.expression(target)}."
                else:
                    sentence = self.expression(expr)
                    text = sentence[:1].upper() + sentence[1:] + "."
            else:
                sentence = self.expression(expr)
                if expr.get("kind") == "call" and expr.get("name") in {"memset", "memcpy", "strcpy"}:
                    text = sentence[:1].upper() + sentence[1:] + "."
                else:
                    text = f"Perform {sentence}."
            return [prefix + label + text]
        if kind == "if":
            condition = stmt["condition"]
            if (condition.get("kind") == "binary" and condition.get("op") == "!="
                    and condition.get("left", {}).get("kind") == "call"
                    and condition["left"].get("name") == "scanf"):
                spec = _scanf_spec(condition["left"]) or ("d", None)
                if spec[0] == "s":
                    limit = (f" of at most {spec[1]} symbols" if spec[1] is not None
                             else "")
                    opening = (f"Ask the Oracle for the player's festival word{limit}. "
                               "If no word is received, take this path:")
                else:
                    opening = ("Ask the Oracle for the player's emerald number. "
                               "If no number is received, take this path:")
            elif (self.opaque and condition.get("kind") == "unary"
                  and condition.get("op") == "!"
                  and condition.get("value", {}).get("kind") == "name"
                  and condition["value"].get("name") in pointer_names):
                opening = (f"If the {self.expression(condition['value'])} card carries no crest, "
                           "take this path:")
            elif (condition.get("kind") == "unary" and condition.get("op") == "!"
                  and condition.get("value") == {"kind": "name", "name": "p"}):
                opening = "If the PAVILION is not standing, take this path:"
            else:
                opening = f"When {self.expression(condition)}, take this path:"
            lines = [prefix + label + opening]
            for child in stmt["then"]:
                lines.extend(self.statement(child, indent + 1, pointer_names))
            if stmt["else"]:
                lines.append(prefix + "  Otherwise:")
                for child in stmt["else"]:
                    lines.extend(self.statement(child, indent + 1, pointer_names))
            lines.append(prefix + "  If the scroll is still open, continue with the next move.")
            return lines
        if kind == "while":
            lines = [prefix + label +
                     f"While {self.expression(stmt['condition'])}, repeat these moves:"]
            for child in stmt["body"]:
                lines.extend(self.statement(child, indent + 1, pointer_names))
            lines.append(prefix + "  Then test the repeat condition again.")
            return lines
        if kind == "for":
            lines = [prefix + label + "Prepare this repeating route:"]
            for child in stmt["init"]:
                lines.extend(self.statement(child, indent + 1, pointer_names))
            lines.append(prefix + "  " +
                         f"While {self.expression(stmt['condition'])}, repeat:")
            for child in stmt["body"]:
                lines.extend(self.statement(child, indent + 2, pointer_names))
            step = self.expression(stmt["step"])
            lines.append(prefix + "    " +
                         f"After each round, {step[:1].lower() + step[1:]}, then test again.")
            return lines
        raise ValueError(f"unknown normalized statement: {kind}")

    def blueprint_card(self, name: str, record: dict[str, Any]) -> list[str]:
        lines = [f"{self.record_labels[name]} — {record['size']} paving stones in all"]
        for field in record["fields"]:
            if field["count"] is not None:
                lines.append(f"  • {self.field_name(field['name'])}: {field['count']} plots numbered 0 through {field['count'] - 1}; begins after {field['offset']} paving stones.")
            else:
                lines.append(f"  • {self.field_name(field['name'])}: covers {field['size']} paving stones; begins after {field['offset']} stones.")
        return lines

    def function_card(self, function: dict[str, Any]) -> list[str]:
        parameters = ", ".join(self.name(x["name"]) for x in function["parameters"]) or "none"
        lines = [f"{self.function_labels[function['name']]} — cards brought in: {parameters}"]
        pointer_names = _pointer_names(function)
        for statement in function["body"]:
            lines.extend(self.statement(statement, pointer_names=pointer_names))
        return lines


def render(model: dict[str, Any], *, shuffle_seed: int | None = None,
           quest_mode: str = "first", presentation: str = "standard") -> tuple[str, dict[str, Any]]:
    if quest_mode not in {"first", "all"}:
        raise ValueError(f"unknown quest mode: {quest_mode}")
    renderer = GameRenderer(model, presentation=presentation)
    cards: list[list[str]] = []
    for name, record in model["records"].items():
        cards.append(renderer.blueprint_card(name, record))
    for function in model["functions"]:
        cards.append(renderer.function_card(function))
    if shuffle_seed is not None:
        random.Random(shuffle_seed).shuffle(cards)
    if renderer.input_spec[0] == "s":
        quest_subject = "Choose a nonempty festival word using ASCII symbols and no whitespace."
        answer_subject = "festival word"
    else:
        quest_subject = "Choose the number of emeralds carried by the player."
        answer_subject = "emerald count"
    quest = (
        [
            "QUEST",
            f"  {quest_subject} Decide whether the festival can reach a broken move.",
            f"  If it can, report the {answer_subject}, the first broken Move number, and the festival rule it breaks.",
        ]
        if quest_mode == "first" else
        [
            "QUEST — COMPLETE BROKEN-MOVE CATALOGUE",
            "  Find every distinct Move that can be the first broken move for at least one emerald count.",
            f"  For each distinct broken Move, report one {answer_subject} that reaches it first, the Move number,",
            "  the festival rule it breaks, and the calculation. Do not list the same Move twice.",
            "  A catalogue is complete only when no other Move can be the first broken move.",
        ]
    )
    alias_rules = []
    if model.get("format") == "PUZZLE-DSL-1" and _uses_pointer_aliasing(model):
        alias_rules = ([
            "  • Each raised pavilion receives a unique crest. A card bearing a crest acts on the pavilion that bears it.",
            "  • Copying a crest onto another card changes only the receiving card; the number of pavilions does not change.",
        ] if presentation == "opaque" else [
            "  • More than one name card may refer to the same pavilion. Copying or passing a pavilion name makes the new card refer to that same pavilion; it does not raise a new one.",
            "  • Changes made through any name for a shared pavilion are visible through every other name. Packing it away through one name packs it away for them all.",
        ])
    loop_rules = ([
        "  • A repeat move tests its condition before every round, performs its indented moves in order while true, and stops when false.",
    ] if any(statement.get("kind") in {"while", "for"}
             for function in model["functions"]
             for statement in _walk_statements(function["body"])) else [])
    word_rules = ([
        "  • A festival word uses one plot per symbol followed by one end marker; the end marker also needs a valid plot.",
        "  • Copying a whole word moves every symbol and its end marker in order, beginning at plot 0.",
    ] if renderer.input_spec[0] == "s" else [])
    has_pavilions = bool(model["records"])
    has_raw_buffers = any(
        statement.get("kind") == "declare"
        and _raw_pointer_type(statement.get("type"))
        and (statement.get("initial") or {}).get("kind") == "call"
        and statement["initial"].get("name") == "malloc"
        for function in model["functions"]
        for statement in _walk_statements(function["body"])
    )
    if presentation == "standard":
        lifetime_rules = [
            ("  • A pavilion must be standing whenever its pedestal or flower bed is used, and it cannot be used after being packed away."
             if quest_mode == "all" else
             "  • The pavilion must be standing whenever its pedestal or flower bed is used, and it cannot be used after being packed away."),
        ]
        availability_rule = [
            "  • The Oracle answers, the pavilion can be raised, and a standing pavilion can be packed away unless a move says otherwise.",
        ]
    else:
        lifetime_rules = []
        if has_pavilions:
            lifetime_rules.append(
                "  • The pavilion must be standing whenever its pedestal or flower bed is used, and it cannot be used after being packed away.")
        if has_raw_buffers:
            lifetime_rules.append(
                "  • A crested flower bed must remain laid out whenever it is used, and it cannot be used after being rolled up.")
        availability_rule = ([
            "  • The Oracle answers, requested garden features can be prepared, and a prepared feature can be removed unless a move says otherwise.",
        ] if has_pavilions or has_raw_buffers else [
            "  • The Oracle answers unless a move says otherwise.",
        ])
    lines = [
        "THE SKY-GARDEN FESTIVAL",
        "",
        "WORLD RULES",
        "  • Begin with FESTIVAL JOURNEY and follow its moves in order.",
        "  • Take a marked path only when its condition is true. Closing a scroll immediately sends its announced answer back.",
        "  • A flower bed with N plots may be planted only in plots 0 through N−1.",
        *lifetime_rules,
        *alias_rules,
        *loop_rules,
        *word_rules,
        *availability_rule,
        "  • A move that cannot be completed under these festival rules is a broken move.",
        "",
        *quest,
        "",
    ]
    for card in cards:
        lines.extend(card)
        lines.append("")
    text = "\n".join(lines).rstrip() + "\n"
    manifest = {
        "format": model["format"],
        "source_sha256": model["source_sha256"],
        "public_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "cards": len(cards), "statements": model["coverage"]["statements"],
        "paths_searched": 0, "slices_computed": 0,
        "suspicious_accesses_selected": 0, "safety_predicates_generated": 0,
        "witnesses_generated": 0, "shuffle_seed": shuffle_seed,
        "presentation": presentation,
        "source_kind": model["source_kind"],
        "whole_program_equivalence_proved": False, "quest_mode": quest_mode,
    }
    return text, manifest


def generate(model: dict[str, Any], public_path: Path, ledger_path: Path,
             *, shuffle_seed: int | None = None,
             ledger: list[dict[str, Any]] | None = None,
             quest_mode: str = "first", presentation: str = "standard") -> dict[str, Any]:
    text, manifest = render(model, shuffle_seed=shuffle_seed, quest_mode=quest_mode,
                            presentation=presentation)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.write_text(text, encoding="utf-8", newline="\n")
    ledger_path.write_text(json.dumps(ledger or [], ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8", newline="\n")
    return manifest
