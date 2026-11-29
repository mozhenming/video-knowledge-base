"""
全库向量重建服务（第一轮 B 组：一键重建）

职责：
1. 后台线程循环调用 video_service.rebuild_vectors(video_id)（只 import 不改它）逐条重建
2. 维度迁移：目标维度与 vec_chunks 表维度不一致时先 DROP 旧向量表、按新维度重建
   （换模型后维度不一致也能重建成功；FTS 表独立不动，重建过程逐条重写）
3. 防抖：同一时间只允许一个重建任务（重复调用返回进行中状态）
4. 进度：总条数/完成数/失败数/当前视频/起止时间（GET /api/settings/rebuild-progress 轮询）

跳过规则（防破坏既有语义）：
- kb_status=excluded（用户移出知识库——重建不能把它拉回来）
- knowledge_state=junk（junk 清向量是正确状态，重建不能把向量建回来）
"""
from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger(__name__)

_state_lock = threading.Lock()
_state: dict = {
    "running": False,
    "total": 0,
    "done": 0,
    "failed": 0,
    "skipped": 0,
    "current_id": None,
    "current_title": "",
    "message": "",
    "started_at": "",
    "finished_at": "",
    "errors": [],  # 失败明细（最多留 20 条）
}


def _compat(snap: dict) -> dict:
    """补 status/percent/finished 兼容字段（前端进度条契约，收轮协调）。

    status：idle=未开始 / running=进行中 / done=完成无失败 / failed=完成有失败；
    percent：done 占总数百分比（done 含失败数；总数 0 时 done=100，其余 0）。
    """
    total = snap.get("total") or 0
    # done 已含失败数（worker 每条都计 done），skipped 不在 total 里——分子只取 done
    finished_n = snap.get("done") or 0
    if snap.get("running"):
        snap["status"] = "running"
    elif snap.get("finished_at"):
        aborted = "异常终止" in (snap.get("message") or "")
        snap["status"] = "failed" if ((snap.get("failed") or 0) > 0 or aborted) else "done"
    else:
        snap["status"] = "idle"
    snap["finished"] = bool(snap.get("finished_at"))
    snap["percent"] = round(finished_n * 100 / total) if total else (
        100 if snap["status"] == "done" else 0)
    return snap


def get_progress() -> dict:
    """当前重建进度快照（API 轮询用，含 status/percent/finished 兼容字段）。"""
    with _state_lock:
        snap = {k: (list(v) if isinstance(v, list) else v) for k, v in _state.items()}
    return _compat(snap)


def start_rebuild(app_instance=None, scope: str = "kb", project_id: int | None = None) -> dict:
    """启动向量重建（防抖）。

    scope（BUG-6 修 20261129 拍板：重建弹窗单选两档）：
      kb（默认）= 仅知识库向量库（已入知识库的身份证，跳过 excluded/junk）
      all       = 身份证+知识库向量库（知识库同 kb 口径 + identity_vec 全量刷新）
      project   = 单项目重建
    参数：app_instance — Flask app（API 层缺省自动取 current_app）。
    返回：进度状态 dict（含 msg 说明）。
    """
    import time as _time

    with _state_lock:
        if _state["running"]:
            return _compat(dict(_state, msg="重建任务进行中，请等待完成（勿重复启动）"))
        _state.update(
            running=True, total=0, done=0, failed=0, skipped=0,
            current_id=None, current_title="",
            message="正在准备重建...", started_at=_time.strftime("%Y-%m-%d %H:%M:%S"),
            finished_at="", errors=[],
        )
    if app_instance is None:
        from flask import current_app

        app_instance = current_app._get_current_object()
    threading.Thread(target=_worker, args=(app_instance, scope, project_id), daemon=True,
                     name="rebuild-vectors").start()
    scope_msg = {
        "project": f"项目 #{project_id} 向量重建已开始",
        "all": "身份证+知识库全量重建已开始",
    }.get(scope, "知识库向量重建已开始")
    return _compat(dict(_state, msg=scope_msg + "（后台运行，可稍后查看进度）"))


def _finish(message: str) -> None:
    with _state_lock:
        _state.update(running=False, message=message,
                      finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))


def _ensure_vector_table(dims: int | None) -> str:
    """维度迁移：vec_chunks 实际维度与目标不一致时清表重建。返回中文说明（无迁移为空串）。"""
    from app.services import model_scan, vector_store

    if not dims:
        return ""
    current = model_scan.vector_table_dims()
    if current is None or current == dims:
        return ""
    logger.info("向量表维度迁移：%s → %s（清空旧向量重建）", current, dims)
    with vector_store.vec_conn() as conn:
        conn.execute("DROP TABLE IF EXISTS vec_chunks")
        # 审核修（🔴）：identity_vec 跟随 vec_chunks 维度——迁移时必须同掉，
        # 否则换模型后身份向量维度错配写入必败且重建修不好（死循环）
        conn.execute("DROP TABLE IF EXISTS identity_vec")
        conn.commit()
    vector_store.init_vector_tables(dims)
    return f"向量表维度已迁移（{current} → {dims}）"


def _worker(app_instance, scope: str = "kb", project_id: int | None = None) -> None:
    from app.models import VideoCard
    from app.services import model_scan, video_service

    try:
        with app_instance.app_context():
            from app.extensions import db

            # 可重建范围：全部身份证（跳过移出知识库/junk 的）
            # L9/EM-5 口径对齐：排除演示与软删（与 stats_service v_base 同口径——此前
            # 全量重建会把演示/软删视频也建向量，破坏演示隔离并虚增「待向量化」计数）
            q = db.session.query(VideoCard.id, VideoCard.title, VideoCard.kb_status,
                                 VideoCard.knowledge_state).filter(
                VideoCard.user_id == 1,
                VideoCard.deleted_at.is_(None),
                VideoCard.is_demo.isnot(True),
            )
            if scope == "project" and project_id:
                q = q.filter(VideoCard.project_id == project_id)
            rows = q.all()
            targets = [r for r in rows
                       if r.kb_status != "excluded" and (r.knowledge_state or "normal") != "junk"]
            # 复审修（🔴）：项目口径同样排除 excluded——旧版纳入后组合击穿「移出知识库」：
            # index_video 保留 excluded 状态但向量照写+检索层不看 kb_status=excluded 视频
            # 重新可被问答检索（状态与可检索性劈叉，_purge_vectors 承诺落空）。
            # 「项目重建=显式拉入」语义如需恢复，走知识库状态显式加入（set_kb_status）。
            skipped = len(rows) - len(targets)
            with _state_lock:
                _state.update(total=len(targets), skipped=skipped,
                              message=f"共 {len(targets)} 条待重建"
                                      + (f"（跳过 {skipped} 条移出知识库/垃圾标记）" if skipped else ""))
            # 维度迁移（换模型/改 emb_dims 后第一次重建时触发）。
            # 目标维度以「真实模型输出」为准：探针实测优先于 emb_dims 设置——
            # 全量测试教训：设置缺 emb_dims 时按默认 1536 建表，真实 bge-m3 出 1024 维
            # → 逐条写入维度不匹配全失败。探针失败才回退设置值。
            target_dims = model_scan.target_dims()
            try:
                from app.services import llm_client

                probe = llm_client.embed(["维度探针"])
                if probe and probe[0]:
                    real = len(probe[0])
                    if target_dims and real != target_dims:
                        logger.warning("emb_dims 设置（%s）与模型实际输出（%s）不一致，以实测为准",
                                       target_dims, real)
                    target_dims = real
            except Exception as exc:
                logger.warning("维度探针失败，回退 emb_dims 设置值 %s：%s", target_dims, exc)
            migrate_msg = _ensure_vector_table(target_dims)
            if migrate_msg:
                with _state_lock:
                    _state["message"] = migrate_msg

            for vid, title, _kb, _ks in targets:
                with _state_lock:
                    _state.update(current_id=vid, current_title=(title or "")[:40],
                                  message=f"重建中：{(title or '')[:30]}")
                try:
                    # 2026-11 实测：与批量入库并发时 SQLite 锁冲突（database is locked）
                    # 会把整轮重建顶死——单条重建对锁冲突退避重试，扛过并发写入窗口
                    info = None
                    for attempt in range(4):
                        try:
                            info = video_service.rebuild_vectors(vid)
                            break
                        except Exception as exc:
                            if "locked" in str(exc).lower() and attempt < 3:
                                logger.info("向量重建遇库锁（与入库并发），%ss 后重试 video=%s",
                                            3 * (attempt + 1), vid)
                                time.sleep(3 * (attempt + 1))
                                continue
                            raise
                    bad = int(info.get("vector_failed") or 0)
                    # L1 状态机闭合：重建成功且 kb_status=pending 的推进为 included
                    # （向量已建即可被检索——此前 pending 永远停在「待向量化」，stats 与实际脱节）
                    if not bad:
                        vid_row = db.session.get(VideoCard, vid)
                        if vid_row is not None and vid_row.kb_status == "pending":
                            vid_row.kb_status = "included"
                            db.session.commit()
                    # N16 身份证物理分库：重建轮同步刷新 identity 向量（干净素材）
                    try:
                        from app.services.identity_retriever import index_identity

                        _iv = db.session.get(VideoCard, vid)
                        if _iv is not None:
                            index_identity(_iv)
                            db.session.commit()
                    except Exception:
                        logger.warning("身份证向量索引失败（降级继续）vid=%s", vid, exc_info=True)
                    with _state_lock:
                        _state["done"] += 1
                        if bad:
                            _state["failed"] += 1
                            if len(_state["errors"]) < 20:
                                _state["errors"].append(f"视频 #{vid} 有 {bad} 个片段向量写入失败")
                except Exception as exc:
                    # R3 会话隔离：单条失败可能已把 SQLAlchemy 会话打成 rolled-back 态
                    # （flush 失败连锁，2026-11-09 实测整轮异常终止）——先回滚再继续后续
                    try:
                        db.session.rollback()
                    except Exception as exc2:
                        logger.debug("会话回滚失败（忽略）：%s", exc2)
                    logger.warning("重建向量失败 video=%s：%s", vid, exc, exc_info=True)
                    with _state_lock:
                        _state["done"] += 1
                        _state["failed"] += 1
                        if len(_state["errors"]) < 20:
                            _state["errors"].append(f"视频 #{vid}：{str(exc)[:80]}")

            # 建档元数据落盘（need_rebuild 检测基准）
            tier, _label, _hint = model_scan.retrieval_tier()
            target = model_scan.current_embedding_target()
            model_scan.write_vector_meta(
                model=target.get("name") or "",
                dims=target_dims,
                tier=tier,
                total=len(targets),
                failed=_state["failed"],
            )
            done_n = _state["done"]
            failed_n = _state["failed"]
            # BUG-6 修（20261129 拍板）：完成提示明细式——跳过=按设计与失败=需处理两态分清
            _finish(f"重建完成：成功 {done_n - failed_n}/{len(targets)}，"
                    f"失败 {failed_n}" + ("（需处理：可再次重建重试）" if failed_n else "")
                    + (f"；跳过 {skipped} 条（移出知识库/垃圾标记，按设计不重建）" if skipped else ""))
            # BUG-6：scope=all 时全量刷新身份证库（含未入库卡——identity 素材干净
            # 与 kb_status 无关，reindex_all 幂等覆盖）
            if scope == "all":
                try:
                    from app.services import identity_retriever

                    _ir = identity_retriever.reindex_all()
                    with _state_lock:
                        _state["message"] = _state["message"] + (
                            f"；身份证库已全量刷新（成功 {_ir.get('ok', 0)}"
                            f"/{_ir.get('total', 0)}，失败 {_ir.get('failed', 0)}）")
                except Exception as exc:
                    logger.warning("身份证库全量刷新失败（不影响知识库重建）：%s", exc, exc_info=True)
                    with _state_lock:
                        _state["message"] = _state["message"] + "；身份证库刷新失败（可单独重试）"
    except Exception as exc:
        logger.exception("全库向量重建异常终止")
        try:
            from app.extensions import db as _db

            _db.session.rollback()
        except Exception as exc2:
            logger.debug("会话回滚失败（忽略）：%s", exc2)
        _finish(f"重建异常终止：{str(exc)[:120]}")
