# Waits that clear themselves

Status: design approved. Steps 0 to 3 merged, step 4 in review.

Decisions proposed here: [ADR 0007](../../adr/0007-checked-waits-are-fields.md), [ADR 0008](../../adr/0008-reminders-are-pulled-by-the-proxy.md).

## Problem

A task that waits stays waiting until somebody remembers to look.

1. "Waiting for that pull request" is a sentence. Nothing clears it, and the pull request often belongs to another task, possibly in another space.
2. Some waits were never real: queue order written as a wait, a condition nobody asked for, or a merge that blocks a release but not the work.
3. A reply from outside unblocks something indirectly and nobody connects the two.

## Goal

When what a task waits for has happened, the board shows it as able to move, to anyone who looks. Where a program cannot decide, the board reminds the proxy. Waking the proxy is welcome where the host allows it and is never required.

Out of scope: starting work, closing tasks, changing the dispatch queue.

## Checked waits

| Field | Meaning | Checked by |
|---|---|---|
| `waits_for` (exists) | Tasks in the same space | The core |
| `waits_for_prs` (new) | Pull request links, from anywhere | The core, from facts an adapter reports |
| `waiting_on` (exists) | Anything else, in words | Nobody |
| `needed_for` (new, optional) | Which step cannot be done without it | Nobody; shown next to the wait |

`waits_for_prs` takes `add_` and `remove_` like the other lists. The GitHub adapter reads the links of every unfinished task that waits on them.

**A link condition is met only after a read said merged.** The core already keeps the last successful read of each link, which a failed or stale read does not replace, and a merge cannot be undone, so the task cannot be blocked again. Never read, unreadable, open, draft and closed are all unmet. This rule is separate from the existing reading of `#12` in text, which treats closed as a result and stays as it is.

**A task is cleared** when it has at least one condition in `waits_for` or `waits_for_prs`, all of them are met, and `waiting_on` is empty. `cleared` is a new field. The existing `ready` keeps its meaning (every task in `waits_for` is closed), but the page and the dependency view stop saying "prerequisites done" while a link is still unmet, and an unmet link shows the task as waiting.

A new commit or review on a waited pull request neither clears the task nor reminds anyone.

As with `waits_for` today, a stage that still says "waiting" does not keep a task blocked: the task shows as stalled, and the reminder quotes the stage. An outside condition that must keep blocking belongs in `waiting_on`.

A cleared task that is not paused is not folded as waiting, `brief` lists it under `ready`, and the dependency view puts it in the first column ("能推进") even without lines. Its state does not change: a planned task stays planned. A paused task does not move.

**Reminders** reuse the existing wait checks that are returned with writes and in `brief`, never on the page: conditions met (extended to links), a waited link currently closed without merging, a pull request named in `waiting_on` that should move into `waits_for_prs`, and, on the blocked task, a prerequisite whose pull requests are all merged but which nobody has closed. That last one only reminds; nothing is closed automatically. They are computed from the current facts, so a link that was already closed when first read is reported too.

Doing work one item at a time is not a wait. The tool descriptions currently tell agents to put queue order in `waiting_on`; they will say to use `planned` instead.

Old writing keeps working. Text in `waiting_on` and in the stage is read as it is today.

## Review lists

No scheduler: each list is derived from the data and the time.

| List | Contains | Delivered |
|---|---|---|
| `cleared` | Cleared tasks the session running the space has not been told about, including paused ones | At once |
| `dead` | Waited links closed without merging, likewise | At once |
| `overdue` | Blocked tasks whose wait started or was last confirmed 6 hours ago or more; those without `needed_for` come first | All together, at most every 6 hours |
| `paused` | Paused tasks, marked when their conditions are met | All together, once a day |

**Blocked** means unfinished, not paused, not cleared, and with an unmet condition, a `waiting_on` or a stage that says it is waiting. Tasks waiting for the user are left out, because they already ask the user. A session that stopped with a question is left to the existing mismatches. A list is delivered whenever it is not empty.

**The clock** (`wait_since`) restarts only when the value of a wait changes: `waits_for`, `waits_for_prs`, `waiting_on`, or a stage that says it is waiting. Waits that exist at upgrade have no start and are due at once, so the first review sees all of them. The proxy confirms with `recheck: true`. That is stored apart: it is not a content write, adds nothing to the change history and does not move anything on the page.

**Delivery** follows the claim rule that already exists for answers. `brief` and `board_status` (overview and delta) always show the current lists and consume nothing. `tb wait --hints` and `board_inbox` deliver them on the schedule above to the session that runs the space, and `wait` exits only when there is something to deliver. Delivery is remembered per space, not per reader.

## Replies from outside

For full links that a blocked task waits on or names in `waiting_on`, the GitHub adapter also reads comments. Bare `#12` is not followed, since it does not say which repository. The core keeps, for each link, the identifiers of the comments it has seen; a failed read changes nothing. Comments by authors listed in the adapter's configuration, such as the proxy's own account, are ignored.

A comment newer than the wait, not seen before, becomes a `replies` entry with author, time and the text as written. No model is needed.

## Model scan (optional)

A separate adapter. It is off by default: it calls a model when the launcher configuration has a `scan` entry, there is an API key and somebody has switched it on in the settings panel. Without the entry it does not exist. The user brings their own key, and one sentence in the README or the settings panel says what is sent to the model provider.

**When.** At most every 2 hours, and only if some task is blocked and there is at least one record not yet sent. The time of the last attempt and the position reached are stored, so restarts and failures do not add calls.

**Input.** The blocked tasks (space and key, title, waits, `needed_for`, age) and the oldest unsent records: content changes of tasks, decisions, messages, pull request states and replies, each with its number. Confirmations, collection marks, claims, session flapping and the scan's own output are not records. The request has one total size limit. Records are sent whole and what does not fit goes next time; only a single record larger than the limit is cut.

**Output.** A few leads: a task, one line, and the record numbers it rests on. The core drops a lead unless the task is blocked and every number was in that request. The same task and records are never reported twice.

Leads go into the review channel above. They change no task, create no decision and are not shown on the page.

## The dispatch queue

Why a task is blocked is recorded only on the board. A queue item that stands for a board task should not carry its own copy of the wait; if the queue ever needs it, it reads it from the board. The board still stores no reference to queue items ([ADR 0005](../../adr/0005-queue-is-separate-and-optional.md)).

## What the page gains

A wait on a link reads like any other ("waiting for #12 to merge"), `needed_for` appears in the task, cleared tasks move to the first column, and the settings panel has one more switch when the scan is configured. Nothing else is added: reminders and deliveries do not touch ordering or "changed" marks. New words on the page go into `texts.json` in both languages; what only agents read stays as it is.

## Steps

Each step is one pull request with its spec changes, and leaves the board working if the next never happens.

| Step | Contains | Proven by | Needs |
|---|---|---|---|
| 0. Wording | The English wording fixes noted in the review of the English interface | Existing wording tests | — |
| 1. Checked waits | `waits_for_prs`, `needed_for`, merged record, `cleared`, dependency view, `brief.ready`, the reminders, changed tool descriptions | A, with no lines, waits for a link bound by a task B that is still open, in another space; merging clears A. Closed without merging does not clear A and is reminded. Never read, unreadable and stale clear nothing; a failed read after a merge keeps A cleared. A with one task done and one link open is not cleared. A is told when a prerequisite's pull requests are merged but it is not closed. An old database opens, and old text waits read as before | — |
| 2. Review lists | `wait_since`, `recheck`, `overdue` and `paused`, then `cleared` and `dead`, delivery | With a fake clock: listed after 6 hours, absent for 6 hours after confirming; paused only in the daily list; old waits due at once; nothing to report means no delivery; `board_status` delta keeps the lists | `overdue` and `paused` alone need nothing; the other two need step 1 |
| 3. Replies | Comment reading in the GitHub adapter, `replies` | Fake `gh`: a new comment appears once; six between two reads all count; ignored authors do not; a failed read loses nothing | 2 |
| 4. Model scan | Adapter, launcher entry, switch in the settings panel, leads | Fake model: no call when nothing is blocked or nothing changed, and none without the configuration entry or a key; restarts and failures add no calls; leads naming a task not blocked, or a record not sent, are dropped | 2; replies only if 3 |

No step calls a real model in development or tests.

## Done when

The requirement's six demonstrations run on fictional data:

1. A waits for a pull request that belongs to B, with no lines between them. When it merges, A appears as able to move. If it is closed without merging, A is not cleared and is flagged for another look.
2. When GitHub cannot be read, nothing is reported as cleared.
3. A task waiting 6 hours appears in the overdue list; once confirmed as still waiting, it does not appear again for 6 hours.
4. Set-aside tasks are in neither sweep and appear once a day.
5. With nothing blocked, or nothing changed, the model is not called.
6. A lead from a fake model that points at a task or record that does not exist is discarded.

## Decided at review

- A cleared task with no dependency lines appears in the first column of the dependency view.
- A merged pull request is the only outside condition for now.
- "Set aside" is the existing `paused` state; the daily list may include things nobody plans to do.
- Replies may be sent to the model provider as written. Marking tasks private, to keep them away from models, was dropped.
- Leads are for the proxy and are not shown on the page.
- A stage that still says "waiting" does not keep a task blocked.
- `needed_for` is optional. The overdue list shows tasks without it first.

## Upgrading and going back

The database gains two columns on tasks (`waits_for_prs`, `needed_for`). It happens on first start; nothing is rewritten or removed.

An earlier version opens the upgraded database and keeps working, including creating and changing tasks. It does not know the new fields: a task that waits only on a link looks unblocked there (running or stalled), and the values come back when the newer version runs again.

To go back: stop the board, start the earlier version. To keep the database exactly as it was, copy `board.db` (with its `-wal` and `-shm` files, while stopped) before the first start of the new version.
