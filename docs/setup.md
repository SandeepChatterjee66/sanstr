# Setting up a development environment

The repository does not include a virtual environment. Create one locally with the steps below. The full environment uses about 150 MB, most of it the Z3 solver (91 MB).

## Requirements

- Python 3.9 or newer. The tests were last run on Python 3.14.5.
- About 150 MB of free disk space for the full environment, or under 1 MB for the core package alone.

## Core package only

sanstr has no dependencies, so this is enough to use the CLI and the library:

```bash
python3 -m pip install .
```

## Full environment (tests and Z3)

From the repository root:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install -e .
```

`requirements.txt` pins the exact versions the test suite was last run with. To take the newest compatible versions instead, use the extras from `pyproject.toml`:

```bash
.venv/bin/pip install -e '.[dev]'      # pytest and Z3
.venv/bin/pip install -e '.[solver]'   # Z3 only
```

On Windows, use `.venv\Scripts\pip` and `.venv\Scripts\python` instead of the `.venv/bin/` paths.

## Check that it works

```bash
.venv/bin/python -m pytest              # 175 tests; the Z3 tests are skipped if Z3 is missing
.venv/bin/sanstr --help
.venv/bin/python benchmarks/bench.py    # benchmarks
```

## Without Z3

Z3 is optional. To skip it, install the test tools only:

```bash
.venv/bin/pip install pytest==9.2.0
.venv/bin/pip install -e .
```

The environment is then about 30 MB. `sanstr check` uses the built-in DPLL solver instead of Z3 (see [cli.md](cli.md)), and the tests that need Z3 are skipped.

## Removing the environment

`.venv/` is listed in `.gitignore` and can be deleted at any time:

```bash
rm -rf .venv
```

Run the steps above again to recreate it.
