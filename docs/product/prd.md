# Product requirements

## The user

One person who runs several pieces of work at once through AI agents. They check in many times a day, often from a phone.

They do not talk to every agent. The agents work in three levels:

| Level | Role | What it is |
|---|---|---|
| 1. **Proxy** | Acts for the user: talks with them, dispatches, reviews, keeps the board up to date | A chat bot or a session |
| 2. **Controller** | Runs one area of work from start to finish | A session |
| 3. **Worker** | Does a single step for a controller | Usually a subagent |

The board shows level 2: what the controllers are getting done. Workers do not appear.

## The problem

- **Too many windows to remember.** Session monitors are organised by session, but people think in tasks. A task may pass through several sessions, and one session may serve several tasks.
- **Reports from agents are not enough.** Agents forget and omit. Something other than the agent must check.
- **Status pages go stale.** If an update is expensive, it will not happen.

## The promise

Within ten seconds of opening the board, the user knows what is waiting for them, what is moving and what just changed. They can decide on the spot, and the decision reliably reaches the proxy.

## Principles

1. **Place gives context.** A question appears on the task it concerns, and that task moves to the front.
2. **Loud means act.** Strong colour is reserved for what needs the user. Everything normal is quiet or absent.
3. **Judgement and facts stay separate.** Contradictions are shown, not resolved silently.
4. **Updates are cheap.** An agent fills in fields; the page is generated.
5. **A card is a result.** "Photos come back after a restore" is a card. "Rerun the checks" is a step and belongs in that card's next action.
6. **No host is special.** Moving to another agent host keeps every space and every record.

## What it must do

| Need | Specified in |
|---|---|
| Group work into spaces and tasks, with real dependencies | [Tasks and dependencies](../specs/tasks-and-dependencies.md) |
| Ask, answer and confirm that the answer arrived | [Decisions and messages](../specs/decisions-and-messages.md) |
| Read sessions and pull requests, and expose contradictions | [Facts and mismatches](../specs/facts-and-mismatches.md) |
| Show all of it at a glance | [Pages](../specs/pages.md) |
| Let any agent read and write | [Interfaces](../specs/interfaces.md) |

## Non-goals

- **Dispatching work.** The board never starts a session, sends it text or picks the next job.
- **Managing a queue.** A separate queue may be displayed. The board works fully without one.
- **Monitoring terminals or token use.** Session monitors already do this.
- **Multiple users and permissions.** It is a personal tool on one machine. It records who wrote what, and that is enough.
- **Kanban columns, drag and drop, Gantt charts, priorities, statistics, search.** None of them help the user decide faster.

## How we know it works

After a week of daily use:

1. The user no longer needs to ask "how is it going?".
2. Few reported mismatches are false alarms. If many are, fix the rules before adding features.
