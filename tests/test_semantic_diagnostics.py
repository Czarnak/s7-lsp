"""Tests for semantic diagnostics.

Covers:
- Duplicate variable declarations within a block → Warning
- Variable typed as unknown UDT (not built-in, not in symbol table) → Warning
- #undeclaredVar usage inside a block → Error
- Assignment to VAR_INPUT variable inside FB → Error
- No semantic diagnostics when there are parser errors
- Built-in types do not trigger undeclared type warnings
"""

from __future__ import annotations

import pytest

from s7_lsp.ast_nodes import (
    BlockDeclaration,
    BlockKind,
    Diagnostic,
    ParsedDocument,
    Position,
    Range,
    VarDeclaration,
    VarSection,
    VarSectionKind,
)
from s7_lsp.parsers.scl_parser import parse_scl
from s7_lsp.semantic.semantic_diagnostics import get_semantic_diagnostics
from s7_lsp.semantic.symbol_table import SymbolTable

# ─── Helpers ──────────────────────────────────────────────────

_TEST_URI = "file:///test/semantic.scl"


def _make_range(start_line: int = 0, end_line: int = 0) -> Range:
    return Range(
        start=Position(line=start_line, character=0),
        end=Position(line=end_line, character=0),
    )


def _make_var_decl(
    name: str,
    type_name: str,
    section_kind: VarSectionKind = VarSectionKind.VAR,
    line: int = 0,
) -> VarDeclaration:
    r = _make_range(line, line)
    return VarDeclaration(
        name=name,
        type_name=type_name,
        section_kind=section_kind,
        range=r,
    )


def _empty_doc(source: str = "", blocks: list | None = None) -> ParsedDocument:
    """Create a ParsedDocument with no parse errors."""
    return ParsedDocument(
        uri=_TEST_URI,
        source=source,
        blocks=blocks or [],
        diagnostics=[],
    )


def _error_doc(source: str = "") -> ParsedDocument:
    """Create a ParsedDocument that has a parse Error diagnostic."""
    diag = Diagnostic(
        message="Syntax error",
        range=_make_range(),
        severity=1,
    )
    return ParsedDocument(
        uri=_TEST_URI,
        source=source,
        blocks=[],
        diagnostics=[diag],
    )


# ─── Fixtures ─────────────────────────────────────────────────


@pytest.fixture
def empty_symbol_table() -> SymbolTable:
    return SymbolTable()


@pytest.fixture
def symbol_table_with_motor_fb() -> SymbolTable:
    """Symbol table that has a 'MotorControl' FUNCTION_BLOCK registered."""
    source = """\
FUNCTION_BLOCK "MotorControl"
VAR_INPUT
    Enable : BOOL;
END_VAR
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _TEST_URI)
    st = SymbolTable()
    st.add_from_document(_TEST_URI, doc.blocks)
    return st


# ─── Check 1: Duplicate variable declarations ──────────────────


class TestDuplicateDeclarations:
    def test_duplicate_in_same_section_reports_warning(
        self, empty_symbol_table: SymbolTable
    ) -> None:
        """Two vars with the same name in the same section → Warning on second."""
        section = VarSection(
            kind=VarSectionKind.VAR,
            declarations=[
                _make_var_decl("Speed", "INT", VarSectionKind.VAR, line=1),
                _make_var_decl("Speed", "REAL", VarSectionKind.VAR, line=2),
            ],
            range=_make_range(0, 3),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="TestFB",
            var_sections=[section],
            range=_make_range(0, 10),
        )
        doc = _empty_doc(blocks=[block])
        diags = get_semantic_diagnostics(doc, empty_symbol_table)

        assert len(diags) == 1
        assert diags[0].severity == 2  # Warning
        assert "Speed" in diags[0].message
        assert "duplicate" in diags[0].message.lower() or "Duplicate" in diags[0].message

    def test_duplicate_across_sections_reports_warning(
        self, empty_symbol_table: SymbolTable
    ) -> None:
        """Same name declared in different VAR sections → Warning on the second."""
        section_input = VarSection(
            kind=VarSectionKind.VAR_INPUT,
            declarations=[_make_var_decl("Enable", "BOOL", VarSectionKind.VAR_INPUT, line=1)],
            range=_make_range(0, 2),
        )
        section_output = VarSection(
            kind=VarSectionKind.VAR_OUTPUT,
            declarations=[_make_var_decl("Enable", "BOOL", VarSectionKind.VAR_OUTPUT, line=3)],
            range=_make_range(2, 4),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="TestFB",
            var_sections=[section_input, section_output],
            range=_make_range(0, 10),
        )
        doc = _empty_doc(blocks=[block])
        diags = get_semantic_diagnostics(doc, empty_symbol_table)

        assert len(diags) == 1
        assert diags[0].severity == 2  # Warning

    def test_duplicate_case_insensitive(self, empty_symbol_table: SymbolTable) -> None:
        """Duplicate check is case-insensitive: 'speed' and 'SPEED' are duplicates."""
        section = VarSection(
            kind=VarSectionKind.VAR,
            declarations=[
                _make_var_decl("speed", "INT", VarSectionKind.VAR, line=1),
                _make_var_decl("SPEED", "INT", VarSectionKind.VAR, line=2),
            ],
            range=_make_range(0, 3),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="TestFB",
            var_sections=[section],
            range=_make_range(0, 10),
        )
        doc = _empty_doc(blocks=[block])
        diags = get_semantic_diagnostics(doc, empty_symbol_table)

        assert len(diags) == 1
        assert diags[0].severity == 2

    def test_no_duplicate_distinct_names(self, empty_symbol_table: SymbolTable) -> None:
        """Distinct variable names produce no duplicate warning."""
        section = VarSection(
            kind=VarSectionKind.VAR,
            declarations=[
                _make_var_decl("Speed", "INT", VarSectionKind.VAR, line=1),
                _make_var_decl("Enable", "BOOL", VarSectionKind.VAR, line=2),
            ],
            range=_make_range(0, 3),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="TestFB",
            var_sections=[section],
            range=_make_range(0, 10),
        )
        doc = _empty_doc(blocks=[block])
        diags = get_semantic_diagnostics(doc, empty_symbol_table)

        assert not any(d.severity == 2 and "Duplicate" in d.message for d in diags)


# ─── Check 2: Unknown type/UDT references ─────────────────────


class TestUndeclaredTypeReferences:
    def test_unknown_udt_reports_warning(self, empty_symbol_table: SymbolTable) -> None:
        """A variable with type 'UnknownType' (not built-in, not in ST) → Warning."""
        section = VarSection(
            kind=VarSectionKind.VAR,
            declarations=[_make_var_decl("Motor", "UnknownType", VarSectionKind.VAR, line=1)],
            range=_make_range(0, 2),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="TestFB",
            var_sections=[section],
            range=_make_range(0, 5),
        )
        doc = _empty_doc(blocks=[block])
        diags = get_semantic_diagnostics(doc, empty_symbol_table)

        assert len(diags) == 1
        assert diags[0].severity == 2  # Warning
        assert "UnknownType" in diags[0].message

    def test_builtin_type_no_warning(self, empty_symbol_table: SymbolTable) -> None:
        """Variables typed as built-in types produce no Unknown type warning."""
        builtin_types = ["INT", "BOOL", "REAL", "DINT", "TIME", "STRING", "CHAR"]
        declarations = [
            _make_var_decl(f"Var{i}", t, VarSectionKind.VAR, line=i)
            for i, t in enumerate(builtin_types)
        ]
        section = VarSection(
            kind=VarSectionKind.VAR,
            declarations=declarations,
            range=_make_range(0, len(declarations) + 1),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="TestFB",
            var_sections=[section],
            range=_make_range(0, 20),
        )
        doc = _empty_doc(blocks=[block])
        diags = get_semantic_diagnostics(doc, empty_symbol_table)

        type_warnings = [d for d in diags if d.severity == 2 and "Unknown type" in d.message]
        assert not type_warnings

    @pytest.mark.parametrize(
        "type_name",
        [
            *("Tod", "LTod", "DT", "LDT", "DTL", "S5Time"),
            *("Variant", "Any", "Pointer", "DB_ANY"),
            *("Timer", "Counter", "Block_FB"),
            *("TON", "TOF", "TP", "TONR", "TON_TIME", "TONR_LTIME"),
            *("CTU", "CTD", "CTUD", "CTU_INT", "CTUD_ULINT"),
            *("R_TRIG", "F_TRIG"),
            *("IEC_TIMER", "IEC_LTIMER", "IEC_COUNTER", "IEC_UDCOUNTER"),
            *("HW_IO", "HW_SUBMODULE", "OB_CYCLIC", "CONN_OUC"),
            *("ERROR_STRUCT", "TADDR_Param", "TCON_IP_v4"),
        ],
    )
    def test_system_type_no_warning(self, type_name: str, empty_symbol_table: SymbolTable) -> None:
        """Types supplied by the CPU are never looked up as workspace blocks (issue #25)."""
        source = f"""\
FUNCTION_BLOCK "FB_Types"
VAR
    x : {type_name};
END_VAR
BEGIN
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        assert doc.diagnostics == []
        assert get_semantic_diagnostics(doc, empty_symbol_table) == []

    @pytest.mark.parametrize(
        "type_name", ["TON_Motor", "DTL2", "MyTimer", "IEC_Station", "CTU_REAL", "HW_Pump"]
    )
    def test_system_type_lookalike_still_reported(
        self, type_name: str, empty_symbol_table: SymbolTable
    ) -> None:
        """Catches: matching system types by prefix, which would hide missing blocks."""
        source = f"""\
FUNCTION_BLOCK "FB_Types"
VAR
    x : {type_name};
END_VAR
BEGIN
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        messages = [d.message for d in get_semantic_diagnostics(doc, empty_symbol_table)]
        assert messages == [f"Unknown type '{type_name}' for variable 'x' in block 'FB_Types'"]

    def test_known_block_type_no_warning(self, symbol_table_with_motor_fb: SymbolTable) -> None:
        """A variable typed as a registered block (e.g. FB instance) → no Warning."""
        section = VarSection(
            kind=VarSectionKind.VAR,
            declarations=[_make_var_decl("MyMotor", "MotorControl", VarSectionKind.VAR, line=1)],
            range=_make_range(0, 2),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="CallerFB",
            var_sections=[section],
            range=_make_range(0, 5),
        )
        doc = _empty_doc(blocks=[block])
        diags = get_semantic_diagnostics(doc, symbol_table_with_motor_fb)

        type_warnings = [d for d in diags if "Unknown type" in d.message]
        assert not type_warnings

    @pytest.mark.parametrize(
        "type_ref",
        ["String[20]", "WString[5]", "string [ 20 ]", 'String["MAX_LEN"]', "String[MAX + 1]"],
    )
    def test_sized_string_no_warning(self, type_ref: str, empty_symbol_table: SymbolTable) -> None:
        """A STRING/WSTRING with a length is as built-in as one without (issue #4)."""
        source = f"""\
FUNCTION_BLOCK "FB_Str"
VAR
    name : {type_ref};
END_VAR
BEGIN
    #name := 'abc';
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        assert doc.diagnostics == []
        assert get_semantic_diagnostics(doc, empty_symbol_table) == []

    @pytest.mark.parametrize("type_name", ["INT[5]", "CHAR[3]", "StringHelper", "Nope[1]"])
    def test_length_suffix_only_accepted_on_strings(
        self, type_name: str, empty_symbol_table: SymbolTable
    ) -> None:
        """Only STRING/WSTRING take a length; look-alike names stay unknown."""
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="FB_Str",
            var_sections=[
                VarSection(
                    kind=VarSectionKind.VAR,
                    declarations=[_make_var_decl("x", type_name)],
                    range=_make_range(),
                )
            ],
            range=_make_range(),
        )
        diags = get_semantic_diagnostics(_empty_doc(blocks=[block]), empty_symbol_table)
        assert [d.message for d in diags] == [
            f"Unknown type '{type_name}' for variable 'x' in block 'FB_Str'"
        ]

    @pytest.mark.parametrize(
        ("type_ref", "unknown"),
        [
            ("REF_TO Int", None),
            ("REF_TO String", None),
            ('REF_TO "MotorControl"', None),
            ("REF_TO Array[*] of Int", None),
            ('REF_TO "Nope"', "Nope"),
        ],
    )
    def test_reference_checks_referenced_type(
        self, type_ref: str, unknown: str | None, symbol_table_with_motor_fb: SymbolTable
    ) -> None:
        """REF_TO itself is never unknown; the type it points to can be (issue #6)."""
        source = f"""\
FUNCTION "FC_Ref" : Void
VAR_IN_OUT
    p : {type_ref};
END_VAR
BEGIN
    ;
END_FUNCTION
"""
        doc = parse_scl(source, _TEST_URI)
        assert doc.diagnostics == []
        messages = [d.message for d in get_semantic_diagnostics(doc, symbol_table_with_motor_fb)]
        expected = [f"Unknown type '{unknown}' for variable 'p' in block 'FC_Ref'"]
        assert messages == (expected if unknown else [])

    @pytest.mark.parametrize(
        ("type_ref", "unknown"),
        [
            ('Array[0..3] of "Nope"', "Nope"),
            ('Array[0..1] of Array[0..1] of "Nope"', "Nope"),
            ('Array[0..1] of REF_TO "Nope"', "Nope"),
            ('REF_TO Array[*] of "Nope"', "Nope"),
            ("Array[0..1] of _.Button", "_.Button"),
            # Names that only start like a structural type
            ("ArrayData", "ArrayData"),
            ('"StructFoo"', "StructFoo"),
            ("Array[0..1] of StructFoo", "StructFoo"),
            # Known element types
            ('Array[0..3] of "MotorControl"', None),
            ("Array[0..3] of DTL", None),
            ("Array[0..3] of TON", None),
            ("Array[0..3] of String[20]", None),
            ("Array[0..1] of Struct a : Int; END_STRUCT", None),
            ("REF_TO Struct a : Int; END_STRUCT", None),
        ],
    )
    def test_array_checks_element_type(
        self, type_ref: str, unknown: str | None, symbol_table_with_motor_fb: SymbolTable
    ) -> None:
        """An array is as known as the type of its elements (issue #26)."""
        source = f"""\
FUNCTION_BLOCK "FB_Array"
VAR
    single : "Nope";
    many : {type_ref};
END_VAR
BEGIN
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        assert doc.diagnostics == []
        messages = [d.message for d in get_semantic_diagnostics(doc, symbol_table_with_motor_fb)]
        expected = ["Unknown type 'Nope' for variable 'single' in block 'FB_Array'"]
        if unknown:
            expected.append(f"Unknown type '{unknown}' for variable 'many' in block 'FB_Array'")
        assert messages == expected

    def test_struct_field_types_are_checked(self, symbol_table_with_motor_fb: SymbolTable) -> None:
        """Fields of an inline STRUCT are checked at any depth (issue #44)."""
        source = """\
FUNCTION_BLOCK "FB_Struct"
VAR
    data : STRUCT
        field : "Nope";
        known : "MotorControl";
        number : Int;
        deep : STRUCT
            x, y : Array[0..1] of "Nope";
        END_STRUCT;
    END_STRUCT;
    list : Array[0..3] of STRUCT
        item : "Nope";
    END_STRUCT;
    ref : REF_TO STRUCT
        target : "Nope";
    END_STRUCT;
END_VAR
BEGIN
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        assert doc.diagnostics == []
        diags = get_semantic_diagnostics(doc, symbol_table_with_motor_fb)
        assert [(d.range.start.line, d.message) for d in diags] == [
            (line, f"Unknown type 'Nope' for variable '{path}' in block 'FB_Struct'")
            for line, path in [
                (3, "data.field"),
                (7, "data.deep.x"),
                (7, "data.deep.y"),
                (11, "list.item"),
                (14, "ref.target"),
            ]
        ]

    def test_type_field_types_are_checked(self, symbol_table_with_motor_fb: SymbolTable) -> None:
        """Fields of a TYPE are checked like variables (issue #44)."""
        source = """\
TYPE "Line"
STRUCT
    motor : "MotorControl";
    single : "Nope";
    nested : STRUCT
        inner : "Nope";
    END_STRUCT;
END_STRUCT;
END_TYPE
"""
        doc = parse_scl(source, _TEST_URI)
        assert doc.diagnostics == []
        diags = get_semantic_diagnostics(doc, symbol_table_with_motor_fb)
        assert [(d.range.start.line, d.message) for d in diags] == [
            (3, "Unknown type 'Nope' for variable 'single' in block 'Line'"),
            (5, "Unknown type 'Nope' for variable 'nested.inner' in block 'Line'"),
        ]

    def test_array_type_skipped(self, empty_symbol_table: SymbolTable) -> None:
        """ARRAY types are structural — no Unknown type warning."""
        section = VarSection(
            kind=VarSectionKind.VAR,
            declarations=[_make_var_decl("Data", "ARRAY OF INT", VarSectionKind.VAR, line=1)],
            range=_make_range(0, 2),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="TestFB",
            var_sections=[section],
            range=_make_range(0, 5),
        )
        doc = _empty_doc(blocks=[block])
        diags = get_semantic_diagnostics(doc, empty_symbol_table)

        type_warnings = [d for d in diags if "Unknown type" in d.message]
        assert not type_warnings

    def test_struct_type_skipped(self, empty_symbol_table: SymbolTable) -> None:
        """STRUCT types are structural — no Unknown type warning."""
        section = VarSection(
            kind=VarSectionKind.VAR,
            declarations=[_make_var_decl("Data", "STRUCT", VarSectionKind.VAR, line=1)],
            range=_make_range(0, 2),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="TestFB",
            var_sections=[section],
            range=_make_range(0, 5),
        )
        doc = _empty_doc(blocks=[block])
        diags = get_semantic_diagnostics(doc, empty_symbol_table)

        type_warnings = [d for d in diags if "Unknown type" in d.message]
        assert not type_warnings


# ─── Check 3: Undeclared #variable usage ──────────────────────


class TestUndeclaredVariableUsage:
    def test_undeclared_hash_var_reports_error(self, empty_symbol_table: SymbolTable) -> None:
        """A #variable in the body not declared in any VAR section → Error."""
        source = """\
FUNCTION_BLOCK "TestFB"
VAR
    Speed : INT;
END_VAR
    #Speed := 10;
    #UndeclaredVar := 5;
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        if doc.diagnostics:
            pytest.skip("Parser produced errors; cannot test semantic check")

        st = SymbolTable()
        st.add_from_document(_TEST_URI, doc.blocks)
        diags = get_semantic_diagnostics(doc, st)

        error_diags = [d for d in diags if d.severity == 1 and "UndeclaredVar" in d.message]
        assert len(error_diags) >= 1

    def test_declared_hash_var_no_error(self, empty_symbol_table: SymbolTable) -> None:
        """A #variable that IS declared produces no undeclared error."""
        source = """\
FUNCTION_BLOCK "TestFB"
VAR_INPUT
    Enable : BOOL;
END_VAR
VAR
    Speed : INT;
END_VAR
    IF #Enable THEN
        #Speed := 10;
    END_IF;
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        if doc.diagnostics:
            pytest.skip("Parser produced errors; cannot test semantic check")

        st = SymbolTable()
        st.add_from_document(_TEST_URI, doc.blocks)
        diags = get_semantic_diagnostics(doc, st)

        error_diags = [d for d in diags if d.severity == 1 and "Undeclared variable" in d.message]
        assert not error_diags

    def test_declared_hash_var_with_umlaut_no_error(self, empty_symbol_table: SymbolTable) -> None:
        """A declared #variable whose name contains a German umlaut produces no
        undeclared error. TIA Portal permits umlauts (ä/ö/ü/ß) in identifiers,
        and real exported SCL code uses them routinely."""
        source = """\
FUNCTION_BLOCK "TestFB"
VAR
    Ballenlänge : REAL;
    Lagerbrücke_Position : REAL;
END_VAR
    #Ballenlänge := 1.0;
    #Lagerbrücke_Position := 2.0;
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        if doc.diagnostics:
            pytest.skip("Parser produced errors; cannot test semantic check")

        st = SymbolTable()
        st.add_from_document(_TEST_URI, doc.blocks)
        diags = get_semantic_diagnostics(doc, st)

        error_diags = [d for d in diags if d.severity == 1 and "Undeclared variable" in d.message]
        assert not error_diags

    def test_based_literal_digits_are_not_variables(self, empty_symbol_table: SymbolTable) -> None:
        """The digits of 16#FF or WORD#16#ABCD are not #variables."""
        source = """\
FUNCTION_BLOCK "TestFB"
VAR
    Mask : WORD;
END_VAR
    #Mask := 16#FF;
    #Mask := WORD#16#ABCD;
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        assert doc.diagnostics == []

        st = SymbolTable()
        st.add_from_document(_TEST_URI, doc.blocks)
        diags = get_semantic_diagnostics(doc, st)

        error_diags = [d for d in diags if d.severity == 1 and "Undeclared variable" in d.message]
        assert not error_diags

    def test_undeclared_var_error_severity(self, empty_symbol_table: SymbolTable) -> None:
        """Undeclared variable usage is reported as Error (severity 1), not Warning."""
        source = """\
FUNCTION_BLOCK "TestFB"
VAR
    Speed : INT;
END_VAR
    #Ghost := 99;
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        if doc.diagnostics:
            pytest.skip("Parser produced errors; cannot test semantic check")

        st = SymbolTable()
        st.add_from_document(_TEST_URI, doc.blocks)
        diags = get_semantic_diagnostics(doc, st)

        ghost_errors = [d for d in diags if d.severity == 1 and "Ghost" in d.message]
        assert len(ghost_errors) >= 1


# ─── Check 4: Assignment to VAR_INPUT inside FB ───────────────


class TestVarInputAssignment:
    def test_assignment_to_var_input_in_fb_reports_error(
        self, empty_symbol_table: SymbolTable
    ) -> None:
        """Assigning to a VAR_INPUT variable inside a FUNCTION_BLOCK → Error."""
        source = """\
FUNCTION_BLOCK "TestFB"
VAR_INPUT
    Enable : BOOL;
    Speed : INT;
END_VAR
    #Enable := FALSE;
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        if doc.diagnostics:
            pytest.skip("Parser produced errors; cannot test semantic check")

        st = SymbolTable()
        st.add_from_document(_TEST_URI, doc.blocks)
        diags = get_semantic_diagnostics(doc, st)

        errors = [
            d
            for d in diags
            if d.severity == 1 and "VAR_INPUT" in d.message and "Enable" in d.message
        ]
        assert len(errors) >= 1

    def test_assignment_to_var_output_in_fb_no_error(self, empty_symbol_table: SymbolTable) -> None:
        """Assigning to a VAR_OUTPUT variable inside a FB is allowed — no Error."""
        source = """\
FUNCTION_BLOCK "TestFB"
VAR_OUTPUT
    Running : BOOL;
END_VAR
    #Running := TRUE;
END_FUNCTION_BLOCK
"""
        doc = parse_scl(source, _TEST_URI)
        if doc.diagnostics:
            pytest.skip("Parser produced errors; cannot test semantic check")

        st = SymbolTable()
        st.add_from_document(_TEST_URI, doc.blocks)
        diags = get_semantic_diagnostics(doc, st)

        var_input_errors = [d for d in diags if d.severity == 1 and "VAR_INPUT" in d.message]
        assert not var_input_errors

    def test_assignment_to_var_input_in_fc_no_error(self, empty_symbol_table: SymbolTable) -> None:
        """VAR_INPUT assignment check only applies to FUNCTION_BLOCK, not FUNCTION."""
        source = """\
FUNCTION "TestFC" : INT
VAR_INPUT
    Value : INT;
END_VAR
    #Value := 42;
    "TestFC" := #Value;
END_FUNCTION
"""
        doc = parse_scl(source, _TEST_URI)
        if doc.diagnostics:
            pytest.skip("Parser produced errors; cannot test semantic check")

        st = SymbolTable()
        st.add_from_document(_TEST_URI, doc.blocks)
        diags = get_semantic_diagnostics(doc, st)

        var_input_errors = [d for d in diags if d.severity == 1 and "VAR_INPUT" in d.message]
        assert not var_input_errors


# ─── Guard: no semantic diagnostics on parse error ─────────────


class TestNoSemanticDiagsOnParseError:
    def test_parser_error_suppresses_semantic_checks(self, empty_symbol_table: SymbolTable) -> None:
        """When doc has a parse Error diagnostic, semantic checks are skipped."""
        doc = _error_doc(source="#UndeclaredVar := 5;")
        diags = get_semantic_diagnostics(doc, empty_symbol_table)
        assert diags == []

    def test_warning_only_doc_does_not_suppress_semantic_checks(
        self, empty_symbol_table: SymbolTable
    ) -> None:
        """A Warning-severity parse diagnostic does NOT block semantic analysis."""
        warn_diag = Diagnostic(
            message="Some warning",
            range=_make_range(),
            severity=2,  # Warning
        )
        section = VarSection(
            kind=VarSectionKind.VAR,
            declarations=[
                _make_var_decl("Speed", "INT", VarSectionKind.VAR, line=1),
                _make_var_decl("Speed", "INT", VarSectionKind.VAR, line=2),  # duplicate
            ],
            range=_make_range(0, 3),
        )
        block = BlockDeclaration(
            kind=BlockKind.FUNCTION_BLOCK,
            name="TestFB",
            var_sections=[section],
            range=_make_range(0, 10),
        )
        doc = ParsedDocument(
            uri=_TEST_URI,
            source="",
            blocks=[block],
            diagnostics=[warn_diag],
        )
        diags = get_semantic_diagnostics(doc, empty_symbol_table)

        # Duplicate should still be reported even with a Warning in parse diags
        dup_warnings = [d for d in diags if d.severity == 2 and "Duplicate" in d.message]
        assert len(dup_warnings) == 1


# ─── Integration: sample source has no semantic errors ─────────


class TestCleanSourceProducesNoDiagnostics:
    def test_sample_scl_source_no_semantic_errors(self, parsed_document, symbol_table) -> None:
        """The conftest sample_scl_source is clean — no semantic errors expected.

        Note: undeclared variable errors may appear if the body scan picks up
        identifiers outside VAR sections (e.g. INT_TO_DINT function call).
        We only assert that no VAR_INPUT assignment errors and no duplicate errors exist.
        """
        diags = get_semantic_diagnostics(parsed_document, symbol_table)

        dup_warnings = [d for d in diags if d.severity == 2 and "Duplicate" in d.message]
        var_input_errors = [d for d in diags if d.severity == 1 and "VAR_INPUT" in d.message]

        assert not dup_warnings, f"Unexpected duplicate warnings: {dup_warnings}"
        assert not var_input_errors, f"Unexpected VAR_INPUT errors: {var_input_errors}"


# ---------------------------------------------------------------------------
# Cross-document duplicate block name detection
# ---------------------------------------------------------------------------

_URI_DUP_A = "file:///workspace/dup_a.scl"
_URI_DUP_B = "file:///workspace/dup_b.scl"

_DUP_SOURCE_A = """\
FUNCTION_BLOCK "SharedFB"
VAR
  x : INT;
END_VAR
END_FUNCTION_BLOCK
"""

_DUP_SOURCE_B = """\
FUNCTION_BLOCK "SharedFB"
VAR
  y : REAL;
END_VAR
END_FUNCTION_BLOCK
"""


def test_duplicate_block_name_across_documents_reports_warning():
    """When two open docs define the same block name, each gets a Warning diagnostic."""
    st = SymbolTable()
    doc_a = parse_scl(_DUP_SOURCE_A, _URI_DUP_A)
    doc_b = parse_scl(_DUP_SOURCE_B, _URI_DUP_B)
    st.add_from_document(_URI_DUP_A, doc_a.blocks)
    st.add_from_document(_URI_DUP_B, doc_b.blocks)

    diags_a = get_semantic_diagnostics(doc_a, st)
    diags_b = get_semantic_diagnostics(doc_b, st)

    dup_a = [d for d in diags_a if "SharedFB" in d.message and d.severity == 2]
    dup_b = [d for d in diags_b if "SharedFB" in d.message and d.severity == 2]

    assert dup_a, "Expected a Warning diagnostic for duplicate block in doc_a"
    assert dup_b, "Expected a Warning diagnostic for duplicate block in doc_b"


def test_unique_block_name_no_duplicate_warning():
    """When each doc defines a unique block name, no duplicate warnings are emitted."""
    unique_a = 'FUNCTION_BLOCK "OnlyInA"\nVAR\n  x : INT;\nEND_VAR\nEND_FUNCTION_BLOCK\n'
    unique_b = 'FUNCTION_BLOCK "OnlyInB"\nVAR\n  y : REAL;\nEND_VAR\nEND_FUNCTION_BLOCK\n'

    st = SymbolTable()
    doc_a = parse_scl(unique_a, _URI_DUP_A)
    doc_b = parse_scl(unique_b, _URI_DUP_B)
    st.add_from_document(_URI_DUP_A, doc_a.blocks)
    st.add_from_document(_URI_DUP_B, doc_b.blocks)

    for doc in (doc_a, doc_b):
        diags = get_semantic_diagnostics(doc, st)
        dup_diags = [d for d in diags if d.severity == 2 and "already defined" in d.message]
        assert not dup_diags, f"Unexpected duplicate warning: {dup_diags}"


# ---------------------------------------------------------------------------
# Comment-line exclusion in undeclared variable usage check
# ---------------------------------------------------------------------------

_COMMENT_DIAG_URI = "file:///test/comment_diag.scl"

_COMMENT_DIAG_SOURCE = """\
FUNCTION_BLOCK "DiagFB"
VAR
  Speed : INT;
END_VAR
  // #Ghost := 0;
  #Speed := 42;
END_FUNCTION_BLOCK
"""


def test_semantic_diagnostics_skip_hash_vars_in_comment_lines():
    """Hash variable usage on commented-out lines must not trigger undeclared warnings."""
    doc = parse_scl(_COMMENT_DIAG_SOURCE, _COMMENT_DIAG_URI)
    st = SymbolTable()
    st.add_from_document(_COMMENT_DIAG_URI, doc.blocks)

    diags = get_semantic_diagnostics(doc, st)
    ghost_diags = [d for d in diags if "Ghost" in d.message]
    assert not ghost_diags, (
        f"#Ghost is inside a comment but triggered an undeclared warning: {ghost_diags}"
    )


# ---------------------------------------------------------------------------
# Comments, strings and REGION titles are not code (#34)
# ---------------------------------------------------------------------------

_NON_CODE_HEADER = """\
FUNCTION_BLOCK "FB_Comment"
   VAR_INPUT
      speed : Int;
   END_VAR
   VAR
      text : String;
   END_VAR
BEGIN
"""


def _diagnose_body(body: str) -> list[Diagnostic]:
    """Return the semantic diagnostics for *body* placed in a small FB.

    The parse must succeed: a parse error turns the semantic checks off, and a
    "no diagnostics" test would then pass without testing anything.
    """
    doc = parse_scl(f"{_NON_CODE_HEADER}{body}\nEND_FUNCTION_BLOCK\n", _TEST_URI)
    assert not doc.diagnostics, f"Test source must parse: {doc.diagnostics}"
    return get_semantic_diagnostics(doc, SymbolTable())


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "   (* #oldSpeed := 1; *)\n   #text := 'use #other';\n   // #speed := 1;",
            id="issue-34-snippet",
        ),
        pytest.param("   /* #old := 1; #speed := 1; */", id="c-style-comment"),
        pytest.param("   (/* #old := 1; #speed := 1; */)", id="multilingual-comment"),
        pytest.param("   (* note\n   #old := 1;\n   #speed := 1;\n   *)", id="multi-line-comment"),
        pytest.param("   #text := 'it$'s #other';", id="escaped-quote-in-string"),
        pytest.param("   #text := '#speed := 1';", id="assignment-in-string"),
        pytest.param("   REGION uses #other\n   END_REGION", id="region-title"),
        pytest.param("   // was END_FUNCTION", id="end-keyword-in-line-comment"),
        pytest.param("   (* was END_FUNCTION *)", id="end-keyword-in-block-comment"),
        pytest.param("   #text := 'END_TYPE';", id="end-keyword-in-string"),
    ],
)
def test_non_code_text_is_not_checked(body: str) -> None:
    assert _diagnose_body(body) == []


@pytest.mark.parametrize(
    ("body", "code", "message"),
    [
        pytest.param(
            "   #text := 'http://x'; #missing := 1;",
            "#missing",
            "Undeclared variable '#missing'",
            id="undeclared-after-slashes-in-string",
        ),
        pytest.param(
            "   (* #old := 1; *) #missing := 1;",
            "#missing",
            "Undeclared variable '#missing'",
            id="undeclared-after-comment",
        ),
        pytest.param(
            "   /* #speed := 1; */ #speed := 2;",
            "#speed := 2",
            "Assignment to VAR_INPUT variable '#speed'",
            id="input-assignment-after-comment",
        ),
    ],
)
def test_code_next_to_non_code_is_still_checked(body: str, code: str, message: str) -> None:
    """Real errors are still reported, at their position in the original text."""
    diags = _diagnose_body(body)

    assert len(diags) == 1
    assert diags[0].severity == 1
    assert message in diags[0].message
    assert diags[0].range.start == Position(
        line=_NON_CODE_HEADER.count("\n"), character=body.index(code)
    )
