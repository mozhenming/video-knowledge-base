"""
知识库 Markdown 文件化（建议 4B：视频身份证 → Obsidian 兼容 .md）

职责：把身份证落成 {DATA_DIR}/library/{分类目录}/{标题slug}_{aweme后缀}.md，
     入库/编辑/AI 增强后自动重写（异步容错），Obsidian 打开 library/ 即可阅读。
为什么文件化：SQLite 是单一真源，Markdown 是可搬运、可双链、可人工批注的
     镜像层——不打开本应用也能读知识库，且天然进 Obsidian 双链体系。
路径契约：{cfg.DATA_DIR}/library/{folder.path 或 未分类}/{slug}_{aweme_id 后6位}.md
     folder.path 自带 / 分层（如「大模型/Agent 开发」→ library/大模型/Agent 开发/）；
     slug 与 douyin_collector.safe_title_slug 同语义（Windows 非法字符黑名单）。
索引层（R4.1-B）：front-matter 带 summary 一句话总结；文件层变动后同步维护
     分类 INDEX.md 与库根 llms.txt（library_index 模块），先读索引再读全文。
     库根 learning/ 为学习区预留目录（非分类，索引扫描跳过）。
写失败策略：文件是镜像不是真源——所有对外钩子走 schedule_export（后台线程
     且全链 try/except），写失败只记 logger，绝不影响入库/编辑主流程；
     索引生成同口径（失败只 logger，绝不影响导出/删除主流程）。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml

from app import config as cfg
from app.extensions import db
from app.models import VideoCard
from app.services import library_index

logger = logging.getLogger(__name__)

UNCATEGORIZED = "未分类"  # 无分类视频的落位目录名

# 与 douyin_collector.safe_title_slug 同语义：Windows 文件名非法字符黑名单
_SLUG_ILLEGAL = re.compile(r'[\\/:*?"<>|#]+')
# YAML 裸写安全文本：常规中英文/数字/常用全角标点（避免 : # & * 等 YAML 结构字符）
_YAML_PLAIN = re.compile(r"^[A-Za-z0-9一-鿿][A-Za-z0-9一-鿿 _.,()（）+，。、！？：；【】《》‘’“”·—…/％-]*$")
# 看起来不是字符串的裸写值（会被 YAML 解析成数字/布尔/日期/null）——必须加引号
_YAML_NON_STR = re.compile(r"^[-+]?[0-9._,eE+-]+$|^\d{4}-\d{2}-\d{2}")
_YAML_KEYWORDS = {"true", "false", "null", "yes", "no", "on", "off", "y", "n", "~"}


# ---- 路径与文件名 ----


def export_root(out_dir: Path | str | None = None) -> Path:
    """导出根目录（默认 {DATA_DIR}/library；测试可传 out_dir 隔离临时目录）。

    为什么参数化：测试红线是绝不碰 backend/data/——out_dir 让用例落 tmp_path。
    learning/：学习区预留目录（R4.1-B），运行时 mkdir 不放 .gitkeep；
     索引层把它当非分类跳过（见 library_index.LEARNING_DIR 契约）。
    """
    root = Path(out_dir) if out_dir else Path(cfg.DATA_DIR) / "library"
    root.mkdir(parents=True, exist_ok=True)
    (root / library_index.LEARNING_DIR).mkdir(parents=True, exist_ok=True)
    return root


def safe_title_slug(title: str, max_len: int = 40) -> str:
    """标题 → 安全文件名片段（与 douyin_collector.safe_title_slug 同语义 + Windows 防御）。

    额外防御：尾点/尾空格（Windows 静默截断会致重名）、纯点名（"."/".."）。
    """
    slug = _SLUG_ILLEGAL.sub("", (title or "").strip())
    slug = re.sub(r"\s+", " ", slug).strip(" .")
    return (slug[:max_len] or "untitled")


def _aweme_suffix(video: VideoCard) -> str:
    """aweme_id 短后缀（防同名标题覆盖）；异常 id 兜底用行 id。"""
    aid = re.sub(r"[^A-Za-z0-9_-]", "", str(video.aweme_id or "")) or f"id{video.id}"
    return aid[-6:]


def _category_rel(video: VideoCard) -> str:
    """分类相对目录：folder.path 分层（过滤 . / .. 防穿越）；无分类进「未分类」。

    L10 口径对齐：分类建议未确认（folder_status=pending 且有建议）的视频导出到
    「待确认/{建议分类}/」——与分类树计数（folder_id 直连）口径一致，防「文档在
    分类目录下但计数 0」的分裂观感；确认后 confirm 端点会 schedule_export 搬家。
    """
    folder = video.folder
    if folder is None and (video.folder_status or "") == "pending" and video.folder_suggest_id:
        from app.models import Folder

        sug = db.session.get(Folder, video.folder_suggest_id)
        if sug is not None:
            raw = (sug.path or "")
            parts = [seg.strip() for seg in raw.split("/")]
            parts = [seg for seg in parts if seg and seg not in (".", "..")]
            return "/".join(["待确认", *parts]) if parts else "待确认"
    raw = (folder.path if folder is not None else "") or ""
    parts = [seg.strip() for seg in raw.split("/")]
    parts = [seg for seg in parts if seg and seg not in (".", "..")]
    return "/".join(parts) if parts else UNCATEGORIZED


def md_path_for(video: VideoCard, out_dir: Path | str | None = None) -> Path:
    """该身份证 .md 的目标路径（分类目录 + slug_aweme后缀）。"""
    root = export_root(out_dir)
    return root / _category_rel(video) / f"{safe_title_slug(video.title)}_{_aweme_suffix(video)}.md"


# ---- YAML front-matter（Obsidian 兼容，值安全转义）----


def _yaml_scalar(value: str) -> str:
    """字符串 → YAML 标量：常规文本裸写，含特殊字符/形似数字日期的双引号转义。

    为什么不能全裸写：标题带 `:` `"` 或纯数字时裸写会破坏 front-matter 结构
    或被解析成非字符串（Obsidian 属性类型漂移）。
    """
    s = "" if value is None else str(value)
    if s and _YAML_PLAIN.fullmatch(s) and s.lower() not in _YAML_KEYWORDS \
            and not _YAML_NON_STR.match(s):
        return s
    escaped = (s.replace("\\", "\\\\").replace('"', '\\"')
                .replace("\r\n", " ").replace("\n", "\\n").replace("\t", "\\t"))
    return f'"{escaped}"'


def _yaml_date(dt) -> str:
    """datetime → YYYY-MM-DD 裸写（Obsidian 日期属性）；缺失给空串加引号。"""
    return dt.date().isoformat() if dt else '""'


def _merged_tags(video: VideoCard) -> list[str]:
    """标签合并：AI 关键词 + 用户标签，去重保序（front-matter tags 用）。"""
    seen: set[str] = set()
    out: list[str] = []
    for t in list(video.keywords_list) + [tg.tag for tg in video.tags]:
        t = (t or "").strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def summary_line(video: VideoCard) -> str:
    """front-matter summary 一句话总结（R4.1-B 索引层）。

    取值优先级（任务契约 2）：ai_summary 首句 → platform_ai_summary 首句 →
    brief_desc 首句 → title；统一截 SUMMARY_MAX 字（library_index.first_sentence）。
    占位文案（「（暂无…」开头，render_markdown/brief_desc 无素材时写入）不算摘要，
    直接跳过以免 INDEX 条目出现「（暂无素材…」这种废话。
    为什么进 front-matter：INDEX.md 条目与 agent 快速浏览都靠它，不必读全文。
    """
    for src in (video.ai_summary, video.platform_ai_summary, video.brief_desc):
        text = (src or "").strip()
        if text.startswith("（暂无"):
            continue
        line = library_index.first_sentence(text)
        if line:
            return line
    return (video.title or "").strip()


def _autolink_titles(text: str, self_title: str) -> str:
    """双链渲染期标注（C7-1 决策 4）：正文中出现其他库内视频标题 → [[标题]]（Obsidian 直跳）。

    仅标注精确出现的标题（长度≥4 防误标；按长度降序替换防短标题截长标题；
    每标题最多标 1 次防满屏链）。标题列表取全库 included——量级百条内无碍。
    """
    from app.models import VideoCard as _VC

    if not text or len(text) < 20:
        return text
    try:
        titles = [r[0] for r in _VC.query.filter(
            _VC.deleted_at.is_(None), _VC.is_demo.isnot(True), _VC.kb_status == "included",
        ).with_entities(_VC.title).all()]
    except Exception:
        return text
    out = text
    for t in sorted((x for x in titles if x and x != self_title and len(x) >= 4),
                    key=len, reverse=True):
        if t in out:
            out = out.replace(t, f"[[{t}]]", 1)
    return out


def render_markdown(video: VideoCard) -> str:
    """身份证 → Markdown 全文（front-matter + 正文），格式见模块 docstring 契约。"""
    tags = _merged_tags(video)
    lines = [
        "---",
        f"title: {_yaml_scalar(video.title or '')}",
        # summary：一句话总结（索引层 INDEX.md 条目与 agent 快读都取这里）
        f"summary: {_yaml_scalar(summary_line(video))}",
        f"platform: {_yaml_scalar(video.platform or '')}",
        f"url: {_yaml_scalar(video.video_url or '')}",
        f"author: {_yaml_scalar(video.author_nickname or '')}",
        # aweme_id 是去重键：重命名/换分类后靠它找回旧文件清理（见 _cleanup_stale）
        f"aweme_id: {_yaml_scalar(str(video.aweme_id or ''))}",
        f"published: {_yaml_date(video.publish_time)}",
        f"imported: {_yaml_date(video.collected_at)}",
        f"duration_ms: {int(video.duration_ms or 0)}",
        f"kb_status: {_yaml_scalar(video.kb_status or '')}",
        f"knowledge_state: {_yaml_scalar(video.knowledge_state or '')}",
        f"tags: [{', '.join(_yaml_scalar(t) for t in tags)}]",
        "---",
        "",
        f"# {video.title or video.aweme_id}",
        "",
    ]
    # excluded 标注导出：文件照写但正文明示未入知识库（与「junk 不导」区分）
    if (video.kb_status or "") == "excluded":
        lines += ["> 未入知识库（kb_status: excluded）——仅保留身份证导出", ""]
    # L10 口径对齐：待确认分类标注（文档在「待确认/」目录下与计数口径一致）
    if (video.folder_status or "") == "pending" and video.folder_suggest_id:
        from app.models import Folder as _Folder

        sug = db.session.get(_Folder, video.folder_suggest_id)
        sug_name = (sug.path if sug else "") or "未知分类"
        lines += [f"> 分类待确认（建议：{sug_name}）——采纳后自动归位并更新计数", ""]
    summary = (video.platform_ai_summary or "").strip()
    if summary:
        lines += ["> " + summary.replace("\n", "\n> "), ""]

    text = (video.subtitle_text or "").strip() or (video.desc_text or "").strip()
    # v1.8.0 知识页治理：AI 摘要为主体（三合一结构化），原文案折叠为附录防喧宾夺主
    self_title = (video.title or "").strip()
    lines += ["## AI 摘要", "", _autolink_titles((video.ai_summary or "").strip(), self_title) or "（暂无）", ""]
    lines += ["## 文案（原文）", "", _autolink_titles(text, self_title) or "（暂无）", ""]

    chapters = (video.extra_dict or {}).get("chapters") or []
    if chapters:
        lines += ["## 章节", ""]
        for ch in chapters:
            if not isinstance(ch, dict):
                continue
            pct = ch.get("percent", 0)
            title = str(ch.get("title") or "").strip()
            summ = str(ch.get("summary") or "").strip()
            lines.append(f"- {pct}% {title}：{summ}" if summ else f"- {pct}% {title}")
        lines.append("")

    published = video.publish_time.strftime("%Y-%m-%d %H:%M") if video.publish_time else "—"
    sec = round((video.duration_ms or 0) / 1000)
    lines += [
        "## 元数据",
        "",
        f"- 身份证序号：{video.platform}:{video.aweme_id}",
        f"- 作者：{video.author_nickname or '—'}",
        f"- 发布时间：{published}",
        f"- 时长：{sec} 秒",
        f"- 播放：{video.play_count or 0}｜点赞：{video.digg_count or 0}｜"
        f"收藏：{video.collect_count or 0}｜评论：{video.comment_count or 0}｜"
        f"分享：{video.share_count or 0}",
        f"- 来源收藏夹：{video.source_collects_name or '—'}",
        f"- 数据来源链接：{video.video_url or '—'}",
        "",
    ]
    return "\n".join(lines)


def _read_front_matter(path: Path) -> dict:
    """读 .md 的 front-matter（清理旧文件前核对 aweme_id 用；坏文件返回空）。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.debug("读取 Markdown 失败（跳过核对）：%s %s", path, exc)
        return {}
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as exc:
        logger.debug("front-matter 解析失败（跳过核对）：%s %s", path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def _cleanup_stale(root: Path, video: VideoCard, keep: Path | None) -> set[str]:
    """清掉同一视频的历史 .md（标题/分类变更后旧路径残留防孤儿堆积）。

    只删「文件名同 aweme 后缀 且 front-matter aweme_id 一致」的文件——
    后缀可能撞别的视频，必须核对身份后才动手。失败只记日志。
    返回：被删文件所在分类相对路径集合（供索引刷新波及目录）。
    """
    touched: set[str] = set()
    suffix = _aweme_suffix(video)
    try:
        candidates = list(root.rglob(f"*_{suffix}.md"))
    except OSError as exc:
        logger.warning("扫描历史 Markdown 失败（忽略）：%s", exc)
        return touched
    for p in candidates:
        if library_index.is_index_file(p):
            continue  # INDEX.md 是索引不是身份证，绝不能被历史清理当孤儿删掉
        if keep is not None and p == keep:
            continue
        if str(_read_front_matter(p).get("aweme_id") or "") != str(video.aweme_id or ""):
            continue
        try:
            p.unlink()
            touched.add(p.parent.relative_to(root).as_posix())
        except OSError as exc:
            logger.warning("清理历史 Markdown 失败（忽略）：%s %s", p, exc)
    return touched


# ---- 导出入口 ----


def _refresh_index_safely(root: Path, category_rels: set[str]) -> None:
    """刷新若干分类的 INDEX.md + 库根 llms.txt（R4.1-B 索引钩子）。

    失败只记日志，绝不影响主流程——索引是镜像的镜像，比 .md 导出更外围，
    它的故障（磁盘满/权限/解析异常）绝不能让入库、编辑、删除链路报错
    （与 schedule_export 同口径）。
    """
    try:
        for rel in sorted(category_rels):
            library_index.refresh_index(rel, out_dir=root)
        library_index.refresh_llms_txt(out_dir=root)  # 分类计数同步（只扫目录名，便宜）
    except Exception as exc:  # 索引层任何异常都吞掉
        logger.warning("分类索引刷新失败（忽略）：%s %s", category_rels, exc)


def export_video_md(video_id: int, out_dir: Path | str | None = None,
                    auto_index: bool = True) -> Path | None:
    """单条身份证写 .md。

    返回：落盘 Path；视频不存在/软删/垃圾（knowledge_state=junk 不导）返回 None。
    覆盖语义：同目标路径直接重写（自动维护）；标题/分类变更后旧文件自动清理。
    auto_index=True 时同步刷新所在分类 INDEX.md + llms.txt（含历史清理波及的旧分类）；
    批量导出（export_all）传 False 跳过逐条刷新，收尾统一 rebuild 防 O(n²) 扫描。
    """
    video = db.session.get(VideoCard, video_id)
    if video is None or video.deleted_at is not None or video.knowledge_state == "junk":
        return None
    # P0-4（20261111）：演示数据不落盘——演示身份证此前触发 MD 导出在真实 library/
    # 留下「社交/公司应酬」目录壳，违反「演示不写磁盘」声明（bugv5-① 残留根因）
    if getattr(video, "is_demo", False):
        return None
    try:
        root = export_root(out_dir)
        target = md_path_for(video, root)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_markdown(video), encoding="utf-8")
    except OSError as exc:  # 写失败/建目录失败都吞掉——镜像层绝不影响主流程
        logger.warning("身份证 Markdown 导出失败：%s", exc)
        return None
    stale = _cleanup_stale(root, video, keep=target)
    if auto_index:
        # 索引刷新：新分类 + 历史清理波及的旧分类（标题/换分类后旧目录 INDEX 也要更新）
        _refresh_index_safely(root, {_category_rel(video)} | stale)
    return target


def export_all(limit: int = 0, out_dir: Path | str | None = None) -> dict:
    """全量导出：junk 不导出；excluded 照导并标注；逐条容错互不拖累。

    返回：{"exported": n, "skipped_junk": k, "failed": f, "dir": 根目录}。
    limit=0 不限条数；>0 按 id 升序取前 N（分批导出用）。
    导出完成后全量重建索引层（INDEX.md + llms.txt，失败只记日志）。
    """
    root = export_root(out_dir)
    # P0-4（20261111）：演示数据不进全量导出（防目录壳泄漏）
    query = VideoCard.query.filter_by(deleted_at=None).filter(VideoCard.is_demo.isnot(True)).order_by(VideoCard.id)
    if limit and limit > 0:
        query = query.limit(limit)
    exported = skipped_junk = failed = 0
    for v in query.all():
        if v.knowledge_state == "junk":
            skipped_junk += 1
            continue
        try:
            if export_video_md(v.id, root, auto_index=False) is not None:
                exported += 1
            else:
                failed += 1
        except Exception as exc:  # 单条失败不中断批量（镜像层容错）
            failed += 1
            logger.warning("全量导出单条失败（跳过）：%s %s", v.aweme_id, exc)
    try:
        library_index.rebuild_all_index(out_dir=root)  # 索引层全量重建（容错）
    except Exception as exc:
        logger.warning("知识库索引重建失败（忽略）：%s", exc)
    logger.info("知识库 Markdown 全量导出完成：%s 条（垃圾跳过 %s、失败 %s）→ %s",
                exported, skipped_junk, failed, root)
    return {"exported": exported, "skipped_junk": skipped_junk,
            "failed": failed, "dir": str(root)}


def remove_video_md(aweme_id: str, out_dir: Path | str | None = None) -> int:
    """删除某身份证的全部 .md（删除/标垃圾联动，防已废弃文件继续被检索）。

    按 front-matter aweme_id 精确匹配删除；返回删除数。失败只记日志。
    删除后同步刷新被波及分类的 INDEX.md（防死链条目）。
    """
    root = export_root(out_dir)
    removed = 0
    touched: set[str] = set()
    # P2-5（20261111）：与生成口径统一（先清洗非法字符再取后 6 位——此前未清洗致
    # 非法字符 id 的文件删除时找不到）
    suffix = re.sub(r"[^A-Za-z0-9_-]", "", str(aweme_id or ""))[-6:]
    if not suffix:
        return 0
    try:
        candidates = list(root.rglob(f"*_{suffix}.md"))
    except OSError as exc:
        logger.warning("扫描 Markdown 失败（忽略删除联动）：%s", exc)
        return 0
    for p in candidates:
        if library_index.is_index_file(p):
            continue  # INDEX.md 是索引不是身份证，绝不能误删
        if str(_read_front_matter(p).get("aweme_id") or "") != str(aweme_id or ""):
            continue
        try:
            p.unlink()
            removed += 1
            touched.add(p.parent.relative_to(root).as_posix())
        except OSError as exc:
            logger.warning("删除 Markdown 失败（忽略）：%s %s", p, exc)
    if removed:
        _refresh_index_safely(root, touched)
    return removed


def schedule_export(video_id: int) -> None:
    """异步重写单条 .md（自动维护钩子统一入口）：后台线程执行，绝不抛出。

    为什么异步：写文件/扫目录不该拖慢入库与编辑请求——文件只是镜像，
    慢一点或失败都不影响真源（数据库），故捕获一切异常只记日志。
    """
    try:
        from flask import current_app

        app = current_app._get_current_object()
    except Exception as exc:  # 无应用上下文（后台任务裸调）→ 记日志放弃
        logger.warning("Markdown 导出调度失败（无应用上下文）：video=%s %s", video_id, exc)
        return

    def _worker():
        try:
            with app.app_context():
                try:
                    export_video_md(video_id)
                    # P2-6（20261111）：写后复查——删除与导出 worker 竞态时
                    # 回收刚写的孤儿 .md（删卡瞬间 worker 写盘复活的窗口）
                    from app.models import VideoCard

                    _v = db.session.get(VideoCard, video_id)
                    if _v is None or _v.deleted_at is not None:
                        remove_video_md(_v.aweme_id if _v is not None else str(video_id))
                finally:
                    db.session.remove()
        except Exception as exc:  # 镜像层失败绝不冒泡（入库主流程已结束）
            logger.warning("身份证 Markdown 自动导出失败：video=%s %s", video_id, exc)

    try:
        from app.utils import bg

        bg.submit(_worker)  # P3 修（20261119）：共享有界线程池
    except Exception as exc:  # 线程启动失败极罕见，同样只记日志
        logger.warning("Markdown 导出线程启动失败：video=%s %s", video_id, exc)

