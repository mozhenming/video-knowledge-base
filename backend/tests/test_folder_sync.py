# -*- coding: utf-8 -*-
"""分类文件夹 × 磁盘双向同步测试套件（v6：BUG-1/2/3 回归 + 六场景）。

注意：**不在模块顶部 import app.***——收集期提前加载会把路径绑定到生产目录
（conftest 已做双保险 patch，但保持函数内 import 更稳）。
"""
from __future__ import annotations

import json


# ---- 辅助 ----


def bcode(r):
    try:
        return r.get_json().get("code")
    except Exception:
        return None


def make_folder(client, name, parent_id=None):
    r = client.post("/api/folders", json={"name": name, "parent_id": parent_id})
    assert bcode(r) == 0, r.get_data(as_text=True)
    return r.get_json()["data"]


def tree_names(client):
    r = client.get("/api/folders/tree")
    out = []

    def walk(nodes):
        for n in nodes:
            out.append(n["path"])
            walk(n.get("children") or [])

    walk(r.get_json()["data"])
    return out


# ---- 场景3 / BUG-2：改名 = 原地重命名 + 级联 ----


def test_rename_in_place_with_cascade(client, lib_root):
    a = make_folder(client, "影片")
    b = make_folder(client, "科幻", a["id"])
    sub = lib_root / "影片" / "科幻"
    sub.mkdir(parents=True, exist_ok=True)
    (sub / "预告.mp4").write_bytes(b"x" * 100)

    r = client.patch(f"/api/folders/{a['id']}", json={"name": "电影"})
    assert bcode(r) == 0, r.get_data(as_text=True)

    # 磁盘：旧目录消失，新目录存在且内容完整（原地改名，无空壳）
    assert not (lib_root / "影片").exists()
    new_dir = lib_root / "电影"
    assert new_dir.is_dir() and (new_dir / "科幻" / "预告.mp4").read_bytes() == b"x" * 100

    # 数据库：子孙 path 级联
    assert set(tree_names(client)) == {"电影", "电影/科幻"}

    # 幂等：重复同步不产生空壳/重复
    r = client.post("/api/folders/sync-disk", json={})
    rep = r.get_json()["data"]
    assert rep["created_dirs"] == [] and rep["imported_folders"] == []


def test_rename_occupied_no_db_change(client, lib_root, monkeypatch):
    a = make_folder(client, "占用测试")
    (lib_root / "占用测试").mkdir(parents=True, exist_ok=True)

    # 模拟 Windows 目录被占用：os.rename 抛 PermissionError
    import os as _os

    def boom(src, dst):
        raise PermissionError(5, "拒绝访问")

    monkeypatch.setattr(_os, "rename", boom)
    r = client.patch(f"/api/folders/{a['id']}", json={"name": "新名字"})
    assert bcode(r) != 0 and "占用" in r.get_json()["msg"]

    # 数据库未变、磁盘未变
    assert "占用测试" in tree_names(client) and "新名字" not in tree_names(client)
    assert (lib_root / "占用测试").exists() and not (lib_root / "新名字").exists()


# ---- 场景5 / BUG-1：合并 ----


def _seed_videos(client, folder_id, n):
    from app.extensions import db
    from app.models import Project, VideoCard

    with client.application.app_context():
        proj = Project(user_id=1, name=f"p{folder_id}_{n}", mode="manual", status="draft")
        db.session.add(proj)
        db.session.flush()
        for i in range(n):
            db.session.add(VideoCard(
                user_id=1, project_id=proj.id, platform="douyin",
                aweme_id=f"aweme_{folder_id}_{i}", title=f"v{i}",
            ))
            db.session.query(VideoCard).filter_by(aweme_id=f"aweme_{folder_id}_{i}").update(
                {"folder_id": folder_id}
            )
        db.session.commit()


def test_merge_legal_siblings(client, lib_root):
    a = make_folder(client, "教程A")
    b = make_folder(client, "教程B")
    a_child = make_folder(client, "进阶", a["id"])  # A 的子分类
    d_a = lib_root / "教程A"
    d_a.mkdir(parents=True, exist_ok=True)
    (d_a / "笔记.txt").write_text("hi", encoding="utf-8")
    (d_a / "进阶").mkdir(exist_ok=True)
    (d_a / "进阶" / "deep.json").write_text("{}", encoding="utf-8")
    (lib_root / "教程B").mkdir(exist_ok=True)
    _seed_videos(client, a["id"], 2)

    r = client.post(f"/api/folders/{a['id']}/merge", json={"target_id": b["id"]})
    assert bcode(r) == 0, r.get_data(as_text=True)
    d = r.get_json()["data"]
    assert d["moved_videos"] == 2 and d["moved_subfolders"] == 1

    # 磁盘：文件与子目录完整迁移到 B 下
    assert (lib_root / "教程B" / "笔记.txt").exists()
    assert (lib_root / "教程B" / "进阶" / "deep.json").exists()
    assert not (lib_root / "教程A").exists()

    with client.application.app_context():
        from app.extensions import db
        from app.models import Folder, VideoCard

        # 视频/子分类归属迁移，源软删，无孤儿
        assert VideoCard.query.filter_by(folder_id=a["id"]).count() == 0
        assert VideoCard.query.filter_by(folder_id=b["id"]).count() == 2
        moved_child = Folder.query.filter_by(id=a_child["id"]).first()
        assert moved_child.is_deleted == 0 and moved_child.path == "教程B/进阶"
        src = Folder.query.filter_by(id=a["id"]).first()
        assert src.is_deleted == 1
    assert set(tree_names(client)) == {"教程B", "教程B/进阶"}


def test_merge_into_descendant_rejected(client, lib_root):
    a = make_folder(client, "父级")
    child = make_folder(client, "子级", a["id"])
    (lib_root / "父级" / "子级").mkdir(parents=True, exist_ok=True)

    r = client.post(f"/api/folders/{a['id']}/merge", json={"target_id": child["id"]})
    assert bcode(r) != 0 and "子分类" in r.get_json()["msg"]
    # 磁盘原样未动（BUG-1 场景不再发生）
    assert (lib_root / "父级" / "子级").is_dir()
    assert set(tree_names(client)) == {"父级", "父级/子级"}


def test_merge_into_self_rejected(client):
    a = make_folder(client, "自己")
    r = client.post(f"/api/folders/{a['id']}/merge", json={"target_id": a["id"]})
    assert bcode(r) != 0


# ---- 场景4 / BUG-3：删除 → 回收站 → 还原 ----


def test_delete_to_trash_and_restore(client, lib_root):
    a = make_folder(client, "待删")
    c = make_folder(client, "子", a["id"])
    d = lib_root / "待删" / "子"
    d.mkdir(parents=True, exist_ok=True)
    (d / "重要视频.mp4").write_bytes(b"v" * 10)
    _seed_videos(client, c["id"], 1)

    # 预览数量正确
    r = client.get(f"/api/folders/{a['id']}/delete-preview")
    p = r.get_json()["data"]
    assert p["folders"] == 2 and p["files"] == 1 and p["videos"] == 1

    # 删除 → 磁盘进 _trash 保留层级，绝不物理删
    r = client.delete(f"/api/folders/{a['id']}")
    assert bcode(r) == 0 and "回收站" in r.get_json()["msg"]
    assert not (lib_root / "待删").exists()
    from app.config import DATA_DIR

    trash_files = list((DATA_DIR / "_trash").rglob("重要视频.mp4"))
    assert len(trash_files) == 1 and trash_files[0].as_posix().endswith("待删/子/重要视频.mp4")
    assert set(tree_names(client)) == set()

    # 回收站列表
    r = client.get("/api/folders/trash")
    trash = r.get_json()["data"]
    assert len(trash) == 1 and trash[0]["path"] == "待删" and trash[0]["files"] == 1

    # 一键还原：磁盘回原位、树恢复、视频关联保留
    r = client.post(f"/api/folders/{a['id']}/restore", json={})
    assert bcode(r) == 0, r.get_data(as_text=True)
    assert (lib_root / "待删" / "子" / "重要视频.mp4").read_bytes() == b"v" * 10
    assert set(tree_names(client)) == {"待删", "待删/子"}
    with client.application.app_context():
        from app.models import VideoCard

        assert VideoCard.query.filter_by(folder_id=c["id"]).count() == 1


# ---- 场景1/2 + 同步改造：双向对账 ----


def test_sync_imports_disk_dirs_and_files(client, lib_root):
    # 磁盘手工建多层目录 + 多格式文件 + 垃圾文件
    (lib_root / "下载" / "教程").mkdir(parents=True)
    (lib_root / "下载" / "教程" / "第1集.mp4").write_bytes(b"a")
    (lib_root / "下载" / "笔记.docx").write_bytes(b"b")
    (lib_root / "下载" / "config.json").write_text("{}", encoding="utf-8")
    (lib_root / "下载" / "Thumbs.db").write_bytes(b"junk")
    (lib_root / "下载" / "~$temp.docx").write_bytes(b"junk")

    r = client.post("/api/folders/sync-disk", json={})
    rep = r.get_json()["data"]
    assert sorted(rep["imported_folders"]) == ["下载", "下载/教程"]
    assert rep["imported_files"] == 3  # 垃圾文件排除
    assert set(tree_names(client)) == {"下载", "下载/教程"}

    # 树叶子与右侧文件列表（任意格式可见）
    r = client.get("/api/folders/files-map")
    fm = r.get_json()["data"]
    top = next(v for k, v in fm.items() if v and any(f["name"] == "笔记.docx" for f in v))
    assert {f["name"] for f in top} == {"笔记.docx", "config.json"}

    # 幂等：重复同步全 0
    r = client.post("/api/folders/sync-disk", json={})
    rep2 = r.get_json()["data"]
    assert rep2["imported_folders"] == [] and rep2["created_dirs"] == [] and rep2["imported_files"] == 0


def test_sync_creates_missing_dirs(client, lib_root):
    a = make_folder(client, "网页新建")  # 正式模式创建即写盘
    assert (lib_root / "网页新建").is_dir()
    make_folder(client, "子层", a["id"])
    # 模拟磁盘被外部删除
    import shutil

    shutil.rmtree(lib_root / "网页新建")
    r = client.post("/api/folders/sync-disk", json={})
    rep = r.get_json()["data"]
    assert set(rep["created_dirs"]) >= {"网页新建", "网页新建/子层"}
    assert (lib_root / "网页新建" / "子层").is_dir()


def test_sync_soft_left_only_lists_diff(client, lib_root):
    # 库已软删但磁盘残留 → 只列差异清单，不自动删
    a = make_folder(client, "残留")
    (lib_root / "残留").mkdir(exist_ok=True)
    with client.application.app_context():
        from app.extensions import db
        from app.models import Folder

        Folder.query.filter_by(id=a["id"]).update({"is_deleted": 1})
        db.session.commit()
    r = client.post("/api/folders/sync-disk", json={})
    rep = r.get_json()["data"]
    assert (lib_root / "残留").exists()  # 未被自动删
    kinds = [(d["kind"], d["path"]) for d in rep["diffs"]]
    assert ("soft_left", "残留") in kinds

    # 逐项处理：移入回收站（不物理删）
    r = client.post("/api/folders/resolve-diff", json={"kind": "soft_left", "path": "残留", "action": "trash"})
    assert bcode(r) == 0
    assert not (lib_root / "残留").exists()
    from app.config import DATA_DIR

    assert any((DATA_DIR / "_trash").rglob("残留"))


# ---- 演示模式隔离（不碰磁盘）----


def test_demo_tree_never_touches_disk(client, lib_root):
    client.put("/api/settings", json={"ui_mode": "demo"})
    a = make_folder(client, "演示分类")
    assert not (lib_root / "演示分类").exists()
    client.patch(f"/api/folders/{a['id']}", json={"name": "演示改名"})
    assert not (lib_root / "演示分类").exists() and not (lib_root / "演示改名").exists()
    # 演示模式同步被拒
    r = client.post("/api/folders/sync-disk", json={})
    assert bcode(r) == 403


# ---- 体检建议过滤（BUG-1 保险）----


def test_checkup_filters_illegal_merge_suggestions(client, monkeypatch):
    from app.services import folder_checkup as fc

    class FakeLLM:
        @staticmethod
        def is_configured():
            return True

        @staticmethod
        def _loads_loose(text):
            return json.loads(text)

        @staticmethod
        def chat(messages, **kw):
            return {"content": json.dumps({
                "misclassified": [],
                "merge_suggestions": [
                    {"from": "办公", "to": "办公/自动化/提效", "reason": "看起来相关"},  # 非法：后代
                    {"from": "办公", "to": "办公", "reason": "自身"},  # 非法：自身
                    {"from": "教程A", "to": "教程B", "reason": "兄弟合并"},  # 合法
                ],
                "summary": "s",
            }, ensure_ascii=False)}

    monkeypatch.setattr(fc, "llm_client", FakeLLM)
    result = fc.run_checkup()
    assert [m["from"] for m in result["merge_suggestions"]] == ["教程A"]
    assert len(result["rejected_merges"]) == 2


# ---- BUG-4：链接提取（提取层支持 user/self modal_id 形态）----


def test_extract_aweme_id_user_self_modal(client):
    from app.api.videos import _extract_aweme_id

    url = ("https://www.douyin.com/user/self?from_tab_name=main"
           "&modal_id=7123456789012345002&showSubTab=compilation&showTab=favorite_collection")
    assert _extract_aweme_id(url) == "7123456789012345002"


def test_resolve_diff_import_revives_disk_dir(client, lib_root):
    """差异「导入为分类」：软删残留目录经用户决策后强制导入为正式分类。"""
    a = make_folder(client, "复活测试")
    (lib_root / "复活测试").mkdir(exist_ok=True)
    (lib_root / "复活测试" / "子目录").mkdir(exist_ok=True)
    (lib_root / "复活测试" / "子目录" / "文件.txt").write_text("x", encoding="utf-8")
    with client.application.app_context():
        from app.extensions import db
        from app.models import Folder

        Folder.query.filter_by(id=a["id"]).update({"is_deleted": 1})
        db.session.commit()

    # 同步：有软删历史的目录不自动导入，进差异清单
    r = client.post("/api/folders/sync-disk", json={})
    rep = r.get_json()["data"]
    kinds = [(d["kind"], d["path"]) for d in rep["diffs"]]
    assert ("soft_left", "复活测试") in kinds
    assert "复活测试" not in tree_names(client)

    # 用户决策：导入为分类（含子目录）
    r = client.post("/api/folders/resolve-diff",
                    json={"kind": "soft_left", "path": "复活测试", "action": "import"})
    assert bcode(r) == 0, r.get_data(as_text=True)
    assert set(tree_names(client)) == {"复活测试", "复活测试/子目录"}
