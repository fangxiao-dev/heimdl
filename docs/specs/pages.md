# Pages

The page is in English or Chinese, as the server was started (`--lang`, English by default). Both sets of wording live in `src/heimdl/texts.json`. What the user or an agent wrote is shown as written. This document describes behaviour, not wording.

## Home

One card for each space: name, overall progress, and the most urgent decision if there is one. Spaces with decisions come first, then those with prominent mismatches, then the most recently changed.

## Space: header

Back, the space name and the view switch share one line; the switch moves to its own line when they do not fit. The overall progress sits below. The header does not count the decisions waiting: they are visible in the list, in yellow.

## Tidying

There is one kind of card. A space is a card; an unassigned session that needs attention is a card too, with its name, how long it has been waiting, and its question in the same bar a space uses for a decision. Unassigned sessions that need nothing stay behind the flag beside the heading.

Actions that arrange the board are behind one control, the “…” at the top right of the thing they act on, always visible.

| On | Actions |
|---|---|
| A space card, a task row, a row in the queue | Archive. Greyed, with the reason, while a question on it needs the user |
| An unassigned session | Delete. Greyed, with the reason, while it runs or if it runs a space |
| The page heading | Archived: the list of everything put away, each with Restore |

An action says it was done only after the server reports it. Archiving and deleting can be undone from the message that reports them, and undo reverses only that one action. The rules for what comes back by itself are in [ADR 0010](../adr/0010-tidying-is-the-persons.md).

## Open the chat

When the session that claimed a space reports a link, the space page header and the task drawer show **Open chat**. Nothing is shown without one, and the home page says nothing about it. The link is there whether or not that session is on duty.

Only `http`, `https` and the schemes named in `link_schemes` are passed to the page; `javascript`, `file`, `data` and `vbscript` cannot be named. The extra schemes apply to this button only: links written by agents stay `http` and `https`. A link with an extra scheme opens in place, so no empty tab is left behind.

In the drawer, "session ended, card still open" is not shown in red while the task has an open question or its stage says it is waiting for a person. The agent running the space is still told.

## Messages to a space

A space card's “…” offers a message to the session that runs the space; it opens in the card and blocks nothing else. The space page has the same entry beside its heading, which jumps to the box at the foot. Both are the one message box and share one draft, which survives a reload. An unassigned session has no such entry: nobody runs it.

After sending, the card shows the latest message with its state, as a message on the space page does. A handled one stays, with its result, for a day. When the message cannot be delivered right away the page says why: the owner is not waiting, its session has ended, or no session has claimed the space.

## State icons

One set of shapes everywhere, each with words for a screen reader, never told apart by colour alone.

| Shape | Meaning |
|---|---|
| Turning ring with a gap | A session bound to the task is running |
| Ring with a square in it | Nobody is running it: the sessions have stopped, or the progress says the work is done and the card is not closed |
| Plain ring | Active, with no session to tell from: none is bound, or it cannot be read |
| Hourglass | Waiting |

A space card takes the first of these that any of its tasks has, in that order: running, no session to tell from, nobody running, waiting. Marks for a decision, a problem, not started, paused and closed are unchanged.

## Waits on links

A task that waits for pull requests says so with their numbers, each a link, and notes the ones that were closed without merging or cannot be read. What it needs them for is shown in the task. Once they have arrived the row says there is nothing left to wait for.

## Space: list view (default)

A single column with one card per group and one row per task.

- **A task with a decision is open and comes first**, and so does its group. The question, background, options and suggestion are in the row, and the user answers there. Two or three options sit side by side, each as wide as its text, when they fit on one line; otherwise each takes a full line.
- **Other tasks take one line**: state icon, title, a dot if something changed since the last visit, pull request badges and the stage. Details appear on hover or keyboard focus, or by expanding the row on a phone.
- **Waiting tasks fold into one line** at the bottom of the group, which names what each is waiting for. A task is not folded if the user has to act on it or if what it waited for has happened.
- **Closed tasks** fold into the group heading as a count. Planned and paused tasks sit at the bottom of the page. Either kind stays in the group while something about it needs attention, and a queued task comes out when it is the user's turn or it is unblocked.

Ordinary updates never change the order of rows.

## Space: dependency view

Columns are computed from what each unfinished task waits for: `waits_for`, or the waits read from its text. In the first column, tasks that can move now are kept apart from those blocked by something outside the board, paused ones and ones that wait on each other. A card shows the title and then the task's current status, each cut at two lines; the full text is in the task. Without a status it shows the short progress. A card that waits still says what for.

Tasks with no links are listed below the graph. Those still active, in whatever shown state, and those the user has to act on are rows, one task a line, the same rows as in the list view with the status under the title: first the ones the user has to act on, then the others by group. The rest, planned and paused, fold into one line labelled “Planned or paused”, closed by default, which counts and names only them. Hovering or selecting a task highlights everything before and after it. Tasks behind a paused one are marked.

A graph wider than the page scrolls sideways. A faint fade marks an edge with more behind it, and a line above the graph says how many steps there are and which way to scroll; neither appears when the graph fits.

Where lines are drawn, a card's waits on other tasks take one line: the first name, cut off if long, and how many there are when there are several. All names are in the task, which the count opens. What a card waits for outside the board is written in full. Below 900px there are no lines, and every name is listed on the card.

The graph is read-only: there is no dragging and no drawing of links. The rows below it behave as they do in the list view.

## Task

Decisions that are not processed come first, then the current status, next action and waits. Then related tasks, the latest processed decision with the rest folded, sessions and pull requests, recent changes and a message box. Sections with nothing in them do not appear.

## Everywhere

- Yellow is used only for what needs the user's decision.
- Normal and empty things are not mentioned.
- Typing is never interrupted by a refresh, including while an input method is composing.
- A failed save is shown, and the text is kept.
- Everything works at a width of 390 pixels and with a keyboard.
