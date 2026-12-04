"""按需生成小屋网页作品，并定时同步已审查的公开快照。"""
import asyncio
import json
import logging
from uuid import uuid4

import config
from core import free_api_gateway
from social import sandbox_studio as studio
from social.sandbox_showcase import (
    audit_public_snapshot, export_public_showcase_bundle, get_showcase_settings, push_public_showcase_bundle,
)

logger = logging.getLogger(__name__)
SANDBOX_SHOWCASE_SEMAPHORE = asyncio.Semaphore(1)

_TOY_BRIEF = """为小屋制作一件可点击或触摸的原创 Canvas 小玩具，题材从自然、几何或星空中自选。
返回完整单文件 HTML5，含 doctype、html、内联 CSS 和 JS，闭合标签。
遵守 default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; sandbox allow-scripts。
禁止外部依赖、网络、导航、跨窗口访问、eval 和 HTTP 等效 meta。请用 Canvas 或内嵌位图绘制。
只返回一个 JSON 对象，无 Markdown、日志或附件。字段恰为 title（1~160字）、summary（1~500字）、
kind（固定 web_toy）、html_code（完整文档）、tags（最多8个短标签，每个不超过32字）。"""
_CLOUD_CHECK = """在隔离的 Ubuntu 沙盒中实际检查最终文件：用 Python 3.12 检查 HTML 标签配对，
提取每个内联脚本，用 Node 22 的 node --check 逐个检查语法，修正错误并重查。只回传通过检查的版本。"""
_PALETTES = {"neon_dark": "暗色霓虹", "pastel_pink": "柔和粉色", "cyber_cyan": "青色",
             "warm_cream": "暖奶油色"}


def _parse_toy(text, cap, public):
    # JSON 转义一个字符最多占六个 ASCII 字符；先限制响应，再解析或扫描 HTML。
    if not isinstance(text, str) or len(text) > 6 * cap + 8192:
        raise ValueError("作品响应为空或过大")
    def unique_fields(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("作品 JSON 有重复字段")
        return fields

    draft = json.loads(text, object_pairs_hook=unique_fields)
    toy = studio.validate_generated_web_toy(draft, cap, public=public)
    if public:
        audit_public_snapshot(toy)
    return toy


async def _local_toy(prompt):
    from core.agy_runner import LAST_AGY_RESULTS, execute_agy_inference, get_last_agy_result

    # 每次独立会话，避免并发请求读到同一通道的上一件作品。
    conv_id = str(uuid4())
    channel = "sandbox_showcase_" + conv_id
    try:
        await execute_agy_inference(
            chat_id_str=channel, prompt=prompt, dynamic_conv_id=conv_id, messages_list=[prompt],
            custom_semaphore=SANDBOX_SHOWCASE_SEMAPHORE, target_domains=["none"], effort="high",
        )
        return get_last_agy_result(channel).get("response")
    finally:
        LAST_AGY_RESULTS.pop(channel, None)


async def generate_showcase_web_toy(*, title="", caption="", text="", theme="neon_dark", visibility="public",
                                    author_uid="system", privacy_ctx=None, daily=False):
    """生成一件作品，更新本地作品柜和已开启的公开展馆。此入口不调用推送。"""
    if visibility not in ("public", "master_only") or (daily and visibility != "public"):
        raise ValueError("作品可见性无效")
    if daily and config.AGENT_FEATURES.get("sandbox_daily_auto_create_enabled", False) is not True:
        raise ValueError("每日自动创作未开启")
    cap = await asyncio.to_thread(studio.showcase_generation_limit, daily=daily)
    if not cap:
        raise ValueError("工坊已暂停、作品柜已满或今天已自动创作")
    public = visibility == "public"
    # 云端只收到固定公开文案和白名单配色。聊天文字、标题、配置均不拼入请求。
    brief = _TOY_BRIEF + "\n配色：" + _PALETTES.get(theme, _PALETTES["neon_dark"])
    ctx = {"source_scene": "sandbox_showcase"} if privacy_ctx is None else privacy_ctx
    toy = None
    if public and not text and free_api_gateway.is_cloud_free_tier_allowed(**ctx):
        try:
            response = await free_api_gateway.run_antigravity_sandbox(brief + "\n" + _CLOUD_CHECK, timeout_sec=180.0)
            if response.get("ok"):
                toy = await asyncio.to_thread(_parse_toy, response["text"], cap, public)
        except Exception:
            logger.info("小屋云端生成或校验失败，本次改用本地 agy")
    if toy is None:
        request = json.dumps({"title": title, "caption": caption, "text": text}, ensure_ascii=False)
        try:
            raw = await _local_toy(brief + "\n只用本次创作要求，不读取文件或调用工具。\n" + request)
            toy = await asyncio.to_thread(_parse_toy, raw, cap, public)
        except Exception:
            raise ValueError("本地 agy 未能生成通过校验的网页作品") from None
    toy["title"] = title or toy["title"]
    toy["caption"] = caption or toy["caption"]
    if public:
        audit_public_snapshot({"title": toy["title"], "caption": toy["caption"]})
    artifact = await asyncio.to_thread(studio.create_studio_web_toy, **toy, visibility=visibility,
                                       author_uid=author_uid, author_name="小屋工坊", daily=daily)
    if artifact["visibility"] == "public":
        try:
            if (await asyncio.to_thread(get_showcase_settings))["public_showcase_enabled"]:
                await asyncio.to_thread(export_public_showcase_bundle)
        except (OSError, ValueError):
            logger.warning("作品已保存，本地展馆快照更新失败")
            return {**artifact, "showcase_error": "作品已保存，展馆快照待更新"}
    return artifact


async def _daily_showcase_toy():
    try:
        if await asyncio.to_thread(studio.showcase_generation_limit, daily=True):
            await generate_showcase_web_toy(daily=True)
    except Exception:
        logger.warning("本轮每日小屋作品未生成")


async def run_showcase_sync_once() -> dict:
    if not config.FEATURE_SANDBOX:
        return {"skipped": True, "reason": "角色未开启小屋", "interval_min": 15}

    settings = await asyncio.to_thread(get_showcase_settings)
    interval = settings["public_showcase_interval_min"]
    if not (settings["public_showcase_enabled"] and settings["public_showcase_auto_push"]):
        return {"skipped": True, "reason": "未开启自动发布", "interval_min": interval}

    result = await asyncio.to_thread(push_public_showcase_bundle, force=False)
    pulled = result.get("pulled") or {}
    merged = int(pulled.get("merged", 0) or 0)
    note = f"合并 {merged} 条公网互动，" if merged > 0 else ""
    logger.info("小屋展馆同步：%s%s", note, result.get("reason") or "推送完成")
    return {**result, "interval_min": interval}


async def sandbox_showcase_sync_worker() -> None:
    daily_task = None
    async with asyncio.TaskGroup() as tasks:
        while config.FEATURE_SANDBOX:
            if (config.AGENT_FEATURES.get("sandbox_daily_auto_create_enabled", False) is True
                    and (daily_task is None or daily_task.done())):
                daily_task = tasks.create_task(_daily_showcase_toy())
            try:
                result = await run_showcase_sync_once()
                delay = result["interval_min"] * 60
            except Exception as exc:
                logger.warning("小屋展馆同步失败：%s", exc)
                delay = 5 * 60
            await asyncio.sleep(delay)
