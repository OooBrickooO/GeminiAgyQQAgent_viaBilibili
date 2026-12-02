"""在当前角色的守护进程中定时发布已审查的小屋快照。"""
import asyncio
import logging

import config
from social.sandbox_showcase import get_showcase_settings, push_public_showcase_bundle

logger = logging.getLogger(__name__)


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
    while config.FEATURE_SANDBOX:
        try:
            result = await run_showcase_sync_once()
            delay = result["interval_min"] * 60
        except Exception as exc:
            logger.warning("小屋展馆同步失败：%s", exc)
            delay = 5 * 60
        await asyncio.sleep(delay)
