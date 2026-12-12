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


def _step(message: str) -> None:
    """Progress on stdout, flushed, so the last line before a crash says where it was."""
    print(f"dense: {message}", flush=True)


def require_cuda() -> str:
    """Stop with a readable error when CUDA cannot be used, instead of falling back to the CPU
    for a configuration registered to run on the GPU."""
    import torch

    _step(f"torch {torch.__version__}, built for CUDA {torch.version.cuda}")
    if not torch.cuda.is_available():
        raise SystemExit(
            f"dense: CUDA is not available to torch {torch.__version__} (built for CUDA"
            f" {torch.version.cuda}); check nvidia-smi and the driver, or run the diagnose queue"
            " (docs/GPU_RUNNER.md). Not falling back to the CPU."
        )
    name: str = torch.cuda.get_device_name(0)
    _step(f"CUDA device {name}; a tensor operation on it")
    (torch.ones(2, device="cuda") + 1).sum().item()
    torch.cuda.synchronize()
    return name


def load(
    spec: dict[str, Any], device: str | None = None, dtype: str | None = None
) -> tuple[Any, dict[str, Any]]:
    """The model at its pinned revision, and a record of what was loaded. ``device`` None
    means the GPU, required; pass "cpu" explicitly for a CPU check."""
    import torch
    from huggingface_hub import snapshot_download
    from sentence_transformers import SentenceTransformer

    revision = spec["revision"]
    if not (isinstance(revision, str) and len(revision) == REVISION):
        raise SystemExit(f"{spec['model']}: pin a full commit hash as revision, not {revision!r}")
    if device is None:
        require_cuda()
        device = "cuda"
    wanted = getattr(torch, dtype or ("float16" if device == "cuda" else "float32"))
    _step(f"downloading {spec['model']}@{revision[:7]}")
    folder = Path(snapshot_download(spec["model"], revision=revision))
    _step(f"loading on {device}, {wanted}")
    model = SentenceTransformer(
        str(folder), device=device, model_kwargs={"dtype": wanted}, trust_remote_code=False
    )
    model.max_seq_length = spec["max_tokens"]
    loaded = next(model.parameters()).dtype
    if loaded != wanted:
        raise SystemExit(f"dense: asked for {wanted}, the weights loaded as {loaded}")
    record = {
        "model": spec["model"],
        "revision": revision,
        "device": device,
        "gpu": torch.cuda.get_device_name(0) if device == "cuda" else None,
        "dtype": str(wanted).replace("torch.", ""),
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
    _step(f"tokenizing {len(texts)} texts to count truncation")
    lengths = [len(ids) for ids in tokenizer([prompt + t for t in texts])["input_ids"]]
    _step(f"encoding {len(texts)} texts, batch {batch}")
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


# ── Diagnostics (gpu/queue/diagnose.yaml) ──────────────────────────────────────────────────
# Each check runs in its own process, so a crash (e.g. a segfault while the CUDA driver
# initialises) is recorded with its exit signal and Python stack (faulthandler) and the later
# checks still run. A Python check that crashes is retried once with TOKENIZERS_PARALLELISM=false
# and OMP_NUM_THREADS=1, to tell a thread clash from the rest. Candidate environments (another
# torch build, another cuda-bindings, an environment switch) run the CUDA checks again in their
# own virtual environment, so the project's lock is untouched until one is shown to work.

SHELL_CHECKS = {
    "platform": "uname -a; cat /proc/version; . /etc/os-release && echo $PRETTY_NAME",
    "glibc": "ldd --version | head -1",
    "nvidia-smi": (
        "nvidia-smi --query-gpu=driver_version,name,memory.total --format=csv,noheader;"
        " nvidia-smi | head -4 | tail -1"
    ),
    "wsl libraries": "ls -l /usr/lib/wsl/lib",
    "loader: libcuda": "ldconfig -p | grep -E 'libcuda|libnvidia-ml' || echo none",
    "other libcuda copies": (
        "find /usr /opt /lib -xdev -name 'libcuda.so*' -not -path '/usr/lib/wsl/*'"
        " 2>/dev/null | head -20; true"
    ),
    "system CUDA / NVIDIA packages": (
        "ls -d /usr/local/cuda* 2>/dev/null; dpkg -l 2>/dev/null | grep -iE 'nvidia|cuda'"
        " | awk '{print $2, $3}' | head -20; true"
    ),
    "environment": (
        "echo LD_LIBRARY_PATH=$LD_LIBRARY_PATH; echo CUDA_VISIBLE_DEVICES=$CUDA_VISIBLE_DEVICES;"
        " nproc; free -g | head -2"
    ),
}

_MAPS = "print([l.split()[-1] for l in open('/proc/self/maps') if 'cuda' in l.split()[-1]][:12])"
_LOAD = """
import json, os, torch
from huggingface_hub import snapshot_download
from sentence_transformers import SentenceTransformer
spec = json.loads(os.environ["IR_DENSE_SPEC"])
folder = snapshot_download(spec["model"], revision=spec["revision"])
"""
_ENCODE = """
texts = ["The UE shall start timer T3510."] + ["The network shall reject the request. " * 120] * 7
out = model.encode(texts, prompt=spec["query_prompt"] or None, normalize_embeddings=True)
print(out.shape, out.dtype, float(abs(out).sum()))
"""
CUDA_CHECKS = {
    "python": "import platform, sys; print(sys.version); print(platform.libc_ver())",
    "packages": (
        "from importlib.metadata import version as v\n"
        "for p in ['numpy', 'torch', 'cuda-bindings', 'cuda-toolkit', 'nvidia-cuda-runtime',"
        " 'nvidia-cuda-runtime-cu12', 'transformers', 'sentence-transformers', 'tokenizers']:\n"
        "    try: print(p, v(p))\n"
        "    except Exception: print(p, '-')"
    ),
    "cuInit via ctypes (the driver alone)": (
        "import ctypes; lib = ctypes.CDLL('libcuda.so.1'); print('cuInit', lib.cuInit(0));"
        " n = ctypes.c_int(); print('cuDeviceGetCount', lib.cuDeviceGetCount(ctypes.byref(n)),"
        " n.value); v = ctypes.c_int(); lib.cuDriverGetVersion(ctypes.byref(v));"
        " print('driver API version', v.value); " + _MAPS
    ),
    "cuInit via cuda.bindings": (
        "from cuda.bindings import driver; print(driver.cuInit(0));"
        " print(driver.cuDriverGetVersion()); " + _MAPS
    ),
    "import torch": (
        "import torch; print(torch.__version__, 'cuda', torch.version.cuda);"
        " print(torch.__config__.show()[:1200])"
    ),
    "cuda available": (
        "import torch; ok = torch.cuda.is_available(); print(ok, torch.cuda.device_count());"
        " print(torch.cuda.get_device_name(0) if ok else '-'); " + _MAPS
    ),
    "tensor op on cuda": (
        "import torch; x = torch.ones(4, device='cuda') + 1; torch.cuda.synchronize();"
        " print(x.sum().item())"
    ),
    "fp16 matmul on cuda": (
        "import torch; a = torch.randn(512, 512, device='cuda', dtype=torch.float16);"
        " print((a @ a).float().abs().mean().item())"
    ),
    "cudnn": "import torch; torch.zeros(1, device='cuda'); print(torch.backends.cudnn.version())",
    "import transformers": "import transformers; print(transformers.__version__)",
    "import sentence_transformers": (
        "import sentence_transformers; print(sentence_transformers.__version__)"
    ),
    "model on cuda, fp16 (as dense.load)": _LOAD
    + "model = SentenceTransformer(folder, device='cuda',"
    + " model_kwargs={'dtype': torch.float16})\n"
    + "model.max_seq_length = spec['max_tokens']\n"
    + _ENCODE,
}
PROJECT_CHECKS = {
    "model on cpu": _LOAD + "model = SentenceTransformer(folder, device='cpu')\n" + _ENCODE,
    "model on cuda, fp32": _LOAD + "model = SentenceTransformer(folder, device='cuda')\n" + _ENCODE,
    "fp16 vs fp32 rankings (300 units; qwen3_06b, otel_600m)": (
        "import subprocess\n"
        "subprocess.run(['dvc', 'pull', '-q', 'fetch@nas_specs'], check=True)\n"
        "from info_retrieval import pairtest\n"
        "for model in ('qwen3_06b', 'otel_600m'):\n"
        "    pairtest.precision_check(model)"
    ),
    "dense.load + dense.encode (as ir pairs-embed)": (
        "import json, os\nfrom info_retrieval import dense\n"
        "spec = json.loads(os.environ['IR_DENSE_SPEC'])\n"
        "model, record = dense.load(spec)\n"
        "texts = ['The network shall reject the request. ' * 120] * 50\n"
        "found, cut, seconds = dense.encode(model, texts, spec['document_prompt'], 16)\n"
        "print(record['device'], record['dtype'], found.shape, cut, 'truncated', seconds, 's')"
    ),
}


def diagnose(
    spec: dict[str, Any], candidates: list[dict[str, Any]], timeout: int = 900
) -> list[dict[str, Any]]:
    """The shell checks, then the CUDA checks in each candidate environment: the project's
    own (no ``install``) or a fresh virtual environment built by its ``install`` commands
    (each a list of ``uv pip install`` arguments); ``env`` adds environment variables. Each
    record: candidate, check, status ok / failed (exit code) / crashed (signal), output."""
    import json
    import os
    import sys
    import tempfile

    base = {**os.environ, "PYTHONFAULTHANDLER": "1", "IR_DENSE_SPEC": json.dumps(spec)}
    found = [
        {"candidate": "system", **_check(name, ["bash", "-c", cmd], base, timeout)}
        for name, cmd in SHELL_CHECKS.items()
    ]
    for candidate in candidates or [{"name": "lock"}]:
        env = {**base, **{k: str(v) for k, v in (candidate.get("env") or {}).items()}}
        python, checks = sys.executable, dict(CUDA_CHECKS)
        if candidate.get("install"):
            folder = tempfile.mkdtemp(prefix="ir-diagnose-")
            python = f"{folder}/bin/python"
            steps = [["uv", "venv", "-q", "--python", sys.executable, folder]] + [
                ["uv", "pip", "install", "-q", "--python", python, *args]
                for args in candidate["install"]
            ]
            setup = _check("install", ["bash", "-c", " && ".join(map(_quote, steps))], env, 3600)
            found.append({"candidate": candidate["name"], **setup})
            print(f"diagnose [{candidate['name']}] install: {setup['status']}", flush=True)
            if setup["status"] != "ok":
                continue
        else:
            checks |= PROJECT_CHECKS
        for name, code in checks.items():
            result = _check(name, [python, "-X", "faulthandler", "-c", code], env, timeout)
            if result["status"] == "crashed":
                calm = {**env, "TOKENIZERS_PARALLELISM": "false", "OMP_NUM_THREADS": "1"}
                retry = _check(name, [python, "-X", "faulthandler", "-c", code], calm, timeout)
                result["retry_one_thread"] = {k: retry[k] for k in ("status", "code", "output")}
            found.append({"candidate": candidate["name"], **result})
            print(f"diagnose [{candidate['name']}] {name}: {result['status']}", flush=True)
    return found


def _quote(argv: list[str]) -> str:
    import shlex

    return " ".join(shlex.quote(a) for a in argv)


def _check(name: str, argv: list[str], env: dict[str, str], timeout: int) -> dict[str, Any]:
    import subprocess

    try:
        done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=timeout)
        code: int | None = done.returncode
        output = (done.stdout + done.stderr).strip()
    except subprocess.TimeoutExpired as error:
        code, output = None, f"timed out after {timeout} s: {error}"
    status = "ok" if code == 0 else "crashed" if code is not None and code < 0 else "failed"
    return {"check": name, "status": status, "code": code, "output": output[-2000:]}
