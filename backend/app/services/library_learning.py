"""学习区沉淀（R4.3）：learning/ 目录的错题本 / 学情档案 / 待学习清单快照。

职责：学习闭环的文件侧沉淀——
  - _wrong.md   ：错题本（追加式：题目/你的答案/正确答案/来源时间点）
  - learner.md  ：学情档案（累计学 N 篇/错题率/薄弱概念/最近学习记录，可读版）
  - learner_state.json：学情结构化状态（回写累加的数据源，md 由它渲染）
  - _queue.md   ：待学习清单快照
全部容错：写失败只记 logger，绝不阻断学习主流程（文件只是沉淀镜像）。
root = library_export.export_root() 拼 learning/（LEARNING_DIR 预留目录）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


def learning_dir(out_dir: Path | str | None = None) -> Path:
    """learning/ 子目录（测试可传 out_dir 隔离临时目录——绝不碰 backend/data）。"""
    from app.services import library_export
    from app.services.library_index import LEARNING_DIR

    root = library_export.export_root(out_dir)
    d = root / LEARNING_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---- 错题本 _wrong.md ----


def append_wrong(video, item: dict, out_dir: Path | str | None = None) -> bool:
    """错题追加入 _wrong.md（追加式，不覆盖历史）。

    item：{front, user_answer, correct_answer, start_ms?, video_id?}
    """
    try:
        d = learning_dir(out_dir)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        title = (getattr(video, "title", "") or "")[:40]
        ts = item.get("start_ms")
        ts_text = ""
        if isinstance(ts, (int, float)) and ts >= 0:
            s = int(ts) // 1000
            ts_text = f"（{s // 60:02d}:{s % 60:02d}）"
        lines = [
            f"\n## 错题 · {stamp} · 《{title}》",
            f"- 题目：{(item.get('front') or '').strip()}",
            f"- 你的答案：{(item.get('user_answer') or '').strip() or '（未作答）'}",
            f"- 正确答案：{(item.get('correct_answer') or '').strip()}",
            f"- 来源时间点：{ts_text or '—'}（视频#{item.get('video_id') or getattr(video, 'id', '')}）",
        ]
        with open(d / "_wrong.md", "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return True
    except Exception as exc:
        logger.warning("错题本写入失败（不阻断学习）：%s", exc)
        return False


def read_wrong(out_dir: Path | str | None = None) -> str:
    """读错题本全文（无文件返回空串；读失败容错）。"""
    try:
        p = learning_dir(out_dir) / "_wrong.md"
        return p.read_text(encoding="utf-8") if p.exists() else ""
    except Exception as exc:
        logger.warning("错题本读取失败：%s", exc)
        return ""


# ---- 学情档案 learner.md ----


def _state_path(out_dir: Path | str | None = None) -> Path:
    return learning_dir(out_dir) / "learner_state.json"


def _load_state(out_dir: Path | str | None = None) -> dict:
    """读学情状态（坏 JSON / 缺失 → 空骨架）。"""
    empty = {"videos_learned": 0, "quiz_total": 0, "quiz_wrong": 0,
             "weak_concepts": {}, "recent": []}
    try:
        p = _state_path(out_dir)
        if not p.exists():
            return empty
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return empty
        for k, v in empty.items():
            data.setdefault(k, v)
        return data
    except Exception as exc:
        logger.warning("学情状态读取失败（按空状态继续）：%s", exc)
        return empty


def _render_learner_md(state: dict) -> str:
    """学情状态 → 可读 learner.md。"""
    total = int(state.get("quiz_total") or 0)
    wrong = int(state.get("quiz_wrong") or 0)
    rate = f"{wrong / total * 100:.0f}%" if total else "—"
    weak = state.get("weak_concepts") or {}
    weak_sorted = sorted(weak.items(), key=lambda kv: -int(kv[1]))[:8]
    weak_text = "、".join(f"{k}（{v} 次）" for k, v in weak_sorted) or "暂无"
    lines = [
        "# 学情档案",
        "",
        f"- 累计学完：{int(state.get('videos_learned') or 0)} 篇",
        f"- 答题：{total} 题 / 错 {wrong} 题（错题率 {rate}）",
        f"- 薄弱概念：{weak_text}",
        "",
        "## 最近学习",
        "",
    ]
    recent = state.get("recent") or []
    if recent:
        lines.append("| 时间 | 视频 | 得分 |")
        lines.append("|---|---|---|")
        for r in recent[-10:]:
            lines.append(f"| {r.get('at', '')} | {(r.get('title') or '')[:30]} | {r.get('score', '')} |")
    else:
        lines.append("（暂无学习记录）")
    lines.append("")
    lines.append("（本文件由学习会话自动回写，勿手改；结构化数据见 learner_state.json）")
    return "\n".join(lines) + "\n"


# P3 修（20261119）：读改写持锁
import threading as _threading  # noqa: E402

_STATE_LOCK = _threading.Lock()


def update_learner(video, stats: dict, out_dir: Path | str | None = None) -> bool:
    with _STATE_LOCK:
        return _update_learner_impl(video, stats, out_dir)


def _update_learner_impl(video, stats: dict, out_dir: Path | str | None = None) -> bool:
    """session 结束回写学情档案（累加式）。

    stats：{quiz_total, quiz_wrong, weak_concepts: [str], finished: bool,
            score_text: "2/3"}
    """
    try:
        state = _load_state(out_dir)
        total = int(stats.get("quiz_total") or 0)
        wrong = int(stats.get("quiz_wrong") or 0)
        state["quiz_total"] = int(state.get("quiz_total") or 0) + total
        state["quiz_wrong"] = int(state.get("quiz_wrong") or 0) + wrong
        if stats.get("finished"):
            state["videos_learned"] = int(state.get("videos_learned") or 0) + 1
        weak = state.setdefault("weak_concepts", {})
        for c in stats.get("weak_concepts") or []:
            c = str(c).strip()[:24]
            if c:
                weak[c] = int(weak.get(c) or 0) + 1
        recent = state.setdefault("recent", [])
        recent.append({
            "at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "title": (getattr(video, "title", "") or "")[:40],
            "score": stats.get("score_text") or ("未出题" if not total else ""),
            "video_id": getattr(video, "id", None),
        })
        state["recent"] = recent[-20:]  # 只留最近 20 条
        _state_path(out_dir).write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        (learning_dir(out_dir) / "learner.md").write_text(
            _render_learner_md(state), encoding="utf-8")
        return True
    except Exception as exc:
        logger.warning("学情档案回写失败（不阻断学习）：%s", exc)
        return False


def learner_summary(out_dir: Path | str | None = None, max_len: int = 600) -> str:
    """学情摘要文本（注入老师系统提示；无档案返回空串）。"""
    try:
        p = learning_dir(out_dir) / "learner.md"
        if not p.exists():
            return ""
        return p.read_text(encoding="utf-8").strip()[:max_len]
    except Exception as exc:
        logger.warning("学情摘要读取失败：%s", exc)
        return ""


# ---- 待学习清单快照 _queue.md ----


def refresh_queue(videos: list, out_dir: Path | str | None = None) -> bool:
    """待学习清单快照（全量覆盖式写 _queue.md）。"""
    try:
        d = learning_dir(out_dir)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        state_label = {"queued": "待学习", "learning": "学习中", "done": "已学完"}
        lines = [f"# 待学习清单快照（{stamp}）", ""]
        if videos:
            lines.append("| 状态 | 标题 |")
            lines.append("|---|---|")
            for v in videos:
                label = state_label.get(getattr(v, "learn_state", "") or "queued", "待学习")
                lines.append(f"| {label} | 《{(getattr(v, 'title', '') or '')[:40]}》 |")
        else:
            lines.append("（当前没有待学习视频）")
        (d / "_queue.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return True
    except Exception as exc:
        logger.warning("待学习清单快照写入失败（不阻断）：%s", exc)
        return False
