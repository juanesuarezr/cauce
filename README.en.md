# Cauce

Local-first operations and accounting for Colombian engineering firms and water laboratories. The interface, help and docs are in Spanish; code identifiers are in English.

**Status: 0.1, under review.** It does not file taxes, move money or ship current tax rates.

```sh
scripts/demo      # finished app with a separate data folder; choose "Practicar con un ejemplo"
scripts/dev       # API plus interface with live reload
scripts/check     # lint, types, migrations, API contract, coverage matrix
scripts/test      # unit, integration and browser tests
```

Requires uv and Node 22.12+. On Windows use the `.ps1` versions.

- **Architecture:** Django monolith with a REST API, React single-page app, SQLite on the desktop and PostgreSQL on the server. Decisions are in `docs/adr`.
- **Money** is exact: integer cents in the database, text in the API, never a float.
- **Every change** goes through a command with a capability, an idempotency key and the version the person reviewed.
- **The 215 tasks** come from live data (`apps/server/modules/work/detectors.py`). Their evidence is in `spec/cobertura.json`.

See [CONTRIBUTING.md](CONTRIBUTING.md). Copyright (C) 2026 Juan Esteban Suarez. Licensed under [AGPL-3.0-only](LICENSE): if you change Cauce and let others use it, even over a network, you must offer them your source. The name and logo are not covered; see [NOTICE](NOTICE).
