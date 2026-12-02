#!/usr/bin/env python3
"""
deploy/mihomo_watchdog.py — Mihomo 本地代理自守护与节点故障自愈看门狗

职责（由 mihomo-watchdog.timer 每 60s 触发一次，零常驻内存占用）：
1. 检查 mihomo.service 与 127.0.0.1:9090 控制口是否存活；异常则重启 mihomo 并重新锁定节点；
2. 强制维持 mode=rule（严禁误切 global 污染 QQ/B站 国内直连）；
3. 通过 127.0.0.1:7890 端到端探测外网 HTTPS 连通性（Google 204 / Cloudflare trace）；
4. 若当前节点假死或超时，按风控友好优先级逐个测速候选节点并自动热切换至首个健康节点；
5. 若切节点后仍不通，自动重启 mihomo.service 并重新绑定健康节点；
6. 若此前降级到了备用节点，在首选节点恢复健康后平滑切回首选节点。
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

# 清空继承的代理/NO_PROXY 环境变量，由直连 opener 走 9090、显式代理 opener 走 7890
for _k in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
    os.environ.pop(_k, None)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from force_global import (
    BASE_URL,
    HEADERS,
    _OPENER,
    _api_request,
    build_candidate_nodes,
    lock_target_node,
    wait_for_mihomo,
)

PROXY_URL = "http://127.0.0.1:7890"
DELAY_TEST_URL = "https://www.gstatic.com/generate_204"
PROBE_URLS = (
    "https://www.google.com/generate_204",
    "https://cloudflare.com/cdn-cgi/trace",
)


def _log(msg: str):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [mihomo-watchdog] {msg}", flush=True)


def _probe_via_proxy(timeout: float = 8.0) -> tuple[bool, str]:
    """经 127.0.0.1:7890 做端到端 HTTPS 连通性探测。"""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL})
    )
    last_err = ""
    for url in PROBE_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "mihomo-watchdog/1.0"})
            with opener.open(req, timeout=timeout) as resp:
                code = getattr(resp, "status", 200)
                if 200 <= code < 400:
                    return True, f"{url} -> HTTP {code}"
        except Exception as e:
            last_err = f"{url}: {e}"
    return False, last_err


def _test_node_delay(node_name: str, timeout_ms: int = 5000) -> int | None:
    """调用 Mihomo 延迟测速接口验证节点真实连通性，返回延迟(ms)或 None。"""
    q_name = urllib.parse.quote(node_name, safe="")
    q_url = urllib.parse.quote(DELAY_TEST_URL, safe="")
    path = f"/proxies/{q_name}/delay?timeout={timeout_ms}&url={q_url}"
    try:
        res = _api_request(path, method="GET", timeout=(timeout_ms / 1000.0) + 2.0)
        delay = res.get("delay")
        if isinstance(delay, (int, float)) and delay > 0:
            return int(delay)
    except Exception:
        pass
    return None


def _restart_mihomo_service() -> bool:
    _log("⚠️ 正在执行 systemctl restart mihomo.service ...")
    try:
        proc = subprocess.run(
            ["systemctl", "restart", "mihomo.service"],
            capture_output=True,
            text=True,
            timeout=25,
        )
        if proc.returncode != 0:
            _log(f"❌ systemctl restart 失败 (rc={proc.returncode}): {proc.stderr.strip()}")
            return False
        return True
    except Exception as e:
        _log(f"❌ 重启 mihomo.service 异常: {e}")
        return False


def _pick_and_lock_best_healthy(proxies: dict, candidates: list[str], exclude: set[str] = None) -> tuple[str | None, int | None]:
    exclude = exclude or set()
    for node in candidates:
        if node in exclude:
            continue
        delay = _test_node_delay(node, timeout_ms=4500)
        if delay is not None:
            lock_target_node(node, proxies)
            return node, delay
    return None, None


def main() -> int:
    # 1. 检查控制口 9090 是否在线
    proxies = None
    try:
        cfg = _api_request("/configs", timeout=4.0)
        proxies = (_api_request("/proxies", timeout=4.0) or {}).get("proxies")
    except Exception as e:
        _log(f"🚨 Mihomo 9090 控制口不可达 ({e})，触发自动重启恢复...")
        if not _restart_mihomo_service():
            return 1
        try:
            proxies = wait_for_mihomo(max_wait_sec=15.0)
            cfg = _api_request("/configs", timeout=4.0)
        except Exception as e2:
            _log(f"❌ 重启后 9090 仍不可达: {e2}")
            return 1

    if not proxies:
        _log("❌ 无法读取 Mihomo 代理列表")
        return 1

    # 2. 铁律校验：确保始终处于 rule 分流模式
    if str(cfg.get("mode") or "").lower() != "rule":
        _log(f"⚠️ 检测到分流模式漂移 ({cfg.get('mode')})，强制恢复为 rule 模式")
        try:
            _api_request("/configs", method="PATCH", payload={"mode": "rule"}, timeout=4.0)
        except Exception as e:
            _log(f"⚠️ 恢复 rule 模式失败: {e}")

    candidates = build_candidate_nodes(proxies)
    if not candidates:
        _log("❌ 代理列表中没有可用节点")
        return 1

    primary_node = candidates[0]
    current_node = (proxies.get("🚀节点选择") or proxies.get("GLOBAL") or {}).get("now", "")

    # 3. 端到端 7890 探活（失败时隔 3s 复测一次，防止单次 Wi-Fi 抖动误切换）
    ok, detail = _probe_via_proxy(timeout=8.0)
    if not ok:
        time.sleep(3.0)
        ok, detail = _probe_via_proxy(timeout=8.0)

    if ok:
        # 代理畅通；若当前处于备用节点，检测首选节点是否已恢复
        if current_node and current_node != primary_node:
            p_delay = _test_node_delay(primary_node, timeout_ms=4000)
            if p_delay is not None:
                lock_target_node(primary_node, proxies)
                _log(f"🔄 首选节点 [{primary_node}] 已恢复健康 ({p_delay}ms)，已从 [{current_node}] 平滑切回。")
        return 0

    # 4. 端到端探活连续 2 次失败：先尝试热切换至健康候选节点
    _log(f"🚨 代理 7890 探活失败 (当前节点={current_node} | 错误={detail})，开始寻找健康节点...")
    chosen, delay = _pick_and_lock_best_healthy(proxies, candidates)
    if chosen:
        time.sleep(1.0)
        ok_after, detail_after = _probe_via_proxy(timeout=8.0)
        if ok_after:
            _log(f"✅ 已自动热切换至健康节点 [{chosen}] ({delay}ms)，端到端探活恢复 ({detail_after})！")
            return 0
        _log(f"⚠️ 切换至 [{chosen}] 后 7890 仍不通 ({detail_after})，升级为重启 mihomo.service...")

    # 5. 切节点无效 -> 重启 mihomo.service 并重新选优锁定
    if not _restart_mihomo_service():
        return 1
    try:
        proxies = wait_for_mihomo(max_wait_sec=15.0)
        candidates = build_candidate_nodes(proxies)
        chosen, delay = _pick_and_lock_best_healthy(proxies, candidates)
        if not chosen and candidates:
            chosen = candidates[0]
            lock_target_node(chosen, proxies)
        time.sleep(1.0)
        ok_final, detail_final = _probe_via_proxy(timeout=8.0)
        if ok_final:
            _log(f"✅ 重启 Mihomo 并绑定 [{chosen}] 后恢复正常 ({detail_final})！")
            return 0
        _log(f"❌ 重启 Mihomo 后探活仍失败 ({detail_final})，等待下轮 60s 重试。")
        return 1
    except Exception as e:
        _log(f"❌ 重启恢复流程异常: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
