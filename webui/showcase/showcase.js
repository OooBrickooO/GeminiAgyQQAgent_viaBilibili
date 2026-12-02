/**
 * webui/showcase/showcase.js — 星见弥 2D 温馨互动小屋前端
 * 面向访客、轻松可爱、亮/暗双主题、零冷冰冰技术参数。
 */
(function () {
  const ACT_STORY = {
    desk_drawing: "正在书桌前慢慢画画呢～",
    catbed_nap: "蜷在猫窝里打个小盹中…",
    window_gazing: "托着腮在窗边看云发呆～",
    music_chilling: "戴着耳机晃着尾巴听歌呢♪",
    gaming_chill: "正在屋里偷偷摸鱼打游戏！",
    bili_surfing: "瘫在椅子上刷 B 站找好玩的～",
    sleeping: "拉上小被子乖乖睡觉啦…嘘～"
  };

  const POKE_LINES = [
    "喵呜！突然戳我干嘛啦，耳朵都要抖起来了～",
    "嘿嘿，你来我的小屋串门啦？快随便坐坐呀！",
    "窗台的猫薄荷今天也在努力晒太阳哦，要不要帮它浇点水？",
    "书桌上有我收起来的画和小玩具，点开就能玩啦～",
    "偷偷告诉你，角落的签筒每天都能摇一支猫猫御神签哦！",
    "要是在 QQ 群里叫我，我可是会马上跑出来回你的喵♪",
    "嗯～暖灯一开整间屋子就软绵绵的，好舒服呀…"
  ];

  const LIGHT_CYCLE = ["warm", "nightlamp", "neon", "off"];
  const LIGHT_LABELS = {
    warm: "💡 暖黄台灯",
    nightlamp: "🌙 温柔小夜灯",
    neon: "🌈 梦幻小彩灯",
    off: "🌌 关灯看星"
  };
  const WEATHER_CYCLE = ["clear", "cloudy", "rain", "starry"];
  const WEATHER_LABELS = {
    clear: "☀️ 晴朗微风",
    cloudy: "☁️ 软云阴天",
    rain: "🌧️ 窗外小雨",
    starry: "✨ 星河夜空"
  };

  const PLANT_ICONS = ["🌰", "🌱", "🌿", "🌷", "🌸"];
  const PLANT_STAGE_STORIES = [
    "刚埋下小小一粒种子，正在暖暖的土里睡懒觉呢",
    "冒出两片软乎乎的小嫩芽啦，晒着太阳直晃悠",
    "抽出翠绿的新叶子了，凑近闻有一点点清香哦",
    "枝头悄悄鼓起可爱的小花苞，很快就要开花啦",
    "已经开得满满当当啦，整扇窗台都香喷喷的～"
  ];

  const FALLBACK_OMIKUJI = [
    {
      level: "🌟【大吉】",
      title: "第七签 · 晴空喵鸣",
      poem: "云开月露伴猫眠，莫向愁池叹往年。\n顺水乘风随自意，一碗鲜鱼胜万钱。",
      yi: "开心摸鱼、喝杯喜欢的奶茶、向好朋友分享小确幸",
      ji: "熬夜内耗、跟自己较劲",
      comment: "哇！今天运气亮晶晶的喵～想做的小事趁现在就去试试看吧！"
    },
    {
      level: "✨【中吉】",
      title: "第十五签 · 暖阳伸腰",
      poem: "暖阳初照瓦檐前，蜷卧绒毯意坦然。\n偶有微风吹落叶，随心自在胜神仙。",
      yi: "听听喜欢的歌、整理小桌面、吃顿热乎饭",
      ji: "急急忙忙、忘记休息",
      comment: "很舒心的一天喵，慢悠悠的节奏反而刚刚好～"
    },
    {
      level: "🍀【小吉】",
      title: "第二十八签 · 檐角风铃",
      poem: "清风拂动玉玲珑，几缕柔光入梦中。\n莫道寻常无喜事，偶拾贝壳满怀彤。",
      yi: "散步看晚霞、给猫薄荷浇浇水、吃点小甜品",
      ji: "久坐不动、胡思乱想",
      comment: "平淡日子里藏着甜甜的小惊喜喵，留意身边可爱的小细节吧！"
    }
  ];

  const AUTH_STORAGE_KEY = "mi_room_passport_v2";
  const OMIKUJI_SEED_KEY = "mi_room_visitor_seed_v1";
  const OMIKUJI_DRAW_KEY = "mi_room_omikuji_drawn_v1";

  let snapshot = null;
  let apiAvailable = false;
  let pendingState = { pending_water_delta: 0, last_watered_by: "", pending_notes: [] };
  let session = loadSession();
  let currentLight = "warm";
  let currentWeather = "clear";
  let selectedNoteColor = "pink";
  let currentArtifacts = [];
  let omikujiPool = FALLBACK_OMIKUJI;
  let toastTimer = null;
  let pokeIdx = Math.floor(Math.random() * POKE_LINES.length);

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeStaticUrl(url) {
    const clean = String(url || "").trim();
    if (!clean) return "";
    if (/^https?:\/\//i.test(clean)) return clean;
    if (/^assets\/(artworks\/[a-f0-9]{32}\.png|web_toys\/[a-f0-9]{32}\.html)$/.test(clean)) {
      return `./${clean}`;
    }
    return "";
  }

  function setText(id, text) {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  function relativeTime(ts) {
    const n = Number(ts);
    if (!Number.isFinite(n) || n <= 0) return "不久前";
    const diff = Math.max(0, Date.now() / 1000 - n);
    if (diff < 90) return "刚刚";
    if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
    if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
    const days = Math.floor(diff / 86400);
    if (days === 1) return "昨天";
    if (days < 7) return `${days} 天前`;
    const d = new Date(n * 1000);
    return `${d.getMonth() + 1}月${d.getDate()}日`;
  }

  function showToast(msg) {
    const el = document.getElementById("sc-toast");
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 3600);
  }

  function setSpeech(text) {
    const bubble = document.getElementById("mi-speech-bubble");
    setText("mi-speech-text", text);
    if (bubble) {
      bubble.classList.remove("pop");
      void bubble.offsetWidth;
      bubble.classList.add("pop");
    }
  }

  function loadSession() {
    try {
      const raw = localStorage.getItem(AUTH_STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (parsed && parsed.token && parsed.name) return parsed;
    } catch (_) {}
    return null;
  }

  function saveSession(next) {
    session = next;
    try {
      if (next) localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(next));
      else localStorage.removeItem(AUTH_STORAGE_KEY);
    } catch (_) {}
    updateAuthUI();
  }

  function updateAuthUI() {
    const btn = document.getElementById("btn-auth-door");
    const label = document.getElementById("auth-btn-label");
    const loggedView = document.getElementById("auth-logged-in-view");
    const formView = document.getElementById("auth-form-view");
    const loggedDesc = document.getElementById("auth-logged-desc");
    const nickWrap = document.getElementById("water-nick-wrap");
    if (btn && label) {
      if (session) {
        btn.classList.add("verified");
        label.textContent = `${session.name} · 通行证`;
      } else {
        btn.classList.remove("verified");
        label.textContent = "小屋通行证";
      }
    }
    if (loggedView && formView) {
      loggedView.hidden = !session;
      formView.hidden = !!session;
    }
    if (loggedDesc && session) {
      const acct = session.username ? `（账号：${session.username}）` : "";
      loggedDesc.textContent = `欢迎 ${session.name}${acct} 回来串门！现在可以直接在白板贴便利贴，浇水也会署上你的名字哦～`;
    }
    if (nickWrap) {
      nickWrap.hidden = !!session;
    }
    updateNoteComposerAuth();
  }

  function updateNoteComposerAuth() {
    const hint = document.getElementById("note-auth-hint");
    const form = document.getElementById("note-form");
    if (!hint || !form) return;
    if (session) {
      hint.hidden = true;
      form.hidden = false;
    } else {
      hint.hidden = false;
      form.hidden = true;
    }
  }

  /* ==================== 主题切换（与 example.org 共用 localStorage theme） ==================== */
  function initTheme() {
    const saved = localStorage.getItem("theme");
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    const theme = saved === "dark" || (!saved && prefersDark) ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", theme);
    document.getElementById("btn-theme-toggle")?.addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("theme", next);
    });
  }

  /* ==================== 2D 房间氛围与互动 ==================== */
  function applySceneClasses() {
    const scene = document.getElementById("room-scene");
    if (!scene) return;
    scene.className = `room-scene light-${currentLight} weather-${currentWeather}`;
    setText("hs-lamp-tag", LIGHT_LABELS[currentLight] || "💡 暖黄台灯");
    setText("hs-weather-tag", WEATHER_LABELS[currentWeather] || "☀️ 晴朗微风");
  }

  function switchZone(zone) {
    document.querySelectorAll(".zone-tab").forEach((btn) => {
      const active = btn.dataset.zone === zone;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".zone-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `zone-${zone}`);
    });
  }

  function scrollToZones() {
    document.querySelector(".zone-tabs")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (el) el.hidden = false;
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) el.hidden = true;
    if (id === "modal-preview") {
      const body = document.getElementById("modal-preview-body");
      if (body) body.innerHTML = "";
    }
  }

  function triggerWaterSplash() {
    const drops = document.getElementById("room-water-drops");
    if (!drops) return;
    drops.classList.remove("splash");
    void drops.offsetWidth;
    drops.classList.add("splash");
  }

  function pokeMi() {
    const btn = document.getElementById("btn-poke-mi");
    if (btn) {
      btn.classList.remove("poked");
      void btn.offsetWidth;
      btn.classList.add("poked");
    }
    const line = POKE_LINES[pokeIdx % POKE_LINES.length];
    pokeIdx += 1;
    setSpeech(line);
  }

  /* ==================== 渲染数据（零后台参数，纯温暖叙事） ==================== */
  function renderPlant(plant) {
    const stIdx = Math.max(0, Math.min(4, Number(plant.stage || 0)));
    const hyd = Number(plant.hydration ?? 65);
    const totalWaters = Number(plant.water_count || 0) + Number(pendingState.pending_water_delta || 0);
    const icon = PLANT_ICONS[stIdx] || "🌿";
    const thirsty = hyd < 45 && Number(pendingState.pending_water_delta || 0) === 0;
    const story = thirsty
      ? `${PLANT_STAGE_STORIES[stIdx]}，不过泥土有点干干的，好像口渴了呢～`
      : `${PLANT_STAGE_STORIES[stIdx]}，叶子看起来水灵灵的！`;

    setText("room-plant-sprite", icon);
    setText("hs-plant-tag", thirsty ? `${icon} 猫薄荷口渴啦 · 点我浇水` : `${icon} 窗台猫薄荷 · 点我浇水`);
    setText("modal-plant-icon", icon);
    setText("modal-plant-name", plant.name || "窗台猫薄荷");
    setText("modal-plant-story", story);

    const lastBy = pendingState.last_watered_by || "";
    if (totalWaters > 0) {
      setText(
        "modal-plant-care",
        lastBy
          ? `最近 ${lastBy} 刚来帮它浇过水，已经被大家细心照料 ${totalWaters} 次啦✨`
          : `已经被大家细心照料过 ${totalWaters} 次啦✨`
      );
    } else {
      setText("modal-plant-care", "还没有人给它浇过第一杯水呢，快来做第一个小园丁吧～");
    }
  }

  function renderNotes(roomNotes) {
    const merged = [];
    const seen = new Set();
    const pendingNotes = Array.isArray(pendingState.pending_notes) ? pendingState.pending_notes : [];
    for (const n of [...pendingNotes].reverse()) {
      if (n && n.id && !seen.has(n.id)) {
        seen.add(n.id);
        merged.push({ ...n, pending: true });
      }
    }
    for (const n of [...(Array.isArray(roomNotes) ? roomNotes : [])].reverse()) {
      if (n && !seen.has(n.id)) {
        seen.add(n.id);
        merged.push(n);
      }
    }
    const grid = document.getElementById("sc-notes-grid");
    if (!grid) return;
    grid.innerHTML = merged.length
      ? merged.map((n) => `
          <article class="sticky-note ${esc(n.color || "pink")}">
            <div class="sticky-text">${esc(n.text)}</div>
            <div class="sticky-meta">
              <span>${esc(n.author_name || "小伙伴")} · ${relativeTime(n.created_at)}</span>
              ${n.pending ? `<span class="pending-tag">刚贴上✨</span>` : ""}
            </div>
          </article>
        `).join("")
      : `<div class="empty-hint">白板还空空的，熟人敲门后就可以给弥酱贴第一张便利贴哦～</div>`;
  }

  function renderAll() {
    if (!snapshot) return;
    const agent = snapshot.agent || {};
    const room = snapshot.room || {};
    const studio = snapshot.studio || {};
    const daily = snapshot.daily || {};
    const scene = room.scene || {};
    const plant = room.plant || {};

    const agentName = agent.full_name || agent.name || "星见弥";
    setText("sc-agent-name", agentName);
    document.title = `${agentName}的秘密小屋 · ShowcaseSite`;

    currentLight = LIGHT_CYCLE.includes(scene.lighting) ? scene.lighting : "warm";
    currentWeather = WEATHER_CYCLE.includes(scene.weather) ? scene.weather : "clear";
    applySceneClasses();

    const actStory = (scene.activity_text || "").trim() || ACT_STORY[scene.activity] || "正在小屋里悠闲放松呢～";
    setText("sc-room-mood-tag", `${WEATHER_LABELS[currentWeather] || "☀️ 晴朗"} · ${actStory}`);
    setSpeech(actStory);

    const bgm = scene.bgm || {};
    const bgmTitle = (bgm.title || "").trim();
    const disc = document.getElementById("sc-bgm-disc");
    if (disc) disc.classList.toggle("spin", !!bgmTitle);
    setText("sc-bgm-text", bgmTitle ? `${bgmTitle}${bgm.artist ? ` · ${bgm.artist}` : ""}` : "此刻小屋安安静静的");

    renderPlant(plant);
    renderNotes(room.whiteboard);

    // 妹妹串门彩蛋
    const sisterVisits = Array.isArray(snapshot.sister_visits) ? snapshot.sister_visits : [];
    const sisEl = document.getElementById("sc-sister-list");
    if (sisEl) {
      sisEl.innerHTML = sisterVisits.length
        ? sisterVisits.map((s) => `
            <div class="warm-row">
              <div class="warm-row-text">🌸 <strong>${esc(s.author_name || "星见绫香")}</strong>：${esc(s.text)}</div>
              <div class="warm-row-time">${relativeTime(s.created_at)}</div>
            </div>
          `).join("")
        : `<div class="empty-hint">绫香最近还没来偷吃零食呢，说不定待会儿就悄悄推门进来啦～</div>`;
    }

    // 近期小屋小事（融合 visitor_log 与 activity_log）
    const acts = Array.isArray(room.activity_log) ? room.activity_log : [];
    const actsEl = document.getElementById("sc-acts-list");
    if (actsEl) {
      actsEl.innerHTML = acts.length
        ? [...acts].reverse().slice(0, 8).map((a) => `
            <div class="warm-row">
              <div class="warm-row-text"><strong>${esc(a.author_name || agentName)}</strong> · ${esc(a.text || "在小屋里逛了逛")}</div>
              <div class="warm-row-time">${relativeTime(a.created_at)}</div>
            </div>
          `).join("")
        : `<div class="empty-hint">小屋刚收拾好，正等着大家留下第一串足迹呢～</div>`;
    }

    // 创意工坊公开作品柜
    currentArtifacts = Array.isArray(studio.artifacts) ? studio.artifacts : [];
    const stGrid = document.getElementById("sc-studio-grid");
    if (stGrid) {
      stGrid.innerHTML = currentArtifacts.length
        ? [...currentArtifacts].reverse().map((a) => {
            const url = safeStaticUrl(a.static_url);
            const isToy = a.kind === "web_toy";
            return `
              <article class="art-card" data-art-id="${esc(a.id)}">
                <div class="art-thumb">
                  ${!isToy && url
                    ? `<img src="${esc(url)}" alt="${esc(a.title)}" loading="lazy">`
                    : `<div class="toy-cover"><span class="big-emoji">🎮</span><span>点我打开小玩具</span></div>`}
                </div>
                <div class="art-body">
                  <div class="art-title">${isToy ? "✨ " : "🎨 "}${esc(a.title || "弥酱的小作品")}</div>
                  ${a.caption ? `<div class="art-caption">${esc(a.caption)}</div>` : ""}
                </div>
              </article>
            `;
          }).join("")
        : `<div class="empty-hint">作品柜还在等弥酱的新画作，去 QQ 群约她画一张小卡片吧～</div>`;
    }

    // 照片墙
    const pins = Array.isArray(room.pinboard) ? room.pinboard : [];
    const pinGrid = document.getElementById("sc-pins-grid");
    if (pinGrid) {
      pinGrid.innerHTML = pins.length
        ? [...pins].reverse().map((p) => {
            const img = safeStaticUrl(p.image_url);
            return `
              <article class="pin-card">
                ${img ? `<img src="${esc(img)}" alt="${esc(p.title)}" loading="lazy" referrerpolicy="no-referrer">` : ""}
                <div class="art-title">${p.pinned ? "📌 " : ""}${esc(p.title)}</div>
                ${p.caption ? `<div class="art-caption">${esc(p.caption)}</div>` : ""}
              </article>
            `;
          }).join("")
        : `<div class="empty-hint">照片墙还留着空位，准备挂上新拍的瞬间～</div>`;
    }

    // 房间摆件
    const decor = Array.isArray(room.decor) ? room.decor : [];
    const decGrid = document.getElementById("sc-decor-grid");
    if (decGrid) {
      decGrid.innerHTML = decor.length
        ? [...decor].reverse().map((d) => `
            <div class="decor-item">
              <div class="decor-emoji">${esc(d.emoji || "🎁")}</div>
              <div class="decor-name">${esc(d.name)}</div>
              ${d.note ? `<div class="decor-note">${esc(d.note)}</div>` : ""}
            </div>
          `).join("")
        : `<div class="empty-hint">书架和窗台刚擦干净，还没放上新摆件呢～</div>`;
    }

    // 书桌手账
    const nbs = Array.isArray(room.notebooks) ? room.notebooks : [];
    const nbEl = document.getElementById("sc-nb-list");
    if (nbEl) {
      nbEl.innerHTML = nbs.length
        ? [...nbs].reverse().map((nb) => `
            <article class="notebook-entry">
              <div class="entry-title">📔 ${esc(nb.title)}</div>
              <div class="entry-body">${esc(nb.content)}</div>
              <div class="entry-meta">${relativeTime(nb.updated_at || nb.created_at)}</div>
            </article>
          `).join("")
        : `<div class="empty-hint">手账本翻开还是崭新的白纸，等弥酱写下新故事～</div>`;
    }

    // 空间随笔
    const qzone = Array.isArray(daily.qzone) ? daily.qzone : [];
    const qzEl = document.getElementById("sc-qzone-list");
    if (qzEl) {
      qzEl.innerHTML = qzone.length
        ? qzone.map((q) => `
            <article class="warm-row">
              <div class="entry-body">${esc(q.content)}</div>
              <div class="entry-meta">${esc([q.date, q.time].filter(Boolean).join(" "))}</div>
            </article>
          `).join("")
        : `<div class="empty-hint">弥酱最近还没发新的公开随笔哦～</div>`;
    }

    // B 站安利
    const bili = Array.isArray(daily.bili) ? daily.bili : [];
    const biliEl = document.getElementById("sc-bili-grid");
    if (biliEl) {
      biliEl.innerHTML = bili.length
        ? bili.map((b) => `
            <a class="bili-card" href="${esc(b.url || "https://www.bilibili.com/")}" target="_blank" rel="noopener noreferrer">
              <span class="bili-tag">📺 ${esc(b.attitude || "弥酱安利")}</span>
              <div class="bili-title">${esc(b.title)}</div>
              ${b.summary ? `<div class="bili-summary">${esc(b.summary)}</div>` : ""}
              <div class="bili-foot">UP：${esc(b.author || "B站小伙伴")} ${b.date ? `· ${esc(b.date)}` : ""}</div>
            </a>
          `).join("")
        : `<div class="empty-hint">弥酱今天还没刷到想安利给大家的新视频呢～</div>`;
    }

    // 御神签池
    if (Array.isArray(daily.omikuji_pool) && daily.omikuji_pool.length) {
      omikujiPool = daily.omikuji_pool;
    }
  }

  function openArtifactPreview(item) {
    const url = safeStaticUrl(item.static_url);
    if (!url) return;
    setText("modal-preview-title", `${item.kind === "web_toy" ? "✨ " : "🎨 "}${item.title || "作品欣赏"}`);
    const body = document.getElementById("modal-preview-body");
    if (body) {
      body.innerHTML = item.kind === "web_toy"
        ? `<iframe sandbox="allow-scripts" referrerpolicy="no-referrer" src="${esc(url)}"></iframe>`
        : `<img src="${esc(url)}" alt="${esc(item.title || "")}" referrerpolicy="no-referrer">`;
    }
    openModal("modal-preview");
  }

  /* ==================== 每日猫猫御神签（单日固定签） ==================== */
  function getTodayKey() {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  }

  function getVisitorSeed() {
    let seed = localStorage.getItem(OMIKUJI_SEED_KEY);
    if (!seed) {
      seed = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
      localStorage.setItem(OMIKUJI_SEED_KEY, seed);
    }
    return seed;
  }

  function simpleHash(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i += 1) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return Math.abs(h >>> 0);
  }

  function drawDailyOmikuji() {
    const shaker = document.getElementById("omikuji-shaker");
    if (shaker) {
      shaker.classList.remove("shaking");
      void shaker.offsetWidth;
      shaker.classList.add("shaking");
    }
    const today = getTodayKey();
    const identity = session ? `v:${session.name}` : getVisitorSeed();
    const idx = simpleHash(`${today}|${identity}`) % omikujiPool.length;
    const fortune = omikujiPool[idx];
    const prevDate = localStorage.getItem(OMIKUJI_DRAW_KEY);
    const alreadyDrawn = prevDate === today;
    localStorage.setItem(OMIKUJI_DRAW_KEY, today);

    setTimeout(() => {
      setText("omi-level", fortune.level || "✨【吉】");
      setText("omi-title", fortune.title || "今日猫猫签");
      setText("omi-poem", fortune.poem || "");
      setText("omi-yi", fortune.yi || "开心生活");
      setText("omi-ji", fortune.ji || "烦恼内耗");
      setText("omi-comment", fortune.comment || "今天也要开开心心喵～");
      const repeatEl = document.getElementById("omi-repeat-note");
      if (repeatEl) {
        repeatEl.hidden = !alreadyDrawn;
        repeatEl.textContent = "抓到啦！今天已经抽过一次签了哦，命运可不能偷偷重摇喵～";
      }
      const slip = document.getElementById("omikuji-result");
      if (slip) slip.hidden = false;
      setSpeech(alreadyDrawn ? "抓到你想偷偷重抽签啦喵～今天的运势已经定好咯！" : `抽到${fortune.level || "新签"}啦！快看看弥酱给你的小批注～`);
    }, 360);
  }

  /* ==================== 与阿里云 api.php 通信 ==================== */
  async function loadApiStatus() {
    try {
      const resp = await fetch("./api.php?action=status", { cache: "no-store" });
      const ct = resp.headers.get("content-type") || "";
      if (!resp.ok || !ct.includes("application/json")) return;
      const data = await resp.json();
      if (!data || !data.ok) return;
      apiAvailable = true;
      pendingState = {
        pending_water_delta: Number(data.pending_water_delta || 0),
        last_watered_by: String(data.last_watered_by || ""),
        pending_notes: Array.isArray(data.pending_notes) ? data.pending_notes : []
      };
      if (session && session.token) {
        try {
          const meResp = await fetch("./api.php", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action: "me", token: session.token })
          });
          const meData = await meResp.json().catch(() => ({}));
          if (!meResp.ok || !meData.authenticated) {
            saveSession(null);
          } else {
            saveSession({ ...session, username: meData.username || session.username, name: meData.name || session.name, tier: meData.tier || session.tier });
          }
        } catch (_) {}
      }
      if (snapshot) {
        renderPlant(snapshot.room?.plant || {});
        renderNotes(snapshot.room?.whiteboard || []);
      }
    } catch (_) {
      apiAvailable = false;
    }
  }

  async function postApi(payload) {
    if (!apiAvailable) {
      throw new Error("当前是本地预览模式，部署到 example.org 后就能直接浇水和贴便利贴啦～");
    }
    const resp = await fetch("./api.php", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
      if (data.need_verify) {
        saveSession(null);
      }
      throw new Error(data.message || "小屋门铃没听清，稍后再试试哦～");
    }
    return data;
  }

  async function loadSnapshot() {
    try {
      const resp = await fetch("./data/public_room.json", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      snapshot = await resp.json();
      renderAll();
    } catch (_) {
      setSpeech("小屋还在整理中，等弥酱把最新布置放出来就可以逛啦～");
    }
  }

  /* ==================== 事件绑定 ==================== */
  function bindEvents() {
    // 房间热区点击
    document.querySelectorAll(".hotspot").forEach((el) => {
      el.addEventListener("click", () => {
        const spot = el.dataset.spot;
        if (spot === "window") {
          currentWeather = WEATHER_CYCLE[(WEATHER_CYCLE.indexOf(currentWeather) + 1) % WEATHER_CYCLE.length];
          applySceneClasses();
          setSpeech(`窗外变成「${WEATHER_LABELS[currentWeather]}」啦，好喜欢这个氛围～`);
        } else if (spot === "lamp") {
          currentLight = LIGHT_CYCLE[(LIGHT_CYCLE.indexOf(currentLight) + 1) % LIGHT_CYCLE.length];
          applySceneClasses();
          setSpeech(`啪嗒～把灯光换成了「${LIGHT_LABELS[currentLight]}」哦！`);
        } else if (spot === "plant") {
          openModal("modal-water");
        } else if (spot === "whiteboard") {
          switchZone("notes");
          scrollToZones();
        } else if (spot === "pinboard") {
          switchZone("gallery");
          scrollToZones();
        } else if (spot === "desk") {
          switchZone("daily");
          scrollToZones();
        } else if (spot === "omikuji") {
          switchZone("omikuji");
          scrollToZones();
        }
      });
    });

    document.getElementById("btn-poke-mi")?.addEventListener("click", pokeMi);

    // 快捷条
    document.getElementById("btn-quick-water")?.addEventListener("click", () => openModal("modal-water"));
    document.getElementById("btn-quick-note")?.addEventListener("click", () => {
      switchZone("notes");
      const composer = document.getElementById("note-composer");
      if (composer) composer.hidden = false;
      updateNoteComposerAuth();
      scrollToZones();
    });
    document.getElementById("btn-quick-omikuji")?.addEventListener("click", () => {
      switchZone("omikuji");
      scrollToZones();
    });
    document.getElementById("btn-quick-light")?.addEventListener("click", () => {
      currentLight = LIGHT_CYCLE[(LIGHT_CYCLE.indexOf(currentLight) + 1) % LIGHT_CYCLE.length];
      applySceneClasses();
      setSpeech(`灯光切换到「${LIGHT_LABELS[currentLight]}」啦～`);
    });
    document.getElementById("btn-quick-poke")?.addEventListener("click", pokeMi);

    // 分区标签
    document.querySelectorAll(".zone-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchZone(btn.dataset.zone));
    });

    // 弹窗开关
    document.querySelectorAll(".modal-close").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.close));
    });
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) closeModal(backdrop.id);
      });
    });

    // 小屋通行证（登录 / 门卡注册 / 门卡重设密码）
    document.getElementById("btn-auth-door")?.addEventListener("click", () => openModal("modal-auth"));
    document.getElementById("btn-composer-verify")?.addEventListener("click", () => openModal("modal-auth"));
    document.getElementById("btn-auth-logout")?.addEventListener("click", () => {
      saveSession(null);
      showToast("已退出小屋通行证");
    });

    let authMode = "login";
    const submitLabelMap = { login: "登录小屋", register: "绑定门卡并注册", reset: "重设密码并登录" };
    document.querySelectorAll(".mode-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        authMode = tab.dataset.authMode || "login";
        document.querySelectorAll(".mode-tab").forEach((t) => t.classList.toggle("active", t === tab));
        document.getElementById("auth-login-fields").hidden = authMode !== "login";
        document.getElementById("auth-register-fields").hidden = authMode !== "register";
        document.getElementById("auth-reset-fields").hidden = authMode !== "reset";
        setText("btn-submit-auth", submitLabelMap[authMode] || "提交");
      });
    });

    document.getElementById("auth-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = document.getElementById("btn-submit-auth");
      let payload = null;
      if (authMode === "login") {
        payload = {
          action: "login",
          username: (document.getElementById("auth-login-user")?.value || "").trim(),
          password: document.getElementById("auth-login-pass")?.value || ""
        };
      } else if (authMode === "register") {
        payload = {
          action: "register",
          room_key: (document.getElementById("auth-reg-key")?.value || "").trim(),
          username: (document.getElementById("auth-reg-user")?.value || "").trim(),
          password: document.getElementById("auth-reg-pass")?.value || ""
        };
      } else {
        payload = {
          action: "reset_password",
          room_key: (document.getElementById("auth-reset-key")?.value || "").trim(),
          new_password: document.getElementById("auth-reset-pass")?.value || ""
        };
      }
      if (btn) btn.disabled = true;
      try {
        const res = await postApi(payload);
        saveSession({ username: res.username, name: res.name, tier: res.tier, token: res.token });
        ["auth-login-pass", "auth-reg-key", "auth-reg-pass", "auth-reset-key", "auth-reset-pass"].forEach((id) => {
          const el = document.getElementById(id);
          if (el) el.value = "";
        });
        closeModal("modal-auth");
        showToast(res.message || `欢迎 ${res.name} 回来串门！`);
        setSpeech(`呀，是 ${res.name} 来啦！欢迎随便在白板上留便签哦～`);
      } catch (err) {
        showToast(err.message);
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    // 浇水提交
    document.getElementById("water-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = document.getElementById("btn-submit-water");
      const nick = (document.getElementById("water-nick-input")?.value || "").trim();
      if (btn) btn.disabled = true;
      try {
        const res = await postApi({
          action: "water",
          nickname: nick,
          token: session?.token || ""
        });
        pendingState.pending_water_delta += 1;
        pendingState.last_watered_by = res.author_name || nick || "小伙伴";
        renderPlant(snapshot?.room?.plant || {});
        closeModal("modal-water");
        triggerWaterSplash();
        showToast(res.message || "浇水成功啦！");
        setSpeech(res.message || "哗啦哗啦～猫薄荷喝得好开心！");
      } catch (err) {
        showToast(err.message);
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    // 便利贴编辑与提交
    document.getElementById("btn-open-note-composer")?.addEventListener("click", () => {
      const box = document.getElementById("note-composer");
      if (box) box.hidden = !box.hidden;
      updateNoteComposerAuth();
    });
    document.getElementById("btn-cancel-note")?.addEventListener("click", () => {
      const box = document.getElementById("note-composer");
      if (box) box.hidden = true;
    });
    document.querySelectorAll(".color-dot").forEach((dot) => {
      dot.addEventListener("click", () => {
        selectedNoteColor = dot.dataset.color || "pink";
        document.querySelectorAll(".color-dot").forEach((d) => d.classList.toggle("active", d === dot));
      });
    });
    document.getElementById("note-text-input")?.addEventListener("input", (e) => {
      setText("note-char-count", `${(e.target.value || "").length}/120`);
    });
    document.getElementById("note-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = document.getElementById("note-text-input");
      const btn = document.getElementById("btn-submit-note");
      const text = (input?.value || "").trim();
      if (!text) {
        showToast("先写几句话再贴上去吧～");
        return;
      }
      if (btn) btn.disabled = true;
      try {
        const res = await postApi({
          action: "add_note",
          text,
          color: selectedNoteColor,
          token: session?.token || ""
        });
        if (res.note) {
          pendingState.pending_notes.push(res.note);
          renderNotes(snapshot?.room?.whiteboard || []);
        }
        if (input) input.value = "";
        setText("note-char-count", "0/120");
        const box = document.getElementById("note-composer");
        if (box) box.hidden = true;
        showToast(res.message || "便利贴贴上去啦✨");
        setSpeech("收到你的新便利贴啦！待会儿我就仔细看哦～");
      } catch (err) {
        showToast(err.message);
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    // 作品预览
    document.getElementById("sc-studio-grid")?.addEventListener("click", (e) => {
      const card = e.target.closest("[data-art-id]");
      if (!card) return;
      const found = currentArtifacts.find((a) => a.id === card.dataset.artId);
      if (found) openArtifactPreview(found);
    });

    // 御神签
    document.getElementById("btn-draw-omikuji")?.addEventListener("click", drawDailyOmikuji);
  }

  document.addEventListener("DOMContentLoaded", () => {
    initTheme();
    updateAuthUI();
    bindEvents();
    loadSnapshot();
    loadApiStatus();
  });
})();
