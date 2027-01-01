# Pages

The interface is in Chinese. This document describes its behaviour, not its wording.

## Home

One card for each space: name, overall progress, and the most urgent decision if there is one. Spaces with decisions come first, then those with prominent mismatches, then the most recently changed.

## Space: list view (default)

A single column with one card per group and one row per task.

- **A task with a decision is open and comes first**, and so does its group. The question, background, options and suggestion are in the row, and the user answers there.
- **Other tasks take one line**: state icon, title, a dot if something changed since the last visit, pull request badges and the stage. Details appear on hover or keyboard focus, or by expanding the row on a phone.
- **Waiting tasks fold into one line** at the bottom of the group, which names what each is waiting for. A task is not folded if the user has to act on it or if what it waited for has happened.
- **Closed tasks** fold into the group heading as a count. Planned and paused tasks sit at the bottom of the page.

Ordinary updates never change the order of rows.

## Space: dependency view

Columns are computed from `waits_for`. Tasks that can move now are kept apart from tasks blocked by something outside the board. Hovering a task highlights everything before and after it. Tasks behind a paused one are marked.

The view is read-only. There is no dragging and no drawing of links.

## Task

Current status, next action and waits come first. Then come open decisions, sessions and pull requests, recent processed decisions, recent changes, related tasks and a message box. Sections with nothing in them do not appear.

## Everywhere

- Yellow is used only for what needs the user's decision.
- Normal and empty things are not mentioned.
- Typing is never interrupted by a refresh, including while an input method is composing.
- A failed save is shown, and the text is kept.
- Everything works at a width of 390 pixels and with a keyboard.
