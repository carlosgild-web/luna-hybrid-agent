# 0044: Search the documents before saying they don't have the answer

**Status:** accepted (2026-11-30)

## Context

In a local test on an empty data dir with one document (the sample HR policy), Luna
answered "where are the headquarters" with "The documents do not contain information about
the headquarters location of Hilda & Luna Beadworks." The HR policy's "1.1 Company Snapshot"
does contain it (Monterrey, Nuevo León). The trace had one model call and no tool call:
`search_documents` was offered, but qwen3:4b-instruct-2507 never used it.

There were two causes:

- The prompt's list of what the documents cover (HR policies, safety, shipping, ...) left
  out company facts. The system prompt also introduces the company, so a small model can
  decide that a question about the company is out of the documents' scope.
- The rule "Never say the documents don't have something before you have searched them"
  (added after eval run 1, decision 0040) existed only as prompt text.

## Decision

1. **Prompt.** The topic list now starts with "company facts (headquarters, address,
   history, size)". The rule became general: for any question that isn't about stock, sales
   or purchases, call `search_documents` before answering.
2. **A guard in the loop.** When `search_documents` is offered and has not run, and a
   non-final turn has no tool calls and says the documents lack something ("document" plus a
   negation, in English or Spanish), the loop drops that turn and sends `NOT_SEARCHED` once
   per run, the same way as the empty-reply retry. The rejected turn stays in the trace
   (invariant 11). The guard runs once, so a model that repeats the claim still ends the run.

Answers that don't mention the documents, such as the database refusals, are not affected.

## Not done

There is no new question in the agent suite. Its published scores (README, CHANGELOG,
decision 0040) were measured on 30 questions. The behaviour is covered by unit tests in
`tests/test_agent_documents.py`. A real Ollama run of the suite would show the prompt change.
