"""离线构建并固定 Arcana 角色包的语义索引。"""

from __future__ import annotations

import argparse
from pathlib import Path

from dialogue.schema import load_persona
from semantic.model import corpus_rows

from .build_index import build_index
from .model_artifact import default_model_dir


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, default=default_model_dir())
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--persona", type=Path, default=Path("data/personas/arcana/seed.json"))
    args = parser.parse_args()
    rows, _ = corpus_rows(load_persona(args.persona))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    corpus = args.output_dir / "corpus.jsonl"
    corpus.write_bytes(rows)
    metadata = build_index(corpus, args.output_dir, args.model_dir)
    print(metadata["count"], metadata["vectors_sha256"])


if __name__ == "__main__":
    main()
