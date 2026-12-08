<!--
PR title: use a conventional commit, for example `fix(parser): accept REAL# typed literals`.
Types: feat, fix, refactor, perf, test, docs, build, ci, chore.
Scopes: parser, semantic, features, server, resources.
A feat: or fix: title adds the enhancement or bug label automatically.

Tick every box that is true. In "Parser and server impact", delete the items
that do not apply instead of leaving them unticked.
-->

## Summary

<!-- What changed and why. -->

## Related issue

<!-- `Closes #123` closes the issue when this PR merges; `Refs #123` only links it. -->

## Type of change

- [ ] `feat`: new feature
- [ ] `fix`: bug fix
- [ ] `refactor`: restructuring without behavior change
- [ ] `perf`: performance improvement
- [ ] `test`: test-only change
- [ ] `docs`: documentation only
- [ ] `build`: dependencies, `pyproject.toml`, `uv.lock`, or packaging
- [ ] `ci`: GitHub Actions workflows
- [ ] `chore`: other maintenance
- [ ] **Breaking change**: changes the command line, the server's settings, or which files it handles (migration notes are in the Summary)

## Components touched

- [ ] Parser and grammar (`src/s7_lsp/parsers/`, `ast_nodes.py`)
- [ ] Semantic checks (`src/s7_lsp/semantic/`)
- [ ] Editor features (`src/s7_lsp/features/`)
- [ ] Server and workspace (`server.py`, `workspace.py`, `__main__.py`)
- [ ] Tests (`tests/`)
- [ ] Documentation (`*.md`)
- [ ] CI or packaging (`.github/`, `pyproject.toml`, `uv.lock`)

## Verification

The same checks CI runs:

- [ ] `ruff check src/` passes
- [ ] `ruff format --check src/` passes
- [ ] `mypy src/s7_lsp/ --ignore-missing-imports` passes
- [ ] `pytest -q -p no:cacheprovider` passes
- [ ] New or changed behavior is covered by tests that fail without the change

Editor check (tick one):

- [ ] Tested in an editor. Editor and version: <!-- e.g. Neovim 0.11, VS Code 1.99 -->
- [ ] Unit tests only
- [ ] Not applicable; no runtime behavior change (docs, CI, or tests only)

## Parser and server impact

<!-- Delete the items that do not apply. -->

- [ ] Grammar change: the snippet from the issue is a test in `tests/test_parsers.py`, and code TIA Portal accepts now parses without diagnostics
- [ ] Grammar change: no new ambiguity or slowdown; parse time checked on a large file (the Earley parser re-parses the whole document on every change)
- [ ] Grammar change: declarations still reach the AST (VAR sections, types, and positions), not only the absence of syntax errors
- [ ] New or changed diagnostic: severity, message, and range checked; no new warnings on code that TIA Portal accepts
- [ ] New LSP capability: registered in `server.py` and listed under Features in `README.md`

## Documentation

- [ ] User-visible changes are documented in `README.md` (Supported Languages, Features, or Roadmap)

## Notes for the reviewer

<!-- Risky parts, anything you are unsure about, and follow-ups deliberately left out of this PR. -->
