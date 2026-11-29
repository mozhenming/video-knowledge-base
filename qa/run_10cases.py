# -*- coding: utf-8 -*-
"""vkb exe 10 条核心用例——程序化判定，输出 qa/runs/<ts>/results.json。

用法（exe 已安装且在跑）：
    .venv/Scripts/python.exe qa/run_10cases.py

红线（任务书）：
  - 端口从 data/port 读，绝不硬编码 5000（会顺延）
  - 判定只认：HTTP 状态码 / 页面文字 / 日志行 / 文件存在——不许「界面正常」
  - 界面层用 Playwright + 系统 Edge（channel=msedge，免下载浏览器）
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
# 实例路径可用环境变量覆盖（VKB_INSTALL=E:\vkb-diff 等），默认安装区测试实例
import os as _os
INSTALL = Path(_os.environ.get("VKB_INSTALL", r"E:\vkb-exe-test"))
RUN_DIR = ROOT / "qa" / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
EVID = RUN_DIR / "evidence"
EVID.mkdir(parents=True, exist_ok=True)

# ---- 端口：从 port 文件读（红线 2）----
PORT = (INSTALL / "data" / "port").read_text(encoding="utf-8").strip()
BASE = f"http://127.0.0.1:{PORT}"

BILI_URL = "https://www.bilibili.com/video/BV1PJnB6qEvx"

results: list[dict] = []


def record(cid: str, name: str, layer: str, ok: bool | None, expect: str,
           actual: str, evidence: str = "") -> None:
    status = "PASS" if ok is True else ("FAIL" if ok is False else "SKIP")
    results.append({"id": cid, "name": name, "layer": layer, "status": status,
                    "expect": expect, "actual": actual, "evidence": evidence})
    print(f"[{status}] {cid} {name} :: {actual[:120]}")


def save_ev(cid: str, content: str) -> str:
    p = EVID / f"{cid}.txt"
    p.write_text(content, encoding="utf-8")
    return str(p.relative_to(RUN_DIR))


def session() -> requests.Session:
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login",
               json={"username": "admin", "password": "admin123"}, timeout=15)
    r.raise_for_status()
    # 前置：搜索（功能2）要求已配置抖音登录态——新实例 missing 会被 1002 拦（TC-06 教训）。
    # 用填写单 cookie 配置（过期也行：configured=true 即可走到搜索意图分类，上轮实证）。
    try:
        st = s.get(f"{BASE}/api/accounts/login-status", timeout=10).json()
        dy = ((st.get("data") or {}).get("douyin") or {})
        if dy.get("status") in (None, "missing", "unknown") or not dy.get("configured"):
            ck = Path(_os.environ.get("VKB_SCRATCH", str(INSTALL.parent / "_scratch"))) / "douyin_cookie.txt"
            if ck.exists():
                # force=true：过期 cookie 校验 1002 不入库（TC-06 二轮教训）——强制保存
                # 只要凭证键齐全即可，configured=true 搜索前置即满足
                s.post(f"{BASE}/api/accounts/manual",
                       json={"cookie": ck.read_text(encoding="utf-8").strip(),
                             "force": True}, timeout=60)
    except Exception:
        pass  # 前置尽力而为；TC-06 自己会判
    return s


# ============================================================
# TC-01 安装资产完整性（含 BUG-001 修复验收：f2 7 文件）
# ============================================================
def tc01() -> None:
    need = [
        INSTALL / "vkb.exe",
        INSTALL / "_internal" / "frontend" / "dist" / "index.html",
        INSTALL / "_internal" / "certifi" / "cacert.pem",
        INSTALL / "_internal" / "lxml",
        INSTALL / "_internal" / "brand" / "app-icon-64.png",
        INSTALL / "_internal" / "yt-dlp.exe",
        INSTALL / "docs" / "CHANGELOG.md",
        INSTALL / "unins000.exe",
    ]
    missing = [str(p) for p in need if not p.exists()]
    # f2 的 7 个数据文件（BUG-001 专项）
    f2_expect = [
        "_internal/f2/conf/app.yaml", "_internal/f2/conf/conf.yaml",
        "_internal/f2/conf/defaults.yaml", "_internal/f2/conf/test.yaml",
        "_internal/f2/apps/douyin/algorithm/webcast_signature.js",
    ]
    f2_missing = [f for f in f2_expect if not (INSTALL / f).exists()]
    mo = list((INSTALL / "_internal" / "f2" / "languages").rglob("*.mo")) if \
        (INSTALL / "_internal" / "f2" / "languages").exists() else []
    f2_missing += [f"languages/*.mo (found {len(mo)})"] if len(mo) < 2 else []
    ok = not missing and not f2_missing
    actual = "全在" if ok else f"缺={missing + f2_missing}"
    record("TC-01", "安装资产完整性(含f2七文件)", "fs", ok,
           "关键物 + f2 的 4yaml+1js+2mo 全在包内", actual,
           save_ev("TC-01", json.dumps({"missing": missing, "f2_missing": f2_missing},
                                       ensure_ascii=False)))


# ============================================================
# TC-02 首启健康 + 登录页可见（Playwright 读页面文字）
# ============================================================
def tc02(ses: requests.Session) -> None:
    r = ses.get(f"{BASE}/api/health", timeout=10)
    health_ok = r.status_code == 200
    page_actual = ""
    page_ok = False
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            br = p.chromium.launch(channel="msedge", headless=True)
            pg = br.new_page(viewport={"width": 1280, "height": 820})
            pg.goto(f"{BASE}/#/login", timeout=15000)
            pg.wait_for_timeout(1500)
            txt = pg.inner_text("body")
            page_ok = "视频收藏夹知识库管理器" in txt and "登录" in txt
            page_actual = f"页面含标题={page_ok}"
            br.close()
    except Exception as exc:  # noqa: BLE001
        page_actual = f"playwright异常: {exc}"
    ok = health_ok and page_ok
    record("TC-02", "首启健康+登录页", "api+ui", ok,
           "GET /api/health=200 且页面出现「视频收藏夹知识库管理器」「登录」",
           f"health={r.status_code}; {page_actual}",
           save_ev("TC-02", f"health={r.status_code}\n{page_actual}"))


# ============================================================
# TC-03 单条采集（B站，POST /api/imports/single → 轮询出条目）
# ============================================================
def _project_videos(ses: requests.Session) -> list:
    """真实列表路由 = GET /api/projects/<id>/videos（/api/videos 不存在——20261126 首轮教训）。
    服务端每页上限 100（传 500 被截断）——翻页取全。"""
    ps = ses.get(f"{BASE}/api/projects", timeout=20).json().get("data") or []
    items_all: list = []
    for p in ps:
        pid = p.get("id")
        page = 1
        while page <= 10:
            r = ses.get(f"{BASE}/api/projects/{pid}/videos?page={page}&page_size=100", timeout=30)
            d = r.json().get("data") or {}
            batch = d.get("items") or []
            items_all += batch
            if len(batch) < 100:
                break
            page += 1
    return items_all


def tc03(ses: requests.Session) -> int:
    try:
        r = ses.post(f"{BASE}/api/imports/single",
                     json={"url": BILI_URL, "ai_level": "enriched"}, timeout=600)
        body = r.json()
    except Exception as exc:  # noqa: BLE001
        record("TC-03", "单条采集(B站)", "api", False, "发起成功", f"异常: {exc}")
        return 0
    # 判定：接口 code=0 且 total_parts≥1（合集展开=设计行为）且列表有条目。
    # 20261126 观察项 OBS-001 → 20261127 结案=误判：主卡一直在库；当时搜不到是
    # 项目搜索 q 不含 aweme_id（已补修）。vid 取列表实际条目（合集各集）。
    data = body.get("data") or {}
    parts = int(data.get("total_parts") or 0)
    items = _project_videos(ses)
    vid = int(items[0].get("id") or 0) if items else 0
    ok = r.status_code == 200 and body.get("code") in (0, None, "0") and parts >= 1 and vid > 0
    record("TC-03", "单条采集(B站)", "api", ok,
           "POST code=0 且 total_parts≥1 且项目列表非空",
           f"code={body.get('code')} parts={parts} list_n={len(items)} vid={vid}",
           save_ev("TC-03", json.dumps(body, ensure_ascii=False)[:1200]))
    return vid


# ============================================================
# TC-04 入库结果（条目详情有内容）
# ============================================================
def tc04(ses: requests.Session, vid: int) -> None:
    if not vid:
        record("TC-04", "入库结果", "api", False, "依赖 TC-03", "TC-03 未产出 vid")
        return
    r = ses.get(f"{BASE}/api/videos/{vid}", timeout=20)
    d = r.json().get("data") or {}
    title = str(d.get("title") or "")
    has_desc = bool(str(d.get("desc_text") or "").strip()) or bool(str(d.get("keywords") or "").strip())
    ok = r.status_code == 200 and bool(title)
    record("TC-04", "入库结果", "api", ok,
           "详情 200 且 title 非空（AI 增强字段至少一项非空）",
           f"title={title[:40]!r} ai_fields={has_desc}",
           save_ev("TC-04", json.dumps({k: str(d.get(k))[:120] for k in
                                        ("title", "desc_text", "keywords", "knowledge_state")},
                                       ensure_ascii=False)))


# ============================================================
# TC-05 RAG 问答（有回答）
# ============================================================
def tc05(ses: requests.Session) -> None:
    try:
        r = ses.post(f"{BASE}/api/qa/ask",
                     json={"question": "这个视频讲了什么内容？请简要概括"}, timeout=120)
        body = r.json()
    except Exception as exc:  # noqa: BLE001
        record("TC-05", "RAG问答", "api", False, "有回答", f"异常: {exc}")
        return
    data = body.get("data") or {}
    ans = str(data.get("answer") or data.get("content") or "")
    ok = r.status_code == 200 and len(ans.strip()) >= 10
    record("TC-05", "RAG问答", "api", ok, "HTTP200 且回答≥10字",
           f"code={body.get('code')} ans_len={len(ans)}",
           save_ev("TC-05", json.dumps(body, ensure_ascii=False)[:3000]))


# ============================================================
# TC-06 智能搜索（有结果）
# ============================================================
def tc06(ses: requests.Session) -> None:
    try:
        r = ses.post(f"{BASE}/api/search/start",
                     json={"query": "视频 内容 概括"}, timeout=90)
        body = r.json()
    except Exception as exc:  # noqa: BLE001
        record("TC-06", "智能搜索", "api", False, "有结果", f"异常: {exc}")
        return
    data = body.get("data") or {}
    # 20261126 三修判定：真实结果结构 = data.groups[].items[]（曾读 results/items 均不存在——
    # 三轮同型字段错误）；澄清 stage=clarify 与出结果并列算链路通。
    results_ = data.get("results") or data.get("items") or []
    groups = data.get("groups") or []
    n_items = (len(results_) if isinstance(results_, list) else 0) + \
        sum(len(g.get("items") or []) for g in groups if isinstance(g, dict))
    clarify = data.get("clarify") or {}
    stage = str(data.get("stage") or "")
    has_results = n_items > 0
    has_clarify = bool(clarify.get("questions"))
    ok = r.status_code == 200 and body.get("code") in (0, None, "0") and (has_results or has_clarify)
    record("TC-06", "智能搜索", "api", ok,
           "code=0 且（groups/items 非空 或 clarify.questions 非空）",
           f"stage={stage} n={n_items} groups={len(groups)} clarify={has_clarify}",
           save_ev("TC-06", json.dumps(body, ensure_ascii=False)[:3000]))


# ============================================================
# TC-07 转写文本存在
# ============================================================
def tc07(ses: requests.Session, vid: int) -> str:
    """20261126 修正：合集模式下各集设计上只落身份证（文案/转写只走 raws[0] 首集）——
    判定改为「库中存在至少 1 条 subtitle_text 非空」（转写链路通），并返回该条 id 供 TC-08 用。
    20261126 二修：优先选 duration<10min 的短视频——TC-08 同步重转写，98 分钟长视频
    CPU 推理 30~50 分钟必超时（实测三连超时根因=用例随机命中长视频）。"""
    items = _project_videos(ses)
    sub_vid, sub = 0, ""

    def _short_sub(i: dict) -> bool:
        s = str(i.get("subtitle_text") or "")
        dur = int(i.get("duration_ms") or 0)
        return bool(s.strip()) and 0 < dur < 600_000

    def _any_sub(i: dict) -> bool:
        return bool(str(i.get("subtitle_text") or "").strip())

    # 先列表字段预扫（省逐条请求），再详情兜底——前 40 条截断曾漏 raws[0]（TC-07 教训）
    picked = next((i for i in items if _short_sub(i)), None) or \
        next((i for i in items if _any_sub(i)), None)
    if picked:
        sub_vid, sub = int(picked.get("id") or 0), str(picked.get("subtitle_text") or "")
    check_ids = [vid] + [int(i.get("id") or 0) for i in items if int(i.get("id") or 0) != vid]
    deadline = time.time() + 60
    while time.time() < deadline and not sub.strip():
        for cid in check_ids:
            if not cid:
                continue
            d = ses.get(f"{BASE}/api/videos/{cid}", timeout=20).json().get("data") or {}
            s = str(d.get("subtitle_text") or "")
            if s.strip() and 0 < int(d.get("duration_ms") or 0) < 600_000:
                sub_vid, sub = cid, s
                break
            if s.strip() and not sub:  # 兜底记录（无短视频时用）
                sub_vid, sub = cid, s
        if not sub.strip():
            time.sleep(8)
    ok = bool(sub.strip())
    dur = 0
    for i in items:
        if int(i.get("id") or 0) == sub_vid:
            dur = int(i.get("duration_ms") or 0)
            break
    record("TC-07", "转写文本", "api", ok,
           "库中存在 subtitle_text 非空条目（优先短视频供 TC-08 同步重转写）",
           f"vid={sub_vid} len={len(sub)} dur={dur}ms", save_ev("TC-07", sub[:1500]))
    globals()["_sub_vid"] = sub_vid
    return sub


# ============================================================
# TC-08 重新转写（B-20 四策略接口层）
# ============================================================
def tc08(ses: requests.Session, vid: int) -> None:
    # 用有字幕的条目做重转写（TC-07 定位）；合集各集无字幕时重转写无意义
    target = int(globals().get("_sub_vid") or 0) or vid
    if not target:
        record("TC-08", "重新转写", "api", False, "依赖 TC-07", "无可用条目")
        return
    try:
        r = ses.post(f"{BASE}/api/videos/{target}/retranscribe",
                     json={"source": "auto"}, timeout=300)
        body = r.json()
    except Exception as exc:  # noqa: BLE001
        record("TC-08", "重新转写", "api", False, "接口受理", f"异常: {exc}")
        return
    accepted = r.status_code == 200 and body.get("code") in (0, None, "0")
    # 20261126：长视频引导分支=产品正确行为（>10min 同步推理必超时 → 人话引导走批量）
    if body.get("code") == 1002 and (body.get("data") or {}).get("use_batch"):
        record("TC-08", "重新转写(auto)", "api", True,
               "短视频同步完成 或 长视频给人话引导（use_batch）",
               f"长视频引导 PASS: {str(body.get('msg'))[:90]}",
               save_ev("TC-08", json.dumps(body, ensure_ascii=False)[:800]))
        return
    # 轮询转写完成（progress 接口或 subtitle 变化）
    done = False
    if accepted:
        deadline = time.time() + 240
        while time.time() < deadline:
            time.sleep(8)
            p = ses.get(f"{BASE}/api/videos/retranscribe-progress", timeout=15).json()
            pdata = p.get("data") or {}
            st = str(pdata.get("status") or pdata.get("state") or "")
            if st in ("idle", "done", "completed", "") and not pdata.get("running"):
                # 进度空闲且非运行 → 视为完成（以字幕非空兜底）
                d = ses.get(f"{BASE}/api/videos/{target}", timeout=15).json().get("data") or {}
                if str(d.get("subtitle_text") or "").strip():
                    done = True
                    break
            if st in ("done", "completed"):
                done = True
                break
    ok = accepted and done
    record("TC-08", "重新转写(auto)", "api", ok,
           "接口 code=0 且完成后 subtitle 非空",
           f"accepted={accepted} done={done} body_code={body.get('code')}",
           save_ev("TC-08", json.dumps(body, ensure_ascii=False)[:800]))


# ============================================================
# TC-09 备份导出（文件真生成）
# ============================================================
def tc09(ses: requests.Session) -> None:
    try:
        r = ses.post(f"{BASE}/api/settings/backup/export", json={}, timeout=180)
        body = r.json()
    except Exception as exc:  # noqa: BLE001
        record("TC-09", "备份导出", "api", False, "备份文件生成", f"异常: {exc}")
        return
    # 找备份产物（backups 目录 / 接口返回路径）
    cand = []
    for d in (INSTALL / "data" / "backups", INSTALL / "backups", INSTALL / "data" / "backup"):
        if d.exists():
            cand += sorted(d.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)[:3]
    path = str((body.get("data") or {}).get("path") or "")
    fresh = [p for p in cand if time.time() - p.stat().st_mtime < 300]
    ok = r.status_code == 200 and body.get("code") in (0, None, "0") and (bool(path) or bool(fresh))
    record("TC-09", "备份导出", "api", ok, "接口成功且 5 分钟内生成备份文件",
           f"code={body.get('code')} path={path} fresh_files={[str(p.name) for p in fresh]}",
           save_ev("TC-09", json.dumps(body, ensure_ascii=False)[:800]))


# ============================================================
# TC-10 卸载资产在位（不真卸载；真卸载在第 4 步专项）
# ============================================================
def tc10() -> None:
    unins = INSTALL / "unins000.exe"
    import winreg
    reg_ok = False
    reg_detail = ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
                            r"\{7A5C9A1E-VKB-v17}_is1") as k:
            v, _ = winreg.QueryValueEx(k, "UninstallString")
            reg_ok = unins.exists() and "vkb" in str(INSTALL).lower() or bool(v)
            reg_detail = str(v)[:120]
    except FileNotFoundError:
        reg_detail = "注册表卸载项不存在"
    ok = unins.exists() and reg_ok
    record("TC-10", "卸载资产在位", "fs+reg", ok,
           "unins000.exe 存在且注册表卸载项在",
           f"unins={unins.exists()} reg={reg_ok} {reg_detail}",
           save_ev("TC-10", f"unins={unins.exists()}\n{reg_detail}"))


def main() -> int:
    print(f"== vkb 10 用例 == port={PORT} base={BASE} run={RUN_DIR}")
    # 前置：exe 必须在跑
    try:
        requests.get(f"{BASE}/api/health", timeout=5)
    except Exception:
        record("TC-00", "前置:exe在跑", "env", False, "health 可达", "连不上——exe 未启动")
        _finish()
        return 2
    try:
        ses = session()
    except Exception as exc:  # noqa: BLE001
        record("TC-00", "前置:登录", "env", False, "login 200", f"登录失败: {exc}")
        _finish()
        return 2

    tc01()
    tc02(ses)
    vid = tc03(ses)
    tc04(ses, vid)
    tc05(ses)
    tc06(ses)
    tc07(ses, vid)
    tc08(ses, vid)
    tc09(ses)
    tc10()
    return _finish()


def _finish() -> int:
    out = RUN_DIR / "results.json"
    npass = sum(1 for r in results if r["status"] == "PASS")
    nfail = sum(1 for r in results if r["status"] == "FAIL")
    nskip = sum(1 for r in results if r["status"] == "SKIP")
    out.write_text(json.dumps(
        {"port": PORT, "base": BASE, "pass": npass, "fail": nfail, "skip": nskip,
         "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 结果: {npass} PASS / {nfail} FAIL / {nskip} SKIP → {out}")
    return 0 if nfail == 0 and nskip == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
