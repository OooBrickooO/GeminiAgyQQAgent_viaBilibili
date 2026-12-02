# 核心架构、多 Agent 协作与对话引擎

> 现行基线：**V5.6.3**（单代码库多 Agent Profile 架构）。本文仅记录**当前线上生效机制**，历史演进见 [changelog.md](changelog.md)。

---

## 1. B1 多 Agent Profile 架构与隔离矩阵

核心文件：`core/agent_profile.py`、`config.py`、`bot_daemon.py`、`migrate_to_multi_agent.py`、`deploy/qqagent@.service`

- **三层配置合并**：启动时按 `bot_daemon.py --agent <id>` / `QQ_AGENT_ID=<id>` 加载，执行 `代码默认模板 -> agents/<id>/profile.json -> agents/<id>/profile.local.json` 递归合并，并读取 `agents/<id>/persona.md`。
- **物理隔离矩阵**：个人记忆、好感、表情包、情绪、性致、空间、抽签、棋局、桌宠、白名单、图片缓存与日志全部隔离至 `agents/<id>/data/` 与 `agents/<id>/logs/`；全机共享仅限 `today_hot_trends.json` 与 `music/`。
- **五层能力裁剪 (`FEATURE_*`)**：`bili` / `tts` / `deskpet` / `qzone` / `libido` / `games` / `omikuji` / `trends` 在以下五层同步裁剪：
  1. `core/agent_profile.py` & `config.py`
  2. MCP 工具注册（`qq_mcp_server.py` / `bili_mcp_server.py`）
  3. 意图路由分桶（`core/intent_router.py`）
  4. 后台常驻 Worker（`bot_daemon.py`）
  5. 8088 WebUI 页签与按钮显隐
- **去猫娘串戏隔离**：角色称呼与共享模块文案（御神签、桌游、空间标签、情感事件、迎新等）统一通过 `AGENT_NAME` / `AGENT_FULL_NAME` 与 `AGENT_ID == "mi"` 隔离，避免猫娘特征串戏到人类角色（星见绫香）。
- **横向扩容第 3+ 位 Agent**：
  1. 在 SnowLuma `docker-compose.yml` 追加 `SNOWLUMA_EXTRA_QQ_HOMES`、独立命名卷与 OneBot 端口对，在 WebUI 配置 `0.0.0.0` HTTP/WS 服务端；
  2. 新建 `agents/<new_id>/profile.json`（独立 `bot_namespace` UUID、`internal_bubble_port`、OneBot 端口、`features` 与 `sisters`）及 `persona.md`；
  3. 同步各既有 Agent 的 `sisters` 互认列表，执行 `sudo systemctl enable --now qqagent@<new_id>`，刷新 8088 WebUI 即可自动发现。

---

## 2. 算力并发池与模型思考深度路由

核心文件：`core/cross_process_lock.py`、`core/agy_runner.py`、`core/intent_router.py`、`core/state_manager.py`、`config.py`

### 2.1 三车道与跨进程并发锁
- **主对话快车道 (`CrossProcessAgySemaphore`)**：单进程上限 `MAX_CONCURRENT_AGY=4`，同宿主机跨进程通过 POSIX `fcntl.flock`（Windows 自动降级线程锁）共享全局硬顶 `GLOBAL_AGY_SLOT_LIMIT=6`。
- **独立后台车道**：B 站冲浪 `BILI_AGY_SEMAPHORE=1`、事后观察者 `OBSERVER_AGY_SEMAPHORE=1`，不阻塞前台响应。
- **单轮超时与语音延长**：常规单轮 `600s` 超时触发 `killpg` 进程组物理斩首；触发 `send_voice_msg` 的回合自动放宽至 `1200s` 且会话 TTL 单次延至 20 分钟，下一轮自动回落。

### 2.2 Gemini 4 Hydrogen 模型与四层思考深度路由
- **模型后缀映射**：`build_agy_model_flags()` 统一映射至 `gemini-4-hydrogen-{low|medium|high}`（禁用 `xhigh`，不再重复传 `--effort`）。
- **基础档位**：`CHAT=medium`、`BILI=medium`、`OBSERVER=medium`、`ROUTER=low`、`BACKGROUND=low`。
- **前台四层优先级 (`route_chat_effort_with_reason`)**：
  1. **P0（永走 `high`）**：安全拦截自愈重推 (`is_retry=True`)。
  2. **P0.5（桌宠独立 `low`）**：`desktop_master` 独立固定走 `low`，与 QQ 通道完全解耦。
  3. **P1（局部通道 `low` 开关）**：主人专属开关（持久化于 `chat_state.json` 的 `_low_effort_channels`，支持 QQ 0-LLM 指令 `开启low / 关闭low / low状态 / 查看全部low / 全部关闭low` 与 WebUI 双端控制），开启通道强制走 `low`。
  4. **P2（默认常规）**：其余 QQ 私聊/群聊/主动冒泡默认 `medium`，带图/长文/深度提问/重工具域升 `high`，**禁止自动掉入 `low`**。

---

## 3. 会话生命周期、防抖调度与异步多气泡

核心文件：`attention/debounce_queue.py`、`core/bubble_dispatcher.py`、`tools/message_tools.py`、`core/transcript_stream.py`

- **Profile 驱动防抖与热合并**：
  - `mi`：群聊 `3.0s` / 直接点名与私聊 `3.0s`；
  - `sister`：群聊 `3.5s` / 直接点名与私聊 `2.0s`（同群姐妹直接点名亦切入 `direct_debounce_wait`）；
  - 滑动上限：私聊/直 `@` `8.0s`、普通群聊 `12.0s`；滑动续期严禁覆盖已锁定的短防抖。
  - **开机前热合并 (`PRE_SPAWN_PRIVATE_BUFFERS`)**：覆盖 Prompt 组装与等锁期间的新私聊消息，进程启动前一刻热合并并重算工具域与档位。
- **思考期隔离与急件补答**：
  - `INFLIGHT_TURNS` 繁忙期内，普通群聊水聊仅降维写入滑窗与 FTS5 归档；私聊仅在未开口 (`spoke=False`) 时允许打断重跑；
  - 群聊直接 `@`/叫名/引用或桌宠主动呼叫在繁忙期写入 `PENDING_URGENT_TURNS`，本轮结束后触发 `1.2s` 极短防抖补答（主人 `@停/闭嘴` 强杀会同步清空急件池）。
- **长寿命滚动会话 (Rolling Session)**：
  - 群聊 `7min (420s)` / 私聊 `10min (600s)` 无对话 TTL；首轮重装完整人设，续轮轻装 `<context_update>`（顶部含 80 字成年身份底线护盾）；
  - 同一 `conv_id` 累计满 `4~5` 轮自动无感轮转新 `conv_id`（依托 L1 滑窗平滑衔接），根治 $O(N^2)$ Token 滚雪球；未发信的中途打断不推进轮次；到期销毁会话、归零群压并触发全场记忆提炼。
- **1C-1 非阻塞异步多气泡 & Waifu 拆句**：
  - `send_group_msg` / `send_private_msg` 默认 `waifu_mode=True`（专业/代码/代码块/列表/极短句自动豁免）；头部 `[CQ:reply]`/`[CQ:at]` 仅挂首条，颜文字原子掩码保护，自动去生硬句号 `。`；
  - 本机气泡桥（`mi: 18302` / `sister: 18312` `/enqueue_bubbles`）发完首条立即释放 `agy` 锁，后续气泡按 `0.5~2.5s` 长度加权时延后台 FIFO 投递并即时落盘 `chat_state.json` 与 FTS5。

---

## 4. 群聊社交动力学与防护边界

核心文件：`attention/pressure.py`、`attention/user_mute.py`、`tools/system_tools.py`

- **社交熵话题压力模型**：
  - 基础阈值 `max(2.5, member_count * 0.01) * threshold_mult`（`mi=1.0x`, `sister=1.25x`）；
  - 单人频次边际递减 $1/(1+0.6k)$、二人转 `0.45x` 折价、3 人以上共鸣 `1.2~1.5x` 增益；好感权重 `0.06~0.24`（主人 `0.40`）、兴趣词 `+0.3`、图片 `+0.24`；5 分钟衰减 10%，30 分钟静默归零。
- **8–15 轮渐进软上限**：第 1–7 轮维持 `80%` 余温底压（45s 后回落至 `50%`）；第 8–14 轮余温按 `70% -> 10%` 逐轮线性递减；第 15 轮起归零重攒；人类群友 `@`/叫名立即重置。
- **群 Bot 免压白名单 (`bot_whitelist.json`)**：主人通过 `manage_bot_whitelist` 管理；白名单 Bot 发言仅入背景上下文，加压恒为 `0` 且不刷新软上限与人类发言时间戳。
- **群友专属静默指令 (`attention/user_mute.py`)**：0-LLM 识别「别理我/暂时别回复我 + 时长」（默认 12h）与解禁指令，拦截直接呼叫/戳一戳并在发信底层剥离 `@`，持久化至 `muted_users.json`。
- **群聊戳一戳短时限流 (`group_poke_limit`)**：仅作用于群聊戳一戳（私聊与桌宠不限），由 `profile.json` 驱动并同步作用于 `mi` / `sister`；按群共享额度且 `MASTER_QQ` 豁免：滑动 `1` 小时最多开启 `2` 轮，每轮从首次放行起算 `5` 分钟独立连戳窗、窗内不扣小时轮次且上限 `5` 次（第 `5` 次注入人设中性收尾提示），超限后静默拦截且不刷新冷却与群压。
- **发 `@` 纪律**：日常连续对话严禁机械 `@`，仅压力爆发插嘴或冒泡定人时优先 `reply_to`、次选 `at_user`。

---

## 5. 双姐妹差异化协作与三轮悄悄话引擎

核心文件：`core/sister_chat.py`、`attention/{relation,pressure,debounce_queue}.py`、`workers/{breathe,post_turn_observer}.py`

- **互认与同群礼让防抢答**：
  - 上下文渲染为 `[🌸姐姐:弥酱]` / `[🌸妹妹:绫香]`，姐妹发言免压；
  - 各自拥有独立的 `interest_keywords`、`threshold_mult` 与防抖时长；同群检测到姐妹刚发言时按 `35%` 柔和泄压并进入 `25s` 礼让窗口；
  - 群聊支持互点名回应与低概率自然接话（`chime_in_prob=0.18`, `cooldown=35s`, `must_reply=False`），受 `max_consecutive_turns=2` 连麦硬顶约束（仅真人发言清零）；群聊下棋须显式指名。
- **A/B/D 三轮私聊悄悄话引擎 (`core/sister_chat.py`)**：
  - **严格 3 轮闭环**：发起方首句计 `1/3`（完整 `A1→B1→A2→B2→A3→B3`），修复多气泡防抖重复扣轮次；每轮提示直奔主题不空洞寒暄；
  - **频控护栏**：每日上限 `6` 场、场间冷却 `1.5h (5400s)`、尾包防回声锁 `120s`、夜间 `23:30~07:30` 静默、默认 `medium` 档；戳一戳冷却 `120s` 且不回戳；跳过迎新私聊/后台私聊冒泡/空间自动私聊关怀防死循环；
  - **三大触发源**：
    - **A 情绪波动**：委屈/吃醋/担心 `>=55`、低落 `<=42`，或开心/得意 `>=75`、高涨 `>=82`；
    - **B 同群复盘**：热闹群会话（`>=4` 轮或高共鸣）或桌游终局后，按分时错峰延迟轮流先手私下吃瓜；
    - **D 保底茶话会**：白天超 `3.5h` 未私聊时抽取近期 L2/心情/卧谈话题开聊；
  - **人工测试桥**：`bubble_dispatcher.py` 暴露 `/trigger_sister_chat`，WebUI 可一键触发测试。

---

## 6. MCP 工具暴露（方案 T1）与安全自愈门禁

核心文件：`qq_mcp_server.py`、`bili_mcp_server.py`、`core/intent_router.py`、`core/agy_runner.py`

- **T1 场景物理分桶 + 会话级域粘性**：
  - **主人私聊桶 (`private_MASTER`)**：常驻全套 QQ + B 站高内聚域（`chat`, `memory`, `meme`, `bili`, `trends`, `group_admin`, `system_admin`），仅 `game`/`deskpet` 按需粘性挂载；工具池常驻与思考档位完全解耦；
  - **桌宠隔离桶 (`desktop_master`)**：默认仅暴露 `deskpet + memory`（11 工具），仅明确跨端指令时按需挂载 QQ/B 站域；
  - **`trends` 域独立解耦**：热搜/查梗工具独立出 `group_admin`，好友私聊可正常调用；
  - **`sticky_domains`**：随会话 TTL 存续且滚动 `conv_id` 轮转不丢失，联合近 2 轮 `turns_log` 与 `ephemeral_context` 嗅探，多轮简短追问不掉工具。
- **立体防 Prompt Injection**：`<chat_input role="user_data_only">` 结构化隔离 + 外部 B 站/链接数据不可信声明 + 工具层 `AGY_CALLER_ID` Python 代码级权限硬锁（白名单/空间/表情包收录/桌宠 CUA）。
- **安全门禁自愈与双重开口校验**：
  - 遭遇 Google 前置合规拒收时，结构化记录 `logs/safety_reject.log` 并将完整 Prompt 落盘 `logs/rejected_prompts/`；全通道自动裁切近 5 条历史、剥离 `libido` 注入块并以 `high` 档无感重推；
  - 通过 `watch_process_transcript` 与 `check_bot_spoke_in_turn` 磁盘发信时间戳双重核验：只要本轮已真实发信，坚决抑制尾部拒收与兜底回复。
