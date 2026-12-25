"""Scope manager for symbol resolution at a cursor position (Phase 2).

Provides:
- Visible variable lookup based on cursor position
- Block-at-position delegation
- Name resolution with local scope priority over global scope
- Member path resolution of any length (e.g. "MyDB".motor.speed)
"""

from __future__ import annotations

from s7_lsp.semantic.symbol_table import BlockSymbol, Symbol, SymbolTable, VariableSymbol


class ScopeManager:
    """Resolves visible symbols at a given cursor position.

    The ScopeManager is stateless — it does not own the SymbolTable and does
    not mutate it. All methods are synchronous and pure: given the same
    SymbolTable state they return the same result.

    Parameters
    ----------
    symbol_table:
        The workspace-wide symbol registry to query.
    """

    def __init__(self, symbol_table: SymbolTable) -> None:
        self._symbol_table = symbol_table

    # ── Public API ────────────────────────────────────────────

    def get_visible_variables(self, uri: str, position_line: int) -> list[VariableSymbol]:
        """Return all variables visible at the given cursor position.

        Looks up which block contains *position_line* in *uri*, then returns
        all :class:`~s7_lsp.semantic.symbol_table.VariableSymbol` objects
        declared in that block. Returns an empty list when the cursor is not
        inside any block.

        Parameters
        ----------
        uri:
            Document URI (e.g. ``file:///path/to/file.scl``).
        position_line:
            Zero-based line number of the cursor.
        """
        block = self._symbol_table.get_block_at(uri, position_line)
        if block is None:
            return []
        return list(block.all_variables)

    def get_block_at_position(self, uri: str, position_line: int) -> BlockSymbol | None:
        """Return the block that contains *position_line* in *uri*, or ``None``.

        Delegates directly to
        :meth:`~s7_lsp.semantic.symbol_table.SymbolTable.get_block_at`.

        Parameters
        ----------
        uri:
            Document URI.
        position_line:
            Zero-based line number of the cursor.
        """
        return self._symbol_table.get_block_at(uri, position_line)

    def lookup_variable_type_block(self, variable: VariableSymbol) -> BlockSymbol | None:
        """Return the block/type referenced by a variable's type name."""
        return self._symbol_table.lookup_variable_type_block(variable)

    def resolve_name(self, name: str, uri: str, position_line: int) -> Symbol | None:
        """Resolve a single identifier to its :class:`Symbol`.

        Resolution order:

        1. Local variable in the block containing the cursor (highest priority).
        2. Global block name (case-insensitive).

        Returns ``None`` if the name cannot be resolved.

        Parameters
        ----------
        name:
            The identifier to resolve.
        uri:
            Document URI.
        position_line:
            Zero-based line number of the cursor.
        """
        # 1. Try local variable in the enclosing block.
        block = self._symbol_table.get_block_at(uri, position_line)
        if block is not None:
            var = self._symbol_table.lookup_variable_in_block(name, block)
            if var is not None:
                return var

        # 2. Try global block name lookup.
        block_sym = self._symbol_table.lookup_block(name)
        if block_sym is not None:
            return block_sym

        return None

    def resolve_member_chain(self, parts: list[str], uri: str, position_line: int) -> Symbol | None:
        """Resolve a member path such as ``["#motor", "gear", "ratio"]``.

        The first part is a variable of the enclosing block or a global block.
        Its sigil decides which: ``#motor`` is always the variable and
        ``"Motor"`` always the block. Without a sigil the variable wins, as in
        :meth:`resolve_name`. Every further part is looked up in the members of
        the part before it.

        Returns ``None`` if any part is unknown, or for fewer than two parts.

        Parameters
        ----------
        parts:
            Ordered list of identifier segments, with or without their sigils.
        uri:
            Document URI.
        position_line:
            Zero-based line number of the cursor.
        """
        if len(parts) < 2:
            return None

        head, *member_names = parts
        name = _strip_sigils(head)
        root: Symbol | None
        if head.startswith('"'):
            root = self._symbol_table.lookup_block(name)
        else:
            root = self.resolve_name(name, uri, position_line)
            if head.startswith("#") and isinstance(root, BlockSymbol):
                return None

        for member_name in member_names:
            if isinstance(root, BlockSymbol):
                members = root.all_variables
            elif isinstance(root, VariableSymbol):
                members = self._symbol_table.get_members(root)
            else:
                return None
            wanted = _strip_sigils(member_name).lower()
            root = next((m for m in members if m.name.lower() == wanted), None)

        return root


def _strip_sigils(token: str) -> str:
    """Return the bare name of ``#name``, ``"name"`` or ``#"name"``."""
    return token.removeprefix("#").strip('"')
