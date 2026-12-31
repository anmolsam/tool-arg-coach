"""Deterministic hints built only from field names and contract constraints."""

from collections.abc import Iterable

from ._json import encode
from .contracts import Schema


def _distance(left: str, right: str) -> int:
    """Levenshtein distance capped at 3. Only the width-two band can qualify."""
    if left == right:
        return 0
    if abs(len(left) - len(right)) > 2:
        return 3
    previous = {j: j for j in range(min(2, len(right)) + 1)}
    for i, char in enumerate(left, 1):
        row = {0: i} if i <= 2 else {}
        for j in range(max(1, i - 2), min(len(right), i + 2) + 1):
            row[j] = min(
                previous.get(j, 3) + 1,
                row.get(j - 1, 3) + 1,
                previous.get(j - 1, 3) + (char != right[j - 1]),
            )
        if min(row.values()) > 2:
            return 3
        previous = row
    return min(previous[len(right)], 3)


def unexpected(name: str, absent: Iterable[str]) -> str:
    folded = name.casefold()
    best = 3
    suggestion = None
    for candidate in absent:
        distance = _distance(folded, candidate.casefold())
        if distance < best:
            best, suggestion = distance, candidate
        elif distance == best:
            suggestion = None
    if suggestion is not None:
        return f"Rename this field to {encode(suggestion)}."
    return "Remove this unexpected field."


def missing(schema: Schema) -> str:
    kind = f" (type {schema['type']})" if "type" in schema else ""
    return f"Provide the required field{kind}. {schema.get('description', '')}".rstrip()


def bound(keyword: str, limit: int | float) -> str:
    subject = {
        "minimum": "value",
        "maximum": "value",
        "minLength": "string length",
        "maxLength": "string length",
        "minItems": "item count",
        "maxItems": "item count",
    }[keyword]
    operator = ">=" if keyword.startswith("min") else "<="
    return f"Use {subject} {operator} {encode(limit)} ({keyword})."
