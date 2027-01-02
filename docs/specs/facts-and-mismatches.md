# Facts and mismatches

## Facts

Programs report session and pull request state. Agents only bind a session name or paste a pull request link.

- Every fact carries the time it was read.
- Session facts expire after 300 seconds and pull request facts after 30 minutes. An expired or failed read is shown as unreadable, without the old value.
- Facts never overwrite what an agent wrote.

**Sessions** are running, waiting, done, failed or unreadable. A session counts as waiting for someone if its state is waiting or if it carries a question, even while it runs.

**Pull requests** are open, draft, merged, closed, not read yet or unreadable, with their review decision, conflicts and checks. Checks are failed, pending, incomplete, passed or none.

## Mismatches

A mismatch is a contradiction the board can prove. Examples:

- a session is waiting for an answer, but no decision covers its question
- a task is active, but its session has ended
- a session has moved on, but its task has not been updated for two hours
- everything a task waits for has arrived, but the task still records the wait
- an awaited pull request was closed without merging
- a prerequisite's pull requests are all merged, but nobody has closed it, so the task behind it stays blocked. The blocked task is told; nothing is closed
- `waiting_on` words a merge that should be in `waits_for_prs`
- every pull request is merged or closed, but the task has not been updated since
- a session belongs to no task

Every write returns the mismatches in that space, so the agent that caused one learns of it immediately.

## Who gets told

A mismatch is the proxy's problem first. By default it is a small mark on the row, or visible only to agents. It becomes prominent when:

- the user's answer may not have reached the session
- the responsible session has finished its turn and left a question for the user in chat
- any other question has stood for 15 minutes and nobody else is running the space. A session runs it when it holds the claim and is listening, or was seen within two hours

A question the responsible session asked in chat is covered while it has its own decision on the board that is not processed: an open one, or one answered in the ten minutes before the question was read.

After the user answers, the session's old question is not reported again. If the session shows no progress after 10 minutes, the board says the answer may not have arrived.

## Digest (optional)

With the digest switched on, an inexpensive model reads the latest messages of active sessions and returns one line, plus a hint if something may need attention.

**It is off by default.** Turning it on sends session names and recent messages to the configured model provider, so they leave this machine. The settings panel says so. While it is off, the session adapter still reads session records locally, and sends nothing.

A hint is only a lead for the proxy. It never creates a decision or a mismatch and does not affect ordering. The user controls the switch and the interval.
