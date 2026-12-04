"""弥的离线工坊。运行目录按次隔离，索引事务负责权限、频控和作品发布。"""
from contextlib import contextmanager
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
import unicodedata
from urllib.parse import unquote
from uuid import uuid4

import config
from social import sandbox_room as room
from social.sandbox_storage import save_bytes, save_json, state_lock
from social.sandbox_studio_runtime import (
    PARTITIONS, BwrapSandboxRuntime, RestrictedSubprocessRuntime, SandboxRuntime,
    _check_links, probe_studio_runtime as _probe, select_studio_runtime, workspace_path,
)
from social.sandbox_studio_cards import render_card_in_run


_lock = threading.Lock()
_ID = re.compile(r"[0-9a-f]{32}")
_FORMATS = {
    "artwork": ("artworks", ".png", "image/png"),
    "web_toy": ("web_toys", ".html", "text/html"),
    "script": ("scripts", ".py", "text/plain"),
}
_FIELDS = ("id", "kind", "title", "caption", "rel_path", "mime_type", "size_bytes", "visibility",
           "author_name", "author_uid", "author_role", "template", "pinned_to_room", "created_at")
_BOUNDS = {
    "studio_timeout_sec": (5, 30), "studio_guest_timeout_sec": (5, 20),
    "studio_memory_mb": (64, 512), "studio_max_processes": (4, 64),
    "studio_max_output_bytes": (1, None), "studio_max_artifacts": (1, None),
    "studio_guest_daily_limit": (0, None), "studio_guest_cooldown_sec": (0, None),
}


def _settings(overrides=None):
    values = {k: v for k, v in config.SANDBOX_CFG.items() if k.startswith("studio_")}
    if overrides:
        values.update(overrides)
    settings = {"studio_enabled": room._flag(values["studio_enabled"]),
                "studio_runtime": room._choice(values["studio_runtime"],
                                               ("auto", "bwrap", "subprocess_restricted"))}
    for key, (low, high) in _BOUNDS.items():
        settings[key] = room._number(values[key], low, high if high is not None else float("inf"), integer=True)
    return settings


def _empty():
    return {"settings": _settings(), "stats": {"blocked_count": 0, "total_runs": 0, "guest_runs": 0},
            "guest_usage": {}, "artifacts": []}


def _rel_path(kind, aid):
    folder, suffix, _ = _FORMATS[kind]
    return f"{folder}/{aid}{suffix}"


def _read():
    state = _empty()
    if not config.FEATURE_SANDBOX:
        return state
    _check_links(Path(config.SANDBOX_STUDIO_INDEX_FILE).absolute())
    try:
        with open(config.SANDBOX_STUDIO_INDEX_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        state["settings"] = _settings(raw["settings"])
        if isinstance(raw.get("last_daily_toy"), str):
            state["last_daily_toy"] = raw["last_daily_toy"]
        state["stats"] = {key: int(room._number(raw["stats"][key], 0, float("inf"), integer=True))
                          for key in state["stats"]}
        state["guest_usage"] = {
            uid: {"last_at": room._number(row["last_at"], 0, float("inf")), "date": str(row["date"]),
                  "count": int(room._number(row["count"], 0, float("inf"), integer=True))}
            for uid, row in raw["guest_usage"].items()
        }
        for row in raw["artifacts"]:
            aid, kind = row["id"], row["kind"]
            if not _ID.fullmatch(aid) or row["rel_path"] != _rel_path(kind, aid):
                raise ValueError("作品路径无效")
            record = {k: row[k] for k in _FIELDS}
            if "tags" in row:
                record["tags"] = _toy_tags(row["tags"])
            record["mime_type"] = _FORMATS[kind][2]
            for key, limit in (("title", 160), ("caption", 500), ("author_name", 64),
                               ("author_uid", 64), ("author_role", 32), ("template", 32)):
                record[key] = room._text(record[key], limit, required=key in ("title", "author_name"))
            record["size_bytes"] = int(room._number(record["size_bytes"], 0, float("inf"), integer=True))
            record["created_at"] = room._number(record["created_at"], 0, float("inf"))
            record["pinned_to_room"] = room._flag(record["pinned_to_room"])
            record["content_sensitive"] = room._flag(row.get("content_sensitive", kind == "script"))
            record["visibility"] = _scope(record, row.get("visibility", "master_only"))
            state["artifacts"].append(record)
        return state
    except (FileNotFoundError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        # Reads never repair on disk. The next successful transaction replaces corrupt JSON.
        return _empty()


def _save(state):
    save_json(config.SANDBOX_STUDIO_INDEX_FILE, state)


def _enabled(state):
    return bool(config.FEATURE_SANDBOX and state["settings"]["studio_enabled"])


def is_studio_enabled():
    return config.FEATURE_SANDBOX and _enabled(_read())


class _Denied(ValueError):
    pass


@contextmanager
def _transaction(*, settings=False):
    if not config.FEATURE_SANDBOX or (not settings and not is_studio_enabled()):
        raise ValueError("当前角色的工坊已关闭")
    index = Path(config.SANDBOX_STUDIO_INDEX_FILE).absolute()
    _check_links(index)
    _check_links(index.with_name(index.name + ".lock"))
    with state_lock(index, _lock):
        state = _read()
        if not settings and not _enabled(state):
            raise ValueError("工坊已关闭")
        try:
            yield state
        except _Denied:
            # Save only the counter, never an unfinished business mutation.
            old = _read()
            old["stats"]["blocked_count"] += 1
            _save(old)
            raise


def record_blocked_studio_attempt():
    if is_studio_enabled():
        with _transaction() as state:
            state["stats"]["blocked_count"] += 1
            _save(state)


def _author(uid, name="", *, owner=False):
    uid = str(config.MASTER_QQ if uid is None else uid).strip()
    allowed, role, label, full = room.evaluate_room_authority(uid)
    if not allowed or (owner and not full):
        raise _Denied("此操作仅限主人" if owner else "未达熟人门槛")
    return {"author_uid": uid, "author_name": room._text(name or label, 64, True),
            "author_role": "friend" if role == "acquaintance_plus" else role}, full


def _scope(fields, requested):
    room._choice(requested, ("public", "master_only"))
    if fields.get("kind") == "script" or fields.get("content_sensitive"):
        return "master_only"
    return room._visibility({k: fields.get(k, "") for k in ("title", "caption", "author_name")}, requested)


def _sensitive(text):
    normalized = unicodedata.normalize("NFKC", unescape(unquote(text)))
    return bool(room._PRIVATE.search(normalized) or room._PRIVATE.search(re.sub(r"\s+", "", normalized))
                or room._CREDENTIAL.search(normalized))


def _record(row):
    record = {key: row[key] for key in _FIELDS}
    if "tags" in row:
        record["tags"] = list(row["tags"])
    return record


def probe_studio_runtime():
    return _probe(_read()["settings"])


def get_studio_overview_data():
    state = _read()
    return {**state, "feature_enabled": bool(config.FEATURE_SANDBOX),
            "artifacts": [_record(row) for row in state["artifacts"]],
            "runtime": _probe(state["settings"]) if config.FEATURE_SANDBOX else {}}


def export_public_studio_snapshot():
    state = _read()
    rows = []
    if _enabled(state):
        for item in state["artifacts"]:
            if item["visibility"] == "public" and item["kind"] != "script":
                row = {k: item[k] for k in _FIELDS if k not in ("author_uid", "rel_path")}
                if "tags" in item:
                    row["tags"] = list(item["tags"])
                row["author_name"] = re.sub(r"(?<!\d)[0-9]{5,20}(?!\d)", "访客", row["author_name"])
                rows.append(row)
    return {"artifacts": rows}


def update_studio_settings(*, author_uid=None, **settings):
    with _transaction(settings=True) as state:
        _author(author_uid, owner=True)
        if settings.keys() - state["settings"].keys():
            raise ValueError("未知的工坊设置")
        state["settings"] = _settings({**state["settings"], **settings})
        _save(state)
        return state["settings"]


def _reserve(uid, name, title, caption, visibility, *, sensitive, owner, public_only=False):
    with _transaction() as state:
        author, full = _author(uid, name, owner=owner)
        fields = {**author, "title": room._text(title, 160, True), "caption": room._text(caption, 500),
                  "content_sensitive": sensitive}
        fields["visibility"] = _scope(fields, visibility)
        if (public_only or not full) and fields["visibility"] != "public":
            raise _Denied("群聊和访客只能创作公开内容")
        settings = state["settings"]
        if len(state["artifacts"]) >= settings["studio_max_artifacts"]:
            raise ValueError("作品柜已满")
        if not full:
            now = time.time()
            today = datetime.fromtimestamp(now, room._BEIJING).date().isoformat()
            usage = state["guest_usage"]
            limit, cooldown = settings["studio_guest_daily_limit"], settings["studio_guest_cooldown_sec"]
            uid = author["author_uid"]
            previous = usage.get(uid, {})
            count = previous["count"] if previous.get("date") == today else 0
            if count >= limit or (previous and now - previous["last_at"] < cooldown):
                raise _Denied("今日次数已用完或仍在冷却")
            state["guest_usage"] = {k: v for k, v in usage.items()
                                    if v["date"] == today or now - v["last_at"] < cooldown}
            state["guest_usage"][uid] = {"date": today, "count": count + 1, "last_at": now}
            state["stats"]["guest_runs"] += 1
        state["stats"]["total_runs"] += 1
        _save(state)
        return settings, fields, not full


def _path(rel_path):
    return workspace_path(config.SANDBOX_WORKSPACE_DIR, rel_path)


def _ensure_workspace():
    for part in PARTITIONS:
        _path(part).mkdir(parents=True, exist_ok=True)


@contextmanager
def _run_dir():
    _ensure_workspace()
    with tempfile.TemporaryDirectory(prefix=".run-", dir=_path("notebooks")) as path:
        yield Path(path)


def _file_bytes(path, cap):
    # Reject reparse points, hard links, pipes and devices before opening run output.
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("作品必须是普通文件")
    if info.st_size > cap:
        raise ValueError("作品超出大小上限")
    with path.open("rb") as f:
        data = f.read(info.st_size + 1)
    if len(data) != info.st_size:
        raise ValueError("作品大小已改变")
    return data


def _png(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("无效的 PNG 作品")
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data), formats=("PNG",)) as image:
            image.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("PNG 校验失败") from exc
    return data


_UNSAFE_JS = re.compile(r"\b(?:fetch\s*\(|XMLHttpRequest\b|WebSocket\b|(?:navigator\s*\.\s*sendBeacon|"
                        r"document\s*\.\s*cookie|window\s*\.\s*(?:parent|top))\b)", re.I)
_REMOTE = re.compile(r"(?:https?|ftp|file|wss?):\s*//|(?:url\(\s*['\"]?|@import\s*['\"])//", re.I)


class _ToyParser(HTMLParser):
    def handle_starttag(self, tag, attrs):
        if tag in {"iframe", "frame", "object", "embed", "base", "form", "portal", "applet"}:
            raise ValueError("网页含外部嵌入或表单")
        for key, value in attrs:
            value = (value or "").strip()
            if tag == "meta" and key == "http-equiv":
                raise ValueError("网页不允许 HTTP 跳转或策略覆盖")
            if key in {"href", "xlink:href", "src", "srcset", "action", "formaction", "poster", "background", "ping"}:
                if value.startswith("#") or (tag == "img" and key == "src" and
                                             re.match(r"data:image/(?:png|gif|jpeg|webp);base64,", value, re.I)):
                    continue
                raise ValueError("网页资源必须内联")


class _GeneratedToyParser(_ToyParser):
    """生成协议要求显式闭合标签，旧的手写 HTML 片段仍按原规则接收。"""
    _void = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self):
        super().__init__()
        self.stack = []

    @staticmethod
    def _check_css(css):
        if re.search(r"@import\b|url\((?!\s*['\"]?(?:#|data:image/(?:png|gif|jpeg|webp);base64,))", css, re.I):
            raise ValueError("生成作品的样式含外部资源")

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        for key, value in attrs:
            if key == "style":
                self._check_css(value or "")
        if tag not in self._void:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self._void:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            raise ValueError("生成作品的 HTML 标签不配对")

    def handle_data(self, data):
        if self.stack and self.stack[-1] == "style":
            self._check_css(data)

    def close(self):
        super().close()
        if self.stack:
            raise ValueError("生成作品的 HTML 标签未闭合")


def _toy(html, cap, *, generated=False):
    if not isinstance(html, str) or not html.strip() or len(html) > cap or "\x00" in html:
        raise ValueError("网页为空、过大或包含空字符")
    data = html.encode("utf-8")
    normalized = unicodedata.normalize("NFKC", unescape(html))
    if len(data) > cap or _UNSAFE_JS.search(normalized) or _REMOTE.search(normalized):
        raise ValueError("网页过大或含外部资源、网络或越界访问")
    parser = _GeneratedToyParser() if generated else _ToyParser()
    parser.feed(html)
    parser.close()
    return data


def _today():
    return datetime.now(room._BEIJING).date().isoformat()


def showcase_generation_limit(*, daily=False):
    """生成前检查工坊容量。每日限额在发布事务内再检查一次。"""
    state = _read()
    if not _enabled(state) or len(state["artifacts"]) >= state["settings"]["studio_max_artifacts"]:
        return 0
    if daily and state.get("last_daily_toy") == _today():
        return 0
    return state["settings"]["studio_max_output_bytes"]


def _publish(outputs, fields, template="", *, daily=False):
    with _transaction() as state:
        if daily:
            today = _today()
            if state.get("last_daily_toy") == today:
                raise ValueError("今天已自动创作过作品")
            state["last_daily_toy"] = today
        settings = state["settings"]
        if len(state["artifacts"]) + len(outputs) > settings["studio_max_artifacts"]:
            raise ValueError("作品柜空间不足")
        created, files = [], []
        try:
            if outputs:
                _ensure_workspace()
            for kind, data, sensitive in outputs:
                if len(data) > settings["studio_max_output_bytes"]:
                    raise ValueError("作品超出大小上限")
                aid = uuid4().hex
                rel_path = _rel_path(kind, aid)
                path = _path(rel_path)
                if path.exists():
                    raise FileExistsError("作品编号已存在")
                save_bytes(path, data)
                files.append(path)
                row = {**fields, "id": aid, "kind": kind, "rel_path": rel_path, "mime_type": _FORMATS[kind][2],
                       "size_bytes": len(data), "pinned_to_room": False, "template": template,
                       "created_at": time.time(), "content_sensitive": fields["content_sensitive"] or sensitive}
                row["visibility"] = _scope(row, fields["visibility"])
                state["artifacts"].append(row)
                created.append(_record(row))
            if outputs:
                _save(state)
        except BaseException:
            for path in files:
                path.unlink(missing_ok=True)
            raise
        return created


def render_studio_card(title="", caption="", *, template="card", theme="neon_dark", text="", items=None,
                       chart_type="bar", labels=None, values=None, visibility="public", author_uid=None,
                       author_name="", public_only=False):
    if labels is not None or values is not None:
        if (items is not None or not isinstance(labels, list) or not isinstance(values, list)
                or len(labels) != len(values)):
            raise ValueError("labels 和 values 须为等长数组")
        items = [{"label": label, "value": value} for label, value in zip(labels, values)]
    text = room._text(text, 1200)
    if items is not None:
        if not isinstance(items, list) or len(items) > 8:
            raise ValueError("模板最多容纳八个数据项")
        for item in items:
            for value in item.values() if isinstance(item, dict) else (item,):
                if isinstance(value, str):
                    room._text(value, 160)
    sensitive = _sensitive(text + " " + json.dumps(items, ensure_ascii=False, allow_nan=False))
    settings, fields, guest = _reserve(author_uid, author_name, title or "工坊作品", caption, visibility,
                                        sensitive=sensitive, owner=False, public_only=public_only)
    with _run_dir() as run:
        result = render_card_in_run(select_studio_runtime(settings), run, template=template, theme=theme,
                                    title=fields["title"], caption=fields["caption"], text=text, items=items,
                                    chart_type=chart_type, guest=guest)
        if not result["success"]:
            raise ValueError("模板绘制失败：" + str(result.get("error") or result["stderr"])[-500:])
        data = _png(_file_bytes(run / "card.png", settings["studio_max_output_bytes"]))
    return _publish([("artwork", data, False)], fields, template)[0]


def _toy_tags(tags):
    if not isinstance(tags, list) or len(tags) > 8:
        raise ValueError("作品标签最多八个")
    return [room._text(tag, 32, True) for tag in tags]


def validate_generated_web_toy(draft, cap, *, public):
    """云端和本地生成结果使用相同的大小、内容及展示策略。"""
    if not isinstance(draft, dict) or draft.keys() != {"title", "summary", "kind", "html_code", "tags"}:
        raise ValueError("作品 JSON 字段不完整")
    if draft["kind"] != "web_toy":
        raise ValueError("作品类型无效")
    title = room._text(draft["title"], 160, True)
    caption = room._text(draft["summary"], 500, True)
    tags = _toy_tags(draft["tags"])
    html = draft["html_code"]
    _toy(html, cap, generated=True)
    if not re.fullmatch(r"\s*<!doctype\s+html\s*>\s*<html\b[^>]*>.*</html\s*>\s*", html, re.I | re.S):
        raise ValueError("请返回完整的 HTML5 文档")
    if public and any(_sensitive(value) for value in (title, caption, *tags, html)):
        raise ValueError("作品未通过公开内容检查")
    return dict(title=title, caption=caption, html_content=html, tags=tags)


def create_studio_web_toy(title, html_content, caption="", visibility="public", *, author_uid=None, author_name="",
                          tags=None, daily=False):
    labels = None if tags is None else _toy_tags(tags)
    settings, fields, _ = _reserve(author_uid, author_name, title, caption, visibility,
                                   sensitive=bool(labels and any(map(_sensitive, labels))), owner=True)
    if labels is not None:
        fields["tags"] = labels
    data = _toy(html_content, settings["studio_max_output_bytes"])
    return _publish([("web_toy", data, _sensitive(html_content))], fields, daily=daily)[0]


def _outputs(run, settings):
    cap = settings["studio_max_output_bytes"]
    outputs = []
    examined = 0
    dirs = [run]
    while dirs:
        for path in dirs.pop().iterdir():
            examined += 1
            if examined > 4096:
                raise ValueError("运行产生的文件过多")
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("运行产物中不允许链接")
            if stat.S_ISDIR(info.st_mode):
                dirs.append(path)
                continue
            suffix = path.suffix.lower()
            if suffix not in (".png", ".html"):
                continue
            if len(outputs) >= settings["studio_max_artifacts"]:
                raise ValueError("运行产生的作品过多")
            data = _file_bytes(path, cap)
            if suffix == ".png":
                outputs.append(("artwork", _png(data), False))
            else:
                html = data.decode("utf-8")
                outputs.append(("web_toy", _toy(html, cap), _sensitive(html)))
    return outputs


def run_studio_python(code, title="", caption="", visibility="public", save_script=False, *,
                      author_uid=None, author_name=""):
    settings, fields, _ = _reserve(author_uid, author_name, title or "Python 作品", caption, visibility,
                                   sensitive=False, owner=True)
    cap = settings["studio_max_output_bytes"]
    if not isinstance(code, str) or not code.strip() or len(code.encode("utf-8")) > cap:
        raise ValueError("代码为空或过大")
    fields["content_sensitive"] = _sensitive(code)
    save_script = room._flag(save_script)
    with _run_dir() as run:
        result = select_studio_runtime(settings).run(code, run)
        result["artifacts"] = []
        if result["success"]:
            try:
                outputs = _outputs(run, settings)
                if save_script:
                    outputs.append(("script", code.encode("utf-8"), True))
                result["artifacts"] = _publish(outputs, fields)
            except (ValueError, OSError) as exc:
                result.update(success=False, error=str(exc))
        return result


def _find(state, aid, public_only=False):
    if isinstance(aid, str) and _ID.fullmatch(aid):
        for row in state["artifacts"]:
            if row["id"] == aid and (not public_only or row["visibility"] == "public"):
                return row
    raise ValueError("作品不存在")


def read_artifact_payload(artifact_id, public_only=False):
    state = _read()
    if not _enabled(state):
        raise ValueError("作品不存在")
    row = _find(state, artifact_id, room._flag(public_only))
    data = _file_bytes(_path(row["rel_path"]), state["settings"]["studio_max_output_bytes"])
    if len(data) != row["size_bytes"]:
        raise ValueError("作品大小已改变")
    return data, row["mime_type"], _record(row)


def pin_artifact_to_room(artifact_id, pinned=False, visibility=None, *, author_uid=None):
    with _transaction() as state:
        _author(author_uid, owner=True)
        row = _find(state, artifact_id)
        if row["kind"] not in ("artwork", "web_toy"):
            raise ValueError("只有图画和网页玩具可以陈列")
        if visibility is not None:
            row["visibility"] = _scope(row, visibility)
        room.sync_studio_entry(row, create=True, pinned=room._flag(pinned))
        row["pinned_to_room"] = True
        _save(state)
        return _record(row)


def set_artifact_visibility(artifact_id, visibility, *, author_uid=None):
    with _transaction() as state:
        _author(author_uid, owner=True)
        row = _find(state, artifact_id)
        row["visibility"] = _scope(row, visibility)
        if row["pinned_to_room"]:
            row["pinned_to_room"] = room.sync_studio_entry(row)
        _save(state)
        return _record(row)


def delete_studio_artifact(artifact_id, *, author_uid=None):
    with _transaction() as state:
        _author(author_uid, owner=True)
        row = _find(state, artifact_id)
        path = _path(row["rel_path"])
        # Leave the record discoverable if an open Windows file prevents deletion.
        # Missing bytes are accepted on retry after an interrupted index commit.
        path.unlink(missing_ok=True)
        if row["pinned_to_room"]:
            room.sync_studio_entry(row, remove=True)
        state["artifacts"].remove(row)
        _save(state)
        return _record(row)
