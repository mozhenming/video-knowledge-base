# -*- coding: utf-8 -*-
"""
冒烟测试脚本（快速巡检核心功能，找回归 bug）

职责：一条命令把核心 API 链路全部打一遍——登录/设置/采集/看板/问答/搜索/导出/
     分类/知识页/v4 新增（演示模式/知识扩展/待补清单/体检/token/CDP），输出中文报告。
用途：改完代码或更新版本后先跑本脚本（约 2 分钟），绿了再走 UI 手动巡检。

用法（先启动服务）：
    1. 双击 start.bat（或 python backend/run.py --no-browser）
    2. .venv/Scripts/python.exe backend/scripts/smoke_test.py [--port 5000] [--password 你的密码]
"""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

# 保证任意目录运行都能导入 app 包（供实体目录检查）
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

RESULTS: list[tuple[str, bool, str]] = []



class _SafeResp:
    """P1-7（20261111）：容错响应壳（.json() 返回已解析 dict；status_code 透传——
    20261111 发行部署轮迭代：检查项用 r.status_code 原炸 AttributeError）。"""
    def __init__(self, data, status_code=0):
        self._data = data
        self.status_code = status_code
    def json(self):
        return self._data


class _SafeClient:
    """P1-7（20261111）：单项容错——任一请求超时/异常记 FAIL 继续跑（此前一项
    ReadTimeout(180s) 全脚本中断、后续检查全不跑）。"""
    def __init__(self, inner):
        self._inner = inner
    def _safe(self, fn, *a, **kw):
        try:
            resp = fn(*a, **kw)
            try:
                data = resp.json()
            except Exception:
                data = {}  # 非 JSON 响应（如 /help HTML 页）：只透传 status_code
            return _SafeResp(data, getattr(resp, "status_code", 0))
        except Exception as exc:
            return _SafeResp({"code": -1, "msg": f"请求失败（容错继续）：{str(exc)[:50]}"}, 0)
    def get(self, url, **kw):
        return self._safe(self._inner.get, url, **kw)
    def post(self, url, **kw):
        return self._safe(self._inner.post, url, **kw)
    def put(self, url, **kw):
        return self._safe(self._inner.put, url, **kw)
    def patch(self, url, **kw):  # 20261111 发行部署轮迭代：原缺 patch——v4 改名检查炸 AttributeError
        return self._safe(self._inner.patch, url, **kw)
    def delete(self, url, **kw):
        return self._safe(self._inner.delete, url, **kw)


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一条结果并打印（容错 GBK 终端——emoji 等字符转义输出）。"""
    RESULTS.append((name, ok, detail))
    mark = "PASS" if ok else "FAIL"
    line = f"  [{mark}] {name}" + (f"  —— {detail}" if detail else "")
    try:
        print(line)
    except UnicodeEncodeError:
        # Windows GBK 控制台打不出 emoji/生僻字符时降级打印（不让测试崩）
        print(line.encode("gbk", errors="replace").decode("gbk"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--password", default="admin123", help="登录密码（改过密码时传入）")
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}"

    print("=" * 56)
    print("冒烟测试开始（目标服务：", base, "）")
    print("=" * 56)

    c = _SafeClient(httpx.Client(base_url=base, timeout=180.0))  # AI 调用可能慢；P1-7 单项容错

    # ---------- 1. 健康与登录 ----------
    print("\n【1】健康与登录")
    try:
        r = c.get("/api/health").json()
        check("服务健康（DB+向量扩展）", r.get("code") == 0, str(r.get("data", "")))
    except Exception as exc:
        check("服务健康", False, f"连不上服务？请先双击 start.bat —— {exc}")
        print("\n服务未启动，后续测试无法进行。")
        return 1

    r = c.post("/api/auth/login", json={"username": "admin", "password": args.password}).json()
    check("登录 admin", r.get("code") == 0, r.get("msg") if r.get("code") else "")
    if r.get("code") != 0:
        print("\n登录失败，请用 --password 传入当前密码，或在登录页用「忘记密码」重置。")
        return 1

    r = c.get("/api/auth/me").json()
    check("会话保持（/auth/me）", r.get("code") == 0)

    # ---------- 2. 设置类 ----------
    print("\n【2】设置与模型")
    r = c.get("/api/settings").json()
    check("读取设置", r.get("code") == 0)
    s = (r.get("data") or {})
    if s.get("llm_base_url") and s.get("llm_model"):
        r = c.post("/api/settings/test-llm", headers={"X-Quiet": "1"}).json()
        check("LLM 测试连接", (r.get("data") or {}).get("ok", False), (r.get("data") or {}).get("message", "")[:50])
    else:
        check("LLM 测试连接", True, "跳过（未配置模型，AI 功能降级属正常）")

    r = c.get("/api/settings/model-templates").json()
    check("模型参数模板列表", r.get("code") == 0 and len(r.get("data", [])) >= 5,
          f"{len(r.get('data', []))} 套模板")

    r = c.get("/api/settings/profiles").json()
    check("模型配置套读取", r.get("code") == 0)

    r = c.get("/api/settings/data-root").json()
    check("数据目录查询", r.get("code") == 0, (r.get("data") or {}).get("data_dir", "")[-40:])

    r = c.get("/api/settings/browse-dir").json()
    check("目录浏览·磁盘根", r.get("code") == 0 and len((r.get("data") or {}).get("dirs", [])) >= 1)
    drives = (r.get("data") or {}).get("dirs", [])
    if drives:
        r2 = c.get("/api/settings/browse-dir", params={"path": drives[0]}).json()
        check("目录浏览·进入子目录", r2.get("code") == 0, f"进入 {drives[0]}")
        if r2.get("code") == 0 and r2["data"]["dirs"]:
            r3 = c.get("/api/settings/browse-dir", params={"path": r2["data"]["dirs"][0]}).json()
            detail = r3["data"]["current"][-30:] if r3.get("code") == 0 else r3.get("msg", "")
            check("目录浏览·点击子文件夹", r3.get("code") == 0, detail)

    # 产物路径清单 + 缓存管理（第 21 轮：可见可设一键清）
    r = c.get("/api/settings/storage-paths").json()
    items = {i["key"]: i for i in (r.get("data") or {}).get("items", [])}
    check("产物路径清单 10 项", r.get("code") == 0 and len(items) >= 10,
          "、".join(sorted(items))[:60])
    check("缓存项可见（含大小/路径）",
          "cache" in items and "size_bytes" in items.get("cache", {}),
          items.get("cache", {}).get("path", "")[-30:])
    r = c.post("/api/settings/clear-cache").json()
    check("清理缓存按钮", r.get("code") == 0, r.get("msg", "")[:30])
    # 缓存路径防删库校验：指向 data 目录应被拒
    r = c.get("/api/settings/data-root").json()
    data_dir = (r.get("data") or {}).get("data_dir", "")
    if data_dir:
        r2 = c.post("/api/settings/storage-paths", json={"cache": data_dir}).json()
        check("缓存路径防删库拦截", r2.get("code") != 0, r2.get("msg", "")[:30])

    # ---------- 3. 登录态 ----------
    print("\n【3】登录态（Cookie）")
    r = c.get("/api/accounts").json()
    check("账号列表", r.get("code") == 0)
    test_text = "User-Agent: Mozilla\nCookie: sessionid=smoketest123456; sid_tt=abcdef123456\nAccept: */*"
    r = c.post("/api/accounts/parse-cookie", json={"text": test_text}).json()
    d = (r.get("data") or {})
    check("Cookie 智能识别", r.get("code") == 0 and d.get("ok"), d.get("message", "")[:40])
    r = c.post("/api/accounts/manual", json={"cookie": test_text}).json()
    check("假 Cookie 被正确拦截（分类提示）", r.get("code") == 1002,
          (r.get("data") or {}).get("reason", r.get("msg", "")[:30]))

    # ---------- 4. 采集与看板 ----------
    print("\n【4】采集与项目看板")
    r = c.get("/api/tasks/collects/options").json()
    check("收藏夹列表/登录态引导", r.get("code") in (0, 1002), r.get("msg", "")[:30])

    r = c.get("/api/projects").json()
    # v13：空库（新装/清库后）返回空列表也是正确状态——code==0 即功能正常，
    # 数量仅在详情中体现；有项目时才继续跑看板子检查
    check("项目列表", r.get("code") == 0,
          f"{len(r.get('data', []))} 个项目" + ("（空库，跳过看板子检查）" if not r.get("data") else ""))
    projects = r.get("data", [])
    first_vid = None
    # 找第一个**有视频**的项目（空项目/新装清库后 0 视频是合法状态，不误报）
    board_pid = None
    for p in projects:
        rr = c.get(f"/api/projects/{p['id']}/videos", params={"page_size": 1}).json()
        if (rr.get("data") or {}).get("total", 0) >= 1:
            board_pid = p["id"]
            break
    if board_pid is not None:
        pid = board_pid
        r = c.get(f"/api/projects/{pid}/videos", params={"page_size": 5}).json()
        check("看板视频卡片", r.get("code") == 0 and (r.get("data") or {}).get("total", 0) >= 1,
              f"共 {r.get('data', {}).get('total', 0)} 张")
        items = (r.get("data") or {}).get("items", [])
        if items:
            first_vid = items[0]["id"]
            check("卡片四要素（封面/标题/链接/关键词）",
                  all(items[0].get(k) for k in ("cover_url", "title", "video_url")))
            r = c.get(f"/api/videos/{first_vid}").json()
            check("身份证详情", r.get("code") == 0)
            r = c.get(f"/api/projects/{pid}/videos", params={"page_size": 5, "q": "Agent"}).json()
            check("本地筛选", r.get("code") == 0)
            r = c.post(f"/api/projects/{pid}/export", json={"format": "xlsx"}).json()
            check("导出 Excel", r.get("code") == 0, (r.get("data") or {}).get("filename", "")[:30])
            r = c.post(f"/api/projects/{pid}/export", json={"format": "docx"}).json()
            check("导出 Word", r.get("code") == 0)
    elif projects:
        print("  [SKIP] 看板子检查 —— 项目下均无视频（新装/清库后合法，种数据后再验）")

    # ---------- 5. 分类与知识页 ----------
    print("\n【5】分类文件夹与知识页")
    r = c.get("/api/folders/paths").json()
    # v5 两棵树分离：演示模式=预置树(19节点)；正式模式=磁盘实体目录（数量取决于用户建了几层）
    mode = (c.get("/api/settings").json().get("data") or {}).get("ui_mode", "demo")
    # v13：演示模式必须有预置树；正式模式空目录是合法状态（新装/清库后）——code==0 即通过
    if mode == "demo":
        check("分类树", r.get("code") == 0 and len(r.get("data", [])) >= 10,
              f"演示模式 {len(r.get('data', []))} 个分类（预置树应≥10）")
    else:
        check("分类树", r.get("code") == 0,
              f"正式模式 {len(r.get('data', []))} 个分类" + ("（空目录合法）" if not r.get("data") else ""))
    # v4：实体目录只在「正式模式」创建（演示模式不写磁盘是设计行为）
    c.put("/api/settings", json={"ui_mode": "real"})
    # 通过 API 取真实数据目录（脚本可能跑在自定义/临时数据目录上——
    # 直接 import app.config 拿到的是进程启动时路径，服务端自定义目录会误报，v7 修复）
    from pathlib import Path  # type: ignore

    data_dir = Path(c.get("/api/settings/data-root").json()["data"]["data_dir"])
    r = c.post("/api/folders", json={"name": f"冒烟_{uuid.uuid4().hex[:6]}"}).json()
    check("新建分类（正式模式）", r.get("code") == 0)
    if r.get("code") == 0:
        fid = r["data"]["id"]

        lib = data_dir / "library" / r["data"]["path"]
        check("分类实体目录创建（正式模式）", lib.is_dir(), str(lib)[-40:])
        # dry_run：校验链路但不真开资源管理器（冒烟测试反复跑曾弹出一堆「文档/此电脑」窗口）
        r2 = c.post(f"/api/folders/{fid}/reveal", json={"dry_run": True}).json()
        check("📂 打开资源管理器（dry_run）", r2.get("code") == 0, r2.get("msg", "")[:20])
        r3 = c.delete(f"/api/folders/{fid}").json()
        check("删除测试分类（清理）", r3.get("code") == 0, (r3.get("msg") or "")[:20])
    # 演示模式：新建分类应不落磁盘
    c.put("/api/settings", json={"ui_mode": "demo"})
    r = c.post("/api/folders", json={"name": f"演_{uuid.uuid4().hex[:6]}"}).json()
    if r.get("code") == 0:
        fid = r["data"]["id"]

        lib = data_dir / "library" / r["data"]["path"]
        check("演示模式不写磁盘（v4）", not lib.is_dir())
        r2 = c.post(f"/api/folders/{fid}/reveal").json()
        check("演示模式📂给引导（v4）", r2.get("code") == 403)
        c.delete(f"/api/folders/{fid}")
    c.put("/api/settings", json={"ui_mode": "real"})  # 测后置正式模式

    # ---------- 6. 问答 ----------
    print("\n【6】知识库问答")
    r = c.post("/api/qa/ask", json={"question": "我收藏过开源工具吗"}).json()
    d = (r.get("data") or {})
    check("找视频分流", r.get("code") == 0 and d.get("intent") == "find_video",
          f"命中 {len(d.get('videos') or [])} 个视频")
    # v11 相关性校验后：命中→[知识库]标注；弱命中被正确拦截→诚实未收录（二者皆合法）
    honest_miss = bool(d.get("unanswered")) and len(d.get("options") or []) == 3
    check("来源标注 [知识库]", "[知识库]" in (d.get("answer") or "") or bool(d.get("videos")) or honest_miss)
    r = c.post("/api/qa/ask", json={"question": "你好"}).json()
    check("闲聊分流", (r.get("data") or {}).get("intent") == "chitchat")
    r = c.post("/api/qa/ask", json={"question": "我收藏过火星火箭发射教程吗"}).json()
    d = (r.get("data") or {})
    check("未收录诚实性（三选项）", d.get("unanswered") and len(d.get("options") or []) == 3)
    r = c.post("/api/qa/ask", json={"question": "Agent的记忆模块怎么实现"}).json()
    d = (r.get("data") or {})
    check("问知识分流（不回欢迎语）", d.get("intent") == "knowledge"
          and "知识库助手" not in (d.get("answer") or "")[:20],
          (d.get("answer") or "")[:30])

    r = c.get("/api/qa/sessions").json()
    check("会话历史", r.get("code") == 0)
    sessions = r.get("data", [])
    if sessions:
        sid = sessions[0]["session_id"]
        r = c.delete(f"/api/qa/sessions/{sid}").json()
        check("删除会话", r.get("code") == 0)

    # ---------- 7. 智能搜索 ----------
    print("\n【7】智能搜索")
    r = c.post("/api/search/start", json={"query": "AI 生成视频剪辑工具"}).json()
    d = r.get("data") or {}  # data 可能为 null（无 Cookie 时 1002 业务拦截）——or {} 防御
    ok = r.get("code") in (0, 1002)
    detail = "多方向结果" if d.get("stage") == "results" else d.get("msg", r.get("msg", ""))[:30]
    check("发起搜索（澄清或结果）", ok, detail)
    if d.get("stage") == "results":
        groups = d.get("groups") or []
        items = (groups[0].get("items") or []) if groups else []
        check("分组与四维分", len(groups) >= 1 and (not items or "scores" in items[0]),
              f"{len(groups)} 组")
    r = c.get("/api/search/records").json()
    check("搜索记录", r.get("code") == 0)

    # ---------- 8. 状态与审计 ----------
    print("\n【8】状态与审计")
    r = c.get("/api/stats/overview").json()
    check("状态概览", r.get("code") == 0)
    r = c.get("/api/stats/knowledge-health").json()
    check("知识库体检", r.get("code") == 0)
    r = c.get("/api/stats/audit").json()
    check("审计日志", r.get("code") == 0)

    # ---------- 9. v4 新增（修复回归） ----------
    print("\n【9】v4 新增（修复回归）")
    # 500 防线：PATCH 含 vector_rebuilt 字段（保存重建向量不再 500）
    if first_vid:
        r = c.patch(f"/api/videos/{first_vid}", json={"title": "冒烟改名"}).json()
        check("PATCH 含 vector_rebuilt（v4 图6）", r.get("code") == 0
              and "vector_rebuilt" in (r.get("data") or {}), r.get("msg", "")[:30])
    # 无 Cookie 单条入库（真实网络失败给中文引导也算链路通）
    r = c.post("/api/videos/manual-import",
               json={"url": "https://www.douyin.com/video/7123456789012345001"}).json()
    check("无Cookie链接入库链路（v4）", r.get("code") in (0, 1002), r.get("msg", "")[:30])
    # 待补清单语义：web_search 不写清单，skip 写；编辑/解决/删除
    r = c.post("/api/qa/ask", json={"question": "我收藏过火星采矿教程吗"}).json()
    d = (r.get("data") or {})
    before = len(c.get("/api/qa/unanswered").json().get("data", []))
    if d.get("options"):
        c.post("/api/qa/unanswered-action", json={
            "session_id": d.get("session_id"), "question": "我收藏过火星采矿教程吗",
            "option": "web_search"})
        after = len(c.get("/api/qa/unanswered").json().get("data", []))
        check("转搜索不污染待补清单（v4）", after == before)
        c.post("/api/qa/unanswered-action", json={
            "session_id": d.get("session_id"), "question": "火星采矿测试条目", "option": "skip"})
        items = c.get("/api/qa/unanswered").json().get("data", [])
        hit = [i for i in items if "火星采矿测试条目" in (i.get("question") or "")]
        check("skip 才写待补清单（v4）", len(hit) == 1)
        if hit:
            iid = hit[0]["id"]
            c.patch(f"/api/qa/unanswered/{iid}", json={"question": "火星采矿测试条目-已编辑"})
            items2 = c.get("/api/qa/unanswered").json().get("data", [])
            check("待补清单编辑（v4）", any("已编辑" in (x.get("question") or "") for x in items2))
            r4 = c.post(f"/api/qa/unanswered/{iid}/resolve").json()
            r5 = c.delete(f"/api/qa/unanswered/{iid}").json()
            check("待补清单解决/删除（v4）",
                  r4.get("code") == 0 and r5.get("code") == 0,
                  f"resolve={r4.get('code')} del={r5.get('code')}")
    # 知识扩展（无 LLM 时给引导/降级，不 500）
    r = c.post("/api/qa/ask", json={"question": "量子隧穿效应是什么", "knowledge_expand": True}).json()
    check("知识扩展开关链路（v4）", r.get("code") in (0, 1001),
          str((r.get("data") or {}).get("intent", ""))[:20])
    # token by_model
    r = c.get("/api/stats/overview").json()
    check("token by_model 字段（v4）", "by_model" in ((r.get("data") or {}).get("token_30d") or {}))
    # 分类体检
    r = c.get("/api/folders/checkup/estimate").json()
    check("体检 token 预估（v4）", r.get("code") == 0
          and (r.get("data") or {}).get("estimate_tokens", 0) > 0)
    r = c.post("/api/folders/checkup").json()
    check("体检链路（v4，无LLM给引导）", r.get("code") in (0, 1001), r.get("msg", "")[:30])
    # 演示模式拦截采集
    c.put("/api/settings", json={"ui_mode": "demo"})
    r = c.post("/api/tasks/collect", json={"collects_id": "1001", "collects_name": "x"}).json()
    check("演示模式拦采集（v4）", r.get("code") == 403, r.get("msg", "")[:30])
    c.put("/api/settings", json={"ui_mode": "real"})
    # 清除演示资料（真实执行——需要恢复演示数据时跑 scripts/seed_demo.py --force）
    r = c.post("/api/settings/clear-demo").json()
    check("一键清除演示资料（v4）", r.get("code") == 0, r.get("msg", "")[:30])
    # CDP 端点存在（不实测弹窗——无浏览器环境报错属正常）
    r = c.post("/api/accounts/cdp-cookie", headers={"X-Quiet": "1"})
    check("CDP 读取端点可达（v4）", r.status_code in (200, 500), f"http {r.status_code}")
    # help 页可达
    r = c.get("/help")
    check("/help 帮助页可达（v4）", r.status_code == 200)
    # 知识图谱三端点（BUG-NEW-1 防逃逸补覆盖：此前冒烟零覆盖图谱——tiktoken 缺失
    # 致 exe 图谱入图/检索/可视化全降级多日未被回归发现）
    r = c.get("/api/settings/kg/graph").json()
    check("图谱统计端点（BUG-NEW-1）", r.get("code") == 0, str(r.get("data"))[:40])
    r = c.get("/api/settings/kg/view").json()
    check("图谱可视化端点（BUG-NEW-1）", r.get("code") == 0, str(r.get("data"))[:40])
    # 图谱检索无独立端点（QA 问答内部 kg_context 并入）——检索链路由 10 用例 QA 项覆盖

    # ---------- 汇总 ----------
    def _safe_print(text: str) -> None:
        """GBK 终端容错打印（emoji 可能无法编码）。"""
        try:
            print(text)
        except UnicodeEncodeError:
            print(text.encode("gbk", errors="replace").decode("gbk"))

    _safe_print("\n" + "=" * 56)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [name for name, ok, _ in RESULTS if not ok]
    _safe_print(f"汇总：{passed}/{len(RESULTS)} 通过")
    if failed:
        _safe_print("失败项：")
        for name in failed:
            _safe_print(f"  x {name}")
        _safe_print("\n请把本报告截图或复制给开发者定位。")
        return 1
    _safe_print("全部通过 ✅ 可以开始 UI 手动巡检（见《用户验收测试清单》冒烟巡检）。")
    _safe_print("提示：冒烟含「清除演示资料」用例——如需恢复演示数据执行：")
    _safe_print("  .venv\\Scripts\\python.exe backend\\scripts\\seed_demo.py --force")
    return 0


if __name__ == "__main__":
    sys.exit(main())
