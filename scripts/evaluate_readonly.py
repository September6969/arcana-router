"""固定样本评测真实编码器、最终参数和暖态耗时。"""
import argparse
import hashlib
import json
import math
import time
from pathlib import Path

from dialogue.schema import load_persona
from scripts.model_artifact import default_model_dir
from semantic.model import IntentIndex, eligible_text, resolve_semantic_command


def evaluate(index_dir, dataset=None):
    root = Path(__file__).resolve().parents[1]
    dataset = dataset or root / "tests/gold/readonly_semantic.json"
    samples = json.loads(dataset.read_text(encoding="utf-8"))
    daily = json.loads((root / "tests/gold/semantic.json").read_text(encoding="utf-8"))
    index = IntentIndex(default_model_dir(), index_dir, load_persona(root / "data/personas/arcana/seed.json"))
    index.classify("模型预热")
    durations = []
    def classify(text):
        start = time.perf_counter()
        label = index.classify(text) if eligible_text(text) else None
        durations.append((time.perf_counter() - start) * 1000)
        return label

    errors = []
    correct = {}
    for capability, rows in samples["accept"].items():
        correct[capability] = 0
        for text, args in rows:
            match = resolve_semantic_command(classify(text), text)
            actual = [match[1], list(match[2])] if match else None
            if actual == [capability, args]:
                correct[capability] += 1
            else:
                errors.append([text, [capability, args], actual])
    false_accepts = [(text, label) for text in samples["reject"] if (label := classify(text))]
    p95 = sorted(durations)[math.ceil(len(durations) * 0.95) - 1]
    daily_errors = [(text, expected, actual) for text, expected in
                    [*daily["accept"], *((q, None) for q in daily["reject"])]
                    if (actual := classify(text)) != expected]
    return dict(dataset_sha256=hashlib.sha256(dataset.read_bytes()).hexdigest(),
                correct=correct, total_correct=sum(correct.values()), errors=errors,
                false_accepts=false_accepts, daily_errors=daily_errors, warm_p95_ms=p95)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--dataset", type=Path, help="独立开发样本或固定验收集")
    args = parser.parse_args()
    result = evaluate(args.index, args.dataset)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(result["total_correct"], result["warm_p95_ms"])
