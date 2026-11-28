"""Tests for parser edge cases not covered elsewhere."""

from __future__ import annotations

from s7_lsp.parsers.awl_parser import parse_awl
from s7_lsp.parsers.resource_parser import parse_resource
from s7_lsp.parsers.scl_parser import parse_scl

_AWL_URI = "file:///test/sample.awl"


# ---------------------------------------------------------------------------
# AWL parser - unsupported diagnostic
# ---------------------------------------------------------------------------


def test_awl_returns_informational_diagnostic():
    """parse_awl() must emit exactly one diagnostic with severity 3 (Information)."""
    doc = parse_awl("// some awl content", _AWL_URI)
    assert len(doc.diagnostics) == 1
    diag = doc.diagnostics[0]
    assert diag.severity == 3, f"Expected severity 3 (Information), got {diag.severity}"


def test_awl_diagnostic_mentions_awl():
    """Diagnostic message should name the unsupported language clearly."""
    doc = parse_awl("", _AWL_URI)
    assert "AWL" in doc.diagnostics[0].message or "awl" in doc.diagnostics[0].message.lower()


def test_awl_returns_empty_blocks():
    """parse_awl() should return no blocks (stub behaviour unchanged)."""
    doc = parse_awl("", _AWL_URI)
    assert doc.blocks == []


def test_awl_preserves_uri():
    """parse_awl() must echo back the uri passed in."""
    doc = parse_awl("", _AWL_URI)
    assert doc.uri == _AWL_URI


# ---------------------------------------------------------------------------
# Exception sanitization - no internal details in user-facing message
# ---------------------------------------------------------------------------


def test_scl_generic_error_message_does_not_contain_exception_text(monkeypatch):
    """The catch-all diagnostic must not expose raw exception strings."""
    import s7_lsp.parsers.scl_parser as _mod

    def _bad_parser():
        class _P:
            def parse(self, src):
                raise RuntimeError("secret internal path: C:\\dev\\s7-lsp\\secret.py")

        return _P()

    monkeypatch.setattr(_mod, "_get_parser", _bad_parser)
    doc = parse_scl("FUNCTION_BLOCK FB1 END_FUNCTION_BLOCK", "file:///x.scl")
    error_diags = [d for d in doc.diagnostics if d.severity == 1]
    assert error_diags, "Expected at least one Error diagnostic from catch-all"
    for d in error_diags:
        assert "secret" not in d.message, f"Exception detail leaked into message: {d.message!r}"
        assert "C:\\" not in d.message, f"File path leaked into message: {d.message!r}"


def test_resource_generic_error_message_does_not_contain_exception_text(monkeypatch):
    """The catch-all diagnostic in resource_parser must not expose raw exception strings."""
    import s7_lsp.parsers.resource_parser as _mod

    def _bad_parser():
        class _P:
            def parse(self, src):
                raise RuntimeError("secret internal path: C:\\dev\\s7-lsp\\secret.py")

        return _P()

    monkeypatch.setattr(_mod, "_get_parser", _bad_parser)
    doc = parse_resource("key = value", "file:///x.s7res")
    error_diags = [d for d in doc.diagnostics if d.severity == 1]
    assert error_diags, "Expected at least one Error diagnostic from catch-all"
    for d in error_diags:
        assert "secret" not in d.message, f"Exception detail leaked into message: {d.message!r}"


# ---------------------------------------------------------------------------
# NETWORK blocks and pragmas preceding block/network keywords
#
# TIA Portal wraps every exported code body in NETWORK ... END_NETWORK and
# precedes both the file's block declaration and each NETWORK with a
# pragma, e.g.:
#   { S7_EditorMode := 'SCL'; S7_Optimized := 'TRUE' }
#   FUNCTION_BLOCK "Name"
#       ...
#       { S7_Language := 'SCL' }
#       NETWORK
#           ...
#       END_NETWORK
#   END_FUNCTION_BLOCK
# Neither the leading pragma nor NETWORK/END_NETWORK were previously
# represented in the grammar, so real exported files never parsed cleanly.
# ---------------------------------------------------------------------------

_SCL_URI = "file:///test/network.scl"


def test_leading_pragma_before_function_block_parses():
    """A pragma preceding FUNCTION_BLOCK at the top of the file is not a syntax error."""
    source = """\
{ S7_EditorMode := 'SCL'; S7_Optimized := 'TRUE'; S7_Version := '0.1' }
FUNCTION_BLOCK "TestFB"
VAR
    Speed : INT;
END_VAR
    #Speed := 1;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []
    assert len(doc.blocks) == 1
    assert doc.blocks[0].name == "TestFB"


def test_leading_pragma_before_data_block_parses():
    """A pragma preceding DATA_BLOCK at the top of the file is not a syntax error."""
    source = """\
{ S7_Optimized := 'TRUE'; S7_StandardRetain := 'FALSE' }
DATA_BLOCK "TestDB"
VAR
    Speed : INT;
END_VAR
END_DATA_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []
    assert len(doc.blocks) == 1
    assert doc.blocks[0].name == "TestDB"


def test_network_block_parses():
    """A bare NETWORK ... END_NETWORK wrapping statements is not a syntax error."""
    source = """\
FUNCTION_BLOCK "TestFB"
VAR
    Speed : INT;
END_VAR
    NETWORK
        #Speed := 1;
    END_NETWORK
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []
    assert len(doc.blocks) == 1


def test_network_with_leading_pragma_parses():
    """A pragma preceding NETWORK inside a code body is not a syntax error."""
    source = """\
FUNCTION_BLOCK "TestFB"
VAR
    Speed : INT;
END_VAR
    { S7_Language := 'SCL' }
    NETWORK
        #Speed := 1;
    END_NETWORK
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []
    assert len(doc.blocks) == 1


def test_network_containing_region_parses():
    """NETWORK and REGION nest correctly, matching real exported code shape."""
    source = """\
FUNCTION_BLOCK "TestFB"
VAR
    Speed : INT;
END_VAR
    NETWORK
        REGION Some Title
            #Speed := 1;
        END_REGION
    END_NETWORK
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_full_export_shape_parses_without_diagnostics():
    """The complete real-world shape (header pragma, NETWORK with its own
    pragma, REGION, #-prefixed variable access) parses with zero diagnostics
    end to end, matching an actual TIA Portal export."""
    source = """\
{ S7_EditorMode := 'SCL'; S7_Optimized := 'TRUE'; S7_Version := '0.1' }
FUNCTION_BLOCK "TestFB"
    VAR
        Speed : INT;
    END_VAR

    { S7_Language := 'SCL' }
    NETWORK
        REGION Init
            #Speed := 1;
        END_REGION
    END_NETWORK
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []
    assert len(doc.blocks) == 1
    assert doc.blocks[0].name == "TestFB"
    assert doc.blocks[0].var_sections[0].declarations[0].name == "Speed"


# ---------------------------------------------------------------------------
# Further real-world constructs found in the same corpus sweep, unrelated to
# NETWORK/pragma placement.
# ---------------------------------------------------------------------------


def test_data_block_colon_type_spec_parses():
    """DATA_BLOCK "Name" : "Type" (colon-separated) parses, not just
    juxtaposition (DATA_BLOCK "Name" "Type")."""
    source = """\
DATA_BLOCK "TestDB" : "TestUDT"
END_DATA_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []
    assert len(doc.blocks) == 1


def test_data_block_without_begin_and_array_index_assign_parses():
    """A DB body with no BEGIN keyword and array-indexed initial values
    (e.g. exported lookup tables) parses, not just plain variable_ref := expr."""
    source = """\
DATA_BLOCK "TestDB"
    VAR
        Freq : Array[0..2] of Int;
    END_VAR
    Freq[0] := 8;
    Freq[1] := 9;
END_DATA_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_var_input_db_specific_modifier_parses():
    """VAR_INPUT DB_SPECIFIC ... END_VAR is accepted, including a per-variable
    pragma immediately following the modifier."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR_INPUT DB_SPECIFIC
        { S7_MLC := "MLC_56Q" }
        Speed : Time;
    END_VAR
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_struct_with_leading_pragma_parses():
    """A pragma directly after STRUCT (before the first field) parses,
    e.g. inside an array-of-struct element type."""
    source = """\
DATA_BLOCK "TestDB"
    VAR
        Rezept : Array[1..2] of STRUCT
            { S7_Access := "ReadOnly := External" }
            Speed : Real;
        END_STRUCT;
    END_VAR
END_DATA_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_bit_access_member_parses():
    """Bit-select access on a WORD/DWORD tag (e.g. "myWord".%X0) parses."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        Flag : Bool;
        Word_Value : Word;
    END_VAR
    #Flag := #Word_Value.%X0;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_empty_statement_parses():
    """A bare semicolon with no expression (a no-op statement) parses,
    e.g. an intentionally-empty ELSIF branch."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        Step : Int;
    END_VAR
    IF #Step = 1 THEN
        ;
    ELSIF #Step = 2 THEN
        #Step := 3;
    END_IF;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_end_region_trailing_title_parses():
    """TIA Portal sometimes re-echoes the title after END_REGION too
    (REGION Foo ... END_REGION Foo), not just after the opening REGION."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        Speed : Int;
    END_VAR
    REGION Foo
        #Speed := 1;
    END_REGION Foo
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_identifier_may_start_with_umlaut():
    """An identifier whose first character is a German umlaut (e.g.
    "Änderungsstrecke") is a real, valid SCL identifier in TIA Portal, not
    just mid-word umlauts (already covered by the semantic-diagnostics fix
    in a separate PR)."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR_TEMP
        Änderungsstrecke : Real;
    END_VAR
    #Änderungsstrecke := 1.0;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []
    assert doc.blocks[0].var_sections[0].declarations[0].name == "Änderungsstrecke"


def test_quoted_ident_list_name_parses():
    """A quoted name in a variable declaration (needed when the name would
    be invalid unquoted, e.g. starting with a digit) parses, and the
    extracted declaration name has the surrounding quotes stripped."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        "1_PLC" : STRUCT
            Speed : Int;
        END_STRUCT;
    END_VAR
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []
    assert doc.blocks[0].var_sections[0].declarations[0].name == "1_PLC"


def test_hash_quoted_local_var_parses():
    """A local/instance reference using #"quoted name" (needed when the
    name isn't a valid bare identifier, e.g. starts with a digit) parses,
    not just plain #identifier."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        "0.05Hz" : R_TRIG;
    END_VAR
    #"0.05Hz"(CLK := TRUE);
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_time_literal_with_decimal_fraction_parses():
    """A TIME literal with a fractional numeric component (e.g. T#1.5s) is
    accepted, not just whole-number components."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        TON_Test : TON_TIME;
    END_VAR
    #TON_Test(IN := TRUE, PT := T#1.5s);
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_qualified_type_ref_parses():
    """A dotted type reference (e.g. "_.Button" for a type nested under a
    namespace) parses as a type."""
    source = """\
FUNCTION "TestFC" : Void
    VAR_TEMP
        Button_Input : _.Button;
    END_VAR
END_FUNCTION
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_array_of_struct_type_parses():
    """STRUCT is reachable as an array element type ("Array[1..2] of STRUCT
    ... END_STRUCT"), not just as a direct var_decl type."""
    source = """\
DATA_BLOCK "TestDB"
    VAR
        Rezept : Array[1..2] of STRUCT
            Speed : Real;
        END_STRUCT;
    END_VAR
END_DATA_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_for_loop_with_hash_prefixed_counter_parses():
    """A FOR loop counter may be a local (#-prefixed) variable, not just a
    bare identifier, e.g. "FOR #i := 0 TO 3 DO"."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        i : Int;
    END_VAR
    FOR #i := 0 TO 3 DO
        ;
    END_FOR;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_region_with_leading_pragma_in_body_parses():
    """A pragma as the first thing inside a region body (before any real
    statement) parses, e.g. "REGION Foo { S7_MLC := ... } ... END_REGION"."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        Speed : Int;
    END_VAR
    REGION Foo
        { S7_MLC := "MLC_4E9" }
        #Speed := 1;
    END_REGION
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_pragma_as_standalone_statement_parses():
    """A pragma appearing on its own between two ordinary statements (not
    tied to a block/network/region/var-decl) parses."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        Speed : Int;
    END_VAR
    #Speed := 1;
    { S7_MLC := "MLC_4nf" }
    #Speed := 2;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_struct_literal_default_value_parses():
    """A struct-typed variable's default value may be a parenthesized
    named-value list, e.g. "x : TCON_IP_v4 := (ConnectionType := 19,
    LocalPort := 123);", not just a plain expression."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        statConParam : TCON_IP_v4 := (
            ConnectionType := 19,
            LocalPort := 123
        );
    END_VAR
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_chained_assignment_parses():
    """A single statement may assign the same value to multiple targets,
    e.g. "a := b := c := FALSE;" (sets a, b, and c all to FALSE)."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        A : Bool;
        B : Bool;
        C : Bool;
    END_VAR
    #A := #B := #C := FALSE;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_hash_quoted_member_access_parses():
    """Member access where the member itself is a #-prefixed quoted name
    (e.g. "#Button.#"1"") parses, matching real exported code."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        Flag : Bool;
    END_VAR
    #Flag := #Button.#"1";
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_hash_ident_member_access_parses():
    """Member access where the member itself is a plain #-prefixed local
    reference (e.g. "#Button.#Delete") parses."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        Flag : Bool;
    END_VAR
    #Flag := #Button.#Delete;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_pragma_between_db_assign_lines_parses():
    """A pragma appearing standalone between db_assign lines in a DB body
    (not inside a code_body's stmt_list) parses."""
    source = """\
DATA_BLOCK "TestDB"
    VAR
        Speed : Int;
    END_VAR
    Speed := 1;
    { S7_MLC := "MLC_4nf" }
    Speed := 2;
END_DATA_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_empty_parens_default_initializer_parses():
    """An empty-parens default initializer (e.g. "Field := ();") parses,
    not just a parenthesized expression."""
    source = """\
DATA_BLOCK "TestDB"
    VAR
        Values : Array[0..3] of Int;
    END_VAR
    Values[1] := ();
END_DATA_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_short_word_typed_literal_parses():
    """The abbreviated "W#" prefix for a WORD-typed hex literal (e.g.
    "W#16#0") parses, not just the full "WORD#" prefix."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        Value : Word;
    END_VAR
    #Value := W#16#0;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []


def test_dtl_literal_parses():
    """A DTL# date-and-time literal (e.g. "DTL#1990-01-01-00:00:00") parses,
    not just the DT#/DATE_AND_TIME# variants."""
    source = """\
FUNCTION_BLOCK "TestFB"
    VAR
        Value : DTL;
    END_VAR
    #Value := DTL#1990-01-01-00:00:00;
END_FUNCTION_BLOCK
"""
    doc = parse_scl(source, _SCL_URI)
    assert doc.diagnostics == []
