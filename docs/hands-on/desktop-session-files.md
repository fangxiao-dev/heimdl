# What the desktop app's session files do not mean

**Symptom.** A desktop session that is running shows as ended or unreadable, its time is wrong, or a message sent to it is not found in its record.

**Cause.** Neither format is published, and each of these readings looks natural and is wrong:

| Natural reading | What was found |
|---|---|
| A registration file that has not changed for a few minutes is left over | It is rewritten when the status changes. A busy session had a file 53 minutes old |
| The file time of a record is the session's last activity | The app keeps adding its own lines. In 238 of 253 records the file time was more than an hour after the last activity the app listed |
| The UUID in `local_…` names the first record of the conversation | 177 of 254 sessions had no record with that ID |
| `os.kill(pid, 0)` tests whether a process exists | On Windows it sends Ctrl+C |
| An idle session is doing nothing | Its background subagents keep working while it is idle |
| A subagent record without an end mark is still running | About 3 in 100 ended with their process and never got one |
| A silent subagent has stopped | A long command writes nothing. The longest silence of a run was over 13 minutes in 1 run of 100, and over 30 in 19 of 5685 |

**What to do.** Check the process by its ID and start time. Take the time of the last message. For subagents, read `finished`, `stoppedByUser` and `stoppedForCopy` in `projects/*/<sessionId>/subagents/agent-*.meta.json`, and fall back to the time of the last line for those without one. Find a session's records by `cliSessionId` and `priorCliSessionIds` in the app's list. Following the `requestSessionId` links inside records also pulls in the history of the session a fork came from, and did not reach every earlier record.

An older local tool that reads the same files relies on the first and third readings. They were not carried over; its rule of taking the time of the last message was.

**How to check.** Measured on one Windows machine on 2027-01-02. `tests/test_desktop.py` covers the process check, the message time and the subagent cases.
