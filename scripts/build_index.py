"""使用固定 INT8 模型离线生成可校验的 JSON 元数据与 NumPy 向量文件。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

if __package__:
    from .model_artifact import ArtifactError, default_model_dir, encode_texts, load_manifest, verify_model_files
else:
    from model_artifact import ArtifactError, default_model_dir, encode_texts, load_manifest, verify_model_files


def read_corpus(path: Path) -> tuple[list[str], list[str], str]:
    text = path.read_bytes().decode("utf-8")
    canonical = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    ids: list[str] = []
    texts: list[str] = []
    for line_number, line in enumerate(canonical.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"语料第 {line_number} 行不是有效 JSON：{exc}") from exc
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
            raise ValueError(f"语料第 {line_number} 行缺少非空字符串 id")
        if not isinstance(item.get("text"), str) or not item["text"].strip():
            raise ValueError(f"语料第 {line_number} 行缺少非空字符串 text")
        ids.append(item["id"])
        texts.append(item["text"])
    if not ids:
        raise ValueError("语料不能为空")
    if len(set(ids)) != len(ids):
        raise ValueError("语料 ID 重复")
    return ids, texts, hashlib.sha256(canonical).hexdigest()


def build_index(corpus_path: Path, output_dir: Path, model_dir: Path | None = None) -> dict[str, Any]:
    verify_model_files(model_dir)
    ids, texts, corpus_sha = read_corpus(corpus_path)
    vectors = encode_texts(texts, model_dir=model_dir, variant="int8")
    model = load_manifest()["model"]
    if vectors.shape != (len(ids), model["dimension"]):
        raise ArtifactError(f"向量矩阵维度无效：{vectors.shape}")

    output_dir.mkdir(parents=True, exist_ok=True)
    vectors_path = output_dir / "vectors.npy"
    with vectors_path.open("wb") as handle:
        np.save(handle, vectors.astype(np.float32, copy=False), allow_pickle=False)
    vector_sha = hashlib.sha256(vectors_path.read_bytes()).hexdigest()
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "model_repo": model["conversion_repo"],
        "model_revision": model["conversion_revision"],
        "model_sha256": model["files"]["onnx/model_int8.onnx"]["sha256"],
        "corpus_sha256": corpus_sha,
        "vectors_file": vectors_path.name,
        "vectors_sha256": vector_sha,
        "dimension": model["dimension"],
        "count": len(ids),
        "example_ids": ids,
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="用已缓存的固定 INT8 工件离线构建向量索引")
    parser.add_argument("--corpus", type=Path, required=True, help="UTF-8 JSONL，每行含 id 和 text")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, default=default_model_dir())
    args = parser.parse_args()
    try:
        manifest = build_index(args.corpus, args.output_dir, args.model_dir)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
    except Exception as exc:
        print(f"索引构建失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
