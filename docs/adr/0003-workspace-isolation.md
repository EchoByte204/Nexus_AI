# ADR 0003 — Workspace isolation

**Status:** Proposed  
**Decision owner:** Project developer

## Context

Both interactive users and background workers can access private documents and derived evidence. Omissions in query scoping could expose one workspace to another.

## Proposal

Use workspace membership as the authorization boundary. Apply application-level authorization and PostgreSQL row security with scoped transaction context and least-privilege runtime roles. Use workspace-scoped object, cache, job, index, and citation access.

## Alternatives and consequences

Application-only checks are simpler to configure but leave fewer safeguards when a query omits a workspace predicate. Separate schemas or databases increase provisioning and migration complexity. Shared storage with row security needs careful role setup and integration coverage, especially for connection pooling and background workers. Revisit stronger physical isolation if a deployment requirement demands it.

[Security architecture](../architecture/security-and-isolation.md)
