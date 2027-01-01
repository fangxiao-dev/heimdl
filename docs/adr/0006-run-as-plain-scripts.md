# 0006. Run as plain scripts, not as an installed package

Status: accepted, 2027-01-01

## Context

A stranger should be able to run the board with Python and nothing else. Making `src/heimdl/` an installable package would need either an install step or an environment variable before the first command.

## Decision

The modules are run as scripts (`python src/heimdl/server.py`) and import each other by their plain names. There is no `pyproject.toml`.

## Consequences

- Cloning is installing. MCP hosts point at one file.
- The modules cannot be imported as `heimdl.core`. Publishing to a package index would mean changing the imports and adding packaging metadata.
