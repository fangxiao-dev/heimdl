# Ready for review

## Problem

A controller finishes, and the proxy has not reviewed its work yet. The task is neither running nor done, and today it can look stalled.

## Proposal

Show an active task as **ready for review** when its session ended normally, has no background work left, and the task does not say it is waiting for anything. A program works this out; agents do not fill it in.

- Background work still running means the task is still running.
- An unreadable session stays unreadable. It is never assumed to be finished.
- A failed session is reported as before.
- The state is quiet at first. If it lasts, the proxy is reminded.

## Done when

Recorded real cases of each kind above are classified correctly, and the spec describes the new state.

## Open question

How long to wait before reminding the proxy. Decide from real use.
