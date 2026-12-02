"""星见弥的公开展馆。只有经过公开投影和审计的一个完整版本可以推送，并支持阿里云轻量 PHP 双向安全同步。"""
from contextlib import contextmanager
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from urllib.parse import urlsplit

import config
from social import sandbox_room, sandbox_studio
from social.sandbox_storage import save_json, state_lock
from social.sandbox_studio_runtime import _check_links


_PREFIX = "public_showcase_"
_FRONTEND = ("index.html", "showcase.css", "showcase.js", "api.php", "avatar.png")
_LOCAL_PREVIEW_FRONTEND = ("index.html", "showcase.css", "showcase.js", "avatar.png")
_MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".png": "image/png"}
_ASSET = {"artwork": "assets/artworks/{}.png", "web_toy": "assets/web_toys/{}.html"}
_ARTIFACT_REF = re.compile(r"/api/sandbox/artifact/([0-9a-f]{32})")
_FORBIDDEN = re.compile(r"master_only|author_uid|cooldowns|\bscripts\b|(?<![a-z])[a-z]:[\\/]|/home/|/Users/", re.I)
_QQ = re.compile(r"(?<!\d)[0-9]{5,20}(?!\d)")
_READABLE = re.compile(r"(?:data/(?:public_room|manifest)\.json|assets/(?:artworks/[a-f0-9]{32}\.png|web_toys/[a-f0-9]{32}\.html))")
_FALLBACK = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>公开小屋</title>'
             '<h1>公开小屋</h1><a href="./data/public_room.json">查看公开房间快照</a></html>')
_lock = threading.Lock()


def _host(value):
    if not isinstance(value, str) or not value or len(value) > 253:
        raise ValueError("远端主机无效")
    if ":" in value or re.fullmatch(r"[\d.]+", value):
        try:
            if "%" in value:
                raise ValueError
            return str(ipaddress.ip_address(value))
        except ValueError:
            raise ValueError("远端 IP 地址无效") from None
    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    if not all(re.fullmatch(label, part) for part in value.rstrip(".").split(".")) or value.endswith(".."):
        raise ValueError("远端主机名无效")
    return value


def _settings(overrides):
    defaults = {
        "public_showcase_enabled": True,
        "public_showcase_auto_push": False,
        "public_showcase_interval_min": 15,
        "public_showcase_remote_host": "YOUR_ONEBOT_SERVER_IP",
        "public_showcase_remote_user": "root",
        "public_showcase_remote_dir": "/var/www/mi-room",
        "public_showcase_public_url": "",
        "public_showcase_ssh_port": 22,
        "public_showcase_ssh_key": "",
        "public_showcase_transport": "auto",
        "public_showcase_passphrase": "",
        "public_showcase_sync_inbox": True,
    }
    values = {**defaults, **{k: v for k, v in config.SANDBOX_CFG.items() if k.startswith(_PREFIX)}}
    if not isinstance(overrides, dict) or overrides.keys() - values.keys():
        raise ValueError("未知的展馆设置")
    values.update(overrides)
    s = {k.removeprefix(_PREFIX): v for k, v in values.items()}
    for key in ("enabled", "auto_push", "sync_inbox"):
        s[key] = sandbox_room._flag(s[key])
    for key, lo, hi in (("interval_min", 5, 1440), ("ssh_port", 1, 65535)):
        s[key] = sandbox_room._number(s[key], lo, hi, integer=True)
    s["transport"] = sandbox_room._choice(s["transport"], ("auto", "rsync", "scp_tar"))
    s["remote_host"] = _host(s["remote_host"])
    user, dest, url, key = (s[k] for k in ("remote_user", "remote_dir", "public_url", "ssh_key"))
    if not isinstance(user, str) or not re.fullmatch(r"(?!-)[a-zA-Z0-9._-]+", user):
        raise ValueError("远端用户名无效")
    if not isinstance(dest, str) or not re.fullmatch(r"(?:/[A-Za-z0-9_.-]+){2,}/?", dest):
        raise ValueError("远端目录必须是至少两层的绝对路径")
    if ".." in dest or "." in dest.split("/"):
        raise ValueError("远端目录不能包含相对路径")
    s["remote_dir"] = dest.rstrip("/")
    if (not isinstance(url, str) or len(url) > 256 or
            any(not c.isprintable() or c.isspace() or c in "\"'<>\\" for c in url)):
        raise ValueError("公开链接无效")
    if url:
        parsed = urlsplit(url)
        if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None:
            raise ValueError("公开链接必须是 HTTP(S) 地址")
        _host(parsed.hostname)
        if parsed.port == 0:  # Accessing port also validates its range and syntax.
            raise ValueError("公开链接端口无效")
    if (not isinstance(key, str) or key.startswith("-") or key != key.strip() or
            any(not c.isprintable() or c in "\"'`$;&|<>" for c in key)):
        raise ValueError("SSH 密钥路径无效")
    passphrase = s.get("passphrase", "")
    if not isinstance(passphrase, str):
        raise ValueError("群暗号格式无效")
    passphrase = passphrase.strip()
    if len(passphrase) > 64 or any(not c.isprintable() or c in "\r\n\t" for c in passphrase):
        raise ValueError("群暗号长度不能超过 64 字且不能含控制字符")
    s["passphrase"] = passphrase
    return {_PREFIX + k: v for k, v in s.items()}


def _initial_state():
    return {
        "last_export_at": 0.0,
        "last_push_at": 0.0,
        "last_pull_at": 0.0,
        "last_bundle_hash": "",
        "last_pushed_hash": "",
        "last_status": "idle",
        "last_error": "",
        "last_counts": {},
        "export_count": 0,
        "push_count": 0,
        "inbox_merged_count": 0,
        "recent_inbox_events": [],
    }


def _record():
    record = {
        **_initial_state(),
        "settings": {},
        "_pushed_target": "",
        "_pushed_auth_hash": "",
        "_auth_salt": "",
        "_processed_inbox_ids": [],
    }
    if config.FEATURE_SANDBOX:
        path = Path(config.SANDBOX_PUBLIC_STATE_FILE).absolute()
        _check_links(path)
        try:
            with path.open(encoding="utf-8") as handle:
                raw = json.load(handle)
        except FileNotFoundError:
            return record
        if not isinstance(raw, dict):
            raise ValueError("展馆发布状态无效")
        record.update({k: raw[k] for k in record.keys() & raw.keys()})
    return record


@contextmanager
def _transaction():
    if not config.FEATURE_SANDBOX:
        raise ValueError("当前角色未开启小屋")
    path = Path(config.SANDBOX_PUBLIC_STATE_FILE).absolute()
    _check_links(path)
    _check_links(path.with_name(path.name + ".lock"))
    with state_lock(path, _lock):
        yield _record()


def _save(record):
    save_json(config.SANDBOX_PUBLIC_STATE_FILE, record)


def get_showcase_settings():
    return _settings(_record()["settings"])


def update_showcase_settings(**params):
    with _transaction() as record:
        overrides = {**record["settings"], **params}
        settings = _settings(overrides)
        if _destination(settings) != record["_pushed_target"]:
            record["last_pushed_hash"] = ""
            record["_pushed_auth_hash"] = ""
        record["settings"] = {key: settings[key] for key in overrides}
        _save(record)
        return settings


def audit_public_snapshot(payload, *, extra_secrets=()):
    """Reject the complete export without echoing the offending private data."""
    forbidden_secrets = [str(sec) for sec in extra_secrets if isinstance(sec, str) and len(sec) >= 2]

    def visit(value, field=""):
        if isinstance(value, dict):
            for key, item in value.items():
                visit(key)
                visit(item, key)
        elif isinstance(value, (tuple, list)):
            for item in value:
                visit(item, field)
        elif isinstance(value, str):
            if _FORBIDDEN.search(value) or (field in ("author_name", "from_name") and _QQ.search(value)):
                raise ValueError("公开快照未通过隐私检查")
            for sec in forbidden_secrets:
                if sec in value:
                    raise ValueError("公开快照未通过隐私检查")
        elif field in ("author_name", "from_name") and _QQ.search(str(value)):
            raise ValueError("公开快照未通过隐私检查")

    visit(payload)


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _destination(settings):
    return _hash(_json_bytes([settings[_PREFIX + key] for key in
                              ("remote_user", "remote_host", "ssh_port", "remote_dir")]))


def _write_asset(stage, files, rel, content):
    path = stage / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    files[rel] = _hash(content)


def _clean_public_text(raw, limit=280):
    text = _QQ.sub("", str(raw or "")).strip()
    if not text:
        return ""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    if (sandbox_room._PRIVATE.search(text) or sandbox_room._CREDENTIAL.search(text)
            or sandbox_room._UNSAFE.search(text) or _FORBIDDEN.search(text)):
        return ""
    return text[:limit].strip()


def _export_daily_highlights(room):
    qzone_items = []
    try:
        qpath = Path(config.QZONE_HISTORY_FILE)
        if qpath.is_file():
            raw_qzone = json.loads(qpath.read_text(encoding="utf-8"))
            if isinstance(raw_qzone, list):
                for row in reversed(raw_qzone):
                    if not isinstance(row, dict):
                        continue
                    content = _clean_public_text(row.get("content", ""), 280)
                    if not content:
                        continue
                    qzone_items.append({
                        "id": str(row.get("id") or _hash(content.encode("utf-8"))[:12]),
                        "date": _clean_public_text(row.get("date", ""), 20),
                        "time": _clean_public_text(row.get("time", ""), 20),
                        "content": content,
                    })
                    if len(qzone_items) >= 6:
                        break
    except (OSError, ValueError, TypeError):
        qzone_items = []

    bili_items = []
    try:
        bpath = Path(config.BILI_CACHE_FILE)
        if bpath.is_file():
            raw_bili = json.loads(bpath.read_text(encoding="utf-8"))
            watched = raw_bili.get("watched", []) if isinstance(raw_bili, dict) else []
            feed_date = _clean_public_text(raw_bili.get("date", ""), 20) if isinstance(raw_bili, dict) else ""
            if isinstance(watched, list):
                for row in reversed(watched):
                    if not isinstance(row, dict):
                        continue
                    try:
                        score = float(row.get("score", 0))
                    except (TypeError, ValueError):
                        score = 0.0
                    if score < 70:
                        continue
                    title = _clean_public_text(row.get("title", ""), 90)
                    bvid = str(row.get("bvid") or "").strip()
                    if not title or (bvid and not re.fullmatch(r"BV[0-9A-Za-z]{6,20}", bvid)):
                        continue
                    url = f"https://www.bilibili.com/video/{bvid}" if bvid else ""
                    author = _clean_public_text(row.get("author", ""), 40)
                    attitude = _clean_public_text(row.get("attitude", ""), 30)
                    summary = _clean_public_text(row.get("summary") or row.get("comment") or row.get("reason") or "", 140)
                    bili_items.append({
                        "bvid": bvid,
                        "url": url,
                        "title": title,
                        "author": author,
                        "attitude": attitude or "高分安利",
                        "summary": summary,
                        "date": feed_date,
                    })
                    if len(bili_items) >= 6:
                        break
    except (OSError, ValueError, TypeError):
        bili_items = []

    omikuji_pool = []
    try:
        from toys.omikuji import OMIKUJI_FORTUNES
        for row in OMIKUJI_FORTUNES:
            if not isinstance(row, dict):
                continue
            item = {
                "level": str(row.get("level", "")).strip()[:24],
                "title": str(row.get("title", "")).strip()[:48],
                "poem": str(row.get("poem", "")).strip()[:160],
                "yi": str(row.get("yi", "")).strip()[:120],
                "ji": str(row.get("ji", "")).strip()[:120],
                "comment": str(row.get("comment", "")).strip()[:180],
            }
            if item["title"] and item["poem"]:
                omikuji_pool.append(item)
    except Exception:
        omikuji_pool = []

    sister_names = set()
    for s in getattr(config, "SISTER_AGENTS", []) or []:
        if isinstance(s, dict):
            for k in ("name", "full_name"):
                if s.get(k):
                    sister_names.add(str(s[k]).strip())
    sister_visits = []
    seen_sv = set()
    for source in (room.get("visitor_log", []), room.get("activity_log", [])):
        for row in reversed(source):
            if not isinstance(row, dict):
                continue
            aname = str(row.get("author_name") or "").strip()
            arole = str(row.get("author_role") or "").strip()
            text = str(row.get("text") or "").strip()
            is_sister = (arole == "sister") or any(sn and (sn in aname or sn in text) for sn in sister_names)
            if not is_sister or not text:
                continue
            key = (aname, text)
            if key in seen_sv:
                continue
            seen_sv.add(key)
            sister_visits.append({
                "author_name": aname or "星见绫香",
                "text": text[:160],
                "created_at": row.get("created_at", 0),
            })
            if len(sister_visits) >= 6:
                break
        if len(sister_visits) >= 6:
            break

    return {
        "qzone": qzone_items,
        "bili": bili_items,
        "omikuji_pool": omikuji_pool,
    }, sister_visits


def _copy_artifacts(stage, files, studio):
    exported = []
    urls = {}
    for row in studio["artifacts"]:
        aid, kind = row["id"], row["kind"]
        if (row.get("visibility") != "public" or kind not in _ASSET or
                not isinstance(aid, str) or not re.fullmatch("[0-9a-f]{32}", aid)):
            raise ValueError("公开工坊快照包含无效作品")
        try:
            content, _, meta = sandbox_studio.read_artifact_payload(aid, public_only=True)
        except FileNotFoundError:
            continue
        except ValueError as exc:
            if str(exc) == "作品不存在":  # Visibility/deletion can change between the two reads.
                continue
            raise
        if meta["id"] != aid or meta["visibility"] != "public" or meta["kind"] != kind:
            continue
        if kind == "web_toy":
            audit_public_snapshot(content.decode("utf-8"))
        rel = _ASSET[kind].format(aid)
        _write_asset(stage, files, rel, content)
        urls[aid] = rel
        exported.append({**row, "static_url": rel})
    studio["artifacts"] = exported
    return urls


def _read_frontend_source(source_dir, name):
    candidate = source_dir / name
    _check_links(candidate)
    if candidate.is_file():
        return candidate.read_bytes()
    if name == "avatar.png":
        fallback_avatar = Path(config.BASE_DIR, "DeskPet", "web", config.AGENT_ID, "avatar.png").absolute()
        _check_links(fallback_avatar)
        if fallback_avatar.is_file():
            return fallback_avatar.read_bytes()
    return None


def _build(stage, settings, *, extra_secrets=()):
    room = sandbox_room.export_public_room_snapshot()
    studio = sandbox_studio.export_public_studio_snapshot()
    daily, sister_visits = _export_daily_highlights(room)
    files = {}
    urls = _copy_artifacts(stage, files, studio)
    for pin in room.get("pinboard", []):
        match = _ARTIFACT_REF.fullmatch(pin["image_url"])
        if match:
            rel = urls.get(match[1], "")
            pin["image_url"] = rel if rel.startswith("assets/artworks/") else ""
    for entry in room.get("notebooks", []):
        entry["content"] = _ARTIFACT_REF.sub(lambda m: urls.get(m[1], ""), entry["content"])
    source = Path(config.BASE_DIR, "webui", "showcase").absolute()
    for name in _FRONTEND:
        content = _read_frontend_source(source, name)
        if content is None:
            if name != "index.html":
                continue
            content = _FALLBACK.encode("utf-8")
        _write_asset(stage, files, name, content)
    now = time.time()
    url = settings[_PREFIX + "public_url"]
    data = {
        "schema_version": 2,
        "exported_at": now,
        "agent": {
            "agent_id": config.AGENT_ID,
            "name": config.AGENT_NAME,
            "full_name": config.AGENT_FULL_NAME,
            "english_tag": config.AGENT_ENGLISH_TAG,
        },
        "public_url": url,
        "interaction_hint": "想在小屋白板留便签、给猫薄荷浇水，或者回 QQ 群找弥酱玩都可以哦～",
        "room": room,
        "studio": studio,
        "daily": daily,
        "sister_visits": sister_visits,
    }
    secrets_to_guard = list(extra_secrets)
    if settings.get(_PREFIX + "passphrase"):
        secrets_to_guard.append(settings[_PREFIX + "passphrase"])
    audit_public_snapshot(data, extra_secrets=secrets_to_guard)
    content_hash = _hash(_json_bytes({
        "room": room,
        "studio": studio,
        "daily": daily,
        "sister_visits": sister_visits,
        "public_url": url,
        "assets": files,
    }))
    _write_asset(stage, files, "data/public_room.json", _json_bytes(data))
    counts = {key: len(rows) for key, rows in room.items() if isinstance(rows, list)}
    counts.update(
        artifacts=len(urls),
        artworks=sum(u.endswith(".png") for u in urls.values()),
        web_toys=sum(u.endswith(".html") for u in urls.values()),
        qzone=len(daily["qzone"]),
        bili=len(daily["bili"]),
        sister_visits=len(sister_visits),
    )
    manifest = {
        "schema_version": 2,
        "exported_at": now,
        "content_hash": content_hash,
        "bundle_hash": _hash(_json_bytes(files)),
        "counts": counts,
        "files": files,
    }
    audit_public_snapshot(manifest, extra_secrets=secrets_to_guard)
    (stage / "data" / "manifest.json").write_bytes(_json_bytes(manifest))
    # rsync -a carries the staging modes (mkdtemp defaults to 0700) to the public server.
    if os.name == "posix":
        stage.chmod(0o755)
        for path in stage.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o644)
    return manifest


def _ensure_auth_salt(record):
    salt = str(record.get("_auth_salt") or "").strip()
    if len(salt) < 32:
        salt = secrets.token_hex(32)
        record["_auth_salt"] = salt
    return salt


def _hmac_hex(salt: str, value: str) -> str:
    return hmac.new(salt.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()


_ROOM_KEY_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def derive_personal_room_key(salt: str, uid: str) -> str:
    """按全站盐值与用户 QQ 派生不可逆个人专属门卡密钥（MI-XXXX-XXXX），杜绝裸 QQ 冒用。"""
    digest = hmac.new(
        salt.encode("utf-8"),
        f"mi_room_key_v1:{str(uid).strip()}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    chars = "".join(_ROOM_KEY_ALPHABET[b % len(_ROOM_KEY_ALPHABET)] for b in digest[:8])
    return f"MI-{chars[:4]}-{chars[4:8]}"


def _sanitize_auth_name(raw_name, fallback="熟人访客"):
    cleaned = _QQ.sub("", str(raw_name or "")).strip()
    cleaned = re.sub(r"[<>\"'`\r\n\t]", "", cleaned).strip()
    if not cleaned or sandbox_room._PRIVATE.search(cleaned) or sandbox_room._CREDENTIAL.search(cleaned):
        return fallback
    return cleaned[:24]


def issue_personal_room_key(user_id: str) -> dict:
    """供 QQ 私聊 0-LLM 指令或 8088 主人管理台签发当前用户的专属小屋门卡密钥。"""
    if not config.FEATURE_SANDBOX:
        return {"allowed": False, "tier": "disabled", "room_key": "", "public_url": "", "message": "当前角色未开启小屋"}
    uid = str(user_id or "").strip()
    allowed, _, tier_label, _ = sandbox_room.evaluate_room_authority(uid)
    if not allowed:
        return {
            "allowed": False,
            "tier": tier_label,
            "room_key": "",
            "public_url": "",
            "message": "我们再多聊熟悉一点，弥酱就给你配一把专属小屋钥匙哦～",
        }
    with _transaction() as record:
        salt = _ensure_auth_salt(record)
        settings = _settings(record["settings"])
        _save(record)
    room_key = derive_personal_room_key(salt, uid)
    return {
        "allowed": True,
        "tier": tier_label,
        "room_key": room_key,
        "public_url": str(settings.get(_PREFIX + "public_url") or "").strip(),
        "message": "已签发专属小屋门卡密钥",
    }


def rotate_showcase_auth_salt() -> dict:
    """重置全站门卡盐值（下次同步推送后所有旧门卡密钥立即作废，防止门卡泄露）。"""
    with _transaction() as record:
        new_salt = secrets.token_hex(32)
        record["_auth_salt"] = new_salt
        record["_pushed_auth_hash"] = ""
        _save(record)
    return {
        "rotated": True,
        "master_room_key": derive_personal_room_key(new_salt, str(config.MASTER_QQ)),
    }


def build_showcase_auth_registry(settings=None, salt=None):
    """构建零明文门卡哈希名册（彻底移除裸 QQ 校验，仅存门卡密钥哈希与 uid 绑定槽位哈希）。"""
    if settings is None:
        settings = get_showcase_settings()
    if not salt:
        salt = secrets.token_hex(32)
    min_affection = max(200.0, float(config.SANDBOX_CFG.get("min_group_affection", 200.0)))
    key_registry = {}
    valid_uid_hashes = set()

    def _register_uid(uid_str: str, display_name: str, tier: str):
        personal_key = derive_personal_room_key(salt, uid_str)
        key_hash = _hmac_hex(salt, personal_key)
        uid_hash = _hmac_hex(salt, f"uid:{uid_str}")
        key_registry[key_hash] = {
            "uid_hash": uid_hash,
            "name": display_name,
            "tier": tier,
        }
        valid_uid_hashes.add(uid_hash)

    # 1. 从用户画像读取 >= 熟人门槛的 QQ 号并派生专属门卡哈希（绝不存明文 QQ 或明文密钥）
    try:
        ppath = Path(config.PROFILES_FILE)
        if ppath.is_file():
            raw_profiles = json.loads(ppath.read_text(encoding="utf-8"))
            if isinstance(raw_profiles, dict):
                for uid, prof in raw_profiles.items():
                    uid_str = str(uid).strip()
                    if not re.fullmatch(r"[0-9]{5,20}", uid_str) or not isinstance(prof, dict):
                        continue
                    try:
                        score = float(prof.get("affection", 0))
                    except (TypeError, ValueError):
                        continue
                    if score < min_affection:
                        continue
                    tier = "挚友" if score >= 850 else "朋友" if score >= 500 else "熟人"
                    display_name = _sanitize_auth_name(
                        prof.get("nickname") or prof.get("name") or prof.get("remark") or "",
                        fallback="小屋熟人",
                    )
                    _register_uid(uid_str, display_name, tier)
    except (OSError, ValueError, TypeError):
        pass

    # 2. 姐妹与主人默认入库（同样必须凭专属门卡密钥注册绑定，不可用裸 QQ 冒用）
    for sis in getattr(config, "SISTER_AGENTS", []) or []:
        if isinstance(sis, dict):
            sqq = str(sis.get("qq") or "").strip()
            if re.fullmatch(r"[0-9]{5,20}", sqq):
                sname = _sanitize_auth_name(sis.get("full_name") or sis.get("name") or "星见绫香", "星见绫香")
                _register_uid(sqq, sname, "姐妹")

    master_qq = str(getattr(config, "MASTER_QQ", "") or "").strip()
    if re.fullmatch(r"[0-9]{5,20}", master_qq):
        _register_uid(master_qq, "站长", "主人")

    passphrase = str(settings.get(_PREFIX + "passphrase") or "").strip()
    passphrase_enabled = bool(passphrase)
    passphrase_hash = _hmac_hex(salt, passphrase) if passphrase_enabled else ""
    token_secret = _hmac_hex(salt, "mi_showcase_token_v1")
    valid_uid_list = sorted(valid_uid_hashes)

    registry = {
        "schema_version": 2,
        "updated_at": time.time(),
        "salt": salt,
        "token_secret": token_secret,
        "passphrase_enabled": passphrase_enabled,
        "passphrase_hash": passphrase_hash,
        "key_registry": key_registry,
        "valid_uid_hashes": valid_uid_list,
    }
    auth_hash = _hash(_json_bytes({
        "salt": salt,
        "passphrase_enabled": passphrase_enabled,
        "passphrase_hash": passphrase_hash,
        "key_registry": key_registry,
        "valid_uid_hashes": valid_uid_list,
    }))
    return registry, auth_hash


def _previous(target):
    return target.with_name("." + target.name + ".previous")


def _exchange_dirs(stage, target):
    """Use a one-syscall exchange on the Linux edge laptop, where supported."""
    import sys
    if not sys.platform.startswith("linux"):
        return False
    import ctypes
    import errno
    exchange = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if exchange is None:
        return False
    if exchange(-100, os.fsencode(stage), -100, os.fsencode(target), 2) == 0:
        return True
    code = ctypes.get_errno()
    if code in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
        return False
    raise OSError(code, os.strerror(code))


def _install(stage, target):
    previous = _previous(target)
    _check_links(previous)
    if previous.exists():
        if not target.exists():
            os.replace(previous, target)
        else:
            shutil.rmtree(previous)
    if not target.exists():
        os.replace(stage, target)
        return
    if _exchange_dirs(stage, target):
        return  # The caller now owns the old bundle at stage.
    os.replace(target, previous)
    try:
        os.replace(stage, target)
    except BaseException:
        os.replace(previous, target)
        raise
    shutil.rmtree(previous)


def _export(record, settings, target):
    if not settings[_PREFIX + "enabled"]:
        raise ValueError("公开展馆已关闭")
    target = Path(target).absolute()
    _check_links(target)
    if not target.name or ".." in target.parts:
        raise ValueError("导出目录无效")
    if target.exists() and (not target.is_dir() or
            (any(target.iterdir()) and not (target / "data" / "manifest.json").is_file())):
        raise ValueError("导出目录中有其他文件")
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="." + target.name + ".stage-", dir=target.parent))
    try:
        salt_val = str(record.get("_auth_salt") or "")
        extra = [salt_val]
        if len(salt_val) >= 32 and getattr(config, "MASTER_QQ", ""):
            extra.append(derive_personal_room_key(salt_val, str(config.MASTER_QQ)))
        manifest = _build(stage, settings, extra_secrets=extra)
        _install(stage, target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    record.update(last_export_at=manifest["exported_at"], last_bundle_hash=manifest["bundle_hash"],
                  last_counts=manifest["counts"], last_status="exported", last_error="",
                  export_count=record["export_count"] + 1)
    _save(record)
    return manifest


def _failure(record, exc):
    record.update(last_status="error", last_error=str(exc))
    _save(record)


def export_public_showcase_bundle(target_dir=None):
    with _transaction() as record:
        try:
            return _export(record, _settings(record["settings"]), target_dir or config.SANDBOX_PUBLIC_BUNDLE_DIR)
        except Exception as exc:
            _failure(record, exc)
            raise


def _ssh_base_args(s):
    ssh_args = ["ssh", "-p", str(s["ssh_port"]), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                "-o", "StrictHostKeyChecking=accept-new"]
    if s["ssh_key"]:
        ssh_args.extend(["-i", s["ssh_key"]])
    return ssh_args


def _command(settings):
    s = {k.removeprefix(_PREFIX): v for k, v in settings.items()}
    rsync, ssh = bool(shutil.which("rsync")), bool(shutil.which("ssh"))
    mode = s["transport"]
    if mode == "auto":
        mode = "rsync" if rsync and ssh else "scp_tar"
    warnings = []
    if not config.FEATURE_SANDBOX or not s["enabled"]:
        warnings.append("公开展馆已关闭")
    if not ssh:
        warnings.append("未找到 ssh")
    if mode == "rsync" and not rsync:
        warnings.append("未找到 rsync")
    ssh_args = _ssh_base_args(s)
    host, user, dest = s["remote_host"], s["remote_user"], s["remote_dir"]
    if mode == "rsync":
        if ":" in host:
            host = "[" + host + "]"
        bundle = Path(config.SANDBOX_PUBLIC_BUNDLE_DIR).absolute()
        # A Windows drive letter would be interpreted by rsync as a remote host.
        src = "./" + bundle.name + "/" if os.name == "nt" else bundle.as_posix() + "/"
        args = ["rsync", "-az", "--delete", "--exclude=_private/", "-e", shlex.join(ssh_args),
                src, f"{user}@{host}:{dest}/"]
    else:
        qdest = shlex.quote(dest)
        remote = f"mkdir -p {qdest} && rm -rf {qdest}/data {qdest}/assets && tar -xzf - -C {qdest}"
        args = [*ssh_args, f"{user}@{host}", remote]
    preview = {"transport": mode, "command_preview": shlex.join(args), "rsync_available": rsync,
               "ssh_available": ssh, "ready": not warnings, "warnings": warnings}
    return preview, args


def build_showcase_push_preview():
    return _command(get_showcase_settings())[0]


def _send(args, mode, bundle, manifest):
    if mode == "rsync":
        subprocess.run(args, cwd=bundle.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, check=True, timeout=180, shell=False)
        return
    with tempfile.TemporaryFile() as archive:
        with tarfile.open(mode="w:gz", fileobj=archive) as tar:
            for rel in (*manifest["files"], "data/manifest.json"):
                tar.add(bundle / rel, arcname=rel, recursive=False)
        archive.seek(0)
        subprocess.run(args, stdin=archive, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       check=True, timeout=180, shell=False)


def _sync_remote_private(settings, auth_registry, synced_ids):
    s = {k.removeprefix(_PREFIX): v for k, v in settings.items()}
    ssh_args = _ssh_base_args(s)
    host, user, dest = s["remote_host"], s["remote_user"], s["remote_dir"]
    qdest = shlex.quote(dest)
    remote_cmd = (
        f"mkdir -p {qdest}/_private && "
        f"tar -xzf - -C {qdest}/_private && "
        f"chmod 750 {qdest}/_private && "
        f"chmod 640 {qdest}/_private/auth_registry.json {qdest}/_private/synced_ids.json && "
        f"(id -u www >/dev/null 2>&1 && chown -R www:www {qdest}/_private 2>/dev/null || true)"
    )
    args = [*ssh_args, f"{user}@{host}", remote_cmd]
    with tempfile.TemporaryFile() as archive:
        with tarfile.open(mode="w:gz", fileobj=archive) as tar:
            for name, payload in (
                ("auth_registry.json", _json_bytes(auth_registry)),
                ("synced_ids.json", _json_bytes({"synced_ids": list(synced_ids)[-500:], "updated_at": time.time()})),
            ):
                info = tarfile.TarInfo(name=name)
                info.size = len(payload)
                info.mode = 0o640
                info.mtime = int(time.time())
                import io
                tar.addfile(info, io.BytesIO(payload))
        archive.seek(0)
        subprocess.run(args, stdin=archive, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       check=True, timeout=60, shell=False)


def _pull_inbox_locked(record, settings, *, dry_run=False):
    s = {k.removeprefix(_PREFIX): v for k, v in settings.items()}
    if not shutil.which("ssh"):
        raise ValueError("未找到 ssh")
    ssh_args = _ssh_base_args(s)
    host, user, dest = s["remote_host"], s["remote_user"], s["remote_dir"]
    qdest = shlex.quote(dest)
    remote_cmd = f"test -f {qdest}/_private/inbox.jsonl && cat {qdest}/_private/inbox.jsonl || true"
    args = [*ssh_args, f"{user}@{host}", remote_cmd]
    if dry_run:
        return {"dry_run": True, "merged": 0, "skipped": 0, "total_lines": 0,
                "command_preview": shlex.join(args)}
    try:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=True, timeout=45, shell=False)
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"拉取公网访客互动失败（ssh 退出码 {exc.returncode}）") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("拉取公网访客互动超时") from exc

    raw_text = (proc.stdout or b"").decode("utf-8", errors="replace")
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    processed = list(record.get("_processed_inbox_ids") or [])
    processed_set = set(processed)
    recent = list(record.get("recent_inbox_events") or [])
    merged = 0
    skipped = 0
    for line in lines:
        try:
            ev = json.loads(line)
            if not isinstance(ev, dict):
                skipped += 1
                continue
            ev_id = str(ev.get("id") or "").strip()
            if not ev_id or len(ev_id) > 64:
                skipped += 1
                continue
            if ev_id in processed_set:
                continue
            applied = sandbox_room.apply_public_showcase_event(ev)
            processed.append(ev_id)
            processed_set.add(ev_id)
            merged += 1
            summary_text = ""
            if applied["type"] == "note":
                summary_text = applied["note"]["text"][:80]
            else:
                summary_text = "给窗台猫薄荷浇了水"
            recent.append({
                "id": ev_id,
                "type": applied["type"],
                "verified": bool(applied["verified"]),
                "author_name": applied["author_name"],
                "text": summary_text,
                "created_at": float(ev.get("created_at") or time.time()),
            })
        except Exception:
            skipped += 1
            # 标记非法但有 ID 的条目避免反复报错？仅对确定格式有效的跳过不重复处理，畸形跳过。
            continue

    record["last_pull_at"] = time.time()
    record["inbox_merged_count"] = int(record.get("inbox_merged_count", 0)) + merged
    record["_processed_inbox_ids"] = processed[-500:]
    record["recent_inbox_events"] = recent[-15:]
    _save(record)
    return {"dry_run": False, "merged": merged, "skipped": skipped, "total_lines": len(lines),
            "command_preview": shlex.join(args)}


def pull_public_showcase_inbox(dry_run=False):
    dry_run = sandbox_room._flag(dry_run)
    with _transaction() as record:
        try:
            settings = _settings(record["settings"])
            if not settings[_PREFIX + "enabled"]:
                raise ValueError("公开展馆已关闭")
            return _pull_inbox_locked(record, settings, dry_run=dry_run)
        except Exception as exc:
            _failure(record, exc)
            raise


def push_public_showcase_bundle(force=False, dry_run=False):
    force, dry_run = sandbox_room._flag(force), sandbox_room._flag(dry_run)
    bundle = Path(config.SANDBOX_PUBLIC_BUNDLE_DIR).absolute()
    with _transaction() as record:
        try:
            settings = _settings(record["settings"])
            preview, args = _command(settings)
            mode = preview["transport"]

            pulled = {"merged": 0, "skipped": 0, "total_lines": 0}
            if not dry_run and settings[_PREFIX + "sync_inbox"] and preview["ready"]:
                try:
                    pulled = _pull_inbox_locked(record, settings, dry_run=False)
                except Exception:
                    # 首次部署或远端目录尚未建立时允许继续推送
                    pulled = {"merged": 0, "skipped": 0, "total_lines": 0}

            salt = _ensure_auth_salt(record)
            auth_registry, auth_hash = build_showcase_auth_registry(settings, salt=salt)
            manifest = _export(record, settings, bundle)
            result = {
                "manifest": manifest,
                "dry_run": dry_run,
                "skipped": False,
                "reason": "",
                "transport": mode,
                "command_preview": preview["command_preview"],
                "pulled": pulled,
            }
            if dry_run:
                record["last_status"] = "dry_run"
            elif (not force and pulled.get("merged", 0) == 0
                  and manifest["content_hash"] == record["last_pushed_hash"]
                  and auth_hash == record.get("_pushed_auth_hash", "")
                  and _destination(settings) == record["_pushed_target"]):
                result.update(skipped=True, reason="内容无变化，跳过重复推送")
                record["last_status"] = "skipped"
            else:
                if not preview["ready"]:
                    raise ValueError("，".join(preview["warnings"]))
                record.update(last_pushed_hash="", _pushed_auth_hash="", last_status="pushing")
                _save(record)
                try:
                    _send(args, mode, bundle, manifest)
                    _sync_remote_private(settings, auth_registry, record.get("_processed_inbox_ids", []))
                except subprocess.CalledProcessError as exc:
                    raise ValueError(f"展馆推送失败（{mode} 退出码 {exc.returncode}）") from exc
                except subprocess.TimeoutExpired as exc:
                    raise ValueError("展馆推送超时") from exc
                record.update(
                    last_push_at=time.time(),
                    last_pushed_hash=manifest["content_hash"],
                    _pushed_auth_hash=auth_hash,
                    _pushed_target=_destination(settings),
                    last_status="pushed",
                    push_count=record["push_count"] + 1,
                )
            _save(record)
            return result
        except Exception as exc:
            _failure(record, exc)
            raise


def _read_generation(root, rel):
    try:
        _check_links(root / rel)
        return (root / rel).read_bytes()
    except FileNotFoundError:
        if root.exists():
            raise
    previous = _previous(root)
    try:
        _check_links(previous / rel)
        return (previous / rel).read_bytes()
    except FileNotFoundError:
        _check_links(root / rel)
        return (root / rel).read_bytes()


def read_showcase_bundle_file(rel_path="index.html"):
    if (not config.FEATURE_SANDBOX or not isinstance(rel_path, str) or
            (rel_path not in _LOCAL_PREVIEW_FRONTEND and not _READABLE.fullmatch(rel_path))):
        raise FileNotFoundError("展馆文件不存在")
    try:
        if not get_showcase_settings()[_PREFIX + "enabled"]:
            raise FileNotFoundError
        try:
            data = _read_generation(Path(config.SANDBOX_PUBLIC_BUNDLE_DIR).absolute(), rel_path)
        except FileNotFoundError:
            if rel_path not in _LOCAL_PREVIEW_FRONTEND:
                raise
            data = _read_frontend_source(Path(config.BASE_DIR, "webui", "showcase").absolute(), rel_path)
            if data is None:
                raise FileNotFoundError
        return {
            "content_bytes": data,
            "mime_type": _MIME[Path(rel_path).suffix],
            "is_web_toy": rel_path.startswith("assets/web_toys/"),
            "is_data_json": rel_path.startswith("data/"),
        }
    except (ValueError, OSError):
        raise FileNotFoundError("展馆文件不存在") from None


def get_showcase_overview_data():
    record = _record()
    settings = _settings(record["settings"])
    manifest = {}
    if config.FEATURE_SANDBOX:
        try:
            manifest = json.loads(_read_generation(Path(config.SANDBOX_PUBLIC_BUNDLE_DIR).absolute(), "data/manifest.json"))
        except FileNotFoundError:
            pass
    salt_val = str(record.get("_auth_salt") or "")
    master_key = (
        derive_personal_room_key(salt_val, str(config.MASTER_QQ))
        if (config.FEATURE_SANDBOX and len(salt_val) >= 32 and getattr(config, "MASTER_QQ", ""))
        else ""
    )
    return {
        "feature_enabled": bool(config.FEATURE_SANDBOX),
        "settings": settings,
        "passphrase_set": bool(settings.get(_PREFIX + "passphrase")),
        "master_room_key": master_key,
        "state": {k: record[k] for k in _initial_state()},
        "bundle_exists": bool(manifest),
        "manifest": manifest,
        "preview": _command(settings)[0],
    }
