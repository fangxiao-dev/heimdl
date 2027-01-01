# Initial migration

## Goal

Move the working private version into this repository without changing what it does, and make it safe to publish and possible for a stranger to run.

## Steps

| Step | Done when |
|---|---|
| 1. Documents | The owner has read the PRD and the architecture and agrees with them |
| 2. Move the code into `src/heimdl/` and `tests/` | All existing tests pass, and the main pages match the private version side by side |
| 3. Remove what is personal | See the list below |
| 4. Make it runnable | On a clean machine, the README leads to a board with example data |
| 5. Publish | The checks below pass on the exact commit to be pushed |
| 6. Switch daily use to this version | The existing database opens unchanged, and the previous version can still be restored |

## Remove before publishing

- The user's name is fixed in the page and the core as the writer of answers. Make it a setting, and keep existing databases readable.
- Local paths in the guide, the API notes and the examples.
- Real task names, session names and identifiers in tests, comments and examples.
- Databases, drafts and existing screenshots. None of them move. New screenshots use example data.

## Publishing checks

- The repository starts with a fresh history. The private folder's files are copied selectively.
- A search for personal names, local paths and identifiers, and a secret scan, both come back clean for every file in the commit.
- No host name appears in the core or the entry points.
- The digest is off by default, and its setting says that session text leaves the machine.

## Not part of this

New features, a visual redesign, an English interface, and the queue.
