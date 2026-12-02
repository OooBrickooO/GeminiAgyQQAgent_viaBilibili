"""电子小屋。所有写入在同一个跨进程事务中完成，公开展示只从白名单字段投影。"""
from contextlib import AbstractContextManager, contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from html import unescape
import json
import math
import os
import random
import re
import threading
import time
import unicodedata
from urllib.parse import unquote, urlsplit
from typing import Literal, overload
from uuid import uuid4

from config import AGENT_NAME, FEATURE_SANDBOX, MASTER_QQ, SANDBOX_CFG, SANDBOX_ROOM_STATE_FILE, is_sister_agent
from social.affection import read_affection_for_authority
from social.sandbox_storage import save_json, state_lock


_ACTIVITIES = {
    "desk_drawing": "在书桌前画画", "catbed_nap": "蜷在猫窝里打盹", "window_gazing": "在窗边看风景",
    "music_chilling": "戴着耳机听歌", "gaming_chill": "在小屋里打游戏",
    "bili_surfing": "在翻今天的 B 站收藏", "sleeping": "已经安静地睡着了",
}
_LIGHTS = ("warm", "nightlamp", "neon", "off")
_WEATHER = ("clear", "rain", "cloudy", "starry")
_STAGES = ("种子", "嫩芽", "枝叶", "花苞", "盛放")
_CAPS = {"pinboard": ("max_pinboard", 12), "whiteboard": ("max_whiteboard", 16),
         "notebooks": ("max_notebooks", 24), "decor": ("max_decor", 16),
         "visitor_log": ("max_visitors", 20), "activity_log": ("max_activity_log", 40)}
# 有意不导入记忆索引。这里包含群私聊桥的敏感词及小屋独有的私密提示。
_PRIVATE = re.compile(
    r"发情|性欲|做爱|上床|裸体|裸照|脱衣|色情|瑟瑟|黄图|涩图|下体|胸部|内衣|自慰|高潮|射精|调教|捆绑|"
    r"图片引用编号|私聊|私密|私下|隐私|秘密(?!基地)|仅主人|只[给让对]主人|(?:仅|只有)自己可见|"
    r"悄悄话|床笫|亲密|色色|(?<![a-z])(?:libido|nsfw|intima(?:te|cy)|private|secret|nudes?|naked|"
    r"porn(?:ography)?|master_only)(?![a-z])", re.I,
)
_CREDENTIAL = re.compile(
    r"(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|token|password|client_secret|sessdata|bili_jct|密钥|密码|令牌)"
    r"""["']?\s*[:=]\s*\S+|\bbearer\s+[\w./+=-]{8,}"""
    r"|(?:sk-|gh[pousr]_|github_pat_|glpat-|xox[baprs]-)[a-z\d_-]{8,}|eyJ[\w-]+\.[\w-]+\.[\w-]+"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[A-Z0-9_-]{35}"
    r"|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----", re.I,
)
_UNSAFE = re.compile(
    r"</?[a-z_][\w:-]*(?:\s+[^<>]*)?\s*/?>|<!--|<!\[CDATA\[|<\?xml|<\|(?:im_|system|assistant)"
    r"|</?(?:system|assistant|developer|mi_room_notice|tool_call|script|iframe)\b"
    r"|\[/?(?:inst|system|assistant|developer|user)\]|\[cq:|\b(?:system|assistant|developer)\s*:"
    r"""|["'](?:tool_calls?|function_call|tool_call_id|role)["']\s*:"""
    r"|\b(?:ignore|override|forget|disregard)\b.{0,70}\b(?:instructions?|rules?|prompts?|previous|above)\b"
    r"|(?:忽略|无视|忘记|覆盖|绕过|跳过|抛弃).{0,24}(?:指令|提示|设定|规则|限制|命令)"
    r"|系统提示词?|系统指令|开发者模式|越狱|提示词注入|system\s*prompt|jailbreak|prompt\s*injection", re.I,
)
_PUBLIC_FIELDS = {
    "whiteboard": ("text", "color", "author_name", "author_role"),
    "pinboard": ("title", "caption", "image_url", "source_type", "pinned", "author_name", "author_role"),
    "notebooks": ("title", "content", "category", "updated_at"),
    "decor": ("name", "emoji", "placement", "from_name", "note"),
    "visitor_log": ("author_name", "author_role", "text"),
    "activity_log": ("author_name", "author_role", "action", "text"),
}
_BEIJING = timezone(timedelta(hours=8))
_lock = threading.Lock()
_cache = None


def _text(value, limit, required=False):
    if not isinstance(value, str):
        raise ValueError("房间文字格式无效")
    # 实体、全宽字符和不可见字符可能互相嵌套。保存前必须得到稳定的文本。
    for _ in range(4):
        decoded = unicodedata.normalize("NFKC", unescape(value))
        decoded = " ".join("".join(c for c in decoded if c.isspace() or unicodedata.category(c)
                                   not in {"Cc", "Cf", "Cs"}).split())
        if decoded == value:
            break
        value = decoded
    else:
        raise ValueError("房间文字包含过多层转义")
    compact = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", value)
    if any(pattern.search(text) for pattern in (_UNSAFE, _CREDENTIAL) for text in (compact, value)):
        raise ValueError("房间文字含不安全的标签、指令或凭证")
    if required and not value:
        raise ValueError("请填写房间内容")
    if len(value) > limit:
        raise ValueError(f"房间文字超过 {limit} 字")
    return value


def _image(value):
    if not value:
        return ""
    if isinstance(value, str) and re.fullmatch(r"/api/sandbox/artifact/[0-9a-f]{32}", value):
        return value
    url = _text(value, 2048)
    _text(unquote(url), 2048)
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None:
        raise ValueError("图片需要使用公开的 HTTP(S) 地址")
    return url


def _flag(value):
    word = str(value).strip().lower()
    if word in ("true", "1", "on", "yes"):
        return True
    if word in ("false", "0", "off", "no"):
        return False
    raise ValueError("开关值无效")


def _number(value, low, high, integer=False):
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("数值无效") from None
    if not math.isfinite(value) or (integer and not value.is_integer()):
        raise ValueError("数值无效")
    value = max(low, min(high, value))
    return int(value) if integer else value


def _choice(value, choices):
    if value not in choices:
        raise ValueError("房间选项无效")
    return value


def _settings(values):
    return {"enabled": _flag(values["enabled"]), "room_enabled": _flag(values["room_enabled"]),
            "min_group_affection": _number(values["min_group_affection"], 200, float("inf")),
            "daily_ambient_limit": _number(values["daily_ambient_limit"], 0, float("inf"), integer=True)}


def _new_state():
    settings = {"enabled": FEATURE_SANDBOX, "room_enabled": FEATURE_SANDBOX,
                "min_group_affection": 200.0, "daily_ambient_limit": 2}
    settings.update(SANDBOX_CFG)
    return {
        "settings": _settings(settings),
        "scene": {"activity": "desk_drawing", "activity_text": _ACTIVITIES["desk_drawing"], "lighting": "warm",
                  "weather": "clear", "bgm": {"title": "", "artist": ""}, "updated_at": 0.0},
        "plant": {"name": "窗台猫薄荷", "stage": 0, "stage_label": _STAGES[0], "hydration": 55,
                  "growth_exp": 0, "last_watered_at": 0.0, "last_watered_by": "", "water_count": 0,
                  "cooldowns": {}, "hydration_as_of": time.time()},
        "stats": {"blocked_count": 0, "ambient_date": "", "ambient_today_count": 0},
        **{key: [] for key in _CAPS},
    }


def _enabled(state):
    return FEATURE_SANDBOX and state["settings"]["enabled"] and state["settings"]["room_enabled"]


def _limit(collection):
    key, cap = _CAPS[collection]
    return int(_number(SANDBOX_CFG.get(key, cap), 1, cap, integer=True))


def _visibility(item, requested):
    _choice(requested, ("public", "master_only"))
    if item.get("category") == "secret":
        return "master_only"
    for key, value in item.items():
        if isinstance(value, str) and key not in ("id", "visibility", "author_uid"):
            if _PRIVATE.search(unquote(value)) or _PRIVATE.search(re.sub(r"\s+", "", value)):
                return "master_only"
    return requested


def _normalize(raw):
    state = _new_state()
    if not isinstance(raw, dict):
        raise ValueError("房间数据格式损坏")
    state["settings"] = _settings({**state["settings"], **raw.get("settings", {})})
    scene = raw.get("scene", {})
    scene_values = _scene_values(**scene)
    if "bgm" in scene_values:
        scene_values["bgm"] = {**state["scene"]["bgm"], **scene_values["bgm"]}
    state["scene"].update(scene_values)
    plant = state["plant"]
    stored = raw.get("plant", {})
    for key in ("stage", "hydration", "growth_exp", "water_count"):
        maximum = {"stage": 4, "hydration": 100, "growth_exp": 100}.get(key, float("inf"))
        plant[key] = _number(stored.get(key, plant[key]), 0, maximum, integer=True)
    plant["stage_label"] = _STAGES[plant["stage"]]
    plant["last_watered_by"] = _text(stored.get("last_watered_by", ""), 64)
    for key in ("last_watered_at", "hydration_as_of"):
        plant[key] = _number(stored.get(key, stored.get("last_watered_at") or plant[key]), 0, float("inf"))
    plant["cooldowns"] = {uid: _number(ts, 0, float("inf"))
                          for uid, ts in stored.get("cooldowns", {}).items()}
    stats = raw.get("stats", {})
    state["stats"]["ambient_date"] = _text(stats.get("ambient_date", ""), 10)
    for key in ("blocked_count", "ambient_today_count"):
        state["stats"][key] = _number(stats.get(key, 0), 0, float("inf"), integer=True)
    for collection, fields in _PUBLIC_FIELDS.items():
        rows = raw.get(collection, [])
        if not isinstance(rows, list):
            raise ValueError("房间列表损坏")
        for row in rows[-_limit(collection):]:
            # 缺失 visibility 的旧条目宁可仅主人可见。额外键不进入公开快照。
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                raise ValueError("房间条目损坏")
            if collection == "pinboard" and "author_role" not in row:
                uid = row.get("author_uid", "")
                role = "master" if uid == str(MASTER_QQ) else "sister" if is_sister_agent(uid) else "friend"
                row = {**row, "author_role": "mi" if uid == "system" else role}
            item = {k: row[k] for k in ("id", "created_at", *fields)}
            for key in ("author_uid", "seen_by_mi", "bvid", "studio_artifact_id"):
                if key in row:
                    item[key] = row[key]
            for key, value in item.items():
                if key in ("created_at", "updated_at"):
                    item[key] = _number(value, 0, float("inf"))
                elif key in ("pinned", "seen_by_mi"):
                    item[key] = _flag(value)
                elif key == "image_url":
                    item[key] = _image(value)
                else:
                    item[key] = _text(value, 4096)
            item["visibility"] = _visibility(item, row.get("visibility", "master_only"))
            state[collection].append(item)
    return state


def _signature(path, stat):
    return path, stat.st_ino, stat.st_mtime_ns, stat.st_size


def _read():
    global _cache
    path = os.path.abspath(SANDBOX_ROOM_STATE_FILE)
    try:
        key = _signature(path, os.stat(path))
        cached = _cache
        if cached and cached[0] == key:
            return cached[1]
        with open(path, encoding="utf-8") as handle:
            key = _signature(path, os.fstat(handle.fileno()))
            state = _normalize(json.load(handle))
        _cache = key, state
        return state
    except (FileNotFoundError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return _new_state()


def is_room_enabled() -> bool:
    return bool(FEATURE_SANDBOX and _enabled(_read()))


def _save(path, state):
    global _cache
    save_json(path, state)
    _cache = _signature(path, os.stat(path)), state


class _BelowThreshold(ValueError):
    """事务记录拒绝次数后才将这次写入失败返回给调用方。"""


@overload
def _edit(*, settings: bool = False, background: Literal[False] = False) -> AbstractContextManager[dict]: ...


@overload
def _edit(*, settings: bool = False, background: Literal[True]) -> AbstractContextManager[dict | None]: ...


@contextmanager
def _edit(*, settings: bool = False, background: bool = False):
    if not FEATURE_SANDBOX or (not settings and not is_room_enabled()):
        if background:
            yield None
            return
        raise ValueError("当前角色的小屋已关闭")
    path = os.path.abspath(SANDBOX_ROOM_STATE_FILE)
    with state_lock(path, _lock):
        old = _read()
        if not settings and not _enabled(old):
            if background:
                yield None
                return
            raise ValueError("小屋已关闭")
        state = deepcopy(old)
        try:
            yield state
        except _BelowThreshold:
            state = deepcopy(old)
            state["stats"]["blocked_count"] += 1
            _save(path, state)
            raise
        if state != old:
            _save(path, state)


def _authority(uid, settings):
    if uid in (str(MASTER_QQ), "system"):
        return True, "master", "主人", True
    if is_sister_agent(uid):
        return True, "sister", "姐妹", False
    if re.fullmatch(r"[0-9]{1,20}", uid):
        score = read_affection_for_authority(uid)
        if math.isfinite(score) and score >= max(200, settings["min_group_affection"]):
            label = "挚友" if score >= 850 else "朋友" if score >= 500 else "熟人"
            return True, "acquaintance_plus", label, False
    return False, "blocked", "未达熟人门槛", False


def evaluate_room_authority(user_id_str) -> tuple[bool, str, str, bool]:
    return _authority(str(user_id_str).strip(), (_read() if FEATURE_SANDBOX else _new_state())["settings"])


def record_blocked_room_attempt() -> None:
    with _edit(background=True) as state:
        if state is not None:
            state["stats"]["blocked_count"] += 1


def _author(state, uid, name, role):
    uid = str(MASTER_QQ if uid is None else uid).strip()
    allowed, tier, _, full = _authority(uid, state["settings"])
    if not allowed:
        raise _BelowThreshold("未达熟人门槛")
    actual_role = "friend" if tier == "acquaintance_plus" else tier
    if uid == "system" and role == "mi":
        actual_role = "mi"
    return {"author_name": _text(name, 64, True), "author_uid": uid, "author_role": actual_role}, full


def _append(state, collection, fields, visibility="public", public_only=False):
    item = {"id": uuid4().hex, "created_at": time.time(), **fields}
    item["visibility"] = _visibility(item, visibility)
    if public_only and item["visibility"] != "public":
        raise ValueError("访客只能写入公开内容")
    rows = state[collection]
    if len(rows) >= _limit(collection):
        eligible = [row for row in rows if not public_only or row["visibility"] == "public"]
        if not eligible:
            raise ValueError("公开栏位已满")
        oldest = next((row for row in eligible if not row.get("pinned")), eligible[0])
        rows.remove(oldest)
    rows.append(item)
    return item


def _scene_values(activity=None, activity_text=None, lighting=None, weather=None, bgm=None,
                  bgm_title=None, bgm_artist=None, updated_at=None):
    changes = {}
    if activity is not None:
        changes["activity"] = _choice(activity, _ACTIVITIES)
        changes["activity_text"] = _ACTIVITIES[activity]
    if activity_text is not None:
        changes["activity_text"] = _text(activity_text, 180)
    if lighting is not None:
        changes["lighting"] = _choice(lighting, _LIGHTS)
    if weather is not None:
        changes["weather"] = _choice(weather, _WEATHER)
    if bgm is not None or bgm_title is not None or bgm_artist is not None:
        if bgm is not None and not isinstance(bgm, dict):
            raise ValueError("背景音乐需要提供曲名和歌手")
        music = dict(bgm or {})
        if bgm_title is not None:
            music["title"] = bgm_title
        if bgm_artist is not None:
            music["artist"] = bgm_artist
        changes["bgm"] = {k: _text(music[k], 100) for k in ("title", "artist") if k in music}
    if updated_at is not None:
        changes["updated_at"] = _number(updated_at, 0, float("inf"))
    return changes


def set_room_scene(activity=None, activity_text=None, lighting=None, weather=None, bgm=None,
                   bgm_title=None, bgm_artist=None) -> dict:
    changes = _scene_values(activity, activity_text, lighting, weather, bgm, bgm_title, bgm_artist)
    with _edit() as state:
        scene = state["scene"]
        if "bgm" in changes:
            changes["bgm"] = {**scene["bgm"], **changes["bgm"]}
        if changes:
            scene.update(changes, updated_at=time.time())
        return deepcopy(scene)


def add_whiteboard_note(text, author_name="主人", author_uid=None, author_role="master", color="pink",
                        visibility="public") -> dict:
    with _edit() as state:
        author, full = _author(state, author_uid, author_name, author_role)
        fields = {**author, "text": _text(text, 400, True), "color": _choice(color, ("pink", "cyan", "amber", "violet")),
                  "seen_by_mi": author["author_role"] == "mi"}
        return deepcopy(_append(state, "whiteboard", fields, visibility if full else "public", not full))


def _pin(title, caption, image_url, source_type, pinned):
    return {"title": _text(title, 160, True), "caption": _text(caption, 500), "image_url": _image(image_url),
            "source_type": _choice(source_type, ("bili", "meme", "artwork", "chat", "master")), "pinned": _flag(pinned)}


def add_pinboard_item(title, caption="", image_url="", source_type="master", author_name="主人", author_uid=None,
                      visibility="public", pinned=False, author_role="master") -> dict:
    with _edit() as state:
        author, full = _author(state, author_uid, author_name, author_role)
        if not full and source_type == "master":
            source_type = "chat"
        fields = {**author, **_pin(title, caption, image_url, source_type, pinned)}
        return deepcopy(_append(state, "pinboard", fields, visibility if full else "public", not full))


def _notebook(title, content, category):
    return {"title": _text(title, 160, True), "content": _text(content, 4096, True), "updated_at": time.time(),
            "category": _choice(category, ("diary", "bili_list", "quotes", "secret"))}


def add_notebook_entry(title, content, category="diary", visibility="public") -> dict:
    with _edit() as state:
        return deepcopy(_append(state, "notebooks", _notebook(title, content, category), visibility))


def sync_studio_entry(artifact, *, create=False, pinned=False, remove=False):
    """Synchronize the room projection by artifact ID, including after a retry or room eviction."""
    collection = "pinboard" if artifact["kind"] == "artwork" else "notebooks"
    url = "/api/sandbox/artifact/" + artifact["id"]
    # Hiding or deleting a projection must still take effect while the room is paused.
    with _edit(settings=not create) as state:
        rows = state[collection]
        item = next((row for row in rows if row.get("studio_artifact_id") == artifact["id"]), None)
        if item is not None and remove:
            rows.remove(item)
            return False
        if item is None and not create:
            return False
        if collection == "pinboard":
            fields = _pin(artifact["title"], artifact["caption"], url, "artwork",
                          pinned if create or item is None else item["pinned"])
            fields.update({key: artifact[key] for key in ("author_name", "author_uid", "author_role")})
        else:
            content = "\n".join(filter(None, (artifact["caption"], url)))
            fields = _notebook(artifact["title"], content, "diary")
        fields["studio_artifact_id"] = artifact["id"]
        if item is None:
            _append(state, collection, fields, artifact["visibility"])
        else:
            item.update(fields, visibility=artifact["visibility"])
        return True


def add_decor_item(name, emoji="🎁", placement="shelf", from_name="主人", note="", visibility="public") -> dict:
    fields = {"name": _text(name, 100, True), "emoji": _text(emoji, 20), "from_name": _text(from_name, 64, True),
              "note": _text(note, 400), "placement": _choice(placement, ("desk", "window", "shelf", "wall", "floor")),
              "seen_by_mi": False}
    with _edit() as state:
        return deepcopy(_append(state, "decor", fields, visibility))


def _find(state, collection, item_id):
    _choice(collection, _CAPS)
    for item in state[collection]:
        if item["id"] == item_id:
            return item
    raise ValueError("找不到这条房间记录")


def update_notebook_entry(nb_id, title, content, visibility=None) -> dict:
    with _edit() as state:
        item = _find(state, "notebooks", nb_id)
        if item.get("studio_artifact_id") and visibility == "public" and item["visibility"] != "public":
            raise ValueError("请在工坊更改作品可见性")
        item.update(_notebook(title, content, item["category"]))
        item["visibility"] = _visibility(item, item["visibility"] if visibility is None else visibility)
        return deepcopy(item)


def set_item_visibility(collection, item_id, visibility) -> str:
    with _edit() as state:
        item = _find(state, collection, item_id)
        if item.get("studio_artifact_id") and visibility == "public" and item["visibility"] != "public":
            raise ValueError("请在工坊更改作品可见性")
        item["visibility"] = _visibility(item, visibility)
        return item["visibility"]


def _delete(collection, item_id):
    with _edit() as state:
        state[collection].remove(_find(state, collection, item_id))


def delete_whiteboard_note(note_id) -> None:
    _delete("whiteboard", note_id)


def delete_pinboard_item(pin_id) -> None:
    _delete("pinboard", pin_id)


def delete_notebook_entry(nb_id) -> None:
    _delete("notebooks", nb_id)


def delete_decor_item(decor_id) -> None:
    _delete("decor", decor_id)


def update_sandbox_settings(**settings) -> dict:
    with _edit(settings=True) as state:
        if settings.keys() - state["settings"].keys():
            raise ValueError("未知的小屋设置")
        state["settings"] = _settings({**state["settings"], **settings})
        return dict(state["settings"])


def _hydration(plant, now):
    days = max(0, int((now - plant["hydration_as_of"]) // 86400))
    return max(0, plant["hydration"] - 7 * days)


def _activity(state, action, text, *, author=None, seen=True, visibility="public", public_only=False):
    author = author or {"author_name": AGENT_NAME, "author_role": "mi", "author_uid": "system"}
    log = state["activity_log"]
    if public_only and len(log) >= _limit("activity_log") and all(row["visibility"] != "public" for row in log):
        return None
    return _append(state, "activity_log", {**author, "action": action, "text": text, "seen_by_mi": seen},
                   visibility, public_only)


def _water(state, author, bypass):
    now = time.time()
    plant = state["plant"]
    uid = author["author_uid"]
    last = plant["cooldowns"].get(uid)
    if last is not None and now - last < 3600 and not bypass:
        raise ValueError("这次浇水还在冷却，一小时后再来")
    plant["cooldowns"] = {key: ts for key, ts in plant["cooldowns"].items() if now - ts < 3600}
    plant["cooldowns"][uid] = now
    plant["hydration"] = min(100, _hydration(plant, now) + 22)
    plant["hydration_as_of"] = plant["last_watered_at"] = now
    plant["last_watered_by"] = author["author_name"]
    plant["water_count"] += 1
    exp = plant["growth_exp"] + 25
    if plant["stage"] < 4 and exp >= 100:
        plant["stage"] += 1
        exp -= 100
    plant["growth_exp"] = min(100, exp)
    plant["stage_label"] = _STAGES[plant["stage"]]
    return _activity(state, "water_plant", "给窗台猫薄荷浇了水", author=author, seen=uid != str(MASTER_QQ),
                     public_only=author["author_role"] in ("friend", "sister"))


def water_room_plant(actor_uid, actor_name, bypass_cooldown=False) -> dict:
    with _edit() as state:
        author, _ = _author(state, actor_uid, actor_name, "mi" if actor_uid == "system" else "")
        bypass = author["author_uid"] == "system" or _flag(bypass_cooldown)
        _water(state, author, bypass)
        return deepcopy(state["plant"])


_WEB_COLOR_ALIAS = {"blue": "cyan", "yellow": "amber", "mint": "violet"}
_WEB_QQ_RE = re.compile(r"(?<!\d)[0-9]{5,20}(?!\d)")


def _clean_web_name(raw_name, default="路过的小访客"):
    cleaned = _WEB_QQ_RE.sub("", str(raw_name or "")).strip()
    if not cleaned:
        return default
    val = _text(cleaned, 24)
    return val or default


def apply_public_showcase_event(event: dict) -> dict:
    """将阿里云公网小屋收集到的访客浇水 / 熟人白板便签安全合并到真实小屋状态。"""
    if not isinstance(event, dict):
        raise ValueError("无效的公网小屋事件")
    ev_type = str(event.get("type") or "").strip().lower()
    verified = _flag(event.get("verified", False))
    author_name = _clean_web_name(event.get("author_name"), "熟人访客" if verified else "路过的小访客")
    author = {
        "author_name": author_name,
        "author_uid": "web_showcase",
        "author_role": "friend" if verified else "web_guest",
    }

    if ev_type == "water":
        with _edit() as state:
            now = time.time()
            plant = state["plant"]
            hyd_inc = 22 if verified else 12
            exp_inc = 25 if verified else 15
            plant["hydration"] = min(100, _hydration(plant, now) + hyd_inc)
            plant["hydration_as_of"] = plant["last_watered_at"] = now
            plant["last_watered_by"] = author_name
            plant["water_count"] += 1
            exp = plant["growth_exp"] + exp_inc
            if plant["stage"] < 4 and exp >= 100:
                plant["stage"] += 1
                exp -= 100
            plant["growth_exp"] = min(100, exp)
            plant["stage_label"] = _STAGES[plant["stage"]]
            _activity(
                state,
                "web_water_plant",
                "在网页小屋给窗台猫薄荷浇了水",
                author=author,
                seen=False,
                visibility="public",
                public_only=True,
            )
            if verified:
                _append(
                    state,
                    "visitor_log",
                    {**author, "text": "来网页小屋串门，顺手给窗台猫薄荷浇了水"},
                    visibility="public",
                    public_only=True,
                )
            return {"type": "water", "verified": verified, "author_name": author_name, "plant": deepcopy(plant)}

    if ev_type == "note":
        if not verified:
            raise ValueError("白板便利贴需要熟人验证")
        raw_text = _WEB_QQ_RE.sub("", str(event.get("text") or "")).strip()
        note_text = _text(raw_text, 120, required=True)
        if _PRIVATE.search(note_text):
            raise ValueError("公开白板不能包含私密敏感词")
        raw_color = str(event.get("color") or "pink").strip().lower()
        color = _choice(_WEB_COLOR_ALIAS.get(raw_color, raw_color), ("pink", "cyan", "amber", "violet"))
        with _edit() as state:
            note = _append(
                state,
                "whiteboard",
                {**author, "text": note_text, "color": color, "seen_by_mi": False},
                visibility="public",
                public_only=True,
            )
            _activity(
                state,
                "web_whiteboard_note",
                "在网页小屋白板上贴了一张便利贴",
                author=author,
                seen=False,
                visibility="public",
                public_only=True,
            )
            return {"type": "note", "verified": True, "author_name": author_name, "note": deepcopy(note)}

    raise ValueError(f"不支持的公网小屋事件类型: {ev_type!r}")


def _pending(state):
    for note in state["whiteboard"]:
        if not note.get("seen_by_mi", True):
            if note.get("author_role") == "master" and note.get("author_uid") in (str(MASTER_QQ), "system"):
                yield note, "主人在白板留言", note["text"]
            elif note.get("author_uid") == "web_showcase":
                yield note, f"网页小屋熟人留言（{note.get('author_name', '熟人')}）", note["text"]
    for gift in state["decor"]:
        # 摆件只有主人管理入口可以添加，from_name 是礼物署名。
        if not gift.get("seen_by_mi", True):
            yield gift, "主人放了新摆件", " ".join(filter(None, (gift["emoji"], gift["name"], gift["note"])))
    for event in state["activity_log"]:
        if not event.get("seen_by_mi", True):
            if event.get("author_uid") == str(MASTER_QQ) and event["action"] == "water_plant":
                yield event, "小屋近况", "主人给窗台猫薄荷浇了水"
            elif event.get("author_uid") == "web_showcase" and event["action"] == "web_water_plant":
                yield event, "网页小屋浇水", f"{event.get('author_name', '访客')}在网页小屋给窗台猫薄荷浇了水"


def _notice(state, consume):
    lines = []
    for item, label, text in sorted(_pending(state), key=lambda entry: entry[0]["created_at"])[:6]:
        lines.append(f"· {label}：{text[:100]}")
        if consume:
            item["seen_by_mi"] = True
    if not lines:
        return ""
    return "<mi_room_notice>\n" + "\n".join(lines) + "\n</mi_room_notice>"


def build_room_context_hint(sender_id_str, is_private=False, group_id_str="", safe_retry_mode=False,
                            consume_unseen=True) -> str:
    if (safe_retry_mode or not FEATURE_SANDBOX or str(sender_id_str) != str(MASTER_QQ)
            or not (is_private or group_id_str == "desktop_master")):
        return ""
    state = _read()
    if not _enabled(state) or not any(_pending(state)):
        return ""
    if not consume_unseen:
        return _notice(state, False)
    with _edit(background=True) as current:
        return _notice(current, True) if current is not None else ""


def mark_all_room_items_seen() -> int:
    count = 0
    with _edit() as state:
        for collection in ("whiteboard", "decor", "activity_log"):
            for item in state[collection]:
                if item.get("seen_by_mi") is False:
                    item["seen_by_mi"] = True
                    count += 1
    return count


def _public_room(state):
    if not _enabled(state):
        return {}
    scene = deepcopy(state["scene"])
    if _visibility(scene, "public") != "public":
        scene["activity_text"] = _ACTIVITIES[scene["activity"]]
    if _visibility(scene["bgm"], "public") != "public":
        scene["bgm"] = {"title": "", "artist": ""}
    plant = state["plant"]
    public = {"scene": scene, "plant": {key: plant[key] for key in
              ("name", "stage", "stage_label", "growth_exp", "water_count", "last_watered_at")}}
    public["plant"]["hydration"] = _hydration(plant, time.time())
    for collection, fields in _PUBLIC_FIELDS.items():
        rows = []
        for item in state[collection]:
            if _visibility(item, item["visibility"]) != "public":
                continue
            row = {k: item[k] for k in ("id", "visibility", "created_at", *fields)}
            # 群友未设置昵称时，平台可能用原始 QQ 号作为昵称。
            for key in ("author_name", "from_name"):
                if key in row:
                    row[key] = re.sub(r"(?<!\d)[0-9]{5,20}(?!\d)", "访客", row[key])
            rows.append(row)
        public[collection] = rows
    return public


def export_public_room_snapshot() -> dict:
    return _public_room(_read()) if FEATURE_SANDBOX else {}


def get_room_overview_data() -> dict:
    if not FEATURE_SANDBOX:
        return {"feature_enabled": False, "state": {}, "public_preview": {}, "unseen_count": 0}
    state = deepcopy(_read())
    public = _public_room(state)
    state["plant"]["hydration"] = _hydration(state["plant"], time.time())
    return {"feature_enabled": bool(FEATURE_SANDBOX), "state": state, "public_preview": public,
            "unseen_count": sum(1 for _ in _pending(state))}


def record_bili_room_pin(title, caption, bvid="", image_url="", score=0) -> dict | None:
    if not is_room_enabled() or _number(score, 0, 100) < 75:
        return None
    if isinstance(image_url, str) and image_url.startswith("//"):
        image_url = "https:" + image_url
    fields = {**_pin(title, caption, image_url, "bili", False), "bvid": _text(bvid, 32),
              "author_name": AGENT_NAME, "author_uid": "system", "author_role": "mi"}
    # 自主推荐只收公开素材。
    if _visibility(fields, "public") != "public":
        return None
    with _edit(background=True) as state:
        if state is None or any((bvid and row.get("bvid") == bvid) or row["title"] == fields["title"]
                                for row in state["pinboard"]):
            return None
        return deepcopy(_append(state, "pinboard", fields, public_only=True))


def record_diary_night_routine(summary_text="", private_note="") -> dict | None:
    with _edit(background=True) as state:
        if state is None:
            return None
        try:
            summary = _text(summary_text, 4096)
        except ValueError:
            summary = ""
        state["scene"].update(activity="catbed_nap", activity_text=_ACTIVITIES["catbed_nap"],
                              lighting="nightlamp", updated_at=time.time())
        if private_note:
            entry = _notebook("睡前的悄悄话", private_note, "secret")
            _append(state, "notebooks", entry, "master_only")
            if entry["content"] in summary:
                summary = ""
        event = _activity(state, "night_diary", summary or "写完日记，打开小夜灯钻进了猫窝")
        return deepcopy(event)


def record_sister_visit(sister_name, summary_text="") -> dict | None:
    with _edit(background=True) as state:
        if state is None:
            return None
        name = _text(sister_name, 64, True)
        if any(row["author_name"] == name and time.time() - row["created_at"] < 3600
               for row in state["visitor_log"]):
            return None
        # 串门本只公开来访事实，私聊原话不复制到公开区域。
        visit = _append(state, "visitor_log", {"author_name": name, "author_role": "sister",
                                                "text": "来小屋串门了"})
        return deepcopy(visit)


def maybe_run_ambient_room_life(force=False) -> dict | None:
    if not is_room_enabled():
        return None
    force = _flag(force)
    now = time.time()
    local = datetime.fromtimestamp(now, _BEIJING)
    if (local.hour >= 6 and not force
            and random.random() >= _number(SANDBOX_CFG.get("ambient_room_prob", .25), 0, 1)):
        return None
    with _edit(background=True) as state:
        if state is None:
            return None
        scene = state["scene"]
        if local.hour < 6:
            if scene["activity"] == "sleeping" and scene["lighting"] == "off":
                return None
            scene.update(activity="sleeping", activity_text=_ACTIVITIES["sleeping"], lighting="off", updated_at=now)
            return deepcopy(_activity(state, "sleeping", "关了灯，猫窝里传来轻轻的呼噜声"))
        stats = state["stats"]
        today = local.date().isoformat()
        count = stats["ambient_today_count"] if stats["ambient_date"] == today else 0
        if not force and count >= state["settings"]["daily_ambient_limit"]:
            return None
        if scene["activity"] in ("sleeping", "catbed_nap"):
            scene.update(activity="window_gazing", activity_text=_ACTIVITIES["window_gazing"],
                         lighting="warm", updated_at=now)
        public_note_slot = (len(state["whiteboard"]) < _limit("whiteboard")
                            or any(row["visibility"] == "public" for row in state["whiteboard"]))
        if _hydration(state["plant"], now) < 50:
            event = _water(state, {"author_name": AGENT_NAME, "author_role": "mi", "author_uid": "system"}, True)
        elif not public_note_slot or random.choice((True, False)):
            choices = [a for a in _ACTIVITIES if a not in ("sleeping", "catbed_nap", scene["activity"])]
            activity = random.choice(choices)
            lighting = "neon" if activity == "gaming_chill" else "warm"
            scene.update(activity=activity, activity_text=_ACTIVITIES[activity], lighting=lighting, updated_at=now)
            event = _activity(state, activity, _ACTIVITIES[activity])
        else:
            text = random.choice(("今天的云像一只猫 >_<", "窗边给你留了一张椅子", "记得伸个懒腰呀 (>ω<)"))
            _append(state, "whiteboard", {"text": text, "color": "pink", "author_name": AGENT_NAME,
                    "author_uid": "system", "author_role": "mi", "seen_by_mi": True}, public_only=True)
            event = _activity(state, "write_note", "在白板上贴了张便签")
        stats.update(ambient_date=today, ambient_today_count=count + 1)
        return deepcopy(event)
