# Specs

Each spec describes what Heimdl does **today**. Plans belong in [implementations](../implementations/README.md), and reasons belong in [ADRs](../adr/README.md).

| Spec | Covers |
|---|---|
| [Tasks and dependencies](tasks-and-dependencies.md) | Spaces, tasks, states, waiting |
| [Decisions and messages](decisions-and-messages.md) | Asking, answering, confirmation, claims |
| [Facts and mismatches](facts-and-mismatches.md) | What programs read, and how contradictions appear |
| [Pages](pages.md) | What the user sees and where |
| [Interfaces](interfaces.md) | HTTP, MCP and command-line rules |
| [API reference](api.md) | Endpoints, fields, tools and commands |

Change a spec in the same pull request as the behaviour. If a spec and the code disagree, one of them has a bug: find out which before changing either.
