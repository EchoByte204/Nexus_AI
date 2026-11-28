# ADR 0005 — Model interfaces and budgets

**Status:** Proposed  
**Decision owner:** Project developer

## Context

Embeddings and inference arrive before the full model gateway. Vendor SDKs, billing, timeouts, and retries need consistent boundaries early.

## Proposal

Define a typed embedding interface in Phase 05 and a typed generation interface with deadlines and initial usage controls in Phase 08. Isolate provider SDKs in adapters. Phase 13 extends routing, capacity, structured inference, retry policy, and spend reconciliation. Reconcile estimated and reported usage and define what happens when provider outcomes are uncertain.

## Alternatives and consequences

Direct SDK calls are quick at first and make provider changes and offline contracts harder. Building a generic gateway before the first use cases risks speculative abstractions. Small initial interfaces require compatibility as capabilities expand. Provider and exact model selections remain phase decisions.

The local evidence packer counts the serialized evidence packet, including reference IDs and source metadata. It takes whole passages in ranked order and may skip a long passage when a later one fits. Preset limits are 512, 1,024, and 2,048 tokens using the installed BGE WordPiece tokenizer. A keyword-only install uses 2,048, 4,096, and 8,192 UTF-8 bytes. These are evidence limits. The eventual generation adapter must count the full prompt and reserve response space with its own tokenizer.

The conversation stores the passage IDs, stable evidence references, and budget decisions, with no duplicate copies of the passage text. Context inspection looks up passages in the same workspace and hides details when a source has been removed.

The first [local generation adapter](https://github.com/ggml-org/llama.cpp/tree/b12359/tools/server) uses a typed provider boundary over an authenticated loopback connection. The app applies the model's chat template and sends the resulting token IDs, with a 4,096-token context window and 384 reserved output tokens. Asset installation is separate from inference. The model process runs without tools or prompt logging.

Draft statements must cite a passage actually sent to the model and provide an exact supporting quote. Numeric, polarity, lexical, and relevance checks reject some unsupported drafts. When a quote falls below the relevance cutoff, the app checks the full passage and scores it again with the quote removed. It accepts the quote only if the full passage reaches a minimum score, the remaining text falls below the relevance cutoff, and removing the quote reduces relevance by the required margin. These checks do not establish full semantic entailment. The app keeps quoted evidence available when validation fails and revokes generated statements if a cited source is deleted.

[Roadmap](../../PLANS.md)
