"""为插件入口测试提供最小 AstrBot 注册、事件、发送和卸载替身。"""

from __future__ import annotations

import importlib.util
import inspect
import json
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Iterator
from uuid import uuid4


class StubPermissionType(Enum):
    ADMIN = "admin"


class StubEventMessageType(Enum):
    ALL = "all"


class StubStar:
    """模拟 AstrBot Star 的子类注册行为。"""

    registered_classes: list[type] = []

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        StubStar.registered_classes.append(cls)


@dataclass(frozen=True)
class StubResult:
    text: str


class StubEvent:
    """提供插件所需的最小消息字段与 AstrBot 结果 API。"""

    def __init__(
        self,
        text: str,
        *,
        message_id: str,
        session_id: str = "private-user-1",
        private: bool = True,
        group_id: str = "",
        user_id: str = "user-1",
        platform_id: str = "stub-platform",
        bot_id: str = "stub-bot",
        targeted: bool | None = None,
        admin: bool = False,
    ) -> None:
        self.message_str = text
        self.message_obj = SimpleNamespace(message_id=message_id)
        self.session_id = session_id
        self._private = private
        self._group_id = group_id
        self._user_id = user_id
        self._platform_id = platform_id
        self._bot_id = bot_id
        self.is_at_or_wake_command = private if targeted is None else targeted
        self._admin = admin
        self.call_llm = False
        self._has_send_oper = False
        self.sent_results: list[StubResult] = []

    def get_message_str(self) -> str:
        return self.message_str

    def get_platform_id(self) -> str:
        return self._platform_id

    def get_self_id(self) -> str:
        return self._bot_id

    def get_sender_id(self) -> str:
        return self._user_id

    def get_group_id(self) -> str:
        return self._group_id

    def is_private_chat(self) -> bool:
        return self._private

    def is_admin(self) -> bool:
        return self._admin

    def should_call_llm(self, disabled: bool) -> None:
        self.call_llm = disabled

    def plain_result(self, text: str) -> StubResult:
        return StubResult(text)


def _mark_handler(name: str, value: object):
    """给替身 handler 附加可供宿主分发的注册信息。"""
    def decorate(function):
        metadata = dict(getattr(function, "__stub_host_metadata__", {}))
        metadata[name] = value
        function.__stub_host_metadata__ = metadata
        return function

    return decorate


def _make_astrbot_modules() -> dict[str, ModuleType]:
    filter_module = ModuleType("astrbot.api.event.filter")
    filter_module.EventMessageType = StubEventMessageType
    filter_module.PermissionType = StubPermissionType
    filter_module.event_message_type = lambda kind, **kwargs: _mark_handler("event_type", kind)
    filter_module.command = lambda name, **kwargs: _mark_handler("command", name)
    filter_module.permission_type = lambda kind, **kwargs: _mark_handler("permission", kind)

    star_module = ModuleType("astrbot.api.star")
    star_module.Star = StubStar
    star_module.Context = object

    astrbot_module = ModuleType("astrbot")
    astrbot_module.__path__ = []
    api_module = ModuleType("astrbot.api")
    api_module.__path__ = []
    api_module.star = star_module
    event_module = ModuleType("astrbot.api.event")
    event_module.__path__ = []
    event_module.AstrMessageEvent = StubEvent
    event_module.filter = filter_module
    command_module = ModuleType("astrbot.core.star.filter.command")
    command_module.GreedyStr = str
    return {
        "astrbot": astrbot_module,
        "astrbot.api": api_module,
        "astrbot.api.star": star_module,
        "astrbot.api.event": event_module,
        "astrbot.api.event.filter": filter_module,
        "astrbot.core.star.filter.command": command_module,
    }


@contextmanager
def injected_astrbot() -> Iterator[None]:
    """在导入期间只替换 AstrBot API 模块，退出后恢复进程模块表。"""
    replacements = _make_astrbot_modules()
    previous = {name: sys.modules.get(name) for name in replacements}
    sys.modules.update(replacements)
    try:
        yield
    finally:
        for name, module in previous.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def _parse_metadata(path: Path) -> dict[str, str]:
    """读取插件使用的简单 YAML 标量字段并校验宿主必填项。"""
    payload: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition(":")
        if not separator or not key.strip():
            raise ValueError("元数据行格式错误")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key.strip() in payload:
            raise ValueError("元数据字段重复")
        payload[key.strip()] = value
    required = {"name", "author", "desc", "version"}
    if not required <= payload.keys() or any(not payload[key] for key in required):
        raise ValueError("缺少 AstrBot 元数据必填字段")
    return payload


def _load_config(schema_path: Path, overrides: dict[str, object] | None) -> dict[str, object]:
    """按 AstrBot 的对象式配置 schema 生成默认值并检查覆盖项。"""
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    supplied = dict(overrides or {})
    if supplied.keys() - schema.keys():
        raise ValueError("配置包含 schema 未声明的字段")
    values: dict[str, object] = {}
    accepted = {"bool": bool, "int": int, "float": (float, int), "string": str}
    for key, definition in schema.items():
        kind = definition["type"]
        value = supplied.get(key, definition["default"])
        expected = accepted.get(kind)
        if expected is None or (kind in {"bool", "int"} and type(value) is not expected):
            raise ValueError(f"配置字段类型无效：{key}")
        if kind not in {"bool", "int"} and not isinstance(value, expected):
            raise ValueError(f"配置字段类型无效：{key}")
        values[key] = value
    return values


@dataclass(frozen=True)
class DispatchReceipt:
    status: str
    sent_texts: tuple[str, ...]
    llm_calls: int
    permission_denials: int


class HostStub:
    """执行已注册 handler，并模拟 AstrBot 的权限、发送和默认 LLM 分支。"""

    def __init__(self, plugin_root: Path | None = None) -> None:
        self.plugin_root = plugin_root or Path(__file__).resolve().parents[1]
        self.instance = None
        self.metadata: dict[str, str] = {}
        self.config: dict[str, object] = {}
        self._package_name: str | None = None
        self._module_name: str | None = None
        self._handlers: list[tuple[str, str, object, dict[str, object]]] = []
        self.llm_calls = 0
        self.business_calls = 0
        self.permission_denials = 0

    @property
    def event_handler_count(self) -> int:
        return sum(kind == "event_type" for kind, _, _, _ in self._handlers)

    async def load(self, overrides: dict[str, object] | None = None) -> None:
        if self.instance is not None:
            raise RuntimeError("插件已加载")
        self.metadata = _parse_metadata(self.plugin_root / "metadata.yaml")
        self.config = _load_config(self.plugin_root / "_conf_schema.json", overrides)
        self._package_name = f"arcana_lite_host_{uuid4().hex}"
        self._module_name = f"{self._package_name}.main"
        entry_path = self.plugin_root / "main.py"
        spec = importlib.util.spec_from_file_location(self._module_name, entry_path)
        if spec is None or spec.loader is None:
            raise RuntimeError("无法创建插件入口加载器")
        module = importlib.util.module_from_spec(spec)
        package = ModuleType(self._package_name)
        package.__path__ = [str(self.plugin_root)]
        package.__package__ = self._package_name
        with injected_astrbot():
            sys.modules[self._package_name] = package
            sys.modules[self._module_name] = module
            spec.loader.exec_module(module)
        if module.Main not in StubStar.registered_classes:
            raise RuntimeError("Star 子类未注册")
        self.instance = module.Main(object(), self.config)
        await self.instance.initialize()
        self._handlers = self._collect_handlers()

    def _collect_handlers(self) -> list[tuple[str, str, object, dict[str, object]]]:
        if self.instance is None:
            return []
        collected = []
        for name in dir(self.instance):
            method = getattr(self.instance, name)
            function = getattr(method, "__func__", None)
            metadata = getattr(function, "__stub_host_metadata__", None)
            if not isinstance(metadata, dict):
                continue
            if "event_type" in metadata:
                collected.append(("event_type", name, method, metadata))
            if "command" in metadata:
                collected.append(("command", name, method, metadata))
        return collected

    async def dispatch(self, event: StubEvent) -> DispatchReceipt:
        if self.instance is None:
            raise RuntimeError("插件未加载")
        before_llm = self.llm_calls
        before_denials = self.permission_denials
        command_text = event.message_str.strip()
        command_name = command_text.lstrip("/").split(maxsplit=1)[0]
        matched = None
        if command_text.startswith("/"):
            matched = next(
                (
                    entry
                    for entry in self._handlers
                    if entry[0] == "command" and entry[3].get("command") == command_name
                ),
                None,
            )
        if matched is not None:
            if matched[3].get("permission") == StubPermissionType.ADMIN and not event.is_admin():
                self.permission_denials += 1
                status = "DENIED"
            else:
                handler = matched[2]
                args = command_text.split(maxsplit=1)[1:] if len(inspect.signature(handler).parameters) > 1 else []
                await self._invoke(handler, event, *args)
                status = "HANDLED"
        elif command_text.startswith("/"):
            status = "PASS"
        else:
            matched = next((entry for entry in self._handlers if entry[0] == "event_type"), None)
            if matched is None:
                status = "PASS"
            else:
                await self._invoke(matched[2], event)
                status = "HANDLED"

        if (
            not command_text.startswith("/")
            and not event.sent_results
            and event.is_at_or_wake_command
            and not event.call_llm
        ):
            self.llm_calls += 1
        return DispatchReceipt(
            status=status,
            sent_texts=tuple(result.text for result in event.sent_results),
            llm_calls=self.llm_calls - before_llm,
            permission_denials=self.permission_denials - before_denials,
        )

    @staticmethod
    async def _invoke(handler, event: StubEvent, *args) -> None:
        result = handler(event, *args)
        if inspect.isasyncgen(result):
            async for item in result:
                event.sent_results.append(item)
                event._has_send_oper = True
        elif inspect.isawaitable(result):
            item = await result
            if isinstance(item, StubResult):
                event.sent_results.append(item)
                event._has_send_oper = True

    async def unload(self) -> None:
        if self.instance is not None:
            await self.instance.terminate()
        self.instance = None
        self._handlers.clear()
        if self._module_name is not None:
            sys.modules.pop(self._module_name, None)
        if self._package_name is not None:
            sys.modules.pop(self._package_name, None)
        self._module_name = None
        self._package_name = None

    async def reload(self, overrides: dict[str, object] | None = None) -> None:
        await self.unload()
        await self.load(overrides)
