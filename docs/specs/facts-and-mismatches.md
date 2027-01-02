# Facts and mismatches

## Facts

Programs report session and pull request state. Agents only bind a session name or paste a pull request link.

- Every fact carries the time it was read.
- Session facts expire after 300 seconds and pull request facts after 30 minutes. An expired or failed read is shown as unreadable, without the old value.
- Facts never overwrite what an agent wrote.

**Sessions** are running, waiting, done, failed or unreadable. A session counts as waiting for someone if its state is waiting or if it carries a question, even while it runs.

**Pull requests** are open, draft, merged, closed, not read yet or unreadable, with their review decision, conflicts and checks. Checks are failed, pending, incomplete, passed or none.

**Work left behind.** A session whose turn has ended while its subagents or background commands still run is running. A background job that calls itself done is reported so only while the host daemon still lists its process: a finished job can keep a stale count of work in flight. A server left running in the background keeps its session running for as long as it does.

## Claude desktop sessions (optional)

With `desktop` switched on, the `claude_code` adapter also reads sessions of the Claude desktop app. It reads two things on this machine and writes neither: the registration each running process keeps, and the app's own list of its sessions. Neither format is published, so a new version of the app can make them unreadable.

Only desktop sessions count. Command-line and child sessions are not reported from their registrations. Nor is a side chat, a session the app has titled `Side chat`: it is a question beside a session, and it is listed only when mapped by ID.

A subagent counts as working if its record carries no end mark and its last line is less than 30 minutes old, and was written since the process started. The marks are the ones the app keeps beside the record (finished, stopped by the user, stopped for a copy). One that cannot be read does not count.

The time of a desktop session is that of the last message in its record. Without one, it is when the status last changed, or for a closed process the last activity the app lists. The file time of a record is not used.

| What was read | Reported |
|---|---|
| A running process, busy | running |
| A running process, waiting | waiting |
| A running process, idle | done |
| A running process whose turn ended with a background command still going | running |
| A running process, idle, while a subagent of it is still working | running, with the number of subagents |
| A running process with another status | unreadable |
| A running desktop process that does not say which session it is | counts as a registration that cannot be read |
| No process, and the app lists the session | done. The app closes the processes of idle sessions |
| No process found, but some running process is using one of its records | unreadable |
| No process, and its last registration still said busy or waiting, so it was killed | unreadable, unless the app lists activity more than a day later |
| No process, and the app does not list it or the entry cannot be read | unreadable |
| No process, while the registration of some running process cannot be read | unreadable |

A session is found in three ways. One mapped in `sessions` (registered name → its `local_…` ID, which survives restarts) is always reported. With `discover` on, a running session is reported under its own name by the same rules as a background job. A name the board is watching with no running session of that name is matched against the titles in the app's list, unless a background job holds the name: it is running or waiting, or moved within the `discover` hours. A running session whose registered name differs from its title is reported under the title when the title is the watched name.

Names are never shared out by turns. If several running desktop sessions have one name, none of them is reported under it: each is listed as `name@` and the start of its ID, and the plain name, if watched, is unreadable. Several sessions with one title and no process are unreadable too, archived or not, unless exactly one of them is unarchived. Map the one you mean by its ID. Between a background job and a running desktop session with one name, the one that moved last keeps it.

Nothing that goes wrong in reading desktop sessions stops the adapter or the reading of background jobs; what cannot be read is unreadable.

With the session digest on, recent messages of desktop sessions are sent to the model provider too.

`adapters/desktop_sessions.py` is also loaded by path by another local tool, from wherever the board is installed. Updating the installed board changes that tool's behaviour too.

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
