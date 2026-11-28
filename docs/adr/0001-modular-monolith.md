# ADR 0001 — Modular monolith

**Status:** Proposed  
**Decision owner:** Project developer

## Context

Early work needs a clear application boundary, reproducible local deployment, and background processing for document jobs.

## Proposal

Use one backend codebase with API and worker process roles. Organize by capability and use typed application interfaces for cross-module calls. Let PostgreSQL own durable state and use Redis for coordination.

## Alternatives and consequences

A single synchronous process simplifies development at first but puts document work on the request path. Separate services introduce network contracts and distributed failure modes before scaling needs are understood. The proposed design shares a release boundary and still requires explicit coordination, recovery, and module ownership. Revisit service boundaries when measured scaling, isolation, or ownership needs justify it.

[Architecture overview](../architecture/overview.md)
