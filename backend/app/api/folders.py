# -*- coding: utf-8 -*-
"""
分类文件夹 API

职责：树查询（含文件叶子）、新建、重命名、拖拽移动、合并、删除（回收站）、
     双向对账同步、差异清单处理、文件列表、回收站列表与还原
     （PRD 5.5 / AC-5.5-x + v6 双向同步改造）。
"""
from __future__ import annotations

from flask import Blueprint, request
from flask_login import current_user

from app.extensions import db
from app.services import audit_service, folder_service
from app.api.common import strict_json_payload
from app.utils.result import fail, ok

bp = Blueprint("folders", __name__)


@bp.get("/tree")
def tree():
    """完整分类树（嵌套，当前视图）。"""
    return ok(folder_service.get_tree())


@bp.get("/files-map")
def files_map():
    """全部正式分类 → 直接文件清单（树叶子节点一次性数据源，v6 场景6）。"""
    return ok(folder_service.files_map())


@bp.get("/paths")
def paths():
    """扁平路径列表（LLM 分类建议选择集、前端下拉）。"""
    return ok(folder_service.flat_paths())


@bp.post("")
def create():
    """新建分类。"""
    payload = strict_json_payload()
    pid = payload.get("parent_id")
    # 三轮扫漏 P3：parent_id 类型校验（非数字/不存在走 ValueError→400，不静默当根）
    if pid is not None:
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return fail("parent_id 必须是数字")
    try:
        folder = folder_service.create_folder(payload.get("name"), pid)
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("folder.create", {"path": folder.path}, user_id=current_user.id)
    return ok(folder.to_dict(), msg="分类已创建")


@bp.patch("/<int:folder_id>")
def rename_or_move(folder_id: int):
    """重命名（body.name）或拖拽移动（body.parent_id）。"""
    payload = strict_json_payload()
    try:
        if "name" in payload:
            folder = folder_service.rename_folder(folder_id, payload["name"])
        elif "parent_id" in payload:
            folder = folder_service.move_folder(folder_id, payload["parent_id"])
        else:
            return fail("请提供 name 或 parent_id")
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("folder.update", {"folder_id": folder_id}, user_id=current_user.id)
    return ok(folder.to_dict(), msg="已更新（知识库归属同步）")


@bp.post("/<int:folder_id>/merge")
def merge(folder_id: int):
    """合并到目标分类（视频/子分类/文件全部迁移；目标是源后代将被拒绝）。"""
    payload = strict_json_payload()
    target_id = payload.get("target_id")
    if not target_id:
        return fail("请选择合并目标分类")
    try:
        result = folder_service.merge_folder(folder_id, int(target_id))
    except ValueError as exc:
        return fail(str(exc))  # 含「不能合并到自身或其子分类」类非法目标（v6 BUG-1）
    audit_service.log("folder.merge", {"from": folder_id, "to": target_id}, user_id=current_user.id)
    return ok(result, msg=f"合并完成：迁移视频 {result['moved_videos']} 条、子分类 {result['moved_subfolders']} 个")


@bp.get("/<int:folder_id>/delete-preview")
def delete_preview(folder_id: int):
    """删除预览：将受影响的子分类/文件/视频数量（前端确认弹窗，v6 BUG-3）。"""
    try:
        return ok(folder_service.delete_preview(folder_id))
    except LookupError as exc:
        return fail(str(exc), code=404)


@bp.delete("/<int:folder_id>")
def delete(folder_id: int):
    """删除分类（级联）：磁盘目录进回收站 + 数据库软删，可还原。"""
    try:
        note = folder_service.delete_folder(folder_id)
    except LookupError as exc:
        return fail(str(exc), code=404)
    audit_service.log("folder.delete", {"folder_id": folder_id}, user_id=current_user.id)
    return ok(msg="分类已删除" + (f"（{note}）" if note else ""))


@bp.get("/<int:folder_id>/files")
def folder_files(folder_id: int):
    """右侧详情区：该分类目录下的直接文件清单（v6 场景6）。"""
    try:
        return ok(folder_service.list_folder_files(folder_id))
    except LookupError as exc:
        return fail(str(exc), code=404)


@bp.get("/<int:folder_id>/videos")
def folder_videos(folder_id: int):
    """分类→身份证卡片列表（R4.1 打通：此前只能看磁盘文件，看不到身份证）。

    ?include_children=1 含子分类（默认 1）；?kb_status=included 可过滤。
    """
    from app.models.folder import Folder
    from app.models.video import VideoCard
    from app.services.folder_service import subtree_like

    folder = db.session.get(Folder, folder_id)
    # P2-9~11（20261111）：归属校验统一——他人资源按「不存在」处理（404，隐藏存在性；
    # 与 test_folder_videos_scope_and_owner 既有契约一致）
    if folder is not None and getattr(folder, "user_id", current_user.id) != current_user.id:
        folder = None
    if folder is None or folder.is_deleted:
        return fail("分类不存在", code=404)
    if folder.user_id != current_user.id:
        return fail("分类不存在", code=404)  # 归属校验（P2-F，与越权加固口径一致）
    include_children = request.args.get("include_children", "1") != "0"
    ids = [folder.id]
    if include_children:
        subs = Folder.query.filter(
            Folder.user_id == folder.user_id,
            Folder.view_scope == folder.view_scope,  # P2-F：防 demo/real 树串
            Folder.is_deleted == 0,
            Folder.path.like(subtree_like(folder.path), escape="\\"),
        ).all()
        ids.extend(f.id for f in subs)
    q = VideoCard.query.filter(VideoCard.is_note == 0).filter(
        VideoCard.folder_id.in_(ids),
        VideoCard.deleted_at.is_(None),
        VideoCard.user_id == current_user.id,
    )
    kb = request.args.get("kb_status")
    if kb in ("excluded", "pending", "included"):
        q = q.filter(VideoCard.kb_status == kb)
    total = q.count()  # P2-6：真实总数（非 200 截断数）
    items = [v.to_dict(with_ai=False) for v in q.order_by(VideoCard.id.desc()).limit(200).all()]
    return ok({"items": items, "total": total, "folder": folder.to_dict()})


# ---- 回收站（v6 BUG-3）----


@bp.post("/purge-deleted")
def purge_deleted():
    """清理历史软删记录（无回收站去向的旧数据行；回收站数据保留）。"""
    result = folder_service.purge_deleted_folders()
    audit_service.log("folder.purge_deleted", result, user_id=current_user.id)
    return ok(result, msg=f"已清理 {result['purged']} 条历史软删记录"
                          f"（解除 {result['unlinked_videos']} 条视频引用）")


@bp.get("/trash")
def trash_list():
    """回收站列表（可还原的已删分类）。"""
    return ok(folder_service.list_trash())


@bp.post("/<int:folder_id>/restore")
def restore(folder_id: int):
    """从回收站一键还原（磁盘搬回原位 + 数据库恢复）。"""
    try:
        folder = folder_service.restore_folder(folder_id)
    except LookupError as exc:
        return fail(str(exc), code=404)
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("folder.restore", {"folder_id": folder_id}, user_id=current_user.id)
    return ok(folder.to_dict(), msg=f"已还原：{folder.path}")


# ---- 双向对账同步（v6 重点）----


@bp.post("/sync-disk")
def sync_disk():
    """双向对账（只补不删）：

    磁盘有库无 → 导入分类（含所有格式文件计入展示）；
    库有盘无 → 补建目录；删除类差异只列清单由用户逐项处理。
    """
    from app.services import mode_service

    if mode_service.is_demo_mode():
        return fail("演示模式不操作磁盘——请切换到「正式模式」后再同步", code=403)
    report = folder_service.sync_disk_library()
    audit_service.log("folder.sync_disk", {
        "imported": len(report["imported_folders"]),
        "files": report["imported_files"],
        "created": len(report["created_dirs"]),
        "diffs": len(report["diffs"]),
    }, user_id=current_user.id)
    parts = []
    if report["imported_folders"]:
        parts.append(f"从磁盘导入分类 {len(report['imported_folders'])} 个（含文件 {report['imported_files']} 个）")
    if report["created_dirs"]:
        parts.append(f"补建磁盘目录 {len(report['created_dirs'])} 个")
    if report["diffs"]:
        parts.append(f"发现 {len(report['diffs'])} 条待确认差异")
    summary = "；".join(parts) if parts else "磁盘与分类树已一致，无需改动"
    return ok(report, msg=summary)


@bp.post("/resolve-diff")
def resolve_diff():
    """差异清单逐项处理（v6：只补不删原则下的用户决策入口）。

    body: {"kind": "soft_left"|"invalid_dir"|"create_failed", "path": "...",
           "action": "import"|"trash"|"ignore"}
    import = 把该磁盘目录（含子层）导入为正式分类；
    trash  = 移入回收站（绝不物理删除）；ignore = 不处理。
    """
    payload = strict_json_payload()
    path = (payload.get("path") or "").strip()
    action = (payload.get("action") or "").strip()
    if not path:
        return fail("缺少 path")
    if action not in ("import", "trash", "ignore"):
        return fail("action 仅支持 import / trash / ignore")
    if action == "ignore":
        return ok({"ignored": True}, msg="已忽略（下次同步仍会出现在差异清单）")
    try:
        if action == "import":
            created = folder_service.import_subtree(path)
            audit_service.log("folder.resolve_diff", {"path": path, "action": action},
                              user_id=current_user.id)
            return ok({"imported": created},
                      msg=f"已导入 {len(created)} 个分类（含子目录）" if created else "该目录已全部在库中")
        trash_rel = folder_service.trash_disk_dir(path)
    except ValueError as exc:
        return fail(str(exc))
    audit_service.log("folder.resolve_diff", {"path": path, "action": action},
                      user_id=current_user.id)
    return ok({"trashed_to": trash_rel}, msg=f"已移入回收站：{trash_rel}")


@bp.get("/checkup/estimate")
def checkup_estimate():
    """分类体检 token 预估（执行前给用户成本预警）。"""
    from app.services import folder_checkup

    inputs = folder_checkup.build_input()
    return ok({"estimate_tokens": folder_checkup.estimate_tokens(inputs)})


@bp.post("/checkup")
def checkup():
    """执行分类体检（AI 分析分类合理性，耗 token——用户主动触发）。"""
    from app.services import folder_checkup
    from app.utils.result import ApiError

    try:
        return ok(folder_checkup.run_checkup(), msg="体检完成")
    except Exception as exc:
        code = getattr(exc, "code", 1001)
        return fail(str(exc), code=code if isinstance(code, int) else 1001)


@bp.post("/checkup/apply")
def checkup_apply():
    """采纳体检建议（改分类/合并）。"""
    from app.services import folder_checkup

    payload = strict_json_payload()
    result = payload.get("result") or {}
    try:
        applied = folder_checkup.apply_checkup(
            result,
            apply_ids=payload.get("apply_ids"),
            apply_merges=bool(payload.get("apply_merges")),
        )
    except (ValueError, OSError) as exc:
        return fail(str(exc))
    audit_service.log("folder.checkup_apply", applied, user_id=current_user.id)
    return ok(applied, msg=f"已采纳 {applied['applied']} 条分类调整、{applied['merged']} 条合并")


@bp.post("/<int:folder_id>/reveal")
def reveal(folder_id: int):
    """在 Windows 资源管理器中打开该分类的实体目录。

    v4 条3：演示模式不建目录不打开（纯演示视图）。
    dry_run（测试用）：校验通过但不真开窗口——冒烟/自动化测试不再弹资源管理器。
    """
    import subprocess

    from app.extensions import db as _db
    from app.models import Folder
    from app.services import mode_service

    payload = strict_json_payload()
    folder = _db.session.get(Folder, folder_id)
    if folder is not None and getattr(folder, "user_id", current_user.id) != current_user.id:
        folder = None  # P2-9~11：他人资源=不存在（404 语义）
    if folder is None:
        return fail("分类不存在", code=404)
    if (folder.view_scope or "real") != "real":
        return fail("演示树分类不创建本地目录——切换到「正式模式」操作真实目录", code=403)
    if mode_service.is_demo_mode():
        return fail("演示模式不创建本地目录——切换到「正式模式」后分类会真实创建实体文件夹", code=403)
    # 确保实体目录存在（旧数据兼容：首次点开即补建）
    folder_service.sync_disk_folder(folder)
    try:
        # resolve + 前缀校验：存量 path 若已被污染（逃逸出 library 根）则拒绝打开
        target = folder_service.safe_library_path(folder.path)
    except ValueError as exc:
        return fail(str(exc), code=400)
    if payload.get("dry_run"):
        return ok({"path": str(target), "dry_run": True}, msg="（测试模式）路径校验通过，未实际打开")
    try:
        subprocess.Popen(["explorer", str(target)], creationflags=0x08000000)
    except OSError as exc:
        return fail(f"无法打开资源管理器：{str(exc)[:80]}")
    return ok({"path": str(target)}, msg="已在资源管理器中打开")
