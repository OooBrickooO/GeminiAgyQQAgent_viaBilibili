# 心智、记忆、情绪与 QQ 社交生态

> 现行基线：**V5.7**。本文仅记录当前生效的心智模型与社交子系统，历史演进见 [changelog.md](changelog.md)。

---

## 1. 三层记忆架构、约定核销与跨场景联动

核心文件：`social/mid_term_memory.py`、`social/long_term_memory.py`、`workers/post_turn_observer.py`、`workers/daily_memory.py`、`tools/memory_tools.py`

- **L1 滑动窗口**：保留近期活跃对话上下文（群聊 30 条 / 25 分钟，自动压缩 CQ 码、折叠短搭腔、标注关系头衔与话题线索；私聊辅以 SQLite 近 3–6 条前情滑窗）。
- **L2 中程温感记忆 (`mid_term_memory.py`)**：管理数天至数周的动态事件（含 B 站手账、空间见闻、姐妹悄悄话），基于 `exp(-Δt / 36h)` 衰减 + `query_gate` 停用词门禁 + 双层词元索引，在 Prompt 组装期 **0 延迟闪回**。
- **L3 永久记忆与全文归档 (`long_term_memory.py`)**：基于 SQLite FTS5 + 分词器，存全量聊天记录 (`chat_archive_fts`) 与永久事实 (`permanent_facts`，支持 `fact_key` 状态覆写)；配合轻量 **记忆雷达** 提示按需调用 `search_memory`。
  - **多 Agent 自名停用词**：基于 `AGENT_NAME` / `AGENT_FULL_NAME` / `AGENT_ENGLISH_TAG` / `AGENT_WAKE_WORDS` 动态生成 `SELF_NAME_STOP_TOKENS`，避免群聊喊名字误触记忆雷达。
- **事后三合一内省观察者 (`workers/post_turn_observer.py`)**：会话阶段（4/6 轮）或到期时在慢车道单次 JSON 推理统一结算：情绪演进 + 好感共鸣/初识定级 + 未尽心事/L2/L3 提炼；极短无情绪纯水聊轻量直结跳过 `agy`。
- **三层约定核销闭环**：
  - 一次性近期计划仅入 `pending_thoughts` / L2，不入 L3；
  - 观察者注入活跃 `[pt]`/`[l3]`/`[l2]` 清单并按 `resolved_ids` 联动核销（L3 标 `fulfilled` 撤出常驻注入但保留检索可见），前台亦可调 `resolve_memory_fact` 当场销账；超期时效性 L3 (>5d) 与 L2 (>2.5d) 自动软降权/过滤。
- **03:00 夜间守夜人与群文化偷师 (`workers/daily_memory.py`)**：
  - 全员好感每日衰减与等级统一结算、普通熟人（昨日有效消息 `>=12` 条）及姐妹（豁免 `affection < 200` 门槛）记忆补充、图片缓存自动淘汰（留最新 1000 张且 `<=168h`）；
  - 对昨日有效发言 `>=15` 条的白名单群提炼 1–2 条鲜活内部梗存入 `permanent_facts(category='group_meme')`（每群 Top 5 滚动保鲜）。
- **方案 2B 群聊条件私聊联动（0 延迟预注入）**：
  - `build_group_private_bridge_context()` 仅在群聊中针对**当前发言人本人**（近 2h 模糊指代热衔接 + 近 14 天唤起/高相关片段）与**自家姐妹**（近 7 天高度相关悄悄话）0ms 脱敏预注入；
  - 同步放行带出处标签的本人私聊 L3/L2/心事（后台冷场冒泡保持隔离），严格过滤露骨亲密与风控语料，**绝对禁止跨人泄露第三方私聊**。

---

## 2. 7D 连续情绪流与性欲面板 (`libido_panel`)

核心文件：`social/mood_manager.py`、`social/mood_lexicon.py`、`social/libido_panel.py`

### 2.1 情绪引擎（新版 E1 四把物理锁 + M2 437 条静态词库）
- **7 维结构与五档阈值**：`happy / calm / sweet / proud / worry / sulky / jealous`；0 档静默 `0~29`、1 档轻度 `30~54`、2 档中度 `55~69`、3 档强烈 `70~89`、4 档爆表 `90~100`；宏观 `mood` 维持 12h 半衰期。
- **防通胀四把物理锁**：
  1. **五段高位阻力**：单次原始冲量限 `[-35, +35]`，正向按 `1.00x / 0.70x / 0.45x / 0.33x / 0.22x` 分段平滑积分；
  2. **温和对立压制 (`1 : 0.7` 跨极共存)**：暖色（`happy/calm/sweet/proud`）与冷色（`worry/sulky/jealous`）按 `0.32x` 柔和回压，且仅在增长侧为更强主导极时约束对立侧上限为 `0.7 × 主导峰值`，自然支持“嘴硬吃醋但心里甜”；
  3. **两段式退潮衰减**：`>=70` 半衰期 `22.5min`，`<70` 半衰期 `55min`，跨 70 边界分段扣减；
  4. **观察者源头限流**：单次最多变 3 维，严控 `calm` 仅在安抚/安静陪伴时加分。
- **M2 静态词库与极简单行注入**：437 条纯静态 $O(1)$ 查表（0 维 10 + 1 维 28 + 2 维 189 + 3+ 维 210，全量 `<=10` 字），按 `reason_updated_at <= 3600s` 单行注入 `【当前心情】<映射词>（<起因>）`。

### 2.2 `libido_panel` 动力学与隐私硬锁
- **状态机**：0–100 数值与五档（`平静 / 有点想 / 难耐 / 快撑不住 / 发情`）、SHA256 清醒漂移（每 2h `+1`，月度 3 天发情期 `×4` 且门槛降 15）、每日 08:00/手动两段式睡醒回想、同日正向递减 (`100%/75%/50%/25%`)、解决一次归位；独立持久化至 `libido_state.json`。
- **绝对隐私硬锁**：默认仅对主人私聊生效（公共群聊与未授权用户 100% 不可见、不注入、不结算；姐妹快捷项在 WebUI 默认关闭）；安全自愈重推 (`safe_retry_mode=True`) 时自动剥离。

### 2.3 长期性格可塑性与养成引擎 (`social/plasticity.py` · V5.7)
- **五层裁剪与角色隔离**：受 `FEATURE_PLASTICITY` 控制，默认仅对 `sister` 开启（`mi` 物理关闭），状态通过跨进程文件锁原子落盘至 `agents/<id>/data/plasticity_state.json`。
- **Core DNA 与四层可塑模型**：
  - 静态 `agents/sister/persona.md` 仅锁定不可变身份骨架与安全/权限底线，允许 `<evolving_personality>` 与 `<style_resonance_examples>` 主导长期大幅度性格变化；
  - **6 维宽幅坐标 (`0~100`)**：`warmth`（清冷↔粘人）、`sharpness`（温和↔毒舌）、`playfulness`（正经↔玩梗）、`rationality`（感性↔理性）、`expressiveness`（惜字↔话痨）、`dependence`（独立↔依赖），支持单轴锁定与单次步长限幅 (`±8.0`)；
  - **Living Persona 画像 + 高光原话范例库 + 22 条纯净私聊滑窗**：首轮按场景/对象注入近期高光原话（上限 4 条）与动态画像（软控 ≤450 字），续轮挂载精炼单行语感锚点；`safe_retry_mode=True` 强制一键剥离并回落短滑窗。
- **朋友及以上硬门禁与安全脱敏**：
  - `evaluate_plasticity_authority()` 仅放行主人 (`2.5x`)、姐妹/挚友 (`1.5x`) 与朋友 (`>=500`, `1.0x`)；`<500` 路人/熟人及黑名单物理拦截并计入拦截统计；观察者通过真实 OneBot `sender_id` 构造 `evidence_id` 核验映射，杜绝正文伪造 QQ 越权；入库前过滤敏感词、凭证与提示词注入片段。
- **快采集 + 慢沉淀与可逆快照**：`post_turn_observer` 复用单次推理收集成长印象，`auto` 模式满阈值或每日 03:00 `daily_memory` 自动平滑结算并自动保存快照（支持 WebUI 切至 `approval` 提案审批模式与一键回滚）。

---

## 3. 六级好感成长体系

核心文件：`social/affection.py`、`attention/relation.py`、`tools/affection_tools.py`

| 分数区间 | 关系标签 | 核心机制与边界 |
| :--- | :--- | :--- |
| `< 0` | `[⛔黑名单]` | 不加群压、拒绝主动互动 |
| `0 ~ 199` | `[🌱路人 / 初识(x/12)]` | 前 12 次互动进入初识考察，满 12 次由观察者自动定级在 `[-10, 200]` |
| `200 ~ 499` | `[✨熟人]` | 空间互动与夜间记忆覆盖起点；发图入库仍需先转发主人审核 |
| `500 ~ 849` | `[🤝朋友]` | 主力稳态区；解锁免审偷图 (`save_meme`)、接纳摸头但回避情侣称呼；`700+` 进入高山阻尼区（普通闲聊增量为 0，须深度共鸣 `>=3.5` 爬坡） |
| `>= 850` | `[💖挚友]` | **双硬锁门禁**：卡在 `849.0`，须好感达标且单次深度共鸣 `>=4.5` 方可突破；自动纳入空间特关 |
| `MASTER_QQ` | `[👑主人]` | 最高权限与权重；查询好感解锁精准数值，普通用户查询仅返回主观态度 |

- **每日保底与衰减**：每日好感增长上限 $\max(50.0, \text{Level} \times 0.5)$，跨日好感/经验衰减 5%，凌晨 03:00 统一结算等级。

---

## 4. 主动冒泡、QQ 空间与 0-LLM 好友审批

核心文件：`workers/breathe.py`、`workers/qzone_diary.py`、`workers/qzone_observer.py`、`social/qzone_special_care.py`、`workers/friend_request_worker.py`

- **时间随机主动冒泡 (`workers/breathe.py` 5A+5C)**：
  - 群聊冷场配比：时段问候 ~35% / 轻日常 ~20% / B 站热搜轻吐槽 ~25% / 公开共同经历轻回访 ~20%；每通道早晚安每日限 1 次，连续 2 次冷场无回自动 `×1.4` 退避；`00:00~06:00` 夜间绝对静默，无人区与自身最后发言绝不自言自语；
  - **双姐妹差异化与错峰**：妹妹 `group_interval_mult=2.0x`（约姐姐频率一半），私聊对主人保持 `1.0x` (`private_daily_master_limit=2`)；新增 `30min` 同群姐妹错峰防撞车；
  - 私聊主动问候活跃窗口 `07:30~23:00`，受未回熔断与单日配额约束。
- **QQ 空间日记 2B 策展人模式 (`workers/qzone_diary.py`, `social/qzone.py`)**：
  - 0-Token `curate_today_diary_highlights()` 融合 L2、B 站精选、群聊切片、姐妹轻松私聊（严禁泄露第三方隐私）与 7D 心情，精选 1–2 个高光，主力字数 20–95 字，带近 3 篇防撞车；自动携带 `#空友爱看#`、尝试应景表情包配图（失败纯文兜底）并自赞破蛋；
  - **SnowLuma 协议兼容与云端闭环**：`get_qzone_auth()` 自动补全缺失的 `uin`/`p_uin` Cookie 并在 `-3000` 时清缓存重试；严格校验腾讯 `code==0` 后才落盘 `qzone_history.json`（标记 `cloud_published: True`）并触发暖场催赞，后台子进程显式注入 `AGY_CALLER_ID=system`，失败 15min 自动重试 1 次并私聊通知主人；
  - **双姐妹错峰**：`mi` 窗口 `22:15~23:45`（催赞 `100%`），`sister` 窗口 `21:40~22:50`（催赞 `30%`）。
- **QQ 空间特关、三档巡检与 0-LLM 诊断 (`workers/qzone_observer.py`, `social/qzone_special_care.py`)**：
  - 每日 `08:30~09:30` / `14:30~15:30` / `20:30~21:30` 三档随机巡检（`00:00~06:00` 静默，零新动态 0-Token 结束）；遇 `-3000` 登录失效立即中断并记录真实告警摘要（不吞错谎报）；支持主人 0-LLM 指令 **`空间诊断`** 进行纯只读全链路自检；
  - 特关名单默认涵盖主人、挚友 (`>=850`) 与自动互加的自家姐妹 (`source="sister_auto"`，互赞评不发私聊关怀)，支持 WebUI 管理与 `manage_qzone_special_care` 工具；严禁对生病/悲伤说说点赞，记忆以 `source_scene=qzone_{uid}` 严格隔离大群。
- **0-LLM 好友申请自动通过 (`workers/friend_request_worker.py`)**：
  - 实时事件 + 180s 折叠过滤箱巡检双源捕获 + 协议双通道重试同意 + 10 分钟防重锁，纯本地 0-LLM 秒发迎新招呼并向主人汇报（姐妹号跳过迎新）。

---

## 5. 表情包与互动玩具生态

- **表情包锚点与去重闭环 (`social/image_vault.py`, `social/memes.py`, `tools/meme_tools.py`)**：
  - 入站图片按 `file`/`fileid` 复用 `[图片#img_X]`，维护 `pending / forwarded / saved` 状态机 + 物理 MD5 查重；好感 `<500` 须 `forward_image_to_master`，`>=500` 可直接 `save`；支持 Base64 跨容器发图、查/删表情包与主动多模态 `inspect_image`。
- **网易云点歌 (`music/`, `tools/music_tools.py`)**：检索输出 OneBot `[CQ:music,type=163,id=...]` 卡片，并支持按风格盲抽主人私藏歌单。
- **御神签 (`toys/omikuji.py`, `tools/omikuji_tools.py`)**：按 `(YYYY-MM-DD + user_id)` 哈希防刷，单人每日一签，按 Agent Profile 隔离猫猫/人类批注风格。
- **热搜与查梗 (`trends/trend_manager.py`, `tools/trend_tools.py`)**：晨起缓存 `today_hot_trends.json`（全机共享），生僻梗结合百科与 B 站热议即时追查。
- **互动棋牌桌游 (`toys/board_games.py`, `toys/games/`, `toys/board_renderer.py`, `toys/assets/`)**：
  - 支持五子棋、黑白棋、21 点、**国际象棋**（UCI + SAN 双输入，12 张 `cburnett` PNG）与 **中国象棋**（中文纵线记谱 + UCCI 双输入，14 张 4× 楷书雕木 PNG）；
  - 纯 Python Alpha-Beta + 静态搜索 + PST + 7D 心情棋风联动，渲染高亮与将军警示；群聊开局须显式指名避免双姐妹抢局。

---

## 6. 弥酱电子小屋 / 秘密基地 (`FEATURE_SANDBOX` · V5.8)

核心文件：`social/sandbox_room.py`、`tools/sandbox_tools.py`、`webui/api/sandbox_api.py`

- **五层隔离与持久化**：默认仅 `mi` 开启（`sister` 物理关闭），状态落盘至 `agents/mi/data/sandbox/room_state.json`（跨进程文件锁 + `os.replace` 原子写 + 损坏自愈），涵盖场景氛围（7 种活动 / 4 档灯光 / 4 种天气 / BGM）、窗台猫薄荷（5 阶段成长 + 每日 -7 水分衰减 + 1h 冷却）、白板便利贴、照片墙、书桌手账本、摆件柜、串门访客本与动态流。
- **权限门禁与公私分域**：
  - 熟人 (`>=200`) 及以上群友与自家姐妹可通过 `sandbox_room` MCP 工具（`sandbox` 按需粘性域）查看公开近况、浇水、留署名便签或钉照片墙；路人 `<200` 与黑名单硬拒绝并累计 `blocked_count`；主人与系统解锁全部管理动作与 `master_only` 私密区；
  - 每条记录显式标记 `visibility: "public" | "master_only"`，涉及私聊/敏感词自动强制升级为 `master_only`；`export_public_room_snapshot()` (`/api/sandbox/public`) 物理剥离私密记录、冷却表与原始 QQ 号，为阶段 4 阿里云公网只读展馆提供零泄露数据源。
- **日常自主闭环与同居感知**：
  - `bili_worker`（高分 `>=75` 视频自动钉照片墙）、`qzone_diary`（云端确认发表后切猫窝+小夜灯）、`sister_chat`（串门本仅记来访事实）、`breathe`（30min 按北京时间驱动夜间熄灯/自动浇水/换活动/贴便签）；
  - 主人在 WebUI 留下的未读便签、新摆件与浇水动态，在下次主人私聊或桌宠首轮 Prompt 时通过 `<mi_room_notice>` 注入并标记已读（支持合并重建同一轮 Prompt 不丢失）。
- **离线 `bubblewrap` 创意工坊 A 侧与 A/B 联动 (`social/sandbox_studio*.py` · V5.9)**：
  - **无 Docker 轻沙盒**：抽象 `BwrapSandboxRuntime`（Ubuntu 4C8G 上 `--unshare-all` 彻底断网、`--ro-bind` 只读系统、仅挂载隔离运行目录、配 `prlimit`/`rlimit` 内存/CPU/进程上限与干净环境变量）与 `RestrictedSubprocessRuntime`（Windows/回退受限 Python 子进程 + 网络/文件导入守卫）；
  - **分层权限与作品注册表 (`studio_index.json`)**：熟人 (`>=200`) 与姐妹仅可调用结构化 `create_card`（`card`/`comparison`/`chart`/`meme` PNG，公开作品、日限 3 次 + 5min 冷却，禁止任意代码执行）；主人私聊/桌宠解锁离线 `run_python` 与自包含 HTML 小玩具（严格禁用外部网络与 `window.parent`/`top`）；
  - **A/B 合体与安全分发**：`sandbox_studio` MCP 工具支持将 PNG/小玩具一键钉入小屋（通过 `/api/sandbox/artifact/<id>` 受控字节路由加载）或以 OneBot `base64://` 发出；`/api/sandbox/studio/public` 物理剥离 `master_only` 与脚本源码供阶段 4 展馆复用。
- **阿里云公网只读房间展馆 (`social/sandbox_showcase.py`, `workers/sandbox_showcase_worker.py`, `deploy/nginx_mi_room.conf` · V6.0)**：
  - **零回源静态导出与隐私硬审计**：`export_public_showcase_bundle()` 合并公开小屋与公开工坊作品，将本地制品引用重写为相对静态路径 `assets/artworks/<id>.png` / `assets/web_toys/<id>.html`，经 `audit_public_snapshot()` 强制拦截任何私密字段、脚本、QQ 号与宿主机路径后，原子写入 `agents/mi/data/sandbox/public_bundle/`（附 `data/public_room.json` 与 `data/manifest.json`）；
  - **SHA-256 变更去重与安全推送**：支持 `rsync`（优先）与 `ssh tar` 管道两种无 Shell 注入传输模式，内容未变自动跳过推送；`auto_push` 默认关闭，开启后由 `sandbox_showcase_sync_worker` 按间隔静默推送至阿里云 Nginx 静态目录（`YOUR_ONEBOT_SERVER_IP:/var/www/mi-room`）；配置 `public_url` 后 `sandbox_room(inspect)` 自动透出供弥酱在群里分享。
