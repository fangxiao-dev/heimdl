# 0005. Keep the queue separate and optional

Status: accepted, 2027-01-01

## Context

A proxy also needs to remember which controller handles what, and what to send next. Putting that on the board was considered. But the board is for a person and holds results, while a queue is for an agent and holds steps. Combined, the board would fill up with steps, or the proxy would keep a second list anyway. Many users will have no queue at all.

## Decision

The queue is a separate service. The board may read it, in the same way it reads GitHub, and never writes to it. The source is off unless it is configured.

Without a queue, the board's data, API responses, layout and wording are the same as if the feature did not exist.

## Consequences

- The board stays downstream and independent, and either tool can be used alone.
- The queue may refer to a board task. The board stores no reference to queue items.
- Finishing a queue item does not close a task. The proxy decides.
- The order of work cannot be changed from the page.
