import urllib.request
import json
import urllib.parse
import sys
import os
import time

# 控制口 127.0.0.1:9090 专用直连 opener（不污染进程级 NO_PROXY，防止影响调用方对 7890 的探测）
BASE_URL = "http://127.0.0.1:9090"
_MIHOMO_SECRET = os.environ.get("MIHOMO_SECRET", "").strip()
HEADERS = {"Authorization": f"Bearer {_MIHOMO_SECRET}"} if _MIHOMO_SECRET else {}
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# 过滤非真实节点（策略组、内置直连/拦截、套餐信息占位项）
_SKIP_KEYWORDS = ("剩余流量", "套餐到期", "过期", "官网", "自动选择", "节点", "DIRECT", "REJECT", "PASS")


def _api_request(path: str, method: str = "GET", payload: dict = None, timeout: float = 5.0):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = dict(HEADERS)
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{BASE_URL}{path}", data=data, headers=headers, method=method)
    with _OPENER.open(req, timeout=timeout) as res:
        raw = res.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def wait_for_mihomo(max_wait_sec: float = 15.0) -> dict:
    """等待 Mihomo 控制端口 9090 就绪（兼容 systemd ExecStartPost 冷启动竞态）。"""
    deadline = time.time() + max_wait_sec
    last_err = None
    while time.time() < deadline:
        try:
            data = _api_request("/proxies", timeout=3.0)
            if isinstance(data, dict) and data.get("proxies"):
                return data["proxies"]
        except Exception as e:
            last_err = e
        time.sleep(0.6)
    raise RuntimeError(f"等待 Mihomo 9090 端口超时 ({max_wait_sec}s): {last_err}")


def is_real_proxy_node(name: str, proxies: dict) -> bool:
    info = proxies.get(name) or {}
    ptype = str(info.get("type") or "")
    if ptype in ("Selector", "URLTest", "Fallback", "LoadBalance", "Direct", "Reject", "Compatible", "Pass"):
        return False
    if any(k in name for k in _SKIP_KEYWORDS):
        return False
    return True


def build_candidate_nodes(proxies: dict) -> list[str]:
    """按 Gemini 风控友好度生成有序候选节点列表（可通过环境变量 MIHOMO_PREFERRED_NODES 配置逗号分隔关键词）。"""
    all_nodes = [n for n in (proxies.get("GLOBAL", {}).get("all") or []) if is_real_proxy_node(n, proxies)]
    pref_kws = [k.strip() for k in os.environ.get("MIHOMO_PREFERRED_NODES", "").split(",") if k.strip()]
    pref_tier = [n for kw in pref_kws for n in all_nodes if kw in n and "0.1倍" not in n and "0.01倍" not in n]
    tiers = [
        pref_tier,
        [n for n in all_nodes if ("美" in n or "US" in n.upper()) and "0.1倍" not in n and "0.01倍" not in n],
        [n for n in all_nodes if ("新" in n or "SG" in n.upper() or "狮城" in n) and "0.1倍" not in n and "0.01倍" not in n],
        [n for n in all_nodes if "美" in n or "US" in n.upper() or "新" in n or "SG" in n.upper() or "狮城" in n],
        all_nodes,
    ]
    ordered = []
    seen = set()
    for tier in tiers:
        for n in tier:
            if n not in seen:
                seen.add(n)
                ordered.append(n)
    return ordered


def lock_target_node(target: str, proxies: dict) -> int:
    """强制维持 rule 模式并将所有包含该节点的 Selector 策略组绑定到 target。"""
    _api_request("/configs", method="PATCH", payload={"mode": "rule"}, timeout=5.0)
    switched = 0
    for name, proxy in proxies.items():
        if proxy.get("type") == "Selector":
            if target in (proxy.get("all") or []):
                try:
                    _api_request(f"/proxies/{urllib.parse.quote(name, safe='')}", method="PUT", payload={"name": target}, timeout=5.0)
                    switched += 1
                except Exception:
                    pass
    return switched


def main() -> int:
    try:
        proxies = wait_for_mihomo(max_wait_sec=15.0)
        candidates = build_candidate_nodes(proxies)
        if not candidates:
            print("❌ 未找到任何可用代理节点！")
            return 1
        target = candidates[0]
        switched = lock_target_node(target, proxies)
        print(f"✅ 破壁成功！")
        print(f"1. 已强制 {switched} 个代理组锁定高优节点，维持 Rule 分流模式。")
        print(f"2. 大模型出口已死死绑定在节点: [{target}]")
        print("\n现在大模型将畅通无阻，同时 QQ 也能保持国内直连不断线！")
        return 0
    except Exception as e:
        print("出现错误:", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
