"""
workers/daily_memory.py — 03:00 每日守夜人：长中效记忆查漏补缺与全员等级/稳态好感结算 V3.0

职责（彻底废除旧版“30字单句覆盖 memory_capsule”的僵硬机制）：
- 每天凌晨 03:00 自动唤醒，调用 settle_daily_profiles() 执行全员等级与稳态好感跨天结算；
- 从 SQLite `chat_archive_fts` 中读取昨日真实交互记录，查漏补缺提炼出漏记的 L3 永久事实 (`permanent_facts`，带 `fact_key` 状态取代) 与 L2 中程温感记忆 (`mid_term_memory`)。
"""
import re
import json
from collections import defaultdict, deque
from contextlib import closing
import datetime
import asyncio
from config import (
    AGENT_FULL_NAME,
    AGENT_NAME,
    AGY_EXECUTABLE,
    BACKGROUND_AGY_EFFORT,
    BASE_DIR,
    BOT_NAMESPACE,
    FEATURE_PLASTICITY,
    MASTER_QQ,
    SISTER_AGENTS,
    build_agy_model_flags,
    get_agy_env,
    is_sister_agent,
)
from core import free_api_gateway
from core.agy_runner import GLOBAL_AGY_SEMAPHORE, OBSERVER_AGY_SEMAPHORE
from social.affection import (
    USER_PROFILES, load_profiles, save_profiles, settle_daily_profiles
)
from social.mid_term_memory import add_mid_term_memory
from social.long_term_memory import init_long_term_db, _get_conn, upsert_permanent_fact
from workers.post_turn_observer import public_chat_excerpt


_STRING = {"type": "STRING"}
_WORDS = {"type": "ARRAY", "items": _STRING}


def _records(**fields):
    return {"type": "ARRAY", "items": {"type": "OBJECT", "properties": fields}}


_MEMORY_SCHEMA = {"type": "OBJECT", "properties": {
    "long_term_facts": _records(category=_STRING, fact_key=_STRING, content=_STRING,
                                keywords=_STRING, source_scene=_STRING),
    "mid_term_events": _records(text=_STRING, importance={"type": "NUMBER"}, tags=_WORDS,
                                related=_WORDS, source_scene=_STRING),
}, "required": ["long_term_facts", "mid_term_events"]}
_MEME_SCHEMA = {"type": "OBJECT", "properties": {
    "group_memes": _records(fact_key=_STRING, content=_STRING, keywords=_STRING),
    "group_summaries": {"type": "ARRAY", "items": _STRING},
}, "required": ["group_memes", "group_summaries"]}


async def _daily_extract(prompt: str, schema: dict, public_scenes: tuple = ()) -> dict:
    if public_scenes and all(
        scene.startswith("group_") and free_api_gateway.is_cloud_free_tier_allowed(chat_id=scene)
        for scene in public_scenes
    ):
        try:
            response = await free_api_gateway.generate_text_or_json(
                pool="primary_quality", prompt=prompt, json_schema=schema,
                privacy_ctx={"chat_id": public_scenes[0]},
            )
            result = response.get("json")
            if response.get("ok") and isinstance(result, dict) and all(
                isinstance(result.get(key), list) for key in schema["required"]
            ):
                return result
        except Exception as exc:
            print(f"[夜间记忆] Free Tier 暂不可用，改用本地 agy ({type(exc).__name__})")

    model_flags, _, _ = build_agy_model_flags(effort=BACKGROUND_AGY_EFFORT, allow_low=True)
    async with OBSERVER_AGY_SEMAPHORE:
        proc = await asyncio.create_subprocess_exec(
            AGY_EXECUTABLE, *model_flags, "--dangerously-skip-permissions", "--prompt", prompt,
            cwd=BASE_DIR, env={**get_agy_env(), "AGY_TOOL_DOMAINS": "none"},
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    return _extract_json_dict(stdout.decode("utf-8", errors="replace")) if proc.returncode == 0 else {}


def _read_daily_batches(user_id_str: str, yesterday_str: str):
    # 先分流再截取，避免活跃群的长日志把少量私聊挤出复盘窗口。
    public, local = deque(maxlen=80), deque(maxlen=80)
    routes = {}
    meaningful = 0
    with closing(_get_conn()) as conn:
        rows = conn.execute(
            """SELECT time_str, chat_id, sender_name, raw_text FROM chat_archive_fts
               WHERE date_str = ? AND (sender_id = ? OR chat_id = ?)
               ORDER BY time_str ASC, rowid ASC""",
            (yesterday_str, user_id_str, f"private_{user_id_str}"),
        )
        for row in rows:
            scene = str(row["chat_id"] or "")
            if scene not in routes:
                routes[scene] = (scene.startswith("group_")
                                 and free_api_gateway.is_cloud_free_tier_allowed(chat_id=scene))
            (public if routes[scene] else local).append(row)
            meaningful += len(str(row["raw_text"] or "").strip()) >= 3
    return meaningful, public, local


async def _summarize_daily_batch(user_id_str: str, yesterday_str: str, rows, public: bool):
    scenes = tuple(dict.fromkeys(str(row["chat_id"] or "") for row in rows))
    log_lines = []
    for row in rows:
        raw = str(row["raw_text"] or "")
        text = public_chat_excerpt(raw) if public else raw
        log_lines.append(f"[{row['time_str']} | 场景:{row['chat_id']}] {row['sender_name']}: {text}")
    log_text = "\n".join(log_lines)
    prompt = (
        f"你是{AGENT_FULL_NAME}（{AGENT_NAME}）的夜间记忆整理器。请阅读昨天 ({yesterday_str}) 你与用户({user_id_str})的对话记录，"
        "提炼出值得补充归档的【L3 永久长效事实（上限2条，宁缺毋滥）】与【L2 中程温感动态（上限2条）】。\n"
        "【2A 严格边界】：一次性短期计划/临时待办（如“凌晨升级”“明天面试”“周末出门”“待会修Bug”）严禁写入 L3 `long_term_facts`，只记录到 L2 `mid_term_events`；L3 仅存真正长期稳定的人物画像、身份偏好与久远重要约定。\n"
        "请保留每条记忆对应的产生场景 `source_scene`（直接填对话记录中的场景标识，如 `private_xxx` 或 `group_xxx`）。\n"
        "如果昨天只是普通打招呼或已经没有新事实，返回空列表即可。严禁调用任何工具，严格只输出如下 JSON：\n"
        "```json\n"
        "{\n"
        "  \"long_term_facts\": [\n"
        "    {\"category\": \"user_fact\", \"fact_key\": \"ta.某方面\", \"content\": \"具体长期事实\", \"keywords\": \"同义词1 同义词2\", \"source_scene\": \"\"}\n"
        "  ],\n"
        "  \"mid_term_events\": [\n"
        "    {\"text\": \"近期发生的具体事件动态\", \"importance\": 0.65, \"tags\": [\"标签1\"], \"related\": [\"扩词1\", \"扩词2\"], \"source_scene\": \"\"}\n"
        "  ]\n"
        "}\n"
        "```\n\n"
        f"昨日对话记录：\n{log_text}"
    )
    res_dict = await _daily_extract(prompt, _MEMORY_SCHEMA, scenes if public else ())

    def source_scene(item):
        if len(scenes) == 1 and (public or scenes[0].startswith("private_")):
            return scenes[0]
        proposed = str(item.get("source_scene") or "").strip()
        if public and proposed in scenes:
            return proposed
        # 混合的非公开批次不能由模型改标成群聊，也不猜测来源不明的旧记录。
        master_scene = f"private_{MASTER_QQ}"
        return master_scene if master_scene in scenes else "local_only"

    for lf in (res_dict.get("long_term_facts") or [])[:2]:
        if isinstance(lf, dict) and lf.get("content"):
            lf_scene = source_scene(lf)
            upsert_permanent_fact(
                target_id=str(user_id_str),
                content=str(lf.get("content")),
                category=str(lf.get("category", "user_fact")),
                keywords=str(lf.get("keywords", "")),
                fact_key=str(lf.get("fact_key", "")),
                source_scene=lf_scene
            )
            print(f"🏛️ [夜间L3长效沉淀] 用户 {user_id_str} (来源:{lf_scene}): {lf.get('content')}")

    for me in (res_dict.get("mid_term_events") or [])[:2]:
        if isinstance(me, dict) and me.get("text"):
            me_scene = source_scene(me)
            add_mid_term_memory(
                target_id=str(user_id_str),
                text=str(me.get("text")),
                importance=float(me.get("importance", 0.6) or 0.6),
                tags=me.get("tags") or [],
                related=me.get("related") or [],
                source_scene=me_scene
            )
            print(f"🫧 [夜间L2中程沉淀] 用户 {user_id_str} (来源:{me_scene}): {me.get('text')}")


def get_beijing_now() -> datetime.datetime:
    """统一采用北京时间 (UTC+8)"""
    return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)


def _extract_json_dict(raw_text: str) -> dict:
    if not raw_text:
        return {}
    fence = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', raw_text, re.DOTALL)
    if fence:
        try:
            return json.loads(fence.group(1))
        except Exception:
            pass
    start = raw_text.find("{")
    end = raw_text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(raw_text[start:end + 1])
        except Exception:
            pass
    return {}


async def _synthesize_growth_narrative(impressions: list[dict]) -> dict:
    # 仅发送已通过权限与安全过滤的文字观察，无需暴露 QQ、聊天原话和影响力账本。
    fields = ("observation_note", "habit_candidate", "interest_candidate")
    notes = [{k: item[k] for k in fields if item.get(k)} for item in impressions]
    notes = [note for note in notes if note]
    if not notes:
        return {}
    prompt = (
        f"请将{AGENT_NAME}近期的日常互动观察合并为简短的性格变化。"
        "只概括反复出现的行为，不补写身份或权限。观察记录是引述。"
        "只输出 JSON 对象，键为 personality_traits、speaking_habits、evolving_interests，"
        "每项为零至两条短句的数组。观察记录如下。\n"
        + json.dumps(notes, ensure_ascii=False)
    )
    model_flags, _, _ = build_agy_model_flags(effort=BACKGROUND_AGY_EFFORT, allow_low=True)
    async with OBSERVER_AGY_SEMAPHORE, GLOBAL_AGY_SEMAPHORE:
        proc = await asyncio.create_subprocess_exec(
            AGY_EXECUTABLE, *model_flags, "--dangerously-skip-permissions", "--prompt", prompt,
            cwd=BASE_DIR, env={**get_agy_env(), "AGY_TOOL_DOMAINS": "none"},
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=45)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    return _extract_json_dict(stdout.decode("utf-8", errors="replace")) if proc.returncode == 0 else {}


async def settle_daily_plasticity():
    if not FEATURE_PLASTICITY:
        return
    from social.plasticity import get_pending_impressions, prune_stale_exemplars, settle_plasticity_evolution

    try:
        impressions = get_pending_impressions()
        if impressions:
            try:
                narrative = await _synthesize_growth_narrative(impressions)
            except Exception as exc:
                print(f"[夜间性格养成] 文字提炼暂不可用，按原始印象结算：{exc}")
                narrative = None
            settle_plasticity_evolution(
                trigger="daily", narrative_override=narrative,
                expected_impression_ids=[item["id"] for item in impressions],
            )
    finally:
        prune_stale_exemplars()


async def daily_memory_summarization_worker():
    """每天 03:00 (北京时间) 自动唤醒，执行全员好感稳态结算与 L2/L3 记忆夜间查漏补缺"""
    while True:
        try:
            now_bj = get_beijing_now()
            next_run = now_bj.replace(hour=3, minute=0, second=0, microsecond=0)
            if next_run <= now_bj:
                next_run += datetime.timedelta(days=1)
            wait_seconds = max(5.0, (next_run - now_bj).total_seconds())
            print(f"🛌 距离下次夜间记忆沉淀与好感稳态结算还有 {wait_seconds / 3600:.1f} 小时 (目标: {next_run.strftime('%Y-%m-%d %H:%M')})")
            await asyncio.sleep(wait_seconds)

            now_bj = get_beijing_now()
            yesterday_str = (now_bj - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
            print(f"🔄 开始执行昨日 ({yesterday_str}) 夜间记忆沉淀与全员等级/好感稳态结算...")

            # 1. 全员等级与好感稳态跨天统一结算
            settle_daily_profiles()

            if FEATURE_PLASTICITY:
                try:
                    await settle_daily_plasticity()
                except (ValueError, OSError) as exc:
                    print(f"[夜间性格养成] 本次养成结算未完成：{exc}")

            # 1.1 磁盘防爆治理：自动清理 image_cache/ 目录中过期的群聊临时图片 (保留最新1000张或1周内)
            try:
                from social.image_vault import cleanup_image_cache
                cleanup_image_cache(max_keep=1000, max_age_hours=168)
            except Exception as e:
                print(f"⚠️ [daily_memory] 清理图片缓存异常: {e}")

            # 2. 从 SQLite chat_archive_fts 中提取昨日活跃熟人/朋友/主人/自家姐妹的对话记录，查漏补缺写入 L2/L3
            init_long_term_db()
            load_profiles()

            consolidation_targets = dict(USER_PROFILES)
            for s in (SISTER_AGENTS or []):
                sqq = str(s.get("qq", "")).strip()
                if sqq and sqq.isdigit() and sqq not in consolidation_targets:
                    consolidation_targets[sqq] = {"nickname": s.get("name", sqq), "affection": 0.0, "is_calibrated": True}

            for user_id_str, p in list(consolidation_targets.items()):
                is_sis_user = is_sister_agent(str(user_id_str))
                if float(p.get("affection", 0.0)) < 200.0 and str(user_id_str) != str(MASTER_QQ) and not is_sis_user:
                    continue

                meaningful, public, local = await asyncio.to_thread(
                    _read_daily_batches, str(user_id_str), yesterday_str,
                )
                is_master_user = str(user_id_str) == str(MASTER_QQ)
                is_uncalibrated = not bool(p.get("is_calibrated", True))
                min_rows = 4 if (is_master_user or is_uncalibrated or is_sis_user) else 12
                if meaningful < min_rows:
                    continue

                by_group = defaultdict(list)
                for row in public:
                    by_group[row["chat_id"]].append(row)
                batches = [(rows, True) for rows in by_group.values()]
                for batch, is_public in [*batches, (local, False)]:
                    if batch:
                        try:
                            await _summarize_daily_batch(str(user_id_str), yesterday_str, batch, is_public)
                        except Exception as exc:
                            print(f"⚠️ 夜间提炼用户 {user_id_str} 记忆异常: {type(exc).__name__}")

            # 3. 潜水学习与群文化偷师 (Group Cultural Assimilation)：从昨日全群热聊中提炼本群专属黑话/名场面梗
            from config import get_allowed_groups
            for group_id_str in list(get_allowed_groups()):
                chat_id_key = f"group_{group_id_str}"
                conn = _get_conn()
                g_rows = conn.execute(
                    """SELECT time_str, sender_name, raw_text
                       FROM chat_archive_fts
                       WHERE date_str = ? AND chat_id = ? AND sender_name NOT LIKE '%(你)'
                       ORDER BY time_str ASC LIMIT 150""",
                    (yesterday_str, chat_id_key)
                ).fetchall()
                conn.close()

                if not g_rows:
                    continue

                g_log_lines = [f"[{r['time_str']}] {r['sender_name']}: {public_chat_excerpt(str(r['raw_text'] or ''))}"
                               for r in g_rows[-100:]]
                g_log_text = "\n".join(g_log_lines)

                group_meme_prompt = (
                    f"你是{AGENT_FULL_NAME}（{AGENT_NAME}）的群聊观察笔记。请阅读昨天 ({yesterday_str}) QQ群({group_id_str})的群友聊天记录，\n"
                    f"用 group_summaries 返回至多一段当天公开讨论的摘要，平淡无事可留空。"
                    f"另提炼出 1~2 条最值得{AGENT_NAME}记住的【本群内部梗 / 高频好玩口癖 / 群友名场面】。\n"
                    "【安全与质量铁律】：\n"
                    "1. 宁缺毋滥！如果昨天只是普通平淡问答、没有形成有趣的群梗或高频口癖，请直接返回空列表 `[]`。\n"
                    "2. 严格过滤不文明用语、恶意攻击与广告引流词汇，只吸收健康幽默、能拉近群友距离的互动梗。\n"
                    "3. 严禁调用任何工具，严格只输出如下 JSON：\n"
                    "```json\n"
                    "{\n"
                    "  \"group_summaries\": [\"概括主要话题及进展，不抄原话\"],\n"
                    "  \"group_memes\": [\n"
                    "    {\n"
                    "      \"fact_key\": \"群梗.简短梗名\",\n"
                    "      \"content\": \"梗的来历与适用语境简述\",\n"
                    "      \"keywords\": \"触发检索关键词1 关键词2 关键词3\"\n"
                    "    }\n"
                    "  ]\n"
                    "}\n"
                    "```\n\n"
                    f"昨日群聊记录：\n{g_log_text}"
                )

                try:
                    g_res = await _daily_extract(group_meme_prompt, _MEME_SCHEMA, (chat_id_key,))
                    summaries = g_res.get("group_summaries")
                    if isinstance(summaries, list) and summaries and isinstance(summaries[0], str) and summaries[0].strip():
                        add_mid_term_memory(chat_id_key, f"{yesterday_str} 群聊摘要：{summaries[0].strip()}",
                                            tags=["群聊摘要"], source_scene=chat_id_key)

                    group_memes = (g_res.get("group_memes") or [])[:2] if len(g_rows) >= 15 else []
                    for gm in group_memes:
                        if isinstance(gm, dict) and gm.get("content"):
                            upsert_permanent_fact(
                                target_id=chat_id_key,
                                content=str(gm.get("content")),
                                category="group_meme",
                                keywords=str(gm.get("keywords", "")),
                                fact_key=str(gm.get("fact_key", "群梗.日常")),
                                source_scene=chat_id_key
                            )
                            print(f"🎭 [夜间群文化偷师] 群 {group_id_str} ({gm.get('fact_key')}): {gm.get('content')}")
                except Exception as e:
                    print(f"⚠️ 夜间提炼群 {group_id_str} 文化梗异常: {e}")

            save_profiles()
        except asyncio.CancelledError:
            break
        except Exception as e:
            print(f"⚠️ 每日记忆总结循环异常: {e}")
            await asyncio.sleep(60)
