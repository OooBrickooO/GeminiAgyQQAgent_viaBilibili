# 运维避坑与排错手册 (Troubleshooting)

> 汇总生产环境中踩过的高频暗病与根因对策，排障前先查本手册。

---

## 1. SnowLuma / Docker / OneBot 接入避坑

1. **重启失忆（必须挂载整目录）**：Docker 挂载必须映射整个 `/app/data`，绝不能只挂 `/app/data/config`，否则重启丢失 QQ 缓存被迫重扫。
2. **单容器双开严禁 `docker rm -v`**：重建容器切勿带 `-v`（会抹掉保存主号登录态的匿名卷 `/app/.config` 与 `/app/.local/share`），应在 `docker-compose.yml` 中用 `external: true` 接管；第二个 QQ 通过多账号目录环境变量（如 `/app/acct2`）挂载独立命名卷，且在阿里云 2C2G 上务必扩至 ≥4GB Swap 防双 Electron 客户端 OOM。
3. **OneBot 配置三要点**：消息格式必须选 **`CQ码`**；WebSocket 角色必须选 **`Universal`**（选 `Api` 会变聋）；bridge 模式新增服务端监听地址填 `0.0.0.0`（HTTP 与 Universal WS 分开创建）。
4. **自身消息回声死循环**：部分 OneBot 实现对自身发言上报 `message_sent` 而非 `message`，接收层需同时处理并在最前置以 `sender_id == BOT_QQ` 熔断。
5. **跨容器传图必须 Base64**：Docker 内 SnowLuma 读不到宿主机路径，所有发图统一传 `[CQ:image,file=base64://...]`；CQ 码图片 URL 须做 `html.unescape` 还原 `&amp;` 并兼容 `url`/`file` 双字段。
6. **国内直连防代理污染**：OneBot、腾讯图片 CDN、B 站 API 与本机 Bubble/TTS 端口一律强制 `trust_env=False`（且设 `NO_PROXY=*`），绝不走 Mihomo `127.0.0.1:7890` 海外代理（否则腾讯 CDN 超时、B 站扫码触发 `86038` 秒作废）。
7. **HTTP 鉴权与斜杠拼错**：请求 OneBot 务必统一走 `core/napcat_client.py`（自带 Bearer Token 与前导 `/` 自动补全），避免裸 `urllib` 401 导致群人数静默降级为 200 人。

---

## 2. MCP Stdio 通信与子进程环境隔离

1. **Stdio JSON-RPC 流零污染**：`qq_mcp_server.py` / `bili_mcp_server.py` 走 stdio 传输，导入期或运行期任何裸 `print()` 写入 `sys.stdout` 都会破坏 JSON-RPC 握手导致工具全军覆没。
   - **对策**：入口设置 `QQ_MCP_STDIO_MODE=1`、以 `redirect_stdout(sys.stderr)` 包裹导入并安装 `_install_mcp_print_guard()`；所有被 MCP 间接触及的模块统一使用 `config.safe_log()`；禁止在后台线程调用非线程安全的全局 `redirect_stdout`。
2. **`agy` 子进程显式 `cwd=BASE_DIR`**：所有拉起 `AGY_EXECUTABLE` 的地方必须显式指定 `cwd=BASE_DIR`，保证任意启动目录下均能稳定发现 `.agents/mcp_config.json`。
3. **Linux 脑区多宿主探测与日志直通**：`config.py` 通过 `_get_candidate_brain_roots()` 自动扫描 `HOME` / `/home/your_user` / `/root` 下的 `antigravity-cli`、`antigravity` 与 `antigravity-ide` 目录定位 `transcript.jsonl`；`log_mcp_tool` 同步双写 `logs/tool.log` 绕过 FastMCP 子进程 stderr 隔离。
4. **`agy 1.5.20+` `--conversation` 强校验（不存在即报错退出）**：`agy` 从 `1.5.20` 起不再对不存在的 `--conversation=<uuid>` 降级为 `warning`，而是直接 `error: conversation "..." not found` 退出。因此所有新建会话与一次性后台 Worker 均不得传入预生成 UUID，由 `core/agy_runner.py` 以 `--output-format=stream-json` 实时捕获 `agy` 分配的真实 `conversation_id` 后再用于同会话续话；若续话仍遇 `not found` 自动清空就绪标志并重建新会话重跑一次。
5. **600s 超时死锁与孤儿进程**：等待管道 EOF 前若未先杀进程会触发 `finally` 死锁；超时及主人强杀必须执行 `os.killpg(os.getpgid(pid), signal.SIGKILL)` 斩首整个进程组，且 `finally` 清理协程强制加 `2.0s` 超时与 `.cancel()`。
6. **`--effort` 偶发校验抖动**：Hydrogen 系列统一由 `build_agy_model_flags()` 转为后缀模型名不传 `--effort`；非 Hydrogen 模型若偶发 `--effort is not supported` 且未发信，自动去掉 `--effort` 重跑一次。

---

## 3. Google API 安全门禁与跨轮异常排查

1. **合规拦截化学反应**：未成年歧义词（“少女”未注明成年）或受虐/强迫感官词叠加群友起哄极易触发 `Generative AI Prohibited Use policy`，且历史消息滞留滑窗会造成连续 25 条失声。
   - **对策**：人设明确成年年龄锚点 + 续轮顶部植入 80 字极简成年底线；命中拒收时自动落盘原文至 `logs/rejected_prompts/` 并写入 `logs/safety_reject.log`，同时裁切近 5 条历史、剥离 `libido` 注入块并用新 `conv_id` + `high` 档无感自愈重推。
2. **已发信后的“幽灵兜底”**：自愈成功发信后若进程尾部仍报拒收或 `transcript.jsonl` 延迟，绝不能追发兜底句；统一以 `watch_process_transcript` + `check_bot_spoke_in_turn` 磁盘发信时间戳双重校验为准。
3. **未发信打断不计轮次**：思考中被新消息打断或超时未发信的回合严禁推进 `turn_count`，保留首轮身份以防下轮丢失完整人设护盾。
4. **跨进程发信记忆断层**：MCP 子进程发信后必须通过 `record_bot_spoke_persistent` 原子落盘 `recent_bot_msgs`，主进程组装上下文前执行 `sync_bot_msgs_from_disk()` 补齐滑窗，根除“刚说完又翻旧账/重复回复”。

---

## 4. B 站、空间与语音常见暗病

1. **B 站扫码 `CookieConflict` 与登录态判真**：扫码后须请求 `crossDomain?ticket=...` 并解析底层 CookieJar / `Set-Cookie` 提取 `SESSDATA`/`bili_jct`/`DedeUserID`；检查登录态注意返回为字典结构而非裸布尔值。
2. **B 站评论/评估 JSON 容错**：Prompt 示例中严禁写非法 `//` 注释；评估失败坚决不回退默认分与模板句（防止发垃圾评论与误收藏）。
3. **SQLite 群聊档案前缀对齐**：查询 `chat_archive_fts` 时白名单群 ID 必须带 `group_` 前缀，否则空间日记会丢弃全天群聊记录；空间关键词检索历史 `days_ago` 默认须为 `-1`（查全量）且全局统一 UTC+8 北京时间。
4. **GPT-SoVITS-v5 36s 卡顿与金属电音**：
   - 必须安装 CUDA 版 PyTorch（防误装 CPU-Only），且**强制 `torch.backends.cudnn.benchmark = False`**（否则 1D 变长卷积每次不同句长重跑 cuDNN autotune 卡死 15–36s）；
   - 保持 `speed_factor=1.0` 与 `sample_steps=16`，避免 `speed != 1.0` 触发 `F.interpolate` 帧糊化产生电音；
   - 服务端必须用 `_TTS_INFER_LOCK` + `asyncio.to_thread` 串行推理，防并发请求触发客户端 1.5s 探测超时与 `CUDAGraph` 污染。
5. **Windows 本地开发回归提示**：`mcp` SDK 仅装于生产 Linux `venv`，Windows 本地跑 `bot_daemon` 全模块导入测试需对 `mcp` 做轻量 stub；修改 WebUI 前端后须跑 `node --check webui/static/js/*.js`。
6. **SnowLuma 裸 `p_skey` 导致 QQ 空间 `-3000` 与 HTTP 200 伪成功**：SnowLuma 的 `/get_cookies` (`domain="qzone.qq.com"`) 仅返回 `p_skey=...`（无 `uin`/`p_uin`/`skey`），直接携带会被腾讯拒签 `{"code":-3000,"message":"请先登录空间"}`（且返回 HTTP 200）。`social/qzone.py` 须自动补全 `uin=o<QQ>; p_uin=o<QQ>;` 并严格解析 JSON/JSONP 中 `code==0`（或 `ret==0`）后再写入 `qzone_history.json`；可用主人指令 **`空间诊断`** 零 Token 只读排查。
