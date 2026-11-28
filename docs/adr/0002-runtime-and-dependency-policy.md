# ADR 0002 — Runtime and dependency policy

**Status:** Proposed  
**Decision owner:** Project developer

## Context

The backend needs a reproducible Windows development and Linux CI workflow. Python 3.12.12 is installed through uv, while the shell defaults to Python 3.11.9.

## Proposal

Use Python 3.12 with uv, FastAPI, Pydantic v2, async SQLAlchemy 2.x, Alembic, PostgreSQL, Redis, Compose, Pytest, Ruff, Mypy, and GitHub Actions for the foundation. Select exact dependency and service versions in Phase 01 and verify clean setup and migrations on the supported paths. Introduce pgvector, drivers beyond foundation needs, parsers, provider SDKs, and ML packages when their phases require them.

## Alternatives and consequences

Python 3.11 matches the default PATH. A newer runtime could be chosen if the required ecosystem and support window warrant it. An explicit interpreter selection avoids dependence on workstation defaults. This proposal commits to a compatibility check with a lockfile and real services before adoption.

[Local runtime and setup](../../README.md)
