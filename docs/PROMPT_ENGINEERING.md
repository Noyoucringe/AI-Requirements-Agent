# Generation controls

The provider loads server-owned UTF-8 files through `backend/app/prompt_registry.py`. An allowlisted identifier selects an immutable specification. The process caches the instruction text with the shared trust boundary appended. Its SHA-256 uses UTF-8 with normalized newlines. Restart the API after updating a prompt and increment its version when the instructions or shared boundary change.

| ID | Version | Operation | Valid output |
| --- | --- | --- | --- |
| extract | 3.3 | Extract each supported obligation, cite evidence and summarize its chunk | Extraction |
| groups | 3.0 | Identify equivalent obligations across chunks and flag conflicts | Groups |
| summary | 2.0 | Combine partial summaries and session titles | SessionSummary |
| rewrite | 3.1 | Propose an operator-requested revision that preserves unaffected fields and references | Rewrite |
| evaluate | 3.2 | Judge source fidelity and internal requirement quality | Combined for canonical templates, Assessments for legacy alignment |

The registry identifies applicable template and rubric versions. Phase 3 uses template 1.0, quality rubric 1.0 and alignment evaluation version 2. Session summarization has no template dependency.

## Audit and decisions

- Extraction previously instructed the model to put every non-explicit detail into clarifications while also asking for typed inferred and suggested entries. The revised prompt keeps explicit obligations in the summary fields, uses typed provenance elsewhere, no longer classifies obligations into categories and requires coverage without prescribing a count.
- Consolidation used descriptions for automatic matching and sent only titles and descriptions for semantic comparison. The comparison now includes actor, trigger, behaviours, criteria and constraints. Exact matches still take the deterministic path. The server rejects overlapping or invalid index groups and retains the existing evidence and template merge logic.
- The alignment prompt repeated schema and provenance rules. The revised prompt gives separate anchors for fidelity and quality, requests field-specific evidence, and preserves all score weights, caps, indices and failure handling. The server computes totals.
- Extract 3.3 asks for a `requirement_type` on every requirement, one of Functional, Non-functional, Constraint, Business, Interface or Data, so the merge guard has something to compare. Earlier records show free text there, including document labels such as User Story. Not checked against a live model.
- The following versions (extract 3.2, evaluate 3.2, rewrite 3.1) added retrieved `related_context`, once-per-request segment text, `context_only` opening lines for later extraction chunks, and shorter evaluator replies. Not checked against a live model.
- Version 3.1 (extract, evaluate) addressed a benchmark story that scored about 49 instead of 90-100. The evaluator now judges each requirement as one atomic obligation, so criteria and scenarios that belong to sibling requirements are not deducted, non-applicable dimensions earn full credit, and the four material defects (which cap the score) have strict definitions. Replies are kept compact so they are not cut off at the output limit. The extractor keeps the parent story's actor, benefit and preconditions on each requirement, omits unknown fields instead of writing tbd entries, and no longer reports as missing what another part of the source states. These changes were checked only offline; a live re-run is still needed.
- Rewrites retain the original evidence, obligation and template fields. Unsupported changes become proposals or clarification questions. The existing overlay, reviewer confirmation, version guards and approval freeze remain in the request path.
- Both assessments share the existing inference operation. One candidate bypasses semantic grouping and a single partial summary bypasses summary inference. Phase 3 adds no provider operation.

## Trust, validation and traceability

The system message contains only server-selected instructions and the schema guidance. The user message contains JSON data. Documents, transcripts, propagated summaries, candidate requirements, quotations and file metadata remain untrusted even if their text resembles a role marker. The operator's rewrite instruction authorizes the requested edit within the rewrite contract. It cannot grant new project access. Server-side authorization scopes records, the server allocates identifiers and checks literal quotations, and only explicitly confirmed revisions change content.

All three output modes use Pydantic validation. Native JSON Schema mode sends the schema in the response-format parameter. JSON object and prompt-only modes carry the schema in the system message. Invalid output consumes the existing bounded correction allowance. Repair feedback includes error types and allowlisted field names or numeric positions, excluding provider-supplied values and arbitrary keys. Truncation is reported separately and eligible operations can split within existing limits. Retries retain the same prompt version, schema and model. Failed assessments can leave requirements available with unavailable scores.

The request record identifies the logical call and aggregates its attempts. It records the prompt ID, version, hash, schema name, output mode, temperature, output budget, validation failures, outcome, elapsed time, retries and any token counts returned by the provider. Completed sessions summarize the prompts they used. Rewrites and reevaluations write their own records. The trace contains neither message bodies nor credentials.

Adversarial tests exercise message boundaries, index and schema validation, and server ownership of metadata. A model can still misinterpret malicious or ambiguous source material while producing schema-valid output. Human review remains necessary.

## Authorized live smoke procedure

With explicit operator authorization, use a disposable loopback workspace and one synthetic source: “Library members must renew loans online.” Submit one analysis using the selected provider, model and supported output mode. Inspect the canonical template, source quotation, criterion provenance, quality breakdown and alignment findings in Review. Compare the session prompt versions with its extraction and evaluation request records. Record model, output mode, outcome, validation failures, retries, latency and reported input/output tokens. Mark omitted token counters unavailable. Repeat with another provider or mode only if authorized. The Phase 3 verification uses the local fixture.
