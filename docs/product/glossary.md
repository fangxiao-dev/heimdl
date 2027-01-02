# Glossary

Use these words in code, documents and interface text.

| Term | Meaning | Not |
|---|---|---|
| **User** | The person who decides | An agent |
| **Proxy** | The agent that acts for the user: it dispatches, reviews and keeps the board up to date. It may be a bot or a session | A scheduler built into Heimdl |
| **Controller** | The session running one area of work, dispatched by the proxy | The proxy |
| **Worker** | An agent doing a single step for a controller. Not shown on the board | A controller |
| **Session** | One running agent conversation. A controller is a session; a proxy may be one. It can end and be replaced | The work itself |
| **Space** | One area of work, with a short introduction saying what belongs in it | A repository; a space may cover several |
| **Task** | Something that, when done, can be stated as one result | A step |
| **Group** | A label for tasks that belong to the same deliverable | The party responsible |
| **Stage** | A few words of progress shown at the end of a task row | The full status |
| **Waits for** | Another task that must finish first | Queue order |
| **Waiting on** | Something outside the board, such as a reply | Another task |
| **Awaited link** | A pull request a task waits to see merged, checked by a program | A link the task produced |
| **Cleared** | Everything a task waited for has arrived | Started, or done |
| **Decision** | A question for the user, with background, options and a suggestion | A notification |
| **Claim** | An agent, normally the proxy, taking responsibility for handling a space's answers | Ownership of its tasks |
| **Fact** | Something a program read, with the time it was read | Anything an agent wrote |
| **Mismatch** | A contradiction between what was written and what was read | An error |
| **Host** | The program an agent runs in | The agent |
| **Adapter** | The small part that knows one host or one outside source | The core |
