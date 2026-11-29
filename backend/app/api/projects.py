# -*- coding: utf-8 -*-
"""
项目 API（项目管理文档看板）

职责：项目列表/详情/主题项目创建、看板视频卡片分页与本地筛选、
     导出 Word/Excel（PRD 5.3 / AC-5.3-x）、删除项目（条目16 级联）。
本地筛选：关键词/分类/标签/作者/状态（SQLite 本地查询，不依赖外网）。
"""
from __future__ import annotations

import logging

from flask import Blueprint, request
from flask_login import current_user

from app.extensions import db
from app.models import Project, VideoCard
from app.services import export_service
from app.api.common import strict_json_payload
from app.utils.result import fail, ok

logger = logging.getLogger(__name__)

bp = Blueprint("projects", __name__)


@bp.get("")
def list_projects():
    """项目列表（看板入口）。正式模式默认隐藏演示资料（?include_demo=1 显示）。"""
    from app.services import mode_service

    query = Project.query.filter_by(user_id=current_user.id)
    if not mode_service.want_include_demo():
        query = query.filter(db.or_(Project.is_demo.is_(None), Project.is_demo == 0))
    projects = query.order_by(Project.id.desc()).all()
    data = []
    for p in projects:
        d = p.to_dict()
        # 项目健康状态：统计失效视频占比（看板顶部健康状态要素）
        total = VideoCard.query.filter_by(project_id=p.id).count()
        invalid = VideoCard.query.filter(
            VideoCard.project_id == p.id, VideoCard.status.in_(["invalid", "private", "removed"])
        ).count()
        # P1-2（20261111）：video_count 用实时计数覆盖——Project 冗余列不随导入更新
        # （实测 6 条视频的项目列存 0），UI/API 口径不一致
        d["video_count"] = total
        d["health"] = {
            "total": total,
            "invalid": invalid,
            "ok": total - invalid,
            "status": "异常" if invalid else "正常",
        }
        data.append(d)
    return ok(data)


@bp.post("")
def create_theme_project():
    """手动新建主题项目（PRD 5.3：把多个来源视频归集到同一主题）。"""
    payload = strict_json_payload()
    name = (payload.get("name") or "").strip()
    if not name:
        return fail("项目名称不能为空")
    project = Project(
        user_id=current_user.id,
        name=name,
        mode="theme",
        note=payload.get("note") or "",
        status="draft",
    )
    db.session.add(project)
    db.session.commit()
    # R4.2 b2：项目⇄分类温和同步——建项目自动建同名一级分类（已存在则复用）
    from app.services import folder_service

    folder_service.ensure_project_folder(name)
    return ok(project.to_dict(), msg="主题项目已创建")


def _same_name_folder_info(project: Project) -> dict | None:
    """R4.2 b2：同名一级分类提示信息（删项目时分类保留，不自动删分类）。

    返回 {"name", "video_count"}——video_count 为分类子树下**不属于本项目**的
    未删身份证数（这些随分类保留；项目内视频随项目级联删除）；
    无同名一级分类返回 None。
    """
    from app.models import Folder
    from app.services import folder_service
    from app.services.folder_service import subtree_like

    name = (project.name or "").strip()
    if not name:
        return None
    folder = Folder.query.filter_by(
        user_id=project.user_id, path=name, is_deleted=0,
        view_scope=folder_service.current_scope(),
    ).first()
    if folder is None:
        return None
    ids = [folder.id] + [
        f.id for f in Folder.query.filter(
            Folder.user_id == project.user_id,  # P2-7：归属+视图域过滤（与 P2-F 口径一致）
            Folder.view_scope == folder.view_scope,
            Folder.path.like(subtree_like(folder.path), escape="\\"), Folder.is_deleted == 0
        ).all()
    ]
    keep = VideoCard.query.filter(
        VideoCard.user_id == project.user_id,
        VideoCard.folder_id.in_(ids),
        VideoCard.deleted_at.is_(None),
        db.or_(VideoCard.project_id.is_(None), VideoCard.project_id != project.id),
    ).count()
    return {"name": folder.name, "video_count": keep}


@bp.get("/<int:project_id>")
def detail(project_id: int):
    """项目详情（看板顶部信息）。R4.2 b2：附同名分类提示（删除确认弹窗文案用）。"""
    project = _owned(project_id)
    if project is None:
        return fail("项目不存在", code=404)
    data = project.to_dict()
    data["same_name_folder"] = _same_name_folder_info(project)
    return ok(data)


@bp.get("/<int:project_id>/videos")
def project_videos(project_id: int):
    """项目内视频卡片分页 + 本地筛选（AC-5.3-2）。

    query: page, page_size, q（关键词）, folder_id, tag, author, status
    """
    project = _owned(project_id)
    if project is None:
        return fail("项目不存在", code=404)
    page = max(1, request.args.get("page", 1, type=int))
    page_size = min(100, max(1, request.args.get("page_size", 24, type=int)))

    query = VideoCard.query.filter_by(project_id=project_id)
    q = (request.args.get("q") or "").strip()

    def _like_kw(s: str) -> str:
        # P2-G：用户关键词的 %/_ 转义（搜「PS_基础」不误命中「PSx基础」）
        esc = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{esc}%"

    search_mode = (request.args.get("search_mode") or "keyword").strip()
    fuzzy_order: list[int] = []
    cross_hits: list[dict] = []  # BUG-9：跨项目召回（折叠区展示，拍板二批⑤）
    if q and search_mode == "fuzzy":
        # BUG-9 修（20261129）：看板模糊档改接 identity_vec（全量身份证库，含未入库）
        # ——旧接 rag_retriever（vec_chunks）只有已入库视频有 chunk，未入库必然搜不到，
        # 与关键词档（LIKE 全部）结果不一致（拍板二批④）。本视频卡：先搜后滤，不混入。
        from app.services import identity_retriever

        matches = identity_retriever.identity_search(q, top_k=40)
        vid_set = {r[0] for r in query.with_entities(VideoCard.id).all()}
        seen: set[int] = set()
        seen_cross: set[int] = set()
        for m in matches:
            vid = m.get("video_id")
            if vid is None:
                continue
            if vid in vid_set:
                if vid not in seen:
                    seen.add(vid)
                    fuzzy_order.append(vid)
            elif vid not in seen_cross:
                seen_cross.add(vid)
                cv = db.session.get(VideoCard, vid)
                cross_hits.append({
                    "video_id": vid,
                    "title": (m.get("title") or "")[:60],
                    "author": (m.get("author") or "")[:30],
                    "snippet": (m.get("content") or "")[:120],
                    # 拍板二批⑤：折叠区标注来源项目——带 project 信息供前端跳转
                    "project_id": cv.project_id if cv else None,
                    "in_kb": bool(cv and cv.kb_status == "included"),
                    "in_this": False,
                })
        if fuzzy_order:
            query = query.filter(VideoCard.id.in_(fuzzy_order))
            # 后续 LIKE 筛选跳过（模糊模式按语义命中，不做字面过滤）
    elif q:
        like = _like_kw(q)
        # 20261127 OBS-001 结案补修：原只搜标题/简介/摘要/关键词——按 BV 号（aweme_id）
        # 或视频链接搜必然 0 命中（当时「主视频丢失」误判的根因）。ID/链接同为用户
        # 复制粘贴的高频检索串，补进 OR。
        query = query.filter(
            db.or_(VideoCard.title.like(like, escape="\\"),
                   VideoCard.desc_text.like(like, escape="\\"),
                   VideoCard.ai_summary.like(like, escape="\\"),
                   VideoCard.ai_keywords.like(like, escape="\\"),
                   VideoCard.aweme_id.like(like, escape="\\"),
                   VideoCard.video_url.like(like, escape="\\"))
        )
    folder_id = request.args.get("folder_id", type=int)
    if folder_id:
        query = query.filter_by(folder_id=folder_id)
    author = (request.args.get("author") or "").strip()
    if author:
        query = query.filter(
            VideoCard.author_nickname.like(_like_kw(author), escape="\\"))
    status = (request.args.get("status") or "").strip()
    if status:
        query = query.filter_by(status=status)
    tag = (request.args.get("tag") or "").strip()
    if tag:
        query = query.join(VideoCard.tags).filter_by(tag=tag)
    # 1.3 知识生命周期筛选（normal/junk/stale）与 1.2 发布时间排序
    kstate = (request.args.get("knowledge_state") or "").strip()
    if kstate in ("normal", "junk", "stale"):
        query = query.filter_by(knowledge_state=kstate)
    # R4.4 P2-10：只看待确认分类（folder_status==pending 且已有分类建议——
    # 无建议的待定卡没有可确认对象，一并滤掉）
    if request.args.get("only_pending") in ("1", "true"):
        query = query.filter(
            VideoCard.folder_status == "pending",
            VideoCard.folder_suggest_id.isnot(None),
        )
    # BUG-8 修（20261129）：入库状态筛选（拍板二批①）+ 只看已收藏（⭐）
    # kb_status=included 已入库 / not_included 未入库（pending+excluded+未设定）
    kb_filter = (request.args.get("kb_status") or "").strip()
    if kb_filter == "included":
        query = query.filter(VideoCard.kb_status == "included")
    elif kb_filter == "not_included":
        query = query.filter(VideoCard.kb_status != "included")
    if (request.args.get("starred") or "").strip() in ("1", "true"):
        query = query.filter(VideoCard.starred.is_(True))  # Boolean 列 is_ 防 None 语义坑
    sort = (request.args.get("sort") or "").strip()
    order = {
        "publish_desc": VideoCard.publish_time.desc().nullslast(),
        "publish_asc": VideoCard.publish_time.asc().nullslast(),
    }.get(sort, VideoCard.id.desc())

    total = query.count()
    if fuzzy_order:
        # v1.8.0 条 5：模糊模式按语义相关度排序（内存分页，命中全集）
        order_map = {vid: i for i, vid in enumerate(fuzzy_order)}
        items_all = query.all()
        items_all.sort(key=lambda c: order_map.get(c.id, 10 ** 9))
        total = len(items_all)
        items = items_all[(page - 1) * page_size: (page - 1) * page_size + page_size]
    else:
        items = (
            query.order_by(order).offset((page - 1) * page_size).limit(page_size).all()
        )
    return ok(
        {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": [v.to_dict() for v in items],
            # BUG-9：模糊档跨项目召回（前端折叠区展示，默认折叠）
            "cross_hits": cross_hits if (q and search_mode == "fuzzy") else [],
        }
    )


@bp.post("/<int:project_id>/rebuild-vectors")
def project_rebuild_vectors(project_id: int):
    """重建本项目向量（v1.8.0 条 5：项目详情入口，不跳设置页）。"""
    from app.services import rebuild_service

    project = _owned(project_id)
    if project is None:
        return fail("项目不存在", code=404)
    st = rebuild_service.start_rebuild(scope="project", project_id=project_id)
    from app.services import audit_service

    audit_service.log("projects.rebuild_vectors", {"project_id": project_id},
                      user_id=current_user.id)
    return ok(st, msg=st.get("msg", "本项目向量重建已开始"))


@bp.post("/<int:project_id>/export")
def export(project_id: int):
    """导出项目管理文档（Word/Excel，字段与看板一致 AC-5.3-3）。"""
    project = _owned(project_id)
    if project is None:
        return fail("项目不存在", code=404)
    payload = strict_json_payload()
    fmt = payload.get("format", "xlsx")  # xlsx 默认（PRD 6.5：Excel 便于排序筛选）
    if fmt not in ("xlsx", "docx"):
        return fail("格式仅支持 xlsx 或 docx")
    result = export_service.export_project(project, fmt)
    return ok(result, msg="导出成功")


def _owned(project_id: int) -> Project | None:
    """越权防护：仅当前用户项目。"""
    p = db.session.get(Project, project_id)
    return p if p and p.user_id == current_user.id else None


@bp.delete("/<int:project_id>")
def delete_project(project_id: int):
    """条目16：删除项目（级联——逐条删视频看向量/图谱/本地文件，再删项目记录）。

    逐条调用既有 video_service.delete_video()（软删+向量/FTS/图谱/本地文件联动，
    只调用不改它）；单条失败不阻断其余条目；操作写审计日志。
    """
    from app.services import audit_service, video_service

    project = _owned(project_id)
    if project is None:
        return fail("项目不存在", code=404)
    name = project.name
    # R4.2 b2：同名分类提示（分类保留不自动删；计数=分类下不属于本项目的身份证）
    same_folder = _same_name_folder_info(project)
    video_ids = [v.id for v in VideoCard.query.filter_by(project_id=project_id).all()]
    deleted = 0
    for vid in video_ids:
        try:
            if video_service.delete_video(vid):
                deleted += 1
        except Exception as exc:
            # 可观测：单条失败继续删其余条目（delete_video 自身已联动向量/图谱/文件）
            logger.warning("删除项目 %s 时视频 %s 删除失败（继续其余条目）：%s", project_id, vid, exc)
    # 采集任务不再指向已删项目（防悬挂引用；任务历史行保留可审计）
    from app.models import CollectTask

    CollectTask.query.filter_by(project_id=project_id).update({"project_id": None})
    db.session.delete(project)
    db.session.commit()
    audit_service.log(
        "project.delete",
        {"project_id": project_id, "name": name, "video_count": deleted},
        user_id=current_user.id,
    )
    msg = f"项目「{name}」已删除（级联清理 {deleted} 条视频及对应向量/图谱/本地文件）"
    if same_folder:
        msg += f"；同名分类「{same_folder['name']}」已保留（内含 {same_folder['video_count']} 条身份证不随项目删除）"
    return ok(
        {"deleted_videos": deleted, "same_name_folder": same_folder},
        msg=msg,
    )
