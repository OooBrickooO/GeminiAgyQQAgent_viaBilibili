"""
bot_daemon.py — 多 Agent QQ 常驻守护进程根入口 (B1 单代码库 Profile 驱动)

用法：
  python bot_daemon.py                 # 默认运行 mi (或由 QQ_AGENT_ID 指定)
  python bot_daemon.py --agent sister  # 运行 sister 实例
"""
import argparse
import asyncio
import os
import subprocess
import sys


def _bootstrap_agent_env():
    """在导入 config 及任何子模块之前解析 --agent，确保单进程绑定到对应 Profile。"""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-a", "--agent", default=None)
    known, _ = parser.parse_known_args(sys.argv[1:])
    if known.agent:
        os.environ["QQ_AGENT_ID"] = str(known.agent).strip().lower()


_bootstrap_agent_env()

import websockets
from config import (
    AGENT_DISPLAY_NAME,
    AGENT_FEATURES,
    AGENT_ID,
    AGENT_NAME,
    BASE_DIR,
    BOT_QQ,
    FEATURE_BILI,
    FEATURE_BREATHE,
    FEATURE_DAILY_MEMORY,
    FEATURE_DESKPET,
    FEATURE_FRIEND_REQUEST,
    FEATURE_PLASTICITY,
    FEATURE_QZONE,
    FEATURE_SANDBOX,
    FEATURE_TRENDS,
    FEATURE_TTS,
    INTERNAL_BUBBLE_PORT,
    ONEBOT_WS_URL,
    check_unmigrated_legacy_data,
    ensure_agent_runtime_dirs,
    sanitize_process_env,
)
from core.bubble_dispatcher import start_bubble_dispatcher
from attention.debounce_queue import handle_incoming_event
from workers.breathe import breathe_manager
from workers.daily_memory import daily_memory_summarization_worker
from workers.qzone_diary import daily_qzone_diary_worker
from workers.qzone_observer import qzone_patrol_worker
from workers.bili_worker import bili_surfing_worker, bili_dynamic_daily_worker
from workers.friend_request_worker import friend_request_worker
from trends.trend_manager import TrendManager

if FEATURE_SANDBOX:
    from core import sister_chat
    from social.sandbox_room import record_sister_visit

    sister_chat.on_sister_visit = record_sister_visit


async def connect_napcat():
    print(f"🤖 当前启动智能体: [{AGENT_ID}] {AGENT_DISPLAY_NAME} | QQ: {BOT_QQ} | 气泡网关: :{INTERNAL_BUBBLE_PORT}")
    print(
        "🧩 功能开关: "
        f"QQ空间={FEATURE_QZONE} | 心情/好感=True | 桌游={AGENT_FEATURES.get('games', True)} | "
        f"B站={FEATURE_BILI} | TTS语音={FEATURE_TTS} | 桌宠={FEATURE_DESKPET} | 性格养成={FEATURE_PLASTICITY} | "
        f"秘密基地={FEATURE_SANDBOX}"
    )

    legacy_pending = check_unmigrated_legacy_data()
    if legacy_pending:
        print(
            "⚠️ [重要提醒] 检测到项目根目录仍有未迁移至 agents/mi/data 的旧数据文件 "
            f"({', '.join(legacy_pending)})！请尽快先停止服务并运行: "
            "python3 migrate_to_multi_agent.py --execute"
        )

    print(f"正在连接到 {AGENT_NAME} 的 OneBot 耳朵 ({ONEBOT_WS_URL})...")
    await start_bubble_dispatcher()

    if FEATURE_BREATHE:
        asyncio.create_task(breathe_manager())
    if FEATURE_DAILY_MEMORY:
        asyncio.create_task(daily_memory_summarization_worker())
    if FEATURE_QZONE:
        asyncio.create_task(daily_qzone_diary_worker())
        asyncio.create_task(qzone_patrol_worker())
    if FEATURE_BILI:
        asyncio.create_task(bili_surfing_worker())
        asyncio.create_task(bili_dynamic_daily_worker())
    if FEATURE_FRIEND_REQUEST:
        asyncio.create_task(friend_request_worker())
    if FEATURE_TRENDS:
        asyncio.create_task(TrendManager.fetch_and_cache_morning_trends())
    if FEATURE_SANDBOX:
        from workers.sandbox_showcase_worker import sandbox_showcase_sync_worker

        asyncio.create_task(sandbox_showcase_sync_worker())

    while True:
        try:
            async with websockets.connect(ONEBOT_WS_URL) as ws:
                print(f"✅ [{AGENT_ID}/{AGENT_NAME}] 顺风耳连接成功！开始 24 小时监听...")
                while True:
                    msg = await ws.recv()
                    if isinstance(msg, bytes):
                        msg = msg.decode("utf-8")
                    await handle_incoming_event(msg)
        except Exception as e:
            print(f"❌ [{AGENT_ID}/{AGENT_NAME}] 连接断开，3秒后自动重连... ({e})")
            await asyncio.sleep(3)


if __name__ == "__main__":
    from core.log_manager import setup_categorized_logging
    ensure_agent_runtime_dirs()
    setup_categorized_logging()

    print(f"=========== [{AGENT_ID}] {AGENT_DISPLAY_NAME} 智能体启动流程 ===========")
    sanitize_process_env()

    print("1. 正在强制锁定代理节点...")
    force_script = os.path.join(BASE_DIR, "force_global.py")
    if os.path.exists(force_script):
        subprocess.run([sys.executable, force_script])

    print("\n2. 正在启动网络监听...")
    asyncio.run(connect_napcat())
