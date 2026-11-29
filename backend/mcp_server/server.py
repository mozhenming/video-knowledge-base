"""MCP 服务端（3.1 + R3 全托管）：stdio + streamable-http 双通道，官方 mcp SDK 2.x。

用法：
  stdio（Claude Code/pi agent 本地插）：python -m mcp_server.server
  HTTP（远程 agent）：python -m mcp_server.server --http --port 8766
    （请求头 Authorization: Bearer <mcp_token>，令牌在设置→MCP）
  接入指南（工具清单/调用顺序/推荐配置/自检命令）见同目录 llms.txt。

安全（拷打收口）：
- HTTP 连接需本地令牌鉴权（无令牌 401——堵「任何人可连 localhost 删数据」口子）
- 危险工具默认禁用 + 一次性确认令牌（tools._check_confirm 服务端拦截，agent 不可绕过）
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def build_server():
    from mcp.server.mcpserver import MCPServer

    from app import __version__
    from mcp_server import tools

    server = MCPServer(
        name="video-knowledge-base",
        description="视频收藏夹知识库 MCP 工具集：采集/搜索/问答/整理/设置代管/备份恢复",
        instructions=(
            "本地单机视频知识库。常用组合：collect_video 丢链接入库 → ask_knowledge 提问；"
            "列举视频一律用 videos_by_folder/batch_video_details（严禁逐条 get_video）；"
            "分类/归档用 list_folders + classify_video；文档阅读走知识库文档层"
            "（list_index 看库入口 → list_library_docs 列文档 → read_library_doc 读全文）；"
            "设置页能做的这里都能做"
            "（get_settings/set_settings/set_model_config/test_model_connection/"
            "rebuild_all_vectors/backup_export/backup_restore/wizard_status/config_checkup）。"
            "危险工具（delete_video/set_knowledge_state/clear_library/rebuild_all_vectors/"
            "backup_restore/change_password/set_settings 账号安全键）需要一次性确认令牌"
            "（先 issue_confirm_token——通过 HTTP API /api/settings/mcp/issue-confirm 获取）。"),
        version=__version__,
    )
    # 只读工具
    server.add_tool(tools.search_videos, name="search_videos")
    server.add_tool(tools.ask_knowledge, name="ask_knowledge")
    server.add_tool(tools.get_video, name="get_video")
    server.add_tool(tools.list_projects, name="list_projects")
    server.add_tool(tools.kb_stats, name="kb_stats")
    server.add_tool(tools.storage_paths, name="storage_paths")
    # 查询类（R3：批量/列举治理）
    server.add_tool(tools.list_folders, name="list_folders")
    server.add_tool(tools.videos_by_folder, name="videos_by_folder")
    server.add_tool(tools.batch_video_details, name="batch_video_details")
    server.add_tool(tools.get_settings, name="get_settings")
    server.add_tool(tools.wizard_status, name="wizard_status")
    server.add_tool(tools.config_checkup, name="config_checkup")
    server.add_tool(tools.starred_videos, name="starred_videos")
    # 知识库文档层（R4.4：Markdown 镜像阅读）
    server.add_tool(tools.list_library_docs, name="list_library_docs")
    server.add_tool(tools.read_library_doc, name="read_library_doc")
    server.add_tool(tools.list_index, name="list_index")
    # 写工具（非危险）
    server.add_tool(tools.collect_video, name="collect_video")
    server.add_tool(tools.classify_video, name="classify_video")
    server.add_tool(tools.enrich_video, name="enrich_video")
    server.add_tool(tools.rebuild_video_vectors, name="rebuild_video_vectors")
    server.add_tool(tools.set_settings, name="set_settings")
    server.add_tool(tools.set_model_config, name="set_model_config")
    server.add_tool(tools.test_model_connection, name="test_model_connection")
    server.add_tool(tools.backup_export, name="backup_export")
    # 危险工具（服务端拦截确认令牌）
    server.add_tool(tools.set_knowledge_state, name="set_knowledge_state")
    server.add_tool(tools.delete_video, name="delete_video")
    server.add_tool(tools.clear_library, name="clear_library")
    server.add_tool(tools.rebuild_all_vectors, name="rebuild_all_vectors")
    server.add_tool(tools.backup_restore, name="backup_restore")
    server.add_tool(tools.change_password, name="change_password")
    # 危险确认闭环（签发一次性令牌；未获用户明确同意严禁调用）
    server.add_tool(tools.issue_confirm_token, name="issue_confirm_token")
    return server


def _token_ok(authorization: str | None) -> bool:
    from app.services import settings_service
    from mcp_server import tools

    # P1-0b（20261111）：独立 uvicorn 进程无 Flask 应用上下文——鉴权中间层读设置
    # 必须包 app_context（此前 RuntimeError: Working outside of application context
    # → initialize/tools/list 全 500，MCP HTTP 通道全崩）；复用 tools._ctx 兼容独立进程惰性建 app
    with tools._ctx():
        expected = (settings_service.get("mcp_token", "") or "").strip()
        # P2-13（20261111）：令牌 30 天过期（签发时间缺失视为不过期——兼容旧令牌）
        issued = (settings_service.get("mcp_token_issued_at", "") or "").strip()
    if not expected:
        return False  # 未配置令牌=不开放 HTTP 通道
    if issued:
        try:
            from datetime import datetime, timedelta
            age = datetime.now() - datetime.fromisoformat(issued)
            # P3 修（20261118）：时钟回拨使 issued 在未来时 age 为负曾永不过期——
            # 未来超 1 天同样视为失效
            if age > timedelta(days=30) or age < timedelta(days=-1):
                return False  # 令牌已过期（重新生成）
        except ValueError:
            pass
    # 审核修（🟢）：恒时比较（与 inbox._check_token 统一口径——防计时侧信道）
    import hmac as _hmac

    auth = (authorization or "").strip()
    if auth[:7].lower() == "bearer ":
        auth = auth[7:].strip()  # P3 修：前缀大小写不敏感（bearer x 曾误 401）
    return _hmac.compare_digest(auth, expected)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="视频知识库 MCP 服务")
    parser.add_argument("--http", action="store_true", help="streamable-http 通道")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()

    server = build_server()
    if not args.http:
        logger.info("MCP stdio 通道启动（本地 agent 插入即用）")
        server.run(transport="stdio")
        return

    # HTTP 通道：uvicorn + streamable_http_app（带令牌鉴权中间层）
    import uvicorn
    from starlette.applications import Starlette
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Mount

    mcp_app = server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True)

    class AuthMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            if not _token_ok(request.headers.get("authorization")):
                return JSONResponse({"error": "MCP 令牌无效（设置→MCP 获取）"}, status_code=401)
            return await call_next(request)

    mcp_app.add_middleware(AuthMiddleware)
    _session_manager = server.session_manager  # P1-0b：MCPServer 的 property（app 是 Starlette 无此属性）
    app = Starlette(routes=[Mount("/", app=mcp_app)])
    logger.info("MCP HTTP 通道启动 127.0.0.1:%d/mcp", args.port)
    # P1-0b（20261111）：SDK 2.x streamable-http 必须在 session_manager.run() 生命周期内
    # serve——直接 uvicorn.run 会「RuntimeError: Task group is not initialized」全 500
    import asyncio

    async def _serve() -> None:
        config = uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning")
        async with _session_manager.run():
            await uvicorn.Server(config).serve()

    asyncio.run(_serve())


if __name__ == "__main__":
    main()
