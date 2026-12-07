"""固定 BGE INT8 工件与离线索引验收。"""

from __future__ import annotations

import hashlib
import importlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.model_artifact import (
    ArtifactError,
    default_model_dir,
    encode_texts,
    load_manifest,
    verify_index,
    verify_model_files,
)

try:
    import numpy as np
    import onnx
    import onnxruntime as ort
    from tokenizers import Tokenizer
except ModuleNotFoundError as exc:
    _OPTIONAL_DEPENDENCY_ERROR = str(exc)
    np = None
    onnx = None
    ort = None
    Tokenizer = None
else:
    _OPTIONAL_DEPENDENCY_ERROR = None


class ModelArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if _OPTIONAL_DEPENDENCY_ERROR is not None:
            raise unittest.SkipTest(
                "S02 的必测验收需在 requirements-semantic.txt 与 "
                f"requirements-model-validation.txt 环境运行；当前缺少：{_OPTIONAL_DEPENDENCY_ERROR}"
            )
        cls.build_index_module = importlib.import_module("scripts.build_index")
        cls.model = load_manifest()["model"]
        cls.model_dir = default_model_dir()
        cls.paths = verify_model_files(cls.model_dir)

    def test_every_pinned_file_matches_size_and_sha256(self):
        self.assertEqual(
            self.paths["onnx/model_int8.onnx"].stat().st_size,
            23_903_394,
        )
        self.assertEqual(
            hashlib.sha256(self.paths["onnx/model_int8.onnx"].read_bytes()).hexdigest(),
            "b9837c19ce154ff0726d398ee77abbc03a7faf0476c6f93016c84e531be7ebb5",
        )
        self.assertEqual(
            self.paths["onnx/model.onnx"].stat().st_size,
            94_851_877,
        )

    def test_tokenizer_and_model_input_output_contract(self):
        config = json.loads(self.paths["config.json"].read_text(encoding="utf-8"))
        tokenizer = Tokenizer.from_file(str(self.paths["tokenizer.json"]))
        self.assertEqual(config["hidden_size"], self.model["dimension"])
        self.assertEqual(config["vocab_size"], self.model["vocab_size"])
        self.assertEqual(tokenizer.get_vocab_size(), self.model["vocab_size"])
        self.assertEqual(config["max_position_embeddings"], self.model["max_sequence_length"])
        cls_id = tokenizer.token_to_id("[CLS]")
        sep_id = tokenizer.token_to_id("[SEP]")
        encoded = tokenizer.encode("妮姬活动什么时候开始？", add_special_tokens=True)
        self.assertEqual(encoded.ids[0], cls_id)
        self.assertEqual(encoded.ids[-1], sep_id)
        self.assertEqual(len(encoded.ids), len(encoded.attention_mask))

        for variant, relative in (
            ("fp32", "onnx/model.onnx"),
            ("int8", "onnx/model_int8.onnx"),
        ):
            session = ort.InferenceSession(
                str(self.paths[relative]),
                providers=["CPUExecutionProvider"],
            )
            self.assertEqual(
                [item.name for item in session.get_inputs()],
                self.model["input_names"],
                variant,
            )
            self.assertEqual(
                [item.name for item in session.get_outputs()],
                [self.model["output_name"]],
                variant,
            )

    def test_int8_graph_has_quantized_ops_and_int8_weights(self):
        graph = onnx.load(str(self.paths["onnx/model_int8.onnx"]), load_external_data=False)
        onnx.checker.check_model(graph)
        operation_types = {node.op_type for node in graph.graph.node}
        weight_types = {item.data_type for item in graph.graph.initializer}
        self.assertIn("MatMulInteger", operation_types)
        self.assertIn("DynamicQuantizeLinear", operation_types)
        self.assertIn(onnx.TensorProto.INT8, weight_types)
        self.assertIn(onnx.TensorProto.UINT8, weight_types)

    def test_cpu_int8_embedding_tracks_fp32_chinese_reference(self):
        texts = (
            "你好，今天过得怎么样？",
            "请帮我安排明天的日程。",
            "最近心情有点低落，想聊一聊。",
            "我想了解游戏活动信息。",
        )
        reference = encode_texts(texts, model_dir=self.model_dir, variant="fp32")
        quantized = encode_texts(texts, model_dir=self.model_dir, variant="int8")
        self.assertEqual(reference.shape, (len(texts), self.model["dimension"]))
        self.assertEqual(quantized.shape, reference.shape)
        np.testing.assert_allclose(np.linalg.norm(reference, axis=1), 1.0, atol=1e-5)
        np.testing.assert_allclose(np.linalg.norm(quantized, axis=1), 1.0, atol=1e-5)
        cosine = np.sum(reference * quantized, axis=1)
        self.assertGreaterEqual(float(cosine.min()), 0.95)
        self.assertLessEqual(float(np.max(np.abs(reference - quantized))), 0.05)

    def test_index_is_bound_to_model_corpus_ids_and_dimensions_and_detects_corruption(self):
        corpus_path = Path(__file__).parent / "fixtures" / "model_index_corpus.jsonl"
        corpus = corpus_path.read_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            crlf_corpus_path = root / "corpus-crlf.jsonl"
            crlf_corpus_path.write_bytes(corpus.replace(b"\n", b"\r\n"))
            self.assertEqual(
                self.build_index_module.read_corpus(corpus_path)[2],
                self.build_index_module.read_corpus(crlf_corpus_path)[2],
            )
            output_dir = root / "index"
            created = self.build_index_module.build_index(corpus_path, output_dir, self.model_dir)
            verified = verify_index(output_dir, self.model_dir)
            self.assertEqual(verified, created)
            self.assertEqual(verified["model_sha256"], self.model["files"]["onnx/model_int8.onnx"]["sha256"])
            canonical_corpus = corpus.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            self.assertEqual(verified["corpus_sha256"], hashlib.sha256(canonical_corpus).hexdigest())
            self.assertEqual(verified["dimension"], self.model["dimension"])
            self.assertEqual(verified["example_ids"], ["hello", "calendar", "chat"])
            vectors = np.load(output_dir / "vectors.npy", allow_pickle=False)
            self.assertEqual(vectors.shape, (3, self.model["dimension"]))
            first_vectors_sha = verified["vectors_sha256"]
            rebuilt = self.build_index_module.build_index(corpus_path, output_dir, self.model_dir)
            self.assertEqual(rebuilt, created)
            self.assertEqual(verify_index(output_dir, self.model_dir)["vectors_sha256"], first_vectors_sha)

            with (output_dir / "vectors.npy").open("ab") as handle:
                handle.write(b"damage")
            with self.assertRaisesRegex(ArtifactError, "SHA256"):
                verify_index(output_dir, self.model_dir)


if __name__ == "__main__":
    unittest.main()
