# Quality benchmark

The synthetic parcel-receipt corpus has six calibration cases and five held-out cases in [samples/quality](../samples/quality/). Each file contains source text, obligation, story, outcome, test scenario, reviewer-defined expected quality range and rationale. The fixture materializes these fields into the canonical template with the normal Phase 1 model. Reviewer-provided semantic labels and defect flags drive mock inference; the production scorer never reads the dataset or case IDs. Reproduce with `.venv/Scripts/python -m pytest -q backend/tests/test_quality.py`.

| Split | Example | Expected quality | Raw → final |
| --- | --- | --- | --- |
| Calibration | Excellent scan receipt | 90–100 | 100 → 100 |
| Calibration | Vague benefit | 80–89 | 87 → 87 |
| Calibration | Missing core behaviour | 0–39 | 80 → 39 |
| Calibration | Incompatible timing interpretations | 40–59 | 85 → 59 |
| Calibration | Unobservable outcome | 40–59 | 80 → 59 |
| Calibration | Receipt plus payroll | 60–79 | 90 → 79 |
| Held out | Acceptance test contradicts obligation | 40–59 | 90 → 59 |
| Held out | Unsupported business owner | 90–100 | 100 → 100 |
| Held out | Well-written obligation reverses the source | 90–100 | 100 → 100 |
| Held out | Faithfully repeats vague source | 40–59 | 55 → 55 |
| Held out | Unknown analyst and justified N/A module | 90–100 | 100 → 100 |

The unsupported-owner case preserves its authored owner in the evaluator input. The mock evaluator identifies the unsupported claim and the server limits alignment to 89 while quality remains 100. A direct source contradiction caps alignment at 39 with quality 100. Conversely the vague-source case has quality 55 even when the mocked alignment components give 100. These controlled outputs verify scoring independence and safeguards. They do not measure how often a real provider recognizes those defects. Calibration and held-out cases share the small depot domain, which limits generalization.

The supplied login example establishes the expected Excellent range. Its complete stakeholder text is unavailable. It has not been reconstructed or scored. Assess that reference against 90–100 when the full text is supplied. Human review of weights, caps and real model judgments remains open before wider adoption.
