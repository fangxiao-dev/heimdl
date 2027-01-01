# 0002. Put decisions on their tasks

Status: accepted, 2027-01-01

## Context

A separate list of pending decisions is easy to scan, but each item has lost its surroundings. The user must first recall which piece of work it refers to.

## Decision

A decision appears inside the task it belongs to. That task and its group move to the front. There is no separate inbox.

## Consequences

- Position supplies the context, and moving to the front does the summarising.
- Only decisions and serious problems may change the order. If ordinary updates moved rows, position would stop meaning anything.
