#!/usr/bin/env python3
"""Render Puzzle DSL as an aggregated, disclosed state-transition benchmark.

The public representation deliberately projects concrete source statements
onto fewer transition phases.  The private ledger retains the complete
many-to-one provenance needed for validation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random
import re
import textwrap
from typing import Any

import puzzle_dsl


SCALAR_SIZES = {
    "char": 1, "signed char": 1, "unsigned char": 1,
    "short": 2, "unsigned short": 2,
    "int": 4, "unsigned int": 4,
    "long": 8, "unsigned long": 8,
    "long long": 8, "unsigned long long": 8,
}

THEME_NAMES = {
    "domain": [
        "AMBER PAVILION", "AZURE PAVILION", "IVORY PAVILION",
        "JADE PAVILION", "MOON PAVILION", "STAR PAVILION",
        "SUN PAVILION", "RIVER PAVILION", "CLOUD PAVILION",
        "LANTERN PAVILION", "WILLOW PAVILION", "CRANE PAVILION",
    ],
    "locator": [
        "HERON GUIDE", "FOX GUIDE", "ORCHID GUIDE", "COMET GUIDE",
        "LOTUS GUIDE", "ROBIN GUIDE", "CEDAR GUIDE", "PEARL GUIDE",
        "MIST GUIDE", "DAWN GUIDE", "TWILIGHT GUIDE", "BELL GUIDE",
    ],
    "signal": [
        "LANTERN CARD", "MOON CARD", "STAR CARD", "RIBBON CARD",
        "BELL CARD", "CLOUD CARD", "DAWN CARD", "ORCHID CARD",
        "RIVER CARD", "WILLOW CARD", "CRANE CARD", "PEARL CARD",
    ],
}

PROCESSION_NAMES = [
    "MOONLIGHT PROCESSION", "HERON PROCESSION", "LANTERN PROCESSION",
    "ORCHID PROCESSION", "RIVER PROCESSION", "WILLOW PROCESSION",
    "CRANE PROCESSION", "DAWN PROCESSION", "TWILIGHT PROCESSION",
    "LOTUS PROCESSION", "COMET PROCESSION", "PEARL PROCESSION",
]

FIELD_THEME_NAMES = [
    "CREST ALCOVE", "EAST GALLERY", "WEST GALLERY", "BELL PEDESTAL",
    "MOON ARCH", "RIVER TERRACE", "LANTERN NICHE", "HERON COURT",
    "LOTUS WALK", "WILLOW BALCONY", "CRANE CHAMBER", "PEARL VERANDA",
]

SCROLL_ADJECTIVES = [
    "AMBER", "AZURE", "IVORY", "JADE", "MOONLIT", "STARLIT",
    "GOLDEN", "SILVER", "MISTY", "DAWN", "TWILIGHT", "WILLOW",
]

SCROLL_EMBLEMS = [
    "HERON", "LOTUS", "LANTERN", "RIVER", "CRANE", "ORCHID",
    "COMET", "BELL", "FOX", "PEARL", "PAVILION", "GARDEN",
]

PATTERN_CARD_CLASSES = {
    8: ("PETAL", "one gallery of eight ordered places"),
    16: ("RIBBON", "two galleries of eight ordered places each"),
    32: ("CREST", "four galleries of eight ordered places each"),
    64: ("CONSTELLATION", "eight galleries of eight ordered places each"),
}


def _theme_name(category: str, index: int) -> str:
    names = THEME_NAMES[category]
    base = names[(index - 1) % len(names)]
    cycle = (index - 1) // len(names)
    return base if cycle == 0 else f"{base} {cycle + 1}"


def _cycled_name(names: list[str], index: int) -> str:
    base = names[(index - 1) % len(names)]
    cycle = (index - 1) // len(names)
    return base if cycle == 0 else f"{base} {cycle + 1}"


def _clean_type(type_name: str | None) -> str:
    return re.sub(r"\b(?:const|volatile|restrict)\b", "", type_name or "").strip()


def _array_type(type_name: str | None) -> tuple[str, int] | None:
    match = re.fullmatch(r"(.+?)\s*\[(\d+)\]", _clean_type(type_name))
    return (match.group(1).strip(), int(match.group(2))) if match else None


def _pointer_element(type_name: str | None) -> str | None:
    cleaned = _clean_type(type_name)
    return cleaned[:-1].strip() if cleaned.endswith("*") else None


def _sizeof(type_name: str | None) -> int:
    cleaned = _clean_type(type_name)
    if array := _array_type(cleaned):
        return _sizeof(array[0]) * array[1]
    if _pointer_element(cleaned) is not None:
        return 8
    return SCALAR_SIZES.get(cleaned, 1)


def _walk_statements(statements: list[dict[str, Any]]):
    for statement in statements:
        yield statement
        for key in ("then", "else", "body", "init"):
            yield from _walk_statements(statement.get(key, []))


def _all_returns(statements: list[dict[str, Any]]) -> bool:
    return bool(statements) and all(statement.get("kind") == "return"
                                    for statement in statements)


def _source_rows(statements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "statement_id": statement.get("id"),
            "source_move": statement.get("public_id"),
            "source_line": statement.get("line"),
            "ast_kind": statement.get("ast_kind"),
        }
        for statement in _walk_statements(statements)
        if statement.get("id") is not None
    ]


class StateTransitionRenderer:
    """Aggregate source-shaped DSL statements into public transition phases."""

    def __init__(self, model: dict[str, Any], quest_mode: str = "first",
                 style: str = "atlas", layout: str = "source",
                 layout_seed: int | None = None):
        puzzle_dsl.validate_program(model)
        if quest_mode not in {"first", "all"}:
            raise ValueError(f"unknown quest mode: {quest_mode}")
        if style not in {"atlas", "disclosed-scrolls"}:
            raise ValueError(f"unknown state-transition style: {style}")
        if layout not in {"source", "shuffled"}:
            raise ValueError(f"unknown state-transition layout: {layout}")
        self.model = model
        self.quest_mode = quest_mode
        self.style = style
        self.layout = layout
        self.layout_seed = layout_seed
        self.phase_counter = 0
        self.normalization_counts = {
            "constant_branches_folded": 0,
            "copy_loops_aggregated": 0,
            "neutral_returns_abstracted": 0,
            "static_lengths_resolved": 0,
        }
        self.static_strlen_lengths: dict[int, int] = {}
        self.static_loop_counts: dict[int, int] = {}
        self.static_numeric_values: dict[int, int] = {}
        self.nonnegative_loop_bounds: set[int] = set()
        self.types: dict[str, dict[str, str]] = {}
        self.labels: dict[tuple[str, str], str] = {}
        self.input_names: set[tuple[str, str]] = set()
        self.function_labels = {
            function["name"]: ("FESTIVAL JOURNEY" if function["name"] == "main"
                               else _cycled_name(PROCESSION_NAMES, index))
            for index, function in enumerate(
                (item for item in model["functions"] if item["name"] != "main"), 1)
        }
        self.function_labels["main"] = "FESTIVAL JOURNEY"
        self.record_labels = {
            name: f"PAVILION PLAN {index}"
            for index, name in enumerate(model.get("records", {}), 1)
        }
        field_names = []
        for record in model.get("records", {}).values():
            for field in record.get("fields", []):
                if field["name"] not in field_names:
                    field_names.append(field["name"])
        self.field_labels = {
            name: _cycled_name(FIELD_THEME_NAMES, index)
            for index, name in enumerate(field_names, 1)
        }
        self.used_scroll_names: set[str] = set()
        self._collect_symbols()
        self._index_static_facts()
        self.public_features = self._presentation_features()
        self.number_profiles_needed = (
            bool(self.public_features & {"bit_pattern", "banner_shift"})
            or self._arithmetic_width_is_observable()
        )

    def _layout_rng(self, namespace: str) -> random.Random:
        material = (f"{self.model['source_sha256']}|{self.layout_seed or 0}|"
                    f"{namespace}").encode("utf-8")
        seed = int.from_bytes(hashlib.sha256(material).digest(), "big")
        return random.Random(seed)

    def _shuffled_scroll_name(self, index: int) -> str:
        material = (f"{self.model['source_sha256']}|{self.layout_seed or 0}|scroll|"
                    f"{index}").encode("utf-8")
        digest = hashlib.sha256(material).digest()
        adjective = SCROLL_ADJECTIVES[digest[0] % len(SCROLL_ADJECTIVES)]
        emblem = SCROLL_EMBLEMS[digest[1] % len(SCROLL_EMBLEMS)]
        base = f"{adjective} {emblem} SCROLL"
        candidate = base
        suffix = 2
        while candidate in self.used_scroll_names:
            candidate = f"{base} {suffix}"
            suffix += 1
        self.used_scroll_names.add(candidate)
        return candidate

    def _collect_symbols(self) -> None:
        for function in self.model["functions"]:
            function_types = {
                parameter["name"]: parameter["type"]
                for parameter in function["parameters"]
            }
            for statement in _walk_statements(function["body"]):
                if statement.get("kind") == "declare":
                    function_types[statement["name"]] = statement["type"]
                for node in self._walk_expressions(statement):
                    if node.get("kind") != "call" or node.get("name") != "scanf":
                        continue
                    arguments = node.get("arguments", [])
                    if not arguments:
                        continue
                    destination = arguments[-1]
                    if destination.get("kind") == "unary" and destination.get("op") == "&":
                        destination = destination["value"]
                    if destination.get("kind") == "name":
                        self.input_names.add((function["name"], destination["name"]))
            self.types[function["name"]] = function_types

            counters = {"domain": 0, "locator": 0, "signal": 0}
            for name, type_name in function_types.items():
                key = (function["name"], name)
                if key in self.input_names:
                    self.labels[key] = "OFFERING"
                    continue
                if _array_type(type_name):
                    category = "domain"
                elif _pointer_element(type_name) is not None:
                    category = "locator"
                else:
                    category = "signal"
                counters[category] += 1
                self.labels[key] = _theme_name(category, counters[category])

    @staticmethod
    def _walk_expressions(value: Any):
        if isinstance(value, dict):
            if "kind" in value:
                yield value
            for child in value.values():
                yield from StateTransitionRenderer._walk_expressions(child)
        elif isinstance(value, list):
            for child in value:
                yield from StateTransitionRenderer._walk_expressions(child)

    @staticmethod
    def _text_payload_length(expression: dict[str, Any]) -> int | None:
        if expression.get("kind") != "text":
            return None
        raw = expression.get("value", "")
        try:
            decoded = json.loads(raw) if isinstance(raw, str) and raw.startswith('"') else str(raw)
        except (json.JSONDecodeError, TypeError):
            decoded = str(raw).strip('"')
        return len(decoded.split("\x00", 1)[0].encode("utf-8"))

    @staticmethod
    def _constant_integer(expression: dict[str, Any]) -> int | None:
        kind = expression.get("kind")
        if kind == "integer":
            return int(expression["value"])
        if kind == "unary" and expression.get("op") in {"+", "-", "!"}:
            value = StateTransitionRenderer._constant_integer(expression.get("value", {}))
            if value is None:
                return None
            if expression["op"] == "+":
                return value
            if expression["op"] == "-":
                return -value
            return int(not value)
        return None

    @classmethod
    def _constant_truth(cls, expression: dict[str, Any]) -> bool | None:
        value = cls._constant_integer(expression)
        if value is not None:
            return bool(value)
        if expression.get("kind") != "binary":
            return None
        operator = expression.get("op")
        if operator in {"&&", "||"}:
            left = cls._constant_truth(expression.get("left", {}))
            right = cls._constant_truth(expression.get("right", {}))
            if left is None or right is None:
                return None
            return left and right if operator == "&&" else left or right
        left = cls._constant_integer(expression.get("left", {}))
        right = cls._constant_integer(expression.get("right", {}))
        if left is None or right is None:
            return None
        relations = {
            "==": left == right,
            "!=": left != right,
            "<": left < right,
            "<=": left <= right,
            ">": left > right,
            ">=": left >= right,
        }
        return relations.get(operator)

    @staticmethod
    def _base_name(expression: dict[str, Any]) -> str | None:
        kind = expression.get("kind")
        if kind == "name":
            return expression.get("name")
        if kind == "slot":
            return StateTransitionRenderer._base_name(expression.get("row", {}))
        if kind == "unary" and expression.get("op") in {"&", "*"}:
            return StateTransitionRenderer._base_name(expression.get("value", {}))
        if kind == "binary" and expression.get("op") in {"+", "-"}:
            return StateTransitionRenderer._base_name(expression.get("left", {}))
        return None

    def _fact_value(self, expression: dict[str, Any], numeric: dict[str, int],
                    sequences: dict[str, int]) -> int | None:
        kind = expression.get("kind")
        if kind == "integer":
            value = int(expression["value"])
            self.static_numeric_values[id(expression)] = value
            return value
        if kind == "name":
            value = numeric.get(expression.get("name", ""))
            if value is not None:
                self.static_numeric_values[id(expression)] = value
            return value
        if kind == "unary" and expression.get("op") in {"+", "-", "!"}:
            value = self._fact_value(expression.get("value", {}), numeric, sequences)
            if value is None:
                return None
            result = (value if expression["op"] == "+"
                      else (-value if expression["op"] == "-" else int(not value)))
            self.static_numeric_values[id(expression)] = result
            return result
        if kind == "binary":
            left = self._fact_value(expression.get("left", {}), numeric, sequences)
            right = self._fact_value(expression.get("right", {}), numeric, sequences)
            if left is None or right is None:
                return None
            operator = expression.get("op")
            if operator == "+":
                result = left + right
            elif operator == "-":
                result = left - right
            elif operator == "*":
                result = left * right
            else:
                return None
            self.static_numeric_values[id(expression)] = result
            return result
        if kind == "call":
            arguments = expression.get("arguments", [])
            if expression.get("name") == "strlen" and len(arguments) == 1:
                name = self._base_name(arguments[0])
                if name is not None and name in sequences:
                    value = sequences[name]
                    self.static_strlen_lengths[id(expression)] = value
                    self.static_numeric_values[id(expression)] = value
                    return value
            for argument in arguments:
                self._fact_value(argument, numeric, sequences)
        return None

    @staticmethod
    def _merge_equal(left: dict[str, int], right: dict[str, int]) -> dict[str, int]:
        return {key: value for key, value in left.items()
                if right.get(key) == value}

    def _fact_nonnegative(self, expression: dict[str, Any], numeric: dict[str, int],
                          nonnegative: set[str]) -> bool:
        value = self._fact_value(expression, numeric, {})
        if value is not None:
            return value >= 0
        kind = expression.get("kind")
        if kind == "name":
            return expression.get("name") in nonnegative
        if kind == "call" and expression.get("name") == "strlen":
            return True
        if kind == "binary" and expression.get("op") == "+":
            return (self._fact_nonnegative(expression.get("left", {}), numeric, nonnegative)
                    and self._fact_nonnegative(expression.get("right", {}), numeric, nonnegative))
        return False

    def _analyze_fact_sequence(self, statements: list[dict[str, Any]], function: str,
                               numeric: dict[str, int], sequences: dict[str, int],
                               nonnegative: set[str]) -> None:
        for statement in statements:
            kind = statement.get("kind")
            if kind == "declare":
                name = statement["name"]
                initial = statement.get("initial")
                numeric.pop(name, None)
                sequences.pop(name, None)
                nonnegative.discard(name)
                if initial is not None:
                    value = self._fact_value(initial, numeric, sequences)
                    if value is not None:
                        numeric[name] = value
                        if value >= 0:
                            nonnegative.add(name)
                    length = self._text_payload_length(initial)
                    if length is not None:
                        sequences[name] = length
                continue

            if kind == "action":
                expression = statement.get("expression", {})
                if expression.get("kind") == "assignment":
                    target = expression.get("target", {})
                    source = expression.get("value", {})
                    value = self._fact_value(source, numeric, sequences)
                    if target.get("kind") == "name":
                        name = target["name"]
                        numeric.pop(name, None)
                        sequences.pop(name, None)
                        nonnegative.discard(name)
                        if value is not None:
                            numeric[name] = value
                            if value >= 0:
                                nonnegative.add(name)
                        if source.get("kind") == "call" and source.get("name") == "strlen":
                            nonnegative.add(name)
                        length = self._text_payload_length(source)
                        if length is not None:
                            sequences[name] = length
                    else:
                        base = self._base_name(target)
                        if base is not None:
                            sequences.pop(base, None)
                    continue
                if expression.get("kind") == "call":
                    self._fact_value(expression, numeric, sequences)
                    arguments = expression.get("arguments", [])
                    destination = self._base_name(arguments[0]) if arguments else None
                    if destination is not None and expression.get("name") == "strcpy":
                        length = (self._text_payload_length(arguments[1])
                                  if len(arguments) > 1 else None)
                        if length is None:
                            sequences.pop(destination, None)
                        else:
                            sequences[destination] = length
                    elif destination is not None and expression.get("name") in {"memcpy", "memset"}:
                        sequences.pop(destination, None)
                continue

            if kind == "if":
                self._fact_value(statement.get("condition", {}), numeric, sequences)
                truth = self._constant_truth(statement.get("condition", {}))
                if truth is not None:
                    branch = statement.get("then", []) if truth else statement.get("else", [])
                    self._analyze_fact_sequence(branch, function, numeric, sequences, nonnegative)
                    continue
                left_numeric, left_sequences = dict(numeric), dict(sequences)
                right_numeric, right_sequences = dict(numeric), dict(sequences)
                left_nonnegative, right_nonnegative = set(nonnegative), set(nonnegative)
                self._analyze_fact_sequence(statement.get("then", []), function,
                                            left_numeric, left_sequences, left_nonnegative)
                self._analyze_fact_sequence(statement.get("else", []), function,
                                            right_numeric, right_sequences, right_nonnegative)
                numeric.clear(); numeric.update(self._merge_equal(left_numeric, right_numeric))
                sequences.clear(); sequences.update(self._merge_equal(left_sequences, right_sequences))
                nonnegative.intersection_update(left_nonnegative & right_nonnegative)
                continue

            if kind in {"for", "while"}:
                if kind == "for":
                    self._analyze_fact_sequence(statement.get("init", []), function,
                                                numeric, sequences, nonnegative)
                condition = statement.get("condition", {})
                self._fact_value(condition, numeric, sequences)
                if (kind == "for" and condition.get("kind") == "binary"
                        and condition.get("op") == "<"):
                    bound = condition.get("right", {})
                    count = self._fact_value(bound, numeric, sequences)
                    if count is not None and count >= 0:
                        self.static_loop_counts[id(statement)] = count
                    if self._fact_nonnegative(bound, numeric, nonnegative):
                        self.nonnegative_loop_bounds.add(id(statement))
                before_numeric, before_sequences = dict(numeric), dict(sequences)
                before_nonnegative = set(nonnegative)
                body_numeric, body_sequences = dict(numeric), dict(sequences)
                body_nonnegative = set(nonnegative)
                self._analyze_fact_sequence(statement.get("body", []), function,
                                            body_numeric, body_sequences, body_nonnegative)
                if kind == "for":
                    step = statement.get("step", {})
                    self._fact_value(step, body_numeric, body_sequences)
                    if step.get("kind") == "assignment" and step.get("target", {}).get("kind") == "name":
                        body_numeric.pop(step["target"]["name"], None)
                        body_nonnegative.discard(step["target"]["name"])
                numeric.clear(); numeric.update(self._merge_equal(before_numeric, body_numeric))
                sequences.clear(); sequences.update(self._merge_equal(before_sequences, body_sequences))
                nonnegative.clear(); nonnegative.update(before_nonnegative & body_nonnegative)
                continue

            if kind == "return" and statement.get("value") is not None:
                self._fact_value(statement["value"], numeric, sequences)

    def _index_static_facts(self) -> None:
        for function in self.model["functions"]:
            self._analyze_fact_sequence(function["body"], function["name"], {}, {}, set())

    def _expression_nonnegative(self, expression: dict[str, Any], function: str) -> bool:
        known = self.static_numeric_values.get(id(expression))
        if known is not None:
            return known >= 0
        kind = expression.get("kind")
        if kind == "integer":
            return int(expression.get("value", 0)) >= 0
        if kind == "name":
            profile = puzzle_dsl._integer_type(self._expression_type(expression, function))
            return profile is not None and not profile[1]
        if kind == "call":
            return expression.get("name") in {"strlen", "getpid"}
        if kind == "unary":
            return expression.get("op") in {"!", "+"} and self._expression_nonnegative(
                expression.get("value", {}), function)
        if kind != "binary":
            return False
        operator = expression.get("op")
        left = expression.get("left", {})
        right = expression.get("right", {})
        if operator in {"==", "!=", "<", "<=", ">", ">=", "&&", "||"}:
            return True
        if operator in {"+", "*"}:
            return (self._expression_nonnegative(left, function)
                    and self._expression_nonnegative(right, function))
        if operator == "&":
            mask = self._constant_integer(right)
            if mask is None:
                mask = self._constant_integer(left)
            return mask is not None and mask >= 0
        if operator == ">>":
            return self._expression_nonnegative(left, function)
        if operator in {"/", "%"}:
            divisor = self._constant_integer(right)
            return (self._expression_nonnegative(left, function)
                    and divisor is not None and divisor > 0)
        return False

    def _mask_as_circular_trail(self, expression: dict[str, Any],
                                function: str) -> tuple[dict[str, Any], int] | None:
        if expression.get("kind") != "binary" or expression.get("op") != "&":
            return None
        for value, mask_expression in (
                (expression.get("left", {}), expression.get("right", {})),
                (expression.get("right", {}), expression.get("left", {}))):
            mask = self._constant_integer(mask_expression)
            if (mask is not None and mask >= 0 and mask & (mask + 1) == 0
                    and self._expression_nonnegative(value, function)):
                return value, mask + 1
        return None

    def _presentation_features(self) -> set[str]:
        features: set[str] = set()
        for function in self.model["functions"]:
            function_name = function["name"]
            for node in self._walk_expressions(function["body"]):
                kind = node.get("kind")
                if kind == "binary":
                    operator = node.get("op")
                    if operator in {"&&", "||"}:
                        features.add("ordered_condition")
                    elif operator == "&":
                        features.add("circular_trail" if self._mask_as_circular_trail(
                            node, function_name) else "bit_pattern")
                    elif operator in {"|", "^"}:
                        features.add("bit_pattern")
                    elif operator == ">>":
                        right = self._constant_integer(node.get("right", {}))
                        if (right is not None and right >= 0
                                and self._expression_nonnegative(
                                    node.get("left", {}), function_name)):
                            features.add("division_shift")
                        else:
                            features.add("banner_shift")
                    elif operator == "<<":
                        features.add("banner_shift")
                    elif operator in {"/", "%"}:
                        features.add("division")
                elif kind == "call":
                    name = node.get("name")
                    if name in {"strcpy", "strlen"}:
                        features.add("sealed_ribbon")
                    if name == "free":
                        features.add("packing")
                    if name == "malloc":
                        features.add("guest_pavilion")
        return features

    def _arithmetic_width_is_observable(self) -> bool:
        for function in self.model["functions"]:
            function_name = function["name"]
            for node in self._walk_expressions(function["body"]):
                if node.get("kind") != "binary" or node.get("op") not in {"+", "-", "*"}:
                    continue
                profile = puzzle_dsl._integer_type(
                    self._expression_type(node, function_name))
                if profile is None:
                    continue
                known = self.static_numeric_values.get(id(node))
                if known is None:
                    return True
                bits, signed = profile
                lower = -(1 << (bits - 1)) if signed else 0
                upper = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
                if not lower <= known <= upper:
                    return True
        return False

    def label(self, function: str, name: str) -> str:
        return self.labels.get((function, name), name.upper())

    @staticmethod
    def _number_card_description(type_name: str | None) -> str | None:
        profile = puzzle_dsl._integer_type(_clean_type(type_name))
        if profile is None:
            return None
        places, signed = profile
        pattern = PATTERN_CARD_CLASSES.get(places, (f"{places}-PLACE", ""))[0]
        reading = "mirror-reading" if signed else "round-reading"
        return f"a {pattern} {reading} pattern card"

    def _pattern_card_plans(self) -> list[str]:
        if not self.number_profiles_needed:
            return []
        widths: set[int] = set()
        for function in self.model["functions"]:
            for type_name in self.types[function["name"]].values():
                profile = puzzle_dsl._integer_type(_clean_type(type_name))
                if profile is not None:
                    widths.add(profile[0])
            profile = puzzle_dsl._integer_type(_clean_type(function.get("return_type")))
            if profile is not None:
                widths.add(profile[0])
        for record in self.model.get("records", {}).values():
            for field in record.get("fields", []):
                field_type = field.get("type")
                if array := _array_type(field_type):
                    field_type = array[0]
                profile = puzzle_dsl._integer_type(_clean_type(field_type))
                if profile is not None:
                    widths.add(profile[0])
        lines = ["PATTERN CARD PLANS"]
        for width in sorted(widths):
            pattern, layout = PATTERN_CARD_CLASSES.get(
                width, (f"{width}-PLACE", f"{width} ordered places"))
            lines.append(f"  • {pattern}: {layout}.")
        return lines

    @staticmethod
    def _marked_sites(count: int | str) -> str:
        return f"{count} marked {'site' if str(count) == '1' else 'sites'}"

    @staticmethod
    def _festival_place(selector: str, steps: str) -> str:
        if steps in {"zero", "0"}:
            return f"the marked place indicated by {selector}"
        return f"the place reached from {selector} after {steps} steps"

    def expression(self, expression: dict[str, Any], function: str, parent: int = 0) -> str:
        kind = expression["kind"]
        if kind == "integer":
            return str(expression["value"])
        if kind == "text":
            payload = self._text_payload_length(expression) or 0
            return (f"a festival ribbon made of {payload} decorated panels followed by one "
                    f"seal panel, {payload + 1} panels in all")
        if kind == "name":
            return self.label(function, expression["name"])
        if kind == "size_of":
            type_name = _clean_type(expression.get("type"))
            record_name = type_name.removeprefix("struct ")
            if record_name in self.model.get("records", {}):
                return str(self.model["records"][record_name]["size"])
            return str(_sizeof(type_name))
        if kind == "unary":
            value = self.expression(expression["value"], function, 100)
            if expression["op"] == "!":
                value_type = self._expression_type(expression["value"], function)
                if _pointer_element(value_type) is not None:
                    return f"{value} has no destination"
                if expression["value"].get("kind") == "binary":
                    return f"it is not the case that {value}"
                return f"{value} equals 0"
            return {"-": f"the negation of {value}", "+": value,
                    "&": f"the guide route leading to {value}",
                    "*": f"the emblem at {value}'s marked site"}.get(expression["op"], value)
        if kind == "binary":
            operator = expression["op"]
            precedence = {
                "||": 10, "&&": 20, "|": 30, "^": 40, "&": 50,
                "==": 60, "!=": 60, "<": 60, "<=": 60, ">": 60, ">=": 60,
                "<<": 70, ">>": 70, "+": 80, "-": 80,
                "*": 90, "/": 90, "%": 90,
            }.get(operator, 5)
            left = self.expression(expression["left"], function, precedence)
            right = self.expression(expression["right"], function, precedence + 1)
            left_type = self._expression_type(expression["left"], function)
            right_type = self._expression_type(expression["right"], function)
            left_zero = self._constant_integer(expression["left"]) == 0
            right_zero = self._constant_integer(expression["right"]) == 0
            pointer_text = None
            if operator in {"==", "!="}:
                if _pointer_element(left_type) is not None and right_zero:
                    pointer_text = left
                elif _pointer_element(right_type) is not None and left_zero:
                    pointer_text = right
            if pointer_text is not None:
                text = (f"{pointer_text} has no destination" if operator == "=="
                        else f"{pointer_text} has a destination")
            elif operator == "&&":
                text = (f"both ordered gates open: first test whether {left}; only if so, "
                        f"test whether {right}")
            elif operator == "||":
                text = (f"an ordered choice opens: first test whether {left}; only if not, "
                        f"test whether {right}")
            elif operator == "%":
                text = f"the remainder after {left} is grouped in sets of {right}"
            elif operator == "/":
                text = f"the whole-number quotient of {left} divided by {right}"
            elif operator == "&":
                circular = self._mask_as_circular_trail(expression, function)
                if circular is not None:
                    value, spaces = circular
                    value_text = self.expression(value, function)
                    text = (f"the landing place of {value_text} on a {spaces}-space "
                            f"circular trail")
                else:
                    text = f"the shared-emblem pattern of {left} and {right}"
            elif operator == "|":
                text = f"the combined-emblem pattern of {left} and {right}"
            elif operator == "^":
                text = f"the differing-emblem pattern of {left} and {right}"
            elif operator == "<<":
                text = f"{left} moved {right} banner places toward the high end"
            elif operator == ">>":
                shift = self._constant_integer(expression["right"])
                if (shift is not None and shift >= 0
                        and self._expression_nonnegative(expression["left"], function)):
                    text = (f"the whole-number result after {left} is divided by "
                            f"{1 << shift}")
                else:
                    text = f"{left} moved {right} banner places toward the low end"
            else:
                words = {
                    "==": "equals", "!=": "differs from", "<": "is less than",
                    "<=": "is at most", ">": "is greater than",
                    ">=": "is at least", "+": "plus", "-": "minus",
                    "*": "times",
                }
                text = f"{left} {words.get(operator, operator)} {right}"
            return f"({text})" if precedence < parent else text
        if kind == "field":
            component = self.field_labels.get(expression["name"], "COMPONENT")
            return (f"{component} in the pavilion reached by "
                    f"{self.expression(expression['base'], function)}")
        if kind == "slot":
            return (f"the emblem found {self.expression(expression['position'], function)} "
                    f"sites from {self.expression(expression['row'], function)}")
        if kind == "call":
            if expression["name"] == "scanf":
                return "one Oracle offering"
            if expression["name"] == "getpid" and not expression.get("arguments"):
                return "the stable festival identity value 1"
            if expression["name"] == "strlen" and len(expression.get("arguments", [])) == 1:
                if id(expression) in self.static_strlen_lengths:
                    self.normalization_counts["static_lengths_resolved"] += 1
                    return str(self.static_strlen_lengths[id(expression)])
                selector, displacement = self._pointer_position(
                    expression["arguments"][0], function)
                text = (f"the number of decorated panels before the first seal panel, counted "
                        f"one site at a time beginning at "
                        f"{self._festival_place(selector, displacement)}")
                return f"({text})" if parent else text
            if expression["name"] == "write" and len(expression.get("arguments", [])) == 3:
                descriptor, source, count = expression["arguments"]
                selector, displacement = self._pointer_position(source, function)
                channel = self.expression(descriptor, function)
                footprint = self.expression(count, function)
                text = (f"the courier booth's announced tally: -1 when gate mark {channel} < 0 "
                        f"without visiting the pavilion, and otherwise visit {footprint} "
                        f"consecutive sites beginning at "
                        f"{self._festival_place(selector, displacement)}, then announce "
                        f"{footprint}")
                return f"({text})" if parent else text
            arguments = ", ".join(self.expression(item, function)
                                  for item in expression.get("arguments", []))
            if expression["name"] in self.function_labels:
                text = (f"the answer brought back by {self.function_labels[expression['name']]} "
                        f"using {arguments or 'no carried cards'}")
            else:
                text = f"the announced answer of a festival rule using {arguments or 'no carried cards'}"
            return f"({text})" if parent else text
        if kind == "assignment":
            return (f"mark {self.expression(expression['target'], function)} with "
                    f"{self.expression(expression['value'], function)}")
        raise ValueError(f"unknown DSL expression: {kind}")

    @staticmethod
    def _scanf_guard(statement: dict[str, Any]) -> dict[str, Any] | None:
        if statement.get("kind") != "if" or statement.get("else"):
            return None
        condition = statement.get("condition", {})
        if condition.get("kind") != "binary" or condition.get("op") != "!=":
            return None
        left = condition.get("left", {})
        if left.get("kind") != "call" or left.get("name") != "scanf":
            return None
        return left if _all_returns(statement.get("then", [])) else None

    def _memory_access(self, target: dict[str, Any], function: str) -> tuple[str, str, int] | None:
        types = self.types[function]
        if target.get("kind") == "slot":
            row = target["row"]
            row_type = self._expression_type(row, function)
            element = (_array_type(row_type) or (_pointer_element(row_type), 0))[0]
            element_size = _sizeof(element)
            position = self.expression(target["position"], function)
            byte_position = (position if element_size == 1
                             else f"({position}) times {element_size}")
            return (self.expression(row, function),
                    byte_position, element_size)
        if target.get("kind") != "unary" or target.get("op") != "*":
            return None
        address = target["value"]
        if address.get("kind") == "binary" and address.get("op") in {"+", "-"}:
            base = address["left"]
            base_type = self._expression_type(base, function)
            array = _array_type(base_type)
            element = array[0] if array else (_pointer_element(base_type) or "unsigned char")
            element_size = _sizeof(element)
            index = self.expression(address["right"], function)
            displacement = index if element_size == 1 else f"({index}) times {element_size}"
            if address["op"] == "-":
                displacement = f"the negation of {displacement}"
            return self.expression(base, function), displacement, element_size
        base_type = types.get(address.get("name", ""), "") if address.get("kind") == "name" else ""
        return self.expression(address, function), "zero", _sizeof(_pointer_element(base_type))

    def _pointer_position(self, pointer: dict[str, Any], function: str) -> tuple[str, str]:
        """Describe a pointer-valued expression as a public pavilion and site position."""
        if pointer.get("kind") == "unary" and pointer.get("op") == "&":
            access = self._memory_access(pointer["value"], function)
            if access is not None:
                selector, displacement, _ = access
                return selector, displacement

        if pointer.get("kind") == "binary" and pointer.get("op") in {"+", "-"}:
            base = pointer["left"]
            base_type = self._expression_type(base, function)
            array = _array_type(base_type)
            element = array[0] if array else (_pointer_element(base_type) or "unsigned char")
            scale = _sizeof(element)
            index = self.expression(pointer["right"], function)
            displacement = index if scale == 1 else f"({index}) times {scale}"
            if pointer["op"] == "-":
                displacement = f"the negation of {displacement}"
            return self.expression(base, function), displacement

        return self.expression(pointer, function), "zero"

    def _guide_binding(self, guide: str, value: dict[str, Any], function: str) -> str:
        """Render a pointer binding as an ordinary festival-guide instruction."""
        if self._constant_integer(value) == 0:
            return f"set {guide} beside the gate without a destination"

        value_type = self._expression_type(value, function)
        if _array_type(value_type):
            return f"station {guide} at the entrance of {self.expression(value, function)}"

        if (_pointer_element(value_type) is not None
                and value.get("kind") == "name"):
            return (f"give {guide} the same pavilion route and marked position as "
                    f"{self.expression(value, function)}")

        selector, position = self._pointer_position(value, function)
        if position in {"zero", "0"}:
            return f"station {guide} at the marked position of {selector}"
        return (f"station {guide} at the place reached from {selector} after "
                f"{position} steps")

    def _bulk_transition(self, call: dict[str, Any], function: str) -> str:
        name = call["name"]
        arguments = call.get("arguments", [])
        destination, displacement = self._pointer_position(arguments[0], function)

        if name == "memcpy":
            source, source_displacement = self._pointer_position(arguments[1], function)
            footprint = self.expression(arguments[2], function)
            return (f"carry a ribbon covering {footprint} consecutive sites from "
                    f"{self._festival_place(source, source_displacement)} to "
                    f"{self._festival_place(destination, displacement)}, keeping every panel "
                    f"in the same order")

        if name == "memset":
            value = self.expression(arguments[1], function)
            footprint = self.expression(arguments[2], function)
            return (f"decorate {footprint} consecutive sites beginning at "
                    f"{self._festival_place(destination, displacement)}, with emblem {value} "
                    f"on every site")

        source = self.expression(arguments[1], function)
        payload = self._text_payload_length(arguments[1])
        if payload is None:
            carried = "the entire ribbon through its final seal panel"
        else:
            carried = f"all {payload + 1} panels, including the final seal panel"
        return (f"unroll {source}, beginning at "
                f"{self._festival_place(destination, displacement)}; carry {carried}")

    def _expression_type(self, expression: dict[str, Any], function: str) -> str:
        kind = expression.get("kind")
        if kind == "name":
            return self.types[function].get(expression["name"], "")
        if kind == "field":
            base_type = self._expression_type(expression["base"], function)
            record_name = (_pointer_element(base_type) or base_type).removeprefix("struct ")
            record = self.model.get("records", {}).get(record_name, {})
            field = next((item for item in record.get("fields", [])
                          if item["name"] == expression["name"]), None)
            return field["type"] if field else ""
        if kind == "slot":
            row_type = self._expression_type(expression["row"], function)
            array = _array_type(row_type)
            return array[0] if array else (_pointer_element(row_type) or "")
        if kind == "unary" and expression.get("op") == "*":
            return _pointer_element(self._expression_type(expression["value"], function)) or ""
        return ""

    def _copy_loop_relation(self, statement: dict[str, Any], function: str) -> str | None:
        """Collapse a canonical forward element-copy loop without changing event order."""
        if statement.get("kind") != "for" or id(statement) not in self.nonnegative_loop_bounds:
            return None
        initial = statement.get("init", [])
        body = statement.get("body", [])
        condition = statement.get("condition", {})
        step = statement.get("step", {})
        if len(initial) != 1 or len(body) != 1:
            return None
        init_expression = initial[0].get("expression", {})
        if (initial[0].get("kind") != "action"
                or init_expression.get("kind") != "assignment"
                or init_expression.get("target", {}).get("kind") != "name"
                or self._constant_integer(init_expression.get("value", {})) != 0):
            return None
        counter = init_expression["target"]["name"]
        if (condition.get("kind") != "binary" or condition.get("op") != "<"
                or condition.get("left", {}).get("kind") != "name"
                or condition["left"].get("name") != counter):
            return None
        if (step.get("kind") != "assignment"
                or step.get("target", {}).get("kind") != "name"
                or step["target"].get("name") != counter):
            return None
        increment = step.get("value", {})
        if (increment.get("kind") != "binary" or increment.get("op") != "+"
                or increment.get("left", {}).get("kind") != "name"
                or increment["left"].get("name") != counter
                or self._constant_integer(increment.get("right", {})) != 1):
            return None
        body_expression = body[0].get("expression", {})
        if body[0].get("kind") != "action" or body_expression.get("kind") != "assignment":
            return None
        target = body_expression.get("target", {})
        source = body_expression.get("value", {})
        if (target.get("kind") != "slot" or source.get("kind") != "slot"
                or target.get("position", {}).get("kind") != "name"
                or source.get("position", {}).get("kind") != "name"
                or target["position"].get("name") != counter
                or source["position"].get("name") != counter):
            return None
        target_type = self._expression_type(target.get("row", {}), function)
        source_type = self._expression_type(source.get("row", {}), function)
        target_element = (_array_type(target_type) or
                          (_pointer_element(target_type) or "unsigned char", 0))[0]
        source_element = (_array_type(source_type) or
                          (_pointer_element(source_type) or "unsigned char", 0))[0]
        target_width = _sizeof(target_element)
        source_width = _sizeof(source_element)
        if target_width != source_width:
            return None
        count = self.static_loop_counts.get(id(statement))
        count_text = (str(count) if count is not None
                      else self.expression(condition["right"], function))
        target_name = self.expression(target["row"], function)
        source_name = self.expression(source["row"], function)
        self.normalization_counts["copy_loops_aggregated"] += 1
        return (f"run a left-to-right ribbon relay across {count_text} consecutive sites "
                f"between {source_name} and {target_name}; at each stop, a messenger checks "
                f"the source emblem before setting a matching emblem at the destination")

    def statement_text(self, statement: dict[str, Any], function: str) -> str:
        kind = statement["kind"]
        if kind == "declare":
            name = self.label(function, statement["name"])
            type_name = statement.get("type")
            initial = statement.get("initial")
            if (function, statement["name"]) in self.input_names and initial is None:
                return ""
            if array := _array_type(type_name):
                capacity = array[1] * _sizeof(array[0])
                return (f"raise {name} as a pavilion that remains for the whole festival, "
                        f"with {self._marked_sites(capacity)} and decorations that each cover "
                        f"{self._marked_sites(_sizeof(array[0]))}")
            if (_pointer_element(type_name) is not None and initial
                    and initial.get("kind") == "call" and initial.get("name") == "malloc"):
                capacity = self.expression(initial["arguments"][0], function)
                return (f"raise a fresh guest pavilion with {capacity} marked sites and "
                        f"station {name} at its entrance")
            if _pointer_element(type_name) is not None and initial is not None:
                return self._guide_binding(name, initial, function)
            if _pointer_element(type_name) is not None:
                return f"set out {name} beside the gate without a destination"
            if initial is None:
                return f"set out {name} as a blank card"
            return f"mark {name} with {self.expression(initial, function)}"

        if kind == "return":
            if statement.get("value") is None:
                return "close this scroll"
            value = self.expression(statement["value"], function)
            self.normalization_counts["neutral_returns_abstracted"] += 1
            if self._constant_integer(statement["value"]) == 0:
                return "close this scroll and announce the customary closing answer"
            return f"close this scroll and announce {value}"

        if kind == "action":
            expression = statement["expression"]
            if expression.get("kind") == "call" and expression.get("name") == "free":
                return ("pack away the guest pavilion reached by "
                        f"{self.expression(expression['arguments'][0], function)}")
            if expression.get("kind") == "assignment":
                value_expression = expression.get("value", {})
                if (value_expression.get("kind") == "call"
                        and value_expression.get("name") == "malloc"):
                    arguments = value_expression.get("arguments", [])
                    capacity = (self.expression(arguments[0], function)
                                if arguments else "its declared capacity")
                    destination = self.expression(expression["target"], function)
                    return (f"raise a fresh guest pavilion with {capacity} marked sites "
                            f"and station {destination} at its entrance")
                access = self._memory_access(expression["target"], function)
                if access is not None:
                    selector, displacement, width = access
                    return (f"at {self._festival_place(selector, displacement)}, set down a "
                            f"festival piece covering {self._marked_sites(width)}, bearing emblem "
                            f"{self.expression(expression['value'], function)}")
                target = expression["target"]
                if (target.get("kind") == "name"
                        and _pointer_element(self.types[function].get(target["name"], ""))
                        is not None):
                    return self._guide_binding(
                        self.expression(target, function), expression["value"], function)
                return (f"mark {self.expression(expression['target'], function)} with "
                        f"{self.expression(expression['value'], function)}")
            if expression.get("kind") == "call" and expression.get("name") in {
                    "memset", "memcpy", "strcpy"}:
                return self._bulk_transition(expression, function)
            if (expression.get("kind") == "call"
                    and expression.get("name") in self.function_labels):
                flow = self.function_labels[expression["name"]]
                arguments = expression.get("arguments", [])
                if arguments:
                    rendered = ", ".join(
                        self.expression(argument, function) for argument in arguments)
                    return f"visit {flow} carrying {rendered}"
                return f"visit {flow}"
            return "perform the declared festival action"

        if kind == "if":
            if scan := self._scanf_guard(statement):
                destination = scan.get("arguments", [])[-1]
                if destination.get("kind") == "unary":
                    destination = destination["value"]
                label = (self.expression(destination, function)
                         if destination.get("kind") == "name" else "OFFERING")
                text = scan.get("arguments", [{}])[0].get("value", "")
                input_kind = ("one nonempty ASCII token"
                              if re.search(r"%\d*s", text) else "one whole-number offering")
                if input_kind == "one nonempty ASCII token":
                    input_kind = "one nonempty festival inscription"
                unavailable = (self._sequence_text(statement.get("then", []), function)
                               or "close this scroll")
                return (f"ask the Oracle for {input_kind} as {label}; if unavailable, "
                        f"{unavailable}")
            truth = self._constant_truth(statement["condition"])
            if truth is not None:
                self.normalization_counts["constant_branches_folded"] += 1
                selected = statement.get("then", []) if truth else statement.get("else", [])
                return (self._sequence_text(selected, function)
                        or "continue without changing any card, guide, or pavilion")
            condition = self.expression(statement["condition"], function)
            if _all_returns(statement.get("then", [])) and not statement.get("else"):
                closing = self._sequence_text(statement.get("then", []), function)
                return f"if {condition}, {closing}; otherwise continue the journey"
            then_text = self._sequence_text(statement.get("then", []), function)
            else_text = (self._sequence_text(statement.get("else", []), function)
                         or "continue without changing any card, guide, or pavilion")
            return (f"if {condition}, follow this instruction: {then_text}; otherwise, "
                    f"{else_text}")

        if kind == "while":
            body = self._sequence_text(statement.get("body", []), function)
            return (f"repeat this festival round while "
                    f"{self.expression(statement['condition'], function)} remains true: {body}")

        if kind == "for":
            if relation := self._copy_loop_relation(statement, function):
                return relation
            initial = self._sequence_text(statement.get("init", []), function)
            body = self._sequence_text(statement.get("body", []), function)
            step = self.expression(statement["step"], function)
            return (f"begin by {initial}. While "
                    f"{self.expression(statement['condition'], function)} remains true, "
                    f"complete this round: {body}; at the end of the round, {step}")
        raise ValueError(f"unknown DSL statement: {kind}")

    def _sequence_text(self, statements: list[dict[str, Any]], function: str) -> str:
        clauses = [self.statement_text(statement, function) for statement in statements]
        return "; then ".join(clause for clause in clauses if clause)

    @staticmethod
    def groups(statements: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        """Fuse straight-line setup and early-exit guards into larger public phases."""
        result: list[list[dict[str, Any]]] = []
        pending: list[dict[str, Any]] = []
        for statement in statements:
            kind = statement.get("kind")
            early_exit = (kind == "if" and not statement.get("else")
                          and _all_returns(statement.get("then", [])))
            if kind in {"if", "while", "for"} and not early_exit:
                if pending:
                    result.append(pending)
                    pending = []
                result.append([statement])
                continue
            pending.append(statement)
            if kind == "return" or early_exit:
                result.append(pending)
                pending = []
        if pending:
            result.append(pending)
        return result

    def _number_card_legend(self) -> list[str]:
        if not self.number_profiles_needed:
            return []
        lines = ["FESTIVAL CARD LEGEND"]
        found = False
        for function in self.model["functions"]:
            entries: list[tuple[str, str]] = []
            seen: set[str] = set()
            for name, type_name in self.types[function["name"]].items():
                description = self._number_card_description(type_name)
                label = self.label(function["name"], name)
                if description is not None and label not in seen:
                    entries.append((label, description))
                    seen.add(label)
            return_description = self._number_card_description(function.get("return_type"))
            if return_description is not None:
                entries.append(("announced answer", return_description))
            if not entries:
                continue
            found = True
            lines.append(f"  {self.function_labels[function['name']]}")
            for label, description in entries:
                lines.append(f"    • {label}: {description}.")

        for record_name, record in self.model.get("records", {}).items():
            entries = []
            for field in record.get("fields", []):
                field_type = field.get("type")
                if array := _array_type(field_type):
                    field_type = array[0]
                description = self._number_card_description(field_type)
                if description is not None:
                    entries.append((self.field_labels[field["name"]], description))
            if not entries:
                continue
            found = True
            lines.append(f"  {self.record_labels[record_name]}")
            for label, description in entries:
                lines.append(f"    • Each place in {label} uses {description}.")
        return lines if found else []

    @staticmethod
    def _relation_clauses(relation: str) -> list[str]:
        """Split only top-level sequencing; nested branch prose stays intact."""
        delimiter = "; then "
        clauses: list[str] = []
        depth = 0
        start = 0
        index = 0
        while index < len(relation):
            character = relation[index]
            if character == "(":
                depth += 1
            elif character == ")":
                depth = max(0, depth - 1)
            if depth == 0 and relation.startswith(delimiter, index):
                clauses.append(relation[start:index].strip())
                index += len(delimiter)
                start = index
                continue
            index += 1
        clauses.append(relation[start:].strip())
        return [clause for clause in clauses if clause]

    @classmethod
    def _ceremony_lines(cls, relation: str, *, indent: str = "  ") -> list[str]:
        clauses = cls._relation_clauses(relation)
        if len(clauses) <= 1:
            return [f"{indent}Festival move: {relation}."]
        lines = [f"{indent}Festival ceremony:"]
        for index, clause in enumerate(clauses):
            if index == 0:
                connector = "First"
            elif index == len(clauses) - 1:
                connector = "Finally"
            else:
                connector = "Next"
            lines.append(f"{indent}  {connector}, {clause}.")
        return lines

    @staticmethod
    def _wrap_public_lines(lines: list[str], width: int = 116) -> list[str]:
        wrapped: list[str] = []
        for line in lines:
            if not line or len(line) <= width:
                wrapped.append(line)
                continue
            leading = line[:len(line) - len(line.lstrip())]
            continuation = leading + ("    " if line.lstrip().startswith("•") else "  ")
            wrapped.extend(textwrap.wrap(
                line,
                width=width,
                subsequent_indent=continuation,
                break_long_words=False,
                break_on_hyphens=False,
            ))
        return wrapped

    def render(self) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
        if self.quest_mode == "all":
            quest = [
                "QUEST — BROKEN-TURN CATALOGUE",
                "  Find every distinct Turn that can contain the journey's first broken move for some offering.",
                "  Report one offering for each such Turn and the festival rule that the move breaks.",
            ]
        else:
            quest = [
                "QUEST",
                "  Choose one Oracle offering and determine whether the journey reaches a broken Turn.",
                "  If so, report the offering, the first broken Turn, and the festival rule that rejects it.",
            ]

        title = ("THE SKY-GARDEN FESTIVAL" if self.style == "disclosed-scrolls"
                 else "THE ORBITAL FESTIVAL ATLAS")
        lines = [
            title,
            "",
            *quest,
        ]
        detailed_rules = [
            "DETAILED FESTIVAL RULES",
            "  • Begin with FESTIVAL JOURNEY and open its Scrolls in the listed order. Closing a Scroll ends the Journey that owns it, so no later Turn in that Journey is visited.",
            "  • When a Procession closes a Scroll and announces an answer, that answer is immediately carried back to the Journey that called it. Closing a Scroll in FESTIVAL JOURNEY ends the entire festival. A silent closing carries no answer.",
            "  • Every pavilion has a stated number of marked sites. Its entrance is the first marked site, and the others follow one by one toward its far edge.",
            "  • A guide remembers both a particular pavilion and a step count from its entrance. A negative count means steps before the entrance. Giving another guide the same route preserves both details.",
            "  • A guide waiting beside the gate without a destination is absent and therefore has no destination. A guide stationed at a pavilion is present and has a destination. Copying a guide copies this status as well as its route.",
            "  • Placing a ribbon begins at the guide's chosen site. Its first panel uses that site, and each later panel uses the next marked site in order. The final seal counts as one complete panel.",
            "  • A ribbon fits only when it begins at or beyond the entrance and every panel through its final panel still lies on a marked site. Beginning before the entrance or passing the far edge breaks the move.",
            "  • Visiting, decorating, or carrying a ribbon across sites is allowed only while the pavilion is standing and every panel involved fits inside it.",
            "  • A left-to-right ribbon relay handles one site at a time: check the source emblem, place its match at the destination, and only then move to the next site.",
            "  • A sealed festival ribbon consists of its decorated panels followed by one final seal panel; that final panel is included whenever the ribbon is carried or counted.",
            "  • A number is false only when it is zero; every other number is true.",
            "  • Packing away a pavilion makes the pavilion and every guide leading to it unusable. The same pavilion cannot be packed away twice.",
            "  • Oracle offerings and requested pavilions are available unless a Scroll explicitly says otherwise.",
        ]
        if self.number_profiles_needed:
            detailed_rules.extend([
                "  • On every pattern card, place values run from low to high as 1, 2, 4, 8, and so on. A round-reading card reads the sum of its lit places. A mirror-reading card reads the same sum when its highest place is dark, and subtracts the number of all possible patterns when that highest place is lit.",
                "  • A plain printed number begins on a CREST mirror-reading card. Combining pattern cards uses the plan with more places, never a plan smaller than CREST; the result is round-reading when either participating card is round-reading, and mirror-reading otherwise. After each calculation, only the places in that plan remain on the result card.",
            ])
        if "bit_pattern" in self.public_features:
            detailed_rules.append(
                "  • A shared pattern keeps places lit on both cards; a combined pattern keeps places lit on either card; a differing pattern keeps places lit on exactly one card.")
        if "banner_shift" in self.public_features:
            detailed_rules.append(
                "  • Moving a banner toward its high edge discards emblems that pass that edge and introduces dark emblems at the low edge. Moving toward the low edge does the reverse; a negative mirror-reading banner repeats its high-edge emblem while a round-reading banner introduces dark emblems.")
        if self.public_features & {"division", "division_shift"}:
            detailed_rules.append(
                "  • Whole-number division drops any fractional part toward zero. Its remainder is the amount left after that quotient is multiplied back by the divisor.")
        if "circular_trail" in self.public_features:
            detailed_rules.append(
                "  • The landing place on an N-space circular trail is the nonnegative remainder after complete groups of N have been removed.")
        detailed_rules.extend([
            "  • A Turn becomes broken at the first move that cannot be completed under these rules. No later move in that Turn is performed.",
            ("  • Turn emblems and Scroll positions are reference marks only. Follow the order printed inside each Journey."
             if self.layout == "shuffled"
             else "  • Follow Turns in their printed journey order; their emblems identify them for the final catalogue."),
        ])
        ledger: list[dict[str, Any]] = []
        scroll_cards: list[dict[str, str]] = []
        phase_numbers = list(range(1, 1 + sum(
            len(self.groups(function["body"])) for function in self.model["functions"])))
        if self.layout == "shuffled":
            self._layout_rng("phase-labels").shuffle(phase_numbers)
        if self.model.get("records"):
            lines.extend(["", "PAVILION PLANS"])
            for name, record in self.model["records"].items():
                lines.append(
                    f"{self.record_labels[name]} — {record['size']} marked sites in all")
                for field in record["fields"]:
                    label = self.field_labels[field["name"]]
                    if field.get("count") is not None:
                        lines.append(
                            f"  • {label}: stretches across {self._marked_sites(field['size'])}; its "
                            f"first site is {field['offset']} steps from the entrance, and each "
                            f"ordinary decoration covers "
                            f"{self._marked_sites(field.get('element_size') or 1)}.")
                    else:
                        lines.append(
                            f"  • {label}: covers {self._marked_sites(field['size'])}, beginning "
                            f"{field['offset']} steps from the entrance.")
        for function in self.model["functions"]:
            if self.style == "atlas":
                lines.extend(["", self.function_labels[function["name"]]])
            for group in self.groups(function["body"]):
                self.phase_counter += 1
                phase = f"Turn-{phase_numbers[self.phase_counter - 1]:02d}"
                relation = self._sequence_text(group, function["name"])
                if self.style == "atlas":
                    clauses = self._relation_clauses(relation)
                    if len(clauses) == 1:
                        lines.append(f"{phase} Festival move: {relation}.")
                    else:
                        lines.append(f"{phase} Festival ceremony:")
                        lines.extend(self._ceremony_lines(relation, indent="  ")[1:])
                else:
                    kinds = {statement.get("kind") for statement in group}
                    calls = {
                        node.get("name")
                        for statement in group
                        for node in self._walk_expressions(statement)
                        if node.get("kind") == "call"
                    }
                    if "scanf" in calls:
                        stem = "ORACLE"
                    elif "free" in calls:
                        stem = "RELEASE"
                    elif "if" in kinds:
                        stem = "GATE"
                    elif any(statement.get("kind") == "declare" for statement in group):
                        stem = "PAVILION"
                    else:
                        stem = "RULE"
                    scroll_name = f"{stem} SCROLL {self.phase_counter}"
                    if self.layout == "shuffled":
                        scroll_name = self._shuffled_scroll_name(self.phase_counter)
                    scroll_cards.append({
                        "phase": phase,
                        "scroll": scroll_name,
                        "flow": self.function_labels[function["name"]],
                        "function": function["name"],
                        "relation": relation,
                    })
                rows = _source_rows(group)
                ledger.append({
                    "phase": phase,
                    "function": function["name"],
                    "statement_ids": [row["statement_id"] for row in rows],
                    "source_moves": [row["source_move"] for row in rows],
                    "source_lines": [row["source_line"] for row in rows],
                    "ast_kinds": [row["ast_kind"] for row in rows],
                })

        if self.style == "disclosed-scrolls":
            flow_order = list(self.model["functions"])
            if self.layout == "shuffled":
                entry = [item for item in flow_order if item["name"] == "main"]
                auxiliaries = [item for item in flow_order if item["name"] != "main"]
                self._layout_rng("flow-headings").shuffle(auxiliaries)
                flow_order = entry + auxiliaries
            for function in flow_order:
                flow = self.function_labels[function["name"]]
                heading = ("FESTIVAL JOURNEY — route scrolls"
                           if function["name"] == "main" else flow)
                lines.extend(["", heading])
                for card in scroll_cards:
                    if card["function"] == function["name"]:
                        lines.append(
                            f"{card['phase']} Open {card['scroll']}; "
                            "if the journey continues, proceed to the next Turn.")
            detail_cards = list(scroll_cards)
            if self.layout == "shuffled":
                self._layout_rng("scroll-definitions").shuffle(detail_cards)
            for card in detail_cards:
                return_target = ("FESTIVAL JOURNEY" if card["function"] == "main"
                                 else "the calling journey")
                lines.extend([
                    "",
                    f"{card['scroll']} — {card['flow']}",
                ])
                lines.extend(self._ceremony_lines(card["relation"], indent="  "))
                lines.append(f"  Rejoin {return_target} if the journey is still underway.")

        card_legend = self._number_card_legend()
        pattern_plans = self._pattern_card_plans()
        if pattern_plans:
            lines.extend(["", *pattern_plans])
        if card_legend:
            lines.extend(["", *card_legend])
        lines.extend(["", *detailed_rules])

        lines = self._wrap_public_lines(lines)
        text = "\n".join(lines).rstrip() + "\n"
        source_statements = self.model.get("coverage", {}).get(
            "statements", sum(len(item["source_moves"]) for item in ledger))
        public_phases = len(ledger)
        manifest = {
            "format": "STATE-TRANSITION-GAME-1",
            "source_format": self.model["format"],
            "source_sha256": self.model["source_sha256"],
            "source_statements": source_statements,
            "public_phases": public_phases,
            "aggregation_ratio": (source_statements / public_phases if public_phases else 0),
            "many_to_one_phases": sum(len(item["source_moves"]) > 1 for item in ledger),
            "presentation_style": self.style,
            "presentation_layout": self.layout,
            "layout_seed": self.layout_seed,
            "phase_labels_permuted": self.layout == "shuffled",
            "scroll_definitions_shuffled": (
                self.layout == "shuffled" and self.style == "disclosed-scrolls"),
            "public_surface_normalization": {
                "enabled": True,
                **self.normalization_counts,
            },
            "public_semantic_projection": {
                "base_dsl_core_semantics": "unchanged",
                "integer_profile_mode": (
                    "explicit-pattern-cards" if self.number_profiles_needed
                    else "range-proved-ordinary-numbers"),
                "emitted_features": sorted(self.public_features),
                "ordered_conditions_rendered_as_paths": (
                    "ordered_condition" in self.public_features),
                "nonnegative_masks_rendered_as_circular_trails": (
                    "circular_trail" in self.public_features),
                "nonnegative_right_shifts_rendered_as_division": (
                    "division_shift" in self.public_features),
            },
            "literal_source_identifiers_public": False,
            "paths_searched": 0,
            "slices_computed": 0,
            "witnesses_generated": 0,
            "quest_mode": self.quest_mode,
            "public_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
        return text, manifest, ledger


def render(model: dict[str, Any], *, quest_mode: str = "first",
           style: str = "atlas", layout: str = "source",
           layout_seed: int | None = None) \
        -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    return StateTransitionRenderer(
        model, quest_mode=quest_mode, style=style,
        layout=layout, layout_seed=layout_seed).render()


def generate(model: dict[str, Any], public_path: Path, ledger_path: Path,
             *, quest_mode: str = "first", style: str = "atlas",
             layout: str = "source", layout_seed: int | None = None) -> dict[str, Any]:
    text, manifest, ledger = render(
        model, quest_mode=quest_mode, style=style,
        layout=layout, layout_seed=layout_seed)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.write_text(text, encoding="utf-8", newline="\n")
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8", newline="\n")
    surface_ledger_path = ledger_path.with_name("surface_abstraction_ledger.json")
    surface_ledger_path.write_text(json.dumps({
        "format": "PUZZLE-PRESENTATION-LEDGER-1",
        "source_sha256": model["source_sha256"],
        **manifest["public_semantic_projection"],
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return manifest
