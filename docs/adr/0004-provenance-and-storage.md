# ADR 0004 — Provenance and storage

**Status:** Proposed  
**Decision owner:** Project developer

## Context

Reprocessing and revisions change derived text and chunks. Existing evidence still needs to identify the source version and location that supported it.

## Proposal

Store immutable original versions through a storage interface, with a local persistent volume for development. Store lineage and lifecycle metadata in PostgreSQL. Version extraction, chunking, embedding, and indexing configurations. Provide stable evidence references and enforce access and deletion policy at resolution time.

## Alternatives and consequences

Storing binaries in PostgreSQL reduces service count but changes database size and backup behavior. Starting with an object service adds development setup. A storage interface leaves a path to hosted object storage and requires a reconciliation plan when file and metadata operations diverge. Phase 03 defines this recovery protocol.

## Local graph index

SQLite stores directional links with the supporting chunk ID and a half-open character range within that chunk. An extractor revision marker per source version allows the app to backfill existing sources when the graph opens. The index stores a bounded set of local rule matches. Names are matched by normalized spelling within the workspace. Exact quotes are resolved from the immutable chunk text.

Uploads index the new source version in the same transaction as the chunks. They remove the previous version’s graph links while preserving its original and existing chat citations. Source deletion cascades through graph links. Read queries also restrict graph evidence to current versions within the selected workspace.

[Domain and data](../architecture/domain-and-data.md)
