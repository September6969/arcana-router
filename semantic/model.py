"""用已校验的共享向量索引为日常对话和只读 NIKKE 指令产生候选。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __package__ == "semantic":
    from scripts.model_artifact import ArtifactError, Encoder, verify_index
else:
    from ..scripts.model_artifact import ArtifactError, Encoder, verify_index


_SHORT_TEXT = re.compile(r"[\u3400-\u9fffA-Za-z0-9：:· ]{3,48}[。！!？?~～]?[ ]*")
_UNSAFE_EXPRESSION = re.compile(
    r"不|(?<!有)没|别|无须|无需|从未|未曾|假如|如果|或者|但是|不过|然后|同时|并且|"
    r"为何|为什么|是什么意思|模板|故事|"
    r"绑定(?![^，。]*?(?:了吗|状态|情况|好了吗))|解绑|续期|提交|清空|删除|撤销|订阅|取消|模拟|投票|九宫格|塔罗|抽卡|铸模|重置|打卡|批量|管理|指令|命令|"
    r"洗词条|咨询|胸口|胸痛|晕倒|晕厥|昏倒|急救|服务器|系统|设备|电脑"
)

_ADDITIONAL_ANCHORS = {
    "greeting.morning": (
        "新的一天向您问好", "清早跟您打招呼", "晨安呀",
        "一大早来问候一声", "清晨问个早安", "早起跟你打个招呼",
    ),
    "greeting.evening": (
        "睡前来道一声晚安", "您今晚睡个好觉", "愿您今晚做个好梦",
        "准备睡觉跟你说晚安", "夜深了祝你好梦", "临睡前道声晚安",
    ),
    "greeting.general": (
        "很高兴和您见面", "向您问候一声", "嗨又见到您啦",
        "开心再次见到你", "过来跟你打声招呼", "你好呀又见面了",
    ),
    "thanks.reply": (
        "感谢您的关照", "我真的很感激", "多谢您费心了",
        "太谢谢你的帮忙了", "真心感谢有你在", "多亏你费心帮忙",
    ),
    "praise.reply": (
        "您的表现太棒了", "您确实很有本事", "厉害得让人佩服",
        "你做得真是太出色了", "表现实在让人惊艳", "这次干得太漂亮了",
    ),
    "encouragement.start": (
        "准备好全力以赴了", "马上就要开始努力了", "我要鼓起干劲出发啦",
        "准备开始认真干活了", "我要打起精神全力去做", "决定好好努力一把",
    ),
    "comfort.tired": (
        "我忙了一天好疲惫", "今天累得整个人都没力气", "我现在身心俱疲",
        "忙完一天累得不行", "整个人快累垮了", "今天真是疲惫不堪",
    ),
    "reminder.break": (
        "忙了一阵先歇会儿", "先放松一小会儿", "停下来喘口气吧",
        "先休息一下缓一缓", "稍微停下歇口气", "先缓一缓再继续",
    ),
    "focus.begin": (
        "我要集中注意力了", "现在开始专心做事", "该收心进入学习状态了",
        "收拢心思开始专心工作", "接下来我要全神贯注做事", "集中精力开始忙正事",
    ),
    "celebration.small_win": (
        "这件事终于顺利结束了", "可算完成了手上的任务", "终于把活干完啦",
        "总算把这件活忙完了", "手头的事情终于搞定了", "这一项总算顺利做完",
    ),
    "apology.reassure": (
        "我真心向您道歉", "给您添麻烦了真抱歉", "请原谅我刚才的失误",
        "刚才是我搞错了真对不起", "诚恳地向你道个歉", "实在抱歉这次是我疏忽了",
    ),
    "farewell": (
        "今天的聊天先到这里吧", "下回我们再见", "该告别了回头见",
        "先聊到这回头再见", "今天就先跟你说再见了", "有空再聊先告辞啦",
    ),
}

_COMMAND_ANCHORS: dict[str, tuple[str, ...]] = {
    "cmd:nikke.calendar": (
        "最近有什么活动", "看看近期的活动日程", "妮姬接下来有什么活动", "活动什么时候结束", "活动安排表能在哪里找到", "翻一下活动日程",
    ),
    "cmd:nikke.pool": (
        "现在是什么卡池", "卡池还有几天结束", "看看当前UP卡池和皮肤", "近期有哪些抽卡池子", "这一期招募池持续多长时间",
    ),
    "cmd:nikke.help": (
        "妮姬功能怎么用", "看看妮姬指令说明", "有哪些妮姬查询功能",
    ),
    "cmd:nikke.announcement": (
        "最近有什么官方公告", "看看游戏更新公告", "今天发了什么新公告", "维护公告更新了哪些内容",
    ),
    "cmd:nikke.guide": (
        "有什么游戏攻略", "看看妮姬攻略分类", "想找一下配队攻略", "查找竞技场攻略第二页", "推图攻略索引", "攻略目录有哪些分类",
    ),
    "cmd:nikke.raid": (
        "联盟突袭情况怎么样", "看看这期联盟突袭", "查一下公会突袭总览",
    ),
    "cmd:nikke.solo_raid:season": (
        "这期单人突袭弱什么属性", "看看单人突袭赛季首领机制", "单人突袭是什么弱点",
    ),
    "cmd:nikke.solo_raid:my": (
        "看看我的单人突袭编组", "查一下我自己的单人突袭五队",
    ),
    "cmd:nikke.cdk_available": (
        "现在有什么可用兑换码", "最新的CDK有哪些", "还有能用的兑换码吗", "本周礼包码一览",
    ),
    "cmd:nikke.wishlist": (
        "普通招募愿望单怎么选", "推荐一下愿望单角色", "帮我看看愿望单建议",
    ),
    "cmd:nikke.favorite_board": (
        "看看本命榜排行", "九宫格本命角色排行榜", "大家最喜欢哪些妮姬",
    ),
    "cmd:nikke.portal:news": (
        "看看妮姬最新官方新闻", "近期有什么官方视频和新作消息",
    ),
    "cmd:nikke.portal:hall": (
        "打开妮姬公共大厅", "给我公共功能大厅入口",
    ),
    "cmd:nikke.portal:workspace": (
        "打开个人指挥官工作台", "进一下我的妮姬工作台", "在哪里进入个人工作台",
    ),
    "cmd:nikke.roster": (
        "看看我的妮姬练度", "查一下角色练度排行", "我角色养得怎么样了", "查一下某个角色的练度", "白雪公主的练度怎样", "查看灰姑娘练度", "拉毗：小红帽的练度",
    ),
    "cmd:nikke.synchro": (
        "我同步器还能升几级", "同步器还要多久能升级", "测算一下同步器等级进度",
    ),
    "cmd:nikke.me:me": (
        "看看我的妮姬个人进度", "我现在的指挥官账号进度如何",
    ),
    "cmd:nikke.me:account": (
        "我绑定妮姬账号了吗", "看看我的账号绑定状态",
    ),
    "cmd:nikke.checkin_status": (
        "我今天妮姬签到了吗", "看看今天社区签到状态",
    ),
    "cmd:nikke.growth": (
        "看看我的战力变化", "查一下最近的养成历史记录",
    ),
}

# 业务词只用于缩小相似度候选；多个业务同时出现时交回宿主。
_COMMAND_CUES = {
    "calendar": r"活动(?:日程|排期)|游戏活动",
    "pool": r"卡池|招募池",
    "help": r"妮姬.*(?:帮助|说明|功能|怎么用)",
    "announcement": r"公告",
    "guide": r"攻略",
    "raid": r"(?:联盟|公会)突袭",
    "solo_raid": r"单人突袭|个突|单突",
    "cdk_available": r"兑换码|礼包码|CDK",
    "wishlist": r"愿望单",
    "favorite_board": r"本命(?:榜|排行|角色)",
    "portal": r"大厅|工作台|官方新闻|妮姬新闻",
    "roster": r"练度",
    "synchro": r"同步器",
    "me": r"账号|指挥官进度",
    "checkin_status": r"签到",
    "growth": r"战力(?:变化|涨)|养成(?:记录|历史)",
}
_COMMAND_CUES = {key: re.compile(value, re.I) for key, value in _COMMAND_CUES.items()}
_NON_QUERY = re.compile(
    r"打卡|月历|学校|公司|修桌|(?:(?:使用|输入|提交|激活|领取|兑换)(?:这个|一下|此)?(?:礼包码|兑换码|CDK))"
    r"|(?:帮我|替我|给我)(?:妮姬|社区)?(?:签到|投|兑换)|帮.*投票|(?:去|立即|执行)签到"
    r"|(?:顺便|以及|再帮我)|(?:^|[^有])没有",
    re.I,
)
_ROSTER_NAME = re.compile(
    r"^(?:(?:请|帮我|给我)?(?:查一下|查下|查查|查询|看看|看下|查|看))?"
    r"([\u4e00-\u9fffA-Za-z0-9·：:]{1,16}?)(?:的)?练度"
    r"(?:怎么样|如何|是多少|咋样|呢|多少)?[？?。]?$"
)

_NEGATIVE_ANCHORS = (
    "他起床之后就去学校了",
    "今天的晨跑取消了",
    "刚才听到有人说了晚安",
    "今晚电影院还有票",
    "代表大家向您转达问候",
    "他们见面开会去了",
    "这里的话题是感恩教育",
    "他昨天干得很不错",
    "计划从下周开始实施",
    "我们准备签署合同",
    "还有好多工作要处理",
    "我转述了别人说的晚安",
    "今晚天气晴朗",
    "我对这件事情依然保持怀疑",
    "大家都说这个东西很漂亮",
    "今天的工作还剩一大半",
    "这个任务希望早日完成",
    "休息室里面坐满了人",
    "我已经睡了一会儿",
    "他们庆祝新办公室启用",
    "他跨过桥跟所有人告别",
    "这是我刚才写的作文",
    "今天中午吃点什么好",
    "帮我看看这句代码哪里错了",
)

_TIME_CUES = {
    "greeting.morning": re.compile(r"早|晨|起床|新的一天"),
    "greeting.evening": re.compile(r"夜|晚|睡|梦"),
}

_COMMAND_SPECS: dict[str, tuple[str, tuple[str, ...]]] = {
    "cmd:nikke.calendar": ("nikke.calendar", ()),
    "cmd:nikke.pool": ("nikke.pool", ()),
    "cmd:nikke.help": ("nikke.help", ()),
    "cmd:nikke.announcement": ("nikke.announcement", ()),
    "cmd:nikke.guide": ("nikke.guide", ()),
    "cmd:nikke.raid": ("nikke.raid", ()),
    "cmd:nikke.solo_raid:season": ("nikke.solo_raid", ("赛季",)),
    "cmd:nikke.solo_raid:my": ("nikke.solo_raid", ("我的",)),
    "cmd:nikke.cdk_available": ("nikke.cdk_available", ()),
    "cmd:nikke.wishlist": ("nikke.wishlist", ()),
    "cmd:nikke.favorite_board": ("nikke.favorite_board", ()),
    "cmd:nikke.portal:news": ("nikke.portal", ("news",)),
    "cmd:nikke.portal:hall": ("nikke.portal", ("hall",)),
    "cmd:nikke.portal:workspace": ("nikke.portal", ("workspace",)),
    "cmd:nikke.roster": ("nikke.roster", ()),
    "cmd:nikke.synchro": ("nikke.synchro", ()),
    "cmd:nikke.me:me": ("nikke.me", ("me",)),
    "cmd:nikke.me:account": ("nikke.me", ("account",)),
    "cmd:nikke.checkin_status": ("nikke.checkin_status", ()),
    "cmd:nikke.growth": ("nikke.growth", ()),
}


@dataclass(frozen=True)
class SemanticMatch:
    intent: str
    score: float
    margin: float


def eligible_text(text: str) -> bool:
    """仅允许短单句日常表达或安全只读问句进入语义路径。"""
    if (not _SHORT_TEXT.fullmatch(text) or _UNSAFE_EXPRESSION.search(text)
            or _NON_QUERY.search(text)):
        return False
    if "签到" in text:
        return bool(re.search(r"妮姬|社区", text) and re.search(r"状态|情况|记录|了吗|过吗", text))
    return True


def resolve_semantic_command(intent: str, text: str) -> tuple[str, str, tuple[str, ...]] | None:
    """将语义命令意图映射为 NIKKE 只读服务调用参数。"""
    spec = _COMMAND_SPECS.get(intent)
    if spec is None:
        return None
    capability, args = spec
    if capability == "nikke.roster":
        match = _ROSTER_NAME.fullmatch(text)
        if match and match[1] not in {"我", "我的", "我的妮姬", "角色", "个人", "我的角色", "一下"}:
            args = (match[1],)
    elif capability == "nikke.calendar":
        days = re.search(r"(\d+)天", text)
        page = re.search(r"第(\d+)页", text)
        horizon = days[1] if days else "7" if "一周" in text else None
        if (horizon and horizon not in {"7", "14", "30"}) or (page and not horizon):
            return None
        if horizon:
            args = (horizon, page[1]) if page else (horizon,)
    elif capability == "nikke.guide":
        category = re.search(r"(竞技场|配队|推图|新人|新手)攻略", text)
        page = re.search(r"第(\d+)页", text)
        if page and not category:
            return None
        if category:
            args = (category[1], page[1]) if page else (category[1],)
    elif capability == "nikke.wishlist":
        strategy = re.search(r"收集|均衡|养成", text)
        args = (strategy[0],) if strategy else ()
    return "astrbot_plugin_nikke", capability, args


def corpus_rows(persona: dict[str, Any]) -> tuple[bytes, dict[str, str | None]]:
    """同一角色包与白名单只读指令产生可复建的正例和拒绝锚点。"""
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
    for intent_id, examples in _COMMAND_ANCHORS.items():
        for index, text in enumerate(examples):
            key = f"{intent_id}:{index}"
            labels[key] = intent_id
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

    def classify_detail(self, text: str) -> SemanticMatch | None:
        scores = self.scores(text)
        if not scores:
            return None
        cues = [key for key, pattern in _COMMAND_CUES.items() if pattern.search(text)]
        if len(cues) > 1:
            return None
        if cues:
            family = "cmd:nikke." + cues[0]
            candidates = {key: value for key, value in scores.items()
                          if key and key.split(":", 2)[:2] == family.split(":")}
            if candidates:
                label = max(candidates, key=candidates.get)
                score = candidates[label]
                other = max(value for key, value in scores.items() if key != label)
                if score >= 0.65 and score >= scores.get(None, -1.0) + 0.015:
                    return SemanticMatch(label, score, score - other)
        ranked = sorted(scores.items(), key=lambda item: -item[1])
        intent, score = ranked[0]
        second = ranked[1][1] if len(ranked) > 1 else -1.0
        margin = score - second
        if intent is None or score < 0.72 or margin < 0.04:
            return None
        cue = _TIME_CUES.get(intent)
        if cue is not None and cue.search(text) is None:
            return None
        return SemanticMatch(intent=intent, score=score, margin=margin)

    def classify(self, text: str) -> str | None:
        match = self.classify_detail(text)
        return match.intent if match is not None else None
