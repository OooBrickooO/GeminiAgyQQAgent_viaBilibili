"""当前角色的小屋管理与独立的公开预览接口。"""
import base64
import json
import re
import subprocess
from collections.abc import Callable
from pathlib import PurePosixPath

import config


def sandbox_error(message: str, *, public: bool = False, feature_enabled: bool = False) -> dict:
    data = {"public_room": {}} if public else {"state": {}, "public_preview": {}, "unseen_count": 0}
    return {"success": False, "feature_enabled": feature_enabled, **data, "message": str(message)}


def get_sandbox_overview() -> dict:
    if not config.FEATURE_SANDBOX:
        return {**sandbox_error(""), "success": True}
    from social.sandbox_room import get_room_overview_data
    try:
        return {**get_room_overview_data(), "success": True, "message": ""}
    except (ValueError, TypeError, OSError) as exc:
        return sandbox_error(str(exc), feature_enabled=True)


def get_sandbox_public_snapshot() -> dict:
    if not config.FEATURE_SANDBOX:
        return {**sandbox_error("", public=True), "success": True}
    from social.sandbox_room import export_public_room_snapshot
    try:
        return {"success": True, "feature_enabled": True,
                "public_room": export_public_room_snapshot(), "message": ""}
    except Exception:
        # 公开接口的错误响应也不能携带房间内容或本地路径。
        return sandbox_error("公开小屋暂时不可用", public=True, feature_enabled=True)


def manage_sandbox_api(action: str = "", **params) -> dict:
    if not config.FEATURE_SANDBOX:
        return sandbox_error("当前角色未开启小屋")
    from social import sandbox_room as room
    actions: dict[str, Callable[..., object]] = {
        "settings": room.update_sandbox_settings,
        "set_scene": room.set_room_scene,
        "add_note": room.add_whiteboard_note,
        "delete_note": room.delete_whiteboard_note,
        "add_pin": room.add_pinboard_item,
        "delete_pin": room.delete_pinboard_item,
        "add_notebook": room.add_notebook_entry,
        "update_notebook": room.update_notebook_entry,
        "delete_notebook": room.delete_notebook_entry,
        "water_plant": room.water_room_plant,
        "add_decor": room.add_decor_item,
        "delete_decor": room.delete_decor_item,
        "set_visibility": room.set_item_visibility,
        "mark_all_seen": room.mark_all_room_items_seen,
        "ambient_tick": room.maybe_run_ambient_room_life,
    }
    action = str(action).strip().lower()
    message = "操作已完成"
    try:
        if action not in actions:
            raise ValueError(f"不支持的小屋操作 {action!r}")
        if action == "settings":
            nested = params.pop("settings", {})
            if not isinstance(nested, dict):
                raise ValueError("settings 应为 JSON 对象")
            params = {**nested, **params}
        if "id" in params:
            id_fields = {"delete_note": "note_id", "delete_pin": "pin_id", "delete_decor": "decor_id",
                         "delete_notebook": "nb_id", "update_notebook": "nb_id", "set_visibility": "item_id"}
            if action in id_fields:
                params[id_fields[action]] = params.pop("id")
        if action == "water_plant":
            params.setdefault("actor_uid", str(config.MASTER_QQ))
            params.setdefault("actor_name", "主人")
        if action == "ambient_tick":
            params.setdefault("force", True)
        result = actions[action](**params)
        if action == "ambient_tick" and result is None:
            message = "本次没有新的小屋活动"
    except (KeyError, ValueError, TypeError, OSError, OverflowError) as exc:
        return {**get_sandbox_overview(), "success": False, "message": str(exc)}
    overview = get_sandbox_overview()
    if overview["success"]:
        overview["message"] = message
    return overview


def studio_error(message: str, *, public: bool = False, manage: bool = False,
                 feature_enabled: bool = False) -> dict:
    fields: dict = ({"public_studio": {"artifacts": []}} if public else
                    {"settings": {}, "stats": {}, "guest_usage": {}, "artifacts": [], "runtime": {}})
    if manage:
        fields["result"] = None
    return {"success": False, "feature_enabled": feature_enabled, **fields, "message": message}


def get_sandbox_studio_overview() -> dict:
    if not config.FEATURE_SANDBOX:
        return {**studio_error(""), "success": True}
    from social.sandbox_studio import get_studio_overview_data
    try:
        return {**get_studio_overview_data(), "success": True, "message": ""}
    except (ValueError, OSError, TypeError) as exc:
        return studio_error(str(exc), feature_enabled=True)


def get_sandbox_studio_public_snapshot() -> dict:
    if not config.FEATURE_SANDBOX:
        return {**studio_error("", public=True), "success": True}
    from social.sandbox_studio import export_public_studio_snapshot
    try:
        return {"success": True, "feature_enabled": True,
                "public_studio": export_public_studio_snapshot(), "message": ""}
    except Exception:
        return studio_error("公开工坊暂时不可用", public=True, feature_enabled=True)


def _studio_flag(value) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1"):
        return True
    if text in ("false", "0"):
        return False
    raise ValueError("布尔参数应为 true 或 false")


def manage_sandbox_studio_api(action: str = "", **params) -> dict:
    if not config.FEATURE_SANDBOX:
        return studio_error("当前角色未开启工坊", manage=True)
    from social import sandbox_studio as studio
    actions = {
        "settings": studio.update_studio_settings,
        "create_card": studio.render_studio_card,
        "run_python": studio.run_studio_python,
        "create_web_toy": studio.create_studio_web_toy,
        "pin_to_room": studio.pin_artifact_to_room,
        "set_visibility": studio.set_artifact_visibility,
        "delete_artifact": studio.delete_studio_artifact,
        "probe_runtime": studio.probe_studio_runtime,
    }
    try:
        action = str(action).strip().lower()
        if action not in actions:
            raise ValueError("未知的工坊操作")
        if action == "settings":
            nested = params.pop("settings", {})
            if isinstance(nested, str):
                nested = json.loads(nested)
            if not isinstance(nested, dict):
                raise ValueError("settings 应为 JSON 对象")
            params = {**nested, **params}
        if any(key in params for key in ("author_name", "author_uid", "author_role", "actor_uid",
                                         "actor_name", "user_id", "sender_id", "is_master")):
            raise ValueError("管理请求不能指定调用者身份")
        if action in ("pin_to_room", "set_visibility", "delete_artifact") and "id" in params:
            params["artifact_id"] = params.pop("id")
        for key in ("pinned", "save_script", "studio_enabled"):
            if key in params:
                params[key] = _studio_flag(params[key])
        if action == "create_card":
            for key in ("items", "labels", "values", "scores"):
                if isinstance(params.get(key), str):
                    params[key] = json.loads(params[key])
        result = actions[action](**params)
    except (KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError) as exc:
        return {**get_sandbox_studio_overview(), "success": False, "result": None, "message": str(exc)}
    overview = get_sandbox_studio_overview()
    if action == "run_python" and not result["success"]:
        return {**overview, "success": False, "result": result, "message": "运行超时" if result["timed_out"] else "运行失败"}
    return {**overview, "result": result}


def get_sandbox_artifact_payload(artifact_id: str = "", public_only: bool = False) -> dict:
    unavailable = {"success": False, "mime_type": "", "content_b64": "", "filename": "",
                   "is_web_toy": False, "visibility": "", "error": "作品不存在"}
    if (not config.FEATURE_SANDBOX or not isinstance(artifact_id, str)
            or not re.fullmatch(r"[0-9a-f]{32}", artifact_id)):
        return unavailable
    from social.sandbox_studio import read_artifact_payload
    try:
        content, mime, meta = read_artifact_payload(artifact_id, public_only=_studio_flag(public_only))
        return {"success": True, "mime_type": mime, "content_b64": base64.b64encode(content).decode("ascii"),
                "filename": PurePosixPath(meta["rel_path"]).name, "is_web_toy": meta["kind"] == "web_toy",
                "visibility": meta["visibility"], "error": ""}
    except (ValueError, OSError, KeyError, TypeError):
        return unavailable


def showcase_error(message: str, *, manage: bool = False, feature_enabled: bool = False) -> dict:
    response = {"success": False, "feature_enabled": feature_enabled, "settings": {},
                "passphrase_set": False, "master_room_key": "", "state": {},
                "bundle_exists": False, "manifest": {}, "preview": {}, "message": message}
    if manage:
        response["result"] = None
    return response


def get_sandbox_showcase_overview() -> dict:
    if not config.FEATURE_SANDBOX:
        return {**showcase_error(""), "success": True}
    from social.sandbox_showcase import get_showcase_overview_data
    try:
        return {**get_showcase_overview_data(), "success": True, "message": ""}
    except (ValueError, OSError, TypeError) as exc:
        return showcase_error(str(exc), feature_enabled=config.FEATURE_SANDBOX)


def manage_sandbox_showcase_api(action: str = "", **params) -> dict:
    if not config.FEATURE_SANDBOX:
        return showcase_error("当前角色未开启小屋", manage=True)
    from social import sandbox_showcase as showcase

    action = str(action).strip().lower()
    try:
        if action == "settings":
            nested = params.pop("settings", {})
            if isinstance(nested, str):
                nested = json.loads(nested)
            if not isinstance(nested, dict):
                raise ValueError("settings 应为 JSON 对象")
            result = showcase.update_showcase_settings(**{**nested, **params})
        elif action == "push_now":
            if params.keys() - {"force", "dry_run"}:
                raise ValueError("push_now 仅接受 force 和 dry_run")
            result = showcase.push_public_showcase_bundle(
                force=_studio_flag(params.get("force", False)),
                dry_run=_studio_flag(params.get("dry_run", False)),
            )
        elif action == "pull_inbox":
            if params.keys() - {"dry_run"}:
                raise ValueError("pull_inbox 仅接受 dry_run")
            result = showcase.pull_public_showcase_inbox(
                dry_run=_studio_flag(params.get("dry_run", False)),
            )
        elif action == "get_master_key" and not params:
            result = showcase.issue_personal_room_key(str(config.MASTER_QQ))
        elif action == "rotate_keys" and not params:
            result = showcase.rotate_showcase_auth_salt()
        elif action == "export_now" and not params:
            result = showcase.export_public_showcase_bundle()
        elif action == "preview_command" and not params:
            result = showcase.build_showcase_push_preview()
        else:
            raise ValueError("未知的展馆操作或多余参数")
    except (TypeError, ValueError, OSError, RuntimeError, OverflowError, subprocess.SubprocessError) as exc:
        return {**get_sandbox_showcase_overview(), "success": False, "result": None, "message": str(exc)}
    return {**get_sandbox_showcase_overview(), "result": result}


def get_sandbox_showcase_file_payload(rel_path: str = "index.html") -> dict:
    missing = {"success": False, "mime_type": "", "content_b64": "", "is_web_toy": False,
               "is_data_json": False, "error": "展馆文件不存在"}
    if not config.FEATURE_SANDBOX:
        return missing
    from social.sandbox_showcase import read_showcase_bundle_file
    try:
        data = read_showcase_bundle_file(rel_path)
        return {"success": True, "mime_type": data["mime_type"],
                "content_b64": base64.b64encode(data["content_bytes"]).decode("ascii"),
                "is_web_toy": data["is_web_toy"], "is_data_json": data["is_data_json"], "error": ""}
    except (ValueError, OSError, TypeError):
        return missing
