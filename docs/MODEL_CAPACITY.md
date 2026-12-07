# Model capacity: today and with larger models

For whoever develops Limbua AI next. It explains which parts of the engine exist
because of today's model, and what to change when the company uses a stronger one
(for example a GPT- or Claude-class model with a window of about 1 million
tokens). Written 2026-11-21; measurements are in the private project notes.

## The short version

The engine's **safety design does not depend on the model**: the model proposes,
Python checks every value against Knowledge, scope and the native layout, and a
human approves the export. Keep that whatever the model.

What *does* depend on the model is **how much the engine may send in one
request, how long a reply may be and how long a run takes**. The engine was
tuned on a self-hosted open-weight model (served by vLLM, shared with other
users): 262,144 tokens of window, replies capped at 12,000 tokens, about 80–190
written tokens per second for all requests together, thinking switched off for
speed. Several design choices exist only to live with that; set the limits below
for your own endpoint. With a 1M-token model most of them can be relaxed step by step,
each change measured with the scorecard.

## What is shaped by today's model

| Today's choice | Why it exists | Where |
| --- | --- | --- |
| Compact document view instead of the raw Word/Excel XML | The XML was ~70% of the tokens; forms overflowed 262k | `discovery_payload.mapping_document_view` |
| Draft report summarised in correction and verification | A 122-question Excel form's correction reached 281k tokens | `document_agent.report_with_detail` |
| Section mode (map, parts, Knowledge by topic) | A form's correction request must fit the window | `sections.py`, `document_agent.read_in_sections` |
| Replies capped at 12,000 tokens; proposals in parts of ≤250 locations; verification in batches of 25 | Long replies were cut off | `PROPOSAL_TOKENS`, `CORRECTION_TOKENS`, `PART_TARGETS`, `VERIFY_BATCH_SIZE` |
| Thinking off (`enable_thinking: False`) | The shared server writes slowly; thinking would multiply run time | `model_client.ModelSettings.request_options` |
| Time limits: a request stops after 180 s without a first text or 90 s between pieces; its ceiling is reading plus its token allowance at 40 tokens/s, shared by parallel requests; one hour per preparation as a backstop | A faster server finishes sooner by itself; raise `PLANNED_TOKENS_PER_SECOND` only if the slowest speed rises | `model_stream.READING_QUIET_SECONDS`, `model_request.request_ceiling`, `service.MAX_RUN_SECONDS` |
| At most 4 requests at a time | One shared server | `LIMBUA_MODEL_MAX_PARALLEL` |
| Fixed character caps | Older guards from before token measurement | see the next table |

### Fixed caps that must grow with a larger model

These are absolute numbers today. With a 1M window they would block requests
that fit, so change them first (ideally derive them from the window):

| Constant | Today | Meaning |
| --- | --- | --- |
| `LIMBUA_MODEL_CONTEXT_TOKENS` (setting) | 262,144 (Qwen), default 128,000 when not set | The window every request is measured against |
| `assistant_knowledge.KNOWLEDGE_WINDOW_SHARE` | 1.5 windows (≈1.26M characters for Qwen) | Largest Knowledge view; follows the window automatically. Long forms get Knowledge by topic per part |
| `discovery.MAX_REQUEST_CHARS` | 1,400,000 | Old character guard per request |
| `discovery_payload.MAX_DOCUMENT_CHARS` | 750,000 | Largest whole-document view |
| `prepare_discovery_document(max_targets=2000)` | 2,000 | Answer locations in one whole-document view |
| `request_budget.CHARS_PER_TOKEN`, `IMAGE_TOKENS` | 3.2 / 2,500 | Estimate calibrated on Qwen; recalibrate per model |
| Request deadline caps | 180 s per request, 360 s per form | Validation limits in `discovery.py` and `service.py` |

## With a ~1M-token model: what to do, in order

1. **Get the company's approval and a data-processing agreement.** Company data and
   customer questionnaires would go to an external provider (a new
   provider needs the company's approval). Prefer zero-retention options.
2. **Add the provider adapter** (`model_client.py`, `model_request.py`):
   structured output (JSON schema) with the provider's limits (some limit the
   size of enums or the schema; our schemas list every answer and location ID),
   streaming, error mapping, and the provider's **token counting** in
   `request_budget.exact_tokens`. Recalibrate `CHARS_PER_TOKEN` on real requests.
3. **Set the window** with `LIMBUA_MODEL_CONTEXT_TOKENS` and raise the fixed caps
   above (better: compute them from the window). Then almost every form runs in
   whole mode; section mode remains only for very long forms and costs nothing
   when unused. Keep the budget gate: it protects against cost and failure.
4. **Use prompt caching.** Since 2026-11-23 every step starts with the same
   system message and the same Knowledge and document JSON; the step's rules come
   after. Keep that order (a test checks it) and mark the prefix cacheable where
   the provider supports it (Anthropic `cache_control`; OpenAI caches automatically).
   With vLLM's prefix cache this already cut a Word allergen form from about 160 s to 107 s.
5. **Raise the reply limits** (for example 32k–64k tokens): fewer proposal parts
   (`PART_TARGETS`), larger verification batches (`VERIFY_BATCH_SIZE`), no cut-off
   replies. Measure that quality stays the same.
6. **Try reasoning ("thinking") for correction and verification only.** These are
   the steps that judge meaning and evidence; the proposal step is mostly mapping.
   Measure precision and time; keep it off where it does not help.
7. **Send richer views only where they help.** For example the full draft report
   instead of summaries, or page pictures in section mode. More tokens cost money
   and time, so add them one at a time and keep each only if the scorecard
   improves.
8. **Lower the time limits.** Cloud APIs write much faster and scale with parallel
   requests: raise `LIMBUA_MODEL_MAX_PARALLEL` (up to 8 today) and shorten the
   deadlines so a stuck request fails quickly.
9. **Fewer steps only with proof.** A stronger model might not need the separate
   correction step. Remove a step only if precision stays at 100% (0 wrong) on
   every key.

## What must not change

- Python still checks every proposed value (scope, eligibility, polarity,
  native read-back) and only verified values are written. A stronger model makes
  fewer mistakes, not none.
- No questionnaire-specific rules, no silent truncation, one failed part never
  erases the others.
- Filled reference questionnaires stay evaluation evidence, never model input.

## How to check a model switch

Run every key twice with the old and the new model and compare
(`python -m evaluation.scorecard run <form>`, then `summary`). Each run records
per-request tokens (`request_tokens` in the statistics) and seconds, so cost and
time per form can be estimated before the company decides. Accept the new model only
with 0 wrong answers and no coverage loss on the tuning forms.
