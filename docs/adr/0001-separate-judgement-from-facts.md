# 0001. Keep judgement and facts apart

Status: accepted, 2027-01-01

## Context

Agents forget to report, and they report things that are no longer true. A page built only from their reports goes stale without anyone noticing. A page built only from machine state cannot say what the work is for or how far it has come.

## Decision

Agents write judgement. Programs read facts. The two are stored and shown separately, and neither overwrites the other. Contradictions are reported as mismatches, and every write returns them to the writer.

## Consequences

- An agent's omission becomes visible without relying on its discipline.
- False alarms are the main risk, because they teach people to ignore the board. Most mismatches therefore stay quiet and go to the proxy first.
- A merged pull request cannot close a task, since more work may follow.
