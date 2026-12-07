# Lite 安装与回滚

## 适用范围

本说明适用于 AstrBot 4.28.0 的本地 Lite 插件。Lite 不需要模型文件或模型下载，只在 Windows 上安装固定的 `tzdata==2026.3`，为 Python 提供 IANA 时区数据；Linux/macOS 使用系统时区数据库。宿主本身是否配置 LLM 属于 AstrBot 设置，不能由本说明视为已禁用或已验证。

## 安装

1. 先备份当前插件目录和 AstrBot 中对应的插件配置。不要将平台凭据复制进本仓库。
2. 将本仓库作为一个完整插件目录放到 AstrBot 数据目录下的 `data/plugins/arcana_router_lite/`。保留 `main.py`、`metadata.yaml`、`_conf_schema.json` 和 `data/personas/arcana/seed.json` 等随仓库提供的文件。
3. 若宿主插件管理器没有自动安装插件依赖，在 AstrBot 所用 Python 环境中运行 `python -m pip install -r requirements.txt`。此文件只会在 Windows 安装 tzdata，不会安装模型。
4. 在 AstrBot 插件管理界面刷新并加载 `arcana_router_lite`。默认 `enabled=true`、`diagnostics_enabled=true`、`conversation_cooldown_s=5`、`timezone=UTC`；按部署要求在宿主插件配置中调整。
5. 先用本地验收结果核对版本，再用测试账号通过宿主界面检查加载状态。不要把本地替身用例当成真实平台发送或 QQ 共存验证。

## 本地复验

在仓库根目录创建不安装项目依赖的干净 Python 环境，然后运行完整 Lite 回归：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

复验环境不安装 AstrBot、模型或业务包；Windows 只需安装 requirements.txt 中的时区数据库。入口需要 AstrBot API 才能由真实插件管理器导入；本地完整测试使用注入的最小宿主替身。详见 [P0 交付边界证据](evidence/phase0/delivery.md) 和 [P08 宿主证据](evidence/host.md)。

## 禁用与回滚

1. 在 AstrBot 插件管理界面先禁用或卸载 `arcana_router_lite`，确认宿主不再将新事件交给该入口。
2. 若回滚到旧版本，将备份版本恢复为 `data/plugins/arcana_router_lite/` 下的完整目录；若没有旧版本，把插件配置中的 `enabled` 设为 `false`，再卸载插件或移走该目录。
3. 通过插件管理器重新加载或重启 AstrBot，并核对插件状态。保留宿主配置备份；不要为了回滚删除 AstrBot 的全局配置、平台账号或其他插件数据。
4. 若需再次安装，使用同一安装步骤，并用测试账号确认本地功能。真实平台共存、QQ 端到端、线上零 LLM 和发布验证仍须单独验收。

Lite 的会话冷却和近期回复记录只保存在进程内；卸载或重启会清空这些短期状态。插件不写 NIKKE 或打卡业务数据。
