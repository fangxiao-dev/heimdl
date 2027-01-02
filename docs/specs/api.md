# API reference

The field-level companion of [Interfaces](interfaces.md). Values the page shows (mismatch and change `text`, `copy_text`, the errors it can run into) follow `--lang`. Values meant only for agents, such as `status_text`, command and tool errors and the reminders after a write, are in Chinese.

## Conventions

- Base address `http://127.0.0.1:4720`. Bodies are UTF-8 JSON; a `POST` needs `Content-Type: application/json`.
- `Host` and `Origin` must be local, or the origin given with `--allow-origin`.
- Every write takes `by`, the writer's name. Answers and messages written under the [user's name](#the-users-name) are the user's.
- `waiters[]` names the agents that sent a heartbeat for a space in the last 30 seconds; `agent_waiting` is true when there is one.
- A failure is `{"error": "..."}` with status 400 (bad argument or not allowed in this state), 403 (origin), 404 (no such thing) or 500.
- Times are Unix seconds. Other paths serve the files in `web/`.

### The user's name

Set with `server.py --user`, or `"user"` in the launcher configuration. Without it, the server takes the name that has answered most decisions on the page in this database, and `user` for a new one. `GET /api/spaces` returns it as `user`; the page writes under it.

## Writing

A write returns what was stored. `update`, `ask`, `answer`, `done`, `claim` and `release` also return `wrote` (the change rows recorded: `[seq, kind, ref, field]`) and `mismatches` for that space, or `mismatches_unavailable: true` if they could not be read.

| Endpoint | Arguments |
|---|---|
| `POST /api/update` | `by space`, and any of `intro summary project_dir links new_name tasks[] messages[{task, text}]`. A new space needs `intro` |
| `POST /api/ask` | `by space question`; `task background options[] suggestion session` |
| `POST /api/answer` | `by id`; `choice note via` (`page` or `chat`), `result session` |
| `POST /api/message` | `by space text`; `task` |
| `POST /api/inbox` | `by`; `space session mine new_only hints review`. Returns `decisions messages read_only`, and with `review` the [lists to look at again](tasks-and-dependencies.md#looking-again) it delivers |
| `GET /api/replies` | `links` whose comments are worth reading |
| `POST /api/facts/replies` | `by`, `links[]` of `{url, comments[]}` with `id author bot at text link`. Only links that were read are sent |
| `POST /api/recheck` | `by`; `space` and `keys[]`, or `overdue: true` with an optional `space`. Returns `rechecked` |
| `POST /api/done` | `by id result`; `withdraw`, `revised` (required when the answer was revised) |
| `POST /api/claim`, `POST /api/release` | `by session space` |
| `POST /api/heartbeat` | `by`; `space session`. Marks someone as listening for 30 seconds |
| `POST /api/archive`, `POST /api/unarchive` | `by space`; `task` (without it, the space). Returns `archived`. Archiving is refused while a question on it is open. Used by the page; no MCP tool or command calls them |
| `POST /api/dismiss`, `POST /api/restore` | `by session`. Delete, or undo deleting, the record of a session nobody owns. Returns `hidden`. Used by the page only |
| `POST /api/settings` | `by`; `digest_enabled` (boolean), `digest_interval` (60 to 3600 seconds), `scan_enabled` (boolean). The two switches are independent, both off by default, and set from the page; no MCP tool or command sets them |
| `POST /api/facts/sessions` | `by sessions[{name, state, question, detail, ref, cwd, link, error, updated_at, children, discovered}]` |
| `POST /api/facts/prs` | `by prs[{url, state, ci, title, error, review, mergeable}]` |
| `POST /api/facts/digest` | `by available results[]` |
| `POST /api/scan` | `by available`. Returns `request`: what to ask the model now, or `null`. Asking for it records the time |
| `POST /api/facts/scan` | `by`, `batch` (from the request); `leads[]` of `{task, line, records[]}`, `usage{in, out}`, `error`, `answered` |

### Task fields

`key` (required), `title` (required for a new task), `status`, `next`, `waiting_on`, `needed_for`, `state` (`active planned paused done`), `group`, `stage` (at most 12 characters), and the lists `waits_for`, `waits_for_prs` (full `https` links), `sessions`, `prs`, `related`. `recheck: true` confirms that the task still waits; sent alone it changes nothing else. Sending a list replaces it; `add_<name>` and `remove_<name>` change one entry. Only the fields sent are changed, and one request succeeds or fails as a whole.

## Reading

| Endpoint | Returns |
|---|---|
| `GET /api/texts` | `lang` and the wording for the page in that language |
| `GET /api/spaces` | Home. `spaces[]` in display order, each with its `activity`, `summary_at` (when the summary was last written or confirmed, `null` without one), `messages` (the user's space-level messages: unhandled, and handled within the last day) and `reach` (`waiting away gone none`: whether a message can be delivered now); `unassigned[]` (each with `since` and `deletable`), `archived[]` of `{kind, space, key, title, at}`, `digest`, `scan` (`null` when no scanner runs), `user`, `lang`, `cursor`, `now` |
| `GET /api/space?name=` | One space: its fields, `owner`, `tasks[]`, `decisions[]` and `loose_messages[]` not tied to a task, `done_messages[]` (the user's space-level messages handled within the last day), `reach`, `groups[]`, `queued[]`, `tucked`, `graph`, `session_mismatches[]`, `unassigned[]`, `pending_count`, `waiters`, `agent_waiting`, `updated_at`, `updated_by`, `cursor` |
| `GET /api/task?space=&task=` | A task card with all its decisions and messages, `related_tasks` and the latest 50 `changes` |
| `GET /api/brief[?space=]` | A short overview for agents: unfinished `tasks`, open `decisions` and `messages`, `ready` (cleared tasks), `review` (`leads answered replies overdue paused cleared dead`), `spaces` with `owner`, `mismatches`, `hints`, `cursor`, and `closed` keys when one space is asked for. Archived tasks and spaces are still listed, with `archived: true` |
| `GET /api/changes?since=` | Up to 500 changes after a cursor, each with a readable `text`, and the new `cursor` |
| `GET /api/prs`, `GET /api/watched` | For adapters: links to read, and session names to keep watching |
| `GET /api/digest` | For the digest: switch, interval and where each session stands |

### Task card

The stored task fields (including `closed_at`, `updated_at`, `updated_by`, `wait_since`, `checked_at`) plus:

- `display_state`: `running waiting stalled planned paused done`. The rules are in [Tasks and dependencies](tasks-and-dependencies.md#displayed-state).
- `decisions[]`, `messages[]`: not yet processed.
- `facts[]`: one per bound session: `name state question waiting detail error read_at updated_at link reply`, `progress_at` (when the session last moved), and `doing` (titles of the running tasks it is on).
- `pr_facts[]`: `url state ci title error read_at review conflict`. `state` is `open draft merged closed unread unreadable`; `ci` is `failed pending incomplete passed none` or empty.
- `waits[{key, title, done}]`, `ready` (every task in `waits_for` is closed), `pr_waits[{url, met, state}]`, `cleared`, `stuck[]` (prerequisites that only need closing), `named[]` (links `waiting_on` names that should move into `waits_for_prs`), `passed[]`, `unknown[]`, `blocks`: see [Waiting](tasks-and-dependencies.md#waiting).
- `pr_refs[]`: pull request links named in the task's text.
- `mismatches[]`, `pending`, `folded`, `changed_at`, `seq`.

### Space layout

- `groups[{name, tasks[], closed[], done, total}]` lists task keys in display order. `queued[]` holds planned and paused tasks that need nothing.
- `tucked` maps the key of a waiting task that may be folded away to a short name of what it waits for.
- `graph` is the dependency view of unfinished tasks: `columns[[key]]` by longest path, `edges[[before, after]]`, `outside[]` (nothing on the board before it, but waiting on something else), `lone[]` (no edges at all), `held` (task → titles of paused tasks it waits on, directly or not), `loops[]`, and `done` (count).

### Decisions and messages

A decision: `id` (`d1`) `space task question background options suggestion session choice note via answered_at answered_by revised seen_at seen_by done_at done_by result status status_text unseen_overdue copy_text created_at created_by asking`. `asking` is the question the named session was showing for this decision. `status` is `open saved seen processed withdrawn`. A message: `id` (`m1`) `space task text by at` with the same status fields; a message from an agent has status `note`.

### Mismatches

`{space, session, kind, loud, text, tasks[]}`. `loud` ones are shown prominently to the user.

| `kind` | Meaning |
|---|---|
| `waiting_unasked` | A session is waiting and no decision covers its question |
| `maybe_lost` | The user answered, and the session still shows the old question after 10 minutes |
| `unattached` | A live session belongs to no task |
| `ended` | An active task whose sessions have all stopped |
| `hanging` | An active task still lists a stopped session beside a live one |
| `card_behind`, `both_quiet` | A session moved on, or it and its task have been still, for two hours |
| `card_idle` | An active task with no session has not been written for four hours |
| `stage_done`, `stage_bare_wait`, `stale_wait` | The stage says finished, waiting for nothing named, or working while a wait remains |
| `prs_merged` | Every pull request is merged or closed and the task was not written since |
| `waits_done`, `wait_unknown` | What was waited for has arrived, or cannot be told |
| `wait_closed`, `wait_stuck`, `wait_move` | An awaited link was closed unmerged, a prerequisite only needs closing, or a merge is written as words |
| `unreadable` | A bound session cannot be read |

## MCP

`server.py` must be running. Start `mcp_server.py` with `--url`, `--by` (writer name) and `--session` (this session's registered name; remembered after a claim).

| Tool | Arguments |
|---|---|
| `board_status` | `space task since` |
| `board_update` | `space intro summary project_dir links new_name tasks messages by` |
| `board_ask` | `space task question background options suggestion session by` |
| `board_inbox` | `space session by`. Without `space`, only the spaces this session claimed |
| `board_resolve` | `id result chat_words withdraw revised by` |
| `board_claim` | `space session release by` |

Write tools return `ok` with the id or fields that changed, and `mismatches` when the space has any. `board_status` without `since` returns the overview and a `cursor`; with `since` it returns other writers' changes (the last per field), `own` (what this process wrote, names only), `open` items, `mismatches` and the next `cursor`.

## Command line

`python src/heimdl/tb.py [--url U] [--by NAME] [--me SESSION] <command>`. `TB_URL`, `TB_BY` and `TB_SESSION` stand in for the options.

| Command | Purpose |
|---|---|
| `brief [space]`, `show <space> [task]`, `changes --since N` | Read |
| `update <json or ->`, `task <space> <key> [--title --status --next --stage --state --group --waiting-on --needed-for ...]` | Write tasks. Lists: `--session --pr --related --waits-for --waits-for-pr`, each with `--add-` and `--remove-` forms |
| `ask <space> <question> [--task --background --option --suggestion --session]` | Ask the user |
| `inbox [--space]`, `done <id> <result>`, `chat <id> <words> [--result]` | Handle answers. Without `--me` or `TB_SESSION`, `inbox` only reads and marks nothing, with or without `--space` |
| `claim <space> <session>`, `release <space> <session>` | Responsibility for a space |
| `recheck <space> <key>...`, `recheck --overdue [space]` | Confirm that tasks still wait |
| `wait --me SESSION [--space X] [--hints]` | Block until an uncollected answer or message arrives, or with `--hints` a hint or a list to look at again, print it, exit 0 |

## Session digest

Off by default. See [Facts and mismatches](facts-and-mismatches.md#digest-optional). The model and endpoint come from `digest` in the launcher configuration; the key comes from the `DEEPSEEK_API_KEY` environment variable or `~/.claude/secrets/deepseek.key` and is never stored or logged.

## Model scan

Started only when the launcher configuration has `scan`. See [Looking again](tasks-and-dependencies.md#model-scan). It uses the same key as the session digest and its own model and endpoint, with the same defaults.

## Launcher configuration

`port`, `db` (relative to the configuration file; default `data/board.db` in the repository), `lang` (`en` by default, or `zh`; passed to the server and the adapters), `user`, `allow_origin`, `link_schemes` (link schemes to allow for [chat links](pages.md#open-the-chat) besides `http` and `https`; none by default), `digest{model, endpoint}`, `scan{model, endpoint}` (present, even as `{}`, starts the scanner; no model is called until it is switched on in the settings panel) and `adapters`:

| Adapter | Settings |
|---|---|
| `claude_code` | `sessions` (registered name → job id, or with `desktop` a `local_…` ID), `interval` (seconds, default 30, under 300), `discover` (hours, default 24, 0 to switch off), `jobs_dir`, `desktop` (`true` also reads [desktop sessions](facts-and-mismatches.md#claude-desktop-sessions-optional); off by default) |
| `github` | `interval` (seconds, default 300); `ignore_authors` (accounts whose comments are not reported) |
| `hermes` | `file`, `interval`. The file holds an object such as `{"name": "my-proxy", "question": "", "at": 1700000000}` (`at` in Unix seconds), written by a hook after each reply; an empty `question` means it asked nothing. `chat` is a link that opens that proxy's chat, reported as the session's link |
