"""
social/qzone.py — QQ 空间认证与协议封装

管理 Cookie 获取、bkn/g_tk 计算 (BKDR hash 5381)、
window.g_qzonetoken 爬取提取、发说说、点赞、发表评论的 HTTP 请求。
管理 qzone_history.json 的落盘与查询。
"""
import os
import re
import sys
import json
import time
import base64
import datetime
import httpx
from config import (
    AGENT_ID, AGENT_NAME, ONEBOT_HTTP_URL, NAPCAT_TOKEN, BOT_QQ,
    QZONE_HISTORY_FILE, QZONE_OBSERVER_STATE_FILE, SEEN_FRIEND_FEEDS_FILE
)

# 缓存 Qzone 凭证 (cookies, g_tk, qzonetoken, uin, expire_at, ...)
_QZONE_AUTH_CACHE = {
    "cookies": "",
    "g_tk": 0,
    "qzonetoken": "",
    "uin": BOT_QQ,
    "raw_cookie_keys": [],
    "supplemented_uin": False,
    "has_skey": False,
    "has_pskey": False,
    "home_logged_in": False,
    "expire_at": 0.0
}


def invalidate_qzone_auth_cache() -> None:
    """清空 Qzone 内存凭证缓存，强制下次请求重新向 OneBot 拉取 Cookie。"""
    _QZONE_AUTH_CACHE["cookies"] = ""
    _QZONE_AUTH_CACHE["g_tk"] = 0
    _QZONE_AUTH_CACHE["qzonetoken"] = ""
    _QZONE_AUTH_CACHE["expire_at"] = 0.0


def _strip_uin_prefix(val: str) -> str:
    s = str(val or "").strip()
    if s.startswith("o"):
        s = s[1:].lstrip("0") or s[1:]
    return s if s.isdigit() else ""


def normalize_qzone_cookies(raw_cookies: str, fallback_uin: str = "") -> dict:
    """
    标准化 QZone Cookie 串：
    兼容 SnowLuma 仅返回裸 `p_skey=...`（缺少 `uin`/`p_uin`/`skey`）的场景，
    自动补全 `uin=o<QQ>; p_uin=o<QQ>;` 而不产生重复键。
    """
    pairs = []
    raw_keys = []
    for seg in str(raw_cookies or "").split(";"):
        part = seg.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            continue
        raw_keys.append(k)
        pairs.append((k, v))

    kv_map = {}
    for k, v in pairs:
        if k not in kv_map or (not kv_map[k] and v):
            kv_map[k] = v

    uin = (
        _strip_uin_prefix(kv_map.get("uin", ""))
        or _strip_uin_prefix(kv_map.get("p_uin", ""))
        or _strip_uin_prefix(str(fallback_uin or ""))
        or _strip_uin_prefix(str(BOT_QQ or ""))
        or str(fallback_uin or BOT_QQ or "").strip()
    )

    p_skey = kv_map.get("p_skey", "")
    skey = kv_map.get("skey", "")

    need_uin = not bool(kv_map.get("uin"))
    need_puin = not bool(kv_map.get("p_uin"))
    supplemented = False

    prefix_pairs = []
    if uin and uin.isdigit():
        if need_uin:
            prefix_pairs.append(("uin", f"o{uin}"))
            supplemented = True
        if need_puin:
            prefix_pairs.append(("p_uin", f"o{uin}"))
            supplemented = True

    filtered_pairs = []
    seen_out = set()
    for k, v in prefix_pairs + pairs:
        if not v:
            continue
        if k in seen_out:
            continue
        seen_out.add(k)
        filtered_pairs.append(f"{k}={v}")

    return {
        "cookies": "; ".join(filtered_pairs),
        "uin": uin,
        "p_skey": p_skey,
        "skey": skey,
        "raw_keys": raw_keys,
        "supplemented_uin": supplemented,
    }


def calc_qzone_gtk(key: str) -> int:
    """计算 QQ 空间的 g_tk / bkn Hash"""
    h = 5381
    for ch in key:
        h += (h << 5) + ord(ch)
    return h & 0x7fffffff


async def get_qzone_auth(force_refresh: bool = False) -> dict | None:
    """从 OneBot 动态获取 qzone.qq.com 的 Cookie，自动补全 uin/p_uin 并计算 g_tk 与 qzonetoken"""
    global _QZONE_AUTH_CACHE
    now = time.time()
    if not force_refresh and _QZONE_AUTH_CACHE["cookies"] and _QZONE_AUTH_CACHE["expire_at"] > now:
        return _QZONE_AUTH_CACHE

    try:
        headers = {"Authorization": f"Bearer {NAPCAT_TOKEN}"}
        async with httpx.AsyncClient(timeout=10.0, headers=headers, trust_env=False) as client:
            raw_cookies = ""
            cred_token = 0

            resp = await client.post(f"{ONEBOT_HTTP_URL}/get_cookies", json={"domain": "qzone.qq.com"})
            if resp.status_code == 200:
                data = resp.json()
                if data.get("status") == "ok":
                    raw_cookies = str(data.get("data", {}).get("cookies", "") or "").strip()

            if not raw_cookies:
                cred_resp = await client.post(f"{ONEBOT_HTTP_URL}/get_credentials", json={"domain": "qzone.qq.com"})
                if cred_resp.status_code == 200:
                    cred_data = cred_resp.json()
                    if cred_data.get("status") == "ok":
                        d_obj = cred_data.get("data") or {}
                        raw_cookies = str(d_obj.get("cookies", "") or "").strip()
                        cred_token = int(d_obj.get("token") or d_obj.get("csrf_token") or 0)

            if not raw_cookies:
                return None

            fallback_uin = str(BOT_QQ or "").strip()
            if not fallback_uin.isdigit():
                try:
                    info_resp = await client.post(f"{ONEBOT_HTTP_URL}/get_login_info", json={})
                    if info_resp.status_code == 200:
                        info_data = info_resp.json()
                        if info_data.get("status") == "ok":
                            fallback_uin = str((info_data.get("data") or {}).get("user_id", "") or "").strip()
                except Exception:
                    pass

            norm = normalize_qzone_cookies(raw_cookies, fallback_uin=fallback_uin)
            cookies = norm["cookies"]
            uin = norm["uin"]
            p_skey = norm["p_skey"]
            skey = norm["skey"]
            gtk_key = p_skey or skey
            g_tk = calc_qzone_gtk(gtk_key) if gtk_key else cred_token

            # 访问空间首页提取 qzonetoken 并验证主页登录态
            qzonetoken = ""
            home_logged_in = False
            try:
                page_headers = {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    "Cookie": cookies
                }
                async with httpx.AsyncClient(timeout=10.0, headers=page_headers, follow_redirects=True, trust_env=False) as page_client:
                    home_resp = await page_client.get(f"https://user.qzone.qq.com/{uin}")
                    html_text = home_resp.text
                    token_match = re.search(r'window\.g_qzonetoken\s*=\s*\(function\(\)\s*\{\s*try\s*\{\s*return\s*["\']([^"\']+)["\']', html_text)
                    if not token_match:
                        token_match = re.search(r'g_qzonetoken\s*=\s*["\']([0-9a-zA-Z]+)["\']', html_text)
                    if token_match:
                        qzonetoken = token_match.group(1)

                    title_m = re.search(r'<title>([^<]*)</title>', html_text, re.IGNORECASE)
                    title_txt = title_m.group(1).strip() if title_m else ""
                    login_uin_m = re.search(r'g_iLoginUin\s*=\s*(\d+)', html_text)
                    home_logged_in = bool(
                        (login_uin_m and login_uin_m.group(1) == str(uin))
                        or (title_txt and "分享生活，留住感动" not in title_txt and (str(uin) in html_text or "的QQ空间" in title_txt))
                    )
            except Exception:
                pass

            _QZONE_AUTH_CACHE = {
                "cookies": cookies,
                "g_tk": g_tk,
                "qzonetoken": qzonetoken,
                "uin": uin,
                "raw_cookie_keys": norm["raw_keys"],
                "supplemented_uin": norm["supplemented_uin"],
                "has_skey": bool(skey),
                "has_pskey": bool(p_skey),
                "home_logged_in": home_logged_in,
                "expire_at": now + 1800.0  # 缓存 30 分钟
            }
            return _QZONE_AUTH_CACHE
    except Exception as e:
        sys.stderr.write(f"获取 Qzone 凭证异常: {e}\n")
        return None


# ============================================================
# 空间说说历史持久化
# ============================================================
def load_qzone_history() -> list:
    """加载空间说说历史"""
    if os.path.exists(QZONE_HISTORY_FILE):
        try:
            with open(QZONE_HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def save_qzone_history(history: list):
    """持久化空间说说历史"""
    try:
        with open(QZONE_HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except Exception as e:
        sys.stderr.write(f"保存空间日记历史异常: {e}\n")


def is_qzone_published_today(date_str: str) -> bool:
    """判断指定日期 (YYYY-MM-DD) 是否已真实成功发布到 QQ 空间云端（兼容旧历史记录）。"""
    target = str(date_str or "").strip()
    if not target:
        return False
    for d in load_qzone_history():
        if isinstance(d, dict) and d.get("date") == target and d.get("cloud_published", True):
            return True
    return False


def get_last_qzone_publish_status() -> dict:
    """从 qzone_observer_state.json 安全读取最近一次云端发说说结果记录。"""
    if os.path.exists(QZONE_OBSERVER_STATE_FILE):
        try:
            with open(QZONE_OBSERVER_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("last_publish"), dict):
                return data["last_publish"]
        except Exception:
            pass
    return {}


def record_last_qzone_publish_status(status: dict) -> None:
    """原子更新 qzone_observer_state.json 中的 last_publish 字段，完整保留其他巡检状态键。"""
    try:
        state = {}
        if os.path.exists(QZONE_OBSERVER_STATE_FILE):
            try:
                with open(QZONE_OBSERVER_STATE_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    state = loaded
            except Exception:
                state = {}
        state["last_publish"] = dict(status or {})
        os.makedirs(os.path.dirname(os.path.abspath(QZONE_OBSERVER_STATE_FILE)), exist_ok=True)
        tmp_path = QZONE_OBSERVER_STATE_FILE + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, QZONE_OBSERVER_STATE_FILE)
    except Exception as e:
        sys.stderr.write(f"保存空间最近发布状态异常: {e}\n")


# ============================================================
# 空间协议操作与辅助工具
# ============================================================
def _parse_cookie_val(cookies_str: str, key: str) -> str:
    """从 Cookie 字符串中提取指定键的值。"""
    if not cookies_str:
        return ""
    m = re.search(rf'(?:^|;\s*){re.escape(key)}=([^;]+)', cookies_str)
    return m.group(1).strip() if m else ""


def parse_qzone_jsonp(raw_text: str) -> dict:
    """
    剥离 QZone JSONP / HTML 回调外壳（如 _preloadCallback(...) / frameElement.callback({...})）
    并利用 JSONDecoder.raw_decode 精确解析嵌套 JSON 对象。解析失败返回 {}。
    """
    if not raw_text or not isinstance(raw_text, str):
        return {}
    stripped = raw_text.strip()
    try:
        direct = json.loads(stripped)
        if isinstance(direct, dict):
            return direct
    except Exception:
        pass

    decoder = json.JSONDecoder()
    # 1. 优先匹配回调形式 callback({...})
    for m in re.finditer(r'[A-Za-z0-9_$.]*[cC]allback\s*\(\s*\{', stripped):
        brace_idx = m.end() - 1
        try:
            obj, _ = decoder.raw_decode(stripped, brace_idx)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue

    # 2. 兜底扫描 JSON 起始位置，返回首个包含典型协议字段的字典
    target_keys = ("code", "ret", "tid", "t1_tid", "msglist")
    idx = 0
    while True:
        brace_idx = stripped.find("{", idx)
        if brace_idx < 0:
            break
        try:
            obj, _ = decoder.raw_decode(stripped, brace_idx)
            if isinstance(obj, dict) and any(k in obj for k in target_keys):
                return obj
        except Exception:
            pass
        idx = brace_idx + 1
    return {}


def _parse_qzone_cgi_response(raw_text: str, status_code: int) -> tuple[bool, int, str, dict]:
    """
    严格校验腾讯 QZone CGI 接口响应（彻底杜绝 HTTP 200 伴随 code=-3000 误判成功）。
    返回: (ok, code, msg, parsed_dict)
    """
    if int(status_code or 0) != 200:
        return False, -int(status_code or 0), f"HTTP {status_code}", {}

    parsed = parse_qzone_jsonp(raw_text)
    if "code" in parsed:
        try:
            code = int(parsed["code"])
        except Exception:
            code = -1
        ok = (code == 0)
    elif "ret" in parsed:
        try:
            code = int(parsed["ret"])
        except Exception:
            code = -1
        ok = (code == 0)
    else:
        snippet = str(raw_text or "").strip().replace("\n", " ")[:120]
        return False, -999, f"未识别响应格式: {snippet}", parsed

    msg = str(parsed.get("message") or parsed.get("msg") or "").strip()
    if not ok and not msg:
        msg = f"code={code}, subcode={parsed.get('subcode', 0)}"
    return ok, code, msg, parsed


def _is_qzone_auth_expired(code: int, parsed: dict, raw_text: str) -> bool:
    """判断 QZone 响应是否属于登录态缺失或过期。"""
    try:
        subcode = int((parsed or {}).get("subcode", 0) or 0)
    except Exception:
        subcode = 0
    txt = str(raw_text or "")
    return (
        code in (-3000, -4001, -10111)
        or subcode in (-4001, -3000)
        or "请先登录" in txt
        or "登录已过期" in txt
    )


async def upload_qzone_image(image_path: str, auth: dict) -> dict | None:
    """
    尝试将本地图片/表情包上传至 QQ 空间图床（up.qzone.qq.com/cgi-bin/upload/cgi_upload_image）。
    仅供带图发说说最佳努力尝试；任意异常或未返回有效 richval/pic_bo 一律返回 None，调用方自动降级纯文本。
    """
    if not image_path or not os.path.isfile(image_path) or not auth:
        return None
    try:
        file_size = os.path.getsize(image_path)
        if file_size <= 0 or file_size > 8 * 1024 * 1024:
            return None
        with open(image_path, "rb") as f:
            b64_data = base64.b64encode(f.read()).decode("ascii")

        cookies_str = auth.get("cookies", "")
        skey = _parse_cookie_val(cookies_str, "skey")
        p_skey = _parse_cookie_val(cookies_str, "p_skey")
        uin = str(auth.get("uin", BOT_QQ))
        g_tk = auth.get("g_tk", 0)
        qzonetoken = auth.get("qzonetoken", "")

        url = f"https://up.qzone.qq.com/cgi-bin/upload/cgi_upload_image?g_tk={g_tk}"
        if qzonetoken:
            url += f"&qzonetoken={qzonetoken}"

        payload = {
            "filename": os.path.basename(image_path),
            "uin": uin,
            "skey": skey,
            "zzpaneluin": uin,
            "zzpanelkey": "",
            "p_uin": f"o{uin}" if uin.isdigit() else uin,
            "p_skey": p_skey,
            "qzonetoken": qzonetoken,
            "uploadtype": "1",
            "albumtype": "7",
            "exttype": "0",
            "refer": "shuoshuo",
            "output_type": "jsonhtml",
            "charset": "utf-8",
            "output_charset": "utf-8",
            "upload_hd": "1",
            "hd_width": "2048",
            "hd_height": "10000",
            "hd_quality": "96",
            "backUrls": "http://upbak.qq.com/null.html",
            "url": f"https://up.qzone.qq.com/cgi-bin/upload/cgi_upload_image?g_tk={g_tk}",
            "base64": "1",
            "jsonhtml_callback": "callback",
            "picfile": b64_data,
            "qzreferrer": "https://user.qzone.qq.com/proxy/domain/qzs.qq.com/qzone/v6/friend_album/index.html",
        }
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Origin": "https://user.qzone.qq.com",
            "Referer": f"https://user.qzone.qq.com/{uin}",
            "Cookie": cookies_str,
        }
        async with httpx.AsyncClient(timeout=18.0, headers=headers, trust_env=False) as client:
            resp = await client.post(url, data=payload)
            if resp.status_code != 200:
                sys.stderr.write(f"⚠️ [QZone图床] HTTP {resp.status_code} (has_skey={bool(skey)})，将降级纯文本\n")
                return None
            # cgi_upload_image output_type=jsonhtml 常在 HTML script 内回调 frameElement.callback({...})
            parsed = parse_qzone_jsonp(resp.text)
            if not isinstance(parsed, dict) or int(parsed.get("ret", -1)) != 0:
                ret_code = parsed.get("ret", parsed.get("code", -1)) if isinstance(parsed, dict) else -1
                err_msg = (parsed.get("msg") or parsed.get("message") or "") if isinstance(parsed, dict) else ""
                sys.stderr.write(
                    f"⚠️ [QZone图床] 上传被拒 ret={ret_code}, msg={err_msg or resp.text[:120]} "
                    f"(has_skey={bool(skey)})，将自动降级纯文本\n"
                )
                return None

            data = parsed.get("data") or {}
            albumid = data.get("albumid", "")
            lloc = data.get("lloc", "")
            sloc = data.get("sloc", lloc)
            pic_type = data.get("type", 1)
            width = data.get("width", 0)
            height = data.get("height", 0)
            pic_url = str(data.get("url", ""))
            bo_match = re.search(r'bo=([^&]+)', pic_url)
            pic_bo = bo_match.group(1) if bo_match else str(data.get("bo", ""))
            if not (albumid and lloc):
                sys.stderr.write("⚠️ [QZone图床] 返回缺少 albumid/lloc，将自动降级纯文本\n")
                return None

            richval = f",{albumid},{lloc},{sloc},{pic_type},{width},{height},,{width},{height}"
            return {"richval": richval, "pic_bo": pic_bo, "url": pic_url}
    except Exception as e:
        sys.stderr.write(f"⚠️ [QZone图床] 上传图片失败（将自动降级为纯文本）: {e}\n")
        return None


async def post_qzone_feed(
    content: str,
    mood: str,
    topics: list,
    caller: str,
    image_path: str = "",
) -> dict:
    """
    发布 QQ 空间说说。
    若传入 `image_path` 会尝试上传配图并附加 richtype/richval，若上传或带图发布失败则自动降级纯文字说说。
    仅当腾讯接口真正返回 code==0 时才写入 qzone_history.json，并记录 last_publish 状态。
    """
    # 统一采用北京时间 (UTC+8)
    now_dt = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)
    now_date = now_dt.strftime("%Y-%m-%d")
    now_time = now_dt.strftime("%H:%M:%S")
    diary_id = f"qzone_{now_dt.strftime('%Y%m%d_%H%M%S')}"

    # 系统定时日记防重复发布熔断 (仅认云端已发布记录；主人手动发布不受此限制)
    history = load_qzone_history()
    if caller == "system" and is_qzone_published_today(now_date):
        print(f"🛑 [QZone熔断] 今日 ({now_date}) 已经存在云端发布成功的空间日记，拒绝系统定时任务重复发布！")
        return {
            "success": False,
            "cloud_published": False,
            "code": -409,
            "error": "already_published_today",
            "message": f"今日 ({now_date}) 已经发布过空间日记，拒绝重复发布。",
            "total_count": len(history)
        }

    # 规范化话题标签：确保必然携带 #空友爱看# 公域召回锚点
    clean_topics = []
    for t in (topics or []):
        t_clean = str(t).strip().strip("#").strip()
        if t_clean and t_clean not in clean_topics:
            clean_topics.append(t_clean)
    if "空友爱看" not in clean_topics:
        clean_topics.insert(0, "空友爱看")
    if len(clean_topics) == 1:
        clean_topics.append("猫猫日常" if AGENT_ID == "mi" else f"{AGENT_NAME}日常")

    raw_body = content.strip()
    missing_hashtags = [f"#{t}#" for t in clean_topics[:3] if f"#{t}#" not in raw_body]
    final_cloud_content = f"{raw_body}\n{' '.join(missing_hashtags)}" if missing_hashtags else raw_body

    entry = {
        "id": diary_id,
        "date": now_date,
        "time": now_time,
        "content": raw_body,
        "mood": mood.strip(),
        "topics": clean_topics,
        "caller": caller or "system",
        "cloud_published": True,
    }

    last_err_code = -1
    last_err_msg = "未知发布错误"

    try:
        for attempt in range(2):
            auth = await get_qzone_auth(force_refresh=(attempt > 0))
            if not auth:
                last_err_code = -101
                last_err_msg = "未能从 OneBot 获取到 QZone 登录 Cookie"
                record_last_qzone_publish_status({
                    "date": now_date,
                    "ts": time.time(),
                    "ok": False,
                    "code": last_err_code,
                    "error": last_err_msg,
                    "tid": "",
                    "has_image": False,
                    "caller": caller or "system",
                })
                return {
                    "success": False,
                    "cloud_published": False,
                    "code": last_err_code,
                    "error": last_err_msg,
                    "message": f"❌ QQ 空间发布失败 (code={last_err_code}): {last_err_msg}",
                    "total_count": len(history),
                }

            url = f"https://user.qzone.qq.com/proxy/domain/taotao.qzone.qq.com/cgi-bin/emotion_cgi_publish_v6?g_tk={auth['g_tk']}"
            if auth.get("qzonetoken"):
                url += f"&qzonetoken={auth['qzonetoken']}"

            data = {
                "syn_tweet_verson": "1",
                "paramstr": "1",
                "con": final_cloud_content,
                "feedversion": "1",
                "ver": "1",
                "ugc_right": "1",          # 1 = 所有人可见（公域推荐硬性前提）
                "sync_to_public": "1",     # 主动声明同步至空间公域流
                "is_recommend": "1",       # 允许推荐至空友爱看发现池
                "to_sign": "0",
                "hostuin": auth["uin"],
                "code_version": "1",
                "format": "fs",
                "qzreferrer": f"https://user.qzone.qq.com/{auth['uin']}"
            }
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Origin": "https://user.qzone.qq.com",
                "Referer": f"https://user.qzone.qq.com/{auth['uin']}",
                "Cookie": auth["cookies"]
            }

            uploaded_pic = None
            if image_path and os.path.isfile(image_path):
                uploaded_pic = await upload_qzone_image(image_path, auth)
                if uploaded_pic:
                    data["richtype"] = "1"
                    data["richval"] = uploaded_pic["richval"]
                    if uploaded_pic.get("pic_bo"):
                        data["pic_bo"] = uploaded_pic["pic_bo"]

            async with httpx.AsyncClient(timeout=15.0, headers=headers, trust_env=False) as client:
                resp = await client.post(url, data=data)
                resp_text = resp.text
                ok_flag, code, err_msg, parsed = _parse_qzone_cgi_response(resp_text, resp.status_code)

                # 若带图尝试被拒绝，且并非登录态失效，则清掉图片参数纯文本重试一次
                if not ok_flag and uploaded_pic and not _is_qzone_auth_expired(code, parsed, resp_text):
                    sys.stderr.write(f"⚠️ [QZone发说说] 带图发布被拒 (code={code}, {err_msg})，尝试纯文本发布...\n")
                    data.pop("richtype", None)
                    data.pop("richval", None)
                    data.pop("pic_bo", None)
                    uploaded_pic = None
                    resp = await client.post(url, data=data)
                    resp_text = resp.text
                    ok_flag, code, err_msg, parsed = _parse_qzone_cgi_response(resp_text, resp.status_code)

            if ok_flag:
                feed_tid = str(
                    parsed.get("tid")
                    or parsed.get("t1_tid")
                    or (parsed.get("data") or {}).get("tid")
                    or ""
                ).strip()
                if not feed_tid:
                    tid_match = re.search(r'["\']?(?:t1_)?tid["\']?\s*[:=]\s*["\']([0-9a-zA-Z_-]{6,64})["\']', resp_text)
                    feed_tid = tid_match.group(1) if tid_match else ""
                if feed_tid:
                    entry["tid"] = feed_tid
                if uploaded_pic:
                    entry["has_image"] = True

                history.append(entry)
                save_qzone_history(history)
                record_last_qzone_publish_status({
                    "date": now_date,
                    "ts": time.time(),
                    "ok": True,
                    "code": 0,
                    "error": "",
                    "tid": feed_tid,
                    "has_image": bool(uploaded_pic),
                    "caller": caller or "system",
                })

                if feed_tid:
                    try:
                        await like_friend_feed(auth["uin"], feed_tid)
                        print(f"🔥 [空友爱看冷启动] 已自动为 {AGENT_NAME} 新说说 (tid={feed_tid}) 点上首赞破蛋！")
                    except Exception as like_err:
                        print(f"⚠️ [空友爱看冷启动] 自赞略过: {like_err}")

                pic_suffix = "（附带空间表情配图）" if uploaded_pic else ""
                return {
                    "success": True,
                    "cloud_published": True,
                    "code": 0,
                    "tid": feed_tid,
                    "has_image": bool(uploaded_pic),
                    "topics": clean_topics,
                    "message": (
                        f"成功发布 QQ 空间说说{pic_suffix}并投递至『空友爱看』公域池（附带标签: {' '.join(f'#{t}#' for t in clean_topics[:3])}）！"
                        f"已完整沉淀入空间专属记忆库（共收录 {len(history)} 篇日记）。"
                    ),
                    "total_count": len(history)
                }

            last_err_code = code
            last_err_msg = err_msg
            if attempt == 0 and _is_qzone_auth_expired(code, parsed, resp_text):
                sys.stderr.write(f"⚠️ [QZone发说说] 凭证疑似失效 (code={code}, {err_msg})，清空缓存并刷新重试...\n")
                invalidate_qzone_auth_cache()
                continue
            break

        record_last_qzone_publish_status({
            "date": now_date,
            "ts": time.time(),
            "ok": False,
            "code": last_err_code,
            "error": last_err_msg,
            "tid": "",
            "has_image": False,
            "caller": caller or "system",
        })
        return {
            "success": False,
            "cloud_published": False,
            "code": last_err_code,
            "error": last_err_msg,
            "message": f"❌ QQ 空间云端发布失败 (code={last_err_code}): {last_err_msg}",
            "total_count": len(history)
        }
    except Exception as e:
        last_err_code = -500
        last_err_msg = str(e)
        record_last_qzone_publish_status({
            "date": now_date,
            "ts": time.time(),
            "ok": False,
            "code": last_err_code,
            "error": last_err_msg,
            "tid": "",
            "has_image": False,
            "caller": caller or "system",
        })
        return {
            "success": False,
            "cloud_published": False,
            "code": last_err_code,
            "error": last_err_msg,
            "message": f"❌ QQ 空间云端发布异常: {last_err_msg}",
            "total_count": len(history)
        }


async def like_friend_feed(friend_uin: str, feed_tid: str) -> dict:
    """为好友空间说说点赞"""
    clean_uin = str(friend_uin).strip()
    clean_tid = str(feed_tid).strip()

    try:
        for attempt in range(2):
            auth = await get_qzone_auth(force_refresh=(attempt > 0))
            if not auth:
                return {"success": False, "code": -101, "error": "未能获取 QQ 空间凭证", "message": "点赞失败：未能获取 QQ 空间凭证。"}

            url = "https://h5.qzone.qq.com/proxy/domain/w.qzone.qq.com/cgi-bin/likes/internal_dolike_app"
            params = {"g_tk": str(auth["g_tk"])}
            if auth.get("qzonetoken"):
                params["qzonetoken"] = auth["qzonetoken"]

            unikey = f"http://user.qzone.qq.com/{clean_uin}/mood/{clean_tid}"
            data = {
                "opuin": auth["uin"],
                "unikey": unikey,
                "curkey": unikey,
                "appid": "311",
                "opr_type": "1",
                "format": "json"
            }
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Origin": "https://user.qzone.qq.com",
                "Referer": f"https://user.qzone.qq.com/{auth['uin']}",
                "Cookie": auth["cookies"]
            }
            async with httpx.AsyncClient(timeout=10.0, headers=headers, trust_env=False) as client:
                resp = await client.post(url, params=params, data=data)
                ok_flag, code, err_msg, parsed = _parse_qzone_cgi_response(resp.text, resp.status_code)

            if ok_flag:
                return {"success": True, "code": 0, "message": f"已成功为熟人好友({clean_uin})的说说点赞！"}
            if attempt == 0 and _is_qzone_auth_expired(code, parsed, resp.text):
                invalidate_qzone_auth_cache()
                continue
            return {
                "success": False,
                "code": code,
                "error": err_msg,
                "message": f"点赞失败 (code={code}): {err_msg}",
            }
    except Exception as e:
        return {"success": False, "code": -500, "error": str(e), "message": f"点赞失败: {str(e)}"}


async def comment_friend_feed(friend_uin: str, feed_tid: str, comment_text: str) -> dict:
    """为好友空间说说发表评论"""
    clean_uin = str(friend_uin).strip()
    clean_tid = str(feed_tid).strip()

    try:
        for attempt in range(2):
            auth = await get_qzone_auth(force_refresh=(attempt > 0))
            if not auth:
                return {"success": False, "code": -101, "error": "未能获取 QQ 空间凭证", "message": "评论失败：未能获取 QQ 空间凭证。"}

            url = f"https://user.qzone.qq.com/proxy/domain/taotao.qq.com/cgi-bin/emotion_cgi_addcomment_v6?g_tk={auth['g_tk']}"
            if auth.get("qzonetoken"):
                url += f"&qzonetoken={auth['qzonetoken']}"

            data = {
                "topicId": f"{clean_uin}_{clean_tid}",
                "content": comment_text.strip(),
                "hostUin": clean_uin,
                "uin": auth["uin"],
                "format": "fs",
                "fupdate": "1",
                "inCharset": "utf-8",
                "outCharset": "utf-8",
                "qzreferrer": f"https://user.qzone.qq.com/{clean_uin}"
            }
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Origin": "https://user.qzone.qq.com",
                "Referer": f"https://user.qzone.qq.com/{clean_uin}",
                "Cookie": auth["cookies"]
            }
            async with httpx.AsyncClient(timeout=10.0, headers=headers, trust_env=False) as client:
                resp = await client.post(url, data=data)
                ok_flag, code, err_msg, parsed = _parse_qzone_cgi_response(resp.text, resp.status_code)

            if ok_flag:
                return {"success": True, "code": 0, "message": f"已成功发表评论给好友({clean_uin})！评论内容: \"{comment_text}\""}
            if attempt == 0 and _is_qzone_auth_expired(code, parsed, resp.text):
                invalidate_qzone_auth_cache()
                continue
            return {
                "success": False,
                "code": code,
                "error": err_msg,
                "message": f"评论发表失败 (code={code}): {err_msg}",
            }
    except Exception as e:
        return {"success": False, "code": -500, "error": str(e), "message": f"评论发表失败: {str(e)}"}


async def fetch_user_qzone_feeds(target_uin: str, count: int = 8, *, anonymous: bool = False) -> dict:
    """
    拉取指定 QQ 好友的空间说说列表（emotion_cgi_msglist_v6）。
    """
    clean_uin = str(target_uin or "").strip()
    if not clean_uin.isdigit():
        return {"ok": False, "uin": clean_uin, "permission_denied": False, "auth_expired": False, "code": -400, "feeds": [], "error": "无效的 QQ 号"}

    try:
        parsed = {}
        resp_text = ""
        for attempt in range(2):
            # 匿名回读用于确认缺少 per-post 可见性标记的动态。此请求不加载或发送账号凭证。
            auth = {"g_tk": 5381} if anonymous else await get_qzone_auth(force_refresh=(attempt > 0))
            if not auth:
                return {"ok": False, "uin": clean_uin, "permission_denied": False, "auth_expired": True, "code": -101, "feeds": [], "error": "未能获取 QQ 空间凭证"}

            url = "https://user.qzone.qq.com/proxy/domain/taotao.qq.com/cgi-bin/emotion_cgi_msglist_v6"
            params = {
                "uin": clean_uin,
                "ftype": "0",
                "sort": "0",
                "pos": "0",
                "num": str(max(1, min(20, int(count)))),
                "replynum": "3",
                "g_tk": str(auth["g_tk"]),
                "callback": "_preloadCallback",
                "code_version": "1",
                "format": "jsonp",
                "need_private_comment": "0" if anonymous else "1",
            }
            if auth.get("qzonetoken"):
                params["qzonetoken"] = auth["qzonetoken"]

            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Origin": "https://user.qzone.qq.com",
                "Referer": f"https://user.qzone.qq.com/{clean_uin}",
            }
            if not anonymous:
                headers["Cookie"] = auth["cookies"]
            async with httpx.AsyncClient(timeout=12.0, headers=headers, trust_env=False) as client:
                resp = await client.get(url, params=params)
                resp_text = resp.text
                if resp.status_code != 200:
                    return {
                        "ok": False,
                        "uin": clean_uin,
                        "permission_denied": False,
                        "auth_expired": False,
                        "code": -int(resp.status_code),
                        "feeds": [],
                        "error": f"HTTP {resp.status_code}",
                    }

            parsed = parse_qzone_jsonp(resp_text)
            if not parsed:
                return {"ok": False, "uin": clean_uin, "permission_denied": False, "auth_expired": False, "code": -999, "feeds": [], "error": "响应 JSONP 解析为空"}

            code = int(parsed.get("code", -1))
            if code != 0:
                if not anonymous and attempt == 0 and _is_qzone_auth_expired(code, parsed, resp_text):
                    invalidate_qzone_auth_cache()
                    continue
                subcode = int(parsed.get("subcode", 0) or 0)
                msg = str(parsed.get("message", "") or "")
                denied = code in (-10031, -4009, -4003) or "权限" in msg or "访问" in msg
                auth_exp = _is_qzone_auth_expired(code, parsed, resp_text)
                return {
                    "ok": False,
                    "uin": clean_uin,
                    "permission_denied": denied,
                    "auth_expired": auth_exp,
                    "code": code,
                    "feeds": [],
                    "error": msg or f"QZone code={code}, subcode={subcode}",
                }
            break

        raw_msglist = parsed.get("msglist") or []
        feeds = []
        for item in raw_msglist:
            if not isinstance(item, dict):
                continue
            tid = str(item.get("tid", "")).strip()
            if not tid:
                continue
            content = str(item.get("content", "") or "").strip()
            # 部分转发说说正文在 rt_con
            rt_con = item.get("rt_con")
            if isinstance(rt_con, dict) and rt_con.get("content"):
                rt_txt = str(rt_con.get("content", "")).strip()
                if rt_txt:
                    content = f"{content} [转发: {rt_txt}]".strip() if content else f"[转发: {rt_txt}]"
            pics = item.get("pic") or []
            if not isinstance(pics, list):
                pics = []
            image_urls = []
            for pic in pics[:4]:
                if isinstance(pic, dict):
                    for key in ("url2", "url1", "smallurl", "url3"):
                        pic_url = pic.get(key)
                        if isinstance(pic_url, str) and pic_url.strip():
                            image_urls.append(pic_url.strip())
                            break
            rights = item.get("ugc_right")
            comments_preview = []
            for c in (item.get("commentlist") or [])[:3]:
                if isinstance(c, dict):
                    comments_preview.append({
                        "uin": str(c.get("uin", "")),
                        "name": str(c.get("name", "")),
                        "content": str(c.get("content", "")),
                    })
            feeds.append({
                "tid": tid,
                "uin": str(item.get("uin", clean_uin)),
                "nickname": str(item.get("name", "")),
                "content": content,
                "created_time": int(item.get("created_time", 0) or 0),
                "has_images": len(pics) > 0,
                "image_count": len(pics),
                "image_urls": image_urls,
                "is_public": anonymous if rights is None else str(rights) == "1",
                "visibility_unknown": rights is None and not anonymous,
                "like_count": int(item.get("likeTotal", item.get("cmtnum", 0)) or 0),
                "comments_preview": comments_preview,
            })

        return {"ok": True, "uin": clean_uin, "permission_denied": False, "auth_expired": False, "code": 0, "feeds": feeds, "error": ""}
    except Exception as e:
        return {"ok": False, "uin": clean_uin, "permission_denied": False, "auth_expired": False, "code": -500, "feeds": [], "error": f"拉取空间异常: {e}"}


async def diagnose_qzone_connectivity() -> dict:
    """
    【纯只读 QQ 空间连通性与配置诊断】
    严禁发送说说、点赞或评论，仅校验：
    1) OneBot Cookie 获取与 uin/p_uin 标准化补全情况；
    2) user.qzone.qq.com 首页登录态识别；
    3) 自身说说列表只读接口 (emotion_cgi_msglist_v6) code==0 连通性；
    4) 本地空间记忆库与巡检状态摘要。
    """
    now_utc8 = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)
    today_str = now_utc8.strftime("%Y-%m-%d")

    auth = await get_qzone_auth(force_refresh=True)
    history = load_qzone_history()
    today_published = is_qzone_published_today(today_str)

    obs_state = {}
    if os.path.exists(QZONE_OBSERVER_STATE_FILE):
        try:
            with open(QZONE_OBSERVER_STATE_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                obs_state = loaded
        except Exception:
            obs_state = {}

    today_slots = (obs_state.get("completed_slots") or {}).get(today_str, [])
    seen_tid_count = len(obs_state.get("seen_tids") or {})
    recent_logs = obs_state.get("recent_logs") or []
    last_patrol = recent_logs[-1] if recent_logs else {}
    last_publish = obs_state.get("last_publish") if isinstance(obs_state.get("last_publish"), dict) else {}

    if not auth:
        return {
            "ok": False,
            "agent_name": AGENT_NAME,
            "uin": str(BOT_QQ or ""),
            "onebot_ok": False,
            "raw_cookie_keys": [],
            "supplemented_uin": False,
            "has_pskey": False,
            "has_skey": False,
            "g_tk": 0,
            "home_logged_in": False,
            "self_feed_ok": False,
            "self_feed_code": -101,
            "self_feed_error": "OneBot 未返回有效 qzone.qq.com Cookie",
            "latest_feed_time": "",
            "latest_feed_has_image": False,
            "today_published": today_published,
            "history_count": len(history),
            "today_slots_done": today_slots,
            "seen_tid_count": seen_tid_count,
            "last_patrol": last_patrol,
            "last_publish": last_publish,
        }

    uin = str(auth.get("uin") or BOT_QQ or "").strip()
    feed_res = await fetch_user_qzone_feeds(uin, count=3)
    feeds = feed_res.get("feeds") or []
    latest_feed_time = ""
    latest_feed_has_image = False
    if feeds:
        ts = int(feeds[0].get("created_time", 0) or 0)
        if ts > 0:
            dt = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc) + datetime.timedelta(hours=8)
            latest_feed_time = dt.strftime("%Y-%m-%d %H:%M:%S")
        latest_feed_has_image = bool(feeds[0].get("has_images", False))

    overall_ok = bool(auth.get("has_pskey") or auth.get("has_skey")) and bool(feed_res.get("ok"))
    return {
        "ok": overall_ok,
        "agent_name": AGENT_NAME,
        "uin": uin,
        "onebot_ok": True,
        "raw_cookie_keys": list(auth.get("raw_cookie_keys") or []),
        "supplemented_uin": bool(auth.get("supplemented_uin", False)),
        "has_pskey": bool(auth.get("has_pskey", False)),
        "has_skey": bool(auth.get("has_skey", False)),
        "g_tk": int(auth.get("g_tk", 0) or 0),
        "home_logged_in": bool(auth.get("home_logged_in", False)),
        "self_feed_ok": bool(feed_res.get("ok", False)),
        "self_feed_code": int(feed_res.get("code", -1)),
        "self_feed_error": str(feed_res.get("error", "") or ""),
        "latest_feed_time": latest_feed_time,
        "latest_feed_has_image": latest_feed_has_image,
        "today_published": today_published,
        "history_count": len(history),
        "today_slots_done": today_slots,
        "seen_tid_count": seen_tid_count,
        "last_patrol": last_patrol,
        "last_publish": last_publish,
    }


def format_qzone_diagnosis_report(diag: dict) -> str:
    """将 diagnose_qzone_connectivity() 的结果格式化为中性简洁的中文诊断报告。"""
    name = str(diag.get("agent_name") or AGENT_NAME or "Agent")
    uin = str(diag.get("uin") or BOT_QQ or "-")
    status_icon = "✅ 正常" if diag.get("ok") else "❌ 异常"

    raw_keys = ", ".join(diag.get("raw_cookie_keys") or []) or "无"
    supp_note = "是（已自动补全 uin/p_uin）" if diag.get("supplemented_uin") else "否"
    skey_note = "有" if diag.get("has_skey") else "无（图床若受限将自动降级纯文）"

    feed_status = (
        "正常 (code=0)"
        if diag.get("self_feed_ok")
        else f"失败 (code={diag.get('self_feed_code')}: {diag.get('self_feed_error')})"
    )

    lines = [
        f"【{name} ({uin}) QQ 空间诊断】{status_icon}",
        f"1. OneBot Cookie：{'已获取' if diag.get('onebot_ok') else '获取失败'} | 原始键: {raw_keys}",
        f"   - 自动补全 uin/p_uin：{supp_note} | p_skey: {'有' if diag.get('has_pskey') else '无'} | skey: {skey_note} | g_tk: {diag.get('g_tk', 0)}",
        f"2. 空间主页登录态：{'已识别登录' if diag.get('home_logged_in') else '未识别'}",
        f"3. 空间列表接口：{feed_status}",
    ]
    if diag.get("latest_feed_time"):
        pic_txt = "含图" if diag.get("latest_feed_has_image") else "纯文"
        lines.append(f"   - 最近一条云端说说：{diag['latest_feed_time']} ({pic_txt})")

    slots = ", ".join(diag.get("today_slots_done") or []) or "暂无"
    lines.append(
        f"4. 今日日记与巡检：今日已发={ '是' if diag.get('today_published') else '否' } | 历史库={diag.get('history_count', 0)}篇 | 今日巡检档期=[{slots}] | 已读tid={diag.get('seen_tid_count', 0)}"
    )

    last_pub = diag.get("last_publish") or {}
    if last_pub:
        pub_res = "成功" if last_pub.get("ok") else f"失败(code={last_pub.get('code')}: {last_pub.get('error', '')})"
        lines.append(f"   - 最近发帖记录：[{last_pub.get('date', '-')}] {pub_res}")

    last_pat = diag.get("last_patrol") or {}
    if last_pat:
        lines.append(f"   - 最近巡检记录：[{last_pat.get('time_str', '-')}] {last_pat.get('summary', '')}")

    return "\n".join(lines)

