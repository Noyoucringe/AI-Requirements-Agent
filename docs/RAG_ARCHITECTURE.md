# Local retrieval (RAG)

Retrieval supplies extra context to evaluation and rewriting. It never discovers requirements: extraction reads every source segment.

```
sources -> source_segments -> chunks -> all-MiniLM-L6-v2 -> source_embeddings (MongoDB)
requirement -> query -> cosine + BM25 -> reciprocal rank fusion -> related_context
```

Code is in `backend/app/rag/`: `chunking.py`, `embedder.py`, `lexical.py` and `retriever.py`.

## Embedding model

`sentence-transformers/all-MiniLM-L6-v2` at revision `1110a243`, 384 normalized dimensions, 256 word-piece input limit, mean pooling.

It runs on CPU through ONNX Runtime and `tokenizers`, which faster-whisper already installs, so there is **no new Python dependency**. `sentence-transformers` was not used because it needs PyTorch.

Install the model files once (about 90 MB `onnx/model.onnx`, 0.5 MB `tokenizer.json`, into the Hugging Face cache):

```powershell
.\.venv\Scripts\python.exe -m backend.fetch_embedding_model
```

The server only reads the local cache. Without the files retrieval is keyword-only, the usage panel says so, and consolidation falls back to comparing every block pair.

The model loads on first use in the API process, with `EMBEDDING_THREADS` (2) threads and batches of 16. Whisper stays in its separate processor process.

## Storage

`source_embeddings` holds one row per chunk: organization, project, feature, release, analysis, source and segment identifiers, character offsets, content hash, model and revision, the vector (float32 binary) and a creation time. Text is not copied; it stays in `source_segments`. `embedding_id` is a hash of analysis, segment, offsets, content, model and revision, and is unique. Identical text is embedded once and each occurrence keeps its own row.

Rows are created during analysis, or on the first rewrite or reevaluation of an older analysis. Deleting an analysis (also through project, feature or release deletion, and interrupted-deletion recovery) deletes them, as does a failed analysis. The integrity check reports orphans.

## Search

This is **not** MongoDB Vector Search; the local server has none. One analysis holds few chunks, so exact cosine similarity is computed in Python with NumPy. `Corpus.search` is the only search entry point, so a native backend could replace it.

- Dense candidates need similarity of at least `RAG_MIN_SIMILARITY` (0.25); BM25 candidates need a positive score.
- Both rankings are fused with reciprocal rank fusion (k = 60).
- Segments beside a cited segment are offered after the ranked results.
- Cited segments and repeated text are excluded; at most `RAG_TOP_K` (4) passages and `RAG_CONTEXT_CHARACTERS` (3000) per requirement.

## Use in the pipeline

| Operation | Behaviour |
| --- | --- |
| Extraction | No retrieval. Every segment is sent; repeated text once, keeping all references. Later chunks also receive the opening lines of their source, marked `context_only` |
| Consolidation | Similarity (>= 0.5) or word overlap (>= 0.5) shortlists candidate groups; only those are sent to the model. No candidates means no request |
| Evaluation | Verified quotations are always sent; batches split rather than drop them. Retrieved passages go in `related_context` and their locations are stored as `retrieved_references` |
| Rewrite | Retrieved passages are read-only `context`; they cannot be cited |

Whatever the model answers, the server refuses to merge obligations with different stated requirement types, different actors, different numbers or opposite negation, also across a chain of merges.

The type comes from the template's `requirement_type`. The extractor is asked to give every requirement one of Functional, Non-functional, Constraint, Business, Interface or Data. A requirement it still leaves untyped does not block a merge.

## Security boundaries

The API authorizes the project and analysis before retrieval. Every embedding read filters by organization, project and analysis; there is no cross-project search. Vectors and source text are not logged. Retrieved text is untrusted data under the same prompt boundary as other sources.

## Limitations

- The similarity thresholds were chosen from a few synthetic examples, not calibrated on real data.
- Paraphrased duplicates below both thresholds are no longer sent to the model.
- Contradictions between requirements that look unrelated may not be compared during consolidation.
- Retrieval is limited to the current analysis.
- All of an analysis's vectors are held in memory while it is searched.
