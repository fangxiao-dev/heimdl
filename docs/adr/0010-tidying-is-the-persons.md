# 0010. Tidying the board is the person's, and is stored apart

Status: accepted, 2027-01-02

## Context

Everything on the board is a projection of what agents write and adapters read. The person still needs to put finished or uninteresting cards away and to drop records of sessions nobody owns. Writing that into the tasks would mix the person's arrangement with what agents write ([ADR 0001](0001-separate-judgement-from-facts.md)), and the next update from an agent could undo it.

## Decision

Archiving and deleting are stored in their own tables, written only by the page's requests. No field that agents write changes. Agents can read that something is archived and cannot archive, restore or delete: neither the MCP tools nor the command line offer it.

- A card with an open question cannot be archived, and a new question brings an archived one back for good.
- Only a session that is on no open task and runs no space can be deleted, and not while it runs. What is deleted is the board's record; the session is untouched.
- A deleted record returns when the session's state or question changes. Left alone, an unassigned session that has asked the same thing for a day, or has been stopped or unreadable for an hour, is dropped the same way; that is worked out when read and stores nothing.

## Consequences

- The server cannot tell the page from another program on the same machine, so this keeps agents from doing it with the tools they are given. It is not a security boundary.
- A dropped session leaves the agents' reminders too.
- An older version opens the database and shows everything, ignoring both tables.
