# Contributing

## Set up

Voxel uses [uv](https://docs.astral.sh/uv/) for Python and [Vite+](https://viteplus.dev/) for the web workspace.
Install the development dependencies and Git hooks from the repository root.

```bash
uv sync --all-packages --all-extras --all-groups
vp -C web install --frozen-lockfile
uvx pre-commit install
```

For web app development, run `uv run vxl start` and `vp -C web/app run dev` in separate terminals.
To build the frontend and Python distributions together, run `uv run scripts/build.py`.

## Checks and hooks

The [Git hooks](.pre-commit-config.yaml) run formatting and lint checks on commit. On push, Python changes trigger
both type checkers and the hardware-free tests that run without the `slow` marker. Frontend changes trigger the web
workspace checks and tests.

### Run tests

| Suite | Command |
| --- | --- |
| One Python package, e.g. rigup | `uv run pytest rigup/tests` |
| Instrument library | `uv run pytest tests -m "not hardware"` |
| Station, Hub, CLI and server | `uv run pytest app/tests` |
| Python pre-push suite | `uv run pytest -m "not slow and not hardware"` |
| Full hardware-free Python suite | `uv run pytest -m "not hardware"` |
| Web workspace | `vp -C web run -r test` |

The S3 tests run against MinIO in Docker and skip when Docker is unavailable.

### Lint and type checks

```bash
uv run ruff check
uv run ruff format --check
uv run basedpyright
uv run pyrefly check
vp -C web run -r check
```

## Changelog entries

For user-visible changes, add an entry under [Unreleased](CHANGELOG.md#unreleased) in the same commit or pull request.

## Work on the docs

Start the docs server from the repository root.

```bash
vp -C web/docs dev
```

The site runs at [localhost:4539](http://localhost:4539). The **Drafts** setting shows draft pages in navigation and search.

The production build checks links and heading anchors. Preview it at [localhost:3428](http://localhost:3428).

```bash
vp -C web/docs build
vp -C web/docs preview
```

Use file-relative links in Markdown. GitHub resolves them on the current branch. The docs site links to its own
pages when available and to the build’s commit for other files. For builds without a GitHub origin, set
`VOXEL_DOCS_SOURCE_BASE` to the revision’s file URL prefix, such as `https://github.com/AllenNeuralDynamics/voxel/blob/<commit>`.

<details>
<summary>Generated reference pages</summary>

The docs server builds these pages at startup.

| Reference | Source |
| --- | --- |
| Package API | Python docstrings, Svelte prop descriptions, and TypeScript JSDoc. [Package draft settings](web/docs/api.json) |
| CLI | Command help in the [Typer app](app/src/vxl_app/cli/main.py). |
| Configuration fields | Field descriptions on `VoxelSettings`, `SPIMConfig`, and `SPIMState`. Snippets and field order come from the [voxel.yaml example](docs/reference/config-files/voxel.yaml) and [SPIM template](instruments/spim/src/vxl_spim/templates/z-step.yaml). |
| Problem codes | The `IssueCode` enums in each package’s `codes.py` define the codes and their explanations. [Instrument codes](src/vxl/instrument/codes.py) |

For a single package such as rigup, use the `docs:api` task.

```bash
vp -C web/docs run docs:api rigup
```

To rebuild all references, run `uv run --all-packages --group docs scripts/generate_docs.py`.
For just the configuration fields or problem codes, run `uv run scripts/generate_docs.py config`
or use `codes` in place of `config`. The [generator](scripts/generate_docs.py) also accepts `cli`.

</details>
