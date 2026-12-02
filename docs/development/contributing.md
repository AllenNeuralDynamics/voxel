---
state: draft
---

# Contributing

## Set up

Install the complete environment, the web workspace, and the Git hooks from the repository root:

```bash
uv sync --all-packages --all-extras --all-groups
vp -C web install --frozen-lockfile
uvx pre-commit install
```

The Git hooks run `vp`, so contributors need [Vite+](https://viteplus.dev/) installed.

For frontend work, run `vp -C web/station dev` beside `uv run vxl station start`. `uv run scripts/build.py` builds
the frontend and the Python release artifacts together.

## Checks and hooks

The hooks split the checks by cost. A commit runs the formatters and linters on the staged files. A push runs the
whole-project checks: type checking with basedpyright and pyrefly, the tests without the slow ones, and the web checks
and tests. To run everything directly:

```bash
uv run ruff check
uv run ruff format --check
uv run basedpyright
uv run pyrefly check
uv run pytest
vp -C web run -r check
vp -C web run -r test
```

`uv run pytest -m "not slow"` leaves out the slow integration tests. To check one package, give the tools its folder,
for example `uv run ruff check rigup`, `uv run basedpyright rigup`, and `uv run pytest rigup/tests`. The
ome-zarr-writer S3 tests start a temporary MinIO container, and skip when Docker is not available.

A hook that fails stops the commit or push. Fix the cause and commit again rather than skipping the hook.

Reference pages such as the CLI reference are written from the code by `scripts/generate_docs.py`, into
`web/docs/.generated/`, which git ignores. The docs app runs the script each time `dev` or `build` starts.

## Changelog entries

A change that users would notice gets an entry in `CHANGELOG.md`, under Unreleased, in the same commit or pull
request. The rules for writing entries are at the top of that file.
