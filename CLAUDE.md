# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repo Overview
- `dandischema` is a pure-Python library defining the DANDI metadata schemata (no CLI).
- Source lives under `dandischema/`, tests under `dandischema/tests/`.
- Helper scripts (schema publishing, license fetching, etc.) live under `tools/`.
- `pyproject.toml` is the single source of truth for dependencies and tool config; `tox.ini` orchestrates testing/linting; `.pre-commit-config.yaml` runs auto-formatters.

## Build/Test Commands
- Run full test suite: `tox -e py3` (or `tox -e py` to use the active interpreter).
- Run a single test: `tox -e py3 -- dandischema/tests/test_models.py::test_function -v`.
- Inside an active venv (`uv venv` / `source .venv/bin/activate`): `python -m pytest dandischema`.
- Lint: `tox -e lint` (runs `codespell` + `flake8` over `dandischema/`).
- Type checking: `tox -e typing` (runs `mypy dandischema`).
- Lint + types together: `tox -e lint,typing`.
- Set `DANDI_TESTS_NONETWORK=1` to make tests refuse outbound HTTP (the `disable_http` autouse fixture in `dandischema/tests/conftest.py` points proxies at a dead address).
- DataCite-dependent tests require `DATACITE_DEV_LOGIN` / `DATACITE_DEV_PASSWORD`; set `NO_ET=1` to disable etelemetry. Both are passed through by tox.
- There is no `docker-compose` in this repo and no `hatch run test:run` env — don't suggest those (the dandi-cli pattern doesn't apply here).

## Pre-commit
- Install hooks if missing (no `.git/hooks/pre-commit` present): `pre-commit install`.
- Hooks run: trailing-whitespace, end-of-file-fixer, check-yaml, check-added-large-files, black, isort, codespell, flake8.
- If a commit fails because hooks auto-fixed files, just re-run `git commit` — the second attempt usually succeeds. Investigate further only if it fails twice.

## Test Markers / Pytest Plugin
- A pytest plugin lives at `dandischema/pytest_plugin.py` and is registered via `[project.entry-points.pytest11]` in `pyproject.toml` (so it's auto-loaded once the package is installed).
- It provides:
  - `pytest_configure`: registers custom markers — currently only `ai_generated`. Add new markers to the `markers` list there (don't rely on `tox.ini`/`pytest.ini`); `filterwarnings = error` in `tox.ini` makes unregistered markers fail.
  - `pytest_report_header`: prints versions of declared runtime dependencies on the pytest header.
  - `pytest_assertrepr_compare`: custom diff for `DandiBaseModel == DandiBaseModel` so failures show the underlying dict diff instead of opaque pydantic reprs.
- Mark AI-generated tests with `@pytest.mark.ai_generated`.

## Code Style
- Black-formatted, line length 100 (see `.flake8: max-line-length = 100`; flake8 ignores `E203,W503`).
- isort with `profile = "black"`, `force_sort_within_sections = true`, `reverse_relative = true`, `known_first_party = ["dandischema"]`.
- Type annotations required for all new code — `mypy` runs in strict-ish mode (`allow_untyped_defs = false`, `warn_return_any`, `warn_unreachable`, `pydantic.mypy` plugin enabled). Models use Pydantic v2 (`pydantic[email]~=2.4`).
- Class names: CamelCase; functions/variables: snake_case.
- Exception names end with `Error` (see `dandischema/exceptions.py`).
- Docstrings in NumPy style for public APIs; keep them in sync with signature changes.
- Prefer specific exceptions over generic ones.
- Imports organized stdlib / third-party / local, alphabetical within groups (isort handles ordering).
- All imports at module top — no function-local imports (per global rule), unless guarding an optional dep with `try/except ImportError`.

## Architecture
- `models.py` — all Pydantic models.  DANDI records are rooted at
  `DandiBaseModel` and carry a `schemaKey`; the two validation summary models
  (below) are plain `pydantic.BaseModel` values embedded in a record.  Since the
  consolidation, `Dandiset(CommonModel)` and `BareAsset(CommonModel)` /
  `Asset(BareAsset)` are the only top-level record models;
  `PublishedDandiset`/`PublishedAsset` are aliases, and publish-time rules are
  gated on `datePublished`.
- `Dandiset.annotationRecords` lists records set by dandi-archive, each a
  subclass of `AnnotationRecord`.  The only one so far is `ValidationRecord`:
  its `validatorVersions` (a `ValidatorVersions`, an exact version of every
  validator) and its `validationSummary`: a `PendingValidationSummary` (an
  empty object) until the validation has completed, then a
  `CompletedValidationSummary` with the `ERROR`, `WARNING` and `INFO` counts.
  Neither is a `DandiBaseModel`, so they have no `schemaKey`, and
  `generate_context()` and the model-walking tests in `test_models.py` skip
  them; the counts get JSON-LD terms only inside `validationSummary`.  Tell
  the two apart with `isinstance`, since a pending summary is truthy.
  `check_publication_status` rejects a published Dandiset that has a validation
  record whose summary is pending or counts an `ERROR`, so instances that add no
  validation record are unaffected.
- Self-referencing models (`PropertyValue`, `StandardsType`, `BioSample`) need
  `Model.model_rebuild()` right after their definition.
- Pre-instantiated `StandardsType` dicts (`nwb_standard`, `bids_standard`,
  `ome_ngff_standard`, `hed_standard`) are used both by dandi-cli (to populate
  per-asset `dataStandard`) and by `aggregate_assets_summary()` (heuristic
  fallback for assets uploaded by older clients).
- `metadata.py` — `validate()`, `migrate()` (upgrades and downgrades; dandi-cli
  applies it to all outgoing metadata, Asset and Dandiset alike, to talk to
  older servers), and
  `aggregate_assets_summary()` (run by dandi-archive to build
  `Dandiset.assetsSummary` from asset metadata).
- `consts.py` — `DANDI_SCHEMA_VERSION`, `ALLOWED_INPUT_SCHEMAS`,
  `ALLOWED_TARGET_SCHEMAS`.
- Vendorization: `DANDI_INSTANCE_*`/`DANDI_DOI_PREFIX` env vars must be set
  **before** importing `dandischema.models`; tests use the
  `clear_dandischema_modules_and_set_env_vars` fixture for that.

## Schema Change Checklist
When adding/removing/changing fields of any model:
1. If a schema version with the old layout was already released (a
   `schema-X.Y.Z` tag exists for the current `DANDI_SCHEMA_VERSION`), bump
   `DANDI_SCHEMA_VERSION` in `consts.py` and add the previous version to
   `ALLOWED_INPUT_SCHEMAS` and (if a downgrade path exists)
   `ALLOWED_TARGET_SCHEMAS`.
2. Register a downgrade for new fields in `migrate()`: `SIMPLE_DOWNGRADES` for
   top-level fields that may only be dropped when empty (user-provided
   content), `LOSSY_DOWNGRADES` for automatically derived ones that may be
   dropped even when populated, or custom code for nested changes.  dandi-cli
   runs `migrate()` on all outgoing metadata (Asset and Dandiset), so a field
   it populates must be downgradable or new clients cannot talk to older
   servers.
3. Update `test_duplicate_classes` in `tests/test_models.py` if the same field
   name now lives on two unrelated models (e.g. `dandi:dataStandard` on
   `Asset` and `AssetsSummary`).
4. Add tests for validation, migration, and aggregation of the new field.
5. Coordinate with dandi-cli: fields it populates need a feature guard there
   (e.g. `"field" in Model.model_fields`) until its minimum `dandischema`
   requirement includes them.

## Schema / Data Files
- `dandischema/*.yaml` (e.g. `standards.yaml`, `model_standards.yaml`, `personinfo.yaml`) are tracked schema/data inputs — don't reformat or rename casually; downstream consumers and `tools/pubschemata.py` rely on them.
- `dandischema/_version.py` is generated by `versioningit` (see `[tool.versioningit.write]`); don't edit by hand.

## Documentation Freshness
- When preparing a PR, check whether the documentation — both human-facing (e.g. `README.md`, docstrings, comments) and machine-facing (e.g. this `CLAUDE.md`, schema descriptions) — is still accurate with respect to the changes the PR introduces. If anything has drifted, update it as part of the same PR.
