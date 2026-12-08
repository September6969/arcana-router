"""以真实模型测量独立样本质量和资源开销。"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

from core.linux_resources import effective_available_mib
from dialogue.schema import load_persona
from semantic.model import IntentIndex, eligible_text

from .benchmark import _linux_cgroup_info, _linux_memory_info, _process_memory_info
from .model_artifact import default_model_dir


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, default=default_model_dir())
    parser.add_argument("--index-dir", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=1000)
    parser.add_argument("--dataset", type=Path)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("样本数必须为正")
    root = Path(__file__).resolve().parents[1]
    dataset = args.dataset or root / "tests/gold/semantic.json"
    corpus = json.loads(dataset.read_text(encoding="utf-8"))
    persona = load_persona(root / "data/personas/arcana/seed.json")
    before = _process_memory_info()
    available_before = effective_available_mib()
    start = time.perf_counter()
    index = IntentIndex(args.model_dir, args.index_dir, persona)
    cold_ms = (time.perf_counter() - start) * 1000
    positives = [(text, label, index.classify(text) if eligible_text(text) else None)
                 for text, label in corpus["accept"]]
    negatives = [(text, index.classify(text) if eligible_text(text) else None) for text in corpus["reject"]]
    tp = sum(expected == actual for _, expected, actual in positives)
    wrong = [row for row in positives if row[2] is not None and row[1] != row[2]]
    false_accepts = [row for row in negatives if row[1] is not None]
    fp = len(wrong) + len(false_accepts)
    durations = []
    for n in range(args.samples):
        text = positives[n % len(positives)][0]
        t0 = time.perf_counter_ns()
        index.classify(text)
        durations.append(time.perf_counter_ns() - t0)
    durations.sort()
    after = _process_memory_info()
    bounds = _linux_cgroup_info()
    physical = _linux_memory_info()
    print(json.dumps({
        "pid": os.getpid(), "python": sys.version.split()[0], "warm_samples": len(durations),
        "quality": {
            "tp": tp, "fp": fp, "fn": len(positives) - tp,
            "precision": tp / (tp + fp) if tp + fp else 0,
            "recall": tp / len(positives), "coverage": (tp + fp) / (len(positives) + len(negatives)),
            "positive_denominator": len(positives), "negative_denominator": len(negatives),
            "wrong_intent": wrong, "false_accepts": false_accepts,
            "unaccepted_positive": [text for text, _, actual in positives if actual is None],
        },
        "cold_ms": cold_ms, "warm_p95_ms": durations[math.ceil(len(durations) * 0.95) - 1] / 1e6,
        "process_before": before, "process_after": after, "cgroup": bounds,
        "physical": physical, "effective_available_before_mib": available_before,
        "effective_available_after_mib": effective_available_mib(),
    }, ensure_ascii=True))
    return 0 if tp > 0 and tp / (tp + fp) >= 0.95 else 1


if __name__ == "__main__":
    raise SystemExit(main())
