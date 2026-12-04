"""Phase 3 的 Decision 1 题库。消息判定只接收已知来源的群聊原文。"""

import base64
import json
import re

from core import free_api_gateway as gateway


def _noul(key, question):
    return {"id": key, "type": "noul", "instructions": question}


def _score(key, question, levels):
    return {"id": key, "type": "score", "instructions": question, "criteria": levels}


_TOOLS = {
    "memory": "检索、记录或核销记忆和约定",
    "music": "点歌、重播或分享音乐",
    "game": "开启或操作桌游",
    "sandbox": "查看或操作小房间、创意工坊",
    "deskpet": "查看或操作桌宠、电脑桌面",
    "bili": "查询或操作哔哩哔哩视频、动态",
    "qzone": "查询或操作 QQ 空间",
    "trend": "查询热搜、流行梗或新闻",
}
_TONES = {"warm": "真诚亲切", "harsh": "尖锐不满", "playful": "轻松打趣",
          "anxious": "担忧紧张", "neutral": "平淡中性"}
_GROUP_QUESTIONS = [
    _noul(f"need_{key}", f"结合前文，最新发言是否需要机器人{action}？否定、禁止或仅提及该操作时答否。")
    for key, action in _TOOLS.items()
] + [
    {"id": "user_tone", "type": "choice", "criteria": _TONES,
     "instructions": "选择最新发言的真实语气，结合语境和反话。"},
    _noul("is_sarcasm", "最新发言是否用表面赞扬或同意表达挖苦、不满？区分真心称赞。"),
    _score("tone_intensity", "最新发言的情绪强度。", ["极弱", "轻微", "中等", "强", "极强"]),
    _noul("should_chime_in", "现在机器人主动搭话是否自然且有帮助？群公告、请勿打断和他人间的对话宜沉默。"),
]
_OBSERVER_QUESTIONS = [
    _noul("has_new_fact_or_memory", "这段群聊是否产生值得保留的新事实、记忆或约定？"),
    _noul("has_mood_or_affection_shift", "是否有值得记录的情绪、关系或好感变化？注意反讽。"),
    _noul("resolved_pending_promise", "是否有履约、完成计划或核销待办的迹象？"),
]


def _allowed_group(ctx):
    if not ctx or not str(ctx.get("chat_id", "")).startswith("group_"):
        return False
    if ctx.get("source_scene", ctx["chat_id"]) != ctx["chat_id"]:
        return False
    try:
        return gateway.is_cloud_free_tier_allowed(**ctx)
    except Exception:
        return False


def _between(value, upper):
    return type(value) in (float, int) and 0 <= value <= upper


async def _ask(inputs, questions, timeout, privacy_ctx=None):
    """验证整批的题号、类型和数值，任何一项缺失就使用调用方的本地结果。"""
    try:
        response = await gateway.run_decisions(inputs, questions, timeout_sec=timeout, privacy_ctx=privacy_ctx)
        if not response.get("ok"):
            return {}
        answers = response["answers"]
        for q in questions:
            a = answers[q["id"]]
            kind = q["type"]
            if a["type"] != kind or not _between(a["confidence"], 1):
                return {}
            if kind == "noul" and not _between(a["noul"], 1):
                return {}
            if kind == "choice" and a["choice"] not in q["criteria"]:
                return {}
            if kind == "score" and not _between(a["score"], len(q["criteria"]) - 1):
                return {}
        return answers
    except Exception:
        return {}


def public_message_text(text: str) -> str:
    # QQ 引用缓存跨会话，绝不上传展开的引文、CQ 图片地址或本地文件参数。
    return re.sub(r"\[CQ:[^\]]*\]", "", text.partition("【回复 @")[0]).strip()


async def evaluate_group_message_gates(recent_context: str, latest_msg: str, bot_profile: dict) -> dict:
    chat = bot_profile.get("chat_id", "")
    ctx = {"chat_id": chat, "source_scene": bot_profile.get("source_scene", chat),
           "sender_id": bot_profile.get("sender_id", ""),
           "contains_master_private": bot_profile.get("contains_master_private", False)}
    if bot_profile.get("is_private") or not _allowed_group(ctx):
        return {}
    latest = public_message_text(latest_msg)
    if not latest:
        return {}
    payload = {"机器人": str(bot_profile.get("name", ""))[:60],
               "本群前文": public_message_text(recent_context)[-1200:], "最新发言": latest[:1600]}
    answers = await _ask([json.dumps(payload, ensure_ascii=False)], _GROUP_QUESTIONS, 2.5, ctx)
    if not answers:
        return {}
    return {**{f"need_{k}": answers[f"need_{k}"]["noul"] for k in _TOOLS},
            "should_chime_in": answers["should_chime_in"]["noul"],
            "is_sarcasm": answers["is_sarcasm"]["noul"] >= 0.65,
            "user_tone": answers["user_tone"]["choice"],
            # SDK 的 score 是从 0 起算的概率加权期望，保留小数。
            "tone_intensity": 1 + answers["tone_intensity"]["score"]}


async def should_run_post_turn_observer(turn_summary: str, *, privacy_ctx: dict | None = None) -> bool:
    if not turn_summary.strip() or not _allowed_group(privacy_ctx):
        return True
    answers = await _ask([turn_summary], _OBSERVER_QUESTIONS, 3.0, privacy_ctx)
    return not answers or not all(a["noul"] < 0.35 and a["confidence"] >= 0.7 for a in answers.values())


async def score_bili_candidates(candidates: list[dict], persona_interests: str) -> list[dict]:
    """输入已按公式排序。共用一次批请求，题号把每张封面和评分绑定到同一个候选。"""
    top = candidates[:5]
    if not top:
        return []
    inputs = [f"兴趣：{persona_interests[:800]}"]
    questions = []
    for i, video in enumerate(top):
        label = f"候选 {i + 1}"
        fields = {k: str(video.get(k, ""))[:480] for k in ("title", "author")}
        fields["description"] = str(video.get("description") or video.get("desc") or "")[:800]
        inputs.append(label + "\n" + json.dumps(fields, ensure_ascii=False))
        cover = video.get("cover_bytes")
        mime = video.get("cover_mime_type", "image/jpeg")
        if isinstance(cover, bytes) and 0 < len(cover) <= 1024 * 1024 and mime in ("image/jpeg", "image/png", "image/webp"):
            inputs.append({"type": "image", "mime_type": mime, "data": base64.b64encode(cover).decode("ascii")})
        questions.extend([
            _score(f"interest_score_{i}", f"仅看{label}，它的实际内容符合兴趣吗？",
                   ["无关", "略有关联", "一般", "感兴趣", "非常契合"]),
            _noul(f"is_clickbait_or_ad_{i}", f"仅看{label}，它是否明显以夸张标题、引流或推销充当内容？"),
        ])
    answers = await _ask(inputs, questions, 3.0, {"source_scene": "bili_video"})
    if not answers:
        return top
    ranked = []
    for i, video in enumerate(top):
        ad_prob = answers[f"is_clickbait_or_ad_{i}"]["noul"]
        if ad_prob >= 0.8:
            continue
        interest = 1 + answers[f"interest_score_{i}"]["score"]
        score = video.get("_multi_score", 0) + 20 * (interest - 3) - 20 * ad_prob
        ranked.append({**video, "interest_score": interest, "is_clickbait_or_ad": ad_prob,
                       "_decision_score": score})
    return sorted(ranked, key=lambda v: v["_decision_score"], reverse=True)


async def check_doubt_friend_spam(nickname: str, comment: str) -> dict:
    """仅用于已启用守卫的疑虑申请，只发送申请表中的两个字段。"""
    question = _noul("is_spam_ad", "这个好友申请是否明显为商业广告或色情引流？普通自我介绍及空白留言应答否。")
    form = {"昵称": nickname[:120], "验证留言": comment[:800]}
    answers = await _ask([json.dumps(form, ensure_ascii=False)], [question], 3.0)
    if not answers:
        return {}
    result = answers["is_spam_ad"]
    return {"is_spam_ad": result["noul"], "confidence": result["confidence"]}
