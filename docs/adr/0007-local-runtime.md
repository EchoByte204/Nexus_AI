# ADR 0007 — Local runtime with SQLite and quoted answers

**Status:** Implemented for the local app

Docker engine access could not be verified from the development session. The current app uses FastAPI, a loopback listener, SQLite, and deterministic BM25 to deliver usable local document search without containers or model credentials.

SQLite holds originals, source versions, passages, and conversation records. The local app opens without sign-in and scopes queries to a single local profile. On upgrade, a sole legacy owner's workspaces carry over. When there are several legacy owners, the app preserves them and opens a separate local profile. SQLite transactions protect ingestion and version updates. Shared roles, centrally managed identity, multi-worker services, database row security, and hosted deployment remain separate work.

Each answer displays source quotations and verifiable locations. This makes matches easy to inspect, with quality limited by lexical overlap and parser coverage. The broader model and retrieval proposals remain in the roadmap.

[Run the app](../../README.md) · [Roadmap](../../PLANS.md)
