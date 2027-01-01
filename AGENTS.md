# Guide for agents

Heimdl is a local board that shows one person how work is going across many agent sessions. The user talks to one **proxy** (a bot or a session). The proxy dispatches to **controllers**, each running one area of work, sometimes with **workers** of their own. The board shows the controllers' level.

## Read first

1. [docs/README.md](docs/README.md): where each kind of document lives.
2. [docs/product/prd.md](docs/product/prd.md): who it is for and what it refuses to do.
3. The spec for the area you are changing, in [docs/specs/](docs/specs/README.md).

## Rules that are easy to break

- The core and the entry points must not contain the name or a path of any host. Host knowledge belongs in an adapter.
- Never merge what an agent claims with what a program read. Store and show them separately.
- If a fact cannot be read, show that. Do not show the last known value as current.
- Optional sources stay optional. With a source switched off, the page and the API look as if it did not exist.
- Standard library only, and no build step.
- Use fictional data in tests, examples and screenshots. Never commit a real board database.

## Finishing a change

1. Update the spec in the same change as the behaviour.
2. Add an ADR if you chose between real alternatives.
3. Add a hands-on note if you hit a trap the code does not reveal.
4. Delete the folder under `docs/implementations/` once its lasting content has moved.
