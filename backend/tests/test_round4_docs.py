# -*- coding: utf-8 -*-
"""R4.4 知识库文档浏览页 + MCP 文档工具测试。

覆盖：
- 文档 API：tree 结构契约 / learning 学习区标注 / content 渲染 HTML（表格+代码块）/
  front-matter 返回（date 序列化）/ 路径穿越防御 404 / search 命中与上限 / INDEX.md 渲染
- MCP 文档工具：list_library_docs（排除 INDEX/学习区 + category 过滤）/
  read_library_doc（全文 + 8000 截断）/ list_index（llms.txt + 分类摘要行）
- ask_knowledge folder_id 透传；issue_confirm_token 注册；llms.txt 与注册一致
- agent_tools 三个文档代理 + TOOL_SCHEMAS 补定义
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import app as app_pkg
from mcp_server import tools as mcp_tools

# 测试文档（front-matter + 正文含表格/代码块；各含独有词便于 search 命中断言）
DOC_A = """---
title: 测试文档标题甲
summary: 摘要里独有的词组是摘要词甲
platform: douyin
kb_status: included
tags: [RAG, 测试]
aweme_id: "7500000000000000999"
published: 2026-08-20
---
# 测试文档标题甲

正文段落，包含独有词正文词甲。

| A | B |
|---|---|
| 1 | 2 |

```python
print("code_block_marker")
```
"""

DOC_B = """---
title: 测试文档标题乙
summary: 摘要词乙的说明
platform: bilibili
kb_status: excluded
---
# 测试文档标题乙

另一篇正文内容。
"""

INDEX_MD = """# 大模型

> 一句话：本目录共 2 篇视频身份证（知识库镜像）。

- [测试文档标题甲](测试文档标题甲_000999.md): 摘要里独有的词组是摘要词甲（douyin，included）
"""

LEARN_MD = """# 错题本

学习区文档内容，含独有词学习词。
"""


def _write(lib_root: Path, rel: str, text: str) -> Path:
    """往临时库写文档（目录自动创建）。"""
    p = lib_root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _seed(lib_root: Path) -> None:
    """标准语料：一个分类（含 INDEX.md）+ 一篇 learning 文档。"""
    _write(lib_root, "大模型/测试文档标题甲_000999.md", DOC_A)
    _write(lib_root, "大模型/测试文档标题乙_000999.md", DOC_B)
    _write(lib_root, "大模型/INDEX.md", INDEX_MD)
    _write(lib_root, "learning/错题本/错题1.md", LEARN_MD)


# ---- 文档 API ----


def test_tree_structure(client, lib_root):
    """tree 返回契约字段，分类/库根/INDEX 标注正确。"""
    _seed(lib_root)
    r = client.get("/api/docs/tree").get_json()
    assert r["code"] == 0
    items = {it["rel_path"]: it for it in r["data"]}
    it = items["大模型/测试文档标题甲_000999.md"]
    for key in ("rel_path", "name", "category", "size", "mtime", "is_index", "is_learning"):
        assert key in it, key
    assert it["category"] == "大模型"
    assert it["is_index"] is False and it["is_learning"] is False
    assert items["大模型/INDEX.md"]["is_index"] is True
    assert it["title"] == "测试文档标题甲"
    assert it["summary"] == "摘要里独有的词组是摘要词甲"
    assert it["platform"] == "douyin" and it["kb_status"] == "included"


def test_tree_learning_marked(client, lib_root):
    """learning/ 学习区文档标注 is_learning=True（前端据此置底）。"""
    _seed(lib_root)
    r = client.get("/api/docs/tree").get_json()
    learn = [it for it in r["data"] if it["is_learning"]]
    assert any(it["rel_path"] == "learning/错题本/错题1.md" for it in learn)
    # 分类文档不受影响
    assert all(not it["is_learning"] for it in r["data"]
               if it["rel_path"].startswith("大模型/"))


def test_content_renders_html(client, lib_root):
    """content 后端渲染 HTML：标题/表格/代码块都成标签。"""
    _seed(lib_root)
    r = client.get("/api/docs/content",
                   query_string={"path": "大模型/测试文档标题甲_000999.md"}).get_json()
    assert r["code"] == 0
    html = r["data"]["html"]
    assert "<h1>" in html and "测试文档标题甲" in html
    assert "<table>" in html and "<pre>" in html
    assert "code_block_marker" in html
    assert r["data"]["raw_path"] == "大模型/测试文档标题甲_000999.md"


def test_content_front_matter_json_safe(client, lib_root):
    """front-matter 完整返回；yaml date 序列化为 ISO 字符串。"""
    _seed(lib_root)
    r = client.get("/api/docs/content",
                   query_string={"path": "大模型/测试文档标题甲_000999.md"}).get_json()
    fm = r["data"]["front_matter"]
    assert fm["title"] == "测试文档标题甲"
    assert fm["tags"] == ["RAG", "测试"]
    assert fm["aweme_id"] == "7500000000000000999"
    assert fm["published"] == "2026-08-20"  # date → ISO 字符串


def test_content_traversal_blocked(client, lib_root):
    """路径穿越防御：库外/绝对路径/非 .md 一律 404。"""
    _seed(lib_root)
    for bad in ("../outside.md", "../../secret.md", "..\\..\\x.md",
                "C:/Windows/x.md", "大模型/../../etc.md", "大模型/好文件.txt"):
        r = client.get("/api/docs/content", query_string={"path": bad}).get_json()
        assert r["code"] == 404, bad
    # 缺参数 400
    assert client.get("/api/docs/content").get_json()["code"] == 400


def test_content_missing_doc_404(client, lib_root):
    """库内不存在的 .md → 404 中文提示。"""
    _seed(lib_root)
    r = client.get("/api/docs/content",
                   query_string={"path": "大模型/不存在.md"}).get_json()
    assert r["code"] == 404 and "不存在" in r["msg"]


def test_search_hits_all_surfaces(client, lib_root):
    """search：文件名/标题/摘要/正文四类命中都返回片段。"""
    _seed(lib_root)
    cases = {
        "正文词甲": "正文",       # 正文命中
        "测试文档标题甲": "标题",  # 标题命中（INDEX.md 同词只算正文，取全部结果判定）
        "摘要词甲": "摘要",       # summary 命中
        "错题1": "文件名",        # 文件名命中（learning 文档）
    }
    for q, surface in cases.items():
        r = client.get("/api/docs/search", query_string={"q": q}).get_json()
        assert r["code"] == 0 and r["data"]["total"] >= 1, q
        hits = r["data"]["results"]
        assert any(surface in h["hit_in"] for h in hits), (q, [h["hit_in"] for h in hits])
        assert all(h["snippet"] for h in hits), q
    # 空关键词 400
    assert client.get("/api/docs/search", query_string={"q": "  "}).get_json()["code"] == 400


def test_search_cap_50(client, lib_root):
    """search 结果上限 50 条（防全库命中撑爆上下文）。"""
    for i in range(60):
        _write(lib_root, f"未分类/命中文档{i:02d}_abcdef.md",
               f"---\ntitle: 命中文档{i:02d}\nsummary: 共有关键词命中\n---\n# 命中文档{i:02d}\n\n共有关键词正文。\n")
    r = client.get("/api/docs/search", query_string={"q": "共有关键词"}).get_json()
    assert r["code"] == 0 and len(r["data"]["results"]) == 50


def test_index_md_renders(client, lib_root):
    """INDEX.md 无 front-matter 照常渲染（浏览器里也能读索引）。"""
    _seed(lib_root)
    r = client.get("/api/docs/content",
                   query_string={"path": "大模型/INDEX.md"}).get_json()
    assert r["code"] == 0
    assert r["data"]["front_matter"] == {}
    assert "一句话" in r["data"]["html"]


# ---- MCP 文档工具 ----


def test_mcp_list_library_docs(client, lib_root):
    """list_library_docs：轻量字段；排除 INDEX/学习区；category 过滤生效。"""
    _seed(lib_root)
    r = mcp_tools.list_library_docs()
    rels = [d["rel_path"] for d in r["docs"]]
    assert "大模型/测试文档标题甲_000999.md" in rels
    assert not any(p.endswith("INDEX.md") for p in rels)      # 索引不入清单
    assert not any(p.startswith("learning/") for p in rels)   # 学习区不入清单
    doc = next(d for d in r["docs"] if d["title"] == "测试文档标题甲")
    for key in ("rel_path", "title", "summary", "platform", "kb_status"):
        assert key in doc, key
    # category 过滤
    r2 = mcp_tools.list_library_docs(category="大模型")
    assert all(d["rel_path"].startswith("大模型/") for d in r2["docs"])
    r3 = mcp_tools.list_library_docs(category="不存在的分类")
    assert r3["docs"] == [] and r3["total"] == 0


def test_mcp_read_library_doc_and_truncation(client, lib_root):
    """read_library_doc：全文含 front-matter；超 8000 截断；穿越/不存在报错。"""
    _seed(lib_root)
    r = mcp_tools.read_library_doc("大模型/测试文档标题甲_000999.md")
    assert r["rel_path"] == "大模型/测试文档标题甲_000999.md"
    assert r["title"] == "测试文档标题甲"
    assert "title: 测试文档标题甲" in r["content"]  # front-matter 原文在内
    assert "正文词甲" in r["content"] and r["truncated"] is False
    # 超长截断
    _write(lib_root, "未分类/长文_abcdef.md", "# 长文\n\n" + "长" * 10000)
    long_doc = mcp_tools.read_library_doc("未分类/长文_abcdef.md")
    assert long_doc["truncated"] is True
    assert len(long_doc["content"]) <= 8000 + len("…已截断")
    # 穿越与不存在 → 中文报错
    import pytest

    with pytest.raises(RuntimeError, match="路径非法"):
        mcp_tools.read_library_doc("../逃逸.md")
    with pytest.raises(RuntimeError, match="不存在"):
        mcp_tools.read_library_doc("大模型/没有这篇.md")


def test_mcp_list_index(client, lib_root):
    """list_index：llms.txt 全文 + 各分类 INDEX.md 摘要行。"""
    _seed(lib_root)
    from app.services import library_index

    with app_pkg._current_app.app_context():
        library_index.rebuild_all_index()
    r = mcp_tools.list_index()
    assert "视频知识库" in r["llms_txt"]          # 库根 llms.txt 四段式
    cats = {c["category"]: c for c in r["indexes"]}
    assert "大模型" in cats
    assert "本目录共" in cats["大模型"]["summary"]   # INDEX.md 摘要行
    assert cats["大模型"]["index_path"] == "大模型/INDEX.md"
    assert not any(c["category"].startswith("learning") for c in r["indexes"])


def test_ask_knowledge_folder_id_passthrough(client, monkeypatch):
    """ask_knowledge 的 folder_id 透传到 qa_service.ask。"""
    captured: dict = {}

    def _fake_ask(question, folder_id=None, session_id=None, deep_think=None,
                  knowledge_expand=None):
        captured["question"] = question
        captured["folder_id"] = folder_id
        return {"answer": "答案", "intent": "kb_qa", "sources": []}

    monkeypatch.setattr("app.services.qa_service.ask", _fake_ask)
    r = mcp_tools.ask_knowledge("问题甲", folder_id=42)
    assert r["answer"] == "答案" and captured["folder_id"] == 42
    # 不传 folder_id → None（契约向后兼容）
    mcp_tools.ask_knowledge("问题乙")
    assert captured["folder_id"] is None
    # agent_tools 代理同样透传
    from app.services import agent_tools

    agent_tools.ask_knowledge("问题丙", folder_id=7)
    assert captured["folder_id"] == 7


def test_issue_confirm_token_registered(client):
    """issue_confirm_token 注册为 MCP 工具（危险确认闭环）。"""
    from mcp_server.server import build_server

    names = {t.name for t in asyncio.run(build_server().list_tools())}
    assert "issue_confirm_token" in names
    assert {"list_library_docs", "read_library_doc", "list_index"} <= names


def test_llms_txt_matches_registration(client):
    """llms.txt 接口清单与 build_server 注册集合双向一致。"""
    import re

    import mcp_server
    from mcp_server.server import build_server

    names = {t.name for t in asyncio.run(build_server().list_tools())}
    text = (Path(mcp_server.__file__).resolve().parent / "llms.txt") \
        .read_text(encoding="utf-8")
    listed = set(re.findall(r"^\| ([a-z][a-z0-9_]*) \|", text, re.M))
    assert listed == names, (sorted(names - listed), sorted(listed - names))
    assert "知识库文档层" in text  # 文档层一节存在


def test_agent_tools_doc_proxies_and_schemas(client, lib_root):
    """agent_tools 三个文档代理可执行；TOOL_SCHEMAS 补齐定义。"""
    _seed(lib_root)
    from app.services import agent_orchestrator as ao
    from app.services import agent_tools

    r = agent_tools.call("list_library_docs", {})
    assert any(d["title"] == "测试文档标题甲" for d in r["docs"])
    r2 = agent_tools.call("read_library_doc",
                          {"path": "大模型/测试文档标题甲_000999.md"})
    assert "正文词甲" in r2["content"]
    r3 = agent_tools.call("list_index", {})
    assert "llms_txt" in r3 and "indexes" in r3
    names = {s["function"]["name"] for s in ao.TOOL_SCHEMAS}
    assert {"list_library_docs", "read_library_doc", "list_index"} <= names
    ask_schema = next(s for s in ao.TOOL_SCHEMAS
                      if s["function"]["name"] == "ask_knowledge")
    assert "folder_id" in ask_schema["function"]["parameters"]["properties"]
