"""固定模型工件的离线校验与 CPU 编码工具。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "docs" / "evidence" / "phase1" / "model_artifact.json"


class ArtifactError(RuntimeError):
    """模型或索引工件不符合固定清单。"""


def load_manifest() -> dict[str, Any]:
    with MANIFEST_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def default_model_dir() -> Path:
    model = load_manifest()["model"]
    override = os.environ.get("ARCANA_MODEL_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return (
        Path.home()
        / ".cache"
        / "arcana-router"
        / "models"
        / model["name"]
        / model["conversion_revision"]
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_model_files(model_dir: Path | None = None) -> dict[str, Path]:
    root = model_dir or default_model_dir()
    declared = load_manifest()["model"]["files"]
    resolved: dict[str, Path] = {}
    failures: list[str] = []
    for relative, metadata in declared.items():
        path = root.joinpath(*relative.split("/"))
        resolved[relative] = path
        if not path.is_file():
            failures.append(f"缺少 {relative}")
            continue
        size = path.stat().st_size
        digest = sha256_file(path)
        if size != metadata["size_bytes"]:
            failures.append(f"{relative} 大小 {size} != {metadata['size_bytes']}")
        if digest != metadata["sha256"]:
            failures.append(f"{relative} SHA256 不匹配")
    if failures:
        raise ArtifactError("模型工件校验失败：" + "；".join(failures))
    return resolved


def encode_texts(
    texts: Iterable[str],
    *,
    model_dir: Path | None = None,
    variant: str = "int8",
) -> Any:
    """用固定 tokenizer 和 CPU ONNX 会话生成 CLS、L2 归一化向量。"""
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    paths = verify_model_files(model_dir)
    model = load_manifest()["model"]
    if variant not in {"fp32", "int8"}:
        raise ValueError("variant 必须为 fp32 或 int8")
    model_path = paths["onnx/model.onnx" if variant == "fp32" else "onnx/model_int8.onnx"]

    tokenizer = Tokenizer.from_file(str(paths["tokenizer.json"]))
    tokenizer.enable_truncation(max_length=model["max_sequence_length"])
    session_options = ort.SessionOptions()
    session_options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    session_options.intra_op_num_threads = 1
    session_options.inter_op_num_threads = 1
    session = ort.InferenceSession(
        str(model_path),
        sess_options=session_options,
        providers=["CPUExecutionProvider"],
    )
    input_names = {item.name for item in session.get_inputs()}
    expected_names = set(model["input_names"])
    if input_names != expected_names:
        raise ArtifactError(f"ONNX 输入不匹配：{sorted(input_names)} != {sorted(expected_names)}")
    output_names = [item.name for item in session.get_outputs()]
    if model["output_name"] not in output_names:
        raise ArtifactError(f"ONNX 输出缺少 {model['output_name']}：{output_names}")

    vectors = []
    for text in texts:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("文本必须是非空字符串")
        encoding = tokenizer.encode(text, add_special_tokens=True)
        feeds = {
            "input_ids": np.asarray([encoding.ids], dtype=np.int64),
            "attention_mask": np.asarray([encoding.attention_mask], dtype=np.int64),
            "token_type_ids": np.asarray([encoding.type_ids], dtype=np.int64),
        }
        output = session.run([model["output_name"]], feeds)[0]
        if output.ndim != 3 or output.shape[0] != 1 or output.shape[2] != model["dimension"]:
            raise ArtifactError(f"ONNX 输出维度无效：{output.shape}")
        vector = output[0, 0, :].astype(np.float32, copy=False)
        norm = float(np.linalg.norm(vector))
        if not np.isfinite(norm) or norm <= 0:
            raise ArtifactError("模型输出范数无效")
        vectors.append(vector / norm)
    return np.asarray(vectors, dtype=np.float32)


def verify_index(index_dir: Path, model_dir: Path | None = None) -> dict[str, Any]:
    """校验索引清单、向量内容、模型绑定与维度。"""
    import numpy as np

    manifest_path = index_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ArtifactError("索引缺少 manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    vectors_name = manifest.get("vectors_file")
    if vectors_name != "vectors.npy":
        raise ArtifactError("索引向量文件名无效")
    vectors_path = index_dir / vectors_name
    if not vectors_path.is_file():
        raise ArtifactError("索引向量文件缺失")
    if sha256_file(vectors_path) != manifest.get("vectors_sha256"):
        raise ArtifactError("索引向量 SHA256 不匹配")

    model = load_manifest()["model"]
    verify_model_files(model_dir)
    expected_model_sha = model["files"]["onnx/model_int8.onnx"]["sha256"]
    if manifest.get("model_sha256") != expected_model_sha:
        raise ArtifactError("索引绑定的模型 SHA256 不匹配")
    vectors = np.load(vectors_path, allow_pickle=False)
    ids = manifest.get("example_ids")
    dimension = model["dimension"]
    if vectors.ndim != 2 or vectors.shape[1] != dimension:
        raise ArtifactError(f"索引维度无效：{vectors.shape}")
    if not isinstance(ids, list) or len(ids) != vectors.shape[0] or not ids:
        raise ArtifactError("索引示例 ID 与向量行数不一致")
    if any(not isinstance(item, str) or not item for item in ids):
        raise ArtifactError("索引示例 ID 无效")
    if len(set(ids)) != len(ids):
        raise ArtifactError("索引示例 ID 重复")
    if not np.isfinite(vectors).all():
        raise ArtifactError("索引含非有限向量值")
    norms = np.linalg.norm(vectors, axis=1)
    if not np.allclose(norms, 1.0, atol=1e-5):
        raise ArtifactError("索引向量没有按 L2 归一化")
    if manifest.get("dimension") != dimension or manifest.get("count") != vectors.shape[0]:
        raise ArtifactError("索引清单维度或计数不一致")
    corpus_sha = manifest.get("corpus_sha256")
    if not isinstance(corpus_sha, str) or len(corpus_sha) != 64:
        raise ArtifactError("索引缺少语料 SHA256")
    try:
        bytes.fromhex(corpus_sha)
    except ValueError as exc:
        raise ArtifactError("索引语料 SHA256 格式无效") from exc
    return manifest
