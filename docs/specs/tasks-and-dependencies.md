# Tasks and dependencies

## Spaces

A space has a unique name and an introduction of at most 100 characters that says what belongs in it. The introduction is required when the space is created. A space can also hold a summary of overall progress, a project directory and links.

## Tasks

A task has a key that is unique within its space and does not change. Its title, status, next action, group, stage, bound sessions and pull request links can all change.

- `stage` is at most 12 characters.
- A group is stated explicitly. It is never guessed from the title.
- Only the fields that are sent are changed. One request may change several tasks, and it succeeds or fails as a whole.

| State | Meaning |
|---|---|
| `planned` | Not started |
| `active` | In progress |
| `paused` | Set aside |
| `done` | Closed |

Changing the title, status, next action, stage, outside wait or prerequisites of a closed task is rejected unless the same request also sets its state.

**Closing is always a judgement.** A merged pull request never closes a task. The board only points out that the task has not been updated since.

## Waiting

| Field | Use |
|---|---|
| `waits_for` | Tasks in the same space that must finish first |
| `waiting_on` | Someone or something outside the board, in words |
| `related` | Connected, but not blocking |

`waits_for` rejects a key that does not exist, the task itself, and any cycle. When every task in the list is closed, the board reports that the wait is over.

### Waits read from text

When `waits_for` is empty but a task says it is waiting, the board also recognises a wait from its words: a pull request number that exactly one other task binds, or the full title or key of another task in `waiting_on`. These are shown and drawn like listed prerequisites, but they never declare the task unblocked as a whole: when one of them arrives the board says which. What it cannot tell is reported as unknown.

A dependency means the later task **cannot** proceed. Doing tasks one at a time by choice is not a dependency and must not be recorded as one.

## Displayed state

For an active task, the first matching row applies:

| Shown as | When |
|---|---|
| Waiting | It has an outside wait, or an unfinished prerequisite |
| Stalled | Its prerequisites are all closed, but its stage is empty or still says it is waiting |
| Waiting | Its stage says it is waiting |
| Stalled | Its stage says it is finished |
| Waiting | All its sessions have stopped, and one of them left a question |
| Stalled | All its sessions have stopped |
| Running | Otherwise |
