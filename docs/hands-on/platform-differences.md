# Differences between Windows, macOS and Linux

## The server and adapters outlive a killed launcher (macOS, Linux)

**Symptom.** After the launcher was killed, starting it again says the port is already in use.

**Cause.** On Windows the launcher puts its processes in a job object, so they end with it however it ends. macOS and Linux have no such setting here: they are stopped only when the launcher stops normally (Ctrl+C or `SIGTERM`). After `kill -9` they keep running, and the server keeps the port.

**What to do.** Stop the launcher with Ctrl+C or `SIGTERM`. If it was killed, stop the remaining `server.py` and `adapters/*.py` processes. A service manager that stops the whole process group, such as systemd, also handles this.

**How to check.** `tests/test_adapters.py`, `test_start_restart_reload_and_no_orphans`: it kills the launcher outright on Windows and terminates it elsewhere.

## A local HTTP server takes half a minute to start (macOS)

**Symptom.** The launcher prints that the core did not come up and exits, so no adapter starts. Seen on GitHub's macOS runners.

**Cause.** Python's `HTTPServer` looks up the host name of its address after binding and before listening. On macOS 15 and later that reverse lookup of `127.0.0.1` can take about 35 seconds.

**What to do.** Nothing for Heimdl itself: its server binds without the lookup. A new server should override `server_bind` the same way. A fake server in a test that does not only makes the test slower.

**How to check.** `tests/test_core.py`, `test_starting_the_server_looks_no_name_up`.

## A test passes here and fails in CI

**Symptom.** One operating system fails in CI and the same tests pass locally.

**Cause.** The runners differ from a typical developer machine: on Windows, output defaults to the cp1252 encoding and the temporary folder is a short `RUNNER~1` path; on macOS the temporary folder is reached through a symbolic link; all of them have few cores. A local `PYTHONUTF8` or `PYTHONIOENCODING` setting hides encoding mistakes.

**What to do.** Reproduce the condition locally.

- Windows: unset `PYTHONUTF8`, set `PYTHONIOENCODING=cp1252`, then run the tests.
- macOS temporary folder: on Linux, point `TMPDIR` at a symbolic link to a folder.
- Few cores: on Linux, `taskset -c 0,1 python -m unittest discover -s tests`.

**How to check.** The tests pass under those settings.
