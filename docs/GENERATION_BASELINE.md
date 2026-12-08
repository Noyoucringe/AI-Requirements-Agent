# Phase 3 generation baseline

The comparison uses Phase 2 commit `b6bc949` and Phase 3 on identical synthetic input. File lengths below measure the loaded prompt, including the common boundary in Phase 3. Schema length measures compact provider JSON after removing annotations. Overhead is the length of the JSON-object mode system instruction including the 35-character schema prefix. Units are Unicode characters; transport framing, role tokens and source payloads are excluded from this table.

| Operation and schema | Prompt before | Prompt after | Schema both | Overhead before | Overhead after |
| --- | ---: | ---: | ---: | ---: | ---: |
| Extraction | 3468 | 2239 | 5455 | 8958 | 7729 |
| Groups | 403 | 944 | 295 | 733 | 1274 |
| SessionSummary | 239 | 578 | 222 | 496 | 835 |
| Rewrite | 1035 | 1186 | 5300 | 6370 | 6521 |
| Combined assessment | 4355 | 2672 | 2644 | 7034 | 5351 |
| Legacy Assessments | 4355 | 2672 | 1215 | 5605 | 3922 |

Native JSON Schema mode previously included a second compact schema in its system message. Phase 3 supplies it once through the API parameter. The baseline above uses JSON object mode on both versions.

## Controlled run

The existing loopback HTTP fixture supplied one synthetic source segment `s.1` containing “Library members must renew loans online.” Both versions used `analyze` followed by `assess`, model `test-model`, JSON object mode, temperature 0.1, output limit 8192 and a 10,000-character chunk budget. The fixture deliberately returned one malformed extraction before returning its library candidate. No workspace database was used.

| Observation | Phase 2 | Phase 3 |
| --- | ---: | ---: |
| First extraction system and user message content, characters | 9033 | 7804 |
| Estimated input tokens, floor(characters / 3) + 1 | 3012 | 2602 |
| Synthetic obligations extracted / expected | 1 / 1 | 1 / 1 |
| Logical operations / HTTP attempts | 2 / 3 | 2 / 3 |
| Validation failures / retries | 1 / 1 | 1 / 1 |
| Quality / alignment with fixed judgments | 100 / 100 | 100 / 100 |
| Extraction elapsed, including retry, seconds | 1.033 | 0.913 |
| Evaluation elapsed, seconds | 0.006 | 0.008 |

The fixture supplied fixed usage counters (33 input and 21 output across three attempts) on both versions. These counters exercise aggregation. Real provider token usage and network/model latency were unmeasured. Single-run loopback times cannot establish a speed improvement. Matching scores demonstrate pipeline behaviour with fixed judgments. Model accuracy and real-world coverage require independent review.

To reproduce the batching observation, repeat the extracted row eight times with distinct request indices, use `request_for`, and partition with the existing `headroom("evaluate", Combined, 10000)`, `weight` and `batches`. Both versions produce eight batches of one. The evaluation batching limitation remains for Phase 4.
