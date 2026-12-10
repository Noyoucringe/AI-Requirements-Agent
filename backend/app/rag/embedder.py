"""all-MiniLM-L6-v2 on CPU through ONNX Runtime, which faster-whisper already installs.

The model is loaded on first use and only from the local Hugging Face cache; fetch it once with
`python -m backend.fetch_embedding_model`. Without it, retrieval falls back to keywords.
"""

import logging
import threading

log = logging.getLogger("requirements_studio.rag")

DIMENSIONS = 384
MAX_TOKENS = 256
BATCH = 16
FILES = ("onnx/model.onnx", "tokenizer.json")


class Embedder:
    def __init__(self, model, revision, threads=2):
        self.model, self.revision, self.threads = model, revision, threads
        self._session = self._tokenizer = None
        self._failed = False
        self._lock = threading.Lock()

    @property
    def version(self):
        return self.revision[:12]

    def available(self):
        return self._load()

    def _load(self):
        with self._lock:
            if self._session is None and not self._failed:
                try:
                    import onnxruntime
                    from huggingface_hub import hf_hub_download
                    from tokenizers import Tokenizer

                    paths = [
                        hf_hub_download(self.model, name, revision=self.revision, local_files_only=True)
                        for name in FILES
                    ]
                    options = onnxruntime.SessionOptions()
                    options.intra_op_num_threads = self.threads
                    options.inter_op_num_threads = 1
                    self._session = onnxruntime.InferenceSession(
                        paths[0], options, providers=["CPUExecutionProvider"]
                    )
                    self._tokenizer = Tokenizer.from_file(paths[1])
                    self._tokenizer.enable_truncation(max_length=MAX_TOKENS)
                    self._tokenizer.enable_padding()
                except Exception as exc:
                    self._failed = True
                    log.warning("embedding model unavailable, using keyword retrieval: %s", type(exc).__name__)
            return self._session is not None

    def encode(self, texts):
        """Normalized 384-dimensional vectors, or None when the model is not installed."""
        if not self._load():
            return None
        import numpy as np

        names = {item.name for item in self._session.get_inputs()}
        rows = []
        for start in range(0, len(texts), BATCH):
            encoded = self._tokenizer.encode_batch(list(texts[start : start + BATCH]))
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            feed = {"input_ids": np.array([e.ids for e in encoded], dtype=np.int64), "attention_mask": mask}
            if "token_type_ids" in names:
                feed["token_type_ids"] = np.array([e.type_ids for e in encoded], dtype=np.int64)
            hidden = self._session.run(None, feed)[0]
            weights = mask[..., None].astype(np.float32)
            pooled = (hidden * weights).sum(axis=1) / np.clip(weights.sum(axis=1), 1e-9, None)
            rows.append(pooled / np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12, None))
        if not rows:
            return np.zeros((0, DIMENSIONS), dtype=np.float32)
        return np.vstack(rows).astype(np.float32)
