# Heimdl

**A lightweight decision board for supervising many AI coding sessions.**

[简体中文](README.zh-CN.md)

Open it, and within ten seconds you know:

- what is waiting for **your decision**
- what is moving
- what just changed

Answer on the page, and your agents pick it up. Any agent that supports MCP can use the board. Session state is read automatically from Claude Code; adapters can add other hosts.

> **Status: pre-release.** The code is being moved into this repository, so there is nothing to install yet. Progress: [migration](docs/implementations/2027-01-01-initial-migration/README.md).

## Who does what

One proxy, many controllers, one board.

```mermaid
flowchart LR
    U([You]) <--> P[Proxy]
    subgraph H["Shown on Heimdl"]
        direction TB
        C1[Controller A]
        C2[Controller B]
    end
    P --> C1 & C2
    C1 --> W1[Workers]
    C2 --> W2[Workers]
```

| Level | Role | What it is |
|---|---|---|
| 1. **Proxy** | Acts for you: talks with you, dispatches, reviews | A bot or a session |
| 2. **Controller** | Runs one area of work from start to finish | A session |
| 3. **Worker** | Does a single step | Usually a subagent |

## What makes it different

- **Decisions sit on the task they belong to.** There is no separate inbox to match back to its context.
- **Judgement and facts are kept apart.** Agents write what they think is going on. Programs read whether a session is running and whether a pull request is merged. When the two disagree, the board says so.
- **Answers are acknowledged.** You see saved, seen and processed. If nobody picks your answer up, the page tells you.
- **No host is special.** Agents connect through MCP or the command line. Support for a particular host lives in a small adapter.

It runs on your machine, with the Python standard library and SQLite. There is no build step.

## Documentation

Start at the [documentation map](docs/README.md). The interface is in Chinese for now; English will follow.

## Why the name

Heimdl is short for Heimdall, the watchman of Norse myth who sees into every realm. Here, each controller looks after a realm.

## License

[MIT](LICENSE)
