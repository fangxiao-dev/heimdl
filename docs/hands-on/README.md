# Hands-on notes

Traps, checks and recovery steps that the code does not reveal. Write a note when something cost you time and could happen again.

Use one file per topic, named after the topic and not after the date. State the symptom first, then the cause, then what to do, and how you confirmed it.

Expected behaviour belongs in a [spec](../specs/README.md). If a test or a check can prevent the trap, add that instead.

| Symptom | Note |
|---|---|
| New tool fields or reminders never appear | [MCP server keeps running old code](mcp-server-keeps-old-code.md) |
| A busy session is shown as asking someone else's words | [Session shows someone else's question](session-shows-someone-elses-question.md) |
| JSON arguments fail on Windows | [PowerShell 5.1 drops quotes](windows-powershell-drops-quotes.md) |
| Behaviour or test results differ between operating systems | [Platform differences](platform-differences.md) |
| Waits on links disappear after going back a version | [Going back a version](going-back-a-version.md) |
| A desktop session shows the wrong state or time | [Desktop session files](desktop-session-files.md) |
