# Documentation map

Documents are grouped by how long they stay true.

| Folder | Question it answers | Lifetime |
|---|---|---|
| [product/](product/prd.md) | Who is this for, what problem does it solve, what will it not do? | Long |
| [architecture/](architecture/overview.md) | What are the parts, and which way does data flow? | Long |
| [specs/](specs/README.md) | What exactly does it do today? | Changes with the code |
| [adr/](adr/README.md) | Why was it decided this way? | Permanent; superseded, not rewritten |
| [hands-on/](hands-on/README.md) | What trap did we hit, and how do you check or recover? | Until the trap is gone |
| [implementations/](implementations/README.md) | What is being built right now? | Deleted when finished |

## Where does a new fact go?

- A user or an agent can observe it: **spec**.
- It explains a choice between alternatives: **ADR**.
- It would save the next person an hour of debugging: **hands-on**.
- It is a plan, a task list or a review: **implementations**.
- It is already clear from the code or a test: nowhere.

Each fact has one home. Other documents link to it.

## Closing a piece of work

Move lasting behaviour into specs, decisions into ADRs and traps into hands-on notes. Then delete the implementation folder. Git keeps the history.
