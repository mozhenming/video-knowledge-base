# -*- coding: utf-8 -*-
"""
分类文件夹服务

职责：分类树 CRUD、预置树同步（附录 C + config/folder_tree.yaml）、
     拖拽移动/合并/重命名、AI 建议确认（PRD 5.5）、
     与磁盘 library/ 目录的双向同步、回收站（v6）。
联动：移动/合并视频归属后同步知识库 chunk.folder_id（PRD 5.5.4 知识库归属更新）。

v6 事务原则（BUG-1/2/3 根治）：
- **磁盘先行**：先执行磁盘操作（os.rename/shutil.move 原子改名/搬移），
  成功后才 commit 数据库；任一步失败回滚 DB 并**补偿**已执行的磁盘动作。
  彻底消灭「数据已合并、请手动整理磁盘」的半成功状态。
- 改名/移动一律 os.rename 原地操作（Windows 同盘原子），不再 mkdir 新目录+逐项搬。
- 合并/移动前校验目标不在源子树内（防 move into itself）。
- 删除 = 磁盘目录整体移入 _trash/（保留层级，绝不物理删）+ 数据库软删 + 可还原。
"""
from __future__ import annotations

import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

import yaml

# P3 修（20261118）：路径常量动态读 cfg（模块级值拷贝曾不跟随运行时改根）
from app import config as cfg
from app.extensions import db
from app.models import Folder, VideoCard
from app.utils.result import ApiError

logger = logging.getLogger(__name__)

MAX_LEVEL = 7  # 分类层级上限（PRD 原定 3 级；v6 用户决策放宽到 7 级适配深层磁盘目录）

# 分类名安全校验（防磁盘路径遍历：name 会拼进 {data_root}/library/{path} 落盘）
# Windows 文件名非法字符 + 路径分隔符一律拒绝；「..」子串可构成上级跳转，同样拒绝
_FOLDER_NAME_ILLEGAL = set('\\/:*?"<>|')
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

# 垃圾文件（文件扫描/导入/展示全部排除）
JUNK_FILE_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}


def subtree_like(path: str) -> str:
    """生成「子孙路径」LIKE pattern（R4.4 P0-1：通配符转义防误伤）。

    分类名允许 % _ 与反斜杠等字符（如「90%通过」「PS_基础」），直接拼
    f"{path}/%" 会把它们当 LIKE 通配符——「PS_基础」的 pattern 会误匹配
    「PSx基础」、「90%通过」会误匹配「900通过」。这里把 path 里的反斜杠、
    %、_ 逐个转义再拼 /%；调用处必须配 like(pattern, escape="\\") 使用。
    """
    escaped = (path or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "/%"


def is_junk_file(name: str) -> bool:
    """系统垃圾文件判定（Thumbs.db / desktop.ini / .DS_Store / ~$ 临时 / *.tmp）。"""
    low = (name or "").lower()
    return (
        low in JUNK_FILE_NAMES
        or name.startswith("~$")
        or low.endswith(".tmp")
    )


def validate_folder_name(name: str) -> str:
    """校验分类名是否可安全用作磁盘目录名。非法抛 ValueError。

    为什么按字符白名单外的黑名单拒绝：分类名是中文/英文自由文本，
    黑名单覆盖遍历向量（.. / \\ : 等）+ Windows 保留名即可，不必限制到白名单。
    """
    name = (name or "").strip()
    if not name:
        raise ValueError("分类名称不能为空")
    if len(name) > 64:
        raise ValueError("分类名称过长（最多 64 字符）")
    if ".." in name:
        raise ValueError("分类名称不能包含「..」")
    bad = sorted({c for c in name if c in _FOLDER_NAME_ILLEGAL or ord(c) < 32})
    if bad:
        raise ValueError(f"分类名称不能包含字符：{' '.join(bad)}")
    stem = name.split(".")[0].upper()
    if stem in _WINDOWS_RESERVED:
        raise ValueError(f"分类名称不能使用 Windows 保留名：{stem}")
    if name.endswith(".") or name.endswith(" "):
        raise ValueError("分类名称不能以点或空格结尾")
    return name


def safe_library_path(rel_path: str) -> Path:
    """把分类相对路径解析为 library 内的绝对路径，并校验未逃逸出 library 根。"""
    root = library_root()
    target = (root / rel_path).resolve()
    if not (target == root.resolve() or target.is_relative_to(root.resolve())):
        raise ValueError(f"分类路径非法（逃逸出知识库目录）：{rel_path}")
    return target


def library_root() -> Path:
    """分类实体目录根（v3 bug3：分类在磁盘上要有真实文件夹可打开）。"""
    root = cfg.DATA_DIR / "library"
    root.mkdir(parents=True, exist_ok=True)
    return root


def trash_root() -> Path:
    """回收站根：{data}/_trash/YYYYMMDD/HHMMSS/<原相对路径>/（保留层级）。"""
    root = cfg.DATA_DIR / "_trash"
    root.mkdir(parents=True, exist_ok=True)
    return root




def current_scope() -> str:
    """当前视图归属（v5 bug1）：演示模式查 demo 树、正式模式查 real 树。"""
    from app.services import mode_service

    return "demo" if mode_service.is_demo_mode() else "real"


def _disk_scope(folder: Folder) -> bool:
    """该分类是否落盘：仅正式树（real）写磁盘；演示树（demo）纯数据库。

    为什么按行的 view_scope 而非全局模式开关判断：全局演示模式下若误操作了
    real 树分类（API 直调），磁盘一致性仍要保证——v5 曾因全局开关跳过磁盘
    导致「改名后正式模式同步 mkdir 出空壳」（BUG-2 的诱因之一）。
    """
    return (folder.view_scope or "real") == "real"


def _occupied_error(exc: Exception) -> ApiError:
    """把 Windows 目录占用/权限错误翻译成可操作中文提示。"""
    return ApiError(f"磁盘目录被占用或无权限（{exc}）——请关闭正在使用该文件夹的程序（资源管理器/杀毒软件等）后重试")


def _commit_or_compensate(compensate) -> None:
    """提交数据库；失败则回滚并执行磁盘补偿（把已做的磁盘动作反过来）。"""
    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        try:
            compensate()
        except Exception as comp_exc:  # 补偿失败只能记日志（极罕见：commit 失败本身就很罕见）
            logger.error("数据库提交失败后的磁盘补偿失败：%s", comp_exc)
        from app.utils.result import ApiError

        raise ApiError(f"数据库提交失败，磁盘操作已回滚（{exc}）") from exc


# ---- 预置树与树查询 ----


def sync_preset_tree() -> int:
    """启动时把 config/folder_tree.yaml 预置树同步入库（幂等：按 path 匹配）。

    v5 bug1：预置模板树固定归属演示视图（demo）；幂等匹配也只在 demo 树内。
    返回：新建节点数
    """
    tree_file = cfg.CONFIG_DIR / "folder_tree.yaml"
    if not tree_file.exists():
        logger.warning("预置分类树配置不存在：%s", tree_file)
        return 0
    data = yaml.safe_load(tree_file.read_text(encoding="utf-8")) or []
    created = 0

    def _walk(nodes: list, parent: Folder | None, level: int, parent_path: str):
        nonlocal created
        for node in nodes or []:
            name = str(node.get("name", "")).strip()
            if not name:
                continue
            path = f"{parent_path}/{name}" if parent_path else name
            if level > MAX_LEVEL:
                logger.warning("分类层级超过 3 级，跳过：%s", path)
                continue
            exists = Folder.query.filter_by(
                user_id=1, path=path, is_deleted=0, view_scope="demo"
            ).first()
            if exists is None:
                folder = Folder(
                    user_id=1,
                    parent_id=parent.id if parent else None,
                    name=name,
                    path=path,
                    level=level,
                    is_preset=1,
                    view_scope="demo",
                )
                db.session.add(folder)
                db.session.flush()
                created += 1
            else:
                folder = exists
            _walk(node.get("children"), folder, level + 1, path)

    _walk(data, None, 1, "")
    db.session.commit()
    if created:
        logger.info("预置分类树同步完成：新增 %s 个节点", created)
    return created


def get_tree() -> list[dict]:
    """获取当前视图的分类树（嵌套，未删除节点）。

    R4.1：节点带角标计数——video_count/kb_count（直连）与
    video_count_all/kb_count_all（含子树合计，前端角标显示用）。
    """
    from sqlalchemy import func

    from app.models.video import VideoCard

    folders = (
        Folder.query.filter_by(user_id=1, is_deleted=0, view_scope=current_scope())
        .order_by(Folder.level, Folder.sort_order, Folder.id)
        .all()
    )
    # 一次查询拿直连计数（身份证数 / 已入知识库数）
    rows = (
        db.session.query(
            VideoCard.folder_id,
            func.count(VideoCard.id),
            func.sum(db.case((VideoCard.kb_status == "included", 1), else_=0)),
        )
        .filter(VideoCard.folder_id.isnot(None), VideoCard.deleted_at.is_(None))
        .group_by(VideoCard.folder_id)
        .all()
    )
    direct = {fid: (int(n or 0), int(k or 0)) for fid, n, k in rows}
    by_id = {f.id: {**f.to_dict(), "children": []} for f in folders}
    roots = []
    for f in folders:
        node = by_id[f.id]
        n, k = direct.get(f.id, (0, 0))
        node["video_count"], node["kb_count"] = n, k
        if f.parent_id and f.parent_id in by_id:
            by_id[f.parent_id]["children"].append(node)
        else:
            roots.append(node)

    def _roll_up(node: dict) -> tuple[int, int]:
        nv = node.get("video_count", 0)
        nk = node.get("kb_count", 0)
        for ch in node.get("children") or []:
            cv, ck = _roll_up(ch)
            nv += cv
            nk += ck
        node["video_count_all"], node["kb_count_all"] = nv, nk
        return nv, nk

    for r in roots:
        _roll_up(r)
    return roots


def flat_paths() -> list[str]:
    """当前视图的全部分类完整路径列表（供 LLM 分类建议选择）。"""
    return [
        f.path
        for f in Folder.query.filter_by(
            user_id=1, is_deleted=0, view_scope=current_scope()
        ).all()
    ]


# ---- CRUD（磁盘先行事务版）----


def sync_disk_folder(folder: Folder) -> None:
    """确保分类的磁盘目录存在（仅 mkdir；改名/移动/合并走各自的原子操作）。"""
    if not _disk_scope(folder):
        return
    try:
        safe_library_path(folder.path).mkdir(parents=True, exist_ok=True)
    except PermissionError as exc:
        raise _occupied_error(exc) from exc
    except (OSError, ValueError) as exc:
        from app.utils.result import ApiError

        raise ApiError(f"磁盘目录创建失败（{exc}）：{folder.path}") from exc


def create_folder(name: str, parent_id: int | None) -> Folder:
    """新建分类节点（校验层级 ≤3、名称可安全落盘；磁盘先行）。"""
    name = validate_folder_name(name)
    parent = db.session.get(Folder, parent_id) if parent_id else None
    scope = current_scope()
    # 全量审核 P2（20261120）：parent 校验（防挂到软删/异树节点导致 path 污染）
    if parent is not None and parent_id is not None:
        if parent.is_deleted:
            raise ValueError("父分类已被删除")
        if parent.view_scope != scope:
            raise ValueError("父分类不在当前树中")
    level = (parent.level + 1) if parent else 1
    if level > MAX_LEVEL:
        raise ValueError(f"分类最多 {MAX_LEVEL} 级")
    path = f"{parent.path}/{name}" if parent else name
    if Folder.query.filter_by(
        user_id=1, path=path, is_deleted=0, view_scope=scope
    ).first():
        raise ValueError(f"同级已存在同名分类：{path}")
    folder = Folder(
        user_id=1,
        parent_id=parent_id,
        name=name,
        path=path,
        level=level,
        view_scope=scope,
    )
    db.session.add(folder)
    db.session.flush()  # 拿 id，不 commit
    try:
        sync_disk_folder(folder)  # 磁盘先行：mkdir 失败则整体回滚，不留半状态
    except Exception:
        # P3 修（20261118）：磁盘失败必须回滚 pending folder（防幽灵入库）
        db.session.rollback()
        raise
    db.session.commit()
    return folder


def is_ai_rename_protected(folder: Folder | None) -> bool:
    """R4.2 b2：一级目录保护规则——AI 不得建议修改一级目录（用户手动改名不受限）。

    规则实现（不加 is_system 列）：level≤1 的分类根目录一律视为受保护。
    保护范围只针对 AI 整理/建议（ai_enrich 提示词层约束 + 本判定供 AI 工具过滤）；
    rename_folder 是用户手动路径，不调用本函数、照常允许改名。
    """
    return folder is not None and (folder.level or 1) <= 1


def ensure_project_folder(name: str) -> Folder | None:
    """R4.2 b2：建项目自动建同名一级分类（已存在同名则复用，幂等）。

    项目⇄分类温和同步（建同步、删保留）：各 Project 创建点调用，把项目名
    落成一级分类（用户可再拖拽整理）。项目名含非法磁盘字符时记 warning 跳过，
    绝不阻断建项目。返回复用/新建的分类，跳过时 None。
    """
    name = (name or "").strip()
    if not name:
        return None

    def _find_root() -> Folder | None:
        return Folder.query.filter_by(
            user_id=1, path=name, is_deleted=0, view_scope=current_scope()
        ).first()

    existing = _find_root()
    if existing is not None:
        return existing
    try:
        return create_folder(name, None)
    except ValueError as exc:
        # 同名竞态（create 内查重命中）时复用；否则名字非法记 warning 跳过
        raced = _find_root()
        if raced is not None:
            return raced
        logger.warning("项目「%s」自动建同名一级分类跳过：%s", name, exc)
        return None
    except Exception as exc:  # 磁盘/库异常同样不阻断建项目（可观测）
        logger.warning("项目「%s」自动建同名一级分类失败（不阻断建项目）：%s", name, exc)
        db.session.rollback()
        return None


def rename_folder(folder_id: int, new_name: str) -> Folder:
    """重命名 = 磁盘原地 os.rename + 数据库级联（v6 BUG-2 根治）。

    顺序：磁盘原子改名成功 → 更新自身与全部子孙 path → commit；
    commit 失败则把目录改回原名（补偿）。目录被占用时直接报错，数据库不动。
    """
    folder = db.session.get(Folder, folder_id)
    if folder is None:
        raise ValueError("分类不存在")
    new_name = validate_folder_name(new_name)
    old_path = folder.path
    new_path = f"{old_path.rsplit('/', 1)[0]}/{new_name}" if "/" in old_path else new_name
    if new_path == old_path:
        return folder
    # 同视图树内重名校验（demo/real 各自允许同名）
    if Folder.query.filter_by(
        user_id=1, path=new_path, is_deleted=0, view_scope=folder.view_scope
    ).first():
        raise ValueError(f"同级已存在同名分类：{new_path}")

    # 三轮扫漏 P2（20261120）：软删子孙也要随父级联 path/level——
    # 否则还原子分类时 path 与父链劈叉（旧路径已过期）
    descendants = Folder.query.filter(
        Folder.user_id == 1,
        Folder.view_scope == folder.view_scope,
        Folder.path.like(subtree_like(old_path), escape="\\"),
    ).all()

    renamed = False
    old_dir = new_dir = None
    if _disk_scope(folder):
        old_dir = safe_library_path(old_path)
        new_dir = safe_library_path(new_path)
        try:
            if new_dir.exists():
                from app.utils.result import ApiError

                raise ApiError(f"磁盘上已存在同名目录：{new_path}——请先处理后再改名")
            if old_dir.exists():
                new_dir.parent.mkdir(parents=True, exist_ok=True)
                os.rename(old_dir, new_dir)  # Windows 同盘原子改名
                renamed = True
            else:
                new_dir.mkdir(parents=True, exist_ok=True)  # 磁盘本就缺失：按库补建
        except PermissionError as exc:
            db.session.rollback()
            raise _occupied_error(exc) from exc
        except OSError as exc:
            db.session.rollback()
            from app.utils.result import ApiError

            raise ApiError(f"磁盘改名失败（{exc}）——请关闭占用该文件夹的程序后重试") from exc

    def _compensate() -> None:
        if renamed:
            os.rename(new_dir, old_dir)

    try:
        folder.name = new_name
        folder.path = new_path
        for d in descendants:
            d.path = new_path + d.path[len(old_path):]
    except Exception:
        db.session.rollback()
        _compensate()
        raise
    _commit_or_compensate(_compensate)
    return folder


def move_folder(folder_id: int, new_parent_id: int | None) -> Folder:
    """拖拽移动（磁盘先行：整目录 os.rename 到新父目录下；子孙 path+level 级联）。"""
    folder = db.session.get(Folder, folder_id)
    if folder is None:
        raise ValueError("分类不存在")
    parent = db.session.get(Folder, new_parent_id) if new_parent_id else None
    if parent and (parent.id == folder.id or parent.path.startswith(folder.path + "/")):
        raise ValueError("不能移动到自身或自己的子分类下")
    # 全量审核 P2（20261120）：parent 校验（防挂到软删/异树节点）
    if parent is not None and new_parent_id is not None:
        if parent.is_deleted:
            raise ValueError("目标父分类已被删除")
        if parent.view_scope != folder.view_scope:
            raise ValueError("不能跨树移动")
    level = (parent.level + 1) if parent else 1
    if level + _max_descendant_depth(folder) > MAX_LEVEL:
        raise ValueError(f"移动后层级将超过 {MAX_LEVEL} 级")
    old_path = folder.path
    new_path = f"{parent.path}/{folder.name}" if parent else folder.name
    if new_path == old_path:
        return folder
    if Folder.query.filter_by(
        user_id=1, path=new_path, is_deleted=0, view_scope=folder.view_scope
    ).first():
        raise ValueError(f"目标位置已存在同名分类：{new_path}")

    # 三轮扫漏 P2（20261120）：软删子孙也要随父级联 path/level——
    # 否则还原子分类时 path 与父链劈叉（旧路径已过期）
    descendants = Folder.query.filter(
        Folder.user_id == 1,
        Folder.view_scope == folder.view_scope,
        Folder.path.like(subtree_like(old_path), escape="\\"),
    ).all()
    delta_level = level - folder.level

    moved = False
    old_dir = new_dir = None
    if _disk_scope(folder):
        old_dir = safe_library_path(old_path)
        new_dir = safe_library_path(new_path)
        try:
            if new_dir.exists():
                from app.utils.result import ApiError

                raise ApiError(f"磁盘上目标目录已存在：{new_path}")
            if old_dir.exists():
                new_dir.parent.mkdir(parents=True, exist_ok=True)
                os.rename(old_dir, new_dir)
                moved = True
            else:
                new_dir.mkdir(parents=True, exist_ok=True)
        except PermissionError as exc:
            db.session.rollback()
            raise _occupied_error(exc) from exc
        except OSError as exc:
            db.session.rollback()
            from app.utils.result import ApiError

            raise ApiError(f"磁盘移动失败（{exc}）——请关闭占用该文件夹的程序后重试") from exc

    def _compensate() -> None:
        if moved:
            os.rename(new_dir, old_dir)

    try:
        folder.parent_id = new_parent_id
        folder.level = level
        folder.path = new_path
        for d in descendants:
            d.path = new_path + d.path[len(old_path):]
            d.level += delta_level  # 子树整体平移，层级同步位移（历史版本漏更新）
    except Exception:
        db.session.rollback()
        _compensate()
        raise
    _commit_or_compensate(_compensate)
    return folder


def _unique_dest(dst: Path) -> Path:
    """合并冲突时生成不冲突的目标路径（目录/文件名加「（合并N）」后缀）。"""
    if not dst.exists():
        return dst
    n = 2
    while True:
        stem = dst.parent / f"{dst.name}（合并{n}）"
        if not stem.exists():
            return stem
        n += 1


def merge_folder(folder_id: int, target_id: int) -> dict:
    """合并：源分类的**视频、子分类、标签关联、磁盘文件**全部并入目标。

    v6 BUG-1 根治：
    - 校验目标不能是源自身或源的任何后代（防 move into itself）；
    - 磁盘把源目录内容**逐项 move** 到目标目录（冲突自动加后缀），全部成功才动数据库；
      任一项失败把已 move 的全部搬回（补偿），数据库回滚；
    - 子分类不再软删——挂到目标下重排 path/level（名冲突加后缀），层级结构不丢。
    """
    if folder_id == target_id:
        raise ValueError("不能合并到自身")
    source = db.session.get(Folder, folder_id)
    target = db.session.get(Folder, target_id)
    if source is None or target is None:
        raise ValueError("分类不存在")
    # 关键校验：目标是源自身或其后代 → 非法（AI 体检曾生成过此类建议，v6 双保险之二）
    if target.path == source.path or target.path.startswith(source.path + "/"):
        raise ValueError(
            f"不能把「{source.path}」合并到它自己的子分类「{target.path}」——请选择同级或上级分类作为目标"
        )
    if target.view_scope != source.view_scope:
        raise ValueError("演示树与正式树的分类不能互相合并")

    children = Folder.query.filter_by(
        user_id=1, parent_id=source.id, is_deleted=0
    ).all()

    # ---- 磁盘阶段（先行；失败即回滚，不动数据库）----
    disk_moves: list[tuple[Path, Path]] = []

    def _rollback_disk() -> None:
        for back, fwd in reversed(disk_moves):
            try:
                fwd.parent.mkdir(parents=True, exist_ok=True)  # 源目录可能已被 rmdir（DB 阶段失败的补偿）
                shutil.move(str(back), str(fwd))
            except Exception as exc:
                logger.error("合并的磁盘补偿失败：%s", exc)

    if _disk_scope(source):
        src_dir = safe_library_path(source.path)
        dst_dir = safe_library_path(target.path)
        try:
            dst_dir.mkdir(parents=True, exist_ok=True)
            if src_dir.exists() and src_dir != dst_dir:
                # 目标必须在源目录**外部**（上面已按 path 校验过，这里按磁盘真实路径再防一次）
                if dst_dir.resolve().is_relative_to(src_dir.resolve()):
                    raise ValueError("不能把分类合并到它自己的子分类下")
                for item in sorted(src_dir.iterdir()):
                    dest = _unique_dest(dst_dir / item.name)
                    shutil.move(str(item), str(dest))
                    disk_moves.append((dest, item))  # 记录正向，补偿时反向
                # 清除移空的源目录：不清会被下次同步当「盘有库无」重新导入成重复分类
                if src_dir.exists() and not any(src_dir.iterdir()):
                    src_dir.rmdir()
        except PermissionError as exc:
            _rollback_disk()
            db.session.rollback()
            raise _occupied_error(exc) from exc
        except (OSError, ValueError) as exc:
            _rollback_disk()
            db.session.rollback()
            from app.utils.result import ApiError

            raise ApiError(f"磁盘合并失败，已全部还原（{exc}）——请关闭占用文件夹的程序后重试") from exc

    # DB 阶段失败/提交失败的补偿 = 同 _rollback_disk（反向搬回已迁移内容）
    _compensate = _rollback_disk

    # ---- 数据库阶段（磁盘已成功）----
    try:
        # 视频迁移（标签随视频行天然保留）
        moved = VideoCard.query.filter_by(folder_id=source.id).update(
            {"folder_id": target.id, "folder_status": "confirmed"}
        )
        # 子分类挂到目标下（path/level 级联；名冲突加后缀）
        for child in children:
            new_name = child.name
            new_child_path = f"{target.path}/{new_name}"
            n = 2
            while Folder.query.filter_by(
                user_id=1, path=new_child_path, is_deleted=0, view_scope=child.view_scope
            ).first():
                new_name = f"{child.name}（合并{n}）"
                new_child_path = f"{target.path}/{new_name}"
                n += 1
            old_child_path = child.path
            shift = (target.level + 1) - child.level
            child.parent_id = target.id
            child.name = new_name
            child.path = new_child_path
            child.level += shift
            for d in Folder.query.filter(
                Folder.user_id == 1,
                Folder.view_scope == child.view_scope,
                Folder.path.like(subtree_like(old_child_path), escape="\\"),
                Folder.is_deleted == 0,
            ).all():
                d.path = new_child_path + d.path[len(old_child_path):]
                d.level += shift
        # 源软删
        source.is_deleted = 1
        # 知识库归属同步（PRD 5.5.4）
        from app.services import embedding_service

        for video in VideoCard.query.filter_by(folder_id=target.id).all():
            embedding_service.update_folder_for_chunks(video.id, target.id)
    except Exception:
        db.session.rollback()
        _compensate()
        raise
    _commit_or_compensate(_compensate)
    return {"moved_videos": moved, "moved_subfolders": len(children)}


# ---- 删除与回收站（v6 BUG-3）----


def _subtree_folders(folder: Folder) -> list[Folder]:
    """源 + 全部未删子孙（同视图树）。"""
    return [folder] + list(
        Folder.query.filter(
            Folder.user_id == 1,
            Folder.view_scope == folder.view_scope,
            Folder.path.like(subtree_like(folder.path), escape="\\"),
            Folder.is_deleted == 0,
        ).all()
    )


def _count_files(directory: Path) -> int:
    """递归统计目录下有效文件数（排除垃圾文件）。"""
    if not directory.exists():
        return 0
    return sum(1 for p in directory.rglob("*") if p.is_file() and not is_junk_file(p.name))


def delete_preview(folder_id: int) -> dict:
    """删除预览：列明将受影响的子分类/文件/视频记录数量（前端确认弹窗用）。"""
    folder = db.session.get(Folder, folder_id)
    if folder is None:
        raise LookupError("分类不存在")
    subtree = _subtree_folders(folder)
    ids = [f.id for f in subtree]
    files = _count_files(safe_library_path(folder.path)) if _disk_scope(folder) else 0
    videos = VideoCard.query.filter(VideoCard.folder_id.in_(ids)).count()
    return {
        "path": folder.path,
        "folders": len(subtree),
        "children_names": [f.path for f in subtree[1:6]],
        "files": files,
        "videos": videos,
    }


def delete_folder(folder_id: int) -> str | None:
    """删除分类（级联）：磁盘目录整体移入回收站，数据库软删，可还原。

    v6 BUG-3 策略（用户确认）：
    - 绝不物理删除任何文件——目录移入 {data}/_trash/YYYYMMDD/HHMMSS/<原路径>/；
    - 视频记录保持与软删分类的关联（不产生未分类堆积，还原即恢复）；
    - 演示树（demo）仅软删不碰磁盘。
    返回：给前端的补充提示（无则 None）。
    """
    folder = db.session.get(Folder, folder_id)
    if folder is None:
        raise LookupError("分类不存在")
    subtree = _subtree_folders(folder)
    now = datetime.now()
    trashed_to: Path | None = None

    if _disk_scope(folder):
        src_dir = safe_library_path(folder.path)
        if src_dir.exists():
            trashed_to = (
                trash_root()
                / now.strftime("%Y%m%d")
                / now.strftime("%H%M%S")
                / folder.path
            )
            if trashed_to.exists():  # 同秒冲突极罕见：加一秒
                trashed_to = trashed_to.parent / f"{folder.path}_{now.strftime('%f')}"
            try:
                trashed_to.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src_dir), str(trashed_to))
            except PermissionError as exc:
                db.session.rollback()
                raise _occupied_error(exc) from exc
            except (OSError, ValueError) as exc:
                db.session.rollback()
                from app.utils.result import ApiError

                raise ApiError(f"移入回收站失败（{exc}）——请关闭占用该文件夹的程序后重试") from exc

    def _compensate() -> None:
        if trashed_to is not None and trashed_to.exists():
            back = safe_library_path(folder.path)
            back.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(trashed_to), str(back))

    try:
        for f in subtree:
            f.is_deleted = 1
        # 回收站去向记在根节点上（还原以根为单位）
        folder.trashed_at = now.strftime("%Y-%m-%d %H:%M:%S")
        folder.trash_path = (
            trashed_to.relative_to(cfg.DATA_DIR).as_posix() if trashed_to else None
        )
    except Exception:
        db.session.rollback()
        _compensate()
        raise
    _commit_or_compensate(_compensate)
    if trashed_to is not None:
        return f"已移入回收站：{trashed_to.relative_to(cfg.DATA_DIR).as_posix()}（可在回收站还原）"
    return None  # 演示树或磁盘本就缺失：纯软删


def list_trash() -> list[dict]:
    """回收站列表（正式树中带 trash_path 的软删根节点）。"""
    rows = Folder.query.filter_by(
        user_id=1, view_scope="real", is_deleted=1
    ).filter(Folder.trash_path.isnot(None)).order_by(Folder.id.desc()).all()
    # P2 修（20261118）：层级计数改软删子树——_subtree_folders 只数活节点，
    # 回收站条目整棵已软删致计数恒 1
    deleted_rows = Folder.query.filter_by(
        user_id=1, view_scope="real", is_deleted=1
    ).all()
    result = []
    for f in rows:
        trash_dir = (cfg.DATA_DIR / f.trash_path) if f.trash_path else None
        result.append(
            {
                "id": f.id,
                "path": f.path,
                "trashed_at": f.trashed_at,
                "files": _count_files(trash_dir) if trash_dir else 0,
                "folders": sum(1 for d in deleted_rows
                               if d.path == f.path or d.path.startswith(f.path + "/")),
            }
        )
    return result


def restore_folder(folder_id: int) -> Folder:
    """从回收站还原：磁盘目录搬回原位 + 软删恢复（磁盘先行，同事务原则）。"""
    folder = db.session.get(Folder, folder_id)
    if folder is None or not folder.is_deleted:
        raise LookupError("分类不存在或未删除")
    if not folder.trash_path:
        raise ValueError("该分类不在回收站中（可能是历史删除记录，无磁盘去向）")
    trash_dir = (cfg.DATA_DIR / folder.trash_path).resolve()
    trash_base = (cfg.DATA_DIR / "_trash").resolve()
    if not trash_dir.is_relative_to(trash_base):
        raise ValueError("回收站路径非法")
    if not trash_dir.exists():
        raise ValueError(f"回收站中的目录已不存在：{folder.trash_path}（可能被手动清理）")
    dest = safe_library_path(folder.path)
    if dest.exists():
        raise ValueError(f"原位置已被占用：{folder.path}——请先改名或移走现有目录再还原")

    moved_back = False
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(trash_dir), str(dest))
        moved_back = True
    except PermissionError as exc:
        raise _occupied_error(exc) from exc
    except OSError as exc:
        from app.utils.result import ApiError

        raise ApiError(f"还原失败（{exc}）——请关闭占用文件夹的程序后重试") from exc

    def _compensate() -> None:
        if moved_back:
            trash_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dest), str(trash_dir))

    try:
        rows = [folder] + list(
            Folder.query.filter(
                Folder.user_id == 1,
                Folder.view_scope == folder.view_scope,
                Folder.path.like(subtree_like(folder.path), escape="\\"),
                Folder.is_deleted == 1,
            ).all()
        )
        for f in rows:
            f.is_deleted = 0
        folder.trash_path = None
        folder.trashed_at = None
    except Exception:
        db.session.rollback()
        _compensate()
        raise
    _commit_or_compensate(_compensate)
    return folder


# ---- 文件扫描与展示（v6 场景 6）----


def purge_deleted_folders() -> dict:
    """清理历史软删行（v6 用户需求）：删除所有 is_deleted=1 且无回收站去向的行。

    安全策略：
    - 回收站记录（trash_path 非空）**保留**——那是可还原的正式数据；
    - 引用待删行的视频（folder_id / folder_suggest_id）与知识片段（folder_id）
      先解除引用（置 NULL），不产生悬空外键；
    - 只删数据库行，不碰任何磁盘内容。
    返回：{"purged": n, "unlinked_videos": v, "unlinked_chunks": c}
    """
    rows = Folder.query.filter(
        Folder.user_id == 1,
        Folder.is_deleted == 1,
        Folder.trash_path.is_(None),
    ).all()
    if not rows:
        return {"purged": 0, "unlinked_videos": 0, "unlinked_chunks": 0}
    ids = [r.id for r in rows]

    unlinked_videos = VideoCard.query.filter(VideoCard.folder_id.in_(ids)).update(
        {"folder_id": None, "folder_status": "pending"}, synchronize_session=False
    )
    VideoCard.query.filter(VideoCard.folder_suggest_id.in_(ids)).update(
        {"folder_suggest_id": None, "folder_suggest_reason": None}, synchronize_session=False
    )
    from app.models import KnowledgeChunk

    unlinked_chunks = KnowledgeChunk.query.filter(
        KnowledgeChunk.folder_id.in_(ids)
    ).update({"folder_id": None}, synchronize_session=False)

    for r in rows:
        db.session.delete(r)
    db.session.commit()
    logger.info("清理历史软删行：%s 条（解除视频引用 %s、片段引用 %s）",
                len(rows), unlinked_videos, unlinked_chunks)
    return {"purged": len(rows), "unlinked_videos": unlinked_videos,
            "unlinked_chunks": unlinked_chunks}


def list_folder_files(folder_id: int) -> list[dict]:
    """列出分类磁盘目录下的**直接**文件（名称/格式/大小/修改时间）。

    实时扫描不入库：文件无标签模型（标签列前端显示 —）；任意格式均展示，
    仅排除系统垃圾文件。目录不存在返回空列表。
    """
    folder = db.session.get(Folder, folder_id)
    if folder is None:
        raise LookupError("分类不存在")
    if not _disk_scope(folder):
        return []
    directory = safe_library_path(folder.path)
    if not directory.exists():
        return []
    files = []
    for p in sorted(directory.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_file() or is_junk_file(p.name):
            continue
        st = p.stat()
        files.append(
            {
                "name": p.name,
                "ext": p.suffix.lstrip(".").lower() or "文件",
                "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            }
        )
    return files


def files_map() -> dict[str, list[dict]]:
    """全部正式分类 → 直接文件清单（前端树叶子一次性拉取，个人库规模小）。"""
    folders = Folder.query.filter_by(user_id=1, view_scope="real", is_deleted=0).all()
    result: dict[str, list[dict]] = {}
    for f in folders:
        try:
            result[f.id] = list_folder_files(f.id)
        except (ValueError, OSError):
            continue
    return result


# ---- 查找 ----


def find_by_path(path: str) -> Folder | None:
    """按完整路径查当前视图的分类。"""
    return Folder.query.filter_by(
        user_id=1, path=path, is_deleted=0, view_scope=current_scope()
    ).first()




def scan_library_to_real_tree() -> list[str]:
    """扫描 library/ 磁盘目录，把已有文件夹幂等导入为正式树（real）节点。

    只导入 ≤MAX_LEVEL 级、名称通过安全校验的目录；real 树已有同 path 的跳过。
    **默认跳过「有软删历史且无活行接管的路径」**——这类目录是历史删除/合并
    的残留，自动复活会与「同步差异清单由用户决策」的语义冲突（v6 实测：
    启动自动扫描曾把 4 层残留悄悄导入）。显式导入走 import_subtree（用户决策）。
    返回：新导入的 path 列表。
    """
    root = library_root()
    created: list[str] = []
    if not root.exists():
        return created
    active = {
        f.path
        for f in Folder.query.filter_by(user_id=1, view_scope="real", is_deleted=0).all()
    }
    soft_skip = {
        f.path
        for f in Folder.query.filter_by(user_id=1, view_scope="real", is_deleted=1).all()
        if not f.trash_path and f.path not in active and (root / f.path).exists()
    }
    existing = set(active)

    def _walk(directory: Path, parent: Folder | None, level: int, rel: str) -> None:
        if level > MAX_LEVEL:
            return
        try:
            children = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for child in children:
            if not child.is_dir():
                continue
            name = child.name
            if not rel and name == "learning":
                continue  # R4.2：学习区预留目录（错题本/学情档案），非知识分类不导入
            try:
                validate_folder_name(name)
            except ValueError:
                continue  # 系统残留/非法名不导入（进差异清单）
            path = f"{rel}/{name}" if rel else name
            if path in soft_skip:
                continue
            if path in existing:
                node = Folder.query.filter_by(
                    user_id=1, view_scope="real", path=path, is_deleted=0
                ).first()
            else:
                node = Folder(
                    user_id=1,
                    parent_id=parent.id if parent else None,
                    name=name,
                    path=path,
                    level=level,
                    view_scope="real",
                )
                db.session.add(node)
                db.session.flush()
                created.append(path)
                existing.add(path)
            _walk(child, node, level + 1, path)

    _walk(root, None, 1, "")
    if created:
        db.session.commit()
        logger.info("磁盘目录扫描导入正式树：%s 个节点", len(created))
    return created


def import_subtree(rel_path: str) -> list[str]:
    """差异清单「导入」动作：强制把指定磁盘目录（含子层）导入为正式分类。

    与 scan 的区别：绕过「软删历史跳过」（用户显式决策优先）。
    """
    root = library_root()
    base = safe_library_path(rel_path)
    if not base.is_dir():
        raise ValueError(f"目录不存在：{rel_path}")
    existing = {
        f.path
        for f in Folder.query.filter_by(user_id=1, view_scope="real", is_deleted=0).all()
    }
    created: list[str] = []

    def _ensure(directory: Path, parent_id, level, path: str) -> None:
        if path not in existing and level <= MAX_LEVEL:
            node = Folder(
                user_id=1, parent_id=parent_id,
                name=directory.name, path=path, level=level, view_scope="real",
            )
            db.session.add(node)
            db.session.flush()
            existing.add(path)
            created.append(path)
        else:
            node = Folder.query.filter_by(
                user_id=1, view_scope="real", path=path, is_deleted=0
            ).first()
        for child in sorted(directory.iterdir(), key=lambda p: p.name):
            if child.is_dir():
                try:
                    validate_folder_name(child.name)
                except ValueError:
                    continue
                _ensure(child, node.id if node else None, level + 1,
                        f"{path}/{child.name}" if path else child.name)

    # 父链逐层补齐（如导入 a/b/c 而 a/b 尚无活行）
    parts = base.relative_to(root).parts
    parent_id = None
    cur = ""
    node = None
    for i, part in enumerate(parts):
        try:
            validate_folder_name(part)
        except ValueError:
            raise ValueError(f"目录名无法导入：{part}")
        cur = f"{cur}/{part}" if cur else part
        node = Folder.query.filter_by(
            user_id=1, view_scope="real", path=cur, is_deleted=0
        ).first()
        if node is None:
            node = Folder(user_id=1, parent_id=parent_id, name=part, path=cur,
                          level=i + 1, view_scope="real")
            db.session.add(node)
            db.session.flush()
            existing.add(cur)
            created.append(cur)
        parent_id = node.id
    for child in sorted(base.iterdir(), key=lambda p: p.name):
        if child.is_dir():
            try:
                validate_folder_name(child.name)
            except ValueError:
                continue
            _ensure(child, parent_id, len(parts) + 1,
                    f"{cur}/{child.name}")
    if created:
        db.session.commit()
    return created


def sync_disk_library() -> dict:
    """正式模式：library/ 磁盘目录与正式分类树（real）**双向对账（只补不删）**。

    自动执行（只补不删）：
      1. 库有盘无 → 补建磁盘目录（含中间目录）；
      2. 盘有库无 → 递归导入为分类（幂等按相对路径），统计其下文件数。
    绝不自动删除：软删残留目录 / 无法导入的非法名目录 → 进差异清单由用户逐项处理。
    返回：{imported_folders: [...], imported_files: n, created_dirs: [...],
           diffs: [{kind, path, detail, actions}]}
    """
    report: dict = {"imported_folders": [], "imported_files": 0,
                    "created_dirs": [], "diffs": []}
    root = library_root()

    # 预判差异（扫描前）：有软删历史且**无同路径活行**的磁盘目录不自动导入
    # （用户决策优先）。注意：同路径已有活行的（如导入重建过）必须放行，
    # 否则整棵子树被跳过，其下的新目录永远导不进来。
    active_now = {f.path for f in Folder.query.filter_by(
        user_id=1, view_scope="real", is_deleted=0).all()}
    soft_rows = Folder.query.filter_by(user_id=1, view_scope="real", is_deleted=1).all()
    soft_skip: set[str] = set()
    for f in soft_rows:
        if f.trash_path or f.path in active_now:
            continue
        try:
            if (root / f.path).exists():
                soft_skip.add(f.path)
        except (OSError, ValueError):
            continue

    # 1) 库 → 磁盘（补建缺失目录）
    real_folders = Folder.query.filter_by(user_id=1, view_scope="real", is_deleted=0).all()
    for f in real_folders:
        try:
            target = safe_library_path(f.path)
            if not target.exists():
                target.mkdir(parents=True, exist_ok=True)
                report["created_dirs"].append(f.path)
        except (OSError, ValueError) as exc:
            report["diffs"].append({
                "kind": "create_failed", "path": f.path,
                "detail": f"补建目录失败：{exc}", "actions": ["ignore"],
            })

    # 2) 磁盘 → 库（导入缺失目录，幂等；scan 内置跳过软删历史目录）
    imported = scan_library_to_real_tree()
    report["imported_folders"] = imported
    if imported:
        # 统计新导入目录下的全部文件（递归、排除垃圾文件）。
        # 只取「顶层」导入目录计数——父子目录同批导入时，父目录递归已含子目录文件，
        # 再逐个累加会重复计数（v6 实测：下载 + 下载/教程 双计 mp4）
        tops = [
            r for r in imported
            if not any(r != o and r.startswith(o + "/") for o in imported)
        ]
        for rel in tops:
            d = root / rel
            if d.exists():
                report["imported_files"] += _count_files(d)

    # 3) 差异清单（只列不动）
    #   a) 软删残留：库已软删但磁盘目录仍在（历史删除/合并遗留，含 BUG-1/2 残骸）
    active_paths = {f.path for f in real_folders} | set(imported)
    soft_by_path: dict[str, list[int]] = {}
    for f in soft_rows:
        if f.trash_path:  # 已在回收站的不再列（library 下应已无目录）
            continue
        if f.path in active_paths:  # 同路径已有活行接管（用户已显式导入）→ 不算残留
            continue
        if f.path in soft_skip:
            soft_by_path.setdefault(f.path, []).append(f.id)
    for path, ids in sorted(soft_by_path.items()):
        report["diffs"].append({
            "kind": "soft_left", "path": path,
            "detail": f"数据库已删除（{len(ids)} 条记录）但磁盘目录仍在",
            "actions": ["import", "trash", "ignore"],
        })
    #   b) 无法导入的目录名（校验不过，如含非法字符）
    known = {f.path for f in Folder.query.filter_by(user_id=1, view_scope="real", is_deleted=0).all()}
    soft_all = {f.path for f in soft_rows}
    if root.exists():
        for p in root.rglob("*"):
            if not p.is_dir():
                continue
            rel = p.relative_to(root).as_posix()
            if rel in known or rel in soft_all:
                continue
            parts = rel.split("/")
            if len(parts) > MAX_LEVEL or any(
                _name_rejected(part) for part in parts
            ):
                report["diffs"].append({
                    "kind": "invalid_dir", "path": rel,
                    "detail": "目录名无法作为分类导入（非法字符/超层级）",
                    "actions": ["ignore"],
                })
    db.session.commit()
    return report


def _name_rejected(name: str) -> bool:
    """目录名是否被安全校验拒绝（供差异清单判定）。"""
    try:
        validate_folder_name(name)
        return False
    except ValueError:
        return True


def trash_disk_dir(rel_path: str) -> str:
    """把 library 下指定相对目录移入回收站（差异清单「移入回收站」动作）。

    返回回收站相对路径；目录不存在时抛 ValueError。
    """
    src = safe_library_path(rel_path)
    if not src.exists():
        raise ValueError(f"目录不存在：{rel_path}")
    now = datetime.now()
    dest = trash_root() / now.strftime("%Y%m%d") / now.strftime("%H%M%S") / rel_path
    if dest.exists():
        dest = dest.parent / f"{rel_path}_{now.strftime('%f')}"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
    except PermissionError as exc:
        raise _occupied_error(exc) from exc
    except OSError as exc:
        from app.utils.result import ApiError

        raise ApiError(f"移入回收站失败（{exc}）——请关闭占用文件夹的程序后重试") from exc
    # 若存在对应的软删行，登记去向便于还原
    row = (
        Folder.query.filter_by(user_id=1, view_scope="real", is_deleted=1, path=rel_path)
        .order_by(Folder.id.desc())
        .first()
    )
    if row:
        row.trash_path = dest.relative_to(cfg.DATA_DIR).as_posix()
        row.trashed_at = now.strftime("%Y-%m-%d %H:%M:%S")
        db.session.commit()
    return dest.relative_to(cfg.DATA_DIR).as_posix()


# ---- 内部辅助 ----


def _max_descendant_depth(folder: Folder) -> int:
    """计算子树最大深度（用于层级校验）。"""
    children = Folder.query.filter_by(parent_id=folder.id, is_deleted=0).all()
    if not children:
        return 0
    return 1 + max(_max_descendant_depth(c) for c in children)
