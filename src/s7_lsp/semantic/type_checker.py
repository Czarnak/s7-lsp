"""Type checking and inference for SCL — STUB (Phase 2).

Will provide:
- Expression type inference
- Assignment compatibility checking
- Function parameter type validation
- Implicit conversion warnings (e.g., REAL assigned to INT)
"""

from __future__ import annotations

# S7 type compatibility matrix — which types can be assigned to which.
# Phase 2 will use this for diagnostics.
NUMERIC_TYPES = frozenset(
    {
        "BOOL",
        "SINT",
        "USINT",
        "INT",
        "UINT",
        "DINT",
        "UDINT",
        "LINT",
        "ULINT",
        "REAL",
        "LREAL",
        "BYTE",
        "WORD",
        "DWORD",
        "LWORD",
    }
)

TIME_TYPES = frozenset(
    {
        "TIME",
        "LTIME",
        "TIME_OF_DAY",
        "LTIME_OF_DAY",
        "DATE",
        "LDATE",
        "DATE_AND_TIME",
        "LDATE_AND_TIME",
    }
)

STRING_TYPES = frozenset({"CHAR", "WCHAR", "STRING", "WSTRING"})

# String types that may declare a maximum length, e.g. STRING[20].
SIZED_STRING_TYPES = frozenset({"STRING", "WSTRING"})

ALL_BUILTIN_TYPES = NUMERIC_TYPES | TIME_TYPES | STRING_TYPES


def is_builtin_type(type_name: str) -> bool:
    """Check if a type name is a built-in S7 type.

    A length suffix is accepted on the string types only: ``STRING[20]`` is
    built-in, ``INT[20]`` is not.
    """
    base, bracket, _ = type_name.upper().partition("[")
    if bracket:
        return base in SIZED_STRING_TYPES
    return base in ALL_BUILTIN_TYPES
