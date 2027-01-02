# Adapters

An adapter translates one outside source into the board's neutral terms. It runs as its own process and talks to the core over HTTP, so a crash in one does not stop the board.

## A session adapter may do three things

1. **Report facts.** Translate the host's session state into `running`, `waiting`, `done`, `failed` or `unreadable`, and include the exact question if the session is asking one.
2. **Wake a session** when the user has answered, if the host allows it.
3. **Claim a space** for the session now responsible for it.

All three are optional. Agents in a host without an adapter can still read and write through MCP. They only lose automatic state and wake-ups.

## Rules

- Report only what the host states formally. Do not guess from wording whether a session is asking something.
- Bind sessions by a registered name, not by the host's session ID. IDs change when a session is replaced.
- Report `unreadable` with a reason when reading fails. Never repeat the previous value.
- Keep credentials out of the configuration file, the database and the logs.
- Never write to the outside source.

## Existing adapters

| Adapter | Reads |
|---|---|
| `claude_code` | Background session state, optionally desktop app sessions, and optionally a short digest of recent messages |
| `github` | Pull request state, review, conflicts and checks |
| `hermes` | Whether the proxy asked the user something in chat, from a small file a hook on the host writes (such as `{"name": "my-proxy", "question": "", "at": 1700000000}`, `at` in Unix seconds) |

The digest sends session text to the configured model provider. That makes it the one feature that sends session content off the machine. It is off by default, and its switch says so.
