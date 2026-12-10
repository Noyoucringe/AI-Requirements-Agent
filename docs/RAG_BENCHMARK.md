# Static pipeline benchmark

```powershell
.\.venv\Scripts\python.exe -m backend.rag_benchmark
```

Scripted inference, synthetic library documents with expected requirements (repeated, similar but distinct, contradictory, vague and distant evidence), the real local embedding model. The baseline is commit `fd66402`, run with `--tree <checkout>`. Run on 10 December 2026.

| Document | Segments | Requests before → after | Characters sent before → after | Change |
| --- | --- | --- | --- | --- |
| Small | 13 | 8 → 4 | 109,289 → 55,449 | -49% |
| Medium | 55 | 17 → 8 | 215,853 → 110,367 | -49% |
| Large | 235 | 31 → 18 | 313,310 → 222,953 | -29% |

| Document | Expected requirements kept | False merges | Distant evidence retrieved | Indexing | Retrieval |
| --- | --- | --- | --- | --- | --- |
| Small | 6/6 | 0 | 1/1 | 354 ms | 61 ms |
| Medium | 11/11 | 0 | 2/2 | 282 ms | 115 ms |
| Large | 11/11 | 0 | 2/2 | 1,067 ms | 229 ms |

## What this does and does not show

- Characters are the request size the server builds (prompt, schema and payload). They are **static context**, not provider-reported tokens.
- Output tokens, cost, latency of the provider, quality and alignment scores were **not measured**: no provider was called.
- Coverage and merge results reflect scripted answers. They show the server keeps what it is given, not that a model finds it.
- Retrieval recall is over one or two planted sentences per document: a smoke check, not a quality measure.
- Large documents save less on input because smaller extraction chunks repeat the prompt more often, in exchange for fewer cut-off replies.
- User and project isolation is covered by the automated tests, not by this benchmark.
