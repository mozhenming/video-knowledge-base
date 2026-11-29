"""
意图三分流服务

职责：判断用户提问属于 find_video / knowledge / chitchat（PRD 5.7）。
策略：规则优先（可解释、零成本、无 Key 可用）+ LLM 增强（分类名识别、关键词提取）；
     LLM 失败/未配置 → 纯规则降级，不崩溃。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from app.models import Folder
from app.prompts import prompt_loader
from app.services import llm_client

logger = logging.getLogger(__name__)

# 找视频信号词（PRD 5.7 场景「我以前收藏过…」）
_FIND_VIDEO_PATTERNS = re.compile(
    r"(收藏过|我收藏|收藏的|以前.{0,6}(那个|的)|之前.{0,6}(那个|的)|找到.{0,6}视频|那期|那条)"
)
# 问知识信号词
_KNOWLEDGE_PATTERNS = re.compile(
    r"(怎么|如何|方法|原理|实现|教程|总结|区别|对比|什么是|为什么|要点|流程)"
)
# 盘点类信号词（K2/AQ-1：全库清单/统计语义——SQL 直答，不走向量检索）。
# 审计修复（X3）：裸「有多少/多少条」过宽——「这个视频有多少播放量」「他有多少粉丝」
# 是内容属性问句，被误判成库存直答（答非所问）。收窄为强信号：
# ①清单/收录类固定词；②「库/收藏/清单」主语+「有多少」；③「多少/几」+「视频/条/个」
# 计数结构（「多少条」单字保留必须跟视频语境——防「有多少条评论」误判）。
_INVENTORY_PATTERNS = re.compile(
    r"(都有啥|都有哪些|哪些视频|哪些分类|哪些内容|"
    r"视频清单|盘点|库存|收录了什么|收录了哪些"
    r"|(知识库|库里|收藏夹|收藏|清单|合集)[^\n]{0,6}(有多少|几条|几个)"
    r"|有多少[^\n]{0,4}(视频|收藏|条视频|个视频)"
    r"|(多少|几个)视频|多少条视频|几条视频)"
)
# 闲聊信号词（v5 测试补充：常见口语变体——保持整句+尾随标点的严格结构防误判）
_CHITCHAT_WORDS = (
    "你好", "您好", "你好呀", "哈喽", "哈罗", "嗨", "嗨呀", "hi", "hello", "hey",
    "在吗", "在么", "在不在", "谢谢", "谢谢啦", "多谢", "thanks", "thank you",
    "拜拜", "拜拜啦", "再见", "晚安", "早", "早上好", "上午好", "中午好", "下午好", "晚上好",
    # P2-1 修（20261124）：纯闲聊段词——「你好呀，今天天气不错」曾被 LLM 误判 knowledge
    # （全段严格匹配结构保持：段须完整等于词才命中，「天气数据的视频」不会误伤）
    "今天天气", "明天天气", "天气", "天气不错", "天气好好", "吃了吗", "在干嘛", "干嘛呢",
    "怎么样", "还好", "哈哈", "哈哈哈", "嘿嘿", "嘻嘻", "嗯嗯", "哦哦", "好的", "好呀",
    "好啊", "好哒", "嗯", "哦", "ok", "okay", "辛苦了", "麻烦了", "打扰了", "不好意思",
    "抱歉", "对不起", "没事", "没关系", "随便", "都行", "真棒", "不错不错", "加油",
)


# 知识/任务信号词：整句含任一→不判闲聊（防「天气数据的视频」被前缀规则误伤）
_KNOWLEDGE_SIGNALS = (
    "视频", "知识", "教程", "怎么", "如何", "哪些", "什么", "帮我",
    "找一下", "搜索", "下载", "采集", "模型", "问答", "总结", "解释", "分析",
    "入库", "转写", "字幕", "收藏夹", "文件夹", "分类", "整理",
)


def _is_chitchat(q: str) -> bool:
    """寒暄判定（P2-1 修 20261124）：双保险——整句含知识信号词立即否；
    否则按段匹配：精确命中词表 或 段以词表词开头且短（<=10 字，「今天天气不错」类）。"""
    import re as _re

    q = (q or "").strip()
    if not q:
        return False
    if any(sig in q for sig in _KNOWLEDGE_SIGNALS):
        return False
    segs = [x for x in _re.split(r"[，,。.!！?？~\s～]+", q) if x]
    if not segs:
        return False
    low = {w.lower() for w in _CHITCHAT_WORDS}
    for seg in segs:
        s = seg.lower()
        if s in low:
            continue
        if any(s.startswith(w) and len(s) <= 10 for w in low):
            continue
        return False
    return True


@dataclass
class IntentResult:
    """意图判别结果。"""

    intent: str  # find_video / knowledge / chitchat
    keywords: list[str] = field(default_factory=list)
    folder_name: str | None = None  # 用户点名的分类
    folder_id: int | None = None
    source: str = "rule"  # rule / llm


def classify(question: str, scope_folder_id: int | None = None) -> IntentResult:
    """意图分类（scope_folder_id：用户界面已限定的分类优先于 LLM 识别）。

    参数：question — 用户提问
          scope_folder_id — 前端选定的限定分类
    """
    q = (question or "").strip()
    # 界面限定分类直接生效
    folder_id = scope_folder_id
    folder_name = None
    if folder_id:
        folder = db_get_folder(folder_id)
        folder_name = folder.path if folder else None

    # 规则初判
    if _is_chitchat(q):
        return IntentResult(intent="chitchat", source="rule")
    # 盘点类（K2/AQ-1）：全库清单/统计语义优先于找视频——「我收藏的视频都有哪些」
    # 含 find 词但语义是全库盘点，需在 find_video 之前截住直答（防「命中当全库」误导）
    if _INVENTORY_PATTERNS.search(q):
        return IntentResult(intent="inventory", source="rule")
    if _FIND_VIDEO_PATTERNS.search(q):
        rule_intent = "find_video"
    elif _KNOWLEDGE_PATTERNS.search(q):
        rule_intent = "knowledge"
    else:
        rule_intent = "knowledge"  # 无法确定时默认问知识（检索兜底，未命中走未收录流程）

    # 关键词规则提取（LLM 不可用时兜底）
    keywords = _rule_keywords(q)

    # LLM 增强（可选）：仅用于提取关键词与分类名；**意图判定以规则为准**
    # （v3 bug5 教训：某些模型会把大量问题误判 chitchat 导致永远回欢迎语——
    #   规则已明确命中 find_video/knowledge 时禁止 LLM 覆盖，chitchat 只能由规则寒暄命中）
    if llm_client.is_configured() and rule_intent != "find_video":
        try:
            from app.services import folder_service as _fs

            # 分类选项限定当前视图树（v5 bug1：demo/real 两棵树互不可见）
            folder_options = "、".join(
                f.path
                for f in Folder.query.filter_by(
                    user_id=1, is_deleted=0, view_scope=_fs.current_scope()
                )
                .limit(50)
                .all()
            )
            prompt = prompt_loader.render("qa_intent", question=q, folder_options=folder_options)
            data = llm_client.chat_json([{"role": "user", "content": prompt}])
            llm_keywords = [str(k) for k in (data.get("keywords") or []) if k][:8] or keywords
            # 用户未在界面限定时，采用 LLM 识别的分类名（需精确命中当前视图树内 path）
            if folder_id is None and data.get("folder_name"):
                match = Folder.query.filter(
                    Folder.user_id == 1,
                    Folder.is_deleted == 0,
                    Folder.view_scope == _fs.current_scope(),
                    (Folder.name == data["folder_name"]) | (Folder.path == data["folder_name"]),
                ).first()
                if match:
                    folder_id, folder_name = match.id, match.path
            # 意图：LLM 只能在「knowledge」上补充确认，不得改成 chitchat/find_video
            intent = rule_intent
            return IntentResult(
                intent=intent,
                keywords=llm_keywords,
                folder_name=folder_name,
                folder_id=folder_id,
                source="llm",
            )
        except Exception as exc:
            logger.info("意图 LLM 增强失败，用规则结果：%s", exc)

    return IntentResult(
        intent=rule_intent,
        keywords=keywords,
        folder_name=folder_name,
        folder_id=folder_id,
        source="rule",
    )


def db_get_folder(folder_id: int):
    """取分类（辅助）。"""
    from app.extensions import db
    from app.models import Folder as F

    return db.session.get(F, folder_id)


def _rule_keywords(q: str) -> list[str]:
    """规则关键词：英文词 + 中文 2-6 字片段，去停用词。"""
    stop = {"我", "你", "他", "的", "了", "吗", "呢", "啊", "是", "有", "在", "什么", "怎么", "如何"}
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9+.]{1,15}|[一-鿿]{2,8}", q)
    return [t for t in tokens if t not in stop][:8]
