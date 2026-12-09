# Requirement quality assessment

## Current rubric 3.0

The nine weights below remain in effect. Each dimension receives integer points within its own maximum and a rationale grounded in the original requirement. The server validates the bounds, sums the points and applies the documented structural checks and caps. A completed assessment has a minimum score of 1. Missing assessments have no score.

| Score | Classification | Readiness |
| --- | --- | --- |
| 90–100 | Excellent | Ready |
| 75–89 | Good | Needs Minor Refinement |
| 60–74 | Average | Needs Major Refinement |
| 40–59 | Poor | Not Ready |
| 1–39 | Very Poor | Not Ready |

Reports include strengths, gaps, relevant missing scenarios, assumptions, stakeholder questions and a proposed user story and acceptance criteria. The proposal is separate from the original content and its score. The supplied 96 and 24 examples illustrate arithmetic, not objective accuracy. Calibration against independent BA/QA ratings is pending.

## Historical rubric 2.0

New evaluations use nine weighted dimensions. User story structure contributes 10 points, clarity 15, completeness 15, acceptance criteria quality 20, testability and measurability 15, positive and negative scenarios 10, business rules and validations 5, security and non-functional requirements 5, and consistency and feasibility 5.

Each dimension receives its maximum for met, half rounded down for partial, and zero for absent. The server applies structural checks and the existing material-defect caps before classification. Justified non-applicability can receive full credit. Saved results retain the rubric and component weights used at assessment time.

## Historical rubric 1.0


Quality rubric 1.0 evaluates the canonical enterprise template 1.0. It asks whether a reviewer could understand, implement and test an obligation. Context alignment v2 evaluates fidelity to the supplied source. Human approval remains a separate lifecycle decision. Neither score is a calibrated probability. Only the Excellent benchmark (90–100) comes from the supplied stakeholder example. All dimensions, weights, other bands and caps are provisional engineering proposals.

| Quality dimension | Maximum | Scoring anchors |
| --- | ---: | --- |
| Completeness | 20 | 10 for a meaningful functional behaviour, 5 for actor/persona coverage, 5 for the story goal. A justified N/A can cover an inapplicable story field. More items add no points. |
| Clarity | 15 | 15 for a single operational interpretation, 7 for actionable wording with an open interpretation, 0 when the meaning cannot be determined. |
| Acceptance criteria and testability | 20 | 20 for observable outcomes and relevant success, failure and boundary conditions, 10 for partial testability, 0 for unusable outcomes. Incomplete or duplicated scenarios limit this component to 10. No complete Given–When–Then limits it to 0. |
| Business value and context | 10 | 10 for a concrete outcome for a beneficiary, 5 for a plausible but vague benefit, 0 for no discernible purpose. |
| Atomicity | 10 | 10 for one independently reviewable obligation, 5 for partly separable scope, 0 for unrelated obligations. |
| Traceability | 10 | 10 when there is a verifiable quotation and all cited references resolve within the supplied segments. Otherwise 0. A valid reference establishes a link, not semantic agreement. |
| Internal consistency and feasibility | 10 | 10 for compatible rules and a feasible sequence with resolved dependencies, 5 for a limited gap, 0 for incompatible obligations or a blocking dependency. |
| Template compliance | 5 | 5 for compatible sections, consistent states and unique identifiers within each collection, 0 for structural defects. Unsupported versions or unparseable templates are unavailable. |

The provider supplies five anchored judgments with reasons, material defect flags and suggested improvements. The server supplies the three structural components and acceptance-test checks. For each component it takes the applicable ceiling rather than repeatedly subtracting for related defects. The original total is the sum of the eight components. The final score is the lower of that total and the lowest applicable cap. Review shows the component explanations and reasons for caps.

| Material condition | Ceiling | Reason |
| --- | ---: | --- |
| Missing core behaviour | 39 | An implementer has no actionable obligation. |
| No usable acceptance test, material contradiction, or unresolvable ambiguity | 59 | Success cannot be verified or implementation depends on resolving incompatible interpretations. |
| Unrelated behaviours or invalid mandatory structure | 79 | Independent review or reliable consumption requires restructuring. |

A judgment of absent carries the ceiling of its matching defect even when the evaluator did not also list that defect: clarity with an unresolvable ambiguity (59), testability with an untestable outcome (59), atomicity with unrelated behaviours (79) and consistency with a material contradiction (59).

Bands are Excellent (90–100), Good (80–89), Needs improvement (60–79), Poor (40–59) and Critical gaps (0–39). A syntactically valid template can still be unready for implementation. Unknown stakeholder names and similar optional metadata appear as missing-information findings without a deduction. A justified N/A is legitimate. A placeholder value in a template field, or a not-applicable state without a meaningful reason, is a structural finding (79). A behaviour or criterion written as placeholder wording, such as "TBC", "TBD." or "To be confirmed", counts as absent: without any functional behaviour the score is capped at 39, and without any complete Given–When–Then criterion it is capped at 59. The evaluator examines inferred or suggested content as proposals. It must not upgrade those statements to source facts. Phase 1 normalizes some placeholders and duplicate identifiers before storage, so assessment can only report defects still present in the canonical input.

## Alignment evidence

The request includes the canonical metadata, business, story, scope, personas, workflow, functional rows, criteria, dependencies, assumptions, constraints and clarifications alongside the existing flat fields. The evaluator compares these with verified quotes and bounded surrounding segment text. Template-only references contribute cited context. They are never labelled verified quotations merely because their IDs exist. Functional rows and criteria can cite segments. Criteria carry provenance. Scalar Entry fields carry a state, but no individual segment ID. Priority, dependencies, scope lists, pre/postconditions and workflow steps also lack individual provenance. Server-owned IDs, lifecycle fields and timestamps are not stakeholder claims.

The existing 40/30/20/10 alignment components and bands remain. Claim findings distinguish support, inference, suggestion, insufficient evidence, unsupported assertions and contradiction. A source contradiction caps alignment at 39. Uncertain evidence caps it at 99. Existing missing-evidence and unsupported-claim safeguards still apply. The model must explain numerical limits, owners, policies and priorities from the actual evidence. It can still miss an unsupported fact. Segment excerpts are bounded and may omit context. A field-specific finding is an evaluator judgment, not an independent fact check.

## Storage, failure handling and cost

One indexed request per evaluation batch carries both assessments for standardized records. Legacy records retain flat alignment and get a null quality score marked legacy. Each task validates its own result type. Bad or missing quality for an index leaves alignment usable. Invalid alignment index mappings invalidate that alignment batch while preserving independently validated quality. Malformed responses, timeouts, context-limit failures or quota exhaustion can leave scores unavailable. Finished batches survive an outer evaluation deadline. Generation can still persist the extracted records. Both tasks depend on the same provider, so a transport failure can affect both.

The existing evaluation stage records actual provider attempts, retries, reported tokens and elapsed time in llm_requests and session usage. Both assessments share those costs. There is no reliable per-score token attribution. On a single-candidate mocked batch the regression test measures one provider call for both outputs. Separate requests would require two calls at that batch size. A larger schema or template can reduce batch capacity, so real latency, total token savings and semantic reliability require provider measurements. No live provider measurements were made in this phase.

Confirmed edits clear both assessments for the new version. Reevaluation uses the existing version, sequence, expected status and access checks. Both results and revision snapshots are written together. Approval freezes content and assessments. An assessment still awaiting this content becomes `unavailable` at approval, because nothing can run it afterwards. Startup adds a quality block without replaying inference or rewriting historical snapshots: `required` for pending and rejected standardized records, `unavailable` for approved ones because they can never be assessed, and `legacy` for records without a template.

A re-check that fails for one assessment keeps the result already held for the same content version and records the reason as `last_failure`, which Review shows beside the score. A result is never kept across content versions.

Formatting slips do not discard an assessment: fixed choices are accepted however they are capitalized or spaced, blank list lines are dropped, over-long quality reasons are shortened to 500 characters, over-long lists are cut (claims to 50, keeping contradictions, unsupported and uncertain findings first; assumptions, unsupported claims and questions to 20), and quality strengths, gaps, missing scenarios, questions, assumptions, improved criteria and recommendations beyond eight are cut. A single requirement whose evaluator reply is cut off at the output limit is left unscored with a message saying so; Reevaluate retries it. A quality judgment is applied only when its index names one requirement of its batch, once; if the evaluator renumbers its answers, none of that batch's quality judgments are used. An unrecognized claim status still fails the alignment for its batch, because dropping one claim could hide a contradiction. A half that is still invalid is not requested again automatically, so Reevaluate is the recovery. One invalid or missing alignment item fails alignment for every requirement in its batch.

Alignment scores recorded before evaluation version 2 examined only the summary fields. Review says so on standardized records.

## Request size

Characters per evaluator request, before the requirement itself: 6,999 for a standardized batch (prompt 4,355 and response schema 2,644) and 5,570 for a legacy batch. At `CHUNK_CHARACTERS=10000` that leaves about 3,000 characters for requirements. A small standardized requirement with one quotation measures 3,155, so each is sent alone; at 16,000 two fit. Before this phase the same setting left 6,432 characters and about eight small requirements per request. Real templates and segment excerpts are larger than the test fixture. The response also grows with claim findings, so `LLM_TOKEN_BUDGET` can truncate it, which fails both assessments for that request.

**Batching regression (deferred to Stage 2 Phase 4).** Before Phase 2, at this setting, about eight small requirements shared one evaluator request. Now a small standardized requirement (3,155 characters) exceeds the 3,001 characters left at 10,000, so each is sent alone; two fit at 16,000. Call count, latency and tokens per requirement are higher, and no live measurement shows whether result quality changes. Its optimization, such as a more compact schema or a larger chunk size set against measured output limits, belongs to Stage 2 Phase 4.
