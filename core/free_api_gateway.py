"""Google AI Studio 免费接口。聊天数据须带 privacy_ctx；失败时调用方继续走本地逻辑。"""

import asyncio
import base64
from contextlib import closing
from datetime import datetime, time as midnight, timedelta, timezone
import json
import logging
import math
import mimetypes
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import urllib.request
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_ROOT = Path(__file__).resolve().parents[1]
_SECRETS = _ROOT / "gemini_api_secrets.json"
_QUOTA_DB = _ROOT / "data" / "free_api_quota.db"
try:
    _PACIFIC = ZoneInfo("America/Los_Angeles")
except ZoneInfoNotFoundError:  # Windows 安装不带 IANA 时区库时按计划使用 UTC-8
    _PACIFIC = timezone(timedelta(hours=-8))

# 顺序即降级顺序，数字是每把 Key 的太平洋日请求上限。
_POOLS = {
    "primary_quality": (
        ("gemini-4-hydrogen", 20), ("gemini-3.8-flash", 20),
        ("gemini-3.6-flash", 20), ("gemini-3-flash", 20),
    ),
    "fast_extract": (
        ("gemini-3.5-flash-lite", 500), ("gemini-3.1-flash-lite", 500),
        ("gemma-4-31b-it", 14400), ("gemma-4-26b-a4b-it", 14400),
    ),
    "decision": (("gemini-decision-1", 10000),),
    "embedding": (("gemini-embedding-2", 1000),),
    "transcribe": (("gemini-3.5-transcribe", 25),),
    "cloud_sandbox": (("antigravity-preview-09-2026", 100),),
    "search_grounding": (("gemini-2.5-flash-lite", 20),),
}


def _fallback(reason):
    return {"ok": False, "reason": reason, "fallback_required": True}


def _settings(agent_id=None):
    """仅在实际使用时加载。导入模块不会打开凭证、身份文件或账本。"""
    try:
        with _SECRETS.open(encoding="utf-8-sig") as file:
            settings = json.load(file)
        if not isinstance(settings, dict) or settings.get("enabled") is not True:
            return {}
        import config

        def bound(entry):
            agents = entry.get("bind_agents")
            return agents is None or (isinstance(agents, list) and
                                      (not agents or (agent_id or config.AGENT_ID) in agents))

        if not bound(settings):
            return {}
        keys = {}
        entries = settings.get("keys", settings.get("api_keys", []))
        for entry in entries:
            if not isinstance(entry, dict) or not bound(entry) or entry.get("enabled", True) is not True:
                continue
            name = entry.get("name", entry.get("key_name"))
            key = entry.get("api_key", entry.get("key"))
            # 账本和返回值只允许短别名，防止误把凭证当作名称保存。
            if (isinstance(name, str) and re.fullmatch(r"[\w.-]{1,48}", name)
                    and isinstance(key, str) and key.strip() and name != key.strip()
                    and not name.startswith("AIza") and key.strip() not in keys.values()):
                keys.setdefault(name, key.strip())
        return {**settings, "keys": keys} if keys else {}
    except (OSError, ValueError, TypeError, ImportError, AttributeError):
        return {}


def is_feature_enabled(feature_name: str) -> bool:
    features = _settings().get("features", {})
    return isinstance(features, dict) and features.get(feature_name) is True


def is_allowed_group_scene(scene, allowed_groups):
    """群来源和白名单必须属于同一角色；WebUI 也使用这条判定。"""
    kind, _, target = scene.partition("_")
    return (kind == "group" and target.isascii() and target.isdigit() and bool(target.strip("0"))
            and target in {str(group) for group in allowed_groups})


def is_cloud_free_tier_allowed(*, chat_id: str = "", sender_id: str = "",
                               source_scene: str = "", contains_master_private: bool = False) -> bool:
    """所有显式来源均须通过。公开标签不能覆盖另一个来源的私聊或非白名单群。"""
    if contains_master_private is not False:
        return False
    scenes = [str(value).strip() for value in (chat_id, source_scene) if value]
    if not scenes:
        return False
    for scene in scenes:
        if scene.startswith(("private_", "group_")):
            kind, target = scene.split("_", 1)
            if not target.isascii() or not target.isdigit() or not target.strip("0"):
                return False
            try:
                import config

                if kind == "private":
                    master = str(config.MASTER_QQ).strip()
                    if not master or master in (target, str(sender_id).strip()) or not config.is_sister_agent(target):
                        return False
                elif not is_allowed_group_scene(scene, config.get_allowed_groups()):
                    return False
            except (ImportError, OSError, ValueError, TypeError, AttributeError):
                return False
        elif scene.startswith("bili_"):
            # 同一个项目还有 bili_inbox / bili_dm。仅公开内容可以出站。
            kind = scene.removeprefix("bili_").split("_", 1)[0]
            if (kind not in {"public", "video", "videos", "comment", "comments", "note", "notes",
                             "diary", "dynamic", "transcribe", "subtitle", "cover"}
                    and not re.fullmatch(r"BV[0-9A-Za-z]+", kind)):
                return False
            if {"private", "inbox", "dm", "dms"}.intersection(scene.lower().split("_")):
                return False
        elif scene not in {
            "public_qzone", "qzone_public", "public_trend", "trend_public", "public_meme",
            "memes", "local_memes", "memes_img", "sandbox_showcase", "sandbox_html",
        }:
            return False
    return True


def _database():
    _QUOTA_DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(_QUOTA_DB, timeout=5)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS api_usage (
            date_pt TEXT NOT NULL, key_name TEXT NOT NULL, model_id TEXT NOT NULL,
            req_count INTEGER NOT NULL DEFAULT 0, cooldown_until REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (date_pt, key_name, model_id))""")
        return db
    except sqlite3.Error:
        db.close()
        raise


def _reserve(model, limit, names):
    """BEGIN IMMEDIATE 把选 Key 与计数放进同一个跨进程事务。"""
    with closing(_database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        now = datetime.now(_PACIFIC)
        day = now.date().isoformat()
        rows = db.execute("""
            SELECT key_name, SUM(CASE WHEN date_pt = ? THEN req_count ELSE 0 END),
                   MAX(cooldown_until)
            FROM api_usage WHERE model_id = ? AND (date_pt = ? OR cooldown_until > ?)
            GROUP BY key_name""", (day, model, day, now.timestamp()))
        usage = {name: (count, until) for name, count, until in rows}
        eligible = []
        for name in names:
            count, until = usage.get(name, (0, 0))
            if count < limit and until <= now.timestamp():
                eligible.append((count, name))
        if not eligible:
            return None
        _, name = min(eligible)
        db.execute("""INSERT INTO api_usage(date_pt, key_name, model_id, req_count)
            VALUES (?, ?, ?, 1) ON CONFLICT(date_pt, key_name, model_id)
            DO UPDATE SET req_count = req_count + 1""", (day, name, model))
        return day, name


def _cooldown(day, name, model, daily):
    now = datetime.now(_PACIFIC)
    reset = datetime.combine(now.date() + timedelta(days=1), midnight.min, _PACIFIC)
    until = reset.timestamp() if daily else now.timestamp() + 65
    with closing(_database()) as db, db:
        db.execute("""UPDATE api_usage SET cooldown_until = MAX(cooldown_until, ?)
            WHERE date_pt = ? AND key_name = ? AND model_id = ?""", (until, day, name, model))


def get_gateway_quota_snapshot() -> dict:
    day = datetime.now(_PACIFIC).date().isoformat()
    usage = []
    try:
        if _QUOTA_DB.is_file():
            with closing(_database()) as db:
                db.row_factory = sqlite3.Row
                rows = db.execute("""SELECT key_name, model_id,
                    SUM(CASE WHEN date_pt = ? THEN req_count ELSE 0 END) AS req_count,
                    MAX(cooldown_until) AS cooldown_until FROM api_usage
                    WHERE date_pt = ? OR cooldown_until > ? GROUP BY key_name, model_id
                    ORDER BY key_name, model_id""", (day, day, time.time()))
                usage = [dict(row) for row in rows]
        return {"ok": True, "date_pt": day, "usage": usage}
    except (OSError, sqlite3.Error):
        return _fallback("quota_unavailable")


def _client(key, proxy, seconds, *, api_version="v1beta"):
    from google import genai
    from google.genai import types

    if not proxy:
        import config
        agent_env = config.get_agy_env()
        for source in (agent_env, os.environ):
            proxy = next((source[k] for k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY")
                          if source.get(k)), None)
            if proxy:
                break
    if not proxy:
        system_proxies = urllib.request.getproxies()
        # Windows 上仅有 NO_PROXY=* 也会让 getproxies() 跳过注册表。
        if os.name == "nt" and system_proxies and not {"https", "http"}.intersection(system_proxies):
            system_proxies = urllib.request.getproxies_registry()
        proxy = system_proxies.get("https") or system_proxies.get("http")
    args = {"trust_env": False}
    if proxy:
        args["proxy"] = proxy
    options = types.HttpOptions(api_version=api_version, timeout=max(1, int(seconds * 1000)),
                                client_args=args, async_client_args=args,
                                retry_options=types.HttpRetryOptions(attempts=1))
    return genai.Client(api_key=key, vertexai=False, http_options=options)


def _error_code(exc):
    if "RESOURCE_EXHAUSTED" in str(exc).upper():
        return 429
    for code in (getattr(exc, "code", None), getattr(exc, "status_code", None)):
        if str(code).isdigit():
            return int(code)
    return None


async def _dispatch(models, operation, timeout_sec, privacy_ctx=None):
    # SDK 与 SQLite 都在工作线程中运行。调用者取消或超时后禁止开始新一轮请求。
    stop = threading.Event()
    deadline = time.monotonic() + timeout_sec

    def remaining():
        seconds = deadline - time.monotonic()
        if stop.is_set() or seconds <= 0:
            raise TimeoutError
        return seconds

    def run():
        if privacy_ctx is not None:
            try:
                allowed = is_cloud_free_tier_allowed(**privacy_ctx)
            except Exception:
                allowed = False
            if not allowed:
                return _fallback("privacy_blocked_1B")
        if not models:
            return _fallback("unknown_pool")
        settings = _settings()
        if not settings:
            return _fallback("disabled")
        reason = "quota_exhausted"
        candidates = list(models)
        for model, limit in candidates:
            keys = dict(settings["keys"])
            while keys:
                remaining()
                reservation = _reserve(model, limit, keys)
                if reservation is None:
                    break
                day, name = reservation
                key = keys.pop(name)
                try:
                    with _client(key, settings.get("proxy"), remaining()) as client:
                        remaining()
                        try:
                            payload = operation(client, model, settings, remaining)
                        except Exception as exc:
                            if model != "gemini-3-flash" or _error_code(exc) != 404:
                                raise
                            reason = "api_404"
                            remaining()
                            for listed in client.models.list():
                                remaining()
                                alias = (listed.name or "").removeprefix("models/")
                                if re.fullmatch(r"gemini-3-flash-preview(?:-[\w.-]+)?", alias):
                                    candidates.append((alias, limit))
                                    break
                            break
                    return {"ok": True, "model": model, "key_name": name, **payload}
                except Exception as exc:
                    code = _error_code(exc)
                    if code == 429:
                        daily = re.search(r"per[\s_-]*day|daily|requests/day|\brpd\b", str(exc), re.I)
                        _cooldown(day, name, model, bool(daily))
                        reason = "quota_exhausted"
                    elif code in (401, 403):
                        reason = "key_rejected"
                    elif code or isinstance(exc, ValueError):
                        reason = f"api_{code}" if code else "invalid_request_or_response"
                        break
                    else:
                        raise
        return _fallback(reason)

    try:
        return await asyncio.wait_for(asyncio.to_thread(run), timeout=timeout_sec)
    except TimeoutError:
        return _fallback("timeout")
    except Exception:
        # SDK 报错可能包含 URL、原始提示词或鉴权字段，不向调用方透传。
        return _fallback("gateway_unavailable")
    finally:
        stop.set()


def _text_response(text, structured=False):
    if not text or not text.strip():
        raise ValueError("empty response")
    parsed = None
    if structured:
        value = text.strip()
        fence = re.fullmatch(r"\x60{3}(?:json)?\s*(.*?)\s*\x60{3}", value, flags=re.S | re.I)
        parsed = json.loads(fence.group(1) if fence else value)
    return {"text": text, "json": parsed}


async def generate_text_or_json(pool: str, prompt: str, *, system_instruction: str = "",
                                images: list[tuple[bytes, str]] | None = None,
                                json_schema: dict | None = None, max_output_tokens: int | None = None,
                                timeout_sec: float = 45.0, privacy_ctx: dict | None = None) -> dict:
    schema_text = json.dumps(json_schema, ensure_ascii=False) if json_schema is not None else ""
    # 图片也消耗上下文，为每张图片保守预留一段输入预算。
    size = len(prompt) + len(system_instruction) + len(schema_text) + 4000 * len(images or [])
    candidates = _POOLS[pool] if pool in ("primary_quality", "fast_extract") else ()
    models = [(model, limit) for model, limit in candidates
              if not (model.startswith("gemma-4-") and size > 10000)]

    def generate(client, model, settings, remaining):
        from google.genai import types

        text = prompt
        config = {"max_output_tokens": max_output_tokens}
        if model.startswith("gemma-4-"):
            text = "\n".join(filter(None, (system_instruction, prompt)))
            if schema_text:
                text += "\nReturn only JSON matching this schema:\n" + schema_text
        else:
            config["system_instruction"] = system_instruction or None
            if json_schema is not None:
                config.update(response_mime_type="application/json", response_schema=json_schema)
        parts = [types.Part.from_text(text=text)]
        parts.extend(types.Part.from_bytes(data=data, mime_type=mime) for data, mime in images or [])
        response = client.models.generate_content(model=model, contents=types.Content(parts=parts),
                                                 config=types.GenerateContentConfig(**config))
        return _text_response(response.text, json_schema is not None)

    return await _dispatch(models, generate, timeout_sec, privacy_ctx)


async def run_decisions(inputs: list, questions: list[dict], *, timeout_sec: float = 15.0,
                        privacy_ctx: dict | None = None) -> dict:
    """每题可带 id，其他字段使用 SDK 的 type、instructions、criteria。"""
    def decide(client, model, settings, remaining):
        if not inputs or not 1 <= len(questions) <= 1000:
            raise ValueError("invalid decision batch")
        by_id = {}
        for index, item in enumerate(questions, start=1):
            question = dict(item)
            key = question.pop("id", f"q{index}")
            if not isinstance(key, str) or not key or key in by_id:
                raise ValueError("invalid question ID")
            by_id[key] = question
        content = [{"type": "text", "text": item} if isinstance(item, str) else item for item in inputs]
        response = client.decisions.create(model=model, input=content, questions=by_id,
                                           api_version="v1beta", timeout=remaining())
        if not response.answers or response.answers.keys() != by_id.keys():
            raise ValueError("incomplete decisions")
        return {"answers": {key: value.model_dump(mode="json") for key, value in response.answers.items()}}

    return await _dispatch(_POOLS["decision"], decide, timeout_sec, privacy_ctx)


async def embed_items(items: list, *, output_dim: int = 768, is_query: bool = False, title: str = "",
                      timeout_sec: float = 20.0, privacy_ctx: dict | None = None) -> dict:
    """每项是文本、(图片 bytes, MIME) 或由两者组成的列表。返回独立 float32 向量。"""
    def embed(client, model, settings, remaining):
        import numpy as np
        from google.genai import types

        contents = []
        for item in items:
            parts = []
            for part in item if isinstance(item, list) else [item]:
                if isinstance(part, str):
                    text = f"task: search result | query: {part}" if is_query else f"title: {title} | text: {part}"
                    parts.append(types.Part.from_text(text=text))
                else:
                    data, mime = part
                    parts.append(types.Part.from_bytes(data=data, mime_type=mime))
            if not parts:
                raise ValueError("empty embedding item")
            contents.append(types.Content(parts=parts))
        if not contents or output_dim <= 0:
            raise ValueError("invalid embedding batch")
        result = client.models.embed_content(model=model, contents=contents,
                                             config=types.EmbedContentConfig(output_dimensionality=output_dim))
        vectors = []
        if len(result.embeddings or []) != len(contents):
            raise ValueError("embedding count mismatch")
        for embedding in result.embeddings:
            vector = np.asarray(embedding.values, dtype=np.float32)
            norm = float(np.linalg.norm(vector))
            if vector.shape != (output_dim,) or not math.isfinite(norm) or norm <= 0:
                raise ValueError("invalid embedding")
            vectors.append(vector / norm)
        return {"vectors": vectors}

    return await _dispatch(_POOLS["embedding"], embed, timeout_sec, privacy_ctx)


async def transcribe_audio_file(file_path: str, *, custom_vocab: list[str] | None = None,
                                timeout_sec: float = 90.0) -> dict:
    def transcribe(client, model, settings, remaining):
        from google.genai import types

        path = Path(file_path).resolve()
        mime = mimetypes.guess_type(path.name)[0]
        if not path.is_file() or not mime or not mime.startswith("audio/"):
            raise ValueError("expected an audio file")
        vocab = custom_vocab if custom_vocab is not None else settings.get("bili_transcribe_custom_vocab", [])
        config = types.GenerateContentConfig(audio_transcription_config=types.AudioTranscriptionConfig(
            mode="SMART", custom_vocabulary=list(dict.fromkeys(vocab))[:1000]))
        upload = client.files.upload(file=path, config=types.UploadFileConfig(mime_type=mime))
        name = upload.name
        if not name:
            raise ValueError("upload has no file name")
        try:
            while upload.state == types.FileState.PROCESSING:
                time.sleep(min(1, remaining()))
                remaining()
                upload = client.files.get(name=name)
            remaining()
            if upload.state == types.FileState.FAILED:
                raise ValueError("audio processing failed")
            response = client.models.generate_content(model=model, contents=upload, config=config)
            candidates = response.candidates or []
            content = candidates[0].content if candidates else None
            parts = content.parts if content and content.parts else []
            transcript = "".join(p.audio_transcription.text or "" for p in parts if p.audio_transcription)
            return _text_response(transcript or response.text)
        finally:
            # 即使上层已超时仍在本工作线程清理，清理请求使用独立短超时。
            for attempt in range(2):
                try:
                    client.files.delete(name=name, config={"http_options": {"timeout": 5000}})
                    break
                except Exception as exc:
                    if _error_code(exc) == 404:
                        break
                    if attempt:
                        logging.getLogger(__name__).warning("Free Tier audio upload cleanup failed")
                        # 清理失败时直接回退，避免随 Key 轮换产生额外云端文件。
                        raise RuntimeError("audio cleanup failed") from None

    return await _dispatch(_POOLS["transcribe"], transcribe, timeout_sec)


# 远端沙盒只接受公开文本与内联图片。拒绝显式本地路径、Cookie 和鉴权头。
_LOCAL_REFERENCE = re.compile(
    r"(?:\b[a-z]:[\\/]|file://|\\\\[^\\\s]+\\|(?:^|[\s(\x22'=])(?:~/|\.\.?/|/(?:[\w.-]+/)+))"
    r"|(?:\b(?:cookie|set-cookie|authorization)\s*[:=]|\b(?:SESSDATA|bili_jct|p_skey|skey|uin)\s*=)"
    r"|(?:gemini_api_secrets\.json|bili_credential\.json|profile\.local\.json|persona\.local\.md)",
    re.I,
)


async def run_antigravity_sandbox(prompt: str, *, images_b64: list[tuple[str, str]] | None = None,
                                  timeout_sec: float = 180.0) -> dict:
    if _LOCAL_REFERENCE.search(prompt):
        return _fallback("private_sandbox_input")

    def sandbox(client, model, settings, remaining):
        content = [{"type": "text", "text": prompt}]
        for data, mime in images_b64 or []:
            if mime not in {"image/jpeg", "image/png", "image/webp", "image/gif"} or not base64.b64decode(data, validate=True):
                raise ValueError("expected an inline image")
            content.append({"type": "image", "mime_type": mime, "data": data})
        result = client.interactions.create(agent=model, input=content, environment={"type": "remote"},
                                            timeout=remaining())
        if result.status != "completed":
            raise ValueError("incomplete interaction")
        return _text_response(result.output_text)

    return await _dispatch(_POOLS["cloud_sandbox"], sandbox, timeout_sec)


async def search_grounded_text(prompt: str, *, timeout_sec: float = 30.0) -> dict:
    def search(client, model, settings, remaining):
        from google.genai import types

        config = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())])
        result = client.models.generate_content(model=model, contents=prompt, config=config)
        return _text_response(result.text)

    return await _dispatch(_POOLS["search_grounding"], search, timeout_sec)
