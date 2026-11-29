# -*- coding: utf-8 -*-
"""
导出下载 API

职责：导出文件下载（路径白名单校验防目录穿越，PRD：导出文件仅本人可下载）。
"""
from __future__ import annotations

from flask import Blueprint, send_from_directory
from flask_login import login_required

from app.utils.paths import safe_export_path
from app.utils.result import fail, ok

bp = Blueprint("export", __name__)


@bp.post("/reveal")
@login_required
def reveal_exports():
    """在资源管理器打开 exports 导出留档目录（报告建议15：留档此前不可被发现）。

    dry_run（测试用）：校验通过但不真开窗口——冒烟/自动化不再弹资源管理器。
    """
    import subprocess

    from flask import request

    import app.utils.paths as upaths

    upaths.EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    payload = request.get_json(silent=True) or {}
    if payload.get("dry_run"):
        return ok({"path": str(upaths.EXPORTS_DIR), "dry_run": True},
                  msg="（测试模式）路径校验通过，未实际打开")
    try:
        # creationflags 隐藏控制台窗口（与 folders.reveal 同款）
        subprocess.Popen(["explorer", str(upaths.EXPORTS_DIR)], creationflags=0x08000000)
    except OSError as exc:
        return fail(f"无法打开资源管理器：{exc}")
    return ok({"path": str(upaths.EXPORTS_DIR)}, msg="已在资源管理器中打开导出目录")


@bp.get("/download")
@login_required
def download():
    """下载导出文件。query: ?path=文件名（仅 exports/ 目录内合法）。"""
    from flask import request

    name = request.args.get("path") or ""
    target = safe_export_path(name)
    if target is None or not target.exists():
        return fail("文件不存在或路径非法", code=404)
    # P3 修（20261118）：此前只传 target.name（basename）——子目录文件 404/命中同名
    # 错文件；改传相对 EXPORTS_DIR 的真实相对路径（safe_export_path 已保证根内）
    import app.utils.paths as upaths

    try:
        rel = target.relative_to(upaths.EXPORTS_DIR)
    except ValueError:
        return fail("文件不存在或路径非法", code=404)
    return send_from_directory(str(upaths.EXPORTS_DIR), rel.as_posix(), as_attachment=True)


@bp.post("/ai-readable")
@login_required
def ai_readable():
    """AI 可读导出（2.10）：llms.txt + knowledge.jsonld 双格式 zip（agent 可直接读）。

    body 可带 {"project_id": n}（缺省=全库）。
    """
    from flask import request

    from app.services import export_service

    payload = request.get_json(silent=True) or {}
    project_id = payload.get("project_id")
    from app.api.common import int_param

    result = export_service.export_ai_readable(int_param(project_id) if project_id else None)
    return ok(result, msg=f"已导出 AI 可读包（{result['count']} 条身份证）："
                          f"llms.txt + knowledge.jsonld + 每条 .txt/.json 姊妹文件")


@bp.post("/library-md")
@login_required
def library_md():
    """知识库文件化全量导出（建议 4B）：身份证 → library/{分类}/*.md（Obsidian 兼容）。

    body 可带 {"limit": n}（缺省 0=全量）。返回 {"exported": N, "dir": 路径}。
    """
    from flask import request

    from app.services import library_export

    payload = request.get_json(silent=True) or {}
    limit = payload.get("limit") or 0
    if not isinstance(limit, int) or limit < 0:
        limit = 0  # 非法 limit 退化为全量（参数容错，不值得 400）
    result = library_export.export_all(limit=limit)
    return ok({"exported": result["exported"], "dir": result["dir"]},
              msg=f"已导出 {result['exported']} 条身份证 Markdown（垃圾跳过 "
                  f"{result['skipped_junk']}）→ {result['dir']}")
