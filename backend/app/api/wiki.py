# -*- coding: utf-8 -*-
"""
知识页 API（借鉴增强 A）

职责：分类知识页查看/生成/更新（对标有道云笔记「更新」按钮）。
"""
from __future__ import annotations

from flask import Blueprint, request

from app.services import audit_service, wiki_service
from app.utils.result import fail, ok

bp = Blueprint("wiki", __name__)


@bp.get("/folders/<int:folder_id>")
def get_wiki(folder_id: int):
    """查看知识页（不触发编译；无内容返回空结构）。"""
    wiki = wiki_service.get(folder_id)
    if wiki is None:
        return ok({"folder_id": folder_id, "content_md": "", "exists": False})
    data = wiki.to_dict()
    data["exists"] = True
    return ok(data)


@bp.post("/folders/<int:folder_id>/compile")
def compile_wiki(folder_id: int):
    """生成/更新知识页（视频集变化才实际重编译；force=1 强制）。"""
    force = str(request.args.get("force", "")) == "1"
    try:
        wiki = wiki_service.get_or_compile(folder_id, force=force)
    except LookupError as exc:
        return fail(str(exc), code=404)
    except ValueError as exc:
        return fail(str(exc))
    except Exception as exc:
        return fail(f"编译失败：{str(exc)[:120]}", code=1001)
    from app.utils.context import current_uid  # P3：审计口径补 user_id

    audit_service.log("wiki.compile", {"folder_id": folder_id, "force": force},
                      user_id=current_uid())
    data = wiki.to_dict()
    data["exists"] = True
    return ok(data, msg="知识页已更新")
