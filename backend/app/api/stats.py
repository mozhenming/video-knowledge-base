# -*- coding: utf-8 -*-
"""
状态统计 API

职责：概览统计、知识库体检、审计日志查询（PRD 8 可观测）；
     R3-B 体验补全：版本声明（bug#3）+ ASR 模型下载状态查询（bug#1）。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from flask import Blueprint, request
from flask_login import login_required

from app.models import AuditLog
from app.services import stats_service
from app.utils.result import ok

bp = Blueprint("stats", __name__)


@bp.get("/overview")
@login_required
def overview():
    """全局概览（Cookie 状态/采集成功率/问答命中率/token/级别分布）。"""
    return ok(stats_service.overview())


@bp.get("/knowledge-health")
@login_required
def knowledge_health():
    """知识库体检（借鉴增强 C）。"""
    return ok(stats_service.knowledge_health())


@bp.get("/daily")
@login_required
def daily_activity():
    """按日入库活动（样张 05A 趋势线 / 10D 热力日历数据源，只读）。"""
    days = request.args.get("days", 91, type=int)
    return ok(stats_service.daily_activity(days))


@bp.get("/audit")
@login_required
def audit_logs():
    """审计日志（分页）。"""
    page = max(1, request.args.get("page", 1, type=int))
    page_size = min(100, max(1, request.args.get("page_size", 30, type=int)))
    # 复审修（🟡）：token.usage 在 query 层过滤——旧版 count 含它但 items 滤除
    # （分页总数虚高、尾页可能整页为空）
    query = (AuditLog.query
             .filter(AuditLog.action != "token.usage")  # token 记录量大，审计页不列（概览聚合展示）
             .order_by(AuditLog.id.desc()))
    total = query.count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()
    return ok(
        {
            "total": total,
            "page": page,
            "items": [
                {**r.to_dict(), "action": r.action}
                for r in rows
            ],
        }
    )


# ---- R3-B 版本声明（bug#3）：版本号 + 更新内容（概览页版本徽标/更新弹窗） ----


def _builtin_changelog() -> list[dict]:
    """内置简表兜底：docs 文档解析不到时返回（不硬编码完整列表，仅最小简表）。"""
    return [
        {
            "ver": "v1.6.1",
            "date": "2026-11-13",
            "items": ["测试报告全量修复（27 项属实问题+误报甄别）", "搜索一键入库/统计口径/会话持久化/体检报告化"],
            "commit": "",
        },
        {
            "ver": "v1.6.0",
            "date": "2026-11-12",
            "items": ["版本口径统一", "venv 双进程根治", "使用与集成手册随包发布"],
            "commit": "",
        },
        {
            "ver": "v1.5.1",
            "date": "2026-11-09",
            "items": ["多智能体互查修复（28 项）", "后端安全审计修复（7 项）"],
            "commit": "",
        },
    ]


def _parse_changelog_md(text: str) -> list[dict]:
    """解析 docs/CHANGELOG.md（发版 changelog 文档）。

    识别「## vX.Y.Z（date）」小节 + 其下「- item」列表；
    无小节/无条目返回空列表（调用方继续走下一来源）。
    v1.8.4 优化（版本弹窗）：CHANGELOG 混有「评测轮」等非版本小节且文档顺序
    可能乱插（v1.8.0 曾排在 v1.8.1 之上）——弹窗只认 vX.Y.Z 条目并按版本号
    降序，文档顺序与杂项小节不再影响展示。
    """
    out: list[dict] = []
    cur: dict | None = None
    for line in (text or "").splitlines():
        m = re.match(r"^##\s+(\S+?)\s*[（(]([^）)]*)[）)]", line.strip())
        if m:
            cur = {"ver": m.group(1), "date": m.group(2).strip(),
                   "items": [], "commit": ""}
            out.append(cur)
            continue
        m2 = re.match(r"^##\s+(\S+)", line.strip())
        if m2:
            cur = {"ver": m2.group(1), "date": "", "items": [], "commit": ""}
            out.append(cur)
            continue
        m3 = re.match(r"^[-*]\s+(.+)$", line.strip())
        if m3 and cur is not None:
            cur["items"].append(m3.group(1).strip())

    def _semver_key(ver: str) -> tuple | None:
        m = re.match(r"^v(\d+)\.(\d+)\.(\d+)", ver or "")
        return tuple(int(x) for x in m.groups()) if m else None

    kept = [(e, _semver_key(e["ver"])) for e in out if e["items"]]
    kept = [(e, k) for e, k in kept if k is not None]
    kept.sort(key=lambda pair: pair[1], reverse=True)
    return [e for e, _ in kept]


def _parse_rounds_table(text: str) -> list[dict]:
    """解析 docs/开发状态.md 的「各轮速览」表（R3-B：更新内容读文档不硬编码）。

    表格式：| 轮 | 内容 | 提交 |；日期从「## 第 N 轮任务（…，YYYY-MM-DD）」
    段落标题提取（提取不到留空）。内容单元格按「；」拆 items（无分号整条一项）。
    返回空列表表示文档无速览表（调用方降级内置简表）。
    """
    lines = (text or "").splitlines()
    # 轮次 → 日期（段落标题「## 第 26 轮任务（已完成——v1.5 阶段 3，2026-11-08）」）
    round_dates: dict[str, str] = {}
    for ln in lines:
        m = re.match(r"^##\s*第\s*(\d+)\s*轮[^（(]*[（(]([^）)]*)[）)]", ln.strip())
        if m:
            dm = re.search(r"(\d{4}-\d{2}-\d{2})", m.group(2))
            if dm:
                round_dates[m.group(1)] = dm.group(1)
    # 定位「各轮速览」小节内的表格
    out: list[dict] = []
    in_section = False
    header_seen = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("##"):
            in_section = "速览" in s
            header_seen = False
            continue
        if not in_section or not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 2:
            continue
        if not header_seen:
            header_seen = True  # 表头行（| 轮 | 内容 | 提交 |）与分隔行都跳过
            continue
        if set(s.replace("|", "").replace(" ", "")) <= {"-", ":"}:
            continue
        num = re.sub(r"\D", "", cells[0])
        if not num:
            continue
        items = [p.strip() for p in re.split(r"[；;]", cells[1]) if p.strip()]
        out.append({
            "ver": f"第 {num} 轮",
            "date": round_dates.get(num, ""),
            "items": items or [cells[1] or ""],
            "commit": (cells[2] if len(cells) > 2 else "") or "",
        })
    return out


def _load_changelog() -> list[dict]:
    """更新内容加载：docs/CHANGELOG.md → docs/开发状态.md 速览表 → 内置简表。

    路径修复（20261118）：此前只读 BASE_DIR/docs（=backend/docs，源码/exe 两种模式
    都不存在）——发行包的 CHANGELOG.md 在项目根 docs/ 下永远找不到 → 版本声明弹窗
    永远走内置简表（缺 v1.6.2~v1.8.2 全部条目）。改为 PROJECT_ROOT/docs 优先、
    BASE_DIR/docs 兜底（exe 模式两者同目录）。
    """
    from app import config as cfg

    seen: set[Path] = set()
    for base in (getattr(cfg, "PROJECT_ROOT", None), getattr(cfg, "BASE_DIR", None)):
        if not base:
            continue
        docs_dir = Path(base) / "docs"
        if docs_dir in seen:
            continue
        seen.add(docs_dir)
        for name, parser in (("CHANGELOG.md", _parse_changelog_md),
                             ("开发状态.md", _parse_rounds_table)):
            try:
                p = docs_dir / name
                if p.is_file():
                    entries = parser(p.read_text(encoding="utf-8"))
                    if entries:
                        return entries
            except OSError as exc:  # 文档不可读只降级不报错（版本端点永不 500）
                logging.getLogger(__name__).warning("changelog 文档读取失败 %s：%s", name, exc)
    return _builtin_changelog()


@bp.get("/version")
@login_required
def version_info():
    """版本声明（bug#3）：当前版本号 + 更新内容（概览页版本徽标/更新弹窗）。

    version 从 app.__version__ 动态读（版本单一来源，23 轮口径——禁硬编码）；
    changelog 从 docs/CHANGELOG.md / docs/开发状态.md「各轮速览」表解析，
    文档缺失时内置简表兜底。契约见 docs/开发文档.md（R3-B）。
    """
    from app import __version__ as v

    return ok({"version": v, "changelog": _load_changelog()})


@bp.get("/asr-download-status")
@login_required
def asr_download_status():
    """ASR 模型下载状态查询（R3-B bug#1 转写进度可见）。

    契约：{"state": "idle|downloading|done|error", "received": N, "total": M,
          "source": "...", "msg": "..."} ——下载中显示「已下载 xMB / 共 yMB」
    + 下载来源 URL（source=实际命中下载直链）。
    说明：settings 蓝图不属本组改动面（工程红线），状态查询端点落 stats 蓝图；
    启动下载仍走 POST /api/settings/asr/download-model（响应同构本契约）。
    """
    from app.services import asr_installer

    return ok(asr_installer.get_state())
