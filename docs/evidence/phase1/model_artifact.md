# S02 模型工件与离线索引

## 来源与许可

- 基础模型：[`BAAI/bge-small-zh-v1.5`](https://huggingface.co/BAAI/bge-small-zh-v1.5/tree/7999e1d3359715c523056ef9478215996d62a620)，固定 Hub 修订 `7999e1d3359715c523056ef9478215996d62a620`。模型卡标注 MIT，并说明发布模型可免费用于商业用途。
- ONNX 转换：[`Xenova/bge-small-zh-v1.5`](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)，固定提交 `75c43b069aac4d136ba6bc1122f995fedcfd2781`。其 README 指向 BAAI 基础模型；转换仓库没有独立 license 元数据，因此许可归属记录为 BAAI 上游 MIT，不将转换仓库缺少声明描述为单独许可。
- 模型二进制、tokenizer 与配置由 `scripts/prepare_model.py` 按固定提交下载至用户缓存。脚本逐文件比对清单中的 SHA256 和字节数；下载不属于插件运行路径。

## 固定契约

- INT8：`onnx/model_int8.onnx`，23,903,394 字节，SHA256 `b9837c19ce154ff0726d398ee77abbc03a7faf0476c6f93016c84e531be7ebb5`。
- FP32 参考：`onnx/model.onnx`，94,851,877 字节，SHA256 `69a0b846f4f116b5e6aabf9546ea6754d02264f3211a13a1bd69b31b8040749a`。
- Tokenizer：固定提交的 `tokenizer.json`、配置、特殊 token 映射和 `vocab.txt`；词表 21,128，最长输入 512 token。
- 两个图的输入均为 `input_ids`、`attention_mask`、`token_type_ids`，类型 `int64`；唯一输出为 `last_hidden_state`，形状 `[batch, sequence, 512]`，类型 `float`。
- BAAI 官方用法采用 CLS pooling 与 L2 归一化；编码器显式取 `hidden_state[:, 0, :]` 并归一化。
- INT8 图含 24 个 `MatMulInteger` 和 16 个 `DynamicQuantizeLinear` 节点，并含 INT8/UINT8 权重初始化器；配置声明 per-channel QInt8 与 reduce-range。

## 本机 CPU 对照

隔离环境使用 Python 3.14.10、ONNX Runtime 1.32.0、tokenizers 0.23.3、NumPy 2.5.5 和离线结构校验器 ONNX 1.23.2；没有安装 PyTorch 或 Transformers。4 条固定中文短句由 FP32 ONNX 与 INT8 ONNX 分别编码，再作 CLS/L2 对齐：向量维数均为 512，范数均为 1；逐样本余弦相似度为 0.963682、0.968780、0.976179、0.970232，最小值 0.963682，最大坐标绝对差 0.043109。验收门槛固定为余弦 ≥0.95、最大坐标差 ≤0.05。

这是 Windows 本机 CPU 的模型工件验收，不是 2H2G 语义资源测量，也不启用语义路由。Lite 的基础 `requirements.txt` 未加入这些可选包，运行时没有自动下载模型的代码路径。

## 验证记录

- `_tmp_refs/model-venv/Scripts/python.exe -m unittest -v tests.test_model_artifact`：5 项通过。
- `_tmp_refs/model-venv/Scripts/python.exe -m unittest discover -s tests -v`：先因模型验证环境漏装基础 `requirements.txt` 的 `tzdata` 出现 13 项宿主时区错误；补装 Lite 基础依赖后重跑，100 项通过。
- `_tmp_refs/lite-venv/Scripts/python.exe -m unittest discover -s tests -v`：95 项通过；S02 可选验收类在这个无模型依赖的 Lite 环境被整体标记跳过。S02 本身已在上面的专用语义环境全部实跑，不以这次跳过充当验证。
- 初次准备时 tokenizer 配置哈希在清单录入多一个字符；按固定提交下载后实算并校正，后续全文件哈希检查通过。单测首轮分别暴露脚本包导入路径和测试方法绑定问题；修复后 5 项均通过。没有删除断言或将失败改写成通过。

## 重现

```powershell
python scripts/prepare_model.py
python -m venv _tmp_refs/model-venv
_tmp_refs/model-venv/Scripts/python.exe -m pip install -r requirements-semantic.txt -r requirements-model-validation.txt
_tmp_refs/model-venv/Scripts/python.exe -m unittest -v tests.test_model_artifact
```

离线索引脚本读取 UTF-8 JSONL 的唯一 `id` 与非空 `text`，先将 CRLF/CR 行尾规范为 LF，再用 INT8 模型生成 512 维归一化向量。`manifest.json` 绑定模型 SHA256、规范化语料 SHA256、维度、向量文件 SHA256 和示例 ID；验证器能拒绝向量文件损坏。固定烟雾语料位于 `tests/fixtures/model_index_corpus.jsonl`，实建索引保存在 `~/.cache/arcana-router/models/bge-small-zh-v1.5/75c43b069aac4d136ba6bc1122f995fedcfd2781/indexes/s02-smoke/`；该索引只是可重复性样例，不是 S03 语义语料或生产索引。此样例的语料 SHA256 为 `bd495029d5192d11d99b384d6c2cc91ad3e879dd6eb5f58ab909e8d56a6f4562`，3×512 向量文件 SHA256 为 `cfcd9ab1eaa07a1a66c0258a9a2db1a13688b655b01e056a9789cdfffe2f3c85`；连续重建两次得到相同向量哈希。
