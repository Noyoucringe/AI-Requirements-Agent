# Token use and spending protection

## Measured baseline

From the stored `llm_requests` of one DeepSeek Flash analysis on 9 December 2026 (18 segments, 2,583 characters, 14 requirements):

| Stage | Operations | Input tokens | Output tokens | Note |
| --- | --- | --- | --- | --- |
| Evaluation | 14 | 51,454 | 168,783 | 16 attempts, 2 schema retries, 1 truncated |
| Extraction | 5 | 13,467 | 68,768 | 2 truncated at the 16,384 limit |
| Consolidation | 6 | 11,289 | 3,554 | all block pairs |
| Summary | 2 | 828 | 1,207 | |
| **Total** | **27** | **77,038** | **242,312** | 29 HTTP attempts, 1,211 s |

Reasoning tokens were not recorded then, so how much of the output was reasoning is unknown. DeepSeek enables thinking by default at high effort, which is consistent with the output being far larger than the JSON returned.

## What changed

- **Thinking mode.** `LLM_THINKING=disabled` (default) sends `thinking: {type: disabled}` to `api.deepseek.com` only, also for a `custom` provider pointing there. `LLM_THINKING_STAGES` keeps it on for named stages (`extraction`, `consolidation`, `summary`, `evaluation`, `rewrite`); `LLM_THINKING=default` sends nothing.
- **Evaluation batching.** Up to `EVALUATION_BATCH_SIZE` (4) requirements per request within `EVALUATION_BATCH_CHARACTERS` (32,000).
- **Compact payloads.** Unknown template entries and empty values are omitted, the derived criteria list is not repeated, and each segment's text is sent once per request.
- **Concise replies.** The evaluator is asked for compact JSON, short reasons and at most two items per list.
- **Output allowance.** A batch is allowed 1,500 + 2,500 per requirement, up to `LLM_TOKEN_BUDGET`. A cut-off batch is split; a cut-off single requirement is retried once with the full allowance.
- **Output-aware extraction chunks**, so a reply is less likely to be cut off and paid for twice.
- **Consolidation** sends only shortlisted candidates; summaries merge eight at a time.

Both requests of the settings connection test are reserved in the ledger, limited like any other operation and recorded in `llm_requests` with kind `connection_test`.

Stored requirements keep every template field; unknown ones are filled by the server.

## Accounting

Each logical operation records HTTP attempts, input and output tokens, reasoning and cached input tokens when the provider reports them, the thinking setting and an estimated cost. Reasoning tokens are part of output tokens and are never added twice. Reasoning content is not stored. Unreported figures show as unavailable.

## Spending protection

Before each HTTP attempt, retries included, the worst case (estimated input plus the whole output allowance, at cache-miss price) is reserved.

| Setting | Default | Meaning |
| --- | --- | --- |
| `ANALYSIS_MAX_REQUESTS` | 120 | HTTP attempts per analysis, rewrite or reevaluation |
| `ANALYSIS_MAX_TOKENS` | 600,000 | Tokens per operation |
| `ANALYSIS_MAX_COST_USD` | 0.25 | Estimated cost per operation; needs a configured price |
| `LLM_SPEND_ALLOWANCE_USD` | unset | What this application may still spend in total |

0 disables a per-operation limit. When a limit is reached, finished work is saved and the analysis states what was skipped; unevaluated requirements can be reevaluated later. If nothing was extracted, the analysis fails with the reason.

The cumulative ledger (`spend_ledger`) survives restarts and workspace resets. Changing the allowance value starts a new count, so set it to your current balance. A request lost to a timeout or crash counts at its reservation. With an allowance set, a model without a configured price is refused.

**The guard covers this application only.** It cannot see other programs using the same account, and its costs are estimates. Check your provider balance.

## Prices

`backend/app/pricing.json` holds dated prices (as of 10 December 2026); `LLM_PRICING_FILE` replaces it. DeepSeek charges half off-peak; public holidays are not known here, so weekday peak windows are priced as peak.

## Not verified

No paid request was made. Actual token savings, the effect of disabling thinking on quality, and the 50% total reduction target are **unmeasured**. Compare the usage panel of your next analysis with the baseline above.
