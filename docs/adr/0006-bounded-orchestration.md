# ADR 0006 — Bounded orchestration

**Status:** Proposed  
**Decision owner:** Project developer

## Context

Research can require multiple stages and specialist roles. NEXUS AI needs auditable state, bounded spending, cancellation, and deterministic control over effects.

## Proposal

Start with an explicit typed workflow state machine in Phase 15 and add supervisor coordination in Phase 16. Persist transitions and handoffs. Require deadline, iteration, call, and spend limits with shared accounting across child work. Models can propose plans and actions. Application code validates transitions, enforces limits and permissions, and authorizes effects.

The optional MCP gateway runs as a separate client with an operator-supplied stdio connector configuration. The app keeps existing calls in process. Future agent routing would use workspace- and role-scoped permissions, record tool calls in Agent Monitor, and require separate approval for writes. The [MCP integration guide](../architecture/mcp-tools.md) records the implemented gateway and proposed tool catalog.

## Alternatives and consequences

An existing orchestration framework can reduce implementation work and may be a useful comparison once the baseline exists. A custom workflow exposes failure semantics and state for learning and evaluation, with more responsibility for retries, cancellation, and concurrent updates. Use the simplest applicable workflow for each request.

[Evaluation strategy](../architecture/evaluation-strategy.md)
