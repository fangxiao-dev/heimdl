# Decisions and messages

## Asking

A decision has a question and may have background, options and a suggestion. It normally belongs to a task. When it names the session that is asking, it covers the question that session has open at that moment. A later, different question is reported again.

## Answering

Choosing an option saves it at once, with no confirmation step. The user can add a note, answer in words only, or mark the decision as already answered in chat.

An answer on the page counts the same as an answer in chat.

## What the user sees

| Status | Meaning |
|---|---|
| Open | Waiting for the user |
| Saved | The board has stored the answer |
| Seen | The responsible agent has collected it |
| Processed | The agent has acted on it and written a one-line result |
| Withdrawn | The question no longer applies |

After 60 seconds without being seen, the page says so and offers text to copy into the chat.

Until it is processed, the user may change the choice or add to the note. Each revision returns the answer to *saved*, keeps the earlier wording in the history and alerts the agent again. An agent that tries to close an older revision is rejected.

## Messages

The user can leave a message on a task or a space. It goes through the same statuses. A message from an agent is a note and needs no handling.

## Claims

The agent that handles a space's answers claims it under a registered session name. This is normally the proxy; a proxy that is a bot registers a name in the same way. One name may hold several spaces, and a space has one responsible session: the most recent to claim it.

- Only the responsible session marks answers as seen. Others can read them without marking them.
- If nobody is responsible, or the responsible session has ended and is not listening, any agent that collects an answer marks it as seen.
- The command line marks nothing unless it is told which session is collecting (`--me` or `TB_SESSION`), with or without a space.
- A claim ends when another session claims the space or the holder releases it.
