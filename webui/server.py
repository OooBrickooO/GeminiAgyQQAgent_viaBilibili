"""
webui/server.py — WebUI 独立服务与高并发双引擎调度器 (支持多 Agent 统一切换)
支持 FastAPI + Uvicorn + WebSocket 全双工实时流推送；
并在无第三方依赖环境下自动平滑降级至原生 ThreadingHTTPServer。
"""
import base64
import os
import re
import sys
import json
import time
import asyncio
from contextlib import AsyncExitStack, suppress
import ipaddress
import math
import mimetypes
import argparse
from typing import TYPE_CHECKING
from urllib.parse import urlparse, urlsplit, parse_qs, parse_qsl, unquote, urlencode

# 解决 Windows 控制台编码问题
for stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass

from webui.config import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    STATIC_DIR,
    TEMPLATE_DIR,
)
from webui.agent_router import ACTIVE_AGENT_ID, dispatch_webui_api, list_agents_payload
from webui.api.plasticity_api import plasticity_error
from webui.api.sandbox_api import sandbox_error, showcase_error, studio_error

# 检测是否可用高性能 ASGI 依赖 (FastAPI + Uvicorn)
try:
    import fastapi
    import uvicorn
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False

if TYPE_CHECKING:
    from fastapi import FastAPI


def _split_agent_request(query: dict, body: bytes) -> tuple[str, dict]:
    params = dict(query)
    if body:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError("请求正文应为 JSON 对象")
        if "agent" in query and "agent" in payload and query["agent"] != payload["agent"]:
            raise ValueError("查询参数与正文指定了不同角色")
        params.update(payload)
    agent = params.pop("agent", "")
    return agent, params


def _dispatch_plasticity(query: dict, *, manage: bool = False, body: bytes = b"") -> dict:
    try:
        agent, params = _split_agent_request(query, body)
        if manage:
            result = dispatch_webui_api(agent, "manage_plasticity_api", **params)
        else:
            result = dispatch_webui_api(agent, "get_plasticity_overview")
    except (ValueError, TypeError, OSError) as exc:
        return plasticity_error(str(exc))
    if "state" not in result:
        return plasticity_error(result.get("error", "角色进程未返回养成数据"))
    return result


def _dispatch_sandbox(query: dict, *, manage: bool = False, public: bool = False, body: bytes = b"") -> dict:
    try:
        agent, params = _split_agent_request(query, body)
        if manage:
            result = dispatch_webui_api(agent, "manage_sandbox_api", **params)
        elif public:
            result = dispatch_webui_api(agent, "get_sandbox_public_snapshot")
        else:
            result = dispatch_webui_api(agent, "get_sandbox_overview")
    except (ValueError, TypeError, OSError) as exc:
        return sandbox_error("公开小屋暂时不可用" if public else str(exc), public=public)
    except Exception:
        if public:
            return sandbox_error("公开小屋暂时不可用", public=True)
        raise
    if ("public_room" if public else "state") not in result:
        message = "公开小屋暂时不可用" if public else result.get("error", "角色进程未返回小屋数据")
        return sandbox_error(message, public=public)
    return result


def _studio_browser_allowed(headers) -> bool:
    # 8088 是主人内网控制台。浏览器的跨源页面（包括无源沙盒玩具）不能代发管理请求。
    if headers.get("Sec-Fetch-Site", "").lower() in ("cross-site", "same-site"):
        return False
    origin = headers.get("Origin")
    if not origin:
        return True
    try:
        parsed = urlparse(origin)
        return parsed.scheme in ("http", "https") and parsed.netloc.lower() == headers.get("Host", "").lower()
    except ValueError:
        return False


_MUSIC_MODEL = "models/lyria-realtime-exp"
_VOICE_MODELS = ("gemini-3.8-live", "gemini-2.5-flash-native-audio-preview")
_ROOM_VOICES = {
    "mi": "你是小屋里的星见弥，轻快亲切，偶尔用猫咪语气。",
    "sister": "你是星见弥的姐妹，语气温柔，有自己的主见。",
}
_MOOD_STYLES = {
    "happy": ("开心", "bright syncopated acoustic guitar"),
    "calm": ("平静", "soft ambient piano"),
    "sweet": ("甜蜜", "warm celesta and harp"),
    "proud": ("得意", "confident staccato brass"),
    "worry": ("担忧", "pensive minor-key strings"),
    "sulky": ("闷闷不乐", "muted downtempo bass"),
    "jealous": ("吃醋", "restless pizzicato strings"),
}
_LAN_RANGES = tuple(map(ipaddress.ip_network, (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "100.64.0.0/10", "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10",
)))


def _lan_address(host):
    try:
        addr = ipaddress.ip_address(host)
        addr = getattr(addr, "ipv4_mapped", None) or addr
        return any(addr in block for block in _LAN_RANGES)
    except ValueError:
        return False


def _live_console_allowed(request):
    headers = request.headers
    if not _studio_browser_allowed(headers) or not request.client or not _lan_address(request.client.host):
        return False
    # 同源公网反代也不能开麦。只接受本机/内网主机，代理链中有未知来源时关闭入口。
    if headers.get("Forwarded") or headers.get("Tailscale-Funnel-Request"):
        return False
    for field in ("X-Forwarded-For", "X-Real-IP"):
        if field in headers and not all(_lan_address(ip.strip()) for ip in headers[field].split(",")):
            return False
    for authority in (headers.get("Host", ""), headers.get("X-Forwarded-Host", headers.get("Host", ""))):
        try:
            host = urlsplit("//" + authority).hostname or ""
        except ValueError:
            return False
        if not (_lan_address(host) or re.fullmatch(r"[a-z][a-z0-9-]*", host)
                or host.endswith((".local", ".lan", ".ts.net", ".localhost"))):
            return False
    return True


def _audio_settings(agent):
    from core import free_api_gateway as gateway
    return gateway._settings(agent) if agent in _ROOM_VOICES else {}


def _audio_enabled(settings, feature):
    flags = settings.get("features", {})
    return bool(settings and isinstance(flags, dict) and flags.get(feature + "_enabled", True) is True)


async def _public_mood(agent):
    from core import free_api_gateway as gateway

    details = await asyncio.to_thread(dispatch_webui_api, agent, "get_mood_details")
    scene = str(details.get("mood", {}).get("last_source_scene", "")).strip()
    if scene.startswith("group_") and agent != ACTIVE_AGENT_ID:
        whitelist = await asyncio.to_thread(dispatch_webui_api, agent, "get_whitelist_overview")
        groups = (row["group_id"] for row in whitelist.get("groups", []) if row.get("whitelisted"))
        if not gateway.is_allowed_group_scene(scene, groups):
            return {}
    elif scene.startswith("private_") or (scene not in ("", "日常陪伴") and not
            await asyncio.to_thread(gateway.is_cloud_free_tier_allowed, source_scene=scene)):
        return {}
    levels = {}
    for dim in details.get("dims", []):
        key, value = dim.get("key"), dim.get("value")
        if key in _MOOD_STYLES and type(value) in (float, int) and math.isfinite(value) and value > 0:
            levels[key] = min(value, 100) / 100
    return levels


async def _until_first(*coroutines):
    """任一方向结束（包括浏览器在握手中挂断）即取消并回收其余任务。"""
    tasks = [asyncio.create_task(coro) for coro in coroutines]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            if task in done:
                task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _music_stream(ws, session, agent):
    from google.genai import types

    async def update_prompts():
        first = True
        while True:
            next_update = time.monotonic() + 15
            levels = await _public_mood(agent)
            prompts = [types.WeightedPrompt(text=_MOOD_STYLES[k][1], weight=v) for k, v in levels.items()]
            await session.set_weighted_prompts(prompts or [types.WeightedPrompt(text="gentle instrumental piano", weight=1)])
            if first:
                await session.play()
                await ws.send_text("ready")
                first = False
            await asyncio.sleep(max(0, next_update - time.monotonic()))

    async def play_audio():
        async for message in session.receive():
            if message.server_content:
                for chunk in message.server_content.audio_chunks or []:
                    if chunk.data:
                        await ws.send_bytes(chunk.data)

    await _until_first(update_prompts(), play_audio())


async def _voice_stream(ws, session, microphone):
    from google.genai import types

    async def upload():
        while True:
            data = await microphone.get()
            await session.send_realtime_input(audio=types.Blob(data=data, mime_type="audio/pcm;rate=16000"))

    async def playback():
        while True:
            received = False
            async for message in session.receive():  # 一次 receive 只读一轮对话
                received = True
                content = message.server_content
                if content and content.interrupted:
                    await ws.send_text("clear")
                elif content and content.model_turn:
                    for part in content.model_turn.parts or []:
                        blob = part.inline_data
                        if blob and (blob.mime_type or "").startswith("audio/pcm") and blob.data:
                            await ws.send_bytes(blob.data)
            if not received:
                raise ConnectionError

    await ws.send_text("ready")
    await _until_first(upload(), playback())


async def _audio_upstream(ws, agent, feature, microphone):
    from core import free_api_gateway as gateway
    from starlette.websockets import WebSocketDisconnect

    settings = await asyncio.to_thread(_audio_settings, agent)
    if not _audio_enabled(settings, feature):
        return
    music = feature == "live_music"
    voice_config = None
    if not music:
        levels = await _public_mood(agent)
        mood = "、".join(_MOOD_STYLES[k][0] for k in sorted(levels, key=levels.get, reverse=True)[:2])
        voice_config = {"response_modalities": ["AUDIO"], "system_instruction":
                        _ROOM_VOICES[agent] + "用简短自然的中文回应眼前的语音。" + (f"小屋当前氛围：{mood}。" if mood else "")}

    for model in ((_MUSIC_MODEL,) if music else _VOICE_MODELS):
        keys = dict(settings["keys"])
        while keys:
            reservation = await asyncio.to_thread(gateway._reserve, model, 1500 if music else math.inf, keys)
            if not reservation:
                break
            day, name = reservation
            key = keys.pop(name)
            try:
                with gateway._client(key, settings.get("proxy"), 15, api_version="v1alpha" if music else "v1beta") as client:
                    async with client.aio as aio, AsyncExitStack() as stack:
                        connect = (aio.live.music.connect(model=model) if music else
                                   aio.live.connect(model=model, config=voice_config))
                        session = await asyncio.wait_for(stack.enter_async_context(connect), 15)
                        if music:
                            await _music_stream(ws, session, agent)
                        else:
                            if session.setup_complete is None:
                                raise ConnectionError("Live setup incomplete")
                            await _voice_stream(ws, session, microphone)
                        return
            except WebSocketDisconnect:
                return
            except Exception as exc:
                if gateway._error_code(exc) == 429:
                    await asyncio.to_thread(gateway._cooldown, day, name, model, False)
                if not music and model == _VOICE_MODELS[0]:
                    await ws.send_text("clear")
                    break  # 主模型握手或流内故障，立刻切备用模型


async def _audio_socket(ws, agent, feature):
    if (not ws.headers.get("Origin") or not _studio_browser_allowed(ws.headers)
            or agent not in _ROOM_VOICES or (feature == "live_voice" and not _live_console_allowed(ws))):
        await ws.close(code=1008)
        return
    await ws.accept()
    microphone = asyncio.Queue(maxsize=24)

    async def browser_input():
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            data = message.get("bytes")
            if feature != "live_voice" or not data or len(data) % 2 or len(data) > 32768:
                await ws.close(code=1003)
                return
            if microphone.full():
                microphone.get_nowait()
            microphone.put_nowait(data)

    try:
        await _until_first(browser_input(), _audio_upstream(ws, agent, feature, microphone))
    except Exception:
        pass  # SDK 报错可能含鉴权信息，浏览器只收固定原因
    finally:
        with suppress(OSError, RuntimeError):
            await ws.close(code=1013, reason="实时音频暂不可用")


def _dispatch_studio(query: dict, *, manage: bool = False, public: bool = False, body: bytes = b"") -> dict:
    try:
        agent, params = _split_agent_request(query, body)
        if manage:
            result = dispatch_webui_api(agent, "manage_sandbox_studio_api", **params)
        else:
            handler = "get_sandbox_studio_public_snapshot" if public else "get_sandbox_studio_overview"
            result = dispatch_webui_api(agent, handler)
        if ("public_studio" if public else "artifacts") in result:
            return result
        message = result.get("error", "角色进程未返回工坊数据")
    except (TypeError, ValueError, OSError) as exc:
        message = str(exc)
    return studio_error("公开工坊暂时不可用" if public else message, public=public, manage=manage)


_TOY_CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "img-src data:; sandbox allow-scripts")


def _dispatch_showcase(query: dict, *, manage: bool = False, body: bytes = b"") -> dict:
    try:
        agent, params = _split_agent_request(query, body)
        if manage:
            result = dispatch_webui_api(agent, "manage_sandbox_showcase_api", **params)
        else:
            result = dispatch_webui_api(agent, "get_sandbox_showcase_overview")
        if "bundle_exists" in result:
            return result
        message = result.get("error", "角色进程未返回展馆数据")
    except (TypeError, ValueError, OSError) as exc:
        message = str(exc)
    return showcase_error(message, manage=manage)


def _showcase_index_location(agent: str) -> str:
    return "/showcase/" + ("?" + urlencode({"agent": agent}) if agent else "")


def _showcase_file_response(rel_path: str, agent: str) -> tuple[int, bytes, dict]:
    headers = {"X-Content-Type-Options": "nosniff"}
    data = dispatch_webui_api(agent, "get_sandbox_showcase_file_payload", rel_path=rel_path or "index.html")
    if data.get("success"):
        try:
            content = base64.b64decode(data["content_b64"], validate=True)
            headers["Content-Type"] = data["mime_type"]
            if data["is_web_toy"]:
                headers["Content-Security-Policy"] = _TOY_CSP
            if data["is_data_json"]:
                headers["Cache-Control"] = "no-cache"
            return 200, content, headers
        except (KeyError, TypeError, ValueError):
            pass
    return 404, b"Not found", {**headers, "Content-Type": "text/plain; charset=utf-8"}


def _artifact_response(artifact_id: str, query: dict, request_headers) -> tuple[int, bytes, dict]:
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    missing = (404, json.dumps({"success": False, "error": "作品不存在"}, ensure_ascii=False).encode("utf-8"),
               {**headers, "Content-Type": "application/json; charset=utf-8"})
    if not re.fullmatch(r"[0-9a-f]{32}", artifact_id):
        return missing
    public_flag = str(query.get("public_only", "true")).lower()
    if public_flag not in ("true", "1", "false", "0"):
        return missing
    public_only = public_flag in ("true", "1")
    if not public_only and not _studio_browser_allowed(request_headers):
        return missing
    data = dispatch_webui_api(query.get("agent", ""), "get_sandbox_artifact_payload",
                              artifact_id=artifact_id, public_only=public_only)
    if not data.get("success") or (public_only and data.get("visibility") != "public"):
        return missing
    try:
        content = base64.b64decode(data["content_b64"], validate=True)
        mime = data["mime_type"]
        if data["is_web_toy"]:
            headers["Content-Security-Policy"] = _TOY_CSP
            mime = "text/html; charset=utf-8"
        elif mime != "image/png":
            # 保存的 Python 源码以纯文本预览，元数据不能启用浏览器主动内容。
            mime = "text/plain; charset=utf-8"
    except (KeyError, ValueError, TypeError):
        return missing
    return 200, content, {**headers, "Content-Type": mime}


def _forward_to_bubble_dispatcher(path: str, payload: dict) -> dict:
    """将 8088 WebUI 收到的 DeskPet 事件或反向轮询请求转发至主脑(mi)气泡调度器"""
    import httpx
    from config import INTERNAL_BUBBLE_PORT, NAPCAT_TOKEN
    try:
        with httpx.Client(timeout=4.0, trust_env=False) as client:
            r = client.post(
                f"http://127.0.0.1:{INTERNAL_BUBBLE_PORT}{path}",
                json=payload,
                headers={"Authorization": f"Bearer {NAPCAT_TOKEN}", "Content-Type": "application/json; charset=utf-8"},
            )
            if r.status_code == 200:
                return r.json()
    except Exception:
        pass
    if path in ("/deskpet_event", "/api/deskpet/event"):
        import threading
        try:
            from attention.debounce_queue import handle_deskpet_event
            threading.Thread(target=lambda: asyncio.run(handle_deskpet_event(payload)), daemon=True).start()
            return {"ok": True, "queued": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    return {"ok": False, "commands": []}


# =========================================================================
# 引擎 1：FastAPI + Uvicorn + WebSocket 极速全双工推送引擎
# =========================================================================
def create_fastapi_app() -> "FastAPI":
    from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
    from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

    app = FastAPI(
        title="qqAgent 多智能体认知与情绪可视化仪表盘 API",
        version="3.0.0",
        description="支持多 Agent 统一切换、WebSocket 全双工状态流与 REST 查询"
    )

    @app.get("/static/{file_path:path}")
    async def serve_static(file_path: str):
        clean_path = file_path.lstrip("/\\")
        abs_file = os.path.abspath(os.path.join(STATIC_DIR, clean_path))
        abs_static_dir = os.path.abspath(STATIC_DIR)

        if not abs_file.startswith(abs_static_dir):
            return Response(content="Access Denied", status_code=403, media_type="text/plain")

        if not os.path.exists(abs_file) or not os.path.isfile(abs_file):
            return Response(content=f"File Not Found: {file_path}", status_code=404, media_type="text/plain")

        mime_type, _ = mimetypes.guess_type(abs_file)
        if abs_file.endswith(".css"):
            mime_type = "text/css"
        elif abs_file.endswith(".js"):
            mime_type = "application/javascript"

        try:
            with open(abs_file, "rb") as f:
                content = f.read()
            return Response(
                content=content,
                media_type=mime_type or "application/octet-stream",
                headers={"Cache-Control": "public, max-age=3600"}
            )
        except Exception as e:
            return Response(content=str(e), status_code=500, media_type="text/plain")

    active_websockets: list[WebSocket] = []

    # 只装入本机 ASGI 页面。静态导出的小屋、沙盒作品和原生 HTTP 页面各自独立。
    audio_script = '<script type="module" src="/static/js/live_audio.js"></script>'

    @app.get("/", response_class=HTMLResponse)
    async def index_page():
        index_file = os.path.join(TEMPLATE_DIR, "index.html")
        with open(index_file, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read().replace("</body>", audio_script + "</body>"))

    @app.get("/api/agents")
    async def api_agents():
        return list_agents_payload()

    @app.get("/api/status")
    async def api_status(agent: str = ""):
        return dispatch_webui_api(agent, "get_system_status")

    @app.get("/api/mood")
    async def api_mood(agent: str = ""):
        return dispatch_webui_api(agent, "get_mood_details")

    @app.get("/api/plasticity")
    async def api_plasticity(agent: str = ""):
        return _dispatch_plasticity({"agent": agent})

    @app.get("/api/plasticity/manage")
    @app.post("/api/plasticity/manage")
    async def api_plasticity_manage(request: Request):
        return _dispatch_plasticity(dict(request.query_params), manage=True, body=await request.body())

    @app.get("/api/sandbox")
    async def api_sandbox(agent: str = ""):
        return _dispatch_sandbox({"agent": agent})

    @app.get("/api/sandbox/public")
    async def api_sandbox_public(agent: str = ""):
        return _dispatch_sandbox({"agent": agent}, public=True)

    @app.get("/api/sandbox/manage")
    @app.post("/api/sandbox/manage")
    async def api_sandbox_manage(request: Request):
        return _dispatch_sandbox(dict(request.query_params), manage=True, body=await request.body())

    @app.get("/api/sandbox/showcase")
    def api_sandbox_showcase(request: Request, agent: str = ""):
        if not _studio_browser_allowed(request.headers):
            return JSONResponse(showcase_error("展馆管理仅限同源页面"), status_code=403)
        return _dispatch_showcase({"agent": agent})

    @app.get("/api/sandbox/showcase/manage")
    @app.post("/api/sandbox/showcase/manage")
    async def api_sandbox_showcase_manage(request: Request):
        if not _studio_browser_allowed(request.headers):
            return JSONResponse(showcase_error("展馆管理仅限同源页面", manage=True), status_code=403)
        return await asyncio.to_thread(_dispatch_showcase, dict(request.query_params), manage=True,
                                       body=await request.body())

    @app.get("/showcase", include_in_schema=False)
    def redirect_showcase(agent: str = ""):
        return RedirectResponse(_showcase_index_location(agent))

    @app.get("/showcase/{rel_path:path}")
    def serve_showcase(rel_path: str, agent: str = ""):
        status, body, headers = _showcase_file_response(rel_path, agent)
        if status == 200 and rel_path in ("", "index.html"):
            body = body.replace(b"</body>", audio_script.encode() + b"</body>")
        return Response(content=body, status_code=status, headers=headers)

    @app.get("/api/sandbox/studio")
    def api_sandbox_studio(request: Request, agent: str = ""):
        if not _studio_browser_allowed(request.headers):
            return JSONResponse(studio_error("工坊管理仅限同源页面"), status_code=403)
        return _dispatch_studio({"agent": agent})

    @app.get("/api/sandbox/studio/public")
    def api_sandbox_studio_public(agent: str = ""):
        return _dispatch_studio({"agent": agent}, public=True)

    @app.get("/api/sandbox/studio/manage")
    @app.post("/api/sandbox/studio/manage")
    async def api_sandbox_studio_manage(request: Request):
        if not _studio_browser_allowed(request.headers):
            return JSONResponse(studio_error("工坊管理仅限同源页面", manage=True), status_code=403)
        return await asyncio.to_thread(_dispatch_studio, dict(request.query_params), manage=True,
                                       body=await request.body())

    @app.get("/api/sandbox/artifact", include_in_schema=False)
    def api_missing_sandbox_artifact():
        status, body, headers = _artifact_response("", {}, {})
        return Response(content=body, status_code=status, headers=headers)

    @app.get("/api/sandbox/artifact/{artifact_id:path}")
    def api_sandbox_artifact(request: Request, artifact_id: str):
        status, body, headers = _artifact_response(artifact_id, dict(request.query_params), request.headers)
        return Response(content=body, status_code=status, headers=headers)

    @app.get("/api/affection")
    async def api_affection(agent: str = ""):
        return dispatch_webui_api(agent, "get_affection_data")

    @app.get("/api/affection/manage")
    @app.post("/api/affection/manage")
    async def api_affection_manage(
        agent: str = "",
        action: str = "delta",
        user_id: str = "",
        value: float = 0.0,
        reason: str = "",
    ):
        return dispatch_webui_api(agent, "manage_affection_api", action=action, user_id=user_id, value=value, reason=reason)

    @app.get("/api/memory/facts")
    async def api_facts(agent: str = "", category: str = "all", status: str = "all", query: str = "", limit: int = 100):
        return dispatch_webui_api(agent, "get_permanent_facts", category=category, status=status, query=query, limit=limit)

    @app.get("/api/memory/facts/delete")
    @app.post("/api/memory/facts/delete")
    async def api_delete_fact(agent: str = "", id: int = 0):
        return dispatch_webui_api(agent, "delete_permanent_fact_api", fact_id=id)

    @app.delete("/api/memory/facts/{fact_id}")
    async def api_delete_fact_rest(fact_id: int, agent: str = ""):
        return dispatch_webui_api(agent, "delete_permanent_fact_api", fact_id=fact_id)

    @app.get("/api/memory/search")
    async def api_search(agent: str = "", q: str = "", target_id: str = "auto"):
        return dispatch_webui_api(agent, "simulate_fts_search", query_str=q, target_id=target_id)

    @app.get("/api/memory/mid_term")
    async def api_mid_term(agent: str = ""):
        return dispatch_webui_api(agent, "get_mid_term_memories")

    @app.get("/api/memory/mid_term/delete")
    @app.post("/api/memory/mid_term/delete")
    async def api_delete_mid_term(agent: str = "", id: str = "", text: str = ""):
        return dispatch_webui_api(agent, "delete_mid_term_memory_api", memory_id=id, text=text)

    @app.delete("/api/memory/mid_term/{memory_id}")
    async def api_delete_mid_term_rest(memory_id: str, agent: str = ""):
        return dispatch_webui_api(agent, "delete_mid_term_memory_api", memory_id=memory_id)

    @app.get("/api/logs")
    async def api_logs(agent: str = "", type: str = "all", lines: int = 80):
        return dispatch_webui_api(agent, "get_recent_logs", log_type=type, max_lines=lines)

    @app.get("/api/graph")
    async def api_graph(agent: str = ""):
        return dispatch_webui_api(agent, "get_mind_graph_data")

    @app.get("/api/whitelist")
    async def api_whitelist(agent: str = ""):
        return dispatch_webui_api(agent, "get_whitelist_overview")

    @app.get("/api/whitelist/group")
    @app.post("/api/whitelist/group")
    async def api_whitelist_group(agent: str = "", action: str = "toggle", group_id: str = ""):
        return dispatch_webui_api(agent, "manage_group_whitelist_api", action=action, group_id=group_id)

    @app.get("/api/whitelist/bot")
    @app.post("/api/whitelist/bot")
    async def api_whitelist_bot(agent: str = "", action: str = "add", target: str = "", name: str = ""):
        return dispatch_webui_api(agent, "manage_bot_whitelist_api", action=action, bot_id_or_name=target, bot_name=name)

    @app.get("/api/qzone/special_care")
    async def api_qzone_care(agent: str = ""):
        return dispatch_webui_api(agent, "get_qzone_care_overview")

    @app.get("/api/qzone/special_care/manage")
    @app.post("/api/qzone/special_care/manage")
    async def api_qzone_care_manage(
        agent: str = "",
        action: str = "add",
        user_id: str = "",
        nickname: str = "",
        reason: str = "",
    ):
        return dispatch_webui_api(agent, "manage_qzone_special_care_api", action=action, user_id=user_id, nickname=nickname, reason=reason)

    @app.get("/api/effort/low")
    async def api_effort_low(agent: str = ""):
        return dispatch_webui_api(agent, "get_low_effort_overview")

    @app.get("/api/effort/low/manage")
    @app.post("/api/effort/low/manage")
    async def api_effort_low_manage(
        agent: str = "",
        action: str = "toggle",
        chat_id: str = "",
        label: str = "",
    ):
        return dispatch_webui_api(agent, "manage_low_effort_api", action=action, chat_id=chat_id, label=label)

    @app.get("/api/sister")
    async def api_sister(agent: str = ""):
        return dispatch_webui_api(agent, "get_sister_overview")

    @app.get("/api/sister/trigger")
    @app.post("/api/sister/trigger")
    async def api_sister_trigger(agent: str = "", topic_hint: str = "", force: str = "1"):
        return dispatch_webui_api(agent, "trigger_sister_chat_api", topic_hint=topic_hint, force=force)

    @app.get("/api/libido")
    async def api_libido(agent: str = ""):
        return dispatch_webui_api(agent, "get_libido_overview")

    @app.get("/api/libido/manage")
    @app.post("/api/libido/manage")
    async def api_libido_manage(
        agent: str = "",
        action: str = "event",
        value: int = 0,
        delta: int = 0,
        note: str = "__KEEP__",
        user_id: str = "",
        label: str = "",
        enabled: str = "",
        private_only: str = "",
        baseline: str = "",
        season_start_day: str = "",
        season_days: str = "",
    ):
        return dispatch_webui_api(
            agent,
            "manage_libido_api",
            action=action,
            value=value,
            delta=delta,
            note=note,
            user_id=user_id,
            label=label,
            enabled=enabled,
            private_only=private_only,
            baseline=baseline,
            season_start_day=season_start_day,
            season_days=season_days,
        )

    @app.get("/api/deskpet")
    async def api_deskpet(agent: str = ""):
        return dispatch_webui_api(agent, "get_deskpet_overview_api")

    @app.get("/api/deskpet/manage")
    @app.post("/api/deskpet/manage")
    async def api_deskpet_manage(
        agent: str = "",
        action: str = "update_prefs",
        proactive_peek: str = "",
        allow_in_game: str = "",
        normal_interval_sec: str = "",
        game_interval_sec: str = "",
        cua_enabled: str = "",
        cua_control: str = "",
        cua_permission: str = "",
        scale: str = "",
        roam: str = "",
        pass_when_fullscreen: str = "",
        talk_hotkey: str = "",
        talk_mode: str = "",
        type_hotkey: str = "",
        type_key_enabled: str = "",
        script: str = "",
        emotion: str = "auto",
    ):
        return dispatch_webui_api(
            agent,
            "manage_deskpet_api",
            action=action,
            proactive_peek=proactive_peek,
            allow_in_game=allow_in_game,
            normal_interval_sec=normal_interval_sec,
            game_interval_sec=game_interval_sec,
            cua_enabled=cua_enabled,
            cua_control=cua_control,
            cua_permission=cua_permission,
            scale=scale,
            roam=roam,
            pass_when_fullscreen=pass_when_fullscreen,
            talk_hotkey=talk_hotkey,
            talk_mode=talk_mode,
            type_hotkey=type_hotkey,
            type_key_enabled=type_key_enabled,
            script=script,
            emotion=emotion,
        )

    @app.post("/deskpet_event")
    @app.post("/api/deskpet/event")
    async def api_deskpet_event(request: Request):
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                return JSONResponse({"ok": False, "error": "invalid json payload"}, status_code=400)
            return _forward_to_bubble_dispatcher("/deskpet_event", payload)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    @app.post("/deskpet_poll")
    async def api_deskpet_poll(request: Request):
        try:
            payload = await request.json()
            return _forward_to_bubble_dispatcher("/deskpet_poll", payload if isinstance(payload, dict) else {})
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    @app.post("/deskpet_result")
    async def api_deskpet_result(request: Request):
        try:
            payload = await request.json()
            return _forward_to_bubble_dispatcher("/deskpet_result", payload if isinstance(payload, dict) else {})
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    @app.get("/api/realtime")
    def realtime_features(request: Request, agent: str = "mi"):
        settings = _audio_settings(agent)
        return {"bgm": _audio_enabled(settings, "live_music"),
                "live_call": _live_console_allowed(request) and _audio_enabled(settings, "live_voice")}

    @app.websocket("/ws/bgm")
    async def websocket_bgm(ws: WebSocket, agent: str = "mi"):
        await _audio_socket(ws, agent, "live_music")

    @app.websocket("/ws/live_call")
    async def websocket_live_call(ws: WebSocket, agent: str = "mi"):
        await _audio_socket(ws, agent, "live_voice")

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket, agent: str = ""):
        await ws.accept()
        active_websockets.append(ws)
        target_agent = str(agent or "").strip().lower()
        try:
            init_status = dispatch_webui_api(target_agent, "get_system_status")
            init_mood = dispatch_webui_api(target_agent, "get_mood_details")
            await ws.send_text(json.dumps({
                "type": "state_push",
                "agent": target_agent,
                "status": init_status,
                "mood": init_mood
            }, ensure_ascii=False))

            while True:
                await asyncio.sleep(2.5)
                push_status = dispatch_webui_api(target_agent, "get_system_status")
                push_mood = dispatch_webui_api(target_agent, "get_mood_details")
                await ws.send_text(json.dumps({
                    "type": "state_push",
                    "agent": target_agent,
                    "status": push_status,
                    "mood": push_mood
                }, ensure_ascii=False))
        except (WebSocketDisconnect, Exception):
            pass
        finally:
            if ws in active_websockets:
                active_websockets.remove(ws)

    return app


# =========================================================================
# 引擎 2：原生 ThreadingHTTPServer 零依赖平滑兜底引擎
# =========================================================================
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

class NativeWebUIHandler(BaseHTTPRequestHandler):
    server_version = "HoshimiWebUI/2.0"

    def log_message(self, format, *args):
        if self.path.startswith("/api/status") or self.path.startswith("/api/mood"):
            return
        super().log_message(format, *args)

    def _send_json_response(self, data: dict, status_code: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def _send_file_response(self, status, body, headers):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_manage(self, parsed, dispatch, error):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if size < 0:
                raise ValueError("Content-Length 应为非负整数")
            body = self.rfile.read(size)
        except (ValueError, OSError) as exc:
            self._send_json_response(error(str(exc)), status_code=400)
            return
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        self._send_json_response(dispatch(query, manage=True, body=body))

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/plasticity/manage":
            self._serve_manage(parsed, _dispatch_plasticity, plasticity_error)
            return
        if parsed.path == "/api/sandbox/manage":
            self._serve_manage(parsed, _dispatch_sandbox, sandbox_error)
            return
        if parsed.path == "/api/sandbox/studio/manage":
            self._serve_studio_management(parsed)
            return
        if parsed.path in ("/deskpet_event", "/api/deskpet/event", "/deskpet_poll", "/deskpet_result"):
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(content_length) if content_length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                target_p = "/deskpet_event" if parsed.path == "/api/deskpet/event" else parsed.path
                self._send_json_response(_forward_to_bubble_dispatcher(target_p, payload))
            except Exception as e:
                self._send_json_response({"ok": False, "error": str(e)}, status_code=400)
            return
        self.do_GET()

    def do_DELETE(self):
        self.do_GET()

    def _serve_studio_management(self, parsed):
        if not _studio_browser_allowed(self.headers):
            self._send_json_response(studio_error("工坊管理仅限同源页面", manage=True), status_code=403)
            return
        self._serve_manage(parsed, _dispatch_studio, lambda msg: studio_error(msg, manage=True))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        agent_id = query.get("agent", [""])[0]

        if path == "/api/sandbox/showcase" or path == "/api/sandbox/showcase/manage":
            manage = path.endswith("/manage")
            if self.command not in (("GET", "POST") if manage else ("GET",)):
                self._send_json_response(showcase_error("该请求方法不受支持", manage=manage), status_code=405)
            elif not _studio_browser_allowed(self.headers):
                self._send_json_response(showcase_error("展馆管理仅限同源页面", manage=manage), status_code=403)
            elif manage:
                self._serve_manage(parsed, _dispatch_showcase, lambda msg: showcase_error(msg, manage=True))
            else:
                self._send_json_response(_dispatch_showcase({"agent": agent_id}))
            return

        raw_path = urlsplit(self.path).path
        if raw_path == "/showcase" or raw_path.startswith("/showcase/"):
            if self.command != "GET":
                self.send_error(405, "Method not allowed")
            elif raw_path == "/showcase":
                self._send_file_response(307, b"", {"Location": _showcase_index_location(agent_id)})
            else:
                rel_path = unquote(raw_path.removeprefix("/showcase/"))
                self._send_file_response(*_showcase_file_response(rel_path, agent_id))
            return

        if path == "/" or path == "/index.html":
            index_path = os.path.join(TEMPLATE_DIR, "index.html")
            if os.path.exists(index_path):
                with open(index_path, "rb") as f:
                    content = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(content)
            else:
                self.send_error(404, "Index template not found")
            return

        if path.startswith("/static/"):
            rel_path = path[len("/static/"):].lstrip("/\\")
            file_path = os.path.join(STATIC_DIR, rel_path)
            if os.path.exists(file_path) and os.path.isfile(file_path):
                mime_type, _ = mimetypes.guess_type(file_path)
                with open(file_path, "rb") as f:
                    content = f.read()
                self.send_response(200)
                self.send_header("Content-Type", mime_type or "application/octet-stream")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(content)
            else:
                self.send_error(404, "File not found")
            return

        try:
            if path in ("/api/sandbox/studio", "/api/sandbox/studio/public", "/api/sandbox/studio/manage"):
                public = path.endswith("/public")
                manage = path.endswith("/manage")
                if self.command != "GET":
                    self._send_json_response(studio_error("该请求方法不受支持", public=public, manage=manage),
                                             status_code=405)
                elif manage:
                    self._serve_studio_management(parsed)
                elif not public and not _studio_browser_allowed(self.headers):
                    self._send_json_response(studio_error("工坊管理仅限同源页面"), status_code=403)
                else:
                    self._send_json_response(_dispatch_studio({"agent": agent_id}, public=public))
                return
            if path == "/api/sandbox/artifact" or path.startswith("/api/sandbox/artifact/"):
                if self.command != "GET":
                    self._send_json_response({"success": False, "error": "该请求方法不受支持"}, status_code=405)
                    return
                artifact_id = unquote(urlsplit(self.path).path.removeprefix("/api/sandbox/artifact/"))
                params = dict(parse_qsl(parsed.query, keep_blank_values=True))
                self._send_file_response(*_artifact_response(artifact_id, params, self.headers))
                return
            if path in ("/api/sandbox", "/api/sandbox/public", "/api/sandbox/manage"):
                public = path == "/api/sandbox/public"
                if self.command != "GET":
                    self._send_json_response(sandbox_error("该请求方法不受支持", public=public), status_code=405)
                elif path == "/api/sandbox/manage":
                    self._serve_manage(parsed, _dispatch_sandbox, sandbox_error)
                else:
                    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
                    self._send_json_response(_dispatch_sandbox(params, public=public))
                return
            if path in ("/api/plasticity", "/api/plasticity/manage"):
                if self.command != "GET":
                    self._send_json_response(plasticity_error("该请求方法不受支持"), status_code=405)
                    return
                params = dict(parse_qsl(parsed.query, keep_blank_values=True))
                self._send_json_response(_dispatch_plasticity(params, manage=path.endswith("/manage")))
                return
            if path == "/api/agents":
                self._send_json_response(list_agents_payload())
                return
            if path == "/api/status":
                self._send_json_response(dispatch_webui_api(agent_id, "get_system_status"))
                return
            if path == "/api/mood":
                self._send_json_response(dispatch_webui_api(agent_id, "get_mood_details"))
                return
            if path == "/api/affection":
                self._send_json_response(dispatch_webui_api(agent_id, "get_affection_data"))
                return
            if path == "/api/affection/manage":
                act = query.get("action", ["delta"])[0]
                uid = query.get("user_id", [""])[0]
                val = float(query.get("value", [0.0])[0])
                reason = query.get("reason", [""])[0]
                self._send_json_response(dispatch_webui_api(agent_id, "manage_affection_api", action=act, user_id=uid, value=val, reason=reason))
                return
            if path == "/api/memory/facts":
                cat = query.get("category", ["all"])[0]
                st = query.get("status", ["all"])[0]
                q = query.get("query", [""])[0]
                limit = int(query.get("limit", [100])[0])
                self._send_json_response(dispatch_webui_api(agent_id, "get_permanent_facts", category=cat, status=st, query=q, limit=limit))
                return
            if path == "/api/memory/facts/delete":
                fid = int(query.get("id", [0])[0])
                self._send_json_response(dispatch_webui_api(agent_id, "delete_permanent_fact_api", fact_id=fid))
                return
            if path == "/api/memory/search":
                q = query.get("q", [""])[0]
                target_id = query.get("target_id", ["auto"])[0]
                self._send_json_response(dispatch_webui_api(agent_id, "simulate_fts_search", query_str=q, target_id=target_id))
                return
            if path == "/api/memory/mid_term":
                self._send_json_response(dispatch_webui_api(agent_id, "get_mid_term_memories"))
                return
            if path == "/api/memory/mid_term/delete":
                mid = query.get("id", [""])[0]
                txt = query.get("text", [""])[0]
                self._send_json_response(dispatch_webui_api(agent_id, "delete_mid_term_memory_api", memory_id=mid, text=txt))
                return
            if path == "/api/logs":
                log_type = query.get("type", ["all"])[0]
                lines = int(query.get("lines", [80])[0])
                self._send_json_response(dispatch_webui_api(agent_id, "get_recent_logs", log_type=log_type, max_lines=lines))
                return
            if path == "/api/graph":
                self._send_json_response(dispatch_webui_api(agent_id, "get_mind_graph_data"))
                return
            if path == "/api/whitelist":
                self._send_json_response(dispatch_webui_api(agent_id, "get_whitelist_overview"))
                return
            if path == "/api/whitelist/group":
                act = query.get("action", ["toggle"])[0]
                gid = query.get("group_id", [""])[0]
                self._send_json_response(dispatch_webui_api(agent_id, "manage_group_whitelist_api", action=act, group_id=gid))
                return
            if path == "/api/whitelist/bot":
                act = query.get("action", ["add"])[0]
                target = query.get("target", [""])[0]
                name = query.get("name", [""])[0]
                self._send_json_response(dispatch_webui_api(agent_id, "manage_bot_whitelist_api", action=act, bot_id_or_name=target, bot_name=name))
                return
            if path == "/api/qzone/special_care":
                self._send_json_response(dispatch_webui_api(agent_id, "get_qzone_care_overview"))
                return
            if path == "/api/qzone/special_care/manage":
                act = query.get("action", ["add"])[0]
                uid = query.get("user_id", [""])[0]
                nick = query.get("nickname", [""])[0]
                reason = query.get("reason", [""])[0]
                self._send_json_response(dispatch_webui_api(agent_id, "manage_qzone_special_care_api", action=act, user_id=uid, nickname=nick, reason=reason))
                return
            if path == "/api/effort/low":
                self._send_json_response(dispatch_webui_api(agent_id, "get_low_effort_overview"))
                return
            if path == "/api/effort/low/manage":
                act = query.get("action", ["toggle"])[0]
                cid = query.get("chat_id", [""])[0]
                lbl = query.get("label", [""])[0]
                self._send_json_response(dispatch_webui_api(agent_id, "manage_low_effort_api", action=act, chat_id=cid, label=lbl))
                return
            if path == "/api/sister":
                self._send_json_response(dispatch_webui_api(agent_id, "get_sister_overview"))
                return
            if path == "/api/sister/trigger":
                topic = query.get("topic_hint", [""])[0]
                force_flag = query.get("force", ["1"])[0]
                self._send_json_response(dispatch_webui_api(agent_id, "trigger_sister_chat_api", topic_hint=topic, force=force_flag))
                return
            if path == "/api/libido":
                self._send_json_response(dispatch_webui_api(agent_id, "get_libido_overview"))
                return
            if path == "/api/libido/manage":
                self._send_json_response(dispatch_webui_api(
                    agent_id,
                    "manage_libido_api",
                    action=query.get("action", ["event"])[0],
                    value=int(query.get("value", [0])[0]),
                    delta=int(query.get("delta", [0])[0]),
                    note=query.get("note", ["__KEEP__"])[0],
                    user_id=query.get("user_id", [""])[0],
                    label=query.get("label", [""])[0],
                    enabled=query.get("enabled", [""])[0],
                    private_only=query.get("private_only", [""])[0],
                    baseline=query.get("baseline", [""])[0],
                    season_start_day=query.get("season_start_day", [""])[0],
                    season_days=query.get("season_days", [""])[0],
                ))
                return
            if path == "/api/deskpet":
                self._send_json_response(dispatch_webui_api(agent_id, "get_deskpet_overview_api"))
                return
            if path == "/api/deskpet/manage":
                self._send_json_response(dispatch_webui_api(
                    agent_id,
                    "manage_deskpet_api",
                    action=query.get("action", ["update_prefs"])[0],
                    proactive_peek=query.get("proactive_peek", [""])[0],
                    allow_in_game=query.get("allow_in_game", [""])[0],
                    normal_interval_sec=query.get("normal_interval_sec", [""])[0],
                    game_interval_sec=query.get("game_interval_sec", [""])[0],
                    cua_enabled=query.get("cua_enabled", [""])[0],
                    cua_control=query.get("cua_control", [""])[0],
                    cua_permission=query.get("cua_permission", [""])[0],
                    scale=query.get("scale", [""])[0],
                    roam=query.get("roam", [""])[0],
                    pass_when_fullscreen=query.get("pass_when_fullscreen", [""])[0],
                    talk_hotkey=query.get("talk_hotkey", [""])[0],
                    talk_mode=query.get("talk_mode", [""])[0],
                    type_hotkey=query.get("type_hotkey", [""])[0],
                    type_key_enabled=query.get("type_key_enabled", [""])[0],
                    script=query.get("script", [""])[0],
                    emotion=query.get("emotion", ["auto"])[0],
                ))
                return

            self.send_error(404, "API Endpoint Not Found")
        except Exception as e:
            self._send_json_response({"success": False, "error": str(e)}, status_code=500)


def run_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT):
    engine_name = "FastAPI + Uvicorn (ASGI / WebSocket 全双工流)" if HAS_FASTAPI else "Python 原生 ThreadingHTTPServer"
    agents_str = ", ".join(a["agent_id"] for a in list_agents_payload().get("agents", []))

    print("\n" + "="*65)
    print(" 🌟 qqAgent 多智能体认知与情绪可视化仪表盘 (B1 统一控制台)")
    print("="*65)
    print(f" 🚀 驱动引擎   : {engine_name}")
    print(f" 🤖 已发现成员 : {agents_str}")
    print(f" 🌐 监听地址   : http://{host}:{port}")
    print(f" 💻 本地访问   : http://127.0.0.1:{port}")
    print(f" 🔒 Tailscale  : http://YOUR_EDGE_NODE_IP:{port} (笔记本/手机直连)")
    if HAS_FASTAPI:
        print(f" 📖 交互式文档 : http://127.0.0.1:{port}/docs")
    print("="*65 + "\n")

    if HAS_FASTAPI:
        import uvicorn
        app = create_fastapi_app()
        uvicorn.run(app, host=host, port=port, log_level="warning")
    else:
        server_address = (host, port)
        httpd = ThreadingHTTPServer(server_address, NativeWebUIHandler)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            httpd.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="qqAgent 多智能体 WebUI 服务端")
    parser.add_argument("--host", default=DEFAULT_HOST, help="绑定 IP，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="绑定端口，默认 8088")
    args = parser.parse_args()

    run_server(args.host, args.port)
