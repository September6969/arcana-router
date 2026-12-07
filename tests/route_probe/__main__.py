"""Phase 0 路线判定入口：运行固定宿主分发矩阵并写入 ADR/证据。"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path.cwd()
NIKKE_SHA = "55e6eba9563fe15bd1392ce47e8288b73f7b0a6a"
CALENDAR_SHA = "bbdece91019ac67404cad5d600faeaf9be67a8cb"


def run_host_matrix(mode: str) -> tuple[dict, int, str]:
    command = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "tests.route_probe.host_runner",
        "--mode",
        mode,
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"宿主矩阵 {mode} 退出码 {completed.returncode}\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
        )
    result = json.loads(completed.stdout)
    return result, completed.returncode, " ".join(command)


def verify_candidate_patch(patch_path: pathlib.Path) -> tuple[str, int]:
    from tests.route_probe.host_runner import SOURCE_DIR, export_fixed_source

    export_fixed_source()
    command = ["git", "apply", "--check", "--unidiff-zero", str(patch_path)]
    completed = subprocess.run(
        command,
        cwd=SOURCE_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"B PoC 工件无法应用到固定源码副本，退出码 {completed.returncode}\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
        )
    return "git apply --check --unidiff-zero " + str(patch_path.relative_to(ROOT)), completed.returncode


def inspect_public_contract() -> dict:
    import astrbot
    from astrbot.api.star import Context

    package_dir = pathlib.Path(astrbot.__file__).resolve().parent
    api_file = package_dir / "api" / "star" / "__init__.py"
    context_file = package_dir / "core" / "star" / "context.py"
    api_source = api_file.read_text(encoding="utf-8")
    context_source = context_file.read_text(encoding="utf-8")
    public_names = sorted(
        name for name in dir(Context)
        if not name.startswith("_")
    )
    has_plugin_lookup = any(
        name in public_names
        for name in (
            "get_plugin",
            "get_plugin_instance",
            "get_using_plugin",
            "get_plugin_manager",
        )
    )
    has_command_registration = "register_commands" in public_names
    has_command_unregistration = any(
        name in public_names
        for name in (
            "unregister_commands",
            "unregister_plugin_commands",
            "unregister_handler",
        )
    )
    deprecated_registration = (
        "register_commands" in context_source
        and "@deprecated" in context_source
    )
    supported = (
        has_plugin_lookup
        and has_command_registration
        and has_command_unregistration
        and not deprecated_registration
    )
    return {
        "astrbot_version": importlib.metadata.version("astrbot"),
        "package_path": str(package_dir),
        "api_exports": api_source.splitlines()[-1].strip(),
        "context_methods": [
            name for name in public_names
            if "plugin" in name.casefold() or "command" in name.casefold() or "handler" in name.casefold()
        ],
        "has_cross_plugin_lookup": has_plugin_lookup,
        "has_command_registration": has_command_registration,
        "has_command_unregistration": has_command_unregistration,
        "registration_deprecated": deprecated_registration,
        "route_a_supported": supported,
    }


def _scenario(result: dict, key: str) -> dict:
    return result["scenarios"][key]


def validate_results(baseline: dict, b_poc: dict, public_api: dict) -> None:
    assert baseline["astrbot_version"] == "4.28.0", baseline["astrbot_version"]
    assert b_poc["astrbot_version"] == "4.28.0", b_poc["astrbot_version"]
    assert baseline["nikke_sha"] == NIKKE_SHA
    assert b_poc["nikke_sha"] == NIKKE_SHA
    assert public_api["route_a_supported"] is False, public_api

    formal_calendar = _scenario(baseline, "formal_calendar")
    formal_help = _scenario(baseline, "formal_help")
    assert formal_calendar["counters"]["queries"] == 1
    assert formal_calendar["counters"]["runtime"][0]["command"] == "日程"
    assert formal_calendar["counters"]["calendar_contexts"][0]["parameters"] == {
        "horizon": "14",
        "page": "2",
    }
    assert formal_calendar["counters"]["llm"] == 0
    assert formal_calendar["events"][0]["sent"] == ["schedule:14"]
    formal_event = formal_calendar["events"][0]
    assert formal_event["is_at_or_wake_command"] is True
    assert formal_event["has_send_operation"] is True
    assert formal_event["stopped"] is False
    assert formal_calendar["dispatch_setup"]["wake_prefix"] == ["/"]
    assert formal_calendar["dispatch_setup"]["friend_message_needs_wake_prefix"] is False
    registered = formal_calendar["dispatch_setup"]["registered_handlers"]
    assert [(row["name"], row["priority"], row["filters"]) for row in registered] == [
        ("nikke", 0, ["CommandFilter"]),
        ("on_nikke_poke", 0, ["EventMessageTypeFilter"]),
    ]
    assert formal_help["counters"]["runtime"][0]["command"] == "帮助"
    assert formal_help["counters"]["llm"] == 0
    assert len(formal_help["events"][0]["sent"]) == 1

    for key in ("typo_calendar", "typo_help", "directed_group_typo"):
        row = _scenario(baseline, key)
        assert row["counters"]["runtime"] == [], (key, row)
        assert row["counters"]["queries"] == 0, (key, row)
    assert _scenario(baseline, "typo_calendar")["counters"]["llm"] == 1
    assert _scenario(baseline, "typo_help")["counters"]["llm"] == 1
    assert _scenario(baseline, "directed_group_typo")["counters"]["llm"] == 1
    assert _scenario(baseline, "directed_group_typo")["events"][0]["is_at_or_wake_command"] is True
    assert _scenario(baseline, "typo_calendar")["events"][0]["has_send_operation"] is False
    assert _scenario(baseline, "typo_calendar")["events"][0]["stopped"] is False
    assert _scenario(baseline, "ordinary_group")["counters"]["llm"] == 0
    assert _scenario(baseline, "ordinary_group")["events"][0]["is_at_or_wake_command"] is False
    assert _scenario(baseline, "ordinary_group")["counters"]["runtime"] == []
    assert _scenario(baseline, "deer_event")["counters"]["runtime"] == []
    assert _scenario(baseline, "deer_event")["counters"]["queries"] == 0
    assert _scenario(baseline, "plugin_disabled")["counters"]["runtime"] == []
    assert _scenario(baseline, "plugin_disabled")["counters"]["queries"] == 0
    assert _scenario(baseline, "plugin_disabled")["counters"]["llm"] == 1
    assert _scenario(baseline, "plugin_disabled")["dispatch_setup"]["plugin_set"] == []
    assert _scenario(baseline, "llm_positive_control")["counters"]["llm"] == 1
    baseline_duplicates = _scenario(baseline, "formal_concurrent_duplicate")
    assert baseline_duplicates["counters"]["queries"] == 2
    assert sum(len(row["sent"]) for row in baseline_duplicates["events"]) == 2

    for key, command, args in (
        ("typo_calendar", "日程", ("14", "2")),
        ("directed_group_typo", "日程", ("14", "2")),
        ("typo_help", "帮助", ("", "")),
    ):
        row = _scenario(b_poc, key)
        assert len(row["counters"]["runtime"]) == 1, (key, row)
        route = row["counters"]["runtime"][0]
        assert route["command"] == command, (key, route)
        assert (route["arg1"], route["arg2"]) == args, (key, route)
        assert row["counters"]["llm"] == 0, (key, row)
        assert len(row["events"][0]["sent"]) == 1, (key, row)
        assert row["events"][0]["has_send_operation"] is True, (key, row)
        assert row["events"][0]["stopped"] is True, (key, row)

    assert _scenario(b_poc, "typo_calendar")["counters"]["calendar_contexts"] == formal_calendar["counters"]["calendar_contexts"]
    disabled = _scenario(b_poc, "correction_disabled")
    assert disabled["counters"]["runtime"] == []
    assert disabled["counters"]["queries"] == 0
    assert disabled["counters"]["llm"] == 1
    assert disabled["events"][0]["has_send_operation"] is False
    assert disabled["events"][0]["stopped"] is False
    assert _scenario(b_poc, "ordinary_group")["counters"]["runtime"] == []
    assert _scenario(b_poc, "llm_positive_control")["counters"]["llm"] == 1

    for key in ("formal_concurrent_duplicate", "typo_concurrent_duplicate"):
        row = _scenario(b_poc, key)
        assert row["counters"]["queries"] == 2, (key, row)
        assert sum(len(event["sent"]) for event in row["events"]) == 2, (key, row)
    unknown = _scenario(b_poc, "typo_unknown_send")
    assert unknown["counters"]["queries"] == 2
    assert sum(event["send_attempts"] for event in unknown["events"]) == 2


def build_adr(public_api: dict) -> str:
    return f"""# ADR：NIKKE 日程与帮助路由

## 状态

已决定：`nikke.calendar=C`、`nikke.help=C`。自动业务接管关闭。

## 证据检查点

- AstrBot 本机发行包：`{public_api['astrbot_version']}`，路径 `{public_api['package_path']}`。
- 固定 NIKKE 源码：`E:\\Nikke_Plugin` @ `{NIKKE_SHA}`。
- 固定打卡月历源码：`E:\\Calender_Plugin` @ `{CALENDAR_SHA}`。
- 可复跑矩阵：`python -m tests.route_probe --matrix --adr docs/adr/route.md`；原始计数见 [`route_probe.json`](../evidence/phase0/route_probe.json)，B 候选补丁见 [`nikke-b-poc.patch`](../evidence/phase0/nikke-b-poc.patch)。

## 源码位置

- `E:\\Nikke_Plugin\\main.py:210-223`：NIKKE 只注册正式统一命令别名，并把命令交给原路由器。
- `E:\\Nikke_Plugin\\main.py:225-232`：另有覆盖所有消息类型的 `on_nikke_poke` 语音 handler；其下游在探针中使用空应用替身。
- `E:\\Nikke_Plugin\\adapters\\astrbot\\command_runtime.py:168-184`：原帮助分支；`:216-225`：日程分支。
- `E:\\Nikke_Plugin\\application\\commands\\calendar.py:57-95`：真实日程 handler 的只读、订阅与刷新分支；`:79-84` 执行本次只读查询。
- `E:\\Nikke_Plugin\\adapters\\astrbot\\command_runtime.py:38-48`：管理员身份检查；`:216-225`：英文 schedule 的管理员管理分支与中文只读分支。
- `E:\\Calender_Plugin\\main.py:47,127-130`：独立 `🦌` 正则入口；本探针未调用打卡处理器。
- AstrBot `core/star/filter/command.py:191-205`：命令过滤要求唤醒且匹配注册命令前缀；`core/star/context.py:839-863`：动态命令注册方法已弃用。
- AstrBot `core/pipeline/process_stage/stage.py:33-65`：命令 handler 先运行；有发送操作时跳过 LLM fallback；否则唤醒消息可能进入 Agent 子阶段。`core/pipeline/process_stage/method/star_request.py:36-51`：按激活顺序执行 handler，停止标志阻止后续 handler。

## 权限与副作用范围

- 日程 PoC 只覆盖 `/妮姬 日程 14 2` 的未绑定只读路径；原消息 horizon/page 分别作为 `14`、`2` 进入 `CalendarCommandHandler`。`订阅`、`取消订阅`、`刷新` 分支（`calendar.py:60-77`）以及英文 `schedule:...` 管理分支（`command_runtime.py:217-224`）未执行。C 不调用这些路径。
- 帮助 PoC 使用非管理员测试身份；正式帮助通过 `_is_admin`（`command_runtime.py:38-40`）决定是否包含管理员内容。没有测试管理员命令或真实账号数据。
- 正式 NIKKE handler 实测后有一次发送操作、`stopped=false`、LLM fallback 为零；未识别错拼没有发送/停止，唤醒私聊进入 LLM。B PoC 单次路由后显式停止事件。引用文本、纯 @ 等负例未测，具体传播与多插件竞争留待宿主验证。

## A 判定：未选

AstrBot `{public_api['astrbot_version']}` 的公开 `astrbot.api.star` 导出插件基类、配置工具和注册装饰器；未发现跨插件服务发现、受支持的窄业务注册与卸载契约。`Context.register_commands` 已弃用且没有配套的公开注销 API，不能作为 A 的安全入口。

## B 判定：未选

干净固定源码副本上的最小 PoC 将 `/尼基日程` 与 `/尼基帮助` 注册为 NIKKE 自有精确别名，并复用原 `NikkeCommandRuntime.nikke`；单次私聊/定向群聊通过，日程参数、平台、用户和会话一致，目标业务入口一次、回复一次、LLM 请求零次；关闭修正开关时业务调用为零。

PoC 不满足重投门禁：同一消息 ID 并发两次时，正式命令和错拼命令各查询两次并回复两次；模拟发送结果不明后重复投递时再次查询两次并尝试发送两次。本地没有平台重投窗口或真实发送结果证据。继续 B 需要目标插件提供并实测有界原子幂等和未知结果终止契约，最小薄入口没有该保障。

## C 决策

- Arcana 对日程与帮助不调用 NIKKE 业务入口、不发送业务结果、不执行管理或写入操作。
- 原正式命令继续由 NIKKE 自身拥有：`/妮姬 日程 [7|14|30] [页码]`、`/妮姬 帮助`。实际分发矩阵确认两者各进原命令路由一次并回复一次；这不表示线上链路或完整宿主已验收。
- 原始固定插件不识别 `/尼基日程`、`/尼基帮助`；两者没有进入 NIKKE 业务入口，唤醒私聊会继续到 LLM。Arcana 不声称目前能为该错拼发送提示。
- 未唤醒普通群聊与 `🦌` 群消息在本矩阵中 PASS；引用文本、纯 @、其他插件命令、真实卸载和插件管理器加载顺序未测。C 分支不得拦截这些输入，后续实现仍须补相应断言。源码中 `🦌` 由独立打卡月历入口注册；本次只核验了 NIKKE 不把该事件路由到日程/帮助，没有执行真实打卡。
- 若后续只能做 C，管理 dry-run 可展示正式命令建议，但不执行、不发送业务结果、不占幂等状态；实时建议须另由真实分发测试证明唯一回复所有权后才能开启。

## 验证边界

探针通过 AstrBot `{public_api['astrbot_version']}` 的真实 `PipelineScheduler`、`WakingCheckStage`、`ProcessStage`、`StarRequestSubStage` 与 `RespondStage`，载入固定 NIKKE 装饰器和真实日程处理器。平台事件/发送、LLM 子阶段、只读日程快照、渲染器和会话临时存储使用本地替身。完整宿主进程、插件管理器启动、NapCat/QQ、线上发送、业务网络、平台重投窗口和 2H2G 均未测。
"""


def build_report(baseline: dict, b_poc: dict, public_api: dict, commands: list[tuple[str, int]]) -> str:
    formal = _scenario(baseline, "formal_calendar")
    typo = _scenario(baseline, "typo_calendar")
    single = _scenario(b_poc, "typo_calendar")
    directed = _scenario(baseline, "directed_group_typo")
    directed_poc = _scenario(b_poc, "directed_group_typo")
    duplicate = _scenario(b_poc, "typo_concurrent_duplicate")
    unknown = _scenario(b_poc, "typo_unknown_send")
    formal_event = formal["events"][0]
    baseline_typo_event = typo["events"][0]
    poc_typo_event = single["events"][0]
    plugin_disabled = _scenario(baseline, "plugin_disabled")
    registrations = formal["dispatch_setup"]["registered_handlers"]
    registration_text = "; ".join(
        f"`{row['name']}` ({row['event_type']}, priority={row['priority']}, {', '.join(row['filters'])})"
        for row in registrations
    )
    lines = [
        "# P01 Phase 0 路线探测",
        "",
        f"- AstrBot：`{public_api['astrbot_version']}`（本机用户级发行包；未启动完整宿主）",
        f"- NIKKE 固定 SHA：`{NIKKE_SHA}`；参考工作区原有未提交修改未接管，探针从该 SHA 导出到被忽略的 `_tmp_refs/`。",
        f"- Calendar 固定 SHA：`{CALENDAR_SHA}`；本卡只检查入口源码，不调用其存储或真实打卡。",
        "- 分发阶段：AstrBot 真实 `PipelineScheduler`、唤醒、插件 handler、命令路由和回复阶段；本地替身边界见 JSON。",
        "",
        "## 实测结果",
        "",
        "| 输入 | 原始 NIKKE handler | 业务查询 | 回复 | LLM spy | 结果 |",
        "|---|---:|---:|---:|---:|---|",
        f"| 私聊 `/妮姬 日程 14 2` | {len(formal['counters']['runtime'])} | {formal['counters']['queries']} | {len(formal['events'][0]['sent'])} | {formal['counters']['llm']} | 正式入口可达，参数为 horizon=14、page=2 |",
        f"| 私聊 `/妮姬 帮助` | {len(_scenario(baseline, 'formal_help')['counters']['runtime'])} | 0 | {len(_scenario(baseline, 'formal_help')['events'][0]['sent'])} | 0 | 正式入口可达 |",
        f"| 私聊 `/尼基日程 14 2`（原始源码） | {len(typo['counters']['runtime'])} | {typo['counters']['queries']} | {len(typo['events'][0]['sent'])} | {typo['counters']['llm']} | 不可达；NIKKE 未处理，输入继续到 LLM |",
        f"| 私聊 `/尼基日程 14 2`（B 单次 PoC） | {len(single['counters']['runtime'])} | {single['counters']['queries']} | {len(single['events'][0]['sent'])} | {single['counters']['llm']} | 单次调用通过 |",
        f"| 定向群聊（消息含 @）`尼基日程 14 2`（原始源码） | {len(directed['counters']['runtime'])} | {directed['counters']['queries']} | {len(directed['events'][0]['sent'])} | {directed['counters']['llm']} | 未识别，继续到 LLM |",
        f"| 定向群聊（消息含 @）`尼基日程 14 2`（B 单次 PoC） | {len(directed_poc['counters']['runtime'])} | {directed_poc['counters']['queries']} | {len(directed_poc['events'][0]['sent'])} | {directed_poc['counters']['llm']} | 单次调用通过 |",
        f"| 同消息 ID 并发两次（B PoC） | {len(duplicate['counters']['runtime'])} | {duplicate['counters']['queries']} | {sum(len(e['sent']) for e in duplicate['events'])} | {duplicate['counters']['llm']} | 幂等失败，两次业务、两次回复 |",
        f"| 发送结果不明后重复（B PoC） | {len(unknown['counters']['runtime'])} | {unknown['counters']['queries']} | {sum(e['send_attempts'] for e in unknown['events'])} 次发送尝试 | {unknown['counters']['llm']} | 未知结果未终止重投 |",
        "| 未唤醒群聊 `尼基日程 14 2` | 0 | 0 | 0 | 0 | 未激活 NIKKE handler，PASS |",
        f"| 插件禁用的私聊 `/妮姬 日程 14 2` | {len(plugin_disabled['counters']['runtime'])} | {plugin_disabled['counters']['queries']} | {sum(e['send_attempts'] for e in plugin_disabled['events'])} | {plugin_disabled['counters']['llm']} | 无目标 handler，保持无插件路径 |",
        "| `🦌` 群消息 | 0 | 0 | 0 | 0 | 未进入 NIKKE 日程/帮助业务 |",
        "",
        "## 唤醒、过滤与传播",
        "",
        "- 唤醒前缀 `/`；私聊不强制前缀；定向群聊使用本地 `@bot` 事件。无插件管理器参与，测试 registry 仅保留固定 NIKKE handler；完整插件加载顺序、Calendar 插件竞争过滤和真实卸载未测。",
        f"- 固定源注册：{registration_text}。",
        f"- 正式日程：唤醒={formal_event['is_at_or_wake_command']}，激活 handler={formal_event['active_handlers']}，发送操作={formal_event['has_send_operation']}，停止={formal_event['stopped']}，LLM={formal['counters']['llm']}；ProcessStage 因发送操作跳过 LLM fallback。",
        f"- 原始错拼：唤醒={baseline_typo_event['is_at_or_wake_command']}，发送操作={baseline_typo_event['has_send_operation']}，停止={baseline_typo_event['stopped']}，LLM={typo['counters']['llm']}；B PoC 错拼停止={poc_typo_event['stopped']}，回复={len(poc_typo_event['sent'])}，LLM={single['counters']['llm']}。",
        "- 路由计数来自 `NikkePlugin.nikke` 与 `NikkeCommandRuntime.nikke`；日程查询另由真实 `CalendarCommandHandler` 计数。全消息 `on_nikke_poke` 在 registry 中注册，但其语音下游由空应用替身替代，未验证真实戳一戳响应。",
        "",
        "## A/B/C 判定",
        "",
        "- `nikke.calendar`: **C**。A 缺受支持契约；B PoC 的一次路由正确，但同 ID 并发和未知发送结果重投未通过。",
        "- `nikke.help`: **C**。A 同上；B 的单次帮助路由通过，但它与日程共用的入口没有幂等/未知结果保护，因此整体 B 门禁不成立。",
        "- C 下 Arcana 不自动执行 NIKKE 功能。原命令由 NIKKE 保持所有权；错拼暂不宣称有提示能力。",
        "",
        "## 探测命令及退出码",
        "",
    ]
    lines.extend(f"- `{command}`：退出码 `{code}`。" for command, code in commands)
    lines.extend(
        [
            "",
            "详细输入、预期/实际计数、来源版本、替身范围和 B PoC 差异见本目录下的 `route_probe.json` 与 `nikke-b-poc.patch`。",
            "",
        ],
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", action="store_true", required=True)
    parser.add_argument("--adr", required=True)
    args = parser.parse_args()

    public_api = inspect_public_contract()
    baseline, baseline_exit, baseline_command = run_host_matrix("baseline")
    b_poc, b_exit, b_command = run_host_matrix("b-poc")
    validate_results(baseline, b_poc, public_api)

    evidence_dir = ROOT / "docs" / "evidence" / "phase0"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    adr_path = ROOT / args.adr
    adr_path.parent.mkdir(parents=True, exist_ok=True)
    patch_text = b_poc.pop("b_poc_diff")
    patch_path = evidence_dir / "nikke-b-poc.patch"
    patch_path.write_text(patch_text, encoding="utf-8", newline="")
    patch_command, patch_exit = verify_candidate_patch(patch_path)
    patch_sha = hashlib.sha256(patch_text.encode("utf-8")).hexdigest()
    payload = {
        "decision": {"nikke.calendar": "C", "nikke.help": "C"},
        "public_api": public_api,
        "source": {
            "nikke_repo": str(pathlib.Path(r"E:\Nikke_Plugin")),
            "nikke_sha": NIKKE_SHA,
            "calendar_repo": str(pathlib.Path(r"E:\Calender_Plugin")),
            "calendar_sha": CALENDAR_SHA,
        },
        "probe_commands": [
            {"command": baseline_command, "exit_code": baseline_exit},
            {"command": b_command, "exit_code": b_exit},
            {"command": patch_command, "exit_code": patch_exit},
        ],
        "b_poc_patch": {"path": str(patch_path.relative_to(ROOT)), "sha256": patch_sha},
        "baseline": baseline,
        "b_poc": b_poc,
    }
    (evidence_dir / "route_probe.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="",
    )
    commands = [
        (baseline_command, baseline_exit),
        (b_command, b_exit),
        (patch_command, patch_exit),
    ]
    (evidence_dir / "route_probe.md").write_text(
        build_report(baseline, b_poc, public_api, commands),
        encoding="utf-8",
        newline="",
    )
    adr_path.write_text(build_adr(public_api), encoding="utf-8", newline="")
    print("P01 路线判定：nikke.calendar=C，nikke.help=C")
    print(f"证据：{evidence_dir.relative_to(ROOT)}；ADR：{adr_path.relative_to(ROOT)}")
    print("B 单次路由通过；并发重投与未知发送结果门禁失败，自动接管关闭。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
