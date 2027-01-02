# 0009. Desktop sessions are a source of the session adapter

Status: accepted, 2027-01-02

## Context

Sessions of the Claude desktop app are registered elsewhere than background jobs, and the app closes the processes of idle ones. The board keys a session fact by its name, so two adapter processes reporting one name would overwrite each other in turn.

## Decision

The desktop source is a switch on the `claude_code` adapter, not an adapter of its own, so that names from both are ranked in one place. A session without a process counts as stopped only if the app's own list still has it; otherwise it is unreadable.

## Consequences

- The digest covers desktop sessions without a second caller.
- Reporting stopped sessions depends on a second unpublished format. Without it they are unreadable, not shown with old values.
