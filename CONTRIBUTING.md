# Contributing

感谢你对视频知识库的兴趣！欢迎提交 issue 与 PR。

## 开发环境

- Windows 10+，Python 3.10~3.12，Node.js 18+
- `install.bat` 一键搭建（建 venv、装依赖、构建前端、建库、灌演示数据）
- 运行：`start.bat`（或 `.venv/Scripts/python.exe backend/run.py --no-browser`）

## 提交 PR 前请确认

1. **全量测试通过**：`.venv/Scripts/python.exe -m pytest backend/tests -q` 全绿
2. **冒烟测试通过**：服务启动后运行 `backend/scripts/smoke_test.py`（59/59）
3. **前端有改动时**：`cd frontend && npm run build`（dist 不入库，Flask 托管 dist）
4. **提交信息**：中文祈使句，格式 `type: 描述`（feat/fix/docs/refactor/test/chore）

## 代码约定

- 后端：路由不写 SQL（模型层承载）、路径常量动态读 `cfg.X`、错误返回中文提示
- 前端：图标唯一来源 AppIcon 组件（Lucide）、设计令牌走 `tokens.css`、禁 emoji 做图标
- 不要提交：`backend/data/`（用户数据与密钥）、`vkb.config.json`（本机配置）、任何真实 API Key / Cookie

## 报告 bug

开 issue 时请附：版本号、复现步骤、期望与实际行为、`logs/` 相关日志片段。
