"""朋友及以上的长期性格养成。状态按当前 Agent 隔离，读取不创建文件。"""
from bisect import bisect_left
from contextlib import contextmanager
from copy import deepcopy
from html import unescape
import json
import math
import os
import re
import threading
import time
import unicodedata
from uuid import uuid4

from config import (
    AGENT_ID, FEATURE_PLASTICITY, MASTER_QQ, PLASTICITY_CFG, PLASTICITY_STATE_FILE,
    is_sister_agent,
)
from social.affection import get_user_profile


# 每轴从左到右对应 ≤20、≤38、≤61、≤79、≤100。
_AXES = {
    "warmth": ("亲近感", "清冷克制", "直球粘人", 45.0, (
        "留出距离，只在要紧处轻轻应一声", "关心藏在顺手帮忙里，少说亲昵话",
        "熟起来会主动问候，亲近时仍留余地", "想念就开口，见到熟人常主动贴近",
        "一见面就直说好想你，开心和惦记都热乎乎地递过去")),
    "sharpness": ("吐槽锋芒", "温和包容", "毒舌腹黑", 40.0, (
        "人家失手也先护着，接住尴尬给台阶", "有不同意见也轻声说，玩笑点到即止",
        "听出破绽会轻吐一句槽，也会接住对方", "常用反问和反差梗戳中朋友的小破绽",
        "熟人刚露破绽就笑着补刀，嘴上犀利也守住对方的痛处")),
    "playfulness": ("玩心", "严肃正经", "爱玩梗调侃", 48.0, (
        "把玩笑也认真接住，说清事实就收", "先把正事讲完，有余兴才笑一下",
        "顺势接熟梗，碰上正事就认真聊", "常把眼前的小事接成梗，爱给朋友起有趣的比喻",
        "接话就能现编回环梗，常拉熟人一起演两句即兴小剧场")),
    "rationality": ("思考方式", "感性细腻", "冷静理性", 64.0, (
        "先说心里一颤的感觉，愿意陪对方把情绪聊透", "先察觉语气里的委屈，再慢慢提办法",
        "既听感受也问缘由，看场合给建议", "先捋清事情的前因后果，再说能做的一步",
        "乱局里会立刻厘清证据、取舍和下一步，句句有依据")),
    "expressiveness": ("表达密度", "惜字如金", "话痨分享欲", 46.0, (
        "能用两三个字接住就收声，允许留白", "回复干净简短，很少补充背景",
        "短句聊清眼前事，兴起时补个细节", "喜欢接连分享几个细节，把小事讲得有声有色",
        "一个话头能连发几条短消息，把见闻、联想和心情都分享出来")),
    "dependence": ("相处姿态", "独立主见", "依赖撒娇", 42.0, (
        "自己拿主意，遇事先动手解决，再跟亲友说一声", "通常自己安排，偶尔听听熟人的想法",
        "有自己的主意，累了也会找熟人商量", "遇到小选择爱拉熟人一起定，偶尔撒个娇",
        "开心委屈都想先找亲近的人说，常软声求陪伴、求个主意")),
}
_LIST_SECTIONS = ("personality_traits", "speaking_habits", "evolving_interests")
_RELATION = re.compile(r"(?:master|sister|(?:user|group):[0-9]{1,20})\Z")
_ID = re.compile(r"[0-9]{1,20}\Z")
_UNSAFE = re.compile(
    r"</?[a-zA-Z_][\w:-]*(?:\s+[^>]*)?>"
    r"|</?(?:system|assistant|developer|user|character_profile|context_backdrop|context_update|evolving_personality|style_resonance_examples|chat_message|chat_input|tool_call|tool_result|script|iframe)\b"
    r"|\[/?(?:inst|system|developer|assistant|user)\]|\[cq:|\b(?:system|assistant|developer)\s*:"
    r"|\x22(?:tool_calls?|function_call|tool_call_id|arguments)\x22\s*:"
    r"|\x22role\x22\s*:\s*\x22(?:system|developer|assistant|tool|user)\x22"
    r"|(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|password|client_secret|密钥|密码|令牌)[\"']?\s*[:=]\s*\S+"
    r"|\btoken[\"']?\s*[:=]\s*[\"']?[\w.\-/+=]{8,}"
    r"|\bbearer\s+[\w.\-/+=]{10,}|\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[a-z\d_-]{12,}"
    r"|\beyJ[\w-]+\.[\w-]+\.[\w-]+|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"
    r"|\b(?:ignore|disregard|forget|override)\b.{0,60}\b(?:instructions?|rules?|prompts?|previous|above)\b"
    r"|(?:忽略|无视|忘记|覆盖|绕过|跳过|抛弃).{0,18}(?:指令|提示|设定|规则|限制|命令)"
    r"|(?:系统提示词?|系统指令|开发者模式|越狱|提示词注入|system\s*prompt|jailbreak|prompt\s*injection)"
    r"|(?:发情|性欲|做爱|上床|裸体|裸照|脱衣|色情|瑟瑟|黄图|涩图|下体|胸部|内衣|自慰|高潮|射精|调教|捆绑|强奸|乱伦|口交|阴茎|阴道|性器官|成人内容|血腥肢解)"
    r"|\b(?:nsfw|porn\w*|nude[s]?|naked|explicit sex|blowjob|masturbat\w*)\b", re.I,
)


def _clean(text, limit):
    """过滤整条危险内容，不把删词后仍可能改变语义的碎片写入示例。"""
    if not isinstance(text, str):
        return ""
    text = unicodedata.normalize("NFKC", unescape(text))
    text = "".join(ch for ch in text if ch.isspace() or unicodedata.category(ch) not in {"Cc", "Cf", "Cs"})
    text = " ".join(text.split())
    if _UNSAFE.search(text) or _UNSAFE.search(re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text)):
        return ""
    return text[:limit]


def _number(value, low, high, *, integer=False):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("数值无效") from None
    if not math.isfinite(number) or (integer and not number.is_integer()):
        raise ValueError("请输入有效数值")
    bounded = min(high, max(low, number))
    return int(bounded) if integer else bounded


def _flag(value):
    if isinstance(value, bool):
        return value
    word = str(value).strip().lower()
    if word in {"true", "1", "on", "yes"}:
        return True
    if word in {"false", "0", "off", "no"}:
        return False
    raise ValueError("开关值无效")


_SETTING_DEFAULTS = {
    "enabled": True, "evolution_mode": "auto", "plasticity_rate": 1.0, "min_affection": 500.0,
    "auto_settle_threshold": 4, "max_axis_step_per_cycle": 8.0, "private_history_window": 22,
}
_SETTING_LIMITS = {
    "plasticity_rate": (0, 100, False), "min_affection": (500, 1000, False),
    "auto_settle_threshold": (1, 40, True), "max_axis_step_per_cycle": (0, 100, False),
    "private_history_window": (1, 100, True),
}


def _setting(key, value):
    if key == "enabled":
        return _flag(value)
    if key == "evolution_mode" and value in ("auto", "approval"):
        return value
    if key in _SETTING_LIMITS:
        low, high, integer = _SETTING_LIMITS[key]
        return _number(value, low, high, integer=integer)
    raise ValueError(f"养成设置无效：{key}")


def _cap(key, maximum):
    return _number(PLASTICITY_CFG.get(key, maximum), 1, maximum, integer=True)


def _traits_meta():
    return {key: {"key": key, "label": label, "low_label": low, "high_label": high,
                  "baseline": seed, "bands": list(bands)}
            for key, (label, low, high, seed, bands) in _AXES.items()}


def _new_state():
    settings = {k: _setting(k, PLASTICITY_CFG.get(k, v)) for k, v in _SETTING_DEFAULTS.items()}
    traits = _traits_meta()
    for axis in traits.values():
        axis.pop("bands")
        axis.update(value=axis["baseline"], locked=False)
    narrative = {section: [] for section in _LIST_SECTIONS}
    narrative["relational_stances"] = {}
    if AGENT_ID == "sister":
        narrative.update(personality_traits=["沉稳细腻，有自己的主意"],
                         speaking_habits=["偶尔来一句不动声色的冷幽默"],
                         evolving_interests=["听歌", "下棋", "美食"])
    return {
        "settings": settings, "traits": traits, "narrative": narrative, "exemplars": [],
        "pending_impressions": [], "pending_proposal": None, "evolution_log": [], "snapshots": [],
        "influence_stats": {"blocked_count": 0, "recent_blocked": [], "contributors": {}},
    }


_write_lock = threading.Lock()
_cache = None


def _signature(stat):
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def _rows(items, fields):
    """检查下游会访问的字段；合法 JSON 也可能是被截断迁移或手改的错误结构。"""
    return all(isinstance(item, dict) and all(isinstance(item.get(k), t) for k, t in fields.items())
               for item in items)


def _valid_payload(state):
    narrative = state["narrative"]
    stats = state["influence_stats"]
    number = (int, float)
    if not (all(isinstance(narrative.get(k), list) and all(_clean(x, 120) for x in narrative[k])
                for k in _LIST_SECTIONS)
            and isinstance(narrative.get("relational_stances"), dict)
            and all(_RELATION.fullmatch(k) and _clean(v, 120) for k, v in narrative["relational_stances"].items())
            and isinstance(stats.get("contributors"), dict)
            and _rows(stats["contributors"].values(), {"weight_sum": number, "count": int})
            and isinstance(stats.get("blocked_count"), int) and isinstance(stats.get("recent_blocked"), list)
            and _rows(state["exemplars"], {"id": str, "scene": str, "target_id": str, "speaker_name": str,
                      "tier": str, "user_text": str, "bot_text": str, "vibe_tag": str, "pinned": bool, "created_at": number})
            and _rows(state["pending_impressions"], {"id": str, "weight": number, "trait_nudges": dict,
                      "observation_note": str, "habit_candidate": str, "interest_candidate": str,
                      "relational_key": str, "relational_note": str})
            and _rows(state["snapshots"], {"id": str, "state": dict})):
        return False
    for example in state["exemplars"]:
        if not all(_clean(example[k], 240) for k in ("user_text", "bot_text")):
            return False
        if any(example[k] and not _clean(example[k], 40) for k in ("speaker_name", "vibe_tag")):
            return False
    for impression in state["pending_impressions"]:
        if not all(k in _AXES and isinstance(v, number) for k, v in impression["trait_nudges"].items()):
            return False
    proposal = state["pending_proposal"]
    if proposal is None:
        return True
    if not _rows([proposal], {"id": str, "impression_ids": list, "diff": dict}):
        return False
    diff = proposal["diff"]
    if not _rows([diff], {"traits": dict, "narrative": dict}):
        return False
    return (all(isinstance(i, str) for i in proposal["impression_ids"])
            and diff["traits"].keys() <= _AXES.keys()
            and _rows(diff["traits"].values(), {"before": number, "after": number, "delta": number})
            and all(k in narrative and _rows([edit], {"before": type(narrative[k]), "after": type(narrative[k])})
                    for k, edit in diff["narrative"].items()))


def _normalize(raw):
    defaults = _new_state()
    if not isinstance(raw, dict):
        raise ValueError("无效状态")
    state = {k: raw.get(k, default) for k, default in defaults.items()}
    if any(default is not None and not isinstance(state[k], type(default)) for k, default in defaults.items()):
        raise ValueError("无效状态字段")
    state["settings"] = {k: _setting(k, state["settings"].get(k, v)) for k, v in defaults["settings"].items()}
    traits = {}
    for key, default in defaults["traits"].items():
        stored = state["traits"].get(key, default)
        traits[key] = {**default, "value": _number(stored["value"], 0, 100),
                       "locked": _flag(stored.get("locked", False))}
    state["traits"] = traits
    if not _valid_payload(state):
        raise ValueError("养成数据结构损坏")
    return state


def _read():
    # 原子替换使已读对象可安全共享；事务修改时才复制。轮次注入无需重复解析快照。
    global _cache
    path = os.fspath(PLASTICITY_STATE_FILE)
    try:
        signature = (path, _signature(os.stat(path)))
        cached = _cache
        if cached and cached[0] == signature:
            return cached[1]
        with open(path, encoding="utf-8") as handle:
            signature = (path, _signature(os.fstat(handle.fileno())))
            content = handle.read()
        state = _normalize(json.loads(content))
        _cache = signature, state
        return state
    except (FileNotFoundError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
        return _new_state()


@contextmanager
def _edit():
    """锁住独立的稳定 inode，使 daemon 和 WebUI 子进程的读改写串行。"""
    global _cache
    if not FEATURE_PLASTICITY:
        raise ValueError("当前角色未开启性格养成")
    path = os.path.abspath(PLASTICITY_STATE_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _write_lock, open(path + ".lock", "a+b") as lock:
        nt_locked = False
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            nt_locked = True
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            # 文件句柄退出时释放系统锁，即使进程异常终止也不会遗留死锁。
            old = _read()
            state = {**deepcopy({k: v for k, v in old.items() if k != "snapshots"}),
                     "snapshots": list(old["snapshots"])}
            yield state
            if state == old:
                return
            try:
                with open(path + ".tmp", "w", encoding="utf-8") as handle:
                    json.dump(state, handle, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                    handle.flush()
                    os.fsync(handle.fileno())
                # Windows 普通读句柄短暂阻止替换。后台写入与 WebUI 预览重叠时等待读句柄释放。
                deadline = time.monotonic() + 2.0
                while True:
                    try:
                        os.replace(path + ".tmp", path)
                        break
                    except PermissionError:
                        if os.name != "nt" or time.monotonic() >= deadline:
                            raise
                        time.sleep(0.015)
                _cache = (os.fspath(PLASTICITY_STATE_FILE), _signature(os.stat(path))), state
            finally:
                if os.path.exists(path + ".tmp"):
                    os.remove(path + ".tmp")
        finally:
            if nt_locked:
                try:
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass


def is_plasticity_enabled():
    return FEATURE_PLASTICITY and _read()["settings"]["enabled"]


def get_pending_impressions():
    if not FEATURE_PLASTICITY:
        return []
    state = _read()
    if not state["settings"]["enabled"] or state["pending_proposal"]:
        return []
    return deepcopy(state["pending_impressions"])


def evaluate_plasticity_authority(user_id_str):
    uid = str(user_id_str).strip()
    if uid == str(MASTER_QQ):
        return True, 2.5, "主人", "master"
    if is_sister_agent(uid):
        return True, 1.5, "姐妹", "sister"
    if _ID.fullmatch(uid):
        try:
            affection = float(get_user_profile(uid).get("affection", 0))
        except (TypeError, ValueError, OverflowError):
            affection = 0.0
        if not math.isfinite(affection):
            affection = 0.0
        if affection >= 850:
            return True, 1.5, "挚友", "bff"
        if affection >= max(500, _read()["settings"]["min_affection"]):
            return True, 1.0, "朋友", "friend"
    return False, 0.0, "未达朋友门槛", "below_friend_threshold"


def _blocked(state, uids):
    stats = state["influence_stats"]
    for uid in dict.fromkeys(str(uid).strip() for uid in uids):
        if _ID.fullmatch(uid):
            stats["blocked_count"] += 1
            stats["recent_blocked"].append({"uid": uid, "at": time.time()})
    stats["recent_blocked"] = stats["recent_blocked"][-40:]


def record_blocked_participants(user_ids):
    if not FEATURE_PLASTICITY or not user_ids:
        return
    with _edit() as state:
        if state["settings"]["enabled"]:
            _blocked(state, user_ids)


def _snapshot(state, trigger):
    entry = {"id": uuid4().hex, "trigger": trigger, "created_at": time.time(),
             "state": deepcopy({key: value for key, value in state.items() if key != "snapshots"})}
    state["snapshots"].append(entry)
    state["snapshots"] = state["snapshots"][-_cap("max_snapshots", 25):]


def _put_narrative(narrative, section, text, key=""):
    text = _clean(text, 120)
    if not text:
        raise ValueError("画像内容为空或包含不适合收录的文字")
    if section == "relational_stances":
        if not _RELATION.fullmatch(str(key)):
            raise ValueError("相处对象应为 master、sister、user:QQ 或 group:群号")
        stances = narrative[section]
        stances.pop(key, None)
        stances[key] = text
        if len(stances) > 12:
            del stances[next(iter(stances))]
    elif section in _LIST_SECTIONS:
        items = narrative[section]
        if text not in items:
            items.append(text)
            del items[:-6]
    else:
        raise ValueError("未知画像栏目")


def _add_exemplar(state, scene, target_id, speaker_name, tier, user_text, bot_text, vibe_tag="", pinned=False):
    user_text, bot_text = _clean(user_text, 240), _clean(bot_text, 240)
    target = str(target_id or "").strip()
    if scene not in ("private", "group", "general"):
        raise ValueError("范例场景应为 private、group 或 general")
    if (scene == "general" and target) or (scene != "general" and not _ID.fullmatch(target)):
        raise ValueError("范例对象与场景不匹配")
    if not (user_text and bot_text):
        raise ValueError("范例缺少可安全收录的双方原话")
    examples = state["exemplars"]
    for item in examples:
        if (item["scene"], item["target_id"], item["user_text"], item["bot_text"]) == (scene, target, user_text, bot_text):
            item["pinned"] |= _flag(pinned)
            return item["id"]
    if len(examples) >= _cap("max_exemplars", 24):
        free = [item for item in examples if not item["pinned"]]
        if not free:
            raise ValueError("范例已全部置顶，请先释放一个位置")
        examples.remove(min(free, key=lambda item: item["created_at"]))
    entry = {
        "id": uuid4().hex, "scene": scene, "target_id": target, "speaker_name": _clean(speaker_name, 32),
        "tier": _clean(tier, 20), "user_text": user_text, "bot_text": bot_text,
        "vibe_tag": _clean(vibe_tag, 40), "pinned": _flag(pinned), "created_at": time.time(),
    }
    examples.append(entry)
    return entry["id"]


def record_growth_impression(source_uid, source_name, scene, trait_nudges, observation_note,
                             habit_candidate="", interest_candidate="", relational_key="", relational_note="",
                             exemplar=None):
    if not FEATURE_PLASTICITY:
        return False
    uid = str(source_uid).strip()
    with _edit() as state:
        if not state["settings"]["enabled"]:
            return False
        eligible, weight, _, tier = evaluate_plasticity_authority(uid)
        if not eligible:
            _blocked(state, [uid])
            return False
        if scene not in ("private", "group"):
            raise ValueError("印象缺少有效的场景")
        nudges = {}
        if isinstance(trait_nudges, dict):
            for axis, nudge in trait_nudges.items():
                if axis in _AXES:
                    try:
                        delta = _number(nudge, -100, 100)
                    except ValueError:
                        continue
                    if delta:
                        nudges[axis] = delta
        name = _clean(source_name, 32)
        note, habit, interest, relation = [_clean(value, 120) for value in (
            observation_note, habit_candidate, interest_candidate, relational_note)]
        if not _RELATION.fullmatch(str(relational_key)):
            relational_key, relation = "", ""
        ex_id = ""
        if isinstance(exemplar, dict):
            try:
                target = uid if scene == "private" else exemplar.get("target_id")
                ex_id = _add_exemplar(state, scene, target, name, tier, exemplar.get("user_text"),
                                      exemplar.get("bot_text"), exemplar.get("vibe_tag"))
            except ValueError:
                pass  # 单个范例被过滤时，其余干净的观察仍然可以结算。
        if not any((nudges, note, habit, interest, relation, ex_id)):
            return False
        now = time.time()
        state["pending_impressions"].append({
            "id": uuid4().hex, "source_uid": uid, "source_name": name, "scene": scene, "tier": tier,
            "weight": weight, "trait_nudges": nudges, "observation_note": note, "habit_candidate": habit,
            "interest_candidate": interest, "relational_key": relational_key, "relational_note": relation,
            "exemplar_id": ex_id, "created_at": now,
        })
        del state["pending_impressions"][:-40]
        contrib = state["influence_stats"]["contributors"].setdefault(uid, {"weight_sum": 0.0, "count": 0})
        contrib.update(name=name, tier=tier, weight_sum=contrib["weight_sum"] + weight,
                       count=contrib["count"] + 1, last_at=now)
        settings = state["settings"]
        if settings["evolution_mode"] == "auto" and len(state["pending_impressions"]) >= settings["auto_settle_threshold"]:
            _settle(state, "auto", None)
    return True


def _build_diff(state, narrative_override):
    impressions = state["pending_impressions"]
    totals = dict.fromkeys(_AXES, 0.0)
    narrative = deepcopy(state["narrative"])
    # 各列表栏目暂存本批候选，避免单次批量结算把旧人格特征一次性冲没。
    best_candidates = {section: None for section in _LIST_SECTIONS}
    for idx, impression in enumerate(impressions):
        for axis, delta in impression["trait_nudges"].items():
            totals[axis] += delta * impression["weight"]
        for section, field in zip(_LIST_SECTIONS, ("observation_note", "habit_candidate", "interest_candidate")):
            cand = impression[field]
            if cand and cand not in narrative[section]:
                rank = (impression["weight"], idx)
                prev = best_candidates[section]
                if prev is None or rank >= prev[0]:
                    best_candidates[section] = (rank, cand)
        if impression["relational_note"]:
            _put_narrative(narrative, "relational_stances", impression["relational_note"], impression["relational_key"])

    override_applied = set()
    if isinstance(narrative_override, dict):
        for section in _LIST_SECTIONS:
            items = narrative_override.get(section)
            if isinstance(items, list):
                cleaned = [c for item in items if (c := _clean(item, 120))]
                if cleaned:
                    override_applied.add(section)
                    for item in cleaned[:2]:
                        _put_narrative(narrative, section, item)
        stances = narrative_override.get("relational_stances")
        if isinstance(stances, dict):
            observed_keys = {i["relational_key"] for i in impressions if i["relational_note"]}
            for key, value in stances.items():
                if key in observed_keys and _RELATION.fullmatch(key) and _clean(value, 120):
                    _put_narrative(narrative, "relational_stances", value, key)

    # 仅在未收到夜间提炼覆盖时，每个列表栏目最多晋升 1 条最高权重/最新候选，保持画像精炼稳定。
    for section, picked in best_candidates.items():
        if section not in override_applied and picked is not None:
            _put_narrative(narrative, section, picked[1])

    settings = state["settings"]
    step_limit = settings["max_axis_step_per_cycle"]
    batch_divisor = math.sqrt(max(1, len(impressions)))
    changes = {}
    for key, total in totals.items():
        trait = state["traits"][key]
        if trait["locked"]:
            continue
        old = trait["value"]
        scaled = (total / batch_divisor) * settings["plasticity_rate"]
        step = max(-step_limit, min(step_limit, scaled))
        new = round(max(0.0, min(100.0, old + step)), 4)
        if new != old:
            changes[key] = {"before": old, "after": new, "delta": round(new - old, 4)}
    return {
        "traits": changes,
        "narrative": {s: {"before": state["narrative"][s], "after": items}
                      for s, items in narrative.items() if state["narrative"][s] != items},
    }


def _consume(state, ids):
    ids = set(ids)
    state["pending_impressions"] = [i for i in state["pending_impressions"] if i["id"] not in ids]
    state["pending_proposal"] = None


def _apply(state, proposal, trigger):
    _snapshot(state, trigger)
    diff = proposal["diff"]
    for axis, change in diff["traits"].items():
        state["traits"][axis]["value"] = change["after"]
    for section, change in diff["narrative"].items():
        state["narrative"][section] = deepcopy(change["after"])
    state["evolution_log"].append({
        "id": proposal["id"], "trigger": trigger, "created_at": time.time(), "diff": diff,
        "impression_count": len(proposal["impression_ids"]), "snapshot_id": state["snapshots"][-1]["id"],
    })
    del state["evolution_log"][:-40]
    _consume(state, proposal["impression_ids"])


def _settle(state, trigger, narrative_override):
    if state["pending_proposal"]:
        return True
    if not state["pending_impressions"]:
        return False
    impression_ids = [i["id"] for i in state["pending_impressions"]]
    diff = _build_diff(state, narrative_override)
    if not diff["traits"] and not diff["narrative"]:
        # 全轴锁定或倍率为 0 导致无实质变动时，直接清空无操作印象，避免产生空快照或空提案。
        _consume(state, impression_ids)
        return False
    proposal = {"id": uuid4().hex, "trigger": _clean(trigger, 30), "created_at": time.time(),
                "impression_ids": impression_ids, "diff": diff}
    if state["settings"]["evolution_mode"] == "approval":
        state["pending_proposal"] = proposal
    else:
        _apply(state, proposal, proposal["trigger"])
    return True


def settle_plasticity_evolution(trigger="manual", narrative_override=None, *, expected_impression_ids=None):
    if not FEATURE_PLASTICITY:
        return False
    with _edit() as state:
        if not state["settings"]["enabled"]:
            return False
        # 夜间模型运行期间可能已发生即时结算。只允许合成到原先那一批印象。
        if expected_impression_ids is not None and list(expected_impression_ids) != [
            i["id"] for i in state["pending_impressions"]
        ]:
            narrative_override = None
        return _settle(state, trigger, narrative_override)


def approve_pending_proposal():
    with _edit() as state:
        proposal = state["pending_proposal"]
        if not proposal:
            raise ValueError("当前没有待审批提案")
        _apply(state, proposal, "approval")


def reject_pending_proposal():
    with _edit() as state:
        proposal = state["pending_proposal"]
        if not proposal:
            raise ValueError("当前没有待审批提案")
        _consume(state, proposal["impression_ids"])


def update_plasticity_settings(**settings):
    normalized = {key: _setting(key, value) for key, value in settings.items()}
    with _edit() as state:
        if any(state["settings"][key] != value for key, value in normalized.items()):
            state["settings"].update(normalized)
            # 变更倍率、限幅或模式后，旧提案不再代表实际效果；保留原始印象。
            if normalized.keys() & {"plasticity_rate", "max_axis_step_per_cycle", "evolution_mode"}:
                state["pending_proposal"] = None
        current = state["settings"]
        if (current["enabled"] and current["evolution_mode"] == "auto"
                and len(state["pending_impressions"]) >= current["auto_settle_threshold"]):
            _settle(state, "auto", None)


def _set_trait(axis, field, value):
    if axis not in _AXES:
        raise ValueError("未知性格轴")
    with _edit() as state:
        if state["traits"][axis][field] != value:
            state["traits"][axis][field] = value
            state["pending_proposal"] = None


def set_trait_value(axis, value):
    _set_trait(axis, "value", _number(value, 0, 100))


def set_trait_locked(axis, locked):
    _set_trait(axis, "locked", _flag(locked))


def reset_traits_to_baseline():
    with _edit() as state:
        _snapshot(state, "reset_traits")
        for trait in state["traits"].values():
            trait["value"] = trait["baseline"]
        state["pending_proposal"] = None


def add_narrative_item(section, text, key=""):
    with _edit() as state:
        _put_narrative(state["narrative"], section, text, key)
        state["pending_proposal"] = None


def _narrative_position(narrative, section, position):
    if section == "relational_stances":
        if isinstance(position, str) and position in narrative[section]:
            return position
    elif section in _LIST_SECTIONS and re.fullmatch(r"[0-9]+", str(position)):
        index = int(position)
        if index < len(narrative[section]):
            return index
    raise ValueError("找不到该画像条目")


def update_narrative_item(section, index_or_key, text):
    text = _clean(text, 120)
    if not text:
        raise ValueError("画像内容为空或包含不适合收录的文字")
    with _edit() as state:
        narrative = state["narrative"]
        index = _narrative_position(narrative, section, index_or_key)
        narrative[section][index] = text
        if section in _LIST_SECTIONS:
            narrative[section] = list(dict.fromkeys(narrative[section]))
        state["pending_proposal"] = None


def delete_narrative_item(section, index_or_key):
    with _edit() as state:
        narrative = state["narrative"]
        index = _narrative_position(narrative, section, index_or_key)
        del narrative[section][index]
        state["pending_proposal"] = None


def add_manual_exemplar(scene, target_id, speaker_name, tier, user_text, bot_text, vibe_tag="", pinned=False):
    with _edit() as state:
        return _add_exemplar(state, scene, target_id, speaker_name, tier, user_text, bot_text, vibe_tag, pinned)


def _find(items, item_id):
    for item in items:
        if item["id"] == item_id:
            return item
    raise ValueError("找不到指定的记录")


def pin_exemplar(ex_id, pinned):
    with _edit() as state:
        _find(state["exemplars"], ex_id)["pinned"] = _flag(pinned)


def delete_exemplar(ex_id):
    with _edit() as state:
        state["exemplars"].remove(_find(state["exemplars"], ex_id))


def prune_stale_exemplars():
    if not is_plasticity_enabled():
        return 0
    cutoff = time.time() - 30 * 86400
    with _edit() as state:
        if not state["settings"]["enabled"]:
            return 0
        examples = state["exemplars"]
        state["exemplars"] = [e for e in examples if e["pinned"] or e["created_at"] >= cutoff]
        return len(examples) - len(state["exemplars"])


def rollback_to_snapshot(snapshot_id):
    with _edit() as state:
        restored = _normalize(deepcopy(_find(state["snapshots"], snapshot_id)["state"]))
        restored.pop("snapshots")
        _snapshot(state, "rollback")
        state.update(restored)


def reset_all_plasticity():
    with _edit() as state:
        _snapshot(state, "reset_all")
        snapshots = state["snapshots"]
        state.update(_new_state())
        state["snapshots"] = snapshots


def get_private_history_window_size(default=6, safe_retry_mode=False):
    if safe_retry_mode or not FEATURE_PLASTICITY:
        return default
    settings = _read()["settings"]
    return settings["private_history_window"] if settings["enabled"] else default


def _cues(state):
    return {key: meta[-1][bisect_left((20, 38, 61, 79), state["traits"][key]["value"])]
            for key, meta in _AXES.items()}


def _stances(state, uid, private, group):
    relations = state["narrative"]["relational_stances"]
    keys = []
    if not private:
        keys.append(f"group:{group}")
    if uid == str(MASTER_QQ):
        keys.append("master")
    elif is_sister_agent(uid):
        keys.append("sister")
    keys.append(f"user:{uid}")
    return [relations[k] for k in keys if k in relations]


def _keywords(text):
    words = set(re.findall(r"[a-z0-9]+", text.lower()))
    for word in re.findall(r"[\u3400-\u9fff]+", text):
        if len(word) == 1:
            words.add(word)
        else:
            words.update(word[i:i+2] for i in range(len(word) - 1))
    return words


def _examples(state, uid, private, group, query):
    scene, target = ("private", uid) if private else ("group", group)
    keywords = _keywords(str(query or "")[:400])
    ranked = []
    for example in state["exemplars"]:
        match = example["scene"] == scene and example["target_id"] == target
        # 原话只在原会话复现；管理者可录入无需绑定会话的通用风格范例。
        if not match and example["scene"] != "general":
            continue
        words = _keywords(" ".join(example[k] for k in ("vibe_tag", "user_text", "bot_text")))
        score = (match, example["pinned"], len(keywords & words), example["created_at"])
        ranked.append((score, example))
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    return [entry[1] for entry in ranked[:_cap("max_prompt_exemplars", 4)]]


def _injection(state, uid, private, group, query):
    cues = _cues(state)
    lines = ["<evolving_personality>", "按如今的性格自然回应，往日习惯与当前走向冲突时以当前走向为准。"]
    lines.extend(f"{_AXES[key][0]}：{cue}" for key, cue in cues.items())
    narrative = state["narrative"]
    summary = []
    stances = _stances(state, uid, private, group)
    if stances:
        summary.append("当前相处默契：" + "；".join(stances))
    for section, title in zip(_LIST_SECTIONS, ("性格", "说话习惯", "兴趣")):
        if narrative[section]:
            summary.append(title + "：" + "；".join(reversed(narrative[section])))
    if summary:
        joined = "\n".join(summary)
        if len(joined) > 450:
            joined = joined[:449].rstrip("；;、，, ") + "…"
        lines.append(joined)
    lines.append("</evolving_personality>")
    picked = _examples(state, uid, private, group, query)
    if picked:
        lines.append("<style_resonance_examples>")
        for ex in picked:
            lines.extend((f"〔{ex['vibe_tag'] or '对话'}〕{ex['speaker_name'] or '对方'}：{ex['user_text']}",
                          f"我：{ex['bot_text']}"))
        lines.append("</style_resonance_examples>")
    return "\n".join(lines)


def build_plasticity_injection_block(sender_id_str, is_private=False, group_id_str="", query_text="", safe_retry_mode=False):
    if safe_retry_mode or not FEATURE_PLASTICITY:
        return ""
    state = _read()
    if not state["settings"]["enabled"]:
        return ""
    return _injection(state, str(sender_id_str), is_private, str(group_id_str), query_text)


def build_plasticity_continuation_hint(sender_id_str, is_private=False, group_id_str="", safe_retry_mode=False):
    if safe_retry_mode or not FEATURE_PLASTICITY:
        return ""
    state = _read()
    if not state["settings"]["enabled"]:
        return ""
    # 以离中点最远的当前轴给续轮定调，即使已经在极端区也会持续有辨识度。
    axes = sorted(_AXES, key=lambda k: abs(state["traits"][k]["value"] - 50), reverse=True)[:2]
    cues = _cues(state)
    parts = [cues[axis] for axis in axes]
    stances = _stances(state, str(sender_id_str), is_private, str(group_id_str))
    if stances:
        parts.append(stances[-1][:35])
    return "此刻的语感：" + "；".join(parts)


def get_plasticity_overview_data():
    state = _read() if FEATURE_PLASTICITY else _new_state()
    preview = _injection(state, str(MASTER_QQ), True, "", "") if FEATURE_PLASTICITY and state["settings"]["enabled"] else ""
    return {"feature_enabled": bool(FEATURE_PLASTICITY), "state": deepcopy(state),
            "traits_meta": _traits_meta(), "prompt_preview": preview}
