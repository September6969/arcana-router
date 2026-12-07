# S04 扩展语料与边界结果

日期：2026-12-07

开卡回退 SHA：`4a78b8fee83ae3d06f8126046b6bf56dfd2003bf`（`arcana/luna-run`）。

## 依据与范围

P09 冻结报告中的单字替换/插入子集为 TP=24、FP=1、FN=0（precision 96%、recall 100%）。若把 8 条三字截断也算作应自动纠正的删除型错误，宽口径 recall 为 75%；这些输入都命中 `NO_MATCH_SHORT_TOKEN`，属于当前有意设置的短词保护。开发集中 `/妮姬帮手` 还暴露一个词义近邻误接，故 S04 不把短词截断改为自动命令。

S04 新增 8 条未重复的短词拒绝边界样本，以及 2 条从 `/妮姬日志` 近邻误接衍生的较长开发探针。新增样本均期望 PASS；没有增加正向自动命令，也没有改动 P09 冻结集、P09 开发集、matcher、NIKKE 命令目录或可独立验收的 seed 包。

## 前后指标

| 指标 | S04 前 | S04 后 |
| --- | ---: | ---: |
| 单字替换/插入 TP / FP / FN | 24 / 1 / 0 | 24 / 1 / 0 |
| 单字替换/插入 precision / recall | 96% / 100% | 96% / 100% |
| 新增边界探针 | 0 | 10 |
| 新增探针拒绝 | — | 10 / 10 |
| 新增误接 | — | 0 |
| 宽口径删除型 recall（将既有 8 条短词截断假设为正例） | 75% | 75% |

S04 扩大的是短词和近邻反例的拒绝覆盖，不声称修复删除型召回；若将这 8 条短词改成自动接受，可能扩大误触面。原有 `/妮姬日志` 一个 FP 仍由 P09 基线明确记录。seed 保持独立：12 个意图、96 条回复仍通过原有 `tests.test_seed`。

验证命令：

```powershell
python -m unittest -v tests.test_expansion tests.test_gold
python -m unittest -v tests.test_seed
```

## 验证结果

- `_tmp_refs/lite-venv/Scripts/python.exe -m unittest -v tests.test_expansion tests.test_gold`：9 项通过；P09 输出仍为日常对话 TP=24/FP=0/FN=0，单字替换/插入 TP=24/FP=1/FN=0。
- `_tmp_refs/lite-venv/Scripts/python.exe -m unittest -v tests.test_seed`：6 项通过，种子包保持 12 个意图、96 条回复。
- `_tmp_refs/lite-venv/Scripts/python.exe -m unittest discover -s tests -v`：98 项通过，S02 可选验收类因 Lite 环境不安装语义依赖而组级跳过。
- `_tmp_refs/model-venv/Scripts/python.exe -m unittest discover -s tests -v`：103 项通过，包含 S02 实模型验收、S04 扩展语料和 P0 回归。
- S04 指标：原单字替换/插入子集前后保持 precision 96%、recall 100%；新增 10 条边界探针全部 PASS，0 个新增误接。宽口径删除型 recall 仍为 75%，没有宣称改善该限制。
