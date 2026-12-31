"""Shared feature utilities for S7-LSP.

Provides:
- word_at_position(): extract the SCL identifier under the cursor
- get_context(): detect syntactic context at the cursor
- WordInfo: frozen dataclass holding word info and source range
- ContextKind: enum of possible syntactic contexts

This module has NO project or lsprotocol dependencies — pure Python only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto

# ---------------------------------------------------------------------------
# ContextKind
# ---------------------------------------------------------------------------


class ContextKind(Enum):
    """Syntactic context at a cursor position, determined by backwards scan."""

    AFTER_DOT = auto()  # Cursor is immediately after '.' → member completion
    AFTER_HASH = auto()  # Cursor is immediately after '#' → variable completion
    INSIDE_QUOTES = auto()  # Cursor is between "..." → block name completion
    INSIDE_CALL = auto()  # Cursor is inside function-call parentheses → named param completion
    TYPE_POSITION = (
        auto()
    )  # Cursor is after ':' in a variable declaration context → type completion
    GENERAL = auto()  # Everything else → keyword/general completion


# ---------------------------------------------------------------------------
# WordInfo
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WordInfo:
    """Information about the SCL identifier under the cursor.

    Attributes:
        word:       The identifier text (without any sigil like '#' or '"').
        prefix:     The sigil that preceded the word: '#', '"', or ''.
        start_line: 0-based line of the word start (including prefix sigil).
        start_char: 0-based character offset of the word start (including prefix sigil).
        end_line:   0-based line of the word end (exclusive).
        end_char:   0-based character offset of the word end (exclusive).
        chain:      For member-access chains the full token list, e.g.
                    ['#struct', 'field'] when cursor is on 'field' in '#struct.field'.
                    Array indexes and '^' are left out, so '#list[1]^.field'
                    gives ['#list', 'field'].
                    For simple identifiers this is a list with just the full token
                    (prefix + word) or the word alone when no prefix.
    """

    word: str
    prefix: str
    start_line: int
    start_char: int
    end_line: int
    end_char: int
    chain: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _get_line(source: str, line: int) -> str | None:
    """Return the text of the given 0-based line (without trailing newline), or None."""
    lines = source.splitlines(keepends=True)
    if line < 0 or line >= len(lines):
        return None
    return lines[line].rstrip("\r\n")


def _ident_end(row: str, start: int) -> int:
    """Return the exclusive end index of an SCL identifier body beginning at start."""
    end = start
    while end < len(row) and (row[end].isalnum() or row[end] == "_"):
        end += 1
    return end


def _ident_start(row: str, col: int) -> int:
    """Return the inclusive start of the identifier body that contains col."""
    start = col
    while start > 0 and (row[start - 1].isalnum() or row[start - 1] == "_"):
        start -= 1
    return start


def _skip_suffixes_left(row: str, pos: int) -> int:
    """Walk left from pos over any array indexes and dereferences.

    From the last character of ``#list[#i + 1]^`` this returns the position of
    the ``t``. Returns -1 when an index has no opening bracket on this line.
    """
    while pos >= 0 and row[pos] in "]^":
        if row[pos] == "]":
            depth = 0
            in_quotes = False  # a quoted name may contain brackets
            while pos >= 0:
                ch = row[pos]
                if ch == '"':
                    in_quotes = not in_quotes
                elif not in_quotes and ch == "]":
                    depth += 1
                elif not in_quotes and ch == "[":
                    depth -= 1
                    if depth == 0:
                        break
                pos -= 1
        pos -= 1
    return pos


def _collect_chain_left(row: str, token_start: int) -> list[str]:
    """Walk left from token_start collecting dot-separated tokens.

    Returns the list of preceding tokens in order (leftmost first). Array
    indexes and dereferences are left out: ``#list[1]^.speed`` gives ``#list``.
    token_start is the character index of the first character of the current
    token (already including any '#' prefix).
    """
    segments: list[str] = []
    left = token_start - 1

    while left >= 0 and row[left] == ".":
        end = _skip_suffixes_left(row, left - 1)
        if end < 0:
            break
        if row[end] == '"':
            # Quoted segment: find opening quote
            start = row.rfind('"', 0, end)
            if start == -1:
                break
        else:
            start = _ident_start(row, end + 1)
            if start > end:
                break
        if start > 0 and row[start - 1] == "#":
            start -= 1
        segments.insert(0, row[start : end + 1])
        left = start - 1

    return segments


# ---------------------------------------------------------------------------
# word_at_position
# ---------------------------------------------------------------------------


def word_at_position(source: str, line: int, character: int) -> WordInfo | None:
    """Extract the SCL word (identifier) at the given 0-based line/character.

    Handles three identifier forms:
    - Plain:          myVar
    - Hash-prefixed:  #localVar
    - Quoted:         "GlobalDB"

    Also handles member-access chains: if cursor is on `field` in
    `#struct.field`, returns `field` as the word and provides
    `chain = ['#struct', 'field']`.

    Returns None when the cursor is on whitespace, an operator, or any
    character that is not part of an SCL identifier.
    """
    row = _get_line(source, line)
    if row is None:
        return None

    col = character
    if col >= len(row):
        return None

    ch = row[col]

    # ---- cursor is on '#' sigil -------------------------------------------
    if ch == "#":
        # The '#' is a sigil, not part of the ident body.
        # Return the following identifier if present.
        ident_start = col + 1
        if ident_start >= len(row) or not (row[ident_start].isalpha() or row[ident_start] == "_"):
            return None
        ident_end = _ident_end(row, ident_start)
        word = row[ident_start:ident_end]
        left_segs = _collect_chain_left(row, col)
        chain = [*left_segs, f"#{word}"]
        return WordInfo(
            word=word,
            prefix="#",
            start_line=line,
            start_char=col,
            end_line=line,
            end_char=ident_end,
            chain=chain,
        )

    # ---- cursor is on opening '"' -------------------------------------------
    if ch == '"':
        close = row.find('"', col + 1)
        if close == -1:
            # Unclosed quote — still return what we have
            word = row[col + 1 :]
            return WordInfo(
                word=word,
                prefix='"',
                start_line=line,
                start_char=col,
                end_line=line,
                end_char=len(row),
                chain=[f'"{word}"'],
            )
        word = row[col + 1 : close]
        left_segs = _collect_chain_left(row, col)
        chain = [*left_segs, f'"{word}"']
        return WordInfo(
            word=word,
            prefix='"',
            start_line=line,
            start_char=col,
            end_line=line,
            end_char=close + 1,
            chain=chain,
        )

    # ---- cursor may be inside a quoted string (between open and close '"') --
    # Count how many '"' characters appear in the line before col.
    # If odd, the cursor is inside a quoted string (the last unmatched '"' is
    # the opening quote).
    quote_positions = [i for i, c in enumerate(row[:col]) if c == '"']
    if len(quote_positions) % 2 == 1:
        # Cursor is inside a quoted string.
        open_q = quote_positions[-1]
        close = row.find('"', col)
        if close == -1:
            close_end = len(row)
            word = row[open_q + 1 :]
        else:
            close_end = close + 1
            word = row[open_q + 1 : close]
        left_segs = _collect_chain_left(row, open_q)
        chain = [*left_segs, f'"{word}"']
        return WordInfo(
            word=word,
            prefix='"',
            start_line=line,
            start_char=open_q,
            end_line=line,
            end_char=close_end,
            chain=chain,
        )

    # ---- plain or hash-preceded identifier ----------------------------------
    if not (ch.isalnum() or ch == "_"):
        return None

    # Digits can occur under the cursor, but cannot start an unquoted identifier.
    body_start = _ident_start(row, col)
    if not (row[body_start].isalpha() or row[body_start] == "_"):
        return None

    body_end = _ident_end(row, col)
    word = row[body_start:body_end]

    # Check for '#' prefix immediately left of body_start
    prefix = ""
    token_start = body_start
    if body_start > 0 and row[body_start - 1] == "#":
        prefix = "#"
        token_start = body_start - 1

    left_segs = _collect_chain_left(row, token_start)
    full_token = f"{prefix}{word}" if prefix else word
    chain = [*left_segs, full_token]

    return WordInfo(
        word=word,
        prefix=prefix,
        start_line=line,
        start_char=token_start,
        end_line=line,
        end_char=body_end,
        chain=chain,
    )


# ---------------------------------------------------------------------------
# get_context
# ---------------------------------------------------------------------------


def get_context(source: str, line: int, character: int) -> ContextKind:
    """Detect the syntactic context at the given 0-based line/character.

    Uses backwards scanning from the cursor position — no full parsing needed.

    Returns one of the ContextKind enum values.
    """
    lines = source.splitlines(keepends=False)

    # Build a flat character list from the beginning up to (line, character).
    chars: list[str] = []
    for i, src_line in enumerate(lines):
        if i < line:
            chars.extend(src_line)
            chars.append("\n")
        else:
            chars.extend(src_line[:character])
            break

    if not chars:
        return ContextKind.GENERAL

    # ---- INSIDE_QUOTES check ------------------------------------------------
    # Count '"' chars on the current logical line going backwards.
    # If the count is odd, the cursor is inside a quoted string.
    quote_count = 0
    for i in range(len(chars) - 1, -1, -1):
        c = chars[i]
        if c == "\n":
            break  # quoted identifiers cannot span lines in SCL
        if c == '"':
            quote_count += 1

    if quote_count % 2 == 1:
        return ContextKind.INSIDE_QUOTES

    # ---- Immediately preceding non-whitespace character ---------------------
    idx = len(chars) - 1
    while idx >= 0 and chars[idx] in (" ", "\t"):
        idx -= 1

    if idx < 0:
        return ContextKind.GENERAL

    prev_ch = chars[idx]

    if prev_ch == ".":
        return ContextKind.AFTER_DOT

    if prev_ch == "#":
        return ContextKind.AFTER_HASH

    # ---- INSIDE_CALL: unmatched '(' scanning backwards ---------------------
    paren_depth = 0
    for i in range(len(chars) - 1, -1, -1):
        c = chars[i]
        if c == ")":
            paren_depth += 1
        elif c == "(":
            if paren_depth == 0:
                return ContextKind.INSIDE_CALL
            paren_depth -= 1

    # ---- TYPE_POSITION: ':' (not ':=') preceding the cursor ----------------
    # Pattern: <ident> <ws>* ':' <ws>* cursor
    # Walk backwards from end of chars, skip optional identifier, skip
    # whitespace, then look for ':' that is not part of ':='.
    i = len(chars) - 1
    # Skip partial identifier characters
    while i >= 0 and (chars[i].isalnum() or chars[i] == "_"):
        i -= 1
    # Skip whitespace
    while i >= 0 and chars[i] in (" ", "\t"):
        i -= 1
    if i >= 0 and chars[i] == ":":
        # Check that what follows ':' (at i+1) is not '='
        if i + 1 < len(chars) and chars[i + 1] == "=":
            pass  # assignment operator
        else:
            return ContextKind.TYPE_POSITION

    return ContextKind.GENERAL
