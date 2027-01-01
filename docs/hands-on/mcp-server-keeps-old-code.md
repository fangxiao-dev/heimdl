# The MCP server keeps running old code

**Symptom.** After an update, an agent's tools lack new fields, or write results never include mismatches, although the HTTP server shows them.

**Cause.** The host starts the MCP server once and keeps that process. Restarting the board server does not reload it.

**What to do.** Reconnect the MCP server in the host, or restart the session or gateway that owns it.

**How to check.** Compare the start time of the `mcp_server.py` process with the time of the update. A process older than the update runs the old code.
