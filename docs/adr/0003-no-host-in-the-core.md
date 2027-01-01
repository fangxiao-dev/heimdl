# 0003. Keep hosts out of the core

Status: accepted, 2027-01-01

## Context

The proxy and the controllers may run in different programs, and the user may change them. The first version served two hosts from the start.

## Decision

The core and the entry points contain no host names or paths. Each host gets a small adapter that runs as its own process. Agents connect through MCP or the command line.

## Consequences

- Changing hosts keeps every space and record.
- A host without an adapter still works, without automatic state or wake-ups.
- MCP cannot wake an idle agent, so waking belongs to adapters.
