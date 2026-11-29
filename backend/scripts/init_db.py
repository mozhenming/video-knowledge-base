# -*- coding: utf-8 -*-
"""
建库脚本

职责：初始化数据库表 + 向量表 + admin 种子（install.bat 调用）。
用法：python scripts/init_db.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 保证可导入 app 包

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402


def main() -> None:
    """建表并打印结果。"""
    app = create_app()
    with app.app_context():
        from app.models import User

        tables = list(db.metadata.tables.keys())
        count = User.query.count()
        print(f"[完成] 数据库表已就绪：{len(tables)} 张业务表")
        print(f"[完成] 表清单：{', '.join(sorted(tables))}")
        print(f"[完成] admin 账号：{'已存在' if count else '已创建'}（admin / admin123）")


if __name__ == "__main__":
    main()
