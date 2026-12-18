"""Tiny boolean DSL for overlay conditions.

Grammar (everything JSON-serializable):

    expr   := {"all": [expr, …]}
            | {"any": [expr, …]}
            | {"not": expr}
            | leaf
    leaf   := {"field": "<dot.path>", "op": "<operator>", "value": <any>}
    op     := "eq" | "ne" | "gte" | "lte" | "gt" | "lt"
            | "in" | "not_in" | "contains" | "not_contains"
            | "truthy" | "falsy" | "matches"

Field paths are looked up in the context dict produced by
``build_render_context``. Unknown fields evaluate to ``None``. Missing
context keys never raise so a template can opt-in to new fields without
breaking old items.
"""

from __future__ import annotations

import operator
import re
from functools import lru_cache
from typing import Any

# Template ``matches`` patterns are admin-authored but still untrusted input.
_MAX_REGEX_PATTERN_LENGTH = 256  # reject implausibly long patterns
_MAX_REGEX_INPUT_LENGTH = 4096  # cap the string we search to bound cost
_REGEX_CACHE_MAXSIZE = 256  # LRU bound so distinct patterns can't grow memory

# Reject a quantifier applied to a group that itself contains a quantifier —
# the classic catastrophic-backtracking shape, e.g. "(a+)+" / "(a*)*".
_NESTED_QUANTIFIER_RE = re.compile(r"\([^()]*[+*{][^()]*\)[+*{]")

_NUMERIC_OPS = {"gte": operator.ge, "lte": operator.le, "gt": operator.gt, "lt": operator.lt}


@lru_cache(maxsize=_REGEX_CACHE_MAXSIZE)
def _compiled_pattern(expected: str) -> re.Pattern | None:
    if _NESTED_QUANTIFIER_RE.search(expected):
        return None
    try:
        return re.compile(expected, re.IGNORECASE)
    except re.error:
        return None


def _matches(actual, expected) -> bool:
    if not isinstance(actual, str) or not isinstance(expected, str):
        return False
    # Reject oversized keys before the cache retains them.
    if len(expected) > _MAX_REGEX_PATTERN_LENGTH:
        return False
    pattern = _compiled_pattern(expected)
    return bool(pattern and pattern.search(actual[:_MAX_REGEX_INPUT_LENGTH]))


def evaluate_condition(
    expression: dict | None, context: dict[str, Any]
) -> bool:
    """Evaluate ``expression`` against ``context``. Empty → True."""
    if not expression:
        return True
    if "all" in expression:
        return all(
            evaluate_condition(child, context) for child in expression["all"]
        )
    if "any" in expression:
        children = expression["any"] or []
        if not children:
            return False
        return any(evaluate_condition(child, context) for child in children)
    if "not" in expression:
        return not evaluate_condition(expression["not"], context)
    return _evaluate_leaf(expression, context)


def _evaluate_leaf(leaf: dict, context: dict[str, Any]) -> bool:
    field = leaf.get("field")
    op = leaf.get("op", "eq")
    expected = leaf.get("value")
    actual = context.get(field) if field else None

    if op == "truthy":
        return bool(actual)
    if op == "falsy":
        return not bool(actual)
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if isinstance(op, str) and op in _NUMERIC_OPS:
        return _coerce_numeric_compare(actual, expected, _NUMERIC_OPS[op])
    if op in ("in", "not_in"):
        return _coerce_in(actual, expected, invert=op == "not_in")
    if op in ("contains", "not_contains"):
        return _coerce_contains(actual, expected, invert=op == "not_contains")
    if op == "matches":
        return _matches(actual, expected)
    return False


def _coerce_numeric_compare(
    actual: Any, expected: Any, fn
) -> bool:
    try:
        a = float(actual)
        b = float(expected)
    except (TypeError, ValueError):
        return False
    return fn(a, b)


def _coerce_in(actual: Any, expected: Any, *, invert: bool) -> bool:
    """`actual in expected` with friendly list-vs-scalar handling."""
    if expected is None:
        return invert
    if isinstance(expected, (list, tuple, set)):
        haystack = {_lc(v) for v in expected}
    elif isinstance(expected, str):
        haystack = {_lc(expected)}
    else:
        haystack = {expected}
    needles: set
    if isinstance(actual, (list, tuple, set)):
        needles = {_lc(v) for v in actual}
        hit = bool(needles & haystack)
    else:
        hit = _lc(actual) in haystack
    return (not hit) if invert else hit


def _coerce_contains(
    actual: Any, expected: Any, *, invert: bool
) -> bool:
    """`expected in actual` — symmetric helper for "field includes value"."""
    if actual is None:
        return invert
    if isinstance(actual, (list, tuple, set)):
        hit = _lc(expected) in {_lc(v) for v in actual}
    elif isinstance(actual, str) and isinstance(expected, str):
        hit = expected.lower() in actual.lower()
    else:
        hit = actual == expected
    return (not hit) if invert else hit


def _lc(value: Any) -> Any:
    return value.lower() if isinstance(value, str) else value
