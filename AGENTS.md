# Repository instructions

## Project commands

This project requires Python 3.14+ and UV (see `pyproject.toml`). Install the development dependencies with:

```bash
uv sync --locked
```

Run the same checks as the Python CI workflow (Ruff handles linting, import sorting, and formatting; ty handles type checking):

```bash
uv run ruff check
uv run ruff format --check
uv run ty check
uv run pytest --cov
```

To apply fixes and formatting, use `uv run ruff check --fix` and `uv run ruff format`. For a focused check of one module, pass its path, for example:

```bash
uv run ruff check uc_intg_awol_valerion/device.py
uv run ruff format --check uc_intg_awol_valerion/device.py
```

Unit tests live in `tests/` and use pytest; run a single test with `uv run pytest tests/test_device.py::test_new_device_is_unavailable`. `tests/test_pjlink.py` runs the PJLink client against `FakeProjector` (`tests/helpers.py`), a local TCP server; the device and entity tests replace the PJLink client with a mock (`tests/conftest.py`). Entity tests live in `tests/entities/`, mirroring the package layout. `uv run pytest --cov` reports branch coverage and fails below the `fail_under` threshold in `[tool.coverage.report]`; pytest runs with strict markers/config, strict xfail, and warnings as errors. `tests/test_architecture.py` enforces module layering and allowed `ucapi`/`ucapi_framework` imports with ArchUnitPython; when adding a module, assign it to a layer in `LAYERS` there (modules in subpackages use their package-relative path, e.g. `entities/sensor`); each layer's allowed package modules are listed in `ALLOWED_DEPENDENCIES` and its allowed third-party packages in `ALLOWED_THIRD_PARTY` (the standard library is always allowed). Mutation testing uses mutmut (`uv run mutmut run`, then `uv run mutmut results`); the mutated modules are configured under `[tool.mutmut]` in `pyproject.toml`, and the results go to the git-ignored `mutants/` folder. To run the integration locally after `uv sync`, use `uv run python -m uc_intg_awol_valerion`; runtime settings are documented in `README.md`.

Build the PyInstaller driver bundle like CI with `docker build --platform linux/arm64 --target driver --output dist .`. All build and runtime stages share the `debian:bookworm-slim` base, whose glibc must stay compatible with the Remote firmware (glibc 2.38); the separate `uv` stage only supplies the uv binary. uv is pinned in the Dockerfile (`astral/uv` from Docker Hub, which provides the publication dates Dependabot's cooldown needs) and in `.pre-commit-config.yaml`; Dependabot bumps both in one multi-ecosystem PR, and `tests/test_uv_versions.py` fails if the pins differ. `.github/workflows/dependabot-auto-merge.yml` enables squash auto-merge on Dependabot PRs, so they merge once the ruleset's required checks pass.

## Architecture

`uc_intg_awol_valerion/__init__.py` assembles a `BaseIntegrationDriver` with the device class, entity classes, configuration manager, and setup flow. Each configured projector becomes an `AwolValerionDevice` (`device.py`), which owns the current `PJLinkStatus` and `PJLinkIdentity`, polls every five seconds, and publishes updates to its subscribed entities.

`pjlink.py` implements the asynchronous TCP/PJLink protocol, authentication, response parsing, and status snapshots. Device command methods translate integration actions into PJLink calls, refresh state, and return success status. Entities in the `entities/` subpackage (`media_player.py`, `remote.py`, `select.py`, and `sensor.py`) translate UC API commands and attributes to/from the device model. The setup flow (`setup.py`) validates user configuration and tests connectivity; `config.py` defines the persisted device configuration.

## Repository-specific patterns

- Keep protocol details and PJLink command/response handling in `pjlink.py`; shared command strings and simple-command identifiers belong in `const.py`. Device-facing operations and state refresh belong in `device.py`.
- Entities inherit the corresponding UC API entity type and `ucapi_framework.Entity`, retain a reference to the device, subscribe to its updates, and synchronize their state/attributes from the device snapshot.
- Selects and sensors are factory-created from `SelectType`/`SensorType` enums and configuration maps in their respective modules. Add a type to both its enum and config map; the driver instantiates every enum member.
- The remote and media player dispatch simple commands through `simple_commands.py`. When adding a supported simple action, keep the command enum, map, device method, and entity handler consistent.
- Device commands should refresh/publish state through the existing device flow after a successful change. Polling is serialized by the device connection lock; PJLink requests are also serialized by the client.
- Preserve the project’s Ruff-enforced style (configured under `[tool.ruff]` in `pyproject.toml`): double-quoted strings, Ruff's line length, import ordering checked by Ruff's isort rules, and type annotations on all function parameters and return values (enforced by the `ANN` rules). The enabled rule sets are listed under `[tool.ruff.lint]`. Manage dependencies with UV; declare them in `pyproject.toml` and keep `uv.lock` current.
- Keep the layering enforced by `tests/test_architecture.py`: the foundation modules (`const`, `config`) depend on no package module; `pjlink.py` depends at most on `const`; `device.py` never imports entities, setup, or the composition modules; entities never import each other, `pjlink.py`, or setup; `setup.py` never imports the device or entities; `simple_commands.py` only imports `const` and the device; only `__main__.py` imports the composition root (`__init__.py`), and it imports nothing else. Only the entities and setup may import `ucapi`; `const`, `config`, `pjlink.py`, and `simple_commands.py` import no third-party packages. Network and authentication modules (`socket`, `ssl`, `hashlib`, `asyncio.open_connection`, …) are only used in `pjlink.py`, and `Entity` subclasses live only in the `entities/` subpackage, one per entity module. Modules stay below 600 lines of code and 20 imports, classes below 50 methods.
- The setup UI has English and German translations; update both when changing user-facing setup text.
- Pull request titles and commit messages must follow [Conventional Commits](https://www.conventionalcommits.org/) (`<type>(<optional scope>): <lowercase description>`, e.g. `feat: add number entity for the laser luminance`, `test: …`, `docs: …`, `chore(deps): …`). PRs are squash-merged and release-please derives versions and the changelog from the titles.
