# Heimdl

**A lightweight decision board for supervising many AI coding sessions.**

[简体中文](README.zh-CN.md)

Open it, and within ten seconds you know:

- what is waiting for **your decision**
- what is moving
- what just changed

Answer on the page, and your agents pick it up. Any agent that supports MCP can use the board. Session state is read automatically from Claude Code; adapters can add other hosts.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/board-dark.png">
  <img alt="A Heimdl space called Checkout v2. One task asks whether to keep guest checkout and offers two options, one marked as suggested. Below it, tasks in progress show their pull request status, a waiting task is folded into one line, and a small warning mark flags a task whose session has ended." src="docs/images/board-light.png">
</picture>

> **Status: pre-release.** It works from a clone; there is no versioned release yet.

## Who does what

One proxy, many controllers, one board.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/roles-dark.svg">
  <img alt="You steer a single proxy, which steers Controller A and Controller B, and each controller dispatches to its workers. Heimdl, a decision board, shows the controllers: A is running, B needs a decision. The proxy sends Heimdl updates and picks up answers; you see and decide there." src="docs/images/roles-light.svg">
</picture>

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

## Try it

You need Python 3.10 or newer, and nothing else: no packages and no build step.

```sh
git clone https://github.com/fangxiao-dev/heimdl
cd heimdl
python src/heimdl/server.py --port 4800 --db data/example.db
```

In a second terminal, in the same folder, fill it with made-up data:

```sh
python examples/demo_board.py --url http://127.0.0.1:4800
```

Open <http://127.0.0.1:4800>. The board trusts session facts for five minutes and pull request facts for thirty; run the script again to refresh them.

## Use it

Start an empty board. Its database is `data/board.db`.

```sh
python src/heimdl/server.py
```

Options: `--port` (default 4720), `--db`, `--lang` (`en`, the default, or `zh`), `--user` (the name your answers are recorded under; see below) and `--allow-origin`. With the launcher, set `"lang"` in its configuration.

The board listens on `127.0.0.1` only. To reach it from a phone, put a private tunnel in front of it and allow that origin: `--allow-origin https://board.example.net`.

**Your name.** Answers and messages written on the page are recorded under one name, and only those are handed to agents as yours. A new board uses `user`. Set another with `--user`, or with `"user"` in the launcher configuration. A database made by an earlier private version is recognised only by options picked on its page. If it has none, set the name explicitly, or earlier messages will not reach agents.

## Connect an agent

Agents write to the board through MCP or the command line. The server must be running.

MCP, for any host that supports stdio servers:

```json
{
  "mcpServers": {
    "heimdl": {
      "command": "python",
      "args": ["/path/to/heimdl/src/heimdl/mcp_server.py", "--by", "my-host"]
    }
  }
}
```

In Claude Code:

```sh
claude mcp add --scope user heimdl -- python /path/to/heimdl/src/heimdl/mcp_server.py --by claude-code
```

Command line:

```sh
python src/heimdl/tb.py --by proxy update '{"space": "Website", "intro": "The new company website."}'
python src/heimdl/tb.py --by proxy task "Website" pages --title "Write the pages"
python src/heimdl/tb.py --by proxy ask "Website" "Which domain?" --task pages --option "example.org" --option "example.net"
python src/heimdl/tb.py brief
```

Both talk to `http://127.0.0.1:4720`; use `--url` or `TB_URL` for another address. The six MCP tools and every command are described in the [API reference](docs/specs/api.md).

## Optional: read sessions and pull requests

Adapters report what sessions and pull requests are actually doing, so the board can point out where that differs from what agents wrote. Copy `run.example.json` to `run.json`, edit it, and start everything with one command:

```sh
python src/heimdl/run.py --config run.json
```

- `github` needs the [GitHub CLI](https://cli.github.com/), signed in. It also reads new comments on the links tasks are waiting on, and only reads. Put accounts to leave out, such as your agent's own or a noisy bot, in `"ignore_authors": ["name"]`.
- `claude_code` reads background session state. Map a registered name to a job id, or set `discover` to the number of hours to pick up live sessions automatically. Add `"desktop": true` to read sessions of the Claude desktop app as well. With the session digest on, their recent messages are sent to the model provider too.
- `hermes` reports a question the proxy asked in chat. It reads a small file that a hook on the host writes.

**Model scan.** Add `"scan": {}` to `run.json`, provide an API key (`DEEPSEEK_API_KEY`) and switch it on in the settings panel: a model then looks for blocked tasks that may be able to move, at most every two hours, and leaves leads for your agent. It is **off by default**, and agents have no command to switch it on. Switched on, it sends blocked tasks, new changes, the comments read on their links and pull request titles to the model provider, so they leave this machine. Without the entry it does not exist.

**Session digest.** `claude_code` can ask an inexpensive model for a one-line summary of each session. It is **off by default**. Turning it on sends session names and recent messages to the model provider.

## Documentation

Start at the [documentation map](docs/README.md). The page is available in English and Chinese. Messages meant only for agents, such as tool descriptions, are still in Chinese.

## Why the name

Heimdl is short for Heimdall, the watchman of Norse myth who sees into every realm. Here, each controller looks after a realm.

## License

[MIT](LICENSE)
