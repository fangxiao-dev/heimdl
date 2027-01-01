# Show the queue

Decision: [ADR 0005](../../adr/0005-queue-is-separate-and-optional.md).

## Goal

If the user runs a dispatch queue, show on each task who is responsible and where it stands in that queue.

## Behaviour

| Queue source | Result |
|---|---|
| Not configured | Exactly today's board |
| Readable | The responsible party's name in quiet text, and the real position. The details name what is ahead |
| Unreadable | The queue information is marked unreadable. Nothing else changes |

The position counts every item in the queue, including steps that have no task on the board. Showing "first" while an unseen step is ahead would be misleading.

## Done when

- With the source switched off, API responses and rendered pages are identical to those of a build without the feature. A test guards this.
- With the queue service stopped or hanging, the board stays responsive.

## Depends on

The queue service having a stable way to be read, and having proved useful in daily work.
