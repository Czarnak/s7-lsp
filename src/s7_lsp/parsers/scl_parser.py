"""SCL parser — wraps lark grammar and transforms parse trees into AST nodes.

Architecture:
    1. Lark parses raw text → produces a parse tree (lark.Tree)
    2. SCLTransformer converts the tree → our AST dataclasses
    3. Parse errors become Diagnostic objects with source positions

We use lark's LALR(1) parser with its contextual lexer:
    - The file is split into tokens first and read in one pass. The whole
      document is re-parsed on every change, so speed matters most here. The
      Earley parser used before was 40 to 100 times slower on code.
    - The lexer only looks for tokens the grammar allows at that point, so a
      name such as "Type" can still be a member although TYPE is a keyword.
    - The price is that the grammar must be unambiguous, see scl_grammar.lark.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from pathlib import Path

from lark import Lark, Token, Transformer, Tree, UnexpectedCharacters, UnexpectedToken
from lark.exceptions import UnexpectedInput
from lark.lark import PostLex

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
from s7_lsp.parsers.parser_utils import (
    generic_parse_diagnostic,
    unexpected_char_diagnostic,
    unexpected_token_diagnostic,
)
from s7_lsp.parsers.parser_utils import (
    tree_range as _tree_range,
)

logger = logging.getLogger(__name__)

# ─── Grammar Loading ──────────────────────────────────────────

_GRAMMAR_PATH = Path(__file__).parent / "scl_grammar.lark"

# Singleton parser — grammar compilation is expensive, do it once.
_parser: Lark | None = None


class _CaseBranches(Transformer):
    """Groups the flat label and statement list of a CASE into branches.

    One token of lookahead can't tell whether a name starts a statement or the
    next label, so the grammar doesn't nest them (see case_stmt there). Lark runs
    this while it parses, which avoids a second walk over the finished tree.
    """

    def case_stmt(self, children: list) -> Tree:
        selector, *items = children
        result = [selector]
        for item in items:
            if isinstance(item, Tree) and item.data == "case_head":
                body: Tree = Tree("stmt_list", [])
                branch: Tree = Tree("case_branch", [*item.children, body], item.meta)
                result.append(branch)
            elif isinstance(item, Tree) and item.data == "else_clause":
                result.append(item)
            else:
                # The grammar allows no statement before the first label, so a
                # branch is always open here. It ends where its last item ends.
                body.children.append(item)
                end = item.meta if isinstance(item, Tree) else item
                branch.meta.end_line = end.end_line
                branch.meta.end_column = end.end_column
                branch.meta.end_pos = end.end_pos
        return Tree("case_stmt", result)


class _LabelColons(PostLex):
    """Splits ":P" into a label colon and the name P where it isn't periphery access.

    In a CASE, ``"Ready":P();`` is the label "Ready" and a call of P, while
    ``"Valve":P := 1;`` writes to an output. The lexer sees ":P" in both. It is
    a label colon when

    - the grammar needs a label: in the first one after OF, and after a "," or
      ".." in a list of labels
    - it ends the first operand of a statement and no assignment follows,
      because a read alone is not a statement.

    What is left is really ambiguous: ``"Valve":P := 1;`` after the first branch
    can be a label or a write. It is read as a write, as everywhere else. A space
    after the colon makes it a label.
    """

    always_accept = ()

    # After these a statement or a CASE label may start.
    # END_REPEAT is here because UNTIL rules a label out and no ";" has to follow.
    _BOUNDARIES = frozenset(
        {"SEMICOLON", "COLON", "OF", "THEN", "ELSE", "DO", "REPEAT", "END_REPEAT"}
    )
    # After these the rest of the statement can't be a label anymore.
    _NOT_A_LABEL = frozenset(
        {"ASSIGN", "ASSIGN_OP", "IF", "ELSIF", "CASE", "FOR", "WHILE", "UNTIL"}
    )

    def process(self, stream: Iterator[Token]) -> Iterator[Token]:
        maybe_label = True
        needs_label = False
        depth = 0
        for token in stream:
            kind = token.type
            if kind in ("PERIPHERY", "PERIPHERY_TARGET"):
                is_label = maybe_label and depth == 0
                if is_label and (needs_label or kind == "PERIPHERY"):
                    yield from _split_label_colon(token)
                    needs_label = False
                else:
                    yield Token.new_borrow_pos("PERIPHERY", token.value, token)
                continue
            if kind in self._BOUNDARIES:
                maybe_label, needs_label, depth = True, kind == "OF", 0
            elif kind in self._NOT_A_LABEL:
                maybe_label = False
            elif kind in ("LPAR", "LSQB"):
                depth += 1
            elif kind in ("RPAR", "RSQB"):
                depth -= 1
            elif depth == 0 and token.value in (",", ".."):
                needs_label = True
            yield token


def _split_label_colon(token: Token) -> tuple[Token, Token]:
    """Turn a ":P" token into ":" and the name P, each with its own position."""
    line, column, start = token.line, token.column, token.start_pos
    assert line is not None and column is not None and start is not None
    return (
        Token("COLON", ":", start, line, column, line, column + 1, start + 1),
        Token(
            "VAR_NAME", token.value[1:], start + 1, line, column + 1, line, column + 2, start + 2
        ),
    )


def _get_parser() -> Lark:
    """Lazily compile and cache the lark parser."""
    global _parser
    if _parser is None:
        grammar_text = _GRAMMAR_PATH.read_text(encoding="utf-8")
        _parser = Lark(
            grammar_text,
            parser="lalr",
            start="start",
            transformer=_CaseBranches(),
            postlex=_LabelColons(),
            propagate_positions=True,  # Attach line/col to every Tree node
            maybe_placeholders=False,
        )
    return _parser


# ─── Public API ───────────────────────────────────────────────


def parse_scl(source: str, uri: str = "") -> ParsedDocument:
    """Parse SCL source text and return a ParsedDocument.

    Always returns a document. A syntax error inside a code block's statement
    section is reported, then that section is blanked and the text re-parsed,
    so the block keeps its declarations (see ``_statement_region``). Any other
    syntax error falls back to the regex scanner, which keeps block names only.

    Args:
        source: Raw SCL source text.
        uri: Document URI (for tracking which file this belongs to).

    Returns:
        ParsedDocument with blocks and/or diagnostics.
    """
    parser = _get_parser()
    doc = ParsedDocument(uri=uri, source=source)
    text = source
    masked = mask_non_code(source)

    for _ in range(_MAX_RECOVERIES + 1):
        try:
            tree = parser.parse(text)
        except UnexpectedInput as e:
            diagnostic = _parse_error_diagnostic(e)
            # Blanking the statements doesn't help when the END keyword itself is
            # wrong: the same error comes back, and is reported only once.
            if diagnostic in doc.diagnostics:
                break
            doc.diagnostics.append(diagnostic)
            at_end = isinstance(e, UnexpectedToken) and e.token.type == "$END"
            region = None if at_end else _statement_region(masked, e.pos_in_stream)
            # A region that is already blank means recovery made no progress.
            if region is None or not text[region[0] : region[1]].strip():
                break
            text = _blank_span(text, *region)
            masked = _blank_span(masked, *region)
            continue
        except Exception:
            # Catch-all for unexpected parser failures — don't crash the LSP
            logger.exception("Unexpected parser error")
            doc.diagnostics.append(
                Diagnostic(
                    message="Internal parser error (see language server logs for details).",
                    range=Range(Position(0, 0), Position(0, 0)),
                    severity=1,
                    source="s7-lsp",
                )
            )
            return doc
        doc.tree = tree
        doc.blocks = _extract_blocks(tree)
        return doc

    doc.blocks = _fallback_extract_blocks(source)
    return doc


def _parse_error_diagnostic(e: UnexpectedInput) -> Diagnostic:
    """Turn a lark parse exception into a user-facing diagnostic."""
    if isinstance(e, UnexpectedCharacters):
        return unexpected_char_diagnostic(e)
    if isinstance(e, UnexpectedToken):
        return unexpected_token_diagnostic(e, clean_expected=_clean_expected_tokens)
    return generic_parse_diagnostic(e)


# ─── Error Recovery ──────────────────────────────────────────

# Upper bound on re-parses per document; each one recovers a separate block.
_MAX_RECOVERIES = 32

# Comments, strings, quoted identifiers, pragmas and the free text of REGION and
# TITLE lines. They are masked before looking for block keywords, so a keyword inside them
# ("REGION Begin of cycle") is never taken for code. An apostrophe in a title
# ("TITLE = Don't stop") must not start a string either.
_NON_CODE = re.compile(
    r"(?im)(?<![#.\w])(?:END_)?REGION(?!\w)[^\n]*"
    r"|^[ \t]*TITLE[ \t]*=[^\n]*"
    r"|//[^\n]*"
    r"|\(/\*(?:[^*]|\*(?!/\)))*\*/\)"
    r"|/\*(?:[^*]|\*(?!/))*\*/"
    r"|\(\*(?:[^*]|\*(?!\)))*\*\)"
    r"|'(?:[^'$]|\$[\s\S]|'')*'"
    r'|"[^"]+"'
    r"|\{[^}]*\}"
)

# Keywords only count when they are not part of a #local, member or longer name.
_KW = r"(?i)(?<![#.\w]){}(?!\w)"
_BLOCK_START = re.compile(
    _KW.format(r"(?:FUNCTION_BLOCK|FUNCTION|ORGANIZATION_BLOCK|DATA_BLOCK|TYPE)")
)
_BODY_ANCHOR = re.compile(_KW.format(r"(?:END_VAR|BEGIN)"))
_VAR_OPEN = re.compile(_KW.format(r"VAR(?:_INPUT|_OUTPUT|_IN_OUT|_TEMP|_GLOBAL|_EXTERNAL)?"))
_CODE_BLOCK_END = re.compile(
    _KW.format(r"(?:END_FUNCTION_BLOCK|END_FUNCTION|END_ORGANIZATION_BLOCK)")
)


def _blank_span(text: str, start: int, end: int) -> str:
    """Replace text[start:end] with spaces, keeping line breaks so every
    line/column position in the document stays the same."""
    return text[:start] + re.sub(r"[^\r\n]", " ", text[start:end]) + text[end:]


def mask_non_code(source: str, *, quoted_identifier: str | None = None) -> str:
    """Blank comments, strings, quoted identifiers, pragmas and titles.

    Line breaks are kept, so a position in the result is the same position in
    *source*. The semantic checks rely on this to report correct ranges.
    Reference searches can retain one exact quoted identifier (case-insensitively)
    while still masking other quoted names, comments and string literals.
    """
    quoted = f'"{quoted_identifier}"'.casefold() if quoted_identifier is not None else None

    def mask(match: re.Match[str]) -> str:
        token = match.group(0)
        if quoted is not None and token.casefold() == quoted:
            return token
        return re.sub(r"[^\r\n]", " ", token)

    return _NON_CODE.sub(mask, source)


def _statement_region(masked: str, offset: int | None) -> tuple[int, int] | None:
    """Return the statement section of the code block containing *offset*.

    The section runs from the block's last END_VAR (or its BEGIN) before the
    error up to the block's END_ keyword. Returns None when the error is not
    provably inside a statement section — in a declaration, a block header, or
    at end of file — because blanking there would silently drop declarations
    instead of only statements. DB and TYPE bodies are never matched: their
    END_ keywords are not code-block ends, and the next block's header between
    the error and a later code-block end rejects the region.
    """
    if offset is None or offset < 0:
        return None
    headers = list(_BLOCK_START.finditer(masked, 0, offset))
    if not headers:
        return None
    anchors = list(_BODY_ANCHOR.finditer(masked, headers[-1].end(), offset))
    if not anchors:
        return None
    body_start = anchors[-1].end()
    if _VAR_OPEN.search(masked, body_start, offset):
        return None  # the error is inside a VAR section, not a statement
    block_end = _CODE_BLOCK_END.search(masked, offset)
    if block_end is None or _BLOCK_START.search(masked, offset, block_end.start()):
        return None
    return body_start, block_end.start()


# ─── Tree → AST Extraction ───────────────────────────────────


def _extract_blocks(tree: Tree) -> list[BlockDeclaration]:
    """Walk the parse tree and extract block declarations."""
    blocks: list[BlockDeclaration] = []

    for child in tree.children:
        if not isinstance(child, Tree):
            continue

        block = _extract_block(child)
        if block is not None:
            blocks.append(block)

    return blocks


def _extract_block(node: Tree) -> BlockDeclaration | None:
    """Extract a single block declaration from a parse tree node."""
    kind_map: dict[str, BlockKind] = {
        "function_block": BlockKind.FUNCTION_BLOCK,
        "function_decl": BlockKind.FUNCTION,
        "organization_block": BlockKind.ORGANIZATION_BLOCK,
        "data_block": BlockKind.DATA_BLOCK,
        "type_decl": BlockKind.TYPE,
    }

    kind = kind_map.get(node.data)
    if kind is None:
        return None

    name = _extract_name(node)
    return_type = _extract_return_type(node) if kind == BlockKind.FUNCTION else None
    version = _extract_version(node)
    var_sections = _extract_var_sections(node)
    block_range = _tree_range(node)
    attribute = _extract_attribute(node)
    fields: list[VarDeclaration] = []
    if kind == BlockKind.TYPE:
        for child in node.children:
            if isinstance(child, Tree) and child.data == "struct_decl":
                fields = _extract_var_decls(child, VarSectionKind.VAR)

    return BlockDeclaration(
        kind=kind,
        name=name,
        return_type=return_type,
        version=version,
        var_sections=var_sections,
        range=block_range,
        attribute=attribute,
        fields=fields,
    )


def _extract_name(node: Tree) -> str:
    """Extract the block name from a declaration node."""
    for child in node.children:
        if isinstance(child, Tree) and child.data in ("quoted_name", "plain_name"):
            token = child.children[0]
            if isinstance(token, Token):
                # Strip quotes from quoted identifiers
                value = str(token)
                return value.strip('"') if value.startswith('"') else value
    return "<unknown>"


def _extract_return_type(node: Tree) -> str | None:
    """Extract the return type from a FUNCTION declaration."""
    for child in node.children:
        if isinstance(child, Tree) and child.data in ("builtin_type", "string_type", "ref_type"):
            return _type_to_string(child)
        if isinstance(child, Tree) and child.data in ("quoted_name", "plain_name"):
            # Skip the function name itself — return type comes after ':'
            continue
    # Check for type_ref after the ':'
    found_name = False
    for child in node.children:
        if isinstance(child, Tree) and child.data in ("quoted_name", "plain_name"):
            if found_name:
                # Second name_ref is the return type (user-defined)
                token = child.children[0]
                value = str(token)
                return value.strip('"') if value.startswith('"') else value
            found_name = True
    return None


def _extract_version(node: Tree) -> str | None:
    """Extract VERSION : x.y from a block."""
    for child in node.children:
        if isinstance(child, Tree) and child.data == "version":
            for token in child.children:
                if isinstance(token, Token) and token.type == "VERSION_NUM":
                    return str(token)
    return None


def _extract_attribute(node: Tree) -> str | None:
    """Extract the attribute block { ... } if present."""
    for child in node.children:
        if isinstance(child, Token) and child.type == "ATTRIBUTE":
            return str(child)
    return None


def _extract_var_sections(node: Tree) -> list[VarSection]:
    """Extract all VAR sections from a block.

    The STRUCT of a data block counts as one plain VAR section, so that every
    feature treats its fields like fields declared in VAR ... END_VAR.
    """
    sections: list[VarSection] = []

    for child in node.children:
        if isinstance(child, Tree) and child.data == "var_section":
            section = _extract_var_section(child)
            if section is not None:
                sections.append(section)
        elif isinstance(child, Tree) and child.data == "db_struct":
            sections.append(
                VarSection(
                    kind=VarSectionKind.VAR,
                    declarations=_extract_var_decls(child.children[0], VarSectionKind.VAR),
                    range=_tree_range(child),
                )
            )

    return sections


def _extract_var_section(node: Tree) -> VarSection | None:
    """Extract a single VAR section with its declarations."""
    kind = VarSectionKind.VAR
    is_constant = False
    is_retain = False

    # Determine section kind from var_keyword child
    for child in node.children:
        if isinstance(child, Tree):
            kind_map: dict[str, VarSectionKind] = {
                "var_input": VarSectionKind.VAR_INPUT,
                "var_output": VarSectionKind.VAR_OUTPUT,
                "var_in_out": VarSectionKind.VAR_IN_OUT,
                "var_temp": VarSectionKind.VAR_TEMP,
                "var_global": VarSectionKind.VAR_GLOBAL,
                "var_external": VarSectionKind.VAR_EXTERNAL,
                "var_local": VarSectionKind.VAR,
            }
            if child.data in kind_map:
                kind = kind_map[child.data]
            elif child.data == "constant_flag":
                is_constant = True
            elif child.data == "retain_flag":
                is_retain = True

    if is_constant:
        kind = VarSectionKind.VAR_CONSTANT

    declarations = _extract_var_decls(node, kind)

    return VarSection(
        kind=kind,
        declarations=declarations,
        range=_tree_range(node),
        is_constant=is_constant,
        is_retain=is_retain,
    )


def _extract_var_decls(section_node: Tree, section_kind: VarSectionKind) -> list[VarDeclaration]:
    """Extract the declarations of a VAR section, or the fields of a STRUCT."""
    decls: list[VarDeclaration] = []

    for child in section_node.children:
        if isinstance(child, Tree) and child.data == "var_decl":
            decls.extend(_extract_single_var_decl(child, section_kind))

    return decls


def _extract_struct_fields(type_node: Tree, section_kind: VarSectionKind) -> list[VarDeclaration]:
    """Return the fields of the inline STRUCT in a type, or [] if it has none."""
    # An array or reference holds the type it is made of as its last child.
    while type_node.data in ("array_type", "ref_type"):
        type_node = type_node.children[-1]
    if type_node.data != "struct_decl":
        return []
    return _extract_var_decls(type_node, section_kind)


def _extract_single_var_decl(node: Tree, section_kind: VarSectionKind) -> list[VarDeclaration]:
    """Extract one or more variable declarations from a var_decl node.

    A var_decl can declare multiple variables: `a, b, c : INT;`
    Each gets its own VarDeclaration with the same type.
    """
    names: list[str] = []
    type_name = "<unknown>"
    has_default = False
    fields: list[VarDeclaration] = []
    attribute: str | None = None

    for child in node.children:
        if isinstance(child, Token):
            if child.type == "ATTRIBUTE":
                attribute = str(child)
        elif isinstance(child, Tree):
            if child.data == "ident_list":
                names = [
                    str(t).strip('"') if str(t).startswith('"') else str(t)
                    for t in child.children
                    if isinstance(t, Token)
                ]
            elif child.data in (
                "builtin_type",
                "string_type",
                "array_type",
                "struct_decl",
                "ref_type",
                "quoted_name",
                "plain_name",
                "qualified_type_ref",
            ):
                type_name = _type_to_string(child)
                fields = _extract_struct_fields(child, section_kind)
            elif child.data == "var_init":
                has_default = True

    decl_range = _tree_range(node)
    return [
        VarDeclaration(
            name=name,
            type_name=type_name,
            section_kind=section_kind,
            range=decl_range,
            has_default=has_default,
            attribute=attribute,
            fields=fields,
        )
        for name in names
    ]


# ─── Type Stringification ────────────────────────────────────


def _type_to_string(node: Tree) -> str:
    """Convert a type AST node back to a human-readable string."""
    if node.data == "builtin_type":
        for child in node.children:
            if isinstance(child, Token):
                return str(child).upper()
        return "<unknown>"

    if node.data == "string_type":
        for child in node.children:
            if isinstance(child, Token) and child.type == "STRING_TYPE_KW":
                base = str(child).upper()
                # Check for length specification [n]
                for c2 in node.children:
                    if isinstance(c2, Tree):
                        return f"{base}[{_string_length_to_string(c2)}]"
                return base
        return "STRING"

    if node.data == "array_type":
        # Find the element type
        for child in node.children:
            if isinstance(child, Tree) and child.data not in ("array_range",):
                elem_type = _type_to_string(child) if isinstance(child, Tree) else str(child)
                return f"ARRAY OF {elem_type}"
        return "ARRAY"

    if node.data == "struct_decl":
        return "STRUCT"

    if node.data == "ref_type":
        return f"REF_TO {_type_to_string(node.children[0])}"

    if node.data in ("quoted_name", "plain_name"):
        return _name_to_string(node)

    if node.data == "qualified_type_ref":
        return ".".join(_name_to_string(part) for part in node.children)

    return "<unknown>"


def _string_length_to_string(length: Tree) -> str:
    """Return the source text of a string length, or "..." if it is compound.

    A plain number or constant is a node holding exactly one token. Operators
    are not kept in the parse tree, so an expression such as ``MAX + 1`` cannot
    be reproduced from it and is abbreviated instead of shown wrongly.
    """
    if len(length.children) == 1 and isinstance(length.children[0], Token):
        return str(length.children[0])
    return "..."


def _name_to_string(node: Tree) -> str:
    """Extract name string from a name node."""
    token = node.children[0]
    value = str(token)
    return value.strip('"') if value.startswith('"') else value


def _clean_expected_tokens(expected: set[str]) -> list[str]:
    """Pick the expected tokens worth showing and make them human-readable.

    In the middle of an expression nearly every operator is allowed, and listing
    those helps nobody. If the statement could have ended here, only the token
    that ends it is shown, e.g. "';'" or "THEN". Otherwise a short list is shown
    completely and a long one not at all. Tokens starting with "_" are internal
    names, e.g. _HEADER_LINE, that would mean nothing to the user.
    """
    names = {t for t in expected if not t.startswith(("_", "$"))}
    closers = names & _CLOSING_TOKENS
    if closers:
        names = closers
    elif len(names) > _MAX_EXPECTED:
        return []
    return sorted({_READABLE_TOKENS.get(name, name) for name in names})


# Tokens that end an expression or statement.
_CLOSING_TOKENS = {"SEMICOLON", "THEN", "DO", "OF", "TO", "RPAR", "RSQB"}

_MAX_EXPECTED = 5

_READABLE_TOKENS = {
    "SEMICOLON": "';'",
    "COLON": "':'",
    "ASSIGN": "':='",
    "RPAR": "')'",
    "RSQB": "']'",
    "IDENT": "identifier",
    "VAR_NAME": "identifier",
    "QUOTED_IDENT": "quoted identifier",
    "HASH_IDENT": "variable (#name)",
    "INTEGER": "number",
    "STRING": "string",
}


# ─── Fallback Regex Scanner ──────────────────────────────────

# Patterns for block declarations — used when full parse fails
_BLOCK_PATTERNS = [
    (
        BlockKind.FUNCTION_BLOCK,
        re.compile(
            r'(?i)^\s*FUNCTION_BLOCK\s+("([^"]+)"|([A-Za-z_]\w*))',
            re.MULTILINE,
        ),
    ),
    (
        BlockKind.FUNCTION,
        re.compile(
            r'(?i)^\s*FUNCTION\s+("([^"]+)"|([A-Za-z_]\w*))\s*:\s*(\w+)',
            re.MULTILINE,
        ),
    ),
    (
        BlockKind.ORGANIZATION_BLOCK,
        re.compile(
            r'(?i)^\s*ORGANIZATION_BLOCK\s+("([^"]+)"|([A-Za-z_]\w*))',
            re.MULTILINE,
        ),
    ),
    (
        BlockKind.DATA_BLOCK,
        re.compile(
            r'(?i)^\s*DATA_BLOCK\s+("([^"]+)"|([A-Za-z_]\w*))',
            re.MULTILINE,
        ),
    ),
    (
        BlockKind.TYPE,
        re.compile(
            r'(?i)^\s*TYPE\s+("([^"]+)"|([A-Za-z_]\w*))',
            re.MULTILINE,
        ),
    ),
]

# Pattern for variable declarations inside VAR sections
_VAR_SECTION_PATTERN = re.compile(
    r"(?i)\b(VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT|VAR_TEMP|VAR_GLOBAL|VAR_EXTERNAL|VAR)\b",
)

_VAR_DECL_PATTERN = re.compile(
    r"^\s*([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*:\s*(\w[\w\[\]., #]*?)\s*(?::=|;)",
    re.MULTILINE,
)


def _fallback_extract_blocks(source: str) -> list[BlockDeclaration]:
    """Regex-based block extraction for files that fail full parsing.

    This provides document symbols even when the parser can't handle
    the full file. It's intentionally simple — just identifies block
    boundaries and names.
    """
    blocks: list[BlockDeclaration] = []

    for kind, pattern in _BLOCK_PATTERNS:
        for match in pattern.finditer(source):
            # Group 2 is quoted name, group 3 is plain name
            name = match.group(2) or match.group(3) or "<unknown>"
            line = source[: match.start()].count("\n")
            col = match.start() - source.rfind("\n", 0, match.start()) - 1

            return_type = None
            if kind == BlockKind.FUNCTION and match.lastindex and match.lastindex >= 4:
                return_type = match.group(4)

            blocks.append(
                BlockDeclaration(
                    kind=kind,
                    name=name,
                    return_type=return_type,
                    range=Range(
                        start=Position(line=line, character=max(0, col)),
                        end=Position(line=line, character=max(0, col) + len(match.group(0))),
                    ),
                )
            )

    return blocks
