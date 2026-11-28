# NEXUS AI engineering rules

## Scope and approvals

- Use the [roadmap](PLANS.md) as a guide and keep moving on local implementation and verification. Provide concise progress updates as working capabilities land.
- Obtain explicit developer approval for external writes, paid API requests, deployments, commits, and pushes.
- Record architecture-changing choices in [ADRs](docs/adr/README.md). Keep proposals distinct from accepted decisions.

## Implementation

- Prefer clear Python and explicit typed module contracts. Put infrastructure and vendor SDKs behind adapters at the boundary where they are needed.
- Keep policy, authorization, execution state, and budgets under deterministic application control. Enforce workspace checks at every data access path, including workers and caches.
- Preserve source originals and evidence locations. Avoid production placeholders that report success for unavailable features. Use deterministic fakes in tests when appropriate.
- Keep secrets server-side and out of source, fixtures, logs, and documentation. Maintain a safe `.env.example` once runtime configuration exists. Lock dependencies and verify compatibility before introducing packages.
- Implement core retrieval and orchestration logic directly where practical so it can be understood, tested, and benchmarked. Explain consequential tradeoffs in the relevant plan or ADR.

## Verification

- Select unit, integration, contract, and regression checks that address the changed behavior. Run the checks and record observed results, including failures and unrun checks, in the [build log](harness/build-log.md).
- Compare quality and cost against a reproducible baseline before claiming improvement. Keep private sources and secrets out of fixtures and benchmark artifacts.
- Update the roadmap and build log with what works, what was checked, and what remains.
