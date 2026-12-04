"""星见弥小屋和工坊的 MCP 边界。调用者身份由宿主进程提供。"""
import asyncio
import base64
import json
import os
import re

import config


async def sandbox_room_impl(
    action: str, *, text: str = "", title: str = "", caption: str = "",
    image_url: str = "", source_type: str = "chat", visibility: str = "public",
    author_name: str = "", color: str = "pink", activity: str | None = None,
    activity_text: str | None = None, lighting: str | None = None, weather: str | None = None,
    bgm_title: str | None = None, bgm_artist: str | None = None,
    content: str = "", category: str = "diary", name: str = "", emoji: str = "🎁",
    placement: str = "shelf", note: str = "", collection: str = "", item_id: str = "",
) -> str:
    if not config.FEATURE_SANDBOX:
        return "拒绝：当前角色未开启小屋。"
    from social import sandbox_room as room

    action = str(action).strip().lower()
    shared_actions = {"inspect", "water_plant", "write_note", "pin_item"}
    owner_actions = {"set_scene", "write_notebook", "add_decor", "delete_item"}
    if action not in shared_actions | owner_actions:
        return "错误：未知的小屋操作。"
    uid = os.environ.get("AGY_CALLER_ID", "").strip()
    try:
        if not room.is_room_enabled():
            return "拒绝：小屋已暂停。"
        allowed, role, label, full_write = room.evaluate_room_authority(uid)
        if not allowed:
            if action != "inspect":
                room.record_blocked_room_attempt()
            return f"拒绝：{label}，无法进入小屋。"
        if action in owner_actions and not full_write:
            return "拒绝：只有主人可以管理场景、手账和摆件或删除物品。"
        if action == "inspect":
            from social.sandbox_showcase import get_showcase_settings

            if full_write and os.environ.get("QQ_LOCKED_TARGET_TYPE") != "group":
                overview = room.get_room_overview_data()
                summary = {**overview["state"], "unseen_count": overview["unseen_count"]}
            else:
                summary = room.export_public_room_snapshot()
            public_url = get_showcase_settings()["public_showcase_public_url"]
            if public_url:
                summary["public_url"] = public_url
            return json.dumps(summary, ensure_ascii=False, separators=(",", ":"))

        display_name = author_name or label
        author_role = "friend" if role == "acquaintance_plus" else role
        scope = visibility if full_write else "public"
        if action == "water_plant":
            room.water_room_plant(actor_uid=uid, actor_name=display_name)
        elif action == "write_note":
            room.add_whiteboard_note(text=text, author_name=display_name, author_uid=uid,
                                     author_role=author_role, color=color, visibility=scope)
        elif action == "pin_item":
            room.add_pinboard_item(title=title, caption=caption, image_url=image_url,
                                   source_type=source_type, author_name=display_name,
                                   author_uid=uid, author_role=author_role, visibility=scope)
        elif action == "set_scene":
            room.set_room_scene(activity=activity, activity_text=activity_text, lighting=lighting,
                                weather=weather, bgm_title=bgm_title, bgm_artist=bgm_artist)
        elif action == "write_notebook":
            room.add_notebook_entry(title=title, content=content, category=category, visibility=scope)
        elif action == "add_decor":
            room.add_decor_item(name=name, emoji=emoji, placement=placement, from_name=display_name,
                                note=note, visibility=scope)
        elif action == "delete_item":
            delete = {
                "whiteboard": room.delete_whiteboard_note,
                "pinboard": room.delete_pinboard_item,
                "notebooks": room.delete_notebook_entry,
                "decor": room.delete_decor_item,
            }.get(collection)
            if delete is None:
                return "错误：请选择 whiteboard、pinboard、notebooks 或 decor。"
            delete(item_id)
        return "已完成小屋操作。"
    except (ValueError, TypeError, OSError) as exc:
        return f"拒绝：{exc}"


def _studio_channel_matches(uid, channel, target):
    if channel == "group":
        return bool(re.fullmatch(r"[1-9][0-9]{0,19}", target))
    if channel == "private":
        expected = str(config.MASTER_QQ) if uid == "system" else uid
        return bool(re.fullmatch(r"[1-9][0-9]{0,19}", target)) and target == expected
    if channel == "deskpet":
        return uid in (str(config.MASTER_QQ), "system") and target == str(config.MASTER_QQ)
    return uid == "system" and channel in ("", "none") and not target


async def _send_studio_png(artifact_id, channel, target, public_only):
    from social.sandbox_studio import read_artifact_payload
    from tools.message_tools import send_group_msg_impl, send_private_msg_impl

    content, mime, record = await asyncio.to_thread(
        read_artifact_payload, artifact_id, public_only=public_only,
    )
    if record["kind"] != "artwork" or mime != "image/png" or not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("只能发送 PNG 画作")
    message = "[CQ:image,file=base64://" + base64.b64encode(content).decode("ascii") + "]"
    sender = send_group_msg_impl if channel == "group" else send_private_msg_impl
    return await sender(int(target), message, auto_split=False)


async def sandbox_studio_impl(
    action: str, *, title: str = "", caption: str = "", template: str = "card",
    theme: str = "neon_dark", text: str = "", items: list[dict] | None = None,
    labels: list[str] | None = None, values: list[float] | None = None,
    chart_type: str = "bar", code: str = "", html_content: str = "",
    visibility: str | None = None, author_name: str = "", artifact_id: str = "",
    save_script: bool = False, pinned: bool = False, send_to_chat: bool = False,
) -> str:
    if not config.FEATURE_SANDBOX:
        return "拒绝：当前角色未开启工坊。"
    from social import sandbox_room, sandbox_studio as studio

    action = action.strip().lower()
    inspect = action in ("status", "list_artifacts")
    owner_actions = ("run_python", "create_web_toy", "generate_web_toy", "pin_to_room", "delete_artifact")
    if not inspect and action not in ("create_card", "send_artifact", *owner_actions):
        return "错误：未知的工坊操作。"
    uid = os.environ.get("AGY_CALLER_ID", "").strip()
    channel = os.environ.get("QQ_LOCKED_TARGET_TYPE", "").strip()
    target = os.environ.get("QQ_LOCKED_TARGET_ID", "").strip()
    try:
        if not studio.is_studio_enabled():
            return "拒绝：工坊已暂停。"
        allowed, _, label, owner = sandbox_room.evaluate_room_authority(uid)
        full = owner and channel != "group"
        if not allowed or not _studio_channel_matches(uid, channel, target):
            if not inspect:
                studio.record_blocked_studio_attempt()
            return "拒绝：调用者或当前会话没有工坊权限。"
        if action in owner_actions and not full:
            studio.record_blocked_studio_attempt()
            return "拒绝：此操作需要主人私聊、桌宠或系统权限。"
        send_requested = action == "send_artifact" or (action == "create_card" and send_to_chat)
        if send_requested and channel not in ("private", "group"):
            return "拒绝：当前会话没有 QQ 发图目标。"

        scope = "public" if visibility is None else visibility
        if inspect:
            view = studio.get_studio_overview_data() if full else studio.export_public_studio_snapshot()
            if action == "list_artifacts":
                result = {"artifacts": view["artifacts"]}
            elif full:
                result = view
            else:
                result = {"studio_enabled": True, "public_artifact_count": len(view["artifacts"])}
        elif action == "create_card":
            artifact = await asyncio.to_thread(
                studio.render_studio_card, title=title, caption=caption, template=template,
                theme=theme, text=text, items=items, labels=labels, values=values,
                chart_type=chart_type, visibility=scope, author_uid=uid,
                author_name=author_name or label, public_only=not full,
            )
            # The public record uses the same nickname masking as the display cabinet.
            result = dict(artifact) if full else next(
                (a for a in studio.export_public_studio_snapshot()["artifacts"] if a["id"] == artifact["id"]),
                {"id": artifact["id"]},
            )
            if send_to_chat:
                result["delivery"] = await _send_studio_png(artifact["id"], channel, target, not full)
        elif action == "send_artifact":
            result = {"delivery": await _send_studio_png(artifact_id, channel, target, not full)}
        elif action == "run_python":
            result = await asyncio.to_thread(studio.run_studio_python, code, title=title, caption=caption,
                                             visibility=scope, save_script=save_script, author_uid=uid)
        elif action == "create_web_toy":
            result = studio.create_studio_web_toy(title, html_content, caption=caption,
                                                  visibility=scope, author_uid=uid)
        elif action == "generate_web_toy":
            from workers.sandbox_showcase_worker import generate_showcase_web_toy

            result = await generate_showcase_web_toy(
                title=title, caption=caption, text=text, theme=theme, visibility=scope, author_uid=uid,
                privacy_ctx={"source_scene": "sandbox_showcase", "sender_id": uid,
                             "chat_id": f"{channel}_{target}" if target else "",
                             "contains_master_private": channel in ("private", "deskpet")},
            )
        elif action == "pin_to_room":
            result = studio.pin_artifact_to_room(artifact_id, pinned=pinned, visibility=visibility,
                                                 author_uid=uid)
        else:
            result = studio.delete_studio_artifact(artifact_id, author_uid=uid)
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    except (ValueError, TypeError, OSError, RuntimeError) as exc:
        return f"拒绝：{exc}"
