# 0007. Waits a program checks are fields, not sentences

Status: accepted, 2027-01-02

## Context

A wait written in words can be checked only by guessing what the words mean. The board already reads pull request numbers from text, but only for links some task in the same space binds, and it never declares such a task unblocked, because a number in a sentence may not be the thing awaited.

## Decision

A condition the board is to check is stored as a field: task keys in `waits_for`, pull request links in `waits_for_prs`. Only these can clear a task. Text in `waiting_on` stays a description for people, and the existing reading of it only ever adds a note.

The alternative, inferring more from text, was rejected: a false "unblocked" is worse than a forgotten wait, because people stop trusting it.

## Consequences

- The proxy has to record the link. The board reminds it when a sentence names one.
- A merge clears a wait wherever the pull request lives, and an unreadable source clears nothing.
- Other kinds of outside condition need their own field when a real case appears.
