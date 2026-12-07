# P00 基线记录

- 日期：2026-12-07
- 项目目录：`E:\Arcana Router`
- 开发分支：`arcana/luna-run`
- P00 开卡回退 SHA：`774c7e35066e16e19e7c3693866cc9f6162f54aa`
- 原规划材料快照提交：`774c7e35066e16e19e7c3693866cc9f6162f54aa`
- 快照文件：`codex_long_task_prompt.md`、`plan (2).md`、`docs/v2/feasibility_review.md`、`docs/v2/luna_goal_prompt_v2.md`、`docs/v2/plan_v2.md`。这些文件未作内容修改。

## 参考仓

| 仓库 | 固定检查点 | 基线状态 |
|---|---|---|
| `E:\Nikke_Plugin` | `55e6eba9563fe15bd1392ce47e8288b73f7b0a6a` | 只读；工作区有既存修改：`docs/acceptance/VOICE_PIPELINE_V2_ACCEPTANCE.md`、`features/voice/application.py`、`features/voice/character_resolver.py`、`features/voice/pipeline.py`、`tests/test_voice_application.py`、`tests/test_voice_audio.py`、`tests/test_voice_pipeline.py`。本任务不接管或改动这些内容。 |
| `E:\Calender_Plugin` | `bbdece91019ac67404cad5d600faeaf9be67a8cb` | 只读；基线工作区干净。 |

## 可用工具与依赖

- Git：`2.56.0.windows.4`。
- Python：`3.14.10`；标准库 `unittest` 可导入。
- pip：`26.2.2`。
- 本机用户级环境已安装 AstrBot Python 包 `4.28.0`，入口文件位于 `C:\Users\September\AppData\Roaming\Python\Python314\site-packages\astrbot\__init__.py`。
- 项目当前没有源码、`requirements*.txt` 或测试缓存；P0 计划的基础验收使用标准库。此基线未安装项目依赖。
- 未发现 `E:\AstrBot` 源码检出；若后续卡片需要固定框架源码，须以只读、可复核的固定版本补充并记录来源。AstrBot 本机已安装包可用于检查发行版插件接口，不代表真实宿主已启动。

## 临时文件约定

- 项目内 `_tmp_refs/` 用于固定 SHA 的临时参考源码，已列入 `.gitignore`。
- Python 字节码、测试运行器缓存和本地虚拟环境目录已列入 `.gitignore`。
