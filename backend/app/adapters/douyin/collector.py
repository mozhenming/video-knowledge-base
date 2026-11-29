"""
整夹采集状态机

职责：驱动「校验 Cookie → 匹配收藏夹 → 游标翻页 → 落库去重 → 持久化断点」全流程，
     实现 PRD 5.2 全量翻页/去重/限流/断点续采/异常中止。
状态机：
  PENDING → VALIDATING_COOKIE → RESOLVING_COLLECTS → PAGING
    → 每页成功：落库 + 持久化 cursor_state → PAGING
    → has_more=0：FINALIZING → SUCCESS
    → Cookie 失效：PAUSED（保留已采数据，可 resume）
    → 连续失败≥3：FAILED（CollectAborted）
     用户取消：ABORTED
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime

from flask import current_app

from app.adapters.douyin.client import CollectAborted, DouyinClient
from app.extensions import db
from app.models import CollectTask, Project, VideoCard
from app.services import video_service
from app.utils.result import CookieInvalidError

logger = logging.getLogger(__name__)

PAGE_COUNT = 10  # 每页条数（低并发防风控）


class Collector:
    """整夹采集状态机（同步阻塞执行，由后台线程调用）。"""

    def __init__(self, task_id: int, ai_level: str = "enriched"):
        """参数：task_id — collect_task.id；ai_level — 处理级别 basic/enriched/full（借鉴 E）"""
        self.task_id = task_id
        self.ai_level = ai_level

    # ---- 对外入口（线程中运行）----

    def run(self, resume: bool = False) -> None:
        """执行采集（resume=True 时从断点继续）。

        全程 try 保护：任何异常更新任务状态，绝不让线程静默死亡。
        """
        with current_app.app_context():
            task = db.session.get(CollectTask, self.task_id)
            if task is None:
                logger.error("任务 %s 不存在", self.task_id)
                return
            try:
                self._run_inner(task, resume)
            except CookieInvalidError as exc:
                task.status = "paused"  # Cookie 失效 → 暂停（保留数据可续采，PRD 5.2.3）
                task.last_error = str(exc)
                # 暂停不是完成：finished_at 留空（resume 语义清晰；0.3/1.4）
                db.session.commit()
                logger.warning("任务 %s 因 Cookie 失效暂停：%s", task.id, exc)
            except CollectAborted as exc:
                task.status = "failed"
                task.last_error = exc.reason
                task.finished_at = datetime.now()
                db.session.commit()
                logger.warning("任务 %s 连续失败中止：%s", task.id, exc.reason)
            except Exception as exc:
                task.status = "failed"
                task.last_error = f"未预期错误：{exc}"
                task.finished_at = datetime.now()
                db.session.commit()
                logger.exception("任务 %s 异常失败", task.id)

    # ---- 内部实现 ----

    def _mark_item(self, task: CollectTask, title: str, status: str,
                   note: str = "", error: str = "", item_id: str = "",
                   url: str = "") -> None:
        """记录单条视频状态（0.3 进度明细，按 item_id 去重更新）。

        status: queued/parsing/done/failed；error 非空时附分类（cookie/risk/network/other）。
        每条轻量 commit——前端轮询任务详情即可逐条看到实时进度。
        item_id 非空时按视频 ID 原位更新（resume 重跑不产生重复条目）。
        url：报告⑧——明细条目带原视频链接，前端可点击直达。
        """
        import json

        from app.utils.errors import classify_error

        try:
            items = json.loads(task.items_state or "[]")
        except json.JSONDecodeError:
            items = []
        item = {
            "title": title,
            "status": status,
            "note": note,
            "error": error,
            "category": classify_error(error) if error else "",
            "item_id": item_id,
            "url": url,
        }
        if item_id:
            replaced = False
            for i, old in enumerate(items):
                if old.get("item_id") == item_id:
                    items[i] = item
                    replaced = True
                    break
            if not replaced:
                items.append(item)
        else:
            items.append(item)
        task.items_state = json.dumps(items, ensure_ascii=False)
        try:
            db.session.commit()
        except Exception:  # commit 失败不阻断采集主流程
            db.session.rollback()

    def _load_client(self, task: CollectTask) -> DouyinClient:
        """构造客户端：有 Cookie 用真实模式；无 Cookie 或 MOCK 环境变量用 mock。"""
        from app.config import Config
        from app.services import crypto_service

        mock = Config.MOCK
        cookie = ""
        if task.account_id:
            from app.models import DouyinAccount

            account = db.session.get(DouyinAccount, task.account_id)
            if account is None:
                raise CookieInvalidError("关联的抖音账号已被删除，请重新配置登录态")
            cookie = crypto_service.try_decrypt(account.cookie_cipher) or ""
            if not mock and not cookie:
                raise CookieInvalidError("Cookie 解密失败，请重新配置登录态")
        if not cookie and not mock:
            # 未配置账号且非 mock → 明确引导
            raise CookieInvalidError("尚未配置抖音登录态，请先在设置中添加")
        delay = self._delay_range()
        return DouyinClient(cookie=cookie, delay=delay, mock=mock)

    def _delay_range(self) -> tuple[float, float]:
        """从设置读取延时范围。"""
        from app.services import settings_service

        try:
            lo = float(settings_service.get("collect_delay_min", "1.5"))
            hi = float(settings_service.get("collect_delay_max", "3.5"))
        except ValueError:
            lo, hi = 1.5, 3.5
        return (min(lo, hi), max(lo, hi))

    def _try_browser_fallback(self, task: CollectTask):
        """HTTP 通道被 Argus 风控时降级 DrissionPage 真浏览器通道。

        浏览器版 list_collects / iter_collect_videos 实测可过风控（2026-10）；
        以「能拉到收藏夹列表」作为可用性验证。
        返回：(客户端或 None, 失败原因文案)——失败原因供 D3 分类报错用
        （浏览器占用/风控/网络要分开讲，不能一律谎报「登录失效」）。
        """
        from app.config import Config

        if Config.MOCK:
            return None, "模拟模式不启用浏览器通道"
        try:
            from app.adapters.douyin.browser_client import BrowserDouyinClient
            from app.models import DouyinAccount
            from app.services import crypto_service

            account = db.session.get(DouyinAccount, task.account_id) if task.account_id else None
            cookie = crypto_service.try_decrypt(account.cookie_cipher) or "" if account else ""
            bc = BrowserDouyinClient(cookie=cookie, headless=True)
            folders = asyncio.run(bc.list_collects())
            if not folders:
                bc.close()
                return None, "浏览器通道未读到收藏夹列表（可能为空或接口改版）"
            logger.info("任务 %s 已降级浏览器通道（可见收藏夹 %s 个）", task.id, len(folders))
            return bc, ""
        except Exception as exc:
            logger.warning("浏览器通道不可用：%s", exc)
            return None, str(exc)[:160]

    @staticmethod
    def _classify_validate_failure(detail: dict, fallback_error: str = "") -> str:
        """D3 报错三分类：按 validate_cookie_detail.reason 生成可行动中文文案。

        missing_auth_keys/rejected → 真失效（引导重登）；
        risk_control → 风控（提示稍后重试/降速，登录态未失效，绝不再谎报登录失效）；
        network → 网络；浏览器占用（_ProfileLock/browser_busy）→「浏览器被占用」。
        文案措辞兼顾 utils/errors.classify_error 的分类映射（前端按分类着色）。
        """
        reason = (detail or {}).get("reason") or ""
        msg = (detail or {}).get("message") or ""
        suggestion = (detail or {}).get("suggestion") or ""
        text = f"{msg}；{suggestion}" if suggestion else msg
        if "占用" in (fallback_error or ""):
            return f"浏览器被占用（采集/登录互斥，同一时间只能一个任务用浏览器）：{fallback_error}"
        if reason == "risk_control":
            return (f"请求被风控拦截（登录态未失效，请勿重复扫码）："
                    f"{text or '请稍后重试，或降低采集频率（设置→采集延时）'}")
        if reason == "network":
            return f"网络请求失败（登录态未失效）：{text or '检查网络/代理后重试'}"
        # missing_auth_keys / rejected → 真失效
        return f"抖音登录失效：{text or '请在设置中重新扫码登录或粘贴新 Cookie'}"

    def _login_cooldown(self, task: CollectTask) -> None:
        """13：登录成功后冷却 N 秒再采（防「登录→立即高频翻页」触发风控）。

        判定依据：账号行 created_at（扫码/保存登录即新建行）距今不足冷却秒数时补足等待；
        间隔久的常规采集不受影响。保留 _delay_range() 页间随机延迟（冷却不替代它）。
        """
        cooldown = 5.0
        try:
            from app.services import settings_service

            cooldown = float(settings_service.get("collect_login_cooldown", "5") or 5)
        except (TypeError, ValueError):
            logger.info("collect_login_cooldown 配置非法，回退默认 5 秒")
            cooldown = 5.0
        if cooldown <= 0:
            return
        from app.models import DouyinAccount

        account = db.session.get(DouyinAccount, task.account_id) if task.account_id else None
        if account is None or account.created_at is None:
            return
        elapsed = (datetime.now() - account.created_at).total_seconds()
        wait = cooldown - elapsed
        if wait > 0:
            logger.info("任务 %s：登录后冷却 %.1f 秒再开始采集", task.id, wait)
            import time as _time

            _time.sleep(wait)

    def _run_inner(self, task: CollectTask, resume: bool) -> None:
        """状态机主循环。"""
        # 三轮扫漏 P2：json.loads 无容错——cursor_state 损坏时续采线程抛异常
        try:
            cursor = json.loads(task.cursor_state or "{}") if resume else {}
        except (json.JSONDecodeError, ValueError):
            logger.info("cursor_state 损坏，续采回落空游标")
            cursor = {}
        max_cursor = int(cursor.get("max_cursor", 0))
        page = int(cursor.get("page", 0))

        client = self._load_client(task)
        self._browser_only = False
        task.status = "running"
        task.stage = "validate"
        if task.started_at is None:
            task.started_at = datetime.now()
        if resume:
            # 1.4：间隔超过 30 分钟的恢复重置吞吐统计（网络/风控状态已变）
            from datetime import timedelta
            if task.updated_at and datetime.now() - task.updated_at > timedelta(minutes=30):
                task.ewma_sec_per_item = None
                task.ewma_samples = 0
                task.eta_seconds = None
        db.session.commit()

        # ---- 阶段 1：校验登录态（每次采集前，PRD 5.1.2）----
        # HTTP 校验被 Argus 风控 403 时 Cookie 可能仍有效 → 降级浏览器通道重试；
        # 仍失败时按 validate_cookie_detail 的 reason 分类报错（D3：风控/网络/占用
        # 绝不谎报「登录已失效」，文案中文可行动）
        if not client.mock:
            detail = client.validate_cookie_detail()
            if not detail["ok"]:
                fallback, fb_err = self._try_browser_fallback(task)
                if fallback is None:
                    raise CookieInvalidError(self._classify_validate_failure(detail, fb_err))
                client = fallback
                self._browser_fallback = fallback
                self._browser_only = True
        self._login_cooldown(task)  # 13：登录成功后冷却 N 秒再采

        try:
            self._run_paged(task, client, max_cursor, page)
        finally:
            bc = getattr(self, "_browser_fallback", None)
            if bc is not None:
                self._browser_fallback = None
                try:
                    bc.close()
                except Exception:
                    pass

    # ---- 1.4 ETA / EWMA（吞吐平滑后算剩余，不平滑 ETA 本身）----

    def _update_eta(self, task: CollectTask, elapsed_sec: float, done_in_page: int) -> None:
        """每页结束按窗口吞吐更新 EWMA 与 ETA。

        EWMA：s = α·x + (1-α)·s（x=窗口秒/窗口条数，α=0.2）
        ETA = (total - done) · s；样本 <5 时不显示（前端置"计算中"）。
        """
        if done_in_page <= 0 or elapsed_sec <= 0:
            return
        x = elapsed_sec / done_in_page
        prev = task.ewma_sec_per_item
        task.ewma_sec_per_item = x if prev is None else 0.2 * x + 0.8 * prev
        task.ewma_samples = (task.ewma_samples or 0) + 1
        task.eta_confidence = min(1.0, (task.ewma_samples or 0) / 20.0)
        if task.ewma_samples >= 5 and task.ewma_sec_per_item:
            remaining = max(0, (task.total_count or task.progress) - task.progress)
            task.eta_seconds = int(remaining * task.ewma_sec_per_item)
        else:
            task.eta_seconds = None  # 样本不足：宁缺毋假

    def _cookie_of(self, task: CollectTask) -> str:
        """解出任务关联账号的 Cookie 明文（转写取 detail 用；无账号返回空）。"""
        if not task.account_id:
            return ""
        try:
            from app.models import DouyinAccount
            from app.services import crypto_service

            account = db.session.get(DouyinAccount, task.account_id)
            return crypto_service.try_decrypt(account.cookie_cipher) or "" if account else ""
        except Exception:
            return ""

    def _asr_one(self, raw, task: CollectTask) -> tuple[str, str]:
        """单条本地转写（v1.6.3 I2）：detail → 临时下载 → ASR → 清理。

        返回 (文案, 说明)；失败不抛异常（说明非空），绝不阻断采集主流程。
        """
        from app.services import douyin_collector as dc

        try:
            return dc.transcribe_by_aweme_id(str(raw.aweme_id), self._cookie_of(task))
        except Exception as exc:  # 转写链任何崩溃都降级为「该条失败」
            logger.warning("整夹转写单条异常 aweme=%s：%s", raw.aweme_id, exc)
            return "", f"本地转写异常：{str(exc)[:80]}"

    def _run_paged(self, task: CollectTask, client, max_cursor: int, page: int) -> None:
        # ---- 阶段 2：确定目标收藏夹 ----
        task.stage = "resolve"
        db.session.commit()
        collects_id = task.target_name  # 任务建立时已由 API 解析为 collects_id
        try:
            folders = asyncio.run(client.list_collects())
        except Exception as exc:
            # HTTP 通道中途 403 → 降级浏览器通道再拉一次列表
            logger.warning("HTTP 收藏夹列表失败，尝试浏览器通道：%s", exc)
            fallback = getattr(self, "_browser_fallback", None)
            if fallback is None:
                fallback, _ = self._try_browser_fallback(task)
            if fallback is None:
                raise
            self._browser_fallback = fallback
            self._browser_only = True
            client = fallback
            folders = asyncio.run(client.list_collects())
        target = next((f for f in folders if f.collects_id == collects_id), None)
        if target is None and not client.mock:
            # 名称匹配失败已在 API 层拦截；此处为二次保险。
            # 注意不是 Cookie 失效——用 CollectAborted 置 failed（D3：不再假报登录失效）
            names = "、".join(f.name for f in folders)
            raise CollectAborted(f"收藏夹不存在（可能已被删除或改名）。现有：{names}")
        if task.total_count == 0 and target:
            task.total_count = target.total_number
            db.session.commit()

        project = db.session.get(Project, task.project_id) if task.project_id else None

        # v1.6.3 转写链（I2）：任务勾选「本地转写」→ 每条无文案的实时地逐条 ASR
        # （收藏夹列表接口不带文案与播放地址——转写走 f2 detail+临时下载链路）
        asr_on = bool(getattr(task, "local_asr", 0)) and not client.mock

        # ---- 阶段 3：游标翻页 ----
        task.stage = "paging"
        db.session.commit()
        while True:
            # 用户取消检查（每页边界生效）
            db.session.refresh(task)
            if task.status in ("aborted", "paused"):  # 0.7 R4：暂停/取消都在页边界停
                if not task.pause_reason:
                    task.pause_reason = "user"
                logger.info("任务 %s 用户取消/暂停", task.id)
                return

            import time as _time

            page_t0 = _time.time()
            progress_before = task.progress

            try:
                videos, meta = asyncio.run(
                    client.iter_collect_videos(collects_id, max_cursor=max_cursor, count=PAGE_COUNT)
                )
            except Exception as exc:
                # HTTP 通道翻页失败（典型为 Argus 403）→ 降级浏览器通道重拉本页
                logger.warning("HTTP 翻页失败，尝试浏览器通道重拉本页：%s", exc)
                fallback = getattr(self, "_browser_fallback", None)
                if fallback is None:
                    fallback, _fb_err = self._try_browser_fallback(task)
                if fallback is None:
                    raise
                self._browser_fallback = fallback
                self._browser_only = True
                client = fallback
                videos, meta = asyncio.run(
                    client.iter_collect_videos(collects_id, max_cursor=max_cursor, count=PAGE_COUNT)
                )
            page += 1
            # O6 接口改版探测：通道层 notice（未抓到接口请求）透传到任务错误栏
            notice = (meta or {}).get("notice") or ""
            if notice:
                task.last_error = notice
            new_count = 0
            page_failed = 0
            # P0-1（20261111）：续采差集补齐——已 done/failed 的条目直接跳过，
            # 不重跑 upsert、不重复计 progress（此前无条件 +1 是「续采虚涨 13/12」的根因）
            try:
                _items_now = json.loads(task.items_state or "[]")
            except json.JSONDecodeError:
                _items_now = []
            already_done = {
                it.get("item_id")
                for it in _items_now
                if it.get("status") in ("done", "failed") and it.get("item_id")
            }
            for raw in videos:
                # 0.3 逐条状态明细：解析/入库成功/失败原因（单条失败不阻断后续）
                title = (raw.title or raw.aweme_id or "")[:80]
                item_id = raw.aweme_id or ""
                # 测试替身/异常数据可能无 video_url 属性——getattr 防御（报告⑧明细链接）
                item_url = getattr(raw, "video_url", "") or ""
                if item_id and item_id in already_done:
                    continue  # P0-1：缺口外的已处理条目跳过
                self._mark_item(task, title, "parsing", item_id=item_id,
                                url=item_url)
                created = False
                kb_upgraded = False
                # v1.6.3 转写链：无文案才转（官方/已有文案不重复转写）；
                # 转写结果写 raw.subtitle_text——随 upsert 落库进知识库链路
                asr_note = ""
                _skip_asr = False
                if asr_on and not (getattr(raw, "subtitle_text", "") or "").strip():
                    # 第二轮审计修复（N1）：卡已在库且已有文案时跳过转写——
                    # _sync_stats 的「已有文案不覆盖」保护语义会丢弃新转写文案，
                    # 转了也白转（白耗 30~60s/条，note 还误导用户以为文案已刷新）
                    _card = (VideoCard.query.filter_by(platform="douyin", aweme_id=item_id)
                             .first() if item_id else None)
                    if _card is not None and (_card.subtitle_text or "").strip():
                        _skip_asr = True
                        asr_note = "已有文案，跳过转写"
                if asr_on and not _skip_asr and not (getattr(raw, "subtitle_text", "") or "").strip():
                    self._mark_item(task, title, "parsing", note="本地转写中（约 30~60 秒）…",
                                    item_id=item_id, url=item_url)
                    # B-07 修（20261124）：单条转写限时 180s 防挂死——坏音频/大文件曾把整夹
                    # 采集挂死 20+ 分钟（daemon 线程无超时）。超时跳过记 note 继续后续条目。
                    # B-14 修（20261124）：ThreadPool 新线程不继承 Flask context——转写内部
                    # 服务层曾抛「Working outside of application context」，线程内显式补 context。
                    from concurrent.futures import ThreadPoolExecutor

                    from flask import current_app

                    # 代码审查修（20261124）：current_app 是线程局部 proxy——新线程里求值
                    # 会炸「Working outside」，必须在主循环（有 context）先捕获真实 app 引用
                    _app_ref = current_app._get_current_object()

                    def _asr_with_ctx(raw=raw, task=task, app=_app_ref):
                        with app.app_context():
                            return self._asr_one(raw, task)

                    _pool = ThreadPoolExecutor(max_workers=1)
                    try:
                        text, a_note = _pool.submit(_asr_with_ctx).result(timeout=180)
                    except Exception as _exc:
                        text, a_note = "", f"转写限时 180s 超时跳过（{type(_exc).__name__}）"
                        logger.warning("单条转写限时超时跳过：%s：%s", title, _exc)
                    finally:
                        _pool.shutdown(wait=False)  # 不等挂死线程，任务继续
                    if text:
                        raw.subtitle_text = text[:20000]
                        extra = getattr(raw, "extra", None)
                        if not isinstance(extra, dict):
                            extra = {}
                            raw.extra = extra
                        extra.setdefault("content_chain", {})["asr"] = "ok"
                        extra["content_chain"]["asr_reason"] = "整夹采集本地转写"
                        asr_note = "已本地转写"
                    else:
                        asr_note = a_note or "本地转写未产出文案"
                try:
                    res = video_service.upsert_from_raw(
                        raw,
                        user_id=task.user_id,
                        project=project,
                        collects_name=target.name if target else "",
                        collects_id=collects_id,
                        ai_level=self.ai_level,
                    )
                    created = res["created"]
                    kb_upgraded = res.get("kb_upgraded", False)
                    up_note = "" if created else (
                        "已在库，已升级为入知识库（向量化中）"
                        if kb_upgraded else "已在库，已更新")
                    self._mark_item(task, title, "done",
                                    note="；".join(x for x in (asr_note, up_note) if x),
                                    item_id=item_id, url=item_url)
                except Exception as exc:
                    logger.warning("单条入库失败（继续后续）：%s：%s", title, exc)
                    page_failed += 1
                    self._mark_item(task, title, "failed", error=str(exc)[:120],
                                    item_id=item_id, url=raw.video_url or "")
                if created:
                    new_count += 1
                task.progress += 1

            task.success_count += new_count
            task.fail_count += page_failed  # 只计真实失败；已存在/已更新不算失败
            # 1.4：页吞吐 → EWMA/ETA（样本<5 不显示 ETA，前端置"计算中"）
            self._update_eta(task, _time.time() - page_t0, task.progress - progress_before)
            # 断点持久化（每页写库：崩溃/暂停后可从这里恢复）
            # R4：末页接口常返回 cursor=0（表示「无后续」而非「游标归零」）——
            # 游标只在推进时更新，否则完成态点「断点续采」从头全量重扫
            # （2026-11-09 实测续采重跑 65 条、progress 虚涨 130/67）
            page_cursor = int((meta or {}).get("max_cursor") or 0)
            advanced = page_cursor > max_cursor
            if advanced:
                max_cursor = page_cursor
            # 全量审核 P1（20261120）：整字典重建会抹掉 ai_level 等键——改为合并式
            # 三轮扫漏 P2：json.loads 加容错（cursor_state 损坏时回落空字典）
            try:
                cursor = json.loads(task.cursor_state or "{}") or {}
            except (json.JSONDecodeError, ValueError):
                logger.info("cursor_state 损坏，续采回落空游标")
                cursor = {}
            cursor.update({"max_cursor": max_cursor, "page": page})
            task.cursor_state = json.dumps(cursor)
            if project:
                project.video_count = VideoCard.query.filter_by(project_id=project.id).count()
            db.session.commit()

            # 页处理期间用户可能点了暂停/取消（另一会话写库）——刷新后不得覆盖回 running
            db.session.refresh(task)
            if task.status in ("aborted", "paused"):
                logger.info("任务 %s 在页边界停止（status=%s）", task.id, task.status)
                return

            if not meta["has_more"]:
                break
            if not advanced:
                # 游标未推进（接口改版/异常响应）——同页打转会无限刷列表接口触发风控。
                # 采完已见页即收尾并注明（与浏览器通道首屏护栏同模式；D-R2 护栏，
                # 即使未来接口再改游标键名也不会死循环）
                task.last_error = (
                    f"翻页游标未推进（游标停在 {max_cursor}）——已处理 {task.progress} 条后收尾，"
                    "防同页死循环刷接口；余量待接口适配后断点续采")
                db.session.commit()
                logger.warning("任务 %s 游标未推进（%s），收尾防死循环", task.id, max_cursor)
                break
            max_cursor = meta["max_cursor"]
            if getattr(self, "_browser_only", False):
                # 浏览器版 iter_collect_videos 固定拉首屏（页面预取 XHR 无游标翻页），
                # has_more 时继续循环会在同一页打转——采完首屏即收尾并注明
                task.last_error = (
                    f"浏览器通道仅支持首屏采集（本页 {task.progress} 条）；"
                    "完整翻页需 HTTP 通道恢复后断点续采"
                )
                db.session.commit()
                logger.info("任务 %s 浏览器通道仅采首屏 %s 条", task.id, task.progress)
                break

        # ---- 阶段 4：收尾 ----
        # 处理级别为 enriched/full：批量执行 AI 增强（缓存优先、单条失败跳过不阻断）
        if self.ai_level in ("enriched", "full"):
            task.stage = "enrich"
            db.session.commit()
            try:
                from app.services import ai_enrich

                done = ai_enrich.enrich_pending_batch(limit=200)
                logger.info("任务 %s 批量 AI 增强完成 %s 条", task.id, done)
            except Exception:
                logger.exception("批量 AI 增强异常（不影响采集结果）")

        task.stage = "finalize"
        # D4 完成判定：progress >= total_count 才算 success，否则 partial（部分完成）——
        # 此前无条件置 success 是「63 条只采 29 条也报完成」的根因；
        # partial 保留 cursor_state，resume 续采从断点补齐缺口（游标不丢）
        # P0-1（20261111）：完成判定改以 items_state 实际终态计数为准——
        # progress 历史可能虚涨（续采重跑曾致 13/12），不可信；顺带钳位
        try:
            _items_fin = json.loads(task.items_state or "[]")
        except json.JSONDecodeError:
            _items_fin = []
        _done_n = sum(1 for it in _items_fin if it.get("status") == "done")
        _fail_n = sum(1 for it in _items_fin if it.get("status") == "failed")
        _handled = _done_n + _fail_n
        total = task.total_count or 0
        task.progress = min(_handled, total) if total > 0 else _handled  # 钳位 ≤total
        if total > 0 and _handled < total:
            task.status = "partial"
            # B-12 修（20261124）：缺口明细——列出「哪些视频没进去」（用户可对照补采），
            # 不再只报「77/81」数字让用户猜
            _missing_note = self._missing_detail(task)
            task.last_error = (
                f"部分完成：已处理 {_handled}/{total} 条"
                "（可用「断点续采」补齐缺口）"
                + ("；" + _missing_note if _missing_note else "")
            )
        else:
            task.status = "success"
            # P0-1：success 时也如实透出失败数（弹窗/前端不再只看 status）
            if _fail_n > 0:
                task.last_error = f"完成：成功 {_done_n} 条、失败 {_fail_n} 条（逐条原因见明细）"
            elif task.last_error and "部分完成" in task.last_error:
                task.last_error = ""  # 清掉旧 partial 文案
        task.eta_seconds = 0
        task.finished_at = datetime.now()
        # D4 完成汇总：成功/失败数 + 错误分类计数（落 cursor_state.summary 供查询；
        # 逐条 items 已带 category，前端可对照渲染）
        summary = self._summarize_items(task)
        try:
            cursor = json.loads(task.cursor_state or "{}")
        except json.JSONDecodeError:
            logger.warning("任务 %s 断点状态解析失败，按空断点处理", task.id)
            cursor = {}
        cursor["summary"] = summary
        task.cursor_state = json.dumps(cursor, ensure_ascii=False)
        if project:
            project.status = "completed"
            project.last_sync_at = datetime.now()
        db.session.commit()
        logger.info(
            "任务 %s %s：进度 %s/%s，新增 %s、失败 %s，错误分类 %s",
            task.id, "部分完成" if task.status == "partial" else "完成",
            task.progress, task.total_count, task.success_count,
            task.fail_count, summary.get("categories") or "{}",
        )

    def _missing_detail(self, task: CollectTask) -> str:
        """B-12（20261124）：缺口明细——拉收藏夹全量与 items 对账，列出没进的条目。

        返回「未进明细：ID 标题；…（等共 N 条）」；拉取失败返回原因说明（不阻断收尾）。
        """
        try:
            try:
                items = json.loads(task.items_state or "[]")
            except json.JSONDecodeError:
                items = []
            seen = {str(it.get("item_id") or "") for it in items if it.get("item_id")}
            client = self._load_client(task)
            all_items: dict[str, str] = {}
            cursor = 0
            for _ in range(30):  # 上限 30 页防死循环（81 条夹≈5 页）
                videos, meta = asyncio.run(
                    client.iter_collect_videos(task.target_name, max_cursor=cursor, count=20))
                for v in videos:
                    all_items[str(v.aweme_id)] = (v.title or "")[:40]
                if not (meta or {}).get("has_more"):
                    break
                cursor = (meta or {}).get("max_cursor") or 0
                if not cursor:
                    break
            missing = {k: t for k, t in all_items.items() if k not in seen}
            if not missing:
                # B-12 补（20261124）：缺口但明细拉不到=夹子计数含平台侧失效/私密条目
                #（列表接口不返回）——如实告知差异来源，不再无声
                if len(all_items) < (task.total_count or 0):
                    gap = (task.total_count or 0) - len(all_items)
                    return (f"缺口 {gap} 条为平台侧失效/私密条目（收藏夹计数 {task.total_count} "
                            f"与列表可见 {len(all_items)} 条的差额，列表接口不返回故无法列名）")
                return ""
            lines = [f"{k}「{t}」" for k, t in list(missing.items())[:8]]
            more = f" 等共 {len(missing)} 条" if len(missing) > 8 else f"（共 {len(missing)} 条）"
            return "未进明细：" + "；".join(lines) + more
        except Exception as exc:
            logger.info("缺口明细对账失败（不阻断收尾）：%s", exc)
            return f"缺口明细对账失败：{str(exc)[:60]}"

    @staticmethod
    def _summarize_items(task: CollectTask) -> dict:
        """D4 完成汇总：逐条 items_state 聚合成功/失败数与错误分类计数。"""
        try:
            items = json.loads(task.items_state or "[]")
        except json.JSONDecodeError:
            logger.warning("任务 %s 逐条明细解析失败，汇总按空明细计", task.id)
            items = []
        ok_n = fail_n = 0
        categories: dict[str, int] = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            if it.get("status") == "done":
                ok_n += 1
            elif it.get("status") == "failed":
                fail_n += 1
                cat = it.get("category") or "other"
                categories[cat] = categories.get(cat, 0) + 1
        return {
            "ok": ok_n,
            "failed": fail_n,
            "categories": categories,
            "progress": task.progress or 0,
            "total": task.total_count or 0,
        }
