# -*- coding: utf-8 -*-
"""
导出服务

职责：项目管理文档导出 Word（封面可见，便于阅读）/ Excel（一行一片，便于筛选），
     搜索对比结果导出，学习笔记导出（PRD 5.3/6.5）。
安全：导出文件落 exports/ 目录，下载接口经 safe_export_path 校验（仅本人可下载）。
"""
from __future__ import annotations

import logging
from datetime import datetime

from app.models import Project, VideoCard
from app.utils.paths import export_path, sanitize_filename

logger = logging.getLogger(__name__)


def _stamp() -> str:
    """文件名时间戳。"""
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def export_project(project: Project, fmt: str) -> dict:
    """导出项目全部视频（字段与看板一致、数量一致，AC-5.3-3）。

    返回：{"filename", "download_url", "count"}
    """
    videos = (
        VideoCard.query.filter_by(project_id=project.id).order_by(VideoCard.id).all()
    )
    if fmt == "xlsx":
        return _project_xlsx(project, videos)
    return _project_docx(project, videos)


def _safe_cell(v) -> str:
    """N4 修复（CWE-1236 Excel 公式注入）：文本单元格以 =+-@ 开头时前置单引号，
    防 `=HYPERLINK(...)` 类公式在打开 xlsx 时被 Excel 执行（标题/摘要来自第三方平台）。"""
    s = str(v) if v is not None else ""
    if s[:1] in ("=", "+", "-", "@"):
        return "'" + s
    return s


def _project_xlsx(project: Project, videos: list[VideoCard]) -> dict:
    """Excel：一行一片。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "视频清单"
    headers = [
        "序号", "标题/文案", "作者", "关键词", "AI摘要", "分类", "标签", "状态",
        "点赞", "收藏", "评论", "时长(秒)", "发布时间", "链接",
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for i, v in enumerate(videos, start=1):
        ws.append(
            [
                i,
                _safe_cell(v.title),
                _safe_cell(v.author_nickname),
                _safe_cell("、".join(v.keywords_list)),
                _safe_cell(v.ai_summary),
                _safe_cell(v.folder.path if v.folder else ""),
                _safe_cell("、".join(t.tag for t in v.tags)),
                _safe_cell(v.status),
                v.digg_count,
                v.collect_count,
                v.comment_count,
                round((v.duration_ms or 0) / 1000),
                _safe_cell(v.publish_time.strftime("%Y-%m-%d %H:%M") if v.publish_time else ""),
                _safe_cell(v.video_url),
            ]
        )
    # 列宽自适应（简单按表头估算）
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = 16
    # 项目名是用户输入，文件名先清洗（防「..」等把导出文件写到 exports/ 之外）
    filename = f"{sanitize_filename(project.name)}_项目管理文档_{_stamp()}.xlsx"
    wb.save(export_path(filename))
    return {
        "filename": filename,
        "download_url": f"/api/export/download?path={filename}",
        "count": len(videos),
    }


def _project_docx(project: Project, videos: list[VideoCard]) -> dict:
    """Word：封面图可见 + 结构化条目（便于阅读批注）。"""
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    doc.add_heading(f"项目管理文档 · {project.name}", level=0)
    meta = doc.add_paragraph()
    meta.add_run(
        f"来源收藏夹：{project.source_collects_name or '—'}    "
        f"视频数：{len(videos)}    导出时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}"
    )
    for i, v in enumerate(videos, start=1):
        doc.add_heading(f"{i}. {v.title[:60] or v.aweme_id}", level=2)
        # 封面（本地文件存在才插入——避免外链）
        from app.utils.paths import COVERS_DIR

        if v.cover_local_path:
            cover_file = COVERS_DIR / v.cover_local_path.split("/")[-1]
            if cover_file.exists():
                try:
                    doc.add_picture(str(cover_file), width=Inches(3.0))
                except Exception:
                    pass  # 图片损坏不阻断导出
        p = doc.add_paragraph()
        p.add_run("作者：").bold = True
        p.add_run(f"{v.author_nickname}\n")
        p.add_run("关键词：").bold = True
        p.add_run("、".join(v.keywords_list) or "—")
        p.add_run("\n")
        p.add_run("摘要：").bold = True
        p.add_run(v.ai_summary or (v.desc_text or "")[:200])
        p.add_run("\n")
        p.add_run("分类：").bold = True
        p.add_run((v.folder.path if v.folder else "待确认") + "    ")
        p.add_run("链接：").bold = True
        p.add_run(v.video_url)
    filename = f"{sanitize_filename(project.name)}_项目管理文档_{_stamp()}.docx"
    doc.save(export_path(filename))
    return {
        "filename": filename,
        "download_url": f"/api/export/download?path={filename}",
        "count": len(videos),
    }


def export_search(search_data: dict, fmt: str) -> dict:
    """导出搜索对比结果（AC-6-4：关键词/精简内容/统计/分数/链接/理由）。"""
    raw_query = search_data.get("raw_query", "")
    groups = search_data.get("groups") or []
    if fmt == "docx":
        return _search_docx(raw_query, groups)
    return _search_xlsx(raw_query, groups)


def _search_rows(groups: list[dict]) -> list[list]:
    """分组结果 → 表格行。"""
    rows = []
    for g in groups:
        for item in g.get("items") or []:
            s = item.get("scores") or {}
            rows.append(
                [
                    g.get("direction"),
                    g.get("keywords"),
                    item.get("title"),
                    item.get("author"),
                    item.get("brief"),
                    item.get("digg_count"),
                    item.get("collect_count"),
                    item.get("comment_count"),
                    item.get("publish_time"),
                    item.get("total"),
                    f"意图{s.get('intent')} 质量{s.get('quality')} 时效{s.get('fresh')} 完整{s.get('completeness')}",
                    item.get("reason"),
                    "是" if item.get("in_library") else "否",
                    item.get("video_url"),
                ]
            )
    return rows


_SEARCH_HEADERS = [
    "方向", "使用关键词", "标题", "作者", "精简内容", "点赞", "收藏", "评论",
    "发布时间", "综合分", "四维分明细", "打分理由", "已入库", "链接",
]


def _search_xlsx(raw_query: str, groups: list[dict]):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "搜索对比"
    ws.append([f"搜索需求：{raw_query}"])
    ws.append(_SEARCH_HEADERS)
    for cell in ws[2]:
        cell.font = Font(bold=True)
    for row in _search_rows(groups):
        ws.append(row)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = 15
    filename = f"智能搜索对比_{_stamp()}.xlsx"
    wb.save(export_path(filename))
    return {"filename": filename, "download_url": f"/api/export/download?path={filename}"}


def _search_docx(raw_query: str, groups: list[dict]):
    from docx import Document

    doc = Document()
    doc.add_heading(f"智能搜索对比 · {raw_query}", level=0)
    table = doc.add_table(rows=1, cols=6)
    hdr = table.rows[0].cells
    for i, h in enumerate(["标题", "作者", "精简内容", "综合分", "打分理由", "链接"]):
        hdr[i].text = h
    for g in groups:
        for item in g.get("items") or []:
            row = table.add_row().cells
            row[0].text = (item.get("title") or "")[:2000]  # B-29：Excel 单元格 32767 上限，50 曾过度截断
            row[1].text = item.get("author") or ""
            row[2].text = (item.get("brief") or "")[:100]
            row[3].text = str(item.get("total"))
            row[4].text = (item.get("reason") or "")[:2000]  # B-29：同上
            row[5].text = item.get("video_url") or ""
    filename = f"智能搜索对比_{_stamp()}.docx"
    doc.save(export_path(filename))
    return {"filename": filename, "download_url": f"/api/export/download?path={filename}"}


def export_markdown_docx(content: str, filename_hint: str = "笔记") -> dict:
    """Markdown 学习笔记 → Word（借鉴增强 D 导出）。"""
    from docx import Document

    doc = Document()
    for line in content.splitlines():
        if line.startswith("# "):
            doc.add_heading(line[2:], level=1)
        elif line.startswith("## "):
            doc.add_heading(line[3:], level=2)
        elif line.startswith("- "):
            doc.add_paragraph(line[2:], style="List Bullet")
        elif line.strip():
            doc.add_paragraph(line)
    filename = f"{sanitize_filename(filename_hint, 40)}_{_stamp()}.docx"
    doc.save(export_path(filename))
    return {"filename": filename, "download_url": f"/api/export/download?path={filename}"}


def export_ai_readable(project_id: int | None = None) -> dict:
    """AI 可读导出（2.10，借鉴 llmwiki）：llms.txt + knowledge.jsonld 双格式 zip。

    - llms.txt（llmstxt.org 口径）：全库身份证的 Markdown 摘要索引
    - knowledge.jsonld：schema.org VideoObject 数组（agent 机器可读）
    - 每条附 ai/{platform}_{aweme_id}.txt/.json 姊妹文件（全文/结构化）
    产物：exports/vkb_ai_readable_时间戳.zip（下载走 /api/export/download）。
    """
    import json
    import zipfile

    query = VideoCard.query.filter_by(deleted_at=None)
    if project_id:
        query = query.filter_by(project_id=project_id)
    videos = query.order_by(VideoCard.publish_time.desc().nullslast()).all()

    lines = [
        "# 视频知识库（AI 可读导出）",
        "",
        "> 本文件是知识库的 llms.txt 摘要索引；结构化数据见 knowledge.jsonld，",
        "> 每条身份证的全文见 ai/ 目录下的同名 .txt/.json 姊妹文件。",
        f"> 导出时间：{datetime.now().isoformat(timespec='seconds')}｜共 {len(videos)} 条",
        "",
    ]
    jsonld_items = []
    fname = f"vkb_ai_readable_{_stamp()}.zip"
    with zipfile.ZipFile(export_path(fname), "w", zipfile.ZIP_DEFLATED) as zf:
        for v in videos:
            no = f"{v.platform}:{v.aweme_id}"
            lines += [
                f"## 《{v.title or v.aweme_id}》",
                f"- 身份证序号: {no}",
                f"- 平台: {v.platform}｜作者: {v.author_nickname or '未知'}｜"
                f"发布: {v.publish_time.strftime('%Y-%m-%d') if v.publish_time else '未知'}",
                f"- 链接: {v.video_url}",
                f"- 摘要: {(v.brief_desc or '').strip()[:200]}",
                f"- 关键词: {', '.join(v.keywords_list) or '无'}",
                f"- 知识状态: {v.knowledge_state}｜全文: ai/{v.platform}_{v.aweme_id}.txt",
                "",
            ]
            jsonld_items.append({
                "@type": "VideoObject",
                "name": v.title,
                "identifier": no,
                "url": v.video_url,
                "description": v.brief_desc,
                "keywords": v.keywords_list,
                "uploadDate": v.publish_time.isoformat() if v.publish_time else None,
                "author": {"@type": "Person", "name": v.author_nickname},
                "knowledgeState": v.knowledge_state,
            })
            # 姊妹文件（全文 txt + 结构化 json）
            full_text = "\n\n".join(filter(None, [
                f"【标题】{v.title}", f"【文案】{v.desc_text}" if v.desc_text else "",
                f"【转写】{v.subtitle_text}" if v.subtitle_text else "",
                f"【摘要】{v.ai_summary}" if v.ai_summary else "",
            ]))
            zf.writestr(f"ai/{v.platform}_{v.aweme_id}.txt", full_text)
            zf.writestr(f"ai/{v.platform}_{v.aweme_id}.json", json.dumps(jsonld_items[-1],
                         ensure_ascii=False, indent=2))
        zf.writestr("llms.txt", "\n".join(lines))
        zf.writestr("knowledge.jsonld", json.dumps({
            "@context": "https://schema.org",
            "@type": "ItemList",
            "name": "视频知识库",
            "itemListElement": jsonld_items,
        }, ensure_ascii=False, indent=2))
    return {"filename": fname, "count": len(videos)}
