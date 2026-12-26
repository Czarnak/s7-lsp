"""Find-references provider (Phase 2).

Provides:
- Find all usages of a variable or member across all open documents
- Find all call sites of a function/FB across all open documents
- Find all uses of a UDT across the workspace
- Cross-file reference search for BlockSymbols
"""

from __future__ import annotations

import re

from lsprotocol import types as lsp

from s7_lsp.ast_nodes import ParsedDocument
from s7_lsp.features.utils import WordInfo, word_at_position
from s7_lsp.parsers.scl_parser import mask_non_code
from s7_lsp.semantic.scope import ScopeManager
from s7_lsp.semantic.symbol_table import (
    STRUCT_FIELD,
    BlockSymbol,
    Symbol,
    SymbolTable,
    VariableSymbol,
)


def get_references(
    document: ParsedDocument,
    position: lsp.Position,
    source: str,
    symbol_table: SymbolTable | None = None,
    include_declaration: bool = False,
    documents: dict[str, str] | None = None,
) -> list[lsp.Location]:
    """Return all reference locations for the symbol at *position*.

    Parameters
    ----------
    document:
        The parsed document in which the cursor resides.
    position:
        Zero-based line/character of the cursor.
    source:
        Raw source text of the document at *document.uri*.
    symbol_table:
        Workspace-wide symbol registry. If ``None``, returns ``[]``.
    include_declaration:
        When ``True``, prepend the symbol's definition location to the results.
    documents:
        Mapping of URI -> source text for all open documents. Used for
        cross-file scanning. When ``None``, only the current *source* is scanned.
    """
    # Step 1: extract the word under the cursor.
    word_info = word_at_position(source, position.line, position.character)
    if word_info is None or symbol_table is None:
        return []

    # Step 2: create scope manager and resolve the symbol.
    scope_manager = ScopeManager(symbol_table)
    symbol = _symbol_at(word_info, source, document.uri, scope_manager)
    if symbol is None:
        return []

    locations: list[lsp.Location] = []

    if isinstance(symbol, VariableSymbol):
        if word_info.prefix == "#":
            # '#name' is a variable of the block around the cursor: stay in this file.
            scan_docs = {document.uri: source}
            pattern = re.compile(r"\#" + re.escape(symbol.name) + r"\b", re.IGNORECASE)
        else:
            scan_docs = documents if documents is not None else {document.uri: source}
            pattern = _variable_pattern(symbol.name)

        for uri, doc_source in scan_docs.items():
            found = _find_occurrences(doc_source, pattern, uri, quoted_identifier=symbol.name)
            if not found:
                continue
            masked = mask_non_code(doc_source, quoted_identifier=symbol.name).splitlines()
            rows = doc_source.splitlines()
            locations.extend(
                loc for loc in found if _can_be_variable(symbol, loc, rows, masked, scope_manager)
            )

        if include_declaration:
            decl_location = _symbol_location(symbol)
            locations = [decl_location, *locations]

    elif isinstance(symbol, BlockSymbol):
        # Block: scan all open documents (or just current source).
        scan_docs = documents if documents is not None else {document.uri: source}

        # Match both quoted form "BlockName" and plain \bBlockName\b.
        pattern = re.compile(
            r'"' + re.escape(symbol.name) + r'"' + r"|" + r"\b" + re.escape(symbol.name) + r"\b",
            re.IGNORECASE,
        )

        for uri, doc_source in scan_docs.items():
            locations.extend(
                _find_occurrences(doc_source, pattern, uri, quoted_identifier=symbol.name)
            )

        if include_declaration:
            decl_location = _symbol_location(symbol)
            locations = [decl_location, *locations]

    return locations


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _find_occurrences(
    source: str, pattern: re.Pattern, uri: str, *, quoted_identifier: str | None = None
) -> list[lsp.Location]:
    """Scan *source* line-by-line for *pattern* and return LSP Location objects."""
    if not source:
        return []
    locations: list[lsp.Location] = []
    masked = mask_non_code(source, quoted_identifier=quoted_identifier)
    for line_num, line_text in enumerate(masked.splitlines()):
        for match in pattern.finditer(line_text):
            start_char = match.start()
            end_char = match.end()
            locations.append(
                lsp.Location(
                    uri=uri,
                    range=lsp.Range(
                        start=lsp.Position(line=line_num, character=start_char),
                        end=lsp.Position(line=line_num, character=end_char),
                    ),
                )
            )
    return locations


def _variable_pattern(name: str) -> re.Pattern:
    """Match *name* as a whole word, or only in quotes if it is not valid without them."""
    escaped = re.escape(name)
    return re.compile(
        rf"\b{escaped}\b" if name.isidentifier() else rf'(?<="){escaped}(?=")', re.IGNORECASE
    )


def _symbol_at(
    word_info: WordInfo, source: str, uri: str, scope_manager: ScopeManager
) -> Symbol | None:
    """Resolve the word under the cursor, including what it is a member of.

    ``Speed`` in ``#motor.Speed`` and ``#motor(Speed := 3)`` is the member of
    ``#motor``, not a variable of the block around it. Returns ``None`` when
    the owner is unknown.
    """
    line = word_info.start_line
    if word_info.prefix != "#":
        rows = source.splitlines()
        masked = mask_non_code(source, quoted_identifier=word_info.word).splitlines()
        owner = _owner_path(rows, masked, line, word_info.start_char, word_info.end_char)
        if owner is not None:
            path, owner_line = owner
            return _resolve_member(path, word_info.word, owner_line, uri, scope_manager)
    return scope_manager.resolve_name(word_info.word, uri, line)


def _can_be_variable(
    symbol: VariableSymbol,
    location: lsp.Location,
    rows: list[str],
    masked: list[str],
    scope_manager: ScopeManager,
) -> bool:
    """Tell whether a match of the name of *symbol* can be that variable.

    A match with an owner (``#motor.Speed``, ``#motor(Speed := 3)``) is decided
    by the type of the owner. One without is a variable of the block around it,
    or a start value (``Speed := 3``) in a data block. A match that belongs to
    something unknown is kept: an extra result is safer than a missing one.
    """
    uri = location.uri
    line = location.range.start.line
    start = location.range.start.character
    end = location.range.end.character
    if start > 0 and rows[line][start - 1] == '"':
        start -= 1

    # A match of a '#name' search starts with the '#', any other match follows it.
    hashed = rows[line][start] == "#" or rows[line][:start].endswith("#")
    if not hashed:
        owner = _owner_path(rows, masked, line, start, end)
        if owner is not None:
            path, owner_line = owner
            member = _resolve_member(path, symbol.name, owner_line, uri, scope_manager)
            return member is None or _is_same(member, symbol)

    own = scope_manager.resolve_name(symbol.name, uri, line)
    if isinstance(own, VariableSymbol) and _is_same(own, symbol):
        return True
    if uri == symbol.definition_uri and line == symbol.definition_range_start_line:
        return not hashed  # the declaration of a field in an inline STRUCT
    if hashed or isinstance(own, VariableSymbol):
        return False
    return _is_assigned(masked, line, end)


def _is_same(found: Symbol, symbol: VariableSymbol) -> bool:
    """Tell whether *found* is *symbol*, or its copy in another file.

    When a block is open in two files, a type lookup can return either copy.
    """
    if found == symbol:
        return True
    return (
        isinstance(found, VariableSymbol)
        and found.definition_uri != symbol.definition_uri
        and found.name.lower() == symbol.name.lower()
        and found.block_name.lower() == symbol.block_name.lower()
        and (found.section_kind == STRUCT_FIELD) == (symbol.section_kind == STRUCT_FIELD)
    )


# What follows a name that gets a value: "Speed :=", "Speed =>", "Speed[1].x :="
# Spaces are matched after each part only, so that there is one way to match them.
_ASSIGNED_RE = re.compile(r'"?\s*(?:(?:\[[^\]]*\]|\.(?:\s*\w+)?)\s*)*(?::=|=>)')


def _is_assigned(masked: list[str], line: int, end: int) -> bool:
    """Tell whether the name that stops at *end* gets a value there."""
    code_after = masked[line][end:]
    # The ':=' can be on a later line.
    while not code_after.strip(' \t"') and line + 1 < len(masked):
        line += 1
        code_after += masked[line]
    return _ASSIGNED_RE.match(code_after) is not None


def _owner_path(
    rows: list[str], masked: list[str], line: int, start: int, end: int
) -> tuple[str, int] | None:
    """Return what the name between *start* and *end* is a member of, and its line.

    The path ends with a dot, as in ``#motor.`` for both ``#motor.Speed`` and
    ``#motor(Speed := 3)``. It is empty if there is an owner that can't be read,
    and the result is ``None`` if the name has no owner.
    """
    code_before = masked[line][:start].rstrip()
    previous = line
    while not code_before and previous > 0:
        previous -= 1
        code_before = masked[previous].rstrip()
    if code_before.endswith(".") and not code_before.endswith(".."):
        return rows[line][:start], line

    if not _is_assigned(masked, line, end):
        return None
    bracket = _open_bracket(masked, line, start)
    if bracket is None:
        return None

    # The name in front of the bracket can be on an earlier line.
    line, end = bracket
    while line > 0 and not rows[line][:end].strip():
        line -= 1
        end = len(rows[line])
    callee = rows[line][:end].rstrip()
    if not callee or (masked[line][len(callee) - 1] == " " and callee[-1] != '"'):
        return "", line  # there is a comment in between
    return f"{callee}.", line


def _resolve_member(
    path: str, name: str, line: int, uri: str, scope_manager: ScopeManager
) -> Symbol | None:
    """Return the member *name* of *path*, which ends with a dot, or ``None`` if unknown."""
    info = word_at_position(f'{path}"{name}"', 0, len(path))
    if info is None or len(info.chain) < 2:
        return None

    # word_at_position() stops at a space around a dot, so the path can be cut off.
    head = len(path)
    for part in reversed(info.chain[:-1]):
        head = path.rfind(part, 0, head)
    if path[:head].rstrip().endswith("."):
        return None

    return scope_manager.resolve_member_chain(info.chain, uri, line)


def _open_bracket(masked: list[str], line: int, end: int) -> tuple[int, int] | None:
    """Return the position of the '(' that is still open before *end*, if any."""
    depth = 0
    while line >= 0:
        for char in range(end - 1, -1, -1):
            token = masked[line][char]
            if token == ";":
                return None
            if token == ")":
                depth += 1
            elif token == "(":
                if depth == 0:
                    return line, char
                depth -= 1
        line -= 1
        end = len(masked[line]) if line >= 0 else 0
    return None


def _symbol_location(symbol) -> lsp.Location:
    """Convert a Symbol's definition range to an LSP Location."""
    return lsp.Location(
        uri=symbol.definition_uri,
        range=lsp.Range(
            start=lsp.Position(
                line=symbol.definition_range_start_line,
                character=symbol.definition_range_start_char,
            ),
            end=lsp.Position(
                line=symbol.definition_range_end_line,
                character=symbol.definition_range_end_char,
            ),
        ),
    )
