"""运行可复现的 Lite 本机 smoke，并记录目标环境能力是否真实可测。"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import math
import os
import platform
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


_PROCESS_ENTRY = time.perf_counter()
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from tests.host_stub import HostStub, StubEvent


_MIB = 1024 * 1024
_TARGET_MEMORY_BYTES = 2 * 1024 * _MIB
_MAX_SAMPLES = 100_000


def _read_integer(path: Path) -> int | None:
    """读取一个 cgroup 数值文件；无限制或不可读时返回空值。"""
    try:
        value = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    if not value or value == "max":
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


def _linux_memory_info() -> dict[str, int | None]:
    """读取 Linux 可见的物理内存总量与 MemAvailable。"""
    result: dict[str, int | None] = {"total_bytes": None, "available_bytes": None}
    try:
        rows = Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError):
        return result
    for row in rows:
        name, separator, rest = row.partition(":")
        if not separator or name not in {"MemTotal", "MemAvailable"}:
            continue
        fields = rest.split()
        if len(fields) >= 2 and fields[1] == "kB":
            try:
                result["total_bytes" if name == "MemTotal" else "available_bytes"] = int(fields[0]) * 1024
            except ValueError:
                pass
    return result


def _unescape_mount_path(value: str) -> str:
    """还原 mountinfo 中以八进制形式转义的挂载路径。"""
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)


def _linux_cgroup_directory(controller: str) -> Path:
    """根据当前进程成员路径和 mountinfo 定位实际 cgroup 目录。"""
    fallback = Path("/sys/fs/cgroup")
    if controller in {"memory", "cpu"}:
        fallback /= controller
    try:
        memberships = Path("/proc/self/cgroup").read_text(encoding="ascii").splitlines()
        mount_rows = Path("/proc/self/mountinfo").read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError):
        return fallback

    member_path = None
    for row in memberships:
        fields = row.split(":", 2)
        if len(fields) != 3:
            continue
        controllers = fields[1].split(",") if fields[1] else []
        if (controller == "unified" and not controllers) or controller in controllers:
            member_path = fields[2]
            break
    if member_path is None:
        return fallback

    for row in mount_rows:
        before, separator, after = row.partition(" - ")
        if not separator:
            continue
        mount_fields = before.split()
        filesystem_fields = after.split()
        if len(mount_fields) < 6 or len(filesystem_fields) < 3:
            continue
        filesystem = filesystem_fields[0]
        if controller == "unified":
            if filesystem != "cgroup2":
                continue
        else:
            if filesystem != "cgroup":
                continue
            mounted_controllers = set(filesystem_fields[2].split(","))
            mounted_controllers.update(mount_fields[5].split(","))
            if controller not in mounted_controllers:
                continue

        mount_root = Path(_unescape_mount_path(mount_fields[3]))
        mount_point = Path(_unescape_mount_path(mount_fields[4]))
        member = Path(member_path)
        try:
            relative = member.relative_to(mount_root)
        except ValueError:
            continue
        return mount_point / relative

    return fallback


def _linux_cgroup_info() -> dict[str, Any]:
    """只读当前 Linux cgroup 可见的限额、用量与峰值。"""
    if platform.system() != "Linux":
        return {
            "available": False,
            "source": None,
            "memory_controller_available": False,
            "cpu_controller_available": False,
            "memory_limit_bytes": None,
            "memory_current_bytes": None,
            "memory_peak_bytes": None,
            "cpu_limit_cores": None,
            "target_2h2g_verified": False,
            "reason": "非 Linux 平台；没有读取 Linux cgroup。",
        }

    v2_root = _linux_cgroup_directory("unified")
    v2_memory = v2_root / "memory.max"
    v2_cpu = v2_root / "cpu.max"
    if v2_memory.is_file() or v2_cpu.is_file():
        memory_limit = _read_integer(v2_memory)
        memory_current = _read_integer(v2_root / "memory.current")
        memory_peak = _read_integer(v2_root / "memory.peak")
        cpu_limit = None
        cpu_available = False
        try:
            fields = v2_cpu.read_text(encoding="ascii").split()
            if len(fields) == 2:
                cpu_available = True
                if fields[0] != "max":
                    quota, period = int(fields[0]), int(fields[1])
                    if quota > 0 and period > 0:
                        cpu_limit = quota / period
        except (OSError, UnicodeError, ValueError):
            pass
        memory_available = v2_memory.is_file()
        return {
            "available": memory_available or cpu_available,
            "source": "cgroup_v2",
            "memory_controller_available": memory_available,
            "cpu_controller_available": cpu_available,
            "memory_limit_bytes": memory_limit,
            "memory_current_bytes": memory_current,
            "memory_peak_bytes": memory_peak,
            "cpu_limit_cores": cpu_limit,
            "target_2h2g_verified": (
                memory_limit == _TARGET_MEMORY_BYTES and cpu_limit is not None and math.isclose(cpu_limit, 2.0)
            ),
            "reason": None,
        }

    v1_memory_dir = _linux_cgroup_directory("memory")
    v1_cpu_dir = _linux_cgroup_directory("cpu")
    v1_memory = v1_memory_dir / "memory.limit_in_bytes"
    v1_cpu_quota = v1_cpu_dir / "cpu.cfs_quota_us"
    v1_cpu_period = v1_cpu_dir / "cpu.cfs_period_us"
    if v1_memory.is_file() or v1_cpu_quota.is_file():
        raw_limit = _read_integer(v1_memory)
        memory_limit = raw_limit if raw_limit is not None and raw_limit < (1 << 60) else None
        memory_current = _read_integer(v1_memory_dir / "memory.usage_in_bytes")
        memory_peak = _read_integer(v1_memory_dir / "memory.max_usage_in_bytes")
        quota = _read_integer(v1_cpu_quota)
        period = _read_integer(v1_cpu_period)
        cpu_limit = quota / period if quota is not None and period else None
        memory_available = v1_memory.is_file()
        cpu_available = v1_cpu_quota.is_file() and v1_cpu_period.is_file()
        return {
            "available": memory_available or cpu_available,
            "source": "cgroup_v1",
            "memory_controller_available": memory_available,
            "cpu_controller_available": cpu_available,
            "memory_limit_bytes": memory_limit,
            "memory_current_bytes": memory_current,
            "memory_peak_bytes": memory_peak,
            "cpu_limit_cores": cpu_limit,
            "target_2h2g_verified": (
                memory_limit == _TARGET_MEMORY_BYTES and cpu_limit is not None and math.isclose(cpu_limit, 2.0)
            ),
            "reason": None,
        }

    return {
        "available": False,
        "source": None,
        "memory_controller_available": False,
        "cpu_controller_available": False,
        "memory_limit_bytes": None,
        "memory_current_bytes": None,
        "memory_peak_bytes": None,
        "cpu_limit_cores": None,
        "target_2h2g_verified": False,
        "reason": "Linux cgroup v1/v2 文件未发现。",
    }


def _process_memory_info() -> dict[str, int | None]:
    """读取当前 Python 进程 RSS，并在系统提供时读取私有内存。"""
    if platform.system() == "Windows":
        try:
            from ctypes import wintypes

            class ProcessMemoryCountersEx(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("page_fault_count", wintypes.DWORD),
                    ("peak_working_set_size", ctypes.c_size_t),
                    ("working_set_size", ctypes.c_size_t),
                    ("quota_peak_paged_pool_usage", ctypes.c_size_t),
                    ("quota_paged_pool_usage", ctypes.c_size_t),
                    ("quota_peak_non_paged_pool_usage", ctypes.c_size_t),
                    ("quota_non_paged_pool_usage", ctypes.c_size_t),
                    ("pagefile_usage", ctypes.c_size_t),
                    ("peak_pagefile_usage", ctypes.c_size_t),
                    ("private_usage", ctypes.c_size_t),
                ]

            counters = ProcessMemoryCountersEx()
            counters.cb = ctypes.sizeof(counters)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            process = kernel32.GetCurrentProcess()
            read_memory = psapi.GetProcessMemoryInfo
            read_memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCountersEx), wintypes.DWORD)
            read_memory.restype = wintypes.BOOL
            if not read_memory(process, ctypes.byref(counters), counters.cb):
                raise ctypes.WinError(ctypes.get_last_error())
            return {
                "rss_bytes": int(counters.working_set_size),
                "private_bytes": int(counters.private_usage),
                "uss_bytes": None,
            }
        except (AttributeError, OSError, TypeError, ValueError):
            return {"rss_bytes": None, "private_bytes": None, "uss_bytes": None}

    if platform.system() == "Linux":
        rss_bytes = None
        try:
            for row in Path("/proc/self/status").read_text(encoding="ascii").splitlines():
                if row.startswith("VmRSS:"):
                    rss_bytes = int(row.split()[1]) * 1024
                    break
        except (OSError, UnicodeError, ValueError, IndexError):
            pass
        private_bytes = 0
        private_found = False
        try:
            for row in Path("/proc/self/smaps_rollup").read_text(encoding="ascii").splitlines():
                if row.startswith(("Private_Clean:", "Private_Dirty:", "Private_Hugetlb:")):
                    private_bytes += int(row.split()[1]) * 1024
                    private_found = True
        except (OSError, UnicodeError, ValueError, IndexError):
            private_found = False
        return {
            "rss_bytes": rss_bytes,
            "private_bytes": private_bytes if private_found else None,
            "uss_bytes": private_bytes if private_found else None,
        }

    return {"rss_bytes": None, "private_bytes": None, "uss_bytes": None}


def _resource_snapshot() -> dict[str, Any]:
    """记录当前进程与可见 Linux 限额，不把进程值冒充插件增量。"""
    return {
        "process_memory": _process_memory_info(),
        "linux_meminfo": _linux_memory_info() if platform.system() == "Linux" else None,
        "cgroup": _linux_cgroup_info(),
        "process_tree_captured": False,
    }


def _percentile(sorted_values: list[int], fraction: float) -> int | None:
    """使用 nearest-rank 规则计算样本分位数。"""
    if not sorted_values:
        return None
    rank = max(1, math.ceil(len(sorted_values) * fraction))
    return sorted_values[rank - 1]


def _latency_summary(values_ns: list[int]) -> dict[str, float | int | None]:
    """输出原始分位数和便于阅读的毫秒汇总。"""
    ordered = sorted(values_ns)
    if not ordered:
        return {"count": 0, "min_ms": None, "mean_ms": None, "p50_ms": None, "p95_ms": None, "p99_ms": None, "max_ms": None}
    return {
        "count": len(values_ns),
        "min_ms": min(values_ns) / 1_000_000,
        "mean_ms": sum(values_ns) / len(values_ns) / 1_000_000,
        "p50_ms": _percentile(ordered, 0.50) / 1_000_000,
        "p95_ms": _percentile(ordered, 0.95) / 1_000_000,
        "p99_ms": _percentile(ordered, 0.99) / 1_000_000,
        "max_ms": max(values_ns) / 1_000_000,
    }


def _event(index: int, stage: str) -> StubEvent:
    """生成不含真实身份的固定私聊 smoke 事件。"""
    return StubEvent(
        "早安",
        message_id=f"s05-{stage}-{index}",
        session_id="s05-private-session",
        user_id=f"s05-user-{stage}-{index}",
    )


async def _timed_dispatch(host: HostStub, index: int, stage: str) -> tuple[int, int]:
    event = _event(index, stage)
    started = time.perf_counter_ns()
    receipt = await host.dispatch(event)
    elapsed = time.perf_counter_ns() - started
    return elapsed, len(receipt.sent_texts)


async def _run(samples: int) -> dict[str, Any]:
    host = HostStub(_ROOT)
    runner_cpu_start = time.process_time()
    cold_started = time.perf_counter_ns()
    try:
        await host.load({"conversation_cooldown_s": 0})
        cold_start_ns = time.perf_counter_ns() - cold_started
        plugin_ready_elapsed_ms = (time.perf_counter() - _PROCESS_ENTRY) * 1000
        memory_before_warm = _resource_snapshot()

        warm_cpu_start = time.process_time()
        warm_started = time.perf_counter_ns()
        warm_latencies: list[int] = []
        warm_replies = 0
        for index in range(samples):
            elapsed, replies = await _timed_dispatch(host, index, "warm")
            warm_latencies.append(elapsed)
            warm_replies += replies
        warm_elapsed_ns = time.perf_counter_ns() - warm_started
        warm_cpu_seconds = time.process_time() - warm_cpu_start
        memory_after_warm = _resource_snapshot()

        burst_size = 32
        burst_started = time.perf_counter_ns()
        burst_results = await asyncio.gather(
            *(_timed_dispatch(host, index, "burst") for index in range(burst_size))
        )
        burst_elapsed_ns = time.perf_counter_ns() - burst_started
        burst_latencies = [item[0] for item in burst_results]
        burst_replies = sum(item[1] for item in burst_results)

        fault_started = time.perf_counter_ns()
        original_context_for = host.instance._context_for

        def injected_failure(_event: StubEvent) -> None:
            raise RuntimeError("S05 受控故障注入")

        host.instance._context_for = injected_failure
        fault_caught = False
        try:
            await host.dispatch(_event(0, "fault"))
        except RuntimeError:
            fault_caught = True
        finally:
            host.instance._context_for = original_context_for
        fault_stage_ns = time.perf_counter_ns() - fault_started
        recovery_started = time.perf_counter_ns()
        recovery = await host.dispatch(_event(0, "recovery"))
        recovery_ns = time.perf_counter_ns() - recovery_started

        reload_started = time.perf_counter_ns()
        await host.reload({"conversation_cooldown_s": 0})
        reload_ns = time.perf_counter_ns() - reload_started
        handlers_after_reload = host.event_handler_count
        reload_receipt = await host.dispatch(_event(0, "reload"))

        warm_stats = _latency_summary(warm_latencies)
        result: dict[str, Any] = {
            "schema_version": 1,
            "task": "S05",
            "mode": "lite",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "command": "python scripts/benchmark.py --mode lite --samples " + str(samples),
            "scope": "本机 Python 进程通过 tests.host_stub.HostStub.dispatch 调用插件 Lite 入口；不是 AstrBot 真实宿主。",
            "environment": {
                "platform": platform.platform(),
                "system": platform.system(),
                "release": platform.release(),
                "machine": platform.machine(),
                "processor": platform.processor() or None,
                "python": sys.version,
                "executable": sys.executable,
                "logical_cpu_count": os.cpu_count(),
            },
            "startup": {
                "python_entry_to_plugin_ready_ms": plugin_ready_elapsed_ms,
                "host_stub_plugin_cold_load_ms": cold_start_ns / 1_000_000,
            },
            "warm_short_messages": {
                "input_label": "固定正例：早安；每条使用独立合成用户与消息 ID。",
                "samples": samples,
                "reply_count": warm_replies,
                "wall_ms": warm_elapsed_ns / 1_000_000,
                "events_per_second": samples / (warm_elapsed_ns / 1_000_000_000),
                "process_cpu_seconds": warm_cpu_seconds,
                "process_cpu_over_wall": warm_cpu_seconds / (warm_elapsed_ns / 1_000_000_000),
                "latency": warm_stats,
                "latencies_ns": warm_latencies,
                "local_p95_under_5ms": bool(warm_stats["p95_ms"] is not None and warm_stats["p95_ms"] <= 5.0),
            },
            "burst_stub_dispatch": {
                "events": burst_size,
                "replies": burst_replies,
                "wall_ms": burst_elapsed_ns / 1_000_000,
                "events_per_second": burst_size / (burst_elapsed_ns / 1_000_000_000),
                "latency": _latency_summary(burst_latencies),
                "concurrency_note": "asyncio gather + 本地宿主替身；不代表 AstrBot 平台调度或真实并发。",
            },
            "fault_and_recovery": {
                "fault_injected": True,
                "exception_caught": fault_caught,
                "fault_stage_ms": fault_stage_ns / 1_000_000,
                "recovery_reply_count": len(recovery.sent_texts),
                "recovery_ms": recovery_ns / 1_000_000,
            },
            "hot_reload": {
                "reload_ms": reload_ns / 1_000_000,
                "active_event_handlers_after_reload": handlers_after_reload,
                "reply_after_reload": len(reload_receipt.sent_texts),
            },
            "shutdown": {
                "measured": False,
                "reason": "尚未执行；由外层 finally 清理宿主替身。",
            },
            "resource_snapshots": {
                "after_plugin_cold_load_before_warm": memory_before_warm,
                "after_warm_samples": memory_after_warm,
                "before_shutdown": None,
            },
            "external_measurements": {
                "target_2h2g_verified": False,
                "astrbot_napcat_plugin_coload": "未测；本次仅运行宿主替身。",
                "real_vps": "未测；未连接真实 VPS。",
                "real_qq_delivery": "未测；没有发送 QQ 消息。",
                "network_or_image_time": "未测；工作负载不访问网络或图片服务。",
                "process_tree": "未测；本脚本只读取当前 Python 进程。",
            },
        }

        before_shutdown = _resource_snapshot()
        shutdown_started = time.perf_counter_ns()
        await host.unload()
        shutdown_ns = time.perf_counter_ns() - shutdown_started
        result["shutdown"] = {
            "measured": True,
            "host_stub_unload_ms": shutdown_ns / 1_000_000,
            "instance_released": host.instance is None,
        }
        result["resource_snapshots"]["before_shutdown"] = before_shutdown
        result["resource_snapshots"]["after_shutdown"] = _resource_snapshot()
        result["process"] = {
            "cpu_seconds_total": time.process_time() - runner_cpu_start,
            "memory_after_unload": _process_memory_info(),
            "process_tree_captured": False,
        }

        if warm_replies != samples:
            raise RuntimeError(f"暖态回复数量异常：{warm_replies}/{samples}")
        if burst_replies != burst_size or not fault_caught:
            raise RuntimeError("突发回复或受控故障恢复不符合预期")
        if len(recovery.sent_texts) != 1 or len(reload_receipt.sent_texts) != 1 or handlers_after_reload != 1:
            raise RuntimeError("重载后的唯一 handler 或恢复回复断言失败")
        if host.llm_calls != 0 or host.business_calls != 0:
            raise RuntimeError("Lite smoke 出现 LLM 或业务插件调用")

        cgroup = result["resource_snapshots"]["before_shutdown"]["cgroup"]
        result["external_measurements"]["target_2h2g_verified"] = bool(cgroup["target_2h2g_verified"])
        result["safety_counts"] = {
            "llm_calls": host.llm_calls,
            "business_calls": host.business_calls,
        }
        return result
    finally:
        if host.instance is not None:
            await host.unload()


def main() -> int:
    parser = argparse.ArgumentParser(description="记录 Arcana Router Lite 本机 smoke 与资源测量边界。")
    parser.add_argument("--mode", choices=("lite",), default="lite", help="当前只提供 Lite；语义运行时尚未完成。")
    parser.add_argument("--samples", type=int, default=1000, help="暖态消息数，范围 1000 到 100000。")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/evidence/bench/s05-local-smoke.json"),
        help="原始 JSON 输出路径。",
    )
    args = parser.parse_args()
    if not 1000 <= args.samples <= _MAX_SAMPLES:
        parser.error("--samples 必须在 1000 到 100000 之间")

    result = asyncio.run(_run(args.samples))
    output_path = args.output if args.output.is_absolute() else _ROOT / args.output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"原始结果：{output_path}")
    print(f"平台：{result['environment']['platform']}")
    print(f"样本：{result['warm_short_messages']['samples']}")
    print(f"Lite 替身 dispatch P95：{result['warm_short_messages']['latency']['p95_ms']:.3f} ms")
    print(f"本机 P95 ≤ 5 ms：{result['warm_short_messages']['local_p95_under_5ms']}")
    print(f"Linux cgroup 2H2G：{result['external_measurements']['target_2h2g_verified']}")
    print("真实 AstrBot/NapCat 共载：未测；真实 VPS：未测")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
