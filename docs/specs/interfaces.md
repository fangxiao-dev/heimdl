# Interfaces

The web page, the MCP server and the command line all call the same local HTTP API. None of them has rules of its own. This page states what callers can rely on; the [API reference](api.md) lists the fields.

## HTTP

- It listens on `127.0.0.1` only. Requests with a `Host` or `Origin` that is neither local nor explicitly allowed are refused.
- Bodies are UTF-8 JSON, and times are Unix seconds.
- Every write names its writer.
- A write returns what was actually stored. Without that response, an agent must not claim that something was recorded.
- A write to tasks, decisions or claims also returns the mismatches in that space.
- A write to tasks can carry a `reminder` that the space summary has fallen behind them.
- Errors say what was wrong and how to correct it.

## MCP

| Tool | Purpose |
|---|---|
| `board_status` | Read the current state: everything, one space, one task, or only what changed since a cursor |
| `board_update` | Create or change tasks and spaces |
| `board_ask` | Ask the user for a decision |
| `board_inbox` | Collect answers and messages |
| `board_resolve` | Record that one was handled, with its result |
| `board_claim` | Take or release responsibility for a space |

Write tools return only what changed, plus the mismatches in that space. `board_status` lists under `ready` the tasks whose waits have all arrived, and under `review` the [lists to look at again](tasks-and-dependencies.md#looking-again).

An MCP server cannot wake an idle agent. To be woken, an agent keeps the wait command running, or its host's adapter does the waking.

## Command line

The command line offers the same operations for scripts and for hosts without MCP. Unless it is given a session name (`--me` or `TB_SESSION`), `inbox` only reads: it marks nothing as seen. In addition, `wait` blocks until an uncollected answer or message appears in the caller's spaces, prints it and exits; with `--hints` it also returns for a hint or for a [list to look at again](tasks-and-dependencies.md#looking-again). While it runs, the board counts that session as listening.
