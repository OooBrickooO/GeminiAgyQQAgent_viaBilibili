/**
 * webui/static/js/whitelist_view.js — 群聊活跃白名单与群 Bot 免压白名单管理视图
 */
const WhitelistView = {
  cachedData: null,
  lowEffortData: null,
  sisterData: null,
  searchQuery: "",

  init() {
    const searchInput = document.getElementById("whitelist-group-search");
    if (searchInput) {
      searchInput.addEventListener("input", (e) => {
        this.searchQuery = (e.target.value || "").trim().toLowerCase();
        this.renderGroups();
      });
    }

    const btnAddGroup = document.getElementById("btn-add-whitelist-group");
    const inputAddGroup = document.getElementById("input-add-whitelist-group");
    if (btnAddGroup && inputAddGroup) {
      const handleAddGroup = async () => {
        const gid = (inputAddGroup.value || "").trim();
        if (!gid) return;
        SFX.playPulse();
        const res = await ApiClient.manageGroupWhitelist("add", gid);
        if (res?.success) {
          inputAddGroup.value = "";
          this.cachedData = res;
          this.renderAll();
        } else if (res?.error) {
          alert(`添加失败: ${res.error}`);
        }
      };
      btnAddGroup.addEventListener("click", handleAddGroup);
      inputAddGroup.addEventListener("keydown", (e) => {
        if (e.key === "Enter") handleAddGroup();
      });
    }

    const btnAddBot = document.getElementById("btn-add-bot-whitelist");
    const inputBotTarget = document.getElementById("input-bot-whitelist-target");
    const inputBotName = document.getElementById("input-bot-whitelist-name");
    if (btnAddBot && inputBotTarget) {
      const handleAddBot = async () => {
        const target = (inputBotTarget.value || "").trim();
        const name = (inputBotName?.value || "").trim();
        if (!target) return;
        SFX.playPulse();
        const res = await ApiClient.manageBotWhitelist("add", target, name);
        if (res?.success) {
          inputBotTarget.value = "";
          if (inputBotName) inputBotName.value = "";
          this.cachedData = res;
          this.renderAll();
        } else if (res?.error) {
          alert(`添加群 Bot 失败: ${res.error}`);
        }
      };
      btnAddBot.addEventListener("click", handleAddBot);
      inputBotTarget.addEventListener("keydown", (e) => {
        if (e.key === "Enter") handleAddBot();
      });
    }

    const btnEnableLow = document.getElementById("btn-enable-low-effort");
    const inputLowCid = document.getElementById("input-low-effort-chatid");
    const inputLowLabel = document.getElementById("input-low-effort-label");
    if (btnEnableLow && inputLowCid) {
      const handleAddLow = async () => {
        const cid = (inputLowCid.value || "").trim();
        const lbl = (inputLowLabel?.value || "").trim();
        if (!cid) return;
        SFX.playPulse();
        const res = await ApiClient.manageLowEffort("enable", cid, lbl);
        if (res?.success) {
          inputLowCid.value = "";
          if (inputLowLabel) inputLowLabel.value = "";
          this.lowEffortData = res;
          this.renderLowEffort();
        } else if (res?.error) {
          alert(`开启局部 Low 失败: ${res.error}`);
        }
      };
      btnEnableLow.addEventListener("click", handleAddLow);
      inputLowCid.addEventListener("keydown", (e) => {
        if (e.key === "Enter") handleAddLow();
      });
    }

    const btnClearAllLow = document.getElementById("btn-clear-all-low-effort");
    if (btnClearAllLow) {
      btnClearAllLow.addEventListener("click", async () => {
        SFX.playPulse();
        const res = await ApiClient.manageLowEffort("clear_all");
        if (res?.success) {
          this.lowEffortData = res;
          this.renderLowEffort();
        }
      });
    }

    const btnTriggerSister = document.getElementById("btn-trigger-sister-chat");
    const inpSisterTopic = document.getElementById("input-sister-chat-topic");
    const fbSister = document.getElementById("sister-trigger-feedback");
    if (btnTriggerSister) {
      const doTriggerSister = async () => {
        const topic = (inpSisterTopic?.value || "").trim();
        btnTriggerSister.disabled = true;
        if (fbSister) {
          fbSister.className = "sister-feedback-msg";
          fbSister.textContent = "⏳ 正在向守护进程发送三轮姐妹私聊触发指令...";
        }
        SFX.playChime();
        const res = await ApiClient.triggerSisterChat(topic, "1");
        btnTriggerSister.disabled = false;
        if (res?.success) {
          if (inpSisterTopic) inpSisterTopic.value = "";
          this.sisterData = res;
          this.renderSisterPanel();
          if (fbSister) {
            fbSister.className = "sister-feedback-msg is-ok";
            fbSister.textContent = `✅ ${res.message || "已成功触发三轮姐妹私聊！"}`;
          }
        } else if (fbSister) {
          fbSister.className = "sister-feedback-msg is-err";
          fbSister.textContent = `⚠️ ${res?.error || "触发失败"}`;
        }
      };
      btnTriggerSister.addEventListener("click", doTriggerSister);
      if (inpSisterTopic) {
        inpSisterTopic.addEventListener("keydown", (e) => {
          if (e.key === "Enter") doTriggerSister();
        });
      }
    }
  },

  async refresh() {
    const [res, lowRes, sisRes] = await Promise.all([
      ApiClient.getWhitelist(),
      ApiClient.getLowEffort(),
      ApiClient.getSisterOverview()
    ]);
    if (res?.success) {
      this.cachedData = res;
      this.renderAll();
    }
    if (lowRes?.success) {
      this.lowEffortData = lowRes;
      this.renderLowEffort();
    }
    if (sisRes?.success) {
      this.sisterData = sisRes;
      this.renderSisterPanel();
    }
  },

  renderAll() {
    if (!this.cachedData) return;

    const countActiveEl = document.getElementById("wl-count-active");
    const countTotalEl = document.getElementById("wl-count-total");
    const countBotsEl = document.getElementById("wl-count-bots");
    const napcatBadgeEl = document.getElementById("wl-napcat-status");

    if (countActiveEl) countActiveEl.textContent = this.cachedData.whitelisted_count ?? 0;
    if (countTotalEl) countTotalEl.textContent = this.cachedData.total_groups_count ?? 0;
    if (countBotsEl) countBotsEl.textContent = (this.cachedData.bot_whitelist || []).length;
    if (napcatBadgeEl) {
      if (this.cachedData.napcat_online) {
        napcatBadgeEl.textContent = "OneBot 群列表已同步";
        napcatBadgeEl.className = "card-tag tag-online";
      } else {
        napcatBadgeEl.textContent = "本地配置模式 (OneBot 离线)";
        napcatBadgeEl.className = "card-tag";
      }
    }

    this.renderGroups();
    this.renderBots();
  },

  renderGroups() {
    const container = document.getElementById("whitelist-groups-grid");
    if (!container) return;

    const groups = (this.cachedData?.groups || []).filter(g => {
      if (!this.searchQuery) return true;
      return (
        String(g.group_id).toLowerCase().includes(this.searchQuery) ||
        String(g.group_name || "").toLowerCase().includes(this.searchQuery)
      );
    });

    if (groups.length === 0) {
      container.innerHTML = `<div class="empty-placeholder">暂无匹配的 QQ 群记录，可在上方输入群号手动添加。</div>`;
      return;
    }

    container.innerHTML = groups.map(g => {
      const isAllowed = Boolean(g.whitelisted);
      const memberStr = g.member_count > 0 ? `${g.member_count}/${g.max_member_count || '-'} 人` : "手动登记群号";
      const recentStr = g.recent_msg_count > 0 ? `近期滑窗 ${g.recent_msg_count} 条` : "暂无近期缓存";
      return `
        <div class="wl-group-card ${isAllowed ? 'wl-active' : 'wl-inactive'}">
          <div class="wl-group-main">
            <div class="wl-group-avatar">${isAllowed ? '🟢' : '⚪'}</div>
            <div class="wl-group-info">
              <div class="wl-group-title-row">
                <span class="wl-group-name" title="${this._escape(g.group_name)}">${this._escape(g.group_name)}</span>
                <span class="wl-status-pill ${isAllowed ? 'pill-on' : 'pill-off'}">
                  ${isAllowed ? '已启用冒泡与响应' : '静默旁观'}
                </span>
              </div>
              <div class="wl-group-meta">
                <span class="mono-id">群号: ${this._escape(g.group_id)}</span>
                <span>·</span>
                <span>${memberStr}</span>
                <span>·</span>
                <span>${recentStr}</span>
              </div>
            </div>
          </div>
          <div class="wl-group-actions">
            <label class="wl-switch" title="点击切换该群活跃白名单状态">
              <input type="checkbox" class="chk-group-toggle" data-gid="${this._escape(g.group_id)}" ${isAllowed ? 'checked' : ''}>
              <span class="wl-slider"></span>
            </label>
          </div>
        </div>
      `;
    }).join("");

    container.querySelectorAll(".chk-group-toggle").forEach(chk => {
      chk.addEventListener("change", async (e) => {
        const gid = e.target.getAttribute("data-gid");
        SFX.playChime();
        const res = await ApiClient.manageGroupWhitelist("toggle", gid);
        if (res?.success) {
          this.cachedData = res;
          this.renderAll();
        } else {
          alert(`切换白名单状态失败: ${res?.error || '未知错误'}`);
          this.refresh();
        }
      });
    });
  },

  renderBots() {
    const container = document.getElementById("bot-whitelist-grid");
    if (!container) return;

    const bots = this.cachedData?.bot_whitelist || [];
    if (bots.length === 0) {
      container.innerHTML = `<div class="empty-placeholder">当前尚未登记任何免压群 Bot。</div>`;
      return;
    }

    container.innerHTML = bots.map(b => `
      <div class="wl-bot-card">
        <div class="wl-bot-info">
          <span class="wl-bot-icon">🤖</span>
          <div>
            <div class="wl-bot-name">${this._escape(b.name)}</div>
            <div class="wl-bot-meta">QQ: ${this._escape(b.qq || '按昵称匹配')} · 添加于 ${this._escape(b.added_at)}</div>
          </div>
        </div>
        <button class="btn btn-sm btn-outline btn-remove-bot" data-target="${this._escape(b.qq || b.key)}">
          移出
        </button>
      </div>
    `).join("");

    container.querySelectorAll(".btn-remove-bot").forEach(btn => {
      btn.addEventListener("click", async () => {
        const target = btn.getAttribute("data-target");
        SFX.playPulse();
        const res = await ApiClient.manageBotWhitelist("remove", target);
        if (res?.success) {
          this.cachedData = res;
          this.renderAll();
        } else {
          alert(`移出失败: ${res?.error || '未知错误'}`);
        }
      });
    });
  },

  renderLowEffort() {
    const container = document.getElementById("low-effort-channels-grid");
    const countEl = document.getElementById("low-effort-enabled-count");
    if (countEl) countEl.textContent = this.lowEffortData?.enabled_count ?? 0;
    if (!container) return;

    const channels = this.lowEffortData?.channels || [];
    if (channels.length === 0) {
      container.innerHTML = `<div class="empty-placeholder">暂无可选对话通道，可在上方输入 private_QQ 或 group_群号 手动开启。</div>`;
      return;
    }

    container.innerHTML = channels.map(ch => {
      const isLow = Boolean(ch.enabled);
      const icon = ch.type === "private" ? "💌" : "💬";
      return `
        <div class="wl-group-card ${isLow ? 'wl-active' : 'wl-inactive'}">
          <div class="wl-group-main">
            <div class="wl-group-avatar">${isLow ? '⚡' : icon}</div>
            <div class="wl-group-info">
              <div class="wl-group-title-row">
                <span class="wl-group-name" title="${this._escape(ch.label)}">${this._escape(ch.label)}</span>
                <span class="wl-status-pill ${isLow ? 'pill-on' : 'pill-off'}">
                  ${isLow ? '局部强制 Low' : '默认 Medium/High'}
                </span>
              </div>
              <div class="wl-group-meta">
                <span class="mono-id">通道: ${this._escape(ch.chat_id)}</span>
                ${isLow && ch.updated_at && ch.updated_at !== '-' ? `<span>·</span><span>开启于 ${this._escape(ch.updated_at)}</span>` : ''}
              </div>
            </div>
          </div>
          <div class="wl-group-actions">
            <label class="wl-switch" title="仅切换当前对话通道的局部 Low 档">
              <input type="checkbox" class="chk-low-effort-toggle" data-cid="${this._escape(ch.chat_id)}" data-label="${this._escape(ch.label)}" ${isLow ? 'checked' : ''}>
              <span class="wl-slider"></span>
            </label>
          </div>
        </div>
      `;
    }).join("");

    container.querySelectorAll(".chk-low-effort-toggle").forEach(chk => {
      chk.addEventListener("change", async (e) => {
        const cid = e.target.getAttribute("data-cid");
        const lbl = e.target.getAttribute("data-label") || "";
        SFX.playChime();
        const res = await ApiClient.manageLowEffort("toggle", cid, lbl);
        if (res?.success) {
          this.lowEffortData = res;
          this.renderLowEffort();
        } else {
          alert(`切换局部 Low 开关失败: ${res?.error || '未知错误'}`);
          this.refresh();
        }
      });
    });
  },

  renderSisterPanel() {
    const d = this.sisterData;
    if (!d) return;

    const cntEl = document.getElementById("sister-today-count");
    const cdEl = document.getElementById("sister-cooldown-pill");
    const rndEl = document.getElementById("sister-max-rounds");
    const bEl = document.getElementById("sister-tune-breathe");
    const pEl = document.getElementById("sister-tune-pressure");
    const dbEl = document.getElementById("sister-tune-debounce");
    const dyEl = document.getElementById("sister-tune-diary");
    const kwBar = document.getElementById("sister-keywords-bar");
    const listBox = document.getElementById("sister-recent-sessions-list");

    if (cntEl) cntEl.textContent = `${d.today_sessions ?? 0} / ${d.daily_limit ?? 6}`;
    if (rndEl) rndEl.textContent = `${d.max_rounds ?? 3} 轮`;

    if (cdEl) {
      if (d.active_session) {
        const curT = d.active_session.turns_sent ?? 1;
        const maxR = d.active_session.max_rounds ?? 3;
        cdEl.textContent = `🔥 对话进行中 (${curT}/${maxR} 轮)`;
      } else if (d.quiet_hours) {
        cdEl.textContent = "🌙 夜间静默 (23:30~07:30)";
      } else if ((d.cooldown_remaining_sec || 0) > 0) {
        const mins = Math.ceil(d.cooldown_remaining_sec / 60);
        cdEl.textContent = `⏱️ 冷却中 (剩 ${mins} 分钟)`;
      } else {
        cdEl.textContent = "✅ 冷却就绪 (随时可触发)";
      }
    }

    const rt = d.role_tuning || {};
    const mult = Number(rt.group_breathe_mult ?? 1.0);
    if (bEl) bEl.textContent = mult >= 1.9 ? `${mult.toFixed(1)}x (约姐姐一半频率)` : `${mult.toFixed(1)}x (标准频率)`;
    if (pEl) pEl.textContent = `${Number(rt.pressure_threshold_mult ?? 1.0).toFixed(2)}x`;
    if (dbEl) dbEl.textContent = `${Number(rt.group_debounce_wait ?? 3.0).toFixed(1)}s`;
    if (dyEl) {
      const rp = Math.round(Number(rt.qzone_remind_prob ?? 1.0) * 100);
      dyEl.textContent = `${rt.qzone_diary_window || "--"} · 催赞 ${rp}%`;
    }

    if (kwBar) {
      const kws = Array.isArray(rt.interest_keywords) ? rt.interest_keywords : [];
      const sisLabel = d.sister ? `对方：${d.sister.relation_label} ${d.sister.name} (${d.sister.qq})` : "未配置姐妹";
      kwBar.innerHTML = `<span style="color:#f9a8d4;font-weight:600;">${this._escape(sisLabel)}</span><span>· 专属兴趣词：</span>`
        + kws.map(k => `<span class="sister-kw-pill">${this._escape(k)}</span>`).join("");
    }

    if (listBox) {
      const sessions = d.recent_sessions || [];
      if (sessions.length === 0) {
        listBox.innerHTML = `<div class="empty-placeholder">今天还没有姐妹私聊记录，达到情绪波动 / 同群复盘 / 茶话会条件或点击上方按钮即可触发。</div>`;
      } else {
        const kindMap = {
          mood: "💭 情绪波动",
          group_recap: "🍉 同群复盘",
          fallback: "🍵 茶话会",
          manual: "🧪 手动测试",
          inbound: "📩 收到私聊"
        };
        listBox.innerHTML = sessions.map(s => {
          const kLabel = kindMap[s.trigger_kind] || s.trigger_kind || "私聊";
          const roleTag = s.role === "initiator" ? "主动发起" : "接话回应";
          return `
            <div class="wl-bot-card">
              <div class="wl-bot-info">
                <span class="wl-bot-icon">${s.role === "initiator" ? "🌸" : "💌"}</span>
                <div>
                  <div class="wl-bot-name">[${this._escape(s.time_str)}] ${this._escape(kLabel)} · ${roleTag} (${s.turns_sent || 1}/${d.max_rounds || 3} 轮)</div>
                  <div class="wl-bot-meta">对象: ${this._escape(s.sister_name || s.sister_qq)} · ${this._escape(s.trigger_reason || "")}</div>
                </div>
              </div>
            </div>
          `;
        }).join("");
      }
    }
  },

  _escape(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
};
