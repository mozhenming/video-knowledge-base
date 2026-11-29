# -*- coding: utf-8 -*-
"""L1 存量清零：手动触发全库向量重建并**等待完成**（v1.6.2 入库闭环配套）。

用法：在项目根执行
    .venv\\Scripts\\python.exe backend\\scripts\\backfill_vectors.py
start_rebuild 是异步启动（起后台线程），本脚本轮询进度直到 done>=total 再写迁移标记。
重复执行无害（幂等重建）。
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_pkg  # noqa: E402


def _safe(o):
    try:
        return json.dumps(o, ensure_ascii=False)[:300]
    except Exception:
        return str(o)[:300]


app = app_pkg.create_app()
with app.app_context():
    from app.services import rebuild_service, settings_service

    flag = "migration_vectorize_backfill_v162"
    if settings_service.get(flag, ""):
        print(f"迁移标记已存在（{settings_service.get(flag, '')}）——跳过重复回填")
        raise SystemExit(0)
    t0 = time.time()
    res = rebuild_service.start_rebuild(app)
    print(f"重建已启动：{_safe(res)}")
    # 轮询等待完成（start_rebuild 是异步线程——脚本退出会杀线程，必须等）
    deadline = time.time() + 900  # 15 分钟上限
    while time.time() < deadline:
        time.sleep(3)
        prog = rebuild_service.get_progress()
        done, total = prog.get("done", 0), prog.get("total", 0)
        print(f"  重建进度 {done}/{total} —— {prog.get('message', '')[:60]}")
        if total and done >= total:
            break
    prog = rebuild_service.get_progress()
    print(f"重建完成：done={prog.get('done')} failed={prog.get('failed')} 耗时 {round(time.time()-t0, 1)}s")
    if prog.get("done", 0) >= prog.get("total", 1):
        settings_service.save({flag: time.strftime("%Y-%m-%d %H:%M")})
        print("迁移标记已写入——后续启动不再自动回填")
    else:
        print("⚠️ 重建未全部完成，迁移标记不写入（下次重跑本脚本续）")
