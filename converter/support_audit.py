#!/usr/bin/env python3
"""Collect all known support gaps in a Clang JSON AST without fail-fast exit."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import re
from typing import Any

import ast_program_game
import puzzle_core
import puzzle_dsl


FORMAT = "SUPPORT-AUDIT-1"
WRAPPERS = ast_program_game.WRAPPERS
SUPPORTED_UNARY = {"++", "--", "!", "-", "+", "&", "*"}
SUPPORTED_BINARY = set(ast_program_game.DISPLAY_BINARY) | {"&", "="}
SUPPORTED_ACTION_EXPRESSIONS = {"BinaryOperator", "CallExpr", "UnaryOperator"}
SUPPORTED_EXTERNALS = set(puzzle_dsl.ALLOWED_EXTERNALS)
PRIMITIVES = {
    "char", "signed char", "unsigned char",
    "short", "short int", "signed short", "signed short int",
    "unsigned short", "unsigned short int",
    "int", "signed", "signed int", "unsigned", "unsigned int",
    "long", "long int", "signed long", "signed long int",
    "unsigned long", "unsigned long int",
    "long long", "long long int", "signed long long", "signed long long int",
    "unsigned long long", "unsigned long long int",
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


def _string_literal(node: dict[str, Any]) -> str | None:
    node = _unwrap(node)
    if node.get("kind") != "StringLiteral":
        return None
    value = node.get("value", "")
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    return value


class SupportAuditor:
    def __init__(self, ast: dict[str, Any], source: str, source_sha256: str,
                 inventory: dict[str, Any] | None = None):
        self.ast = ast
        self.source = source
        self.source_sha256 = source_sha256
        self.inventory = inventory or {}
        self.issues: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []
        self._seen: set[tuple[int, str, str]] = set()
        self.typedefs: dict[str, str] = {}
        for node in ast.get("inner", []):
            if node.get("kind") != "TypedefDecl" or not node.get("name"):
                continue
            location = node.get("loc", {})
            line = location.get("line")
            if (location.get("includedFrom") or not isinstance(line, int)
                    or not 1 <= line <= len(source.splitlines())):
                continue
            underlying = node.get("type", {}).get("qualType")
            if isinstance(underlying, str) and underlying != node["name"]:
                self.typedefs[node["name"]] = underlying
        self.records = {
            node.get("name", "")
            for node in ast.get("inner", [])
            if node.get("kind") == "RecordDecl" and node.get("completeDefinition")
            and node.get("name")
        }
        self.functions = {
            node.get("name", "")
            for node in ast.get("inner", [])
            if node.get("kind") == "FunctionDecl" and self._body(node) is not None
            and node.get("name")
        }

    @staticmethod
    def _body(function: dict[str, Any]) -> dict[str, Any] | None:
        return next((child for child in function.get("inner", [])
                     if child.get("kind") == "CompoundStmt"), None)

    def line(self, node: dict[str, Any]) -> int | None:
        for where in (node.get("loc", {}), node.get("range", {}).get("begin", {})):
            if isinstance(where.get("line"), int):
                return where["line"]
            if isinstance(where.get("offset"), int):
                return self.source.count("\n", 0, where["offset"]) + 1
        return None

    def source_owned(self, node: dict[str, Any]) -> bool:
        loc = node.get("loc", {})
        if loc.get("includedFrom"):
            return False
        line = self.line(node)
        return isinstance(line, int) and 1 <= line <= len(self.source.splitlines())

    def add(self, category: str, node: dict[str, Any], function: str | None,
            message: str, *, kind: str | None = None,
            detail: dict[str, Any] | None = None) -> None:
        issue_kind = kind or node.get("kind", "UNKNOWN")
        key = (id(node), category, message)
        if key in self._seen:
            return
        self._seen.add(key)
        item = {
            "category": category,
            "kind": issue_kind,
            "function": function,
            "line": self.line(node),
            "message": message,
        }
        if detail:
            item["detail"] = detail
        self.issues.append(item)

    def warn(self, category: str, node: dict[str, Any], function: str | None,
             message: str) -> None:
        key = (id(node), "warning:" + category, message)
        if key in self._seen:
            return
        self._seen.add(key)
        self.warnings.append({
            "category": category,
            "kind": node.get("kind", "UNKNOWN"),
            "function": function,
            "line": self.line(node),
            "message": message,
        })

    @staticmethod
    def _strip_qualifiers(type_name: str) -> str:
        return re.sub(r"\b(?:const|volatile|restrict)\b", "", type_name).strip()

    def _canonical_type(self, type_name: str) -> str:
        result = type_name
        for _ in range(len(self.typedefs) + 1):
            changed = result
            for alias, underlying in sorted(
                    self.typedefs.items(), key=lambda item: len(item[0]), reverse=True):
                changed = re.sub(rf"\b{re.escape(alias)}\b", underlying, changed)
            if changed == result:
                return result
            result = changed
        return result

    def audit_type(self, type_info: dict[str, Any] | None, node: dict[str, Any],
                   function: str | None, context: str, *, allow_void: bool = False) -> None:
        qual = (type_info or {}).get("qualType")
        if not isinstance(qual, str) or not qual:
            self.add("unsupported_type", node, function,
                     f"{context} has no concrete source type", kind="missing type")
            return
        name = self._strip_qualifiers(self._canonical_type(qual))
        if allow_void and name == "void":
            return
        if "(*)" in name or re.search(r"\(\s*\*.*\)\s*\(", name):
            self.add("unsupported_type", node, function,
                     f"function-pointer type is not supported: {qual}", kind=qual)
            return
        if name.endswith("*"):
            return
        array = re.fullmatch(r"(.+?)\s*\[(\d+)\]", name)
        if array:
            element = array.group(1).strip()
            if re.search(r"\[\d+\]", element):
                self.add("unsupported_type", node, function,
                         f"multidimensional array is outside the declared subset: {qual}",
                         kind=qual)
                return
            self.audit_type({"qualType": element}, node, function,
                            context + " element")
            return
        if name in PRIMITIVES:
            return
        record = re.fullmatch(r"struct\s+(\w+)", name)
        if record and record.group(1) in self.records:
            return
        self.add("unsupported_type", node, function,
                 f"unsupported {context} type: {qual}", kind=qual,
                 detail={"desugared_type": (type_info or {}).get("desugaredQualType")})

    def audit(self) -> dict[str, Any]:
        for node in self.ast.get("inner", []):
            kind = node.get("kind")
            if kind == "RecordDecl" and node.get("completeDefinition") and self.source_owned(node):
                self.audit_record(node)
            elif kind == "FunctionDecl" and self._body(node) is not None and self.source_owned(node):
                self.audit_function(node)
            elif kind == "VarDecl" and self.source_owned(node):
                self.add("unsupported_global", node, None,
                         f"global variable is not lowered by the AST frontend: {node.get('name')}",
                         kind=node.get("name") or "global")
                self.audit_type(node.get("type"), node, None, "global")

        self.issues.sort(key=lambda item: (
            item["line"] is None, item["line"] or 0,
            item["function"] or "", item["category"], item["kind"], item["message"]))
        self.warnings.sort(key=lambda item: (
            item["line"] is None, item["line"] or 0,
            item["function"] or "", item["category"], item["message"]))
        for index, item in enumerate(self.issues, 1):
            item["id"] = f"Issue-{index:03d}"
        for index, item in enumerate(self.warnings, 1):
            item["id"] = f"Warning-{index:03d}"

        converter_accepts = False
        first_pipeline_error = None
        try:
            normalized, _ = ast_program_game.normalize_program(
                self.ast, self.source, self.source_sha256)
            dsl = puzzle_dsl.from_program_model(normalized)
            puzzle_core.lower_program(dsl)
            converter_accepts = True
        except Exception as error:  # the probe intentionally crosses all closed layers
            first_pipeline_error = {
                "exception": type(error).__name__,
                "message": str(error),
            }
            if not self.issues:
                self.add("pipeline_probe", self.ast, None,
                         f"static audit missed a conversion failure: {error}",
                         kind=type(error).__name__)
                self.issues[-1]["id"] = f"Issue-{len(self.issues):03d}"

        counts = Counter(item["category"] for item in self.issues)
        result = {
            "format": FORMAT,
            "source_sha256": self.source_sha256,
            "supported": not self.issues and converter_accepts,
            "converter_accepts": converter_accepts,
            "summary": {
                "issues": len(self.issues),
                "warnings": len(self.warnings),
                "categories": dict(sorted(counts.items())),
                "source_functions": len(self.inventory.get("functions", self.functions)),
                "source_globals": len(self.inventory.get("globals", [])),
            },
            "issues": self.issues,
            "warnings": self.warnings,
            "first_pipeline_error": first_pipeline_error,
            "inventory": self.inventory,
        }
        return result

    def audit_record(self, node: dict[str, Any]) -> None:
        name = node.get("name")
        if not name:
            self.add("unsupported_record", node, None,
                     "anonymous records are not supported")
        if node.get("tagUsed") == "union":
            self.add("unsupported_record", node, None,
                     "union layout is not supported", kind="union")
        if any(child.get("kind") == "PackedAttr" for child in node.get("inner", [])):
            self.add("unsupported_record", node, None,
                     "packed record layout is not supported", kind="packed record")
        for field in node.get("inner", []):
            if field.get("kind") != "FieldDecl":
                continue
            if field.get("isBitfield"):
                self.add("unsupported_record", field, None,
                         "bit-field layout is not supported", kind="bit-field")
            self.audit_type(field.get("type"), field, None,
                            f"field {name}.{field.get('name')}")

    def audit_function(self, node: dict[str, Any]) -> None:
        name = node.get("name") or "<anonymous>"
        function_type = self._canonical_type(
            node.get("type", {}).get("qualType", ""))
        return_type = function_type.split(" (")[0] if " (" in function_type else function_type
        self.audit_type({"qualType": return_type}, node, name, "return", allow_void=True)
        if node.get("variadic") or function_type.rstrip().endswith(", ...)"):
            self.add("unsupported_function_shape", node, name,
                     "variadic function definitions are not supported", kind="variadic")
        for child in node.get("inner", []):
            if child.get("kind") == "ParmVarDecl":
                self.audit_type(child.get("type"), child, name,
                                f"parameter {child.get('name')}")
        body = self._body(node)
        assert body is not None
        self.audit_statement(body, name)

    def audit_statement(self, node: dict[str, Any], function: str) -> None:
        kind = node.get("kind")
        children = node.get("inner", [])
        if kind == "CompoundStmt":
            for child in children:
                self.audit_statement(child, function)
            return
        if kind == "DeclStmt":
            for declaration in children:
                if declaration.get("kind") != "VarDecl":
                    self.add("unsupported_statement_shape", declaration, function,
                             f"declaration statement contains {declaration.get('kind')}")
                    self.audit_unknown_children(declaration, function)
                    continue
                self.audit_type(declaration.get("type"), declaration, function,
                                f"local {declaration.get('name')}")
                if declaration.get("inner"):
                    self.audit_expression(declaration["inner"][-1], function)
            return
        if kind == "IfStmt":
            if len(children) not in {2, 3}:
                self.add("unsupported_statement_shape", node, function,
                         f"if statement has {len(children)} children instead of 2 or 3")
                self.audit_unknown_children(node, function)
                return
            self.audit_expression(children[0], function)
            self.audit_statement(children[1], function)
            if len(children) == 3:
                self.audit_statement(children[2], function)
            return
        if kind == "WhileStmt":
            if len(children) != 2:
                self.add("unsupported_statement_shape", node, function,
                         f"while statement has {len(children)} children instead of 2")
                self.audit_unknown_children(node, function)
                return
            self.audit_expression(children[0], function)
            self.audit_statement(children[1], function)
            return
        if kind == "ForStmt":
            valid = (len(children) == 5 and bool(children[0].get("kind"))
                     and not children[1].get("kind")
                     and all(children[index].get("kind") for index in (2, 3, 4)))
            if not valid:
                self.add("unsupported_statement_shape", node, function,
                         "for loop needs initializer, condition, step, body, and no condition variable")
                self.audit_unknown_children(node, function)
                return
            self.audit_statement(children[0], function)
            self.audit_expression(children[2], function)
            self.audit_expression(children[3], function)
            self.audit_statement(children[4], function)
            return
        if kind == "ReturnStmt":
            for child in children:
                self.audit_expression(child, function)
            return
        if kind in SUPPORTED_ACTION_EXPRESSIONS:
            self.audit_expression(node, function)
            return
        self.add("unsupported_ast_node", node, function,
                 f"unsupported source statement: {kind}", kind=kind or "UNKNOWN")
        self.audit_unknown_children(node, function)

    def audit_expression(self, node: dict[str, Any], function: str) -> None:
        while node.get("kind") in WRAPPERS and len(node.get("inner", [])) == 1:
            if node.get("kind") == "CStyleCastExpr":
                self.warn("semantic_caveat", node, function,
                          "explicit cast is erased by the current source normalizer")
            node = node["inner"][0]
        kind = node.get("kind")
        children = node.get("inner", [])
        if kind in {"IntegerLiteral", "CharacterLiteral", "StringLiteral", "DeclRefExpr"}:
            return
        if kind == "UnaryExprOrTypeTraitExpr":
            if node.get("name") != "sizeof":
                self.add("unsupported_operator", node, function,
                         f"unsupported unary type trait: {node.get('name')}")
            for child in children:
                self.audit_expression(child, function)
            return
        if kind == "UnaryOperator":
            if node.get("opcode") not in SUPPORTED_UNARY:
                self.add("unsupported_operator", node, function,
                         f"unsupported unary operator: {node.get('opcode')}",
                         kind=str(node.get("opcode")))
            for child in children:
                self.audit_expression(child, function)
            return
        if kind == "BinaryOperator":
            if node.get("opcode") not in SUPPORTED_BINARY:
                self.add("unsupported_operator", node, function,
                         f"unsupported binary operator: {node.get('opcode')}",
                         kind=str(node.get("opcode")))
            for child in children:
                self.audit_expression(child, function)
            return
        if kind == "CallExpr":
            name, arguments = _call_parts(node)
            if name is None:
                self.add("indirect_call", node, function,
                         "indirect calls are not supported")
            elif name not in self.functions and name not in SUPPORTED_EXTERNALS:
                self.add("unsupported_external", node, function,
                         f"external function has no model: {name}", kind=name)
            elif name not in self.functions:
                self.audit_external_contract(name, arguments, node, function)
            for argument in arguments:
                self.audit_expression(argument, function)
            return
        if kind == "MemberExpr":
            for child in children:
                self.audit_expression(child, function)
            return
        if kind == "ArraySubscriptExpr":
            for child in children:
                self.audit_expression(child, function)
            return
        self.add("unsupported_ast_node", node, function,
                 f"unsupported AST expression: {kind}", kind=kind or "UNKNOWN")
        self.audit_unknown_children(node, function)

    def audit_external_contract(self, name: str, arguments: list[dict[str, Any]],
                                node: dict[str, Any], function: str) -> None:
        expected_counts = {
            "malloc": 1, "free": 1, "memset": 3, "memcpy": 3, "strcpy": 2,
            "write": 3, "strlen": 1, "getpid": 0,
        }
        if name in expected_counts and len(arguments) != expected_counts[name]:
            self.add("unsupported_external_contract", node, function,
                     f"{name} needs {expected_counts[name]} arguments, got {len(arguments)}",
                     kind=name)
        def byte_buffer(argument: dict[str, Any]) -> bool:
            original = _unwrap(argument)
            type_name = self._strip_qualifiers(self._canonical_type(
                original.get("type", {}).get("qualType", "")))
            pointer = re.fullmatch(r"(.+?)\s*\*", type_name)
            array = re.fullmatch(r"(.+?)\s*\[\d+\]", type_name)
            element = (pointer or array).group(1).strip() if pointer or array else None
            return element in {"char", "signed char", "unsigned char", "void"}

        byte_arguments: dict[str, tuple[int, ...]] = {
            "memset": (0,), "memcpy": (0, 1), "strcpy": (0, 1),
            "write": (1,), "strlen": (0,),
        }
        for index in byte_arguments.get(name, ()):
            if index < len(arguments) and not byte_buffer(arguments[index]):
                self.add(
                    "unsupported_external_contract", node, function,
                    f"{name} argument {index + 1} is not a one-byte buffer in the Puzzle DSL",
                    kind=name,
                    detail={
                        "argument_type": _unwrap(arguments[index]).get("type", {}).get("qualType")
                    })
        if name == "scanf":
            format_text = _string_literal(arguments[0]) if arguments else None
            match = (re.fullmatch(r"\s*%(\d*)([ds])\s*", format_text)
                     if format_text is not None else None)
            width_ok = bool(match and (not match.group(1) or int(match.group(1)) > 0))
            if not width_ok or len(arguments) < 2:
                self.add("unsupported_external_contract", node, function,
                         "scanf needs one literal %d, %s, or positive-width %Ns conversion",
                         kind="scanf", detail={"format": format_text,
                                                "argument_count": len(arguments)})

    def audit_unknown_children(self, node: dict[str, Any], function: str) -> None:
        for child in node.get("inner", []):
            kind = child.get("kind", "")
            if kind in {"VarDecl", "ParmVarDecl", "FieldDecl"}:
                self.audit_type(child.get("type"), child, function, kind)
                for grandchild in child.get("inner", []):
                    self.audit_expression(grandchild, function)
            elif kind.endswith("Stmt") or kind == "DeclStmt":
                self.audit_statement(child, function)
            elif kind:
                self.audit_expression(child, function)


def audit_program(ast: dict[str, Any], source: str, source_sha256: str | None = None,
                  inventory: dict[str, Any] | None = None) -> dict[str, Any]:
    digest = source_sha256 or hashlib.sha256(source.encode("utf-8")).hexdigest()
    return SupportAuditor(ast, source, digest, inventory).audit()
