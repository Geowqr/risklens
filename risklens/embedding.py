"""Shared, checksum-pinned BGE-small-zh-v1.5 (int8 ONNX), no external inference."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import os
import numpy as np

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE / "models" / "bge"
if not ROOT.is_dir():
    ROOT = BASE / "runtime" / "bge"
REV = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
FILES = {
    "bge.json": ("tokenizer.json", "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"),
    "bge.onnx": ("onnx/model_quantized.onnx", "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc"),
}


def prepare():
    from urllib.request import urlopen
    ROOT.mkdir(exist_ok=True, parents=True)
    for name, (remote, expected) in FILES.items():
        target = ROOT / name
        if target.exists() and sha256(target.read_bytes()).hexdigest() == expected:
            continue
        with urlopen(f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REV}/{remote}", timeout=60) as r:
            blob = r.read(26_000_000)
        if sha256(blob).hexdigest() != expected:
            raise ValueError("BGE 文件校验失败")
        target.write_bytes(blob)
    model.cache_clear()


@lru_cache(maxsize=1)
def model():
    if os.getenv("RISKLENS_BGE") == "0":
        return None
    try:
        for name, (_, expected) in FILES.items():
            if sha256((ROOT / name).read_bytes()).hexdigest() != expected:
                return None
        import onnxruntime as ort
        from tokenizers import Tokenizer
        tok = Tokenizer.from_file(str(ROOT / "bge.json"))
        tok.enable_padding()
        tok.enable_truncation(max_length=512)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        return tok, ort.InferenceSession(str(ROOT / "bge.onnx"), opts, providers=["CPUExecutionProvider"])
    except (OSError, ImportError, RuntimeError):
        return None


def encode(texts):
    engine = model()
    if not engine:
        raise RuntimeError("请先运行 python -m risklens.embedding")
    tok, session = engine
    result = []
    for i in range(0, len(texts), 12):
        batch = tok.encode_batch(texts[i:i+12])
        inputs = {name: np.asarray([getattr(item, attr) for item in batch], dtype=np.int64)
                  for name, attr in (("input_ids","ids"), ("attention_mask","attention_mask"),
                                     ("token_type_ids","type_ids"))}
        cls = session.run(None, inputs)[0][:, 0, :]
        result.append(cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-9))
    return np.vstack(result)


if __name__ == "__main__":
    prepare()
    print("BGE", encode(["风险分析"]).shape)
