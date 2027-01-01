# Architecture

```
  user                proxy and other agents           scripts
   |                              |                            |
 web page                        MCP                     command line     entry points
   +------------------------------+----------------------------+
                                  |  HTTP on 127.0.0.1
                                core                                     rules + SQLite
                                  ^
            +---------------------+---------------------+
      session adapters                           GitHub adapter          adapters
            |                                           |
       agent hosts                                pull requests
```

| Layer | Responsible for | Knows about hosts |
|---|---|---|
| **Core** | Data, ordering, mismatch rules, change history | No |
| **Entry points** | Web page, MCP server, command line. They call the same API and hold no rules | No |
| **Adapters** | Reading outside state and reporting it in neutral terms; waking a host where possible | Yes, one each |

The launcher starts the core and the configured adapters and restarts them when they fail. It sits on the adapter side, because it has to know which adapters exist.

## Where the code is

| Path in `src/heimdl/` | Layer |
|---|---|
| `core.py`, `wording.py`, `texts.py`, `texts.json` | Core. `wording.py` turns change rows into sentences; `texts.json` holds everything the page says, in both languages |
| `server.py`, `mcp_server.py`, `tb.py`, `client.py`, `web/` | Entry points |
| `adapters/`, `run.py` | Adapters and the launcher |

## Direction of data

- **The board is downstream.** It reads from session hosts and GitHub and never writes to them. An outside source does not need to know the board exists.
- **Agents write judgement** through an entry point. **Adapters write facts** through separate endpoints into separate tables.
- **The one path back is an answer.** The proxy collects the user's answers from the board. If the board is down, the user answers in chat and work continues.

## Optional sources

A source runs only when it is configured. There are three cases:

| Source | What the user sees |
|---|---|
| Not configured | Nothing. No empty field, no placeholder, no change in layout |
| Configured and readable | The fact, with the time it was read in the details |
| Configured but unreadable | "Unreadable". Everything else keeps working |

## Checks that protect the layers

- No host name or path appears in the core or the entry points.
- The core tests pass with every adapter removed.

## Running it

One Python process for the core, one for each adapter, and a SQLite file. The core listens only on the local machine. Remote access, for example from a phone, goes through a private tunnel the user sets up, and its origin must be allowed explicitly.

To write a new adapter, see [Adapters](adapters.md).
