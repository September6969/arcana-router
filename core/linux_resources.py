"""读取 Linux 内存和当前进程的 cgroup 挂载信息。"""

from __future__ import annotations

import re
from pathlib import Path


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


def _linux_cgroup_mount(controller: str) -> tuple[Path, Path]:
    """根据当前进程成员路径和 mountinfo 定位实际 cgroup 目录。"""
    fallback = Path("/sys/fs/cgroup")
    if controller in {"memory", "cpu"}:
        fallback /= controller
    try:
        memberships = Path("/proc/self/cgroup").read_text(encoding="ascii").splitlines()
        mount_rows = Path("/proc/self/mountinfo").read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError):
        return fallback, fallback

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
        return fallback, fallback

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
        return mount_point / relative, mount_point

    return fallback, fallback


def _linux_cgroup_directory(controller: str) -> Path:
    return _linux_cgroup_mount(controller)[0]


def effective_available_mib() -> float | None:
    """以主机 MemAvailable 和可见的各级 cgroup 额度的最小值作为预算。"""
    available = _linux_memory_info()["available_bytes"]
    if available is None:
        return None
    for controller, limit_name, usage_name in (
        ("unified", "memory.max", "memory.current"),
        ("memory", "memory.limit_in_bytes", "memory.usage_in_bytes"),
    ):
        leaf, mount = _linux_cgroup_mount(controller)
        if not (leaf / limit_name).is_file():
            continue
        for group in (leaf, *leaf.parents):
            if not group.is_relative_to(mount):
                break
            try:
                raw = (group / limit_name).read_text(encoding="ascii").strip()
                if raw == "max":
                    continue
                limit = int(raw)
                if limit >= (1 << 60):
                    continue
                usage = int((group / usage_name).read_text(encoding="ascii"))
                if limit < 0 or usage < 0:
                    return None
            except FileNotFoundError:
                # cgroup v2 的根节点本身没有 memory.max 文件。
                if group == mount and group != leaf and controller == "unified":
                    continue
                return None
            except (OSError, ValueError):
                return None
            available = min(available, max(0, limit - usage))
        return available / (1024 * 1024)
    return None
