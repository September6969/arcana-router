"""验证 Lite 基准报告在不同平台和 cgroup 控制器下的输出契约。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import benchmark


_EMPTY_REPORT = {
    "available": False,
    "source": None,
    "memory_controller_available": False,
    "cpu_controller_available": False,
    "memory_limit_bytes": None,
    "memory_current_bytes": None,
    "memory_peak_bytes": None,
    "cpu_limit_cores": None,
    "target_2h2g_verified": False,
    "reason": None,
}


class CgroupReportTests(unittest.TestCase):
    def assert_report(self, files, expected, *, system="Linux"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, value in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value, encoding="ascii")
            with patch.object(benchmark.platform, "system", return_value=system), patch.object(
                benchmark, "_linux_cgroup_directory", side_effect=lambda controller: root / controller
            ) as directory:
                report = benchmark._linux_cgroup_info()
                if system != "Linux":
                    directory.assert_not_called()
        # 对照实际写出的 JSON；保留键序，也区分 0.0、0、false 和 null。
        self.assertEqual(json.dumps(report, ensure_ascii=False), json.dumps(_EMPTY_REPORT | expected, ensure_ascii=False))

    def test_unavailable_reasons(self):
        self.assert_report({}, {"reason": "非 Linux 平台；没有读取 Linux cgroup。"}, system="Windows")
        self.assert_report({}, {"reason": "Linux cgroup v1/v2 文件未发现。"})

    def test_v1_and_v2_finite_limits(self):
        expected = {
            "available": True, "memory_controller_available": True, "cpu_controller_available": True,
            "memory_limit_bytes": 2147483648, "memory_current_bytes": 123, "memory_peak_bytes": 456,
            "cpu_limit_cores": 2.0, "target_2h2g_verified": True,
        }
        self.assert_report({
            "unified/memory.max": "2147483648", "unified/memory.current": "123",
            "unified/memory.peak": "456", "unified/cpu.max": "200000 100000",
        }, {"source": "cgroup_v2", **expected})
        self.assert_report({
            "memory/memory.limit_in_bytes": "2147483648", "memory/memory.usage_in_bytes": "123",
            "memory/memory.max_usage_in_bytes": "456", "cpu/cpu.cfs_quota_us": "200000",
            "cpu/cpu.cfs_period_us": "100000",
        }, {"source": "cgroup_v1", **expected})

    def test_controller_presence_is_not_a_finite_limit(self):
        self.assert_report({"unified/memory.max": "max"}, {
            "source": "cgroup_v2", "available": True, "memory_controller_available": True,
        })
        self.assert_report({"unified/cpu.max": "max 100000"}, {
            "source": "cgroup_v2", "available": True, "cpu_controller_available": True,
        })
        self.assert_report({"unified/cpu.max": "bad 100000"}, {
            "source": "cgroup_v2", "available": True, "cpu_controller_available": True,
        })
        self.assert_report({"cpu/cpu.cfs_quota_us": "200000"}, {"source": "cgroup_v1"})

    def test_v1_unbounded_memory_and_zero_quota(self):
        self.assert_report({
            "memory/memory.limit_in_bytes": str(1 << 60),
            "cpu/cpu.cfs_quota_us": "0", "cpu/cpu.cfs_period_us": "100000",
        }, {
            "source": "cgroup_v1", "available": True, "memory_controller_available": True,
            "cpu_controller_available": True, "cpu_limit_cores": 0.0,
        })
