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

## Package API reference

Run `vp -C web/docs dev` to browse the reference under **Python packages** or **Web packages** using the package’s **API** link. The docs app generates the
pages at startup and rebuilds an affected package when its source changes. Draft references appear with the
development site's **Drafts** setting enabled. Each package's `draft` flag in `web/docs/api.json` controls
publication of its index, symbols, and search results together.

To regenerate just one package from the repository root, run `vp -C web/docs run docs:api rigup`. Omit the
package name to generate all seven. The output lives under `web/docs/.generated/api/<package>/`. Edit Python
docstrings, Svelte prop descriptions, and TypeScript JSDoc in their source files. Handwritten guides live in
`docs/packages/<package>/`.

The Python generator uses Griffe without importing packages. It follows explicit `__all__` exports and otherwise
documents public declarations defined in each module. The kit reference follows its package export map and the
Svelte and TypeScript type declarations. Device capabilities created at runtime and props inherited from external
UI libraries are outside the extracted member lists. From the repository root, `uv run scripts/generate_docs.py cli` regenerates the CLI reference from the installed Typer app. Run `uv run --all-packages --group docs scripts/generate_docs.py` to regenerate all references.

## Configuration field reference

The station and rig pages use the Pydantic validation schemas for `StationConfig` and `SPIMConfig`.
Edit the field description on the model when a setting needs an explanation. The examples supply the snippets
and field order. The station example lives beside its page in `docs/reference/config-files/station.yaml`.
The rig example uses the `rig` section of the bundled `spim/z-step` template.

Run `uv run --package vxl-instruments scripts/generate_docs.py config` from the repository root to regenerate both pages.

## Problem codes

Each code is a member of an `IssueCode` enum in a module named `codes`, such as `vxl.instrument.codes`, declared
once with its explanation. A check uses the member itself, never a string. The enum's docstring describes its area.
The [problem code reference](../reference/problem-codes.md) is generated from these enums, one section per enum,
followed by Pydantic's error types as `validation.<type>`.

Run `uv run --package vxl-instruments scripts/generate_docs.py codes` from the repository root to regenerate it.

## Changelog entries

A change that users would notice gets an entry in `CHANGELOG.md`, under Unreleased, in the same commit or pull
request. The rules for writing entries are at the top of that file.
