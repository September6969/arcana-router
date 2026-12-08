"""在真实 AstrBot 容器中运行打卡月历渲染器，使用临时数据。"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


PLUGIN_ROOT = Path("/AstrBot/data/plugins")
CALENDAR = PLUGIN_ROOT / "astrbot_plugin_checkin_calendar"
CGROUP = Path("/sys/fs/cgroup")
MIB = 1024 * 1024


def cgroup_mib(name: str) -> float:
    return int((CGROUP / name).read_text(encoding="ascii")) / MIB


def available_mib() -> float:
    for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024
    raise RuntimeError("无法确认主机剩余内存")


async def main() -> None:
    host_available = available_mib()
    cap = cgroup_mib("memory.max")
    before = cgroup_mib("memory.current")
    if host_available < 520 or cap - before < 470:
        raise RuntimeError("当前余量不足，先保留线上出图资源")
    os.nice(15)
    sys.path.insert(0, str(PLUGIN_ROOT))
    from PIL import Image
    from astrbot_plugin_checkin_calendar.presentation import payload
    from astrbot_plugin_checkin_calendar.rendering import CalendarRenderer
    from astrbot_plugin_checkin_calendar.store import MonthSnapshot

    tz = ZoneInfo("Asia/Shanghai")
    now = datetime.now(tz).date()
    snapshot = MonthSnapshot(now.strftime("%Y-%m"), {1: 2, 4: 1, 7: 3}, 6, 3)
    data = payload(snapshot, "渲染验收", now, tz.key)
    template = (CALENDAR / "templates/calendar.html").read_text(encoding="utf-8")
    samples = []
    peak = before

    async def sample_memory() -> None:
        nonlocal peak
        while True:
            peak = max(peak, cgroup_mib("memory.current"))
            await asyncio.sleep(0.05)

    observation = asyncio.create_task(sample_memory())
    with tempfile.TemporaryDirectory(prefix="arcana-calendar-render-") as temporary:
        renderer = CalendarRenderer(temporary)
        try:
            for phase in ("fresh_browser", "reused_browser"):
                start = time.monotonic()
                path = Path(await asyncio.wait_for(
                    renderer.render(template, data, {"compact_png": True}), timeout=25,
                ))
                milliseconds = (time.monotonic() - start) * 1000
                with Image.open(path) as image:
                    assert image.format == "PNG" and image.width >= 600 and image.height >= 300
                    size = list(image.size)
                    image.verify()
                samples.append({
                    "phase": phase, "duration_ms": round(milliseconds, 2),
                    "bytes": path.stat().st_size, "dimensions": size,
                })
        finally:
            observation.cancel()
            await asyncio.gather(observation, return_exceptions=True)
            await renderer.close()
    print(json.dumps({
        "fixture_only": True,
        "samples": samples,
        "host_available_before_mib": round(host_available, 2),
        "shared_astrbot_cap_mib": round(cap, 2),
        "shared_astrbot_before_mib": round(before, 2),
        "shared_astrbot_observed_peak_mib": round(peak, 2),
        "shared_astrbot_after_mib": round(cgroup_mib("memory.current"), 2),
    }))


if __name__ == "__main__":
    asyncio.run(main())
