# -*- coding: utf-8 -*-
"""本地视频批量导入（2.9）：文件夹 → 自动转写 → 建身份证入知识库。

- 格式校验：mp4/mkv/webm/mov/avi（av 可解容器）
- 去重指纹：大小+时长（size_bytes + duration_ms 哈希）——同名不同内容不误判、
  同内容不同名不重复；指纹存 ai_extra.local_fp，重采不重建
- 进度复用 0.3/0.4 链路：CollectTask(type="local_import") + items_state 逐条明细
- platform 约定："local"（身份证序号 local:{fp16}）
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

ALLOWED_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi"}


def _fingerprint(path: Path) -> tuple[str, int, int]:
    """内容指纹：sha1(大小+前 1MB+后 1MB) → (fp16, size, duration_ms)。"""
    st = path.stat()
    size = st.st_size
    h = hashlib.sha1()
    h.update(str(size).encode())
    try:
        with open(path, "rb") as f:
            h.update(f.read(1048576))
            if size > 2097152:
                f.seek(-1048576, 2)
                h.update(f.read(1048576))
    except OSError:
        pass
    duration_ms = _probe_duration_ms(path)
    h.update(str(duration_ms).encode())
    return h.hexdigest()[:16], size, duration_ms


def _probe_duration_ms(path: Path) -> int:
    """av 探测时长（失败 0）。"""
    try:
        import av

        with av.open(str(path)) as c:
            if c.duration:
                return int(c.duration / 1000)
    except Exception:
        pass
    return 0


def scan_folder(folder: str | Path) -> list[dict]:
    """扫描目录（递归）返回本地视频清单（含指纹）。"""
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"目录不存在：{root}")
    out = []
    for f in sorted(root.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in ALLOWED_EXT:
            continue
        fp, size, dur = _fingerprint(f)
        out.append({"path": str(f), "name": f.name, "fp": fp,
                    "size": size, "duration_ms": dur})
    return out


def start_import(folder: str, ai_level: str = "basic") -> int:
    """启动后台导入任务（复用 CollectTask 进度链）。返回 task_id。

    扫描→逐条：指纹去重（已存在跳过）→ ASR 转写 → upsert 入库。
    """
    from app.extensions import db
    from app.models import CollectTask

    items = scan_folder(folder)
    if not items:
        raise ValueError("目录下没有可导入的视频文件（支持 mp4/mkv/webm/mov/avi）")
    task = CollectTask(user_id=1, type="local_import",
                       target_name=str(Path(folder).expanduser()),
                       status="running", total_count=len(items))
    db.session.add(task)
    db.session.commit()
    app_instance = __import__("app")._current_app

    def _worker(tid: int):
        with app_instance.app_context():
            _run(tid, items, ai_level)

    from app.utils import bg

    bg.submit(_worker, task.id)  # P3 修（20261119）：共享有界线程池
    return task.id


def _run(task_id: int, items: list[dict], ai_level: str) -> None:
    from datetime import datetime

    from app.adapters.base import RawVideo
    from app.extensions import db
    from app.models import CollectTask, VideoCard
    from app.services import asr, video_service

    task = db.session.get(CollectTask, task_id)
    mark = _marker(task)
    # 归属项目（看板可见）：复用「本地导入」项目
    from app.models import Project

    project = Project.query.filter_by(user_id=task.user_id, name="本地导入").first()
    if project is None:
        project = Project(user_id=task.user_id, name="本地导入", mode="manual")
        db.session.add(project)
        db.session.commit()
        # R4.2 b2：项目⇄分类温和同步——新建项目自动建同名一级分类（已存在复用）
        from app.services import folder_service

        folder_service.ensure_project_folder(project.name)
    try:
        for it in items:
            title = Path(it["name"]).stem
            mark(title, "parsing")
            try:
                # 指纹去重：已存在跳过（不重建）
                fp16 = it["fp"]
                exists = VideoCard.query.filter_by(
                    platform="local", aweme_id=fp16).first()
                if exists is not None:
                    mark(title, "done", note="已在库（同指纹），跳过")
                    task.progress += 1
                    db.session.commit()
                    continue
                transcript = asr.transcribe(Path(it["path"]), language=None)
                raw = RawVideo(
                    aweme_id=fp16,
                    title=title,
                    desc_text="",
                    author_nickname="本地导入",
                    sec_uid="",
                    video_url=f"file://{it['path']}",
                    subtitle_text=transcript or None,
                    subtitle_segments=list(getattr(transcript, "segments", []) or []),
                    duration_ms=it["duration_ms"] or None,
                    publish_time=datetime.fromtimestamp(Path(it["path"]).stat().st_mtime),
                    extra={"local_fp": fp16, "local_path": it["path"],
                           "size": it["size"]},
                )
                video_service.upsert_from_raw(
                    raw, user_id=task.user_id, project=project,
                    collects_name="本地导入", collects_id="",
                    ai_level=ai_level, platform="local")
                mark(title, "done")
            except Exception as exc:
                logger.warning("本地视频导入失败 %s：%s", title, exc)
                mark(title, "failed", error=str(exc)[:120])
            task.progress += 1
            db.session.commit()
        task.status = "success"
        task.finished_at = datetime.now()
        db.session.commit()
    except Exception as exc:
        logger.exception("本地导入任务异常 task=%s", task_id)
        task.status = "failed"
        task.last_error = str(exc)[:200]
        db.session.commit()
    finally:
        db.session.remove()


def _marker(task):
    """逐条状态记账（与 collector._mark_item 同语义，append-only）。"""
    from app.extensions import db
    from app.utils.errors import classify_error

    def mark(title: str, status: str, note: str = "", error: str = "") -> None:
        try:
            items = json.loads(task.items_state or "[]")
        except json.JSONDecodeError:
            items = []
        items.append({"title": title[:80], "status": status, "note": note,
                      "error": error, "category": classify_error(error) if error else ""})
        task.items_state = json.dumps(items, ensure_ascii=False)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()

    return mark
