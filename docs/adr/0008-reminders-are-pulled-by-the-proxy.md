# 0008. Reminders about waits go to the proxy, not onto the page

Status: accepted, 2027-01-02

## Context

Waits need re-reading: some are old, some were never real, and a model may notice a connection that no rule can. Messages on the board are visible to the user, and a model's guess stored as a message or a decision would look like something somebody said.

## Decision

Overdue waits, cleared tasks, new replies and model leads form review lists that the proxy reads through the API, MCP or the command line, and that `wait` can deliver. They are not messages, not decisions and not shown on the page. A model's lead never changes a task, and it is kept only if the task and the records it cites exist.

## Consequences

- The page stays as quiet as before.
- A host that cannot wake its agent still shows the lists whenever the agent reads the board.
- The user does not see what the model suggested unless the proxy passes it on.
