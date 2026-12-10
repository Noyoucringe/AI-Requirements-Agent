"""Download the local embedding model once: python -m backend.fetch_embedding_model

Fetches onnx/model.onnx (about 90 MB) and tokenizer.json (about 0.5 MB) of the pinned revision
from Hugging Face into its local cache. No source material is sent anywhere.
"""

import truststore

from .app.config import settings
from .app.rag.embedder import FILES


def main():
    truststore.inject_into_ssl()
    from huggingface_hub import hf_hub_download

    cfg = settings()
    for name in FILES:
        path = hf_hub_download(cfg.embedding_model, name, revision=cfg.embedding_revision)
        print(name, "->", path)


if __name__ == "__main__":
    main()
