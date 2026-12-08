"""用已校验的对话向量索引产生候选。"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

if __package__ == "semantic":
    from scripts.model_artifact import ArtifactError, Encoder, verify_index
else:
    from ..scripts.model_artifact import ArtifactError, Encoder, verify_index


_SHORT_TEXT = re.compile(r"[\u3400-\u9fff ]{3,48}[。！!~～]?[ ]*")
_UNSAFE_EXPRESSION = re.compile(
    r"不|没|别|无须|无需|从未|未曾|假如|如果|或者|但是|不过|然后|同时|并且|"
    r"能否|能不能|怎么|如何|什么|哪些|吗|么|谁|为何|为什么|"
    r"查询|查看|打卡|月历|日程|订阅|刷新|删除|解绑|撤销|帮我|替我|指令|命令|"
    r"胸口|胸痛|晕倒|晕厥|昏倒|急救|服务器|系统|设备"
)

_ADDITIONAL_ANCHORS = {
    "greeting.morning": ("新的一天向您问好", "清早跟您打招呼", "晨安呀"),
    "greeting.evening": ("睡前来道一声晚安", "您今晚睡个好觉", "愿您今晚做个好梦"),
    "greeting.general": ("很高兴和您见面", "向您问候一声", "嗨又见到您啦"),
    "thanks.reply": ("感谢您的关照", "我真的很感激", "多谢您费心了"),
    "praise.reply": ("您的表现太棒了", "您确实很有本事", "厉害得让人佩服"),
    "encouragement.start": ("准备好全力以赴了", "马上就要开始努力了", "我要鼓起干劲出发啦"),
    "comfort.tired": ("我忙了一天好疲惫", "今天累得整个人都没力气", "我现在身心俱疲"),
    "reminder.break": ("忙了一阵先歇会儿", "先放松一小会儿", "停下来喘口气吧"),
    "focus.begin": ("我要集中注意力了", "现在开始专心做事", "该收心进入学习状态了"),
    "celebration.small_win": ("这件事终于顺利结束了", "可算完成了手上的任务", "终于把活干完啦"),
    "apology.reassure": ("我真心向您道歉", "给您添麻烦了真抱歉", "请原谅我刚才的失误"),
    "farewell": ("今天的聊天先到这里吧", "下回我们再见", "该告别了回头见"),
}

_NEGATIVE_ANCHORS = (
    "电脑运行了整整一天", "服务器感觉很累", "还有好多工作要处理",
    "我听见他跟别人打招呼", "我转述了别人说的晚安", "您之前和谁说过晚安",
    "今晚天气晴朗", "我对这件事情依然保持怀疑", "大家都说这个东西很漂亮",
    "今天的工作还剩一大半", "这个任务希望早日完成", "休息室里面坐满了人",
)
_TIME_CUES = {
    "greeting.morning": re.compile(r"早|晨|起床|新的一天"),
    "greeting.evening": re.compile(r"夜|晚|睡|梦"),
}


def eligible_text(text: str) -> bool:
    """仅允许短单句日常表达进入语义路径。"""
    return _SHORT_TEXT.fullmatch(text) is not None and _UNSAFE_EXPRESSION.search(text) is None


def corpus_rows(persona: dict[str, Any]) -> tuple[bytes, dict[str, str | None]]:
    """同一角色包产生可复建的正例和拒绝锚点。"""
    rows = []
    labels = {}
    for intent in persona["intents"]:
        intent_id = intent["intent_id"]
        for field in ("exact", "negative"):
            source = list(intent.get(field, []))
            if field == "exact":
                source.extend(_ADDITIONAL_ANCHORS.get(intent_id, ()))
            for index, text in enumerate(source):
                key = f"{intent_id}:{field}:{index}"
                labels[key] = intent_id if field == "exact" else None
                rows.append(json.dumps({"id": key, "text": text}, ensure_ascii=False))
    for index, text in enumerate(_NEGATIVE_ANCHORS):
        key = f"reject:{index}"
        labels[key] = None
        rows.append(json.dumps({"id": key, "text": text}, ensure_ascii=False))
    return ("\n".join(rows) + "\n").encode("utf-8"), labels


class IntentIndex:
    def __init__(self, model_dir: Path, index_dir: Path, persona: dict[str, Any]):
        corpus, labels = corpus_rows(persona)
        metadata = verify_index(index_dir, model_dir, runtime=True)
        if metadata["corpus_sha256"] != hashlib.sha256(corpus).hexdigest():
            raise ArtifactError("语义索引与当前角色包不匹配")
        if metadata["example_ids"] != list(labels):
            raise ArtifactError("语义索引标签不匹配")
        self.encoder = Encoder(model_dir, runtime=True)
        self.vectors = self.encoder.np.load(index_dir / "vectors.npy", allow_pickle=False)
        self.labels = tuple(labels.values())

    def scores(self, text: str) -> dict[str | None, float]:
        vector = self.encoder.encode(text, max_tokens=64)
        if vector is None:
            return {}
        scores: dict[str | None, float] = {}
        similarities = self.encoder.np.einsum("ij,j->i", self.vectors, vector)
        for label, score in zip(self.labels, similarities, strict=True):
            scores[label] = max(float(score), scores.get(label, -1.0))
        return scores

    def classify(self, text: str) -> str | None:
        scores = self.scores(text)
        if not scores:
            return None
        ranked = sorted(scores.items(), key=lambda item: -item[1])
        intent, score = ranked[0]
        if intent is None or score < 0.77 or score - ranked[1][1] < 0.05:
            return None
        cue = _TIME_CUES.get(intent)
        if cue is not None and cue.search(text) is None:
            return None
        return intent
