# ADR 0006 — Bounded orchestration

**Status:** Proposed  
**Decision owner:** Project developer

## Context

Research can require multiple stages and specialist roles. NEXUS AI needs auditable state, bounded spending, cancellation, and deterministic control over effects.

## Proposal

Start with an explicit typed workflow state machine in Phase 15 and add supervisor coordination in Phase 16. Persist transitions and handoffs. Require deadline, iteration, call, and spend limits with shared accounting across child work. Models can propose plans and actions. Application code validates transitions, enforces limits and permissions, and authorizes effects.

## Alternatives and consequences

An existing orchestration framework can reduce implementation work and may be a useful comparison once the baseline exists. A custom workflow exposes failure semantics and state for learning and evaluation, with more responsibility for retries, cancellation, and concurrent updates. Use the simplest applicable workflow for each request.

[Evaluation strategy](../architecture/evaluation-strategy.md)
