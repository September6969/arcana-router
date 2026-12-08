"""AstrBot 入口，提供 Lite 对话和显式配置的只读灰度路由。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from astrbot.api import star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.core.star.filter.command import GreedyStr

from .adapters.readonly import ReadonlyRouter, match_readonly
from .core.diagnostics import AggregateDiagnostics
from .core.linux_resources import effective_available_mib
from .dialogue.schema import load_persona
from .dialogue.selector import DialogueContext, preview_intent, select_dialogue
from .dialogue.state import DialogueStateStore


_PERSONA_PATH = Path(__file__).resolve().parent / "data" / "personas" / "arcana" / "seed.json"
_STATE_CAPACITY = 4096
_STATE_TTL_S = 86_400


class Main(star.Star):
    """AstrBot 插件实例；未确认的路由只 PASS，不发送消息。"""

    def __init__(self, context: star.Context, config: Mapping[str, object] | None = None) -> None:
        self.context = context
        settings = self._read_settings(config)
        self._enabled = settings["enabled"]
        self._dialogue_enabled = settings["dialogue_enabled"]
        self._dialogue_scope = settings["dialogue_scope"]
        self._diagnostics_enabled = settings["diagnostics_enabled"]
        self._conversation_cooldown_s = settings["conversation_cooldown_s"]
        self._timezone = settings["timezone"]
        self._persona = load_persona(_PERSONA_PATH)
        self._state = DialogueStateStore(capacity=_STATE_CAPACITY, ttl_s=_STATE_TTL_S)
        self._diagnostics = AggregateDiagnostics()
        self._readonly = ReadonlyRouter(
            context, self._diagnostics, settings["readonly_scope"], settings["readonly_retry_window_s"],
        )
        self._semantic = None
        if settings["semantic_mode"] == "auto":
            from astrbot.api import logger

            from .semantic.runtime import SemanticRuntime

            self._semantic = SemanticRuntime(
                Path(settings["semantic_model_dir"]), Path(settings["semantic_index_dir"]), self._persona,
                report=lambda message: logger.info(
                    "%s；当前 NIKKE 只读能力 %d 项", message, len(self._readonly.available_capabilities())
                ),
            )
        self._terminated = False

    @staticmethod
    def _read_settings(config: Mapping[str, object] | None) -> dict[str, object]:
        """严格读取宿主配置；类型错误时让插件加载失败，避免意外放宽路由。"""
        raw = dict(config or {})
        allowed = {
            "enabled",
            "dialogue_enabled",
            "dialogue_scope",
            "diagnostics_enabled",
            "conversation_cooldown_s",
            "timezone",
            "readonly_scope",
            "readonly_retry_window_s",
            "semantic_mode",
            "semantic_model_dir",
            "semantic_index_dir",
        }
        unknown = raw.keys() - allowed
        if unknown:
            raise ValueError("未知插件配置项")

        enabled = raw.get("enabled", True)
        dialogue_enabled = raw.get("dialogue_enabled", True)
        diagnostics_enabled = raw.get("diagnostics_enabled", True)
        cooldown = raw.get("conversation_cooldown_s", 5)
        timezone_name = raw.get("timezone", "UTC")
        scope_text = raw.get("readonly_scope", "")
        dialogue_scope_text = raw.get("dialogue_scope", "")
        window = raw.get("readonly_retry_window_s", 0)
        if type(window) is not int or not 0 <= window <= 3600:
            raise ValueError("只读灰度范围或重投窗口无效")
        scope = Main._parse_scope(scope_text)
        dialogue_scope = Main._parse_scope(dialogue_scope_text)
        semantic_mode = raw.get("semantic_mode", "lite")
        model_dir = raw.get("semantic_model_dir", "")
        index_dir = raw.get("semantic_index_dir", "")
        if semantic_mode not in ("lite", "auto") or not all(
            isinstance(path, str) for path in (model_dir, index_dir)
        ):
            raise ValueError("语义模式或离线工件路径无效")
        if semantic_mode == "auto" and (not model_dir.strip() or not index_dir.strip()):
            raise ValueError("语义模式需要设置离线模型和索引目录")
        if any(type(flag) is not bool for flag in (enabled, dialogue_enabled, diagnostics_enabled)):
            raise ValueError("enabled、dialogue_enabled 与 diagnostics_enabled 必须为布尔值")
        if type(cooldown) is not int or cooldown < 0 or cooldown > 3600:
            raise ValueError("conversation_cooldown_s 必须在 0 到 3600 之间")
        if not isinstance(timezone_name, str) or not timezone_name.strip():
            raise ValueError("timezone 必须是非空时区名称")
        try:
            local_timezone = ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("timezone 不是有效的 IANA 时区名称") from exc
        return {
            "enabled": enabled,
            "dialogue_enabled": dialogue_enabled,
            "dialogue_scope": dialogue_scope,
            "diagnostics_enabled": diagnostics_enabled,
            "conversation_cooldown_s": cooldown,
            "timezone": local_timezone,
            "readonly_scope": scope,
            "readonly_retry_window_s": window,
            "semantic_mode": semantic_mode,
            "semantic_model_dir": model_dir,
            "semantic_index_dir": index_dir,
        }

    @staticmethod
    def _parse_scope(text: object) -> tuple[str, ...]:
        if not isinstance(text, str):
            raise ValueError("灰度范围须为字符串")
        if text == "*":
            return ("*",)
        scope = tuple(text.split("|")) if text else ()
        if scope and (len(scope) != 4 or not all(scope[:3])):
            raise ValueError("灰度范围须为 * 或 平台|机器人|测试者|群")
        return scope

    async def initialize(self) -> None:
        """加载插件时启用路由。"""
        self._terminated = False
        if self._semantic is not None and self._enabled:
            self._semantic.warmup()

    async def terminate(self) -> None:
        """卸载时清空短期状态，避免重载后沿用旧会话冷却。"""
        self._terminated = True
        await self._readonly.close()
        if self._semantic is not None:
            await self._semantic.close()
        self._state = DialogueStateStore(capacity=_STATE_CAPACITY, ttl_s=_STATE_TTL_S)
        self._diagnostics = AggregateDiagnostics()

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_message(self, event: AstrMessageEvent):
        """把明确的简单互动交给纯本地选择器。"""
        if self._terminated:
            return
        if not self._enabled:
            self._diagnostics.record("policy", "FEATURE_DISABLED")
            return

        context = self._context_for(event)
        if context is None:
            self._diagnostics.record("route", "EVENT_NOT_ELIGIBLE")
            return
        if not context.targeted:
            self._diagnostics.record("route", "EVENT_NOT_ELIGIBLE")
            return
        if await self._readonly.dispatch(event, context):
            return
        # 唤醒阶段可能剥掉斜杠，原生命令不能再次当作自然语言分类。
        _, platform_text = self._readonly.original_message(event, context)
        if (platform_text or event.get_message_str()).lstrip().startswith(("/", "／", "#", "🦌")):
            self._diagnostics.record("route", "FORMAL_COMMAND")
            return
        dialogue_allowed = self._dialogue_enabled and (
            not self._dialogue_scope
            or self._dialogue_scope == ("*",)
            or (
                (context.platform, context.bot, context.user_id) == self._dialogue_scope[:3]
                and (context.scene == "private" or context.conversation == self._dialogue_scope[3])
            )
        )
        if dialogue_allowed:
            result = await select_dialogue(
                event.get_message_str(),
                self._persona,
                context,
                self._state,
                local_timezone=self._timezone,
                conversation_cooldown_s=self._conversation_cooldown_s,
            )
            if self._terminated:
                return
            if result.state_status == "DUPLICATE_MESSAGE":
                event.should_call_llm(True)
            if result.decision.kind == "DIALOGUE" and result.reply is not None:
                self._diagnostics.record("route", result.decision.reason_code)
                event.should_call_llm(True)
                yield event.plain_result(str(result.reply["text"]))
                return
            if self._semantic is None or not context.targeted:
                self._diagnostics.record("route", result.decision.reason_code)
                return
        elif self._semantic is None or not self._readonly.scope_allows(context):
            return

        # 仅在规则未命中时编码一次，并在只读指令和日常对话之间共享语义结果。
        raw_text = event.get_message_str().strip()
        match = await self._semantic.classify_detail(raw_text)
        if self._terminated or match is None:
            if dialogue_allowed:
                self._diagnostics.record("route", "PASS")
            return
        if match.intent.startswith("cmd:"):
            from .semantic.model import resolve_semantic_command

            resolved = resolve_semantic_command(match.intent, raw_text)
            if resolved is not None and await self._readonly.dispatch_match(event, context, resolved):
                return
            if dialogue_allowed:
                self._diagnostics.record("route", "PASS")
            return
        if not dialogue_allowed:
            return

        async def _reuse_semantic(_text: str) -> str:
            return match.intent

        result = await select_dialogue(
            event.get_message_str(),
            self._persona,
            context,
            self._state,
            local_timezone=self._timezone,
            conversation_cooldown_s=self._conversation_cooldown_s,
            semantic=_reuse_semantic,
        )
        self._diagnostics.record("route", result.decision.reason_code)
        if self._terminated:
            return
        if result.state_status == "DUPLICATE_MESSAGE":
            event.should_call_llm(True)
        if result.decision.kind != "DIALOGUE" or result.reply is None:
            return

        # 宿主默认链路只在唤醒消息上请求模型；本地已接管的消息必须明确抑制它。
        event.should_call_llm(True)
        yield event.plain_result(str(result.reply["text"]))

    @staticmethod
    def _context_for(event: AstrMessageEvent) -> DialogueContext | None:
        """只接受私聊或带有宿主定向标记的群聊。"""
        if event.is_private_chat():
            scene = "private"
            conversation = event.session_id
            targeted = True
        else:
            group_id = event.get_group_id()
            if not group_id:
                return None
            scene = "directed_group"
            conversation = group_id
            targeted = bool(event.is_at_or_wake_command)

        message_obj = getattr(event, "message_obj", None)
        message_id = getattr(message_obj, "message_id", None)
        return DialogueContext(
            platform=str(event.get_platform_id() or ""),
            bot=str(event.get_self_id() or ""),
            conversation=str(conversation or ""),
            user_id=str(event.get_sender_id() or ""),
            message_id=str(message_id or ""),
            scene=scene,
            targeted=targeted,
        )

    @filter.permission_type(filter.PermissionType.ADMIN, raise_error=False)
    @filter.command("arcana诊断")
    async def diagnostics(self, event: AstrMessageEvent):
        """仅管理员可查看不含原文和身份信息的聚合计数。"""
        if not event.is_admin():
            self._diagnostics.record("route", "PERMISSION_DENIED")
            return
        if not self._diagnostics_enabled:
            return
        counters = self._diagnostics.snapshot()
        body = "\n".join(f"{key}={value}" for key, value in counters.items())
        title = "Arcana Router Lite" if self._semantic is None else f"Arcana Router ({self._semantic.status})"
        yield event.plain_result(title + "\n" + (body or "暂无计数"))

    @filter.permission_type(filter.PermissionType.ADMIN, raise_error=False)
    @filter.command("arcana试判")
    async def preview(self, event: AstrMessageEvent, sample: GreedyStr):
        """返回规则候选与小模型干跑结果，不调用目标插件或会话状态。"""
        if not event.is_admin() or not self._diagnostics_enabled:
            return
        text = sample.strip()
        match = match_readonly(text, event.is_private_chat())
        if match is not None:
            label, method = match[1], "READONLY_RULE"
        else:
            label, method = preview_intent(text, self._persona)
        lines = [f"Arcana 试判\n候选：{label}\n判定：{method}"]
        if self._semantic is not None:
            semantic_match = await self._semantic.classify_detail(text)
            if semantic_match is not None:
                lines.append(
                    f"语义：{semantic_match.intent}（score={semantic_match.score:.4f}, margin={semantic_match.margin:.4f}）"
                )
            else:
                lines.append(f"语义：无命中（状态：{self._semantic.status}）")
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN, raise_error=False)
    @filter.command("arcana状态")
    async def status(self, event: AstrMessageEvent):
        """仅管理员可查看当前运行模式、语义资源水位与只读能力状态。"""
        if not event.is_admin() or not self._diagnostics_enabled:
            return
        semantic_status = "lite" if self._semantic is None else self._semantic.status
        avail = effective_available_mib()
        avail_text = f"{avail:.1f} MiB" if avail is not None else "不可用(非Linux/无cgroup)"
        capabilities = sorted(self._readonly.available_capabilities())
        readonly_text = "未开启" if not self._readonly._scope else ("*" if self._readonly._scope == ("*",) else "灰度")
        dialogue_text = "关闭" if not self._dialogue_enabled else ("默认范围" if not self._dialogue_scope else "*" if self._dialogue_scope == ("*",) else "灰度")
        lines = [
            "Arcana Router 状态",
            f"总开关：{self._enabled} | 对话：{dialogue_text} | 只读：{readonly_text}",
            f"语义状态：{semantic_status} | 可用内存：{avail_text}",
            f"已连接 NIKKE 只读能力（{len(capabilities)}）：{', '.join(capabilities) if capabilities else '无'}",
        ]
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN, raise_error=False)
    @filter.command("arcana帮助")
    async def help(self, event: AstrMessageEvent):
        """仅管理员可查看可用容错指令与管理指令说明。"""
        if not event.is_admin() or not self._diagnostics_enabled:
            return
        yield event.plain_result(
            "Arcana Router 可用指令\n"
            "NIKKE 只读（支持 /尼基... 容错或自然语言）：\n"
            "• 日程 / 卡池 / 帮助 / 公告 / 攻略 / 联盟突袭 / 单人突袭\n"
            "• 可用兑换码 / 愿望单 / 本命榜 / 新闻 / 大厅 / 工作台\n"
            "• 练度 [角色名] / 同步器 / 我的 / 账号 / 签到状态 / 养成历史\n"
            "管理指令：\n"
            "• /arcana诊断 | /arcana试判 <文本> | /arcana状态 | /arcana帮助"
        )
