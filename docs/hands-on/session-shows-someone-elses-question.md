# A working session is shown as asking a question it did not ask

**Symptom.** A session that is busy is reported as waiting, and the quoted "question" is an instruction someone sent to it.

**Cause.** The host's state file can still say blocked after a reply. The `claude_code` adapter tells this apart by reading the session's transcript. When a session moves to another working directory, its transcript moves too and the path in the state file goes stale, so the check had nothing to read.

**What to do.** The adapter now finds the transcript by session id when the recorded path is gone. If the symptom returns, check that `<claude home>/projects/*/<session id>.jsonl` exists for that session.

**How to check.** `tests/test_adapters.py`, `test_a_transcript_that_moved_with_the_session_is_found_again`.
