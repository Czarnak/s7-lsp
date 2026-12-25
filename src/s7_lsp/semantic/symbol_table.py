"""Symbol table for cross-reference resolution (Phase 2).

Provides:
- Registration of all declared symbols (blocks, variables) per document URI
- Per-document invalidation and rebuild
- Lookup by name (case-insensitive for block and variable names)
- Cross-file block/variable registry
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from s7_lsp.ast_nodes import BlockDeclaration, BlockKind, VarDeclaration, VarSectionKind

# The parser puts these in front of the type an array or reference is made of.
# They can repeat: "ARRAY OF REF_TO Motor".
WRAPPER_PREFIX_RE = re.compile(r"^(?:ARRAY OF |REF_TO )+")

# Section kind of a structure field, which has no VAR section of its own.
STRUCT_FIELD = "STRUCT field"

# ─── Symbol Dataclasses ───────────────────────────────────────


@dataclass(frozen=True)
class Symbol:
    """A named entity in the source code."""

    name: str
    kind: str  # "block" | "variable"
    definition_uri: str
    definition_range_start_line: int
    definition_range_start_char: int
    definition_range_end_line: int
    definition_range_end_char: int


# Forward reference: VariableSymbol is referenced in BlockSymbol.
# We define VariableSymbol first so it is available when BlockSymbol is constructed.


@dataclass(frozen=True)
class VariableSymbol(Symbol):
    """A variable in a block's VAR section, or a field of a structure."""

    type_name: str = ""
    section_kind: str = "VAR"  # one of the VAR* section kind strings, or STRUCT_FIELD
    block_name: str = ""
    fields: tuple[VariableSymbol, ...] = ()  # Fields of an inline STRUCT


@dataclass(frozen=True)
class BlockSymbol(Symbol):
    """A top-level block declaration (FB, FC, OB, DB, TYPE)."""

    block_kind: str = "FUNCTION_BLOCK"  # "FUNCTION_BLOCK"|"FUNCTION"|"OB"|"DB"|"TYPE"
    return_type: str | None = None
    # VAR_INPUT + VAR_OUTPUT + VAR_IN_OUT variables only
    parameters: tuple[VariableSymbol, ...] = field(default_factory=tuple)
    # All variables across all VAR sections, or the fields of a TYPE
    all_variables: tuple[VariableSymbol, ...] = field(default_factory=tuple)


# ─── Section kind mapping ─────────────────────────────────────

_VAR_SECTION_KIND_NAMES: dict[VarSectionKind, str] = {
    VarSectionKind.VAR: "VAR",
    VarSectionKind.VAR_INPUT: "VAR_INPUT",
    VarSectionKind.VAR_OUTPUT: "VAR_OUTPUT",
    VarSectionKind.VAR_IN_OUT: "VAR_IN_OUT",
    VarSectionKind.VAR_TEMP: "VAR_TEMP",
    VarSectionKind.VAR_GLOBAL: "VAR_GLOBAL",
    VarSectionKind.VAR_EXTERNAL: "VAR_EXTERNAL",
    VarSectionKind.VAR_CONSTANT: "CONSTANT",
    VarSectionKind.VAR_RETAIN: "VAR",
}

_PARAMETER_SECTION_KINDS: set[VarSectionKind] = {
    VarSectionKind.VAR_INPUT,
    VarSectionKind.VAR_OUTPUT,
    VarSectionKind.VAR_IN_OUT,
}

_BLOCK_KIND_NAMES: dict[BlockKind, str] = {
    BlockKind.FUNCTION_BLOCK: "FUNCTION_BLOCK",
    BlockKind.FUNCTION: "FUNCTION",
    BlockKind.ORGANIZATION_BLOCK: "OB",
    BlockKind.DATA_BLOCK: "DB",
    BlockKind.TYPE: "TYPE",
}


# ─── SymbolTable ──────────────────────────────────────────────


class SymbolTable:
    """Tracks all symbols across a workspace.

    Internal storage:
      _blocks: dict[str, list[BlockSymbol]]
          lowercase block name -> live BlockSymbols in registration order
      _document_blocks: dict[str, list[BlockSymbol]]
          uri -> blocks registered from that document
    """

    def __init__(self) -> None:
        self._blocks: dict[str, list[BlockSymbol]] = {}
        self._document_blocks: dict[str, list[BlockSymbol]] = {}

    # ── Public API ────────────────────────────────────────────

    def add_from_document(self, uri: str, blocks: list[BlockDeclaration]) -> None:
        """Register all symbols from a parsed document.

        If the URI already has symbols registered, they are removed first
        (automatic per-document invalidation).

        Parameters
        ----------
        uri:
            The document URI (e.g. ``file:///path/to/file.scl``).
        blocks:
            A list of :class:`~s7_lsp.ast_nodes.BlockDeclaration` objects
            produced by the parser.
        """
        # Invalidate old entries for this URI first.
        self.remove_document(uri)

        registered_blocks: list[BlockSymbol] = []

        for block in blocks:
            block_symbol = self._build_block_symbol(uri, block)
            key = block_symbol.name.lower()
            self._blocks.setdefault(key, []).append(block_symbol)
            registered_blocks.append(block_symbol)

        self._document_blocks[uri] = registered_blocks

    def remove_document(self, uri: str) -> None:
        """Remove all symbols that were registered from *uri*."""
        if uri not in self._document_blocks:
            return
        for block in self._document_blocks.pop(uri):
            name_key = block.name.lower()
            remaining = [sym for sym in self._blocks.get(name_key, []) if sym.definition_uri != uri]
            if remaining:
                self._blocks[name_key] = remaining
            else:
                self._blocks.pop(name_key, None)

    def lookup_block(self, name: str) -> BlockSymbol | None:
        """Case-insensitive block name lookup.

        Returns ``None`` if no block with that name is registered.
        """
        matches = self._blocks.get(name.lower())
        if not matches:
            return None
        return matches[-1]

    def lookup_all_blocks(self, name: str) -> list[BlockSymbol]:
        """Return every registered symbol for *name* (case-insensitive).

        Unlike lookup_block(), returns all definitions so callers can detect
        cross-document duplicates.
        """
        return list(self._blocks.get(name.lower(), []))

    def lookup_variable(self, name: str, block_name: str) -> VariableSymbol | None:
        """Find a variable by name within a specific block.

        Comparison is case-insensitive for both *name* and *block_name*.
        Returns ``None`` if the block or variable is not found.
        """
        block = self.lookup_block(block_name)
        if block is None:
            return None
        name_lower = name.lower()
        for var in block.all_variables:
            if var.name.lower() == name_lower:
                return var
        return None

    def lookup_variable_in_block(self, name: str, block: BlockSymbol) -> VariableSymbol | None:
        """Find a variable by name within a concrete block symbol."""
        name_lower = name.lower()
        for var in block.all_variables:
            if var.name.lower() == name_lower:
                return var
        return None

    def get_all_blocks(self) -> list[BlockSymbol]:
        """Return all registered :class:`BlockSymbol` objects."""
        return [block for blocks in self._blocks.values() for block in blocks]

    def get_variables_in_block(self, block_name: str) -> list[VariableSymbol]:
        """Return all variables declared in the named block.

        Returns an empty list if the block is not found.
        """
        block = self.lookup_block(block_name)
        if block is None:
            return []
        return list(block.all_variables)

    def get_block_at(self, uri: str, line: int) -> BlockSymbol | None:
        """Return the block that contains *line* in *uri*, or ``None``.

        A block is considered to contain *line* when::

            block.definition_range_start_line <= line <= block.definition_range_end_line
        """
        if uri not in self._document_blocks:
            return None
        for block in self._document_blocks[uri]:
            if (
                block.definition_uri == uri
                and block.definition_range_start_line <= line <= block.definition_range_end_line
            ):
                return block
        return None

    def lookup_variable_type_block(self, variable: VariableSymbol) -> BlockSymbol | None:
        """Return the block/type referenced by a variable's type name."""
        return self.lookup_block(variable.type_name)

    def get_members(self, variable: VariableSymbol) -> tuple[VariableSymbol, ...]:
        """Return what can follow *variable* after a dot.

        These are the fields of its inline STRUCT, or the variables of the block
        or type it is declared with. For an array or reference, they are the
        members of one element or of the variable it points to.
        """
        if variable.fields:
            return variable.fields
        block = self.lookup_block(WRAPPER_PREFIX_RE.sub("", variable.type_name))
        return block.all_variables if block is not None else ()

    # ── Legacy helpers (kept for backward compatibility) ──────

    def clear(self) -> None:
        """Remove all symbols from all documents."""
        self._blocks.clear()
        self._document_blocks.clear()

    def lookup(self, name: str) -> Symbol | None:
        """Look up any symbol by name (blocks only for now)."""
        return self.lookup_block(name)

    def find_references(self, name: str) -> list[object]:
        """Find all references to a symbol. STUB."""
        return []

    # ── Private helpers ───────────────────────────────────────

    def _build_block_symbol(self, uri: str, block: BlockDeclaration) -> BlockSymbol:
        """Construct a :class:`BlockSymbol` from a :class:`BlockDeclaration`."""
        r = block.range
        block_kind_str = _BLOCK_KIND_NAMES.get(block.kind, str(block.kind))

        # A TYPE has fields, every other block has VAR sections.
        all_vars: list[VariableSymbol] = [
            self._build_variable_symbol(uri, block.name, STRUCT_FIELD, decl)
            for decl in block.fields
        ]
        param_vars: list[VariableSymbol] = []

        for section in block.var_sections:
            section_kind_str = _VAR_SECTION_KIND_NAMES.get(section.kind, str(section.kind))
            is_param_section = section.kind in _PARAMETER_SECTION_KINDS

            for decl in section.declarations:
                var_sym = self._build_variable_symbol(uri, block.name, section_kind_str, decl)
                all_vars.append(var_sym)
                if is_param_section:
                    param_vars.append(var_sym)

        return BlockSymbol(
            name=block.name,
            kind="block",
            definition_uri=uri,
            definition_range_start_line=r.start.line,
            definition_range_start_char=r.start.character,
            definition_range_end_line=r.end.line,
            definition_range_end_char=r.end.character,
            block_kind=block_kind_str,
            return_type=block.return_type,
            parameters=tuple(param_vars),
            all_variables=tuple(all_vars),
        )

    def _build_variable_symbol(
        self, uri: str, block_name: str, section_kind: str, decl: VarDeclaration
    ) -> VariableSymbol:
        """Construct a :class:`VariableSymbol`, including the fields of an inline STRUCT."""
        r = decl.range
        return VariableSymbol(
            name=decl.name,
            kind="variable",
            definition_uri=uri,
            definition_range_start_line=r.start.line,
            definition_range_start_char=r.start.character,
            definition_range_end_line=r.end.line,
            definition_range_end_char=r.end.character,
            type_name=decl.type_name,
            section_kind=section_kind,
            block_name=block_name,
            fields=tuple(
                self._build_variable_symbol(uri, block_name, STRUCT_FIELD, field_decl)
                for field_decl in decl.fields
            ),
        )
