"""Dense embeddings with sentence-transformers, for the GPU runner (``uv sync --group gpu``).

Models are pinned by revision; each one uses the query and document prompts its card or
configuration prescribes, normalised embeddings, and one truncation length for all inputs.
torch and sentence-transformers are imported only here, so the rest of the package runs
without them.
"""

import hashlib
import time
from pathlib import Path
from typing import Any

import numpy as np

REVISION = 40  # a pinned revision is a full commit hash


def load(spec: dict[str, Any], device: str | None = None) -> tuple[Any, dict[str, Any]]:
    """The model at its pinned revision, and a record of what was loaded."""
    import torch
    from huggingface_hub import snapshot_download
    from sentence_transformers import SentenceTransformer

    revision = spec["revision"]
    if not (isinstance(revision, str) and len(revision) == REVISION):
        raise SystemExit(f"{spec['model']}: pin a full commit hash as revision, not {revision!r}")
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.float16 if device == "cuda" else torch.float32
    folder = Path(snapshot_download(spec["model"], revision=revision))
    model = SentenceTransformer(
        str(folder), device=device, model_kwargs={"torch_dtype": dtype}, trust_remote_code=False
    )
    model.max_seq_length = spec["max_tokens"]
    record = {
        "model": spec["model"],
        "revision": revision,
        "device": device,
        "gpu": torch.cuda.get_device_name(0) if device == "cuda" else None,
        "dtype": str(dtype).replace("torch.", ""),
        "dimension": (
            getattr(model, "get_embedding_dimension", None)
            or model.get_sentence_embedding_dimension
        )(),
        "max_tokens": spec["max_tokens"],
        "query_prompt": spec["query_prompt"],
        "document_prompt": spec["document_prompt"],
        "files_sha256": {
            p.relative_to(folder).as_posix(): _sha256(p)
            for p in sorted(folder.rglob("*"))
            if p.is_file()
        },
        "versions": _versions(),
    }
    return model, record


def encode(model: Any, texts: list[str], prompt: str, batch: int) -> tuple[np.ndarray, int, float]:
    """Normalised float32 embeddings, how many inputs were truncated, and seconds taken."""
    tokenizer = model.tokenizer
    limit = model.max_seq_length
    lengths = [len(ids) for ids in tokenizer([prompt + t for t in texts])["input_ids"]]
    started = time.monotonic()
    found = model.encode(
        texts,
        prompt=prompt or None,
        batch_size=batch,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    return (
        np.asarray(found, dtype=np.float32),
        sum(n > limit for n in lengths),
        round(time.monotonic() - started, 1),
    )


def resolve(model_id: str) -> str:
    """The current commit hash of a model on the Hub (to pin it)."""
    from huggingface_hub import HfApi

    sha: str = HfApi().model_info(model_id).sha or ""
    return sha


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _versions() -> dict[str, str]:
    import sentence_transformers
    import torch
    import transformers

    return {
        "torch": torch.__version__,
        "cuda": str(torch.version.cuda),
        "sentence_transformers": sentence_transformers.__version__,
        "transformers": transformers.__version__,
    }
