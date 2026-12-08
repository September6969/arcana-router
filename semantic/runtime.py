"""有界的异步语义运行时。Lite 路径无需加载语义依赖。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __package__ == "semantic":
    from core.linux_resources import effective_available_mib
else:
    from ..core.linux_resources import effective_available_mib

from .model import IntentIndex, SemanticMatch, eligible_text

_LOGGER = logging.getLogger(__name__)


class SemanticRuntime:
    def __init__(
        self, model_dir: Path, index_dir: Path, persona: dict[str, Any], *,
        available: Callable[[], float | None] = effective_available_mib,
        clock: Callable[[], float] = time.monotonic,
        load: Callable[..., IntentIndex] = IntentIndex,
        report: Callable[[str], None] = _LOGGER.info,
    ):
        self._build = lambda: load(model_dir, index_dir, persona)
        self._available = available
        self._clock = clock
        self._report = report
        self._resources: float | None = None
        self._check_after = 0.0
        self._resume_since: float | None = None
        self._paused = False
        self._failed = False
        self._closed = False
        self._index: IntentIndex | None = None
        self._worker: asyncio.Task | None = None
        self._queue: asyncio.Queue[tuple[str, bytes, asyncio.Future]] = asyncio.Queue(maxsize=4)
        self._cache: OrderedDict[bytes, SemanticMatch | None] = OrderedDict()

    @property
    def status(self) -> str:
        if self._closed:
            return "closed"
        if self._failed:
            return "unavailable"
        if self._paused:
            return "pressure"
        if self._index is None:
            return "cold"
        return "ready"

    def _may_accept(self, *, force: bool = False) -> bool:
        now = self._clock()
        if force or now >= self._check_after:
            self._resources = self._available()
            self._check_after = now + 1
        remaining = self._resources
        if remaining is None or remaining < (500 if self._index is None else 250):
            self._paused = True
            self._resume_since = None
            return False
        if not self._paused:
            return True
        if remaining <= 500:
            self._resume_since = None
            return False
        if self._resume_since is None:
            self._resume_since = now
        if now - self._resume_since < 60:
            return False
        self._paused = False
        return True

    def warmup(self) -> None:
        """在可用内存足够时异步预热，避免第一条消息承担冷加载。"""
        if self._closed or self._worker is not None or not self._may_accept():
            return
        reply = asyncio.get_running_loop().create_future()
        self._queue.put_nowait(("", b"", reply))
        self._worker = asyncio.create_task(self._run())

    async def classify_detail(self, text: str) -> SemanticMatch | None:
        if self._closed or self._failed or not eligible_text(text):
            return None
        if not self._may_accept():
            return None
        key = hashlib.sha256(text.encode("utf-8")).digest()
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        if self._queue.full():
            return None
        reply = asyncio.get_running_loop().create_future()
        self._queue.put_nowait((text, key, reply))
        if self._worker is None:
            self._worker = asyncio.create_task(self._run())
        try:
            return await asyncio.wait_for(reply, timeout=0.3)
        except TimeoutError:
            return None

    async def classify(self, text: str) -> str | None:
        match = await self.classify_detail(text)
        return match.intent if match is not None else None

    async def _run(self) -> None:
        try:
            while not self._queue.empty():
                text, key, reply = self._queue.get_nowait()
                if reply.cancelled():
                    continue
                result = None
                try:
                    if self._closed or self._failed or not self._may_accept():
                        continue
                    if self._index is None:
                        self._index = await asyncio.to_thread(self._build)
                        if self._closed or not self._may_accept(force=True):
                            continue
                        self._report("Arcana 离线语义模型已加载")
                    if not text or reply.cancelled():
                        continue
                    if hasattr(self._index, "classify_detail"):
                        result = await asyncio.to_thread(self._index.classify_detail, text)
                    else:
                        intent = await asyncio.to_thread(self._index.classify, text)
                        result = SemanticMatch(intent=intent, score=1.0, margin=1.0) if intent is not None else None
                    if not reply.cancelled() and not self._closed:
                        self._cache[key] = result
                        if len(self._cache) > 1024:
                            self._cache.popitem(last=False)
                except Exception as exc:
                    _LOGGER.warning("Arcana 语义回退 Lite：%s", type(exc).__name__)
                    self._failed = True
                    self._index = None
                    self._cache.clear()
                finally:
                    if not reply.done():
                        reply.set_result(result if not self._closed else None)
        finally:
            self._worker = None

    async def close(self) -> None:
        self._closed = True
        while not self._queue.empty():
            _, _, reply = self._queue.get_nowait()
            if not reply.done():
                reply.set_result(None)
        if self._worker is not None:
            await asyncio.shield(self._worker)
        self._index = None
        self._cache.clear()
