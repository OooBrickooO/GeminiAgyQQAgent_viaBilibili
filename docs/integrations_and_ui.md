# 外部集成、跨端外设与 WebUI

> 现行基线：**V5.7**。注：B 站、GPT-SoVITS 语音与桌宠当前仅对 `mi` 开启，`plasticity` 性格养成当前仅对 `sister` 开启，均按五层裁剪物理隔离。

---

## 1. B 站冲浪生态（3C 双轨 + V1 故事板 + V2 动态）

核心文件：`bili_mcp_server.py`、`social/{bilibili_auth,bilibili_client,bilibili_playwright,bili_storyboard,bilibili_master_bridge}.py`、`workers/bili_worker.py`

- **独立微服务与直连隔离**：`bili_mcp_server.py` 与 `qq_mcp_server.py` 物理隔离，全链路 `trust_env=False` 直连国内接口防代理风控；独立运行在 `BILI_AGY_SEMAPHORE=1` 慢车道。
- **认证与指纹签发 (`bilibili_auth.py`)**：支持主人 QQ 指令「登录B站 / 退出b站 / b站状态」无头扫码与原子落盘 `bili_credential.json`；自动拉取 `/x/frontend/finger/spi` (`buvid3`/`buvid4`)、`GenWebTicket` (`bili_ticket`) 并执行标准 WBI 签名。
- **冲浪节律与多因子选片 (`bili_worker.py`)**：
  - 白天 `08:30~22:30` 运行，截断高斯间隔均值 **80 分钟** (`[40, 125]min`)，失败仅加速重试 1 次；
  - 每轮按月份时效 + 对数播放量 + 点赞/收藏率 + UP 主粉丝数 + 反营销词过滤粗筛前 **5** 个未看候选，精看 **1** 个（`medium` + `target_domains=["none"]`）；长字幕截取“开头+中段+结尾” `3000~3500` 字精华，并上报播放心跳计入官方历史；
  - **V1 无字幕故事板九宫格 (`bili_storyboard.py`)**：对无/短字幕视频用官方 `videoshot` 雪碧图按帧差选帧拼成 3×3 带时间戳 PNG，交由多模态 `view_file` 真看画面。
- **3C 混合双轨互动与 7 大固定收藏夹**：
  - 第一轨优先调用现代原生协议（含 `bilibili-api-python` / `httpx` 双轨），受风控拦截时自动切入第二轨 **`bilibili_playwright.py`**（无头 Chromium 按需启动即用即关，回收新鲜指纹反哺第一轨，失败留存诊断截图）；
  - 7 大固定分类收藏夹：`AI与折腾指南`、`硬核数码与科普`、`游戏高光与攻略`、`二游与手书二创`、`新番杂谈与动画`、`沙雕整活与猫猫`、`音乐与宅舞MMD`（禁自动建夹，精确→模糊→默认夹兜底）；收藏线 `((score>=72) or (should_favorite and score>=68)) and attitude!="吐槽踩雷"`；
  - 7 类口吻短评防复读（近 40 条历史注入最新 8 条）；每日 **`21:45~22:30`** 错峰发 B 站夜间总结动态（三段式降级：原生图文 → `upload_bfs` 图床 → 纯文直链，失败重试 1 次并报警）；MCP `bili_social` 支持 `action='publish_dynamic'`；
  - 沉淀手账至 `bili_notes/` 与 L2 `group_common` 记忆，支持群聊 BV/`b23.tv` 链接前置 0 延迟拆包，以及主人 0-LLM 指令 **`B站诊断`** 与 **`测试B站动态`**。

---

## 2. GPT-SoVITS-v5 九维多情感语音引擎

核心文件：`tools/voice_tools.py`、`qq_mcp_server.py`、主力机端 `C:\path\to\GPT-SoVITS-v5` (`TTS.py`, `api_v2.py`)

- **九维声线与三语混读**：`send_voice_msg` 常驻 `chat` 域，支持 `normal / gentle / sweet / tsundere / tease / angry / sad / shy / whisper` 9 大参考声线，支持中日英混读；跨 Tailscale (`YOUR_TTS_SERVER_IP:9880`) 设 `1.5s` 极速探测，主力机离线自动无感降级为文字气泡。
- **潜空间 `ge` 双情感融合**：在 `v5turbo` 声码器提取 512 维 `MelStyleEncoder` 全局风格向量，按 $ge_{\text{target}} = 0.65\,ge_{\text{primary}} + 0.35\,ge_{\text{aux}}$ 线性融合，支持 `'tsundere+shy'` 等语法糖；`emotion="auto"` 联动 7D 情绪自动映射单维或双维复合声线。
- **黄金去电音参数与深夜耳语模式**：
  - 对齐 `sample_steps=16`、`speed_factor=1.0`（避开线性插值电音）、`top_k=15`、`top_p=0.8`、`temperature=0.7`、`repetition_penalty=1.35`；
  - `00:00~06:00` 北京时间：`auto`/`normal` 自动切 `whisper`，强情绪保留性格并将采样温度压至 `<=0.65`。
- **性能与并发安全**：主力机启用 `torch+cu128` (`fp16` + `TF32`)、关闭 `cudnn.benchmark` 消除 36s 变长卷积卡顿、16 槽位参考音频显存 LRU 缓存与启动预热（单句 ~1.1–1.7s，显存 ~3.4GB）；服务端 `_TTS_INFER_LOCK` + `asyncio.to_thread` FIFO 串行调度防并发炸显存。

---

## 3. 星见弥跨端桌宠 (`DeskPet/`) 与 CUA 操控

核心文件：`DeskPet/`、`tools/deskpet_tools.py`、`core/bubble_dispatcher.py`、`core/log_manager.py`、`webui/api/deskpet_api.py`

- **反作弊安全架构**：继承 Coopanion 透明穿透置顶框架——`FORWARD_MOVES=false` 无钩子 15ms 坐标轮询、GDI `BitBlt` 截屏与 `SendInput`（0 全局 `WH_*_LL` 钩子、0 内存读取、0 图形管线劫持）、`GetAsyncKeyState` 无钩子快捷键（`LeftAlt*2` 说话 / `LeftCtrl*2` 打字）。
- **立绘、漫符与 2B 蹲窗口顶边**：采用高清 PNG 单图立绘 (`GeminiAvatar_no_bg.png`) + 物理弹簧形变 + 二次元矢量漫符 + WebAudio 立体声跟随与响度弹动；支持拎放/自主跳上非最大化窗口顶边坐姿陪看、窗口移动跟随与全屏自动回落；装扮页提供「允许蹲窗口顶边 (`perchWindows`)」与「截图时隐藏 (`hideFromCapture`)」实时热切换。
- **双轨屏幕感知 + CUA 电脑操作**：
  - **轨道 1（0-Token 伴随感知 + 主动吐槽）**：每 3.5s 采样前台窗口/进程/闲置时长，支持游戏局内实时吐槽（全屏自动鼠标穿透）；桌宠菜单、8088 WebUI、QQ 0-LLM 指令（`开启/关闭主动吐槽`、`开启/关闭局内吐槽`、`桌宠状态`）三端联动总开关；
  - **轨道 2（按需深度识屏 & CUA）**：`deskpet` MCP 域暴露 `pet_say / pet_ask / pet_act / pet_move_to / pet_set / pet_cua_screenshot / pet_cua_zoom / pet_cua_windows / pet_cua_action`，内置 2 秒人类键鼠静止让位锁、四档气泡审批与 `AGY_CALLER_ID == MASTER_QQ` 硬锁。
- **音画分离与日志独立分流**：
  - **中文气泡 + 日语真声 (`ja_voice`)**：气泡展示中文演出，语音走 `text_lang="ja"` 合成日语配音（无假名自动降级纯中文气泡）；识屏/识图回合 100% 配音，日常轻互动低概率配音（~18–25%）；
  - **跨端融合与独立日志**：`desktop_master` 独立走 `low` 轨并与主人 QQ 私聊双向共享近期滑窗，`transcript_stream.py` 实时映射工具调用为头顶状态泡；全部桌宠日志源头拦截，仅落盘至 `logs/deskpet.log`（`python log.py deskpet` 独立查看，异常报错仍双写 `error.log`）。

---

## 4. 8088 统一多 Agent WebUI

核心文件：`webui/{server,agent_router,agent_worker}.py`、`webui/api/*.py`、`webui/templates/index.html`、`webui/static/{css,js}/*`

- **单实例多视角架构**：部署于边缘节点 `http://YOUR_EDGE_NODE_IP:8088`（FastAPI/Uvicorn，内置 `ThreadingHTTPServer` 零依赖兜底），主进程直调默认 `mi`，切换 `sister` 等 Agent 时通过持久化 JSON-Lines stdio 子进程路由全部 REST API 与 `/ws` 实时流，并按 `features` 动态隐藏/显示对应页签与按钮。
- **核心功能面板**：
  - **总览与实时日志**：系统状态、活跃任务与多通道审计日志流；
  - **情绪与性致**：7D 情绪 ECharts 雷达图 + 24h 心电图；独立「🔥 性欲面板」（72h 曲线、快捷事件、调值/归位/周期、实时 Prompt 预览与逐好友权限白名单，置顶姐妹快捷项默认关闭）；
  - **性格养成 (Plasticity · V5.7)**：按 `features.plasticity` 自动显隐「🧬 性格养成」选项卡（默认仅 `sister` 可见），提供 ECharts 双多边形雷达图（出厂基准 vs 当前养成）、6 维宽幅性格滑块与单轴锁定、动力学参数与实时 Prompt 预览、Living Persona 画像与高光原话范例池管理、朋友 `>=500` 影响力贡献榜及 `<500` 拦截统计、自动/审批模式切换与一键快照回滚；
  - **秘密基地 (Room / Studio / Showcase · V5.8 ~ V6.0)**：按 `features.sandbox` 自动显隐「🏠 秘密基地」选项卡（默认仅 `mi` 可见），内置三子视图——**电子小屋**（动态灯光/天气 2D 舞台、猫薄荷养护、白板/照片墙/手账/摆件/访客/动态全量 CRUD 与公网只读预览）、**离线创意工坊**（`bwrap` 隔离运行时探针、卡片/Python/HTML 小玩具三模式创作台、作品柜与带严格 CSP 的安全预览舞台）、**公网展馆**（阿里云 SSH/rsync 推送配置、一键打包静态快照、干跑校验、立即推送、SHA-256 审计面板与本地 `/showcase/` 独立只读展馆一键预览）；配套纯静态零依赖展馆前端位于 `webui/showcase/`；
  - **人际与记忆**：好感分布与硬锁状态；L3 永久记忆分类浏览、FTS5 毫秒检索模拟器、L2 中程记忆激活度；
  - **群聊、白名单与姐妹看板**：群白名单管理、局部 `low` 通道开关（置顶姐妹快捷项）、**姐妹互动小看板**（今日私聊次数、冷却倒计时、分工参数、历史与一键触发 3 轮悄悄话测试）；
  - **空间特关与桌宠**：空间特关名单/巡检日志；桌宠状态与主动/局内吐槽总开关（仅 `FEATURE_DESKPET=True` 可见）；
  - **视觉风格**：暗夜毛玻璃霓虹主题，自定义多 Agent 切换下拉框与横滑导航栏。
