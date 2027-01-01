# Contributing

Heimdl is a small project in pre-release. Issues and focused pull requests are welcome.

- **Open an issue before a new feature.** Read the non-goals in the [PRD](docs/product/prd.md#non-goals) first. Most of them were considered and declined.
- **Keep one change per pull request.** Behaviour, its test and its [spec](docs/specs/README.md) belong together.
- **Write documentation in English.** The README also has a Chinese version; update both.
- **Use fictional data.** Board databases, session transcripts and screenshots can contain private text.

Pull requests are squash-merged, so the title becomes the commit message. Use the `type(scope): summary` form, for example `fix(board): keep the draft while typing`.

## Wording

Everything the page shows lives in `src/heimdl/texts.json`, in English and in Chinese, under one key. Add or remove both together; the tests fail otherwise.

## Setup and tests

You need Python 3.10 or newer. There is nothing to install.

```sh
python src/heimdl/server.py --db data/example.db
python examples/demo_board.py --url http://127.0.0.1:4720   # in a second terminal
```

Run all tests from the repository root. They use temporary databases and local ports, and take about four minutes. Pull requests run them on Windows, macOS and Linux with Python 3.10 and the latest release, and check that the core and entry points name no host.

```sh
python -m unittest discover -s tests
```

One file, or one class:

```sh
python -m unittest discover -s tests -p test_core.py
cd tests && python -m unittest test_core.Rules
```

The core and entry points must keep working without `src/heimdl/adapters/`; the adapter tests skip themselves when it is absent.
