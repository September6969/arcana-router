"""显式下载并校验固定模型工件；运行时模块不调用本脚本。"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.request
from pathlib import Path

if __package__:
    from .model_artifact import default_model_dir, load_manifest, sha256_file
else:
    from model_artifact import default_model_dir, load_manifest, sha256_file


def prepare(model_dir: Path, *, force: bool = False) -> None:
    model = load_manifest()["model"]
    base = (
        "https://huggingface.co/"
        + model["conversion_repo"]
        + "/resolve/"
        + model["conversion_revision"]
        + "/"
    )
    for relative, metadata in model["files"].items():
        target = model_dir.joinpath(*relative.split("/"))
        if target.is_file() and not force:
            if target.stat().st_size == metadata["size_bytes"] and sha256_file(target) == metadata["sha256"]:
                print(f"已校验 {relative}")
                continue
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".partial")
        request = urllib.request.Request(base + relative, headers={"User-Agent": "ArcanaRouter-offline-preparer/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as output:
                while True:
                    block = response.read(1024 * 1024)
                    if not block:
                        break
                    output.write(block)
            size = temporary.stat().st_size
            digest = sha256_file(temporary)
            if size != metadata["size_bytes"] or digest != metadata["sha256"]:
                temporary.unlink(missing_ok=True)
                raise RuntimeError(f"{relative} 下载后校验失败：size={size}, sha256={digest}")
            os.replace(temporary, target)
            print(f"已下载并校验 {relative}")
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
    print(f"模型工件就绪：{model_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(description="显式准备固定 BGE INT8/FP32 工件")
    parser.add_argument("--model-dir", type=Path, default=default_model_dir())
    parser.add_argument("--force", action="store_true", help="即使缓存文件有效也重新下载")
    args = parser.parse_args()
    try:
        prepare(args.model_dir.expanduser().resolve(), force=args.force)
    except Exception as exc:
        print(f"模型准备失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
