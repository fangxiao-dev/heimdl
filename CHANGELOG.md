# Changelog

Notable changes for people who use Heimdl. Nothing has been released yet.

## Unreleased

- Project structure and documentation.
- The board itself: core, web page, MCP server, command line, and adapters for sessions and pull requests, moved from the private version.
- The user's name is a setting.
- The session digest is off by default.
- Setup instructions and an example launcher configuration.
- Tests run on Windows, macOS and Linux for every pull request.
- The server no longer looks up a host name when it starts. On some Macs that took 35 seconds and the launcher gave up.
- `tb inbox --space` no longer marks anything as seen unless a session is named (`--me` or `TB_SESSION`).
- A task can wait for pull requests to be merged (`waits_for_prs`), wherever they are. When they are, it shows as able to move.
- The database gains two columns on first start. An earlier version still opens it; see [Going back](docs/hands-on/going-back-a-version.md).
- The space summary shows when it was last written or confirmed, and writing tasks reminds the writer when it has fallen behind.
- A message can be left for a space from its card on the home page; the card shows whether it was seen and handled, and says when it cannot be delivered right away.
- Dependency view: cards show the current status, and active tasks without links are one row each. State icons tell running, waiting and nobody running apart by shape.
- A desktop session with only a background command left, and a background job that calls itself done while its work is still running, count as running.
- Spaces and tasks can be archived and restored, and records of sessions nobody owns deleted, from the “…” on each; unassigned sessions are ordinary cards.
- An **Open chat** button on the space page and the task drawer when the proxy's session reports a link; extra link schemes are named in `link_schemes`.
- A reply on a link written in `waiting_on` that the text never caught up with is listed for the agent running the space.
- An optional model scan (`scan` in `run.json`, then switched on in the settings panel; off by default) leaves leads about blocked tasks that may be able to move, at most every two hours, with its own switch in the settings panel.
- New comments on the pull requests and issues a task is waiting on are listed for the agent running the space; the GitHub adapter reads them, and `ignore_authors` leaves accounts out.
- Tasks that have waited for six hours, set-aside tasks, finished waits and closed pull requests are listed for the agent running the space (`brief`, `wait --hints`, `board_inbox`); `tb recheck` confirms that they still wait.
- The page is in English, or in Chinese with `--lang zh`. English is the default; a database written under either opens under both.
- The `claude_code` adapter can also read sessions of the Claude desktop app (`"desktop": true`, off without it). With the session digest on, their recent messages are sent to the model provider too.
- A desktop session whose subagents are still working shows as running, not ended.
- The dependency view shows the cards of active tasks that have no links; only planned and paused ones stay folded.
