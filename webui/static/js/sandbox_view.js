/**
 * webui/static/js/sandbox_view.js — 弥酱的秘密基地 / 电子小屋控制台 (V5.8)
 */
const SandboxView = {
  _initialized: false,
  _loading: false,
  _studioLoading: false,
  _showcaseLoading: false,
  _subView: "room",
  _studioMode: "card",
  _studioFilter: "all",
  _lastState: null,
  _lastPublic: null,
  _lastStudio: null,
  _lastStudioPublic: null,
  _publicDrawerOpen: false,
  _studioPublicDrawerOpen: false,
  _editingNotebookId: null,
  _toastTimer: null,

  ACTIVITY_META: {
    desk_drawing: { icon: "🎨", label: "书桌涂鸦" },
    catbed_nap: { icon: "😴", label: "猫窝打盹" },
    window_gazing: { icon: "🪟", label: "窗边发呆" },
    music_chilling: { icon: "🎧", label: "听歌放空" },
    gaming_chill: { icon: "🎮", label: "摸鱼打游戏" },
    bili_surfing: { icon: "📺", label: "刷B站手账" },
    sleeping: { icon: "💤", label: "关灯睡觉" }
  },

  LIGHTING_META: {
    warm: { icon: "💡", label: "暖黄台灯" },
    nightlamp: { icon: "🌙", label: "温柔小夜灯" },
    neon: { icon: "🌈", label: "赛博霓虹" },
    off: { icon: "🌑", label: "熄灯" }
  },

  WEATHER_META: {
    clear: { icon: "☀️", label: "晴朗微风" },
    rain: { icon: "🌧️", label: "窗外小雨" },
    cloudy: { icon: "☁️", label: "软云阴天" },
    starry: { icon: "✨", label: "星河夜空" }
  },

  PLANT_ICONS: ["🌰", "🌱", "🌿", "🌷", "🌸"],

  SOURCE_LABELS: {
    bili: "📺 B站",
    meme: "😂 梗图",
    artwork: "🎨 作品",
    chat: "💬 聊天",
    master: "👑 主人"
  },

  CATEGORY_LABELS: {
    diary: "📖 日记",
    bili_list: "📺 B站清单",
    quotes: "💬 语录",
    secret: "🔒 悄悄话"
  },

  PLACEMENT_LABELS: {
    desk: "🖥️ 书桌",
    window: "🪟 窗台",
    shelf: "📚 书架",
    wall: "🖼️ 墙面",
    floor: "🧸 地板"
  },

  init() {
    if (this._initialized) return;
    this._initialized = true;

    const bindClick = (id, fn) => {
      const el = document.getElementById(id);
      if (el) el.addEventListener("click", fn);
    };

    // A/B 子视图切换 (电子小屋 vs 离线创意工坊)
    document.querySelectorAll(".sb-subnav-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        const view = btn.getAttribute("data-sb-subview");
        if (view) this.switchSubView(view);
      });
    });

    // 工坊创作模式切换
    const modeTabs = document.getElementById("sb-st-mode-tabs");
    if (modeTabs) {
      modeTabs.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-st-mode]");
        if (!btn) return;
        this.switchStudioMode(btn.getAttribute("data-st-mode") || "card");
      });
    }

    // 工坊作品类型过滤
    const filterBar = document.getElementById("sb-st-filter-bar");
    if (filterBar) {
      filterBar.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-st-filter]");
        if (!btn) return;
        this._studioFilter = btn.getAttribute("data-st-filter") || "all";
        filterBar.querySelectorAll("[data-st-filter]").forEach(b => {
          b.classList.toggle("active", b.getAttribute("data-st-filter") === this._studioFilter);
        });
        this.renderStudioArtifacts(this._lastStudio?.artifacts || []);
      });
    }

    // 工坊快捷操作
    bindClick("btn-st-toggle-public", () => this.toggleStudioPublicDrawer());
    bindClick("btn-st-probe-runtime", () => this.runStudioAction({ action: "probe_runtime" }, "🔍 已重新探测沙盒运行时"));
    bindClick("btn-st-close-preview", () => this.closeStudioPreview());

    // 工坊：生成结构化视觉卡片
    bindClick("btn-st-create-card", () => {
      const titleEl = document.getElementById("input-st-card-title");
      const capEl = document.getElementById("input-st-card-caption");
      const textEl = document.getElementById("input-st-card-text");
      const title = (titleEl?.value || "").trim();
      const text = (textEl?.value || "").trim();
      const template = document.getElementById("sel-st-card-tpl")?.value || "card";
      const theme = document.getElementById("sel-st-card-theme")?.value || "neon_dark";
      const visibility = document.getElementById("sel-st-card-vis")?.value || "public";
      if (!title && !text) return this.showToast("请填写标题或正文内容~", true);
      const payload = {
        action: "create_card",
        title: title || "弥酱小卡片",
        caption: (capEl?.value || "").trim(),
        text,
        template,
        theme,
        visibility
      };
      if (template === "comparison" || template === "chart") {
        const lines = text.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
        if (template === "chart" && lines.length) {
          const labels = [];
          const values = [];
          lines.forEach(line => {
            const m = line.match(/^(.+?)\s*[:：=]\s*(-?\d+(?:\.\d+)?)$/);
            if (m) {
              labels.push(m[1].trim());
              values.push(Number(m[2]));
            }
          });
          if (labels.length >= 2) {
            payload.labels = labels;
            payload.values = values;
          }
        } else if (template === "comparison" && lines.length) {
          payload.items = lines.map(line => {
            const parts = line.split(/[:：|]/);
            return parts.length >= 2
              ? { label: parts[0].trim(), value: parts.slice(1).join(" ").trim() }
              : { label: line, value: "" };
          });
        }
      }
      this.runStudioAction(payload, "🎨 视觉卡片已渲染并收入作品柜", (res) => {
        if (res?.result?.id) this.openStudioPreview(res.result);
      });
    });

    // 工坊：离线运行 Python
    bindClick("btn-st-run-py", () => {
      const code = document.getElementById("input-st-py-code")?.value || "";
      if (!code.trim()) return this.showToast("请先输入 Python 代码~", true);
      const title = (document.getElementById("input-st-py-title")?.value || "").trim();
      const visibility = document.getElementById("sel-st-py-vis")?.value || "public";
      const save_script = !!document.getElementById("chk-st-py-save")?.checked;
      this.runStudioAction(
        { action: "run_python", code, title, visibility, save_script },
        "🐍 离线沙盒运行完成",
        (res) => this.renderPythonConsole(res?.result),
        (res) => this.renderPythonConsole(res?.result)
      );
    });

    // 工坊：创建 HTML 小玩具
    bindClick("btn-st-create-toy", () => {
      const titleEl = document.getElementById("input-st-toy-title");
      const capEl = document.getElementById("input-st-toy-caption");
      const htmlEl = document.getElementById("input-st-toy-html");
      const title = (titleEl?.value || "").trim();
      const html_content = (htmlEl?.value || "").trim();
      if (!title || !html_content) return this.showToast("请填写小玩具名称和 HTML 代码~", true);
      const visibility = document.getElementById("sel-st-toy-vis")?.value || "public";
      this.runStudioAction(
        { action: "create_web_toy", title, caption: (capEl?.value || "").trim(), html_content, visibility },
        "✨ HTML 小玩具已收录，可立即安全沙盒预览",
        (res) => {
          if (res?.result?.id) this.openStudioPreview(res.result);
        }
      );
    });

    // 工坊：保存设置
    bindClick("btn-st-save-settings", () => {
      const payload = {
        action: "settings",
        studio_enabled: !!document.getElementById("chk-st-enabled")?.checked,
        studio_runtime: document.getElementById("sel-st-runtime")?.value || "auto",
        studio_timeout_sec: Number(document.getElementById("input-st-timeout")?.value || 20),
        studio_memory_mb: Number(document.getElementById("input-st-mem")?.value || 256),
        studio_guest_daily_limit: Number(document.getElementById("input-st-guest-limit")?.value || 3),
        studio_guest_cooldown_sec: Number(document.getElementById("input-st-guest-cd")?.value || 300)
      };
      this.runStudioAction(payload, "⚙️ 工坊安全与资源配置已保存");
    });

    // 公网展馆 (V6.0+) 按钮绑定
    bindClick("btn-sc-pull-inbox", () => this.runShowcaseAction({ action: "pull_inbox", dry_run: false }, "📥 已完成公网访客互动拉取与合并！"));
    bindClick("btn-sc-export-now", () => this.runShowcaseAction({ action: "export_now" }, "📦 已完成隐私审计并打包静态展馆快照！"));
    bindClick("btn-sc-dry-run", () => this.runShowcaseAction({ action: "push_now", force: true, dry_run: true }, "🧪 干跑校验完成（已导出并核验推送命令，未实际传输）"));
    bindClick("btn-sc-push-now", () => this.runShowcaseAction({ action: "push_now", force: true, dry_run: false }, "🚀 已完成双向同步并推送最新小屋至阿里云！"));
    bindClick("btn-sc-get-master-key", () => this.runShowcaseAction({ action: "get_master_key" }, "🔑 已获取主人专属小屋门卡密钥（可在上方复制）"));
    bindClick("btn-sc-rotate-keys", () => {
      if (!window.confirm("确定要重置全站门卡锁吗？下次推送同步后，所有旧门卡与旧登录态都会失效，需要重新私聊弥酱领取新门卡。")) return;
      this.runShowcaseAction({ action: "rotate_keys" }, "🔄 全站门卡锁已重置，请点击「🚀 双向同步至阿里云」使其生效！");
    });
    bindClick("btn-sc-save-settings", () => {
      const payload = {
        action: "settings",
        public_showcase_enabled: !!document.getElementById("chk-sc-enabled")?.checked,
        public_showcase_auto_push: !!document.getElementById("chk-sc-autopush")?.checked,
        public_showcase_sync_inbox: !!document.getElementById("chk-sc-sync-inbox")?.checked,
        public_showcase_remote_host: (document.getElementById("input-sc-host")?.value || "").trim(),
        public_showcase_remote_user: (document.getElementById("input-sc-user")?.value || "").trim(),
        public_showcase_ssh_port: Number(document.getElementById("input-sc-port")?.value || 22),
        public_showcase_remote_dir: (document.getElementById("input-sc-dir")?.value || "").trim(),
        public_showcase_transport: document.getElementById("sel-sc-transport")?.value || "auto",
        public_showcase_interval_min: Number(document.getElementById("input-sc-interval")?.value || 15),
        public_showcase_public_url: (document.getElementById("input-sc-url")?.value || "").trim(),
        public_showcase_passphrase: (document.getElementById("input-sc-passphrase")?.value || "").trim(),
        public_showcase_ssh_key: (document.getElementById("input-sc-key")?.value || "").trim()
      };
      this.runShowcaseAction(payload, "💾 阿里云公网展馆配置已保存");
    });

    // 顶部快捷按钮
    bindClick("btn-sb-toggle-public", () => this.togglePublicDrawer());
    bindClick("btn-sb-ambient-tick", () => this.runAction({ action: "ambient_tick", force: true }, "✨ 已触发一次小屋日常"));
    bindClick("btn-sb-mark-seen", () => this.runAction({ action: "mark_all_seen" }, "✓ 已将所有互动标为弥酱已读"));

    // 场景芯片代理点击
    const stageControls = document.getElementById("sb-scene-controls");
    if (stageControls) {
      stageControls.addEventListener("click", (e) => {
        const btn = e.target.closest(".sb-chip-btn");
        if (!btn) return;
        const field = btn.getAttribute("data-scene-field");
        const val = btn.getAttribute("data-scene-val");
        if (!field || !val) return;
        this.runAction({ action: "set_scene", [field]: val });
      });
    }

    // 保存自定义状态与 BGM
    bindClick("btn-sb-save-scene-extra", () => {
      const textVal = (document.getElementById("input-sb-activity-text")?.value || "").trim();
      const titleVal = (document.getElementById("input-sb-bgm-title")?.value || "").trim();
      const artistVal = (document.getElementById("input-sb-bgm-artist")?.value || "").trim();
      const payload = { action: "set_scene", bgm_title: titleVal, bgm_artist: artistVal };
      if (textVal) payload.activity_text = textVal;
      this.runAction(payload, "💾 已更新小屋状态与 BGM");
    });

    // 浇水与设置保存
    bindClick("btn-sb-water-plant", () => this.runAction({ action: "water_plant" }, "💧 给窗台猫薄荷浇水啦！"));
    bindClick("btn-sb-save-settings", () => {
      const roomEnabled = !!document.getElementById("chk-sb-room-enabled")?.checked;
      const minAff = Number(document.getElementById("input-sb-min-affection")?.value || 200);
      const dailyLim = Number(document.getElementById("input-sb-daily-limit")?.value || 2);
      this.runAction({
        action: "settings",
        room_enabled: roomEnabled,
        min_group_affection: Number.isFinite(minAff) ? Math.max(200, minAff) : 200,
        daily_ambient_limit: Number.isFinite(dailyLim) ? Math.max(0, Math.min(10, Math.round(dailyLim))) : 2
      }, "⚙️ 小屋权限与日常设置已保存");
    });

    // 白板新增
    bindClick("btn-sb-add-note", () => {
      const textEl = document.getElementById("input-sb-note-text");
      const text = (textEl?.value || "").trim();
      if (!text) return this.showToast("请先输入便利贴内容~", true);
      const color = document.getElementById("sel-sb-note-color")?.value || "pink";
      const visibility = document.getElementById("sel-sb-note-vis")?.value || "public";
      this.runAction({ action: "add_note", text, color, visibility }, "📝 便利贴已贴到白板上", () => {
        if (textEl) textEl.value = "";
      });
    });

    // 照片墙表单切换与新增
    bindClick("btn-sb-toggle-pin-form", () => {
      document.getElementById("sb-pin-form")?.classList.toggle("open");
    });
    bindClick("btn-sb-add-pin", () => {
      const titleEl = document.getElementById("input-sb-pin-title");
      const capEl = document.getElementById("input-sb-pin-caption");
      const imgEl = document.getElementById("input-sb-pin-image");
      const title = (titleEl?.value || "").trim();
      if (!title) return this.showToast("请填写卡片标题~", true);
      const payload = {
        action: "add_pin",
        title,
        caption: (capEl?.value || "").trim(),
        image_url: (imgEl?.value || "").trim(),
        source_type: document.getElementById("sel-sb-pin-source")?.value || "master",
        visibility: document.getElementById("sel-sb-pin-vis")?.value || "public",
        pinned: !!document.getElementById("chk-sb-pin-top")?.checked
      };
      this.runAction(payload, "🖼️ 已钉上照片墙", () => {
        if (titleEl) titleEl.value = "";
        if (capEl) capEl.value = "";
        if (imgEl) imgEl.value = "";
        document.getElementById("sb-pin-form")?.classList.remove("open");
      });
    });

    // 手账本表单切换与新增/编辑
    bindClick("btn-sb-toggle-nb-form", () => {
      this._editingNotebookId = null;
      this._syncNotebookFormMode();
      document.getElementById("sb-nb-form")?.classList.toggle("open");
    });
    bindClick("btn-sb-cancel-nb", () => {
      this._editingNotebookId = null;
      this._syncNotebookFormMode();
      document.getElementById("sb-nb-form")?.classList.remove("open");
    });
    bindClick("btn-sb-save-nb", () => {
      const titleEl = document.getElementById("input-sb-nb-title");
      const contentEl = document.getElementById("input-sb-nb-content");
      const title = (titleEl?.value || "").trim();
      const content = (contentEl?.value || "").trim();
      if (!title || !content) return this.showToast("手账标题和正文不能为空~", true);
      const category = document.getElementById("sel-sb-nb-cat")?.value || "diary";
      const visibility = document.getElementById("sel-sb-nb-vis")?.value || "public";
      const payload = this._editingNotebookId
        ? { action: "update_notebook", id: this._editingNotebookId, title, content, visibility }
        : { action: "add_notebook", title, content, category, visibility };
      const msg = this._editingNotebookId ? "📔 手账已更新" : "📔 新手账已收录";
      this.runAction(payload, msg, () => {
        this._editingNotebookId = null;
        this._syncNotebookFormMode();
        if (titleEl) titleEl.value = "";
        if (contentEl) contentEl.value = "";
        document.getElementById("sb-nb-form")?.classList.remove("open");
      });
    });

    // 摆件表单切换与新增
    bindClick("btn-sb-toggle-decor-form", () => {
      document.getElementById("sb-decor-form")?.classList.toggle("open");
    });
    bindClick("btn-sb-add-decor", () => {
      const nameEl = document.getElementById("input-sb-decor-name");
      const emojiEl = document.getElementById("input-sb-decor-emoji");
      const fromEl = document.getElementById("input-sb-decor-from");
      const noteEl = document.getElementById("input-sb-decor-note");
      const name = (nameEl?.value || "").trim();
      if (!name) return this.showToast("请填写摆件名称~", true);
      const payload = {
        action: "add_decor",
        name,
        emoji: (emojiEl?.value || "").trim() || "🎁",
        placement: document.getElementById("sel-sb-decor-place")?.value || "shelf",
        from_name: (fromEl?.value || "").trim() || "主人",
        note: (noteEl?.value || "").trim(),
        visibility: document.getElementById("sel-sb-decor-vis")?.value || "public"
      };
      this.runAction(payload, "🎁 新摆件已放进房间", () => {
        if (nameEl) nameEl.value = "";
        if (noteEl) noteEl.value = "";
        document.getElementById("sb-decor-form")?.classList.remove("open");
      });
    });

    // 列表区域统一事件代理（可见性切换、删除、手账编辑）
    const panel = document.getElementById("tab-sandbox");
    if (panel) {
      panel.addEventListener("click", (e) => {
        const visBtn = e.target.closest("[data-sb-vis]");
        if (visBtn) {
          const collection = visBtn.getAttribute("data-sb-col");
          const id = visBtn.getAttribute("data-sb-id");
          const nextVis = visBtn.getAttribute("data-sb-vis");
          if (collection && id && nextVis) {
            this.runAction(
              { action: "set_visibility", collection, id, visibility: nextVis },
              nextVis === "public" ? "🌐 已设为群友可见" : "🔒 已设为仅主人可见"
            );
          }
          return;
        }
        const delBtn = e.target.closest("[data-sb-del]");
        if (delBtn) {
          const action = delBtn.getAttribute("data-sb-del");
          const id = delBtn.getAttribute("data-sb-id");
          if (action && id) {
            this.runAction({ action, id }, "🗑️ 已移除该条目");
          }
          return;
        }
        const editBtn = e.target.closest("[data-sb-edit-nb]");
        if (editBtn) {
          const nbId = editBtn.getAttribute("data-sb-edit-nb");
          const nb = (this._lastState?.notebooks || []).find(item => item.id === nbId);
          if (nb) {
            this._editingNotebookId = nb.id;
            const titleEl = document.getElementById("input-sb-nb-title");
            const contentEl = document.getElementById("input-sb-nb-content");
            const catEl = document.getElementById("sel-sb-nb-cat");
            const visEl = document.getElementById("sel-sb-nb-vis");
            if (titleEl) titleEl.value = nb.title || "";
            if (contentEl) contentEl.value = nb.content || "";
            if (catEl) catEl.value = nb.category || "diary";
            if (visEl) visEl.value = nb.visibility || "public";
            this._syncNotebookFormMode();
            document.getElementById("sb-nb-form")?.classList.add("open");
            titleEl?.focus();
          }
          return;
        }
        // 工坊作品卡片操作代理
        const previewBtn = e.target.closest("[data-st-preview]");
        if (previewBtn) {
          const artId = previewBtn.getAttribute("data-st-preview");
          const art = (this._lastStudio?.artifacts || []).find(item => item.id === artId);
          if (art) this.openStudioPreview(art);
          return;
        }
        const pinArtBtn = e.target.closest("[data-st-pin]");
        if (pinArtBtn) {
          const artId = pinArtBtn.getAttribute("data-st-pin");
          if (artId) this.runStudioAction({ action: "pin_to_room", artifact_id: artId }, "📌 已联动钉入弥酱的小屋！");
          return;
        }
        const visArtBtn = e.target.closest("[data-st-vis]");
        if (visArtBtn) {
          const artId = visArtBtn.getAttribute("data-st-id");
          const nextVis = visArtBtn.getAttribute("data-st-vis");
          if (artId && nextVis) {
            this.runStudioAction(
              { action: "set_visibility", artifact_id: artId, visibility: nextVis },
              nextVis === "public" ? "🌐 作品已设为公开" : "🔒 作品已设为仅主人可见"
            );
          }
          return;
        }
        const delArtBtn = e.target.closest("[data-st-del]");
        if (delArtBtn) {
          const artId = delArtBtn.getAttribute("data-st-del");
          if (artId) this.runStudioAction({ action: "delete_artifact", artifact_id: artId }, "🗑️ 已删除该作品");
        }
      });
    }
  },

  switchSubView(view) {
    this._subView = (view === "studio" || view === "showcase") ? view : "room";
    document.querySelectorAll(".sb-subnav-btn").forEach(btn => {
      btn.classList.toggle("active", btn.getAttribute("data-sb-subview") === this._subView);
    });
    document.getElementById("sb-subview-room")?.classList.toggle("active", this._subView === "room");
    document.getElementById("sb-subview-studio")?.classList.toggle("active", this._subView === "studio");
    document.getElementById("sb-subview-showcase")?.classList.toggle("active", this._subView === "showcase");
    if (typeof SFX !== "undefined") SFX.playPulse();
    if (this._subView === "studio") {
      this.refreshStudio();
    } else if (this._subView === "showcase") {
      this.refreshShowcase();
    } else {
      this.refresh();
    }
  },

  switchStudioMode(mode) {
    this._studioMode = mode;
    document.querySelectorAll("#sb-st-mode-tabs [data-st-mode]").forEach(btn => {
      btn.classList.toggle("active", btn.getAttribute("data-st-mode") === mode);
    });
    ["card", "python", "webtoy"].forEach(m => {
      document.getElementById(`sb-st-mode-${m}`)?.classList.toggle("active", m === mode);
    });
  },

  _syncNotebookFormMode() {
    const saveBtn = document.getElementById("btn-sb-save-nb");
    const catEl = document.getElementById("sel-sb-nb-cat");
    if (saveBtn) saveBtn.textContent = this._editingNotebookId ? "💾 保存修改" : "➕ 写入手账";
    if (catEl) catEl.disabled = !!this._editingNotebookId;
  },

  showToast(message, isError = false) {
    const el = document.getElementById("sb-feedback-toast");
    if (!el) return;
    el.textContent = message || "";
    el.classList.remove("is-error", "is-ok", "show");
    el.classList.add("show", isError ? "is-error" : "is-ok");
    if (this._toastTimer) clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => el.classList.remove("show"), 4000);
  },

  async togglePublicDrawer() {
    this._publicDrawerOpen = !this._publicDrawerOpen;
    const drawer = document.getElementById("sb-public-drawer");
    if (drawer) drawer.classList.toggle("open", this._publicDrawerOpen);
    if (this._publicDrawerOpen) {
      const res = await ApiClient.getSandboxPublic();
      if (res?.success) {
        this._lastPublic = res.public_room || {};
        this.renderPublicPreview(this._lastPublic);
      } else {
        this.showToast(res?.message || res?.error || "获取公开视角预览失败", true);
      }
    }
  },

  async runAction(payload, okMsg = "", onSuccess = null) {
    if (typeof SFX !== "undefined") SFX.playPulse();
    const res = await ApiClient.manageSandbox(payload);
    if (res?.success) {
      if (onSuccess) onSuccess();
      this.renderOverview(res);
      this.showToast(okMsg || res.message || "操作成功", false);
      if (this._publicDrawerOpen) {
        const pubRes = await ApiClient.getSandboxPublic();
        if (pubRes?.success) {
          this._lastPublic = pubRes.public_room || {};
          this.renderPublicPreview(this._lastPublic);
        }
      }
    } else {
      this.showToast(res?.message || res?.error || "操作失败", true);
    }
  },

  async refresh() {
    if (this._subView === "studio") {
      await this.refreshStudio();
      return;
    }
    if (this._subView === "showcase") {
      await this.refreshShowcase();
      return;
    }
    if (this._loading) return;
    this._loading = true;
    try {
      const res = await ApiClient.getSandbox();
      if (res?.success) {
        this.renderOverview(res);
        if (this._publicDrawerOpen) {
          const pubRes = await ApiClient.getSandboxPublic();
          if (pubRes?.success) {
            this._lastPublic = pubRes.public_room || {};
            this.renderPublicPreview(this._lastPublic);
          }
        }
      }
    } catch (err) {
      console.warn("[SandboxView] 刷新失败:", err);
    } finally {
      this._loading = false;
    }
  },

  async refreshStudio() {
    if (this._studioLoading) return;
    this._studioLoading = true;
    try {
      const res = await ApiClient.getSandboxStudio();
      if (res?.success) {
        this.renderStudioOverview(res);
        if (this._studioPublicDrawerOpen) {
          const pubRes = await ApiClient.getSandboxStudioPublic();
          if (pubRes?.success) {
            this._lastStudioPublic = pubRes.public_studio || {};
            this.renderStudioPublicPreview(this._lastStudioPublic);
          }
        }
      }
    } catch (err) {
      console.warn("[SandboxView] 刷新创意工坊失败:", err);
    } finally {
      this._studioLoading = false;
    }
  },

  async toggleStudioPublicDrawer() {
    this._studioPublicDrawerOpen = !this._studioPublicDrawerOpen;
    document.getElementById("sb-st-public-drawer")?.classList.toggle("open", this._studioPublicDrawerOpen);
    if (this._studioPublicDrawerOpen) {
      const res = await ApiClient.getSandboxStudioPublic();
      if (res?.success) {
        this._lastStudioPublic = res.public_studio || {};
        this.renderStudioPublicPreview(this._lastStudioPublic);
      } else {
        this.showToast(res?.message || res?.error || "获取公开作品快照失败", true);
      }
    }
  },

  async runStudioAction(payload, okMsg = "", onSuccess = null, onError = null) {
    if (typeof SFX !== "undefined") SFX.playPulse();
    const res = await ApiClient.manageSandboxStudio(payload);
    if (res?.success) {
      this.renderStudioOverview(res);
      if (onSuccess) onSuccess(res);
      this.showToast(okMsg || res.message || "操作成功", false);
      if (this._studioPublicDrawerOpen) {
        const pubRes = await ApiClient.getSandboxStudioPublic();
        if (pubRes?.success) {
          this._lastStudioPublic = pubRes.public_studio || {};
          this.renderStudioPublicPreview(this._lastStudioPublic);
        }
      }
    } else {
      if (onError) onError(res);
      this.showToast(res?.message || res?.error || "操作失败", true);
    }
  },

  renderPythonConsole(runResult) {
    const box = document.getElementById("sb-st-py-console");
    if (!box) return;
    if (!runResult) {
      box.classList.remove("show");
      return;
    }
    const lines = [
      `[backend=${runResult.backend || "?"} | rc=${runResult.returncode ?? "null"}${runResult.timed_out ? " | TIMED_OUT" : ""}]`
    ];
    if (runResult.stdout) lines.push(`--- stdout ---\n${runResult.stdout}`);
    if (runResult.stderr) lines.push(`--- stderr ---\n${runResult.stderr}`);
    if (runResult.error) lines.push(`--- error ---\n${runResult.error}`);
    if (Array.isArray(runResult.artifacts) && runResult.artifacts.length) {
      lines.push(`--- artifacts (${runResult.artifacts.length}) ---\n` + runResult.artifacts.map(a => `• ${a.title} (${a.kind}, ${a.id})`).join("\n"));
    }
    box.textContent = lines.join("\n");
    box.classList.add("show");
    box.classList.toggle("is-err", !runResult.success);
  },

  renderStudioOverview(res) {
    this._lastStudio = res || {};
    const runtime = res?.runtime || {};
    const settings = res?.settings || {};
    const stats = res?.stats || {};
    const artifacts = Array.isArray(res?.artifacts) ? res.artifacts : [];

    const setText = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };

    setText("sb-st-backend", runtime.selected_backend || "--");
    setText("sb-st-net", runtime.network_isolated ? "✓ 强断网 (bwrap)" : "⚠️ 受限子进程");
    setText("sb-st-art-count", String(artifacts.length));
    setText("sb-st-total-runs", String(stats.total_runs || 0));
    setText("sb-st-guest-runs", String(stats.guest_runs || 0));
    setText("sb-st-blocked", String(stats.blocked_count || 0));

    const rtBox = document.getElementById("sb-st-runtime-box");
    if (rtBox) {
      const rows = [
        ["当前后端", runtime.selected_backend || "--"],
        ["bwrap 可用", runtime.bwrap_available ? `是 (${runtime.bwrap_path || "bwrap"})` : "否 (Windows/未安装)"],
        ["运行平台", runtime.platform || "--"],
        ["图形库", `Pillow=${runtime.pillow_available ? "✓" : "✗"} · Matplotlib=${runtime.matplotlib_available ? "✓" : "✗"}`],
        ["中文字体", runtime.font_path ? runtime.font_path.split(/[\\/]/).pop() : "默认兜底"]
      ];
      rtBox.innerHTML = rows.map(([k, v]) => `<div class="sb-runtime-row"><span>${this._escape(k)}</span><b>${this._escape(v)}</b></div>`).join("");
    }

    const warnBox = document.getElementById("sb-st-runtime-warns");
    if (warnBox) {
      const warns = Array.isArray(runtime.warnings) ? runtime.warnings : [];
      warnBox.innerHTML = warns.length
        ? warns.map(w => `<div class="sb-runtime-warn">⚠️ ${this._escape(w)}</div>`).join("")
        : "";
    }

    const chkEn = document.getElementById("chk-st-enabled");
    if (chkEn && !this._isEditingEl("chk-st-enabled")) chkEn.checked = settings.studio_enabled !== false;
    if (!this._isEditingEl("sel-st-runtime")) {
      const el = document.getElementById("sel-st-runtime");
      if (el && settings.studio_runtime) el.value = settings.studio_runtime;
    }
    if (!this._isEditingEl("input-st-timeout")) {
      const el = document.getElementById("input-st-timeout");
      if (el && settings.studio_timeout_sec !== undefined) el.value = settings.studio_timeout_sec;
    }
    if (!this._isEditingEl("input-st-mem")) {
      const el = document.getElementById("input-st-mem");
      if (el && settings.studio_memory_mb !== undefined) el.value = settings.studio_memory_mb;
    }
    if (!this._isEditingEl("input-st-guest-limit")) {
      const el = document.getElementById("input-st-guest-limit");
      if (el && settings.studio_guest_daily_limit !== undefined) el.value = settings.studio_guest_daily_limit;
    }
    if (!this._isEditingEl("input-st-guest-cd")) {
      const el = document.getElementById("input-st-guest-cd");
      if (el && settings.studio_guest_cooldown_sec !== undefined) el.value = settings.studio_guest_cooldown_sec;
    }

    this.renderStudioArtifacts(artifacts);
  },

  renderStudioArtifacts(artifacts) {
    const grid = document.getElementById("sb-st-artifacts-grid");
    if (!grid) return;
    const filtered = this._studioFilter === "all"
      ? artifacts
      : artifacts.filter(a => a.kind === this._studioFilter);
    if (!filtered.length) {
      grid.innerHTML = `<div class="pl-empty-hint" style="grid-column:1/-1;">作品柜还是空的，试着在上方生成一张视觉卡片或 HTML 小玩具吧~</div>`;
      return;
    }
    grid.innerHTML = [...filtered].reverse().map(a => {
      const isArt = a.kind === "artwork";
      const isToy = a.kind === "web_toy";
      const url = ApiClient.getSandboxArtifactUrl(a.id, { publicOnly: false });
      const isPub = a.visibility === "public";
      const nextVis = isPub ? "master_only" : "public";
      const kindIcon = isArt ? "🎨 图片" : isToy ? "✨ 小玩具" : "📜 脚本";
      const kb = Math.max(1, Math.round((Number(a.size_bytes || 0)) / 1024));
      return `
        <div class="sb-art-card">
          <div class="sb-art-media" data-st-preview="${this._escape(a.id)}" title="点击预览">
            ${isArt && url
              ? `<img src="${this._escape(url)}" alt="${this._escape(a.title)}" loading="lazy">`
              : `<div class="sb-art-placeholder"><span class="big-ic">${isToy ? "✨" : "📜"}</span><span>${isToy ? "点击安全沙盒运行预览" : "脚本源码"}</span></div>`}
          </div>
          <div class="sb-art-body">
            <div class="sb-entry-head">
              <span class="sb-pin-title">${this._escape(a.title || a.id.slice(0, 8))}</span>
              <span class="pl-diff-chip">${kindIcon} · ${kb}KB</span>
            </div>
            ${a.caption ? `<div class="sb-pin-caption">${this._escape(a.caption)}</div>` : ""}
            <div class="sb-card-foot">
              <span>${this._escape(a.author_name || "弥酱")} · ${this._fmtTime(a.created_at)}</span>
              ${a.pinned_to_room ? `<span class="sb-pinned-tag">📌 已钉入小屋</span>` : ""}
            </div>
            <div class="sb-card-foot">
              <div class="pl-item-actions">
                ${(isArt || isToy) ? `<button type="button" class="pl-mini-btn" data-st-preview="${this._escape(a.id)}">${isToy ? "▶️ 预览" : "🔍 大图"}</button>` : ""}
                ${(isArt || isToy) ? `<button type="button" class="pl-mini-btn" data-st-pin="${this._escape(a.id)}">📌 钉进小屋</button>` : ""}
              </div>
              <div class="pl-item-actions">
                <button type="button" class="sb-vis-badge ${isPub ? "is-public" : "is-private"}" data-st-id="${this._escape(a.id)}" data-st-vis="${nextVis}">${isPub ? "🌐 公开" : "🔒 仅主人"}</button>
                <button type="button" class="pl-mini-btn is-danger" data-st-del="${this._escape(a.id)}">✕</button>
              </div>
            </div>
          </div>
        </div>
      `;
    }).join("");
  },

  openStudioPreview(artifact) {
    const stage = document.getElementById("sb-st-preview-stage");
    const titleEl = document.getElementById("sb-st-preview-title");
    const badgeEl = document.getElementById("sb-st-preview-badge");
    const bodyEl = document.getElementById("sb-st-preview-body");
    if (!stage || !bodyEl || !artifact?.id) return;
    const url = ApiClient.getSandboxArtifactUrl(artifact.id, { publicOnly: false });
    if (!url) return;
    if (titleEl) titleEl.textContent = `${artifact.title || "作品预览"} (${artifact.kind})`;
    if (artifact.kind === "web_toy") {
      if (badgeEl) badgeEl.textContent = 'CSP + iframe sandbox="allow-scripts" (无同源权限)';
      bodyEl.innerHTML = `<iframe class="sb-preview-iframe" sandbox="allow-scripts" referrerpolicy="no-referrer" src="${this._escape(url)}"></iframe>`;
    } else if (artifact.kind === "artwork") {
      if (badgeEl) badgeEl.textContent = "PNG 离线渲染作品";
      bodyEl.innerHTML = `<img class="sb-preview-img" src="${this._escape(url)}" alt="${this._escape(artifact.title || "")}">`;
    } else {
      if (badgeEl) badgeEl.textContent = "脚本记录";
      bodyEl.innerHTML = `<div class="pl-empty-hint">脚本路径：${this._escape(artifact.rel_path || "")}</div>`;
    }
    stage.classList.add("open");
    stage.scrollIntoView({ behavior: "smooth", block: "nearest" });
  },

  closeStudioPreview() {
    const stage = document.getElementById("sb-st-preview-stage");
    const bodyEl = document.getElementById("sb-st-preview-body");
    if (stage) stage.classList.remove("open");
    if (bodyEl) bodyEl.innerHTML = "";
  },

  renderStudioPublicPreview(pub) {
    const sumEl = document.getElementById("sb-st-public-summary");
    const jsonEl = document.getElementById("sb-st-public-json");
    const arts = Array.isArray(pub?.artifacts) ? pub.artifacts : [];
    if (sumEl) {
      sumEl.innerHTML = [
        `<span class="tier-pill tier-pill-acq">🌐 公开作品总数: <b>${arts.length}</b></span>`,
        `<span class="tier-pill tier-pill-friend">🎨 图片: <b>${arts.filter(a => a.kind === "artwork").length}</b></span>`,
        `<span class="tier-pill tier-pill-bff">✨ 小玩具: <b>${arts.filter(a => a.kind === "web_toy").length}</b></span>`
      ].join("");
    }
    if (jsonEl) jsonEl.textContent = JSON.stringify(pub || {}, null, 2);
  },

  async refreshShowcase() {
    if (this._showcaseLoading) return;
    this._showcaseLoading = true;
    try {
      const res = await ApiClient.getSandboxShowcase();
      if (res?.success) this.renderShowcaseOverview(res);
    } catch (err) {
      console.warn("[SandboxView] 刷新公网展馆状态失败:", err);
    } finally {
      this._showcaseLoading = false;
    }
  },

  async runShowcaseAction(payload, okMsg = "") {
    if (typeof SFX !== "undefined") SFX.playPulse();
    const res = await ApiClient.manageSandboxShowcase(payload);
    if (res?.success) {
      this.renderShowcaseOverview(res);
      const r = res.result || {};
      const msg = r.skipped ? `ℹ️ ${r.reason || "内容无变化，已跳过重复推送"}` : (okMsg || res.message || "操作成功");
      this.showToast(msg, false);
    } else {
      if (res?.state) this.renderShowcaseOverview(res);
      this.showToast(res?.message || res?.error || "展馆操作失败", true);
    }
  },

  renderShowcaseOverview(res) {
    const settings = res?.settings || {};
    const state = res?.state || {};
    const manifest = res?.manifest || {};
    const preview = res?.preview || {};

    const setText = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };

    setText("sb-sc-status", state.last_status || "idle");
    setText("sb-sc-bundle", res?.bundle_exists ? "✓ 已就绪" : "尚未打包");
    setText("sb-sc-push-count", String(state.push_count || 0));
    setText("sb-sc-inbox-count", String(state.inbox_merged_count || 0));
    setText("sb-sc-last-export", this._fmtTime(state.last_export_at));
    setText("sb-sc-last-push", this._fmtTime(state.last_push_at));
    setText("sb-sc-master-key", res?.master_room_key || "点击右侧生成/查看");

    const openLink = document.getElementById("btn-sc-open-local");
    if (openLink) {
      const agentParam = encodeURIComponent(ApiClient.currentAgent || "mi");
      openLink.href = `/showcase/?agent=${agentParam}`;
    }

    const bindInput = (id, val, isCheck = false) => {
      if (this._isEditingEl(id)) return;
      const el = document.getElementById(id);
      if (!el || val === undefined) return;
      if (isCheck) el.checked = !!val;
      else el.value = val;
    };

    bindInput("chk-sc-enabled", settings.public_showcase_enabled !== false, true);
    bindInput("chk-sc-autopush", !!settings.public_showcase_auto_push, true);
    bindInput("chk-sc-sync-inbox", settings.public_showcase_sync_inbox !== false, true);
    bindInput("input-sc-host", settings.public_showcase_remote_host ?? "YOUR_ONEBOT_SERVER_IP");
    bindInput("input-sc-user", settings.public_showcase_remote_user ?? "root");
    bindInput("input-sc-port", settings.public_showcase_ssh_port ?? 22);
    bindInput("input-sc-dir", settings.public_showcase_remote_dir ?? "/var/www/mi-room");
    bindInput("sel-sc-transport", settings.public_showcase_transport ?? "auto");
    bindInput("input-sc-interval", settings.public_showcase_interval_min ?? 15);
    bindInput("input-sc-url", settings.public_showcase_public_url ?? "");
    bindInput("input-sc-passphrase", settings.public_showcase_passphrase ?? "");
    bindInput("input-sc-key", settings.public_showcase_ssh_key ?? "");

    const mfBox = document.getElementById("sb-sc-manifest-box");
    if (mfBox) {
      const hashShort = manifest.content_hash ? manifest.content_hash.slice(0, 16) + "…" : "--";
      const pushedShort = state.last_pushed_hash ? state.last_pushed_hash.slice(0, 16) + "…" : "--";
      const rows = [
        ["内容哈希 (SHA-256)", hashShort],
        ["远端已推哈希", pushedShort],
        ["打包文件数", String(Object.keys(manifest.files || {}).length)],
        ["上次拉取互动", this._fmtTime(state.last_pull_at)],
        ["备选群暗号", res?.passphrase_set ? "已启用 (仅推哈希)" : "未开启 (仅 QQ 哈希)"],
        ["传输引擎", `${preview.transport || "--"} (rsync=${preview.rsync_available ? "✓" : "✗"} · ssh=${preview.ssh_available ? "✓" : "✗"})`],
        ["上次错误信息", state.last_error || "无"]
      ];
      mfBox.innerHTML = rows.map(([k, v]) => `<div class="sb-runtime-row"><span>${this._escape(k)}</span><b>${this._escape(v)}</b></div>`).join("");
    }

    const cntBar = document.getElementById("sb-sc-counts-bar");
    if (cntBar) {
      const c = manifest.counts || state.last_counts || {};
      cntBar.innerHTML = Object.keys(c).length
        ? [
            `<span class="tier-pill tier-pill-acq">📝 便签: <b>${c.whiteboard ?? 0}</b></span>`,
            `<span class="tier-pill tier-pill-friend">🖼️ 照片: <b>${c.pinboard ?? 0}</b></span>`,
            `<span class="tier-pill tier-pill-bff">🎨 图片: <b>${c.artworks ?? 0}</b></span>`,
            `<span class="tier-pill">✨ 玩具: <b>${c.web_toys ?? 0}</b></span>`,
            `<span class="tier-pill">📔 手账: <b>${c.notebooks ?? 0}</b></span>`,
            `<span class="tier-pill">☁️ 随笔: <b>${c.qzone ?? 0}</b></span>`,
            `<span class="tier-pill">📺 安利: <b>${c.bili ?? 0}</b></span>`
          ].join("")
        : `<span class="tier-pill">尚未生成快照统计，请先点击「打包静态快照」</span>`;
    }

    const inboxBox = document.getElementById("sb-sc-recent-inbox");
    if (inboxBox) {
      const evs = Array.isArray(state.recent_inbox_events) ? state.recent_inbox_events : [];
      inboxBox.innerHTML = evs.length
        ? [...evs].reverse().slice(0, 8).map(ev => {
            const icon = ev.type === "note" ? "📝" : "💧";
            const badge = ev.verified ? "[熟人]" : "[访客]";
            return `<div class="sb-runtime-row"><span>${icon} ${badge} ${this._escape(ev.author_name || "访客")}：${this._escape(ev.text || "")}</span><b>${this._escape(this._fmtTime(ev.created_at))}</b></div>`;
          }).join("")
        : `<div class="sb-runtime-row"><span>暂无公网访客互动记录</span><b>--</b></div>`;
    }

    const warnBox = document.getElementById("sb-sc-warns");
    if (warnBox) {
      const warns = Array.isArray(preview.warnings) ? preview.warnings : [];
      warnBox.innerHTML = warns.length
        ? warns.map(w => `<div class="sb-runtime-warn">⚠️ ${this._escape(w)}</div>`).join("")
        : "";
    }

    const cmdEl = document.getElementById("sb-sc-cmd-preview");
    if (cmdEl) {
      cmdEl.textContent = preview.command_preview || "等待配置远端主机与目录...";
    }
  },

  _isEditingEl(id) {
    const active = document.activeElement;
    return !!(active && active.id === id);
  },

  _escape(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  },

  _safeImgUrl(url) {
    const clean = String(url || "").trim();
    if (!clean) return "";
    if (/^https?:\/\//i.test(clean)) return clean;
    const m = clean.match(/^\/api\/sandbox\/artifact\/([0-9a-f]{32})$/);
    if (m) return ApiClient.getSandboxArtifactUrl(m[1], { publicOnly: false });
    return "";
  },

  _fmtTime(ts) {
    const n = Number(ts);
    if (!Number.isFinite(n) || n <= 0) return "--";
    const d = new Date(n * 1000);
    const pad = (x) => String(x).padStart(2, "0");
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  },

  _visBtnHtml(collection, item) {
    const isPub = item.visibility === "public";
    const nextVis = isPub ? "master_only" : "public";
    const cls = isPub ? "is-public" : "is-private";
    const label = isPub ? "🌐 公开" : "🔒 仅主人";
    return `<button type="button" class="sb-vis-badge ${cls}" data-sb-col="${collection}" data-sb-id="${this._escape(item.id)}" data-sb-vis="${nextVis}" title="点击切换可见范围">${label}</button>`;
  },

  renderOverview(res) {
    const state = res?.state || {};
    this._lastState = state;
    const scene = state.scene || {};
    const plant = state.plant || {};
    const settings = state.settings || {};
    const stats = state.stats || {};
    const unseen = Number(res?.unseen_count || 0);

    // 1. 顶部指标徽标
    const actMeta = this.ACTIVITY_META[scene.activity] || { icon: "🏠", label: scene.activity || "在屋里" };
    const lightMeta = this.LIGHTING_META[scene.lighting] || { icon: "💡", label: scene.lighting || "暖灯" };
    const weatherMeta = this.WEATHER_META[scene.weather] || { icon: "☀️", label: scene.weather || "晴" };

    const setText = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };

    setText("sb-badge-activity", `${actMeta.icon} ${actMeta.label}`);
    setText("sb-badge-light", `${lightMeta.icon} ${lightMeta.label}`);
    setText("sb-badge-weather", `${weatherMeta.icon} ${weatherMeta.label}`);
    setText("sb-badge-unseen", String(unseen));
    setText("sb-badge-blocked", String(stats.blocked_count || 0));
    setText("sb-badge-ambient", `${stats.ambient_today_count || 0} / ${settings.daily_ambient_limit ?? 2}`);

    const unseenPill = document.getElementById("sb-unseen-pill");
    if (unseenPill) unseenPill.classList.toggle("has-unseen", unseen > 0);

    // 2. 动态 2D 小屋舞台
    const stage = document.getElementById("sb-room-stage");
    if (stage) {
      stage.className = `sb-stage light-${scene.lighting || "warm"} weather-${scene.weather || "clear"}`;
    }
    setText("sb-stage-weather-text", `${weatherMeta.icon} ${weatherMeta.label}`);
    const stageIdx = Math.max(0, Math.min(4, Number(plant.stage || 0)));
    setText("sb-stage-sill-plant", `${this.PLANT_ICONS[stageIdx]} ${plant.stage_label || "种子"} · ${Math.round(plant.hydration ?? 0)}%水`);
    setText("sb-stage-mi-icon", actMeta.icon);
    setText("sb-stage-mi-title", `星见弥 · ${actMeta.label}`);
    setText("sb-stage-mi-text", scene.activity_text || "正在小屋里放松~");

    const bgm = scene.bgm || {};
    const bgmTitle = (bgm.title || "").trim();
    const bgmArtist = (bgm.artist || "").trim();
    const bgmDisc = document.getElementById("sb-stage-bgm-disc");
    if (bgmDisc) bgmDisc.classList.toggle("is-playing", !!bgmTitle);
    setText("sb-stage-bgm-text", bgmTitle ? `${bgmTitle}${bgmArtist ? ` · ${bgmArtist}` : ""}` : "未播放 BGM");

    const miniShelf = document.getElementById("sb-stage-mini-shelf");
    if (miniShelf) {
      const decorList = Array.isArray(state.decor) ? state.decor.slice(-6) : [];
      miniShelf.innerHTML = decorList.length
        ? decorList.map(d => `<span class="sb-mini-decor-chip" title="${this._escape(d.name)}">${this._escape(d.emoji || "🎁")} ${this._escape(d.name)}</span>`).join("")
        : `<span class="sb-mini-decor-chip">🪞 摆件架空空的</span>`;
    }

    // 高亮场景按钮
    document.querySelectorAll("#sb-scene-controls .sb-chip-btn").forEach(btn => {
      const f = btn.getAttribute("data-scene-field");
      const v = btn.getAttribute("data-scene-val");
      btn.classList.toggle("active", !!(f && scene[f] === v));
    });

    // 输入框（编辑保护，防自动刷新打断输入）
    if (!this._isEditingEl("input-sb-activity-text")) {
      const el = document.getElementById("input-sb-activity-text");
      if (el) el.value = scene.activity_text || "";
    }
    if (!this._isEditingEl("input-sb-bgm-title")) {
      const el = document.getElementById("input-sb-bgm-title");
      if (el) el.value = bgmTitle;
    }
    if (!this._isEditingEl("input-sb-bgm-artist")) {
      const el = document.getElementById("input-sb-bgm-artist");
      if (el) el.value = bgmArtist;
    }

    // 3. 盆栽与设置卡片
    setText("sb-plant-icon", this.PLANT_ICONS[stageIdx]);
    setText("sb-plant-name", `${plant.name || "窗台猫薄荷"} · Lv.${stageIdx} ${plant.stage_label || "种子"}`);
    setText(
      "sb-plant-sub",
      `累计浇水 ${plant.water_count || 0} 次 · 最近照料: ${plant.last_watered_by || "还没有人"} (${this._fmtTime(plant.last_watered_at)})`
    );
    const hydration = Math.max(0, Math.min(100, Math.round(Number(plant.hydration ?? 0))));
    const growth = Math.max(0, Math.min(100, Math.round(Number(plant.growth_exp ?? 0))));
    setText("sb-plant-hydration-val", `${hydration}%${hydration < 50 ? " (口渴啦)" : ""}`);
    setText("sb-plant-growth-val", stageIdx >= 4 ? "MAX 盛放" : `${growth} / 100`);

    const hydBar = document.getElementById("sb-plant-hydration-bar");
    if (hydBar) {
      hydBar.style.width = `${hydration}%`;
      hydBar.classList.toggle("is-thirsty", hydration < 50);
    }
    const grwBar = document.getElementById("sb-plant-growth-bar");
    if (grwBar) grwBar.style.width = `${stageIdx >= 4 ? 100 : growth}%`;

    const chkEnabled = document.getElementById("chk-sb-room-enabled");
    if (chkEnabled && !this._isEditingEl("chk-sb-room-enabled")) {
      chkEnabled.checked = settings.room_enabled !== false;
    }
    if (!this._isEditingEl("input-sb-min-affection")) {
      const el = document.getElementById("input-sb-min-affection");
      if (el) el.value = settings.min_group_affection ?? 200;
    }
    if (!this._isEditingEl("input-sb-daily-limit")) {
      const el = document.getElementById("input-sb-daily-limit");
      if (el) el.value = settings.daily_ambient_limit ?? 2;
    }

    // 4. 渲染五大集合
    this.renderWhiteboard(state.whiteboard || []);
    this.renderPinboard(state.pinboard || []);
    this.renderNotebooks(state.notebooks || []);
    this.renderDecor(state.decor || []);
    this.renderVisitors(state.visitor_log || []);
    this.renderActivities(state.activity_log || []);

    if (res?.public_preview && this._publicDrawerOpen && !this._lastPublic) {
      this._lastPublic = res.public_preview;
      this.renderPublicPreview(this._lastPublic);
    }
  },

  renderWhiteboard(notes) {
    const el = document.getElementById("sb-whiteboard-list");
    const cnt = document.getElementById("sb-count-notes");
    if (cnt) cnt.textContent = `${notes.length} 张`;
    if (!el) return;
    if (!notes.length) {
      el.innerHTML = `<div class="pl-empty-hint">白板还空着，贴一张便利贴给弥酱吧~</div>`;
      return;
    }
    el.innerHTML = [...notes].reverse().map(n => `
      <div class="sb-note-card color-${this._escape(n.color || "pink")}">
        <div class="sb-note-text">${this._escape(n.text)}</div>
        <div class="sb-card-foot">
          <span>${this._escape(n.author_name || "匿名")} · ${this._fmtTime(n.created_at)}</span>
          <div class="pl-item-actions">
            ${n.seen_by_mi === false ? `<span class="sb-unseen-dot">未读</span>` : ""}
            ${this._visBtnHtml("whiteboard", n)}
            <button type="button" class="pl-mini-btn is-danger" data-sb-del="delete_note" data-sb-id="${this._escape(n.id)}">✕</button>
          </div>
        </div>
      </div>
    `).join("");
  },

  renderPinboard(pins) {
    const el = document.getElementById("sb-pinboard-list");
    const cnt = document.getElementById("sb-count-pins");
    if (cnt) cnt.textContent = `${pins.length} 张`;
    if (!el) return;
    if (!pins.length) {
      el.innerHTML = `<div class="pl-empty-hint">照片墙还没有钉卡片，弥酱刷到高分 B 站视频也会自动收录哦~</div>`;
      return;
    }
    el.innerHTML = [...pins].reverse().map(p => {
      const imgUrl = this._safeImgUrl(p.image_url);
      const srcLabel = this.SOURCE_LABELS[p.source_type] || p.source_type || "卡片";
      const bvidBadge = p.bvid ? `<span class="pl-diff-chip">${this._escape(p.bvid)}</span>` : "";
      return `
        <div class="sb-pin-card ${p.pinned ? "is-pinned" : ""}">
          ${imgUrl ? `<img class="sb-pin-thumb" src="${this._escape(imgUrl)}" alt="${this._escape(p.title)}" loading="lazy" referrerpolicy="no-referrer">` : ""}
          <div class="sb-pin-body">
            <div class="sb-entry-head">
              <span class="sb-pin-title">${p.pinned ? "📌 " : ""}${this._escape(p.title)}</span>
              <span class="pl-diff-chip">${srcLabel}</span>
            </div>
            ${p.caption ? `<div class="sb-pin-caption">${this._escape(p.caption)}</div>` : ""}
            <div class="sb-card-foot">
              <span>${this._escape(p.author_name || "弥酱")} · ${this._fmtTime(p.created_at)} ${bvidBadge}</span>
              <div class="pl-item-actions">
                ${this._visBtnHtml("pinboard", p)}
                <button type="button" class="pl-mini-btn is-danger" data-sb-del="delete_pin" data-sb-id="${this._escape(p.id)}">✕</button>
              </div>
            </div>
          </div>
        </div>
      `;
    }).join("");
  },

  renderNotebooks(notebooks) {
    const el = document.getElementById("sb-notebooks-list");
    const cnt = document.getElementById("sb-count-notebooks");
    if (cnt) cnt.textContent = `${notebooks.length} 篇`;
    if (!el) return;
    if (!notebooks.length) {
      el.innerHTML = `<div class="pl-empty-hint">书桌手账本还是空白的，可以记录日记、B站清单或仅主人可见的悄悄话~</div>`;
      return;
    }
    el.innerHTML = [...notebooks].reverse().map(nb => `
      <div class="sb-entry-card">
        <div class="sb-entry-head">
          <span class="sb-entry-title">${this._escape(nb.title)}</span>
          <div class="pl-item-actions">
            <span class="pl-diff-chip">${this.CATEGORY_LABELS[nb.category] || this._escape(nb.category)}</span>
            ${this._visBtnHtml("notebooks", nb)}
            <button type="button" class="pl-mini-btn" data-sb-edit-nb="${this._escape(nb.id)}">编辑</button>
            <button type="button" class="pl-mini-btn is-danger" data-sb-del="delete_notebook" data-sb-id="${this._escape(nb.id)}">✕</button>
          </div>
        </div>
        <div class="sb-entry-content">${this._escape(nb.content)}</div>
        <div class="sb-card-foot">
          <span>更新于 ${this._fmtTime(nb.updated_at || nb.created_at)}</span>
        </div>
      </div>
    `).join("");
  },

  renderDecor(decor) {
    const el = document.getElementById("sb-decor-list");
    const cnt = document.getElementById("sb-count-decor");
    if (cnt) cnt.textContent = `${decor.length} 件`;
    if (!el) return;
    if (!decor.length) {
      el.innerHTML = `<div class="pl-empty-hint">房间摆件柜还空着，给弥酱放个小摆件吧~</div>`;
      return;
    }
    el.innerHTML = [...decor].reverse().map(d => `
      <div class="sb-decor-card">
        <div class="sb-decor-top">
          <span class="sb-decor-emoji">${this._escape(d.emoji || "🎁")}</span>
          <div style="min-width:0;flex:1;">
            <div class="sb-entry-title">${this._escape(d.name)}</div>
            <div class="sb-log-meta">${this.PLACEMENT_LABELS[d.placement] || this._escape(d.placement)} · 来自 ${this._escape(d.from_name || "主人")}</div>
          </div>
        </div>
        ${d.note ? `<div class="sb-pin-caption">${this._escape(d.note)}</div>` : ""}
        <div class="sb-card-foot">
          <span>${this._fmtTime(d.created_at)}</span>
          <div class="pl-item-actions">
            ${d.seen_by_mi === false ? `<span class="sb-unseen-dot">未读</span>` : ""}
            ${this._visBtnHtml("decor", d)}
            <button type="button" class="pl-mini-btn is-danger" data-sb-del="delete_decor" data-sb-id="${this._escape(d.id)}">✕</button>
          </div>
        </div>
      </div>
    `).join("");
  },

  renderVisitors(visitors) {
    const el = document.getElementById("sb-visitors-list");
    const cnt = document.getElementById("sb-count-visitors");
    if (cnt) cnt.textContent = `${visitors.length} 条`;
    if (!el) return;
    if (!visitors.length) {
      el.innerHTML = `<div class="pl-empty-hint">还没有姐妹或熟人串门记录~</div>`;
      return;
    }
    el.innerHTML = [...visitors].reverse().map(v => `
      <div class="sb-log-item">
        <div class="sb-log-main">
          <span class="sb-log-text"><b>${this._escape(v.author_name || "访客")}</b>：${this._escape(v.text || "来小屋串门了")}</span>
          <span class="sb-log-meta">${this._fmtTime(v.created_at)}</span>
        </div>
        ${this._visBtnHtml("visitor_log", v)}
      </div>
    `).join("");
  },

  renderActivities(logs) {
    const el = document.getElementById("sb-activity-list");
    const cnt = document.getElementById("sb-count-activities");
    if (cnt) cnt.textContent = `${logs.length} 条`;
    if (!el) return;
    if (!logs.length) {
      el.innerHTML = `<div class="pl-empty-hint">暂无小屋动态记录~</div>`;
      return;
    }
    el.innerHTML = [...logs].reverse().slice(0, 20).map(a => `
      <div class="sb-log-item">
        <div class="sb-log-main">
          <span class="sb-log-text"><b>${this._escape(a.author_name || "星见弥")}</b> · ${this._escape(a.text || a.action)}</span>
          <span class="sb-log-meta">${this._escape(a.action || "")} · ${this._fmtTime(a.created_at)}</span>
        </div>
        <div class="pl-item-actions">
          ${a.seen_by_mi === false ? `<span class="sb-unseen-dot">未读</span>` : ""}
          ${this._visBtnHtml("activity_log", a)}
        </div>
      </div>
    `).join("");
  },

  renderPublicPreview(pub) {
    const sumEl = document.getElementById("sb-public-summary");
    const jsonEl = document.getElementById("sb-public-json");
    const empty = !pub || Object.keys(pub).length === 0;
    if (sumEl) {
      if (empty) {
        sumEl.innerHTML = `<span class="tier-pill">小屋已关闭对外展示（返回空快照）</span>`;
      } else {
        sumEl.innerHTML = [
          `<span class="tier-pill tier-pill-acq">📝 公开便签: <b>${(pub.whiteboard || []).length}</b></span>`,
          `<span class="tier-pill tier-pill-friend">🖼️ 公开照片: <b>${(pub.pinboard || []).length}</b></span>`,
          `<span class="tier-pill tier-pill-bff">📔 公开手账: <b>${(pub.notebooks || []).length}</b></span>`,
          `<span class="tier-pill">🎁 公开摆件: <b>${(pub.decor || []).length}</b></span>`,
          `<span class="tier-pill">🚪 访客: <b>${(pub.visitor_log || []).length}</b></span>`,
          `<span class="tier-pill">📜 动态: <b>${(pub.activity_log || []).length}</b></span>`
        ].join("");
      }
    }
    if (jsonEl) {
      jsonEl.textContent = JSON.stringify(pub || {}, null, 2);
    }
  }
};
