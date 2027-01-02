# Waits on links disappear after going back to an earlier version

**Symptom.** After running an earlier version, tasks that waited only for pull requests show as running or stalled.

**Cause.** `waits_for_prs` and `needed_for` are newer than that version. It opens the database and keeps working, including creating and changing tasks, but does not read or show those two fields.

**What to do.** Nothing is lost: start the newer version again and the waits are back, including merges the earlier version recorded. To keep the database exactly as it was before an upgrade, copy `board.db` with its `-wal` and `-shm` files, while the board is stopped, before the first start of the newer version.

**How to check.** Open the task in the newer version: `waits_for_prs` still lists the links.
