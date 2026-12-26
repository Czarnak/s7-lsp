"""Tests for hover and go-to-definition on members (issue #42).

Covers members of user-defined types, function block instances, data blocks,
references, array elements and inline structures, in paths of any length.
"""

from __future__ import annotations

import pytest
from lsprotocol import types as lsp

from s7_lsp.features.completion import get_completions
from s7_lsp.features.definition import get_definition
from s7_lsp.features.hover import get_hover
from s7_lsp.features.symbols import get_document_symbols
from s7_lsp.features.utils import word_at_position
from s7_lsp.parsers.scl_parser import parse_scl
from s7_lsp.semantic.symbol_table import SymbolTable

_TYPES_URI = "file:///test/types.scl"
_CODE_URI = "file:///test/code.scl"

_TYPES = """\
TYPE "Motor"
   STRUCT
      speed : Int;
      gear : "Gear";
      limits : STRUCT
         high : Real;
         stages : Array[0..3] of STRUCT
            low : DInt;
         END_STRUCT;
      END_STRUCT;
   END_STRUCT;
END_TYPE

TYPE "Gear"
   STRUCT
      ratio : LReal;
      motors : Array[0..1] of "Motor";
   END_STRUCT;
END_TYPE

FUNCTION_BLOCK "Drive"
   VAR_INPUT
      main : "Motor";
   END_VAR
BEGIN
END_FUNCTION_BLOCK

DATA_BLOCK "PlantDB"
   VAR
      pump : "Motor";
   END_VAR
BEGIN
END_DATA_BLOCK

DATA_BLOCK "RecipeDB"
VERSION : 0.1
NON_RETAIN
   STRUCT
      level : Int;
   END_STRUCT;
BEGIN
END_DATA_BLOCK
"""

# "{}" is replaced by the expression under test, on line _EXPR_LINE.
_CODE = """\
FUNCTION "FC_Member" : Void
   VAR_INPUT
      motor : "Motor";
      gear : "Motor";
      ref : REF_TO "Motor";
      refs : Array[0..3] of REF_TO "Motor";
      list : Array[0..3, 0..3] of "Motor";
      drive : "Drive";
      data : STRUCT
         field : Word;
      END_STRUCT;
      "my motor" : "Motor";
   END_VAR
   VAR_TEMP
      i : Int;
      ratio : Bool;
   END_VAR
BEGIN
   #i := {};
END_FUNCTION
"""
_EXPR_LINE = 18


def _setup(expr: str):
    """Parse both files and put the cursor on the last name of *expr*."""
    source = _CODE.replace("{}", expr)
    table = SymbolTable()
    for uri, text in ((_TYPES_URI, _TYPES), (_CODE_URI, source)):
        parsed = parse_scl(text, uri)
        assert parsed.diagnostics == []
        table.add_from_document(uri, parsed.blocks)
    line = source.splitlines()[_EXPR_LINE]
    # Step over the ";" and the closing quote of a quoted member.
    cursor = lsp.Position(line=_EXPR_LINE, character=len(line.rstrip('";')) - 1)
    return parsed, cursor, source, table


def _hover_text(expr: str) -> str | None:
    hover = get_hover(*_setup(expr))
    return hover.contents.value if hover else None


@pytest.mark.parametrize(
    ("expr", "uri", "declaration", "type_name"),
    [
        # The two examples from the issue
        ("#motor.speed", _TYPES_URI, "speed : Int;", "INT"),
        ("#ref^.speed", _TYPES_URI, "speed : Int;", "INT"),
        # Longer paths
        ("#motor.gear.ratio", _TYPES_URI, "ratio : LReal;", "LREAL"),
        ("#drive.main.speed", _TYPES_URI, "speed : Int;", "INT"),
        ('"PlantDB".pump.gear.ratio', _TYPES_URI, "ratio : LReal;", "LREAL"),
        # Array elements, also in the middle and with an index of any form
        ("#list[1, 2].speed", _TYPES_URI, "speed : Int;", "INT"),
        ("#list[#i + 1, #list[0, 0].speed].speed", _TYPES_URI, "speed : Int;", "INT"),
        ('#list["PlantDB".pump.speed, 0].speed', _TYPES_URI, "speed : Int;", "INT"),
        ("#motor.gear.motors[0].speed", _TYPES_URI, "speed : Int;", "INT"),
        ("#refs[1]^.speed", _TYPES_URI, "speed : Int;", "INT"),
        # Inline structures
        ("#data.field", _CODE_URI, "field : Word;", "WORD"),
        ("#motor.limits.high", _TYPES_URI, "high : Real;", "REAL"),
        ("#motor.limits.stages[2].low", _TYPES_URI, "low : DInt;", "DINT"),
        # Other spellings of a name
        ("#MOTOR.Speed", _TYPES_URI, "speed : Int;", "INT"),
        ('#motor."speed"', _TYPES_URI, "speed : Int;", "INT"),
        ("#motor.#speed", _TYPES_URI, "speed : Int;", "INT"),
        ('#"my motor".speed', _TYPES_URI, "speed : Int;", "INT"),
        # A local variable wins over the type of the same name ("Gear")
        ("#gear.speed", _TYPES_URI, "speed : Int;", "INT"),
    ],
)
def test_member_resolves(expr, uri, declaration, type_name):
    name = declaration.split()[0]
    assert _hover_text(expr) == f"**{name}** : {type_name} (STRUCT field)"

    document, cursor, source, table = _setup(expr)
    location = get_definition(document, cursor, source, table)
    assert location is not None
    assert location.uri == uri
    target = (_TYPES if uri == _TYPES_URI else source).splitlines()[location.range.start.line]
    assert target.strip() == declaration


def test_member_of_block_keeps_its_section():
    assert _hover_text("#drive.main") == "**#main** : Motor (VAR_INPUT)"


@pytest.mark.parametrize(
    "expr",
    [
        "#motor.unknown",
        "#motor.speed.unknown",
        "#motor.ratio",  # "ratio" exists as a local variable, but not in "Motor"
        "#motor.time",  # not the built-in type TIME
        "#gear.ratio",  # "ratio" is in the type "Gear", but #gear is a "Motor"
        '"PlantDB".unknown.speed',
        '"motor".speed.high',
    ],
)
def test_unknown_member_gives_nothing(expr):
    document, cursor, source, table = _setup(expr)
    assert get_hover(document, cursor, source, table) is None
    assert get_definition(document, cursor, source, table) is None


@pytest.mark.parametrize("expr", ["#list[1].i", "#list[#i"])
def test_index_is_not_part_of_the_path(expr):
    """The path before a name skips an index, and stops at an open bracket."""
    info = word_at_position(expr, 0, len(expr) - 1)
    assert info is not None
    assert info.chain == (["#list", "i"] if "]" in expr else ["#i"])


def test_completion_offers_type_fields():
    document, _, source, table = _setup("#motor.speed")
    dot = source.splitlines()[_EXPR_LINE].index(".")
    items = get_completions(document, lsp.Position(_EXPR_LINE, dot + 1), source, table).items
    assert [item.label for item in items] == ["speed", "gear", "limits"]


def test_outline_shows_type_and_structure_fields():
    motor = get_document_symbols(parse_scl(_TYPES, _TYPES_URI))[0]
    assert [child.name for child in motor.children] == ["speed", "gear", "limits"]
    limits = motor.children[2]
    assert [child.name for child in limits.children] == ["high", "stages"]
    assert [child.name for child in limits.children[1].children] == ["low"]


def test_outline_shows_fields_of_data_block_struct():
    recipe = get_document_symbols(parse_scl(_TYPES, _TYPES_URI))[-1]
    assert recipe.name == "RecipeDB"
    assert [field.name for field in recipe.children[0].children] == ["level"]


def test_data_block_with_struct_acts_like_one_with_var():
    """Issue #52: the same features work when the fields stand in a STRUCT."""
    document, cursor, source, table = _setup('"RecipeDB".level')
    hover = get_hover(document, cursor, source, table)
    assert hover is not None and "level** : INT" in hover.contents.value
    location = get_definition(document, cursor, source, table)
    assert location is not None and location.uri == _TYPES_URI
    assert _TYPES.splitlines()[location.range.start.line].strip() == "level : Int;"

    dot = source.splitlines()[_EXPR_LINE].index(".")
    items = get_completions(document, lsp.Position(_EXPR_LINE, dot + 1), source, table).items
    assert [item.label for item in items] == ["level"]
