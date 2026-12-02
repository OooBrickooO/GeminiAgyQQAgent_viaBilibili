/**
 * webui/static/js/plasticity_view.js — 性格养成与可塑性控制台 (V5.7)
 *
 * 暗夜毛玻璃霓虹风格：
 * - 出厂基准 vs 当前养成 ECharts 双多边形雷达图
 * - 6 维宽幅性格滑块 + 单轴锁定 + 实时 Prompt 预览
 * - Living Persona 养成画像 CRUD + 高光原话范例库管理
 * - 影响力贡献榜（含 <500 路人/熟人拦截盾牌）+ 提案审批 + 演化快照一键回滚
 */
const PlasticityView = {
  cachedData: null,
  radarChart: null,
  activeSection: "personality_traits",
  _toastTimer: null,
  _boundResize: false,

  AXIS_ORDER: ["warmth", "sharpness", "playfulness", "rationality", "expressiveness", "dependence"],

  TIER_LABELS: {
    master: "👑 主人 (2.5x)",
    sister: "🌸 姐妹 (1.5x)",
    bff: "💖 挚友 (1.5x)",
    friend: "🤝 朋友 (1.0x)"
  },

  TRIGGER_LABELS: {
    auto: "自动阈值演化",
    daily: "03:00 夜间结算",
    manual: "手动结算",
    approval: "审批通过",
    reset_traits: "性格轴归零前快照",
    reset_all: "全部重置前快照",
    rollback: "回滚前安全快照"
  },

  escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  },

  formatTime(ts) {
    if (!ts) return "--";
    const d = new Date(Number(ts) * 1000);
    if (Number.isNaN(d.getTime())) return "--";
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  },

  bandCueFor(meta, value) {
    const bands = meta?.bands || [];
    if (!bands.length) return "";
    const v = Number(value ?? 50);
    if (v <= 20) return bands[0] || "";
    if (v <= 38) return bands[1] || "";
    if (v <= 61) return bands[2] || "";
    if (v <= 79) return bands[3] || "";
    return bands[4] || bands[bands.length - 1] || "";
  },

  showToast(message, ok = true) {
    const el = document.getElementById("pl-toast");
    if (!el) return;
    el.textContent = message || (ok ? "操作已完成" : "操作失败");
    el.className = `pl-toast show ${ok ? "is-ok" : "is-err"}`;
    if (this._toastTimer) clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => {
      el.classList.remove("show");
    }, 3600);
  },

  async runAction(payload, successFallback = "已保存") {
    const res = await ApiClient.managePlasticity(payload);
    if (res && res.state && Object.keys(res.state).length > 0) {
      this.cachedData = res;
      this.renderAll();
    }
    if (res?.success) {
      if (typeof SFX !== "undefined") SFX.playChime();
      this.showToast(res.message || successFallback, true);
    } else {
      this.showToast(res?.message || res?.error || "操作失败", false);
    }
    return res;
  },

  init() {
    const chkEnabled = document.getElementById("chk-pl-enabled");
    if (chkEnabled) {
      chkEnabled.addEventListener("change", async (e) => {
        if (typeof SFX !== "undefined") SFX.playPulse();
        await this.runAction({ action: "settings", enabled: e.target.checked }, e.target.checked ? "性格养成已开启" : "性格养成已暂停");
      });
    }

    const selMode = document.getElementById("sel-pl-mode");
    if (selMode) {
      selMode.addEventListener("change", async (e) => {
        if (typeof SFX !== "undefined") SFX.playPulse();
        const mode = e.target.value;
        await this.runAction({ action: "settings", evolution_mode: mode }, mode === "auto" ? "已切换为全自动生长模式" : "已切换为提案审批模式");
      });
    }

    const btnSettle = document.getElementById("btn-pl-settle-now");
    if (btnSettle) {
      btnSettle.addEventListener("click", async () => {
        await this.runAction({ action: "settle_now" }, "演化结算完成");
      });
    }

    const btnResetTraits = document.getElementById("btn-pl-reset-traits");
    if (btnResetTraits) {
      btnResetTraits.addEventListener("click", async () => {
        if (!confirm("将 6 维性格滑块恢复为出厂基准值？（系统会自动保留一份快照用于随时回滚）")) return;
        await this.runAction({ action: "reset_traits" }, "性格轴已回归出厂基准（已自动快照）");
      });
    }

    const btnResetAll = document.getElementById("btn-pl-reset-all");
    if (btnResetAll) {
      btnResetAll.addEventListener("click", async () => {
        if (!confirm("确认重置全部性格、画像与范例池？重置前系统会自动保留一份完整快照可供一键回滚。")) return;
        await this.runAction({ action: "reset_all" }, "已重置至初始态（已自动保留安全快照）");
      });
    }

    const btnSaveSettings = document.getElementById("btn-pl-save-settings");
    if (btnSaveSettings) {
      btnSaveSettings.addEventListener("click", async () => {
        const rate = parseFloat(document.getElementById("inp-pl-rate")?.value);
        const step = parseFloat(document.getElementById("inp-pl-max-step")?.value);
        const thresh = parseInt(document.getElementById("inp-pl-threshold")?.value, 10);
        const win = parseInt(document.getElementById("inp-pl-window")?.value, 10);
        const payload = { action: "settings" };
        if (!Number.isNaN(rate)) payload.plasticity_rate = rate;
        if (!Number.isNaN(step)) payload.max_axis_step_per_cycle = step;
        if (!Number.isNaN(thresh)) payload.auto_settle_threshold = thresh;
        if (!Number.isNaN(win)) payload.private_history_window = win;
        await this.runAction(payload, "养成动力学参数已更新");
      });
    }

    const btnApprove = document.getElementById("btn-pl-approve-proposal");
    if (btnApprove) {
      btnApprove.addEventListener("click", async () => {
        await this.runAction({ action: "approve_proposal" }, "提案已批准并生效");
      });
    }

    const btnReject = document.getElementById("btn-pl-reject-proposal");
    if (btnReject) {
      btnReject.addEventListener("click", async () => {
        await this.runAction({ action: "reject_proposal" }, "提案已驳回并清空对应印象");
      });
    }

    document.querySelectorAll(".pl-sec-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (typeof SFX !== "undefined") SFX.playPulse();
        document.querySelectorAll(".pl-sec-tab").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        this.activeSection = btn.getAttribute("data-section") || "personality_traits";
        const keyInput = document.getElementById("inp-pl-narrative-key");
        if (keyInput) {
          keyInput.style.display = this.activeSection === "relational_stances" ? "" : "none";
        }
        this.renderNarrative();
      });
    });

    const btnAddNarrative = document.getElementById("btn-pl-add-narrative");
    const inpNarrativeText = document.getElementById("inp-pl-narrative-text");
    const inpNarrativeKey = document.getElementById("inp-pl-narrative-key");
    if (btnAddNarrative && inpNarrativeText) {
      const doAdd = async () => {
        const text = (inpNarrativeText.value || "").trim();
        if (!text) return;
        const payload = { action: "add_narrative", section: this.activeSection, text };
        if (this.activeSection === "relational_stances") {
          const key = (inpNarrativeKey?.value || "").trim();
          if (!key) {
            this.showToast("相处默契请先填对象键（如 master / sister / user:QQ / group:群号）", false);
            return;
          }
          payload.key = key;
        }
        const res = await this.runAction(payload, "已写入养成画像");
        if (res?.success) {
          inpNarrativeText.value = "";
          if (inpNarrativeKey) inpNarrativeKey.value = "";
        }
      };
      btnAddNarrative.addEventListener("click", doAdd);
      inpNarrativeText.addEventListener("keydown", (e) => {
        if (e.key === "Enter") doAdd();
      });
    }

    const btnToggleExForm = document.getElementById("btn-pl-toggle-ex-form");
    const exForm = document.getElementById("pl-add-ex-form");
    const selExScene = document.getElementById("sel-pl-ex-scene");
    const inpExTarget = document.getElementById("inp-pl-ex-target");
    if (btnToggleExForm && exForm) {
      btnToggleExForm.addEventListener("click", () => {
        if (typeof SFX !== "undefined") SFX.playPulse();
        exForm.classList.toggle("open");
      });
    }
    if (selExScene && inpExTarget) {
      selExScene.addEventListener("change", () => {
        const isGen = selExScene.value === "general";
        inpExTarget.disabled = isGen;
        if (isGen) inpExTarget.value = "";
        inpExTarget.placeholder = isGen ? "通用范例无需填对象ID" : (selExScene.value === "private" ? "对方 QQ 号" : "目标群号");
      });
    }

    const btnSubmitEx = document.getElementById("btn-pl-submit-ex");
    if (btnSubmitEx) {
      btnSubmitEx.addEventListener("click", async () => {
        const scene = document.getElementById("sel-pl-ex-scene")?.value || "general";
        const target_id = (document.getElementById("inp-pl-ex-target")?.value || "").trim();
        const speaker_name = (document.getElementById("inp-pl-ex-speaker")?.value || "").trim() || "主人";
        const vibe_tag = (document.getElementById("inp-pl-ex-vibe")?.value || "").trim() || "神回复";
        const user_text = (document.getElementById("inp-pl-ex-user")?.value || "").trim();
        const bot_text = (document.getElementById("inp-pl-ex-bot")?.value || "").trim();
        const pinned = Boolean(document.getElementById("chk-pl-ex-pin")?.checked);
        if (!user_text || !bot_text) {
          this.showToast("请填写对方原话与她的回复原话", false);
          return;
        }
        const res = await this.runAction({
          action: "add_exemplar",
          scene,
          target_id: scene === "general" ? "" : target_id,
          speaker_name,
          tier: "master",
          user_text,
          bot_text,
          vibe_tag,
          pinned
        }, "已收录高光语感范例");
        if (res?.success) {
          ["inp-pl-ex-user", "inp-pl-ex-bot", "inp-pl-ex-vibe"].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.value = "";
          });
          if (exForm) exForm.classList.remove("open");
        }
      });
    }

    if (!this._boundResize) {
      this._boundResize = true;
      window.addEventListener("resize", () => {
        this.radarChart?.resize();
      });
    }
  },

  async refresh() {
    const res = await ApiClient.getPlasticity();
    if (res?.success) {
      this.cachedData = res;
      this.renderAll();
    } else if (res?.message) {
      this.showToast(res.message, false);
    }
  },

  renderAll() {
    const d = this.cachedData;
    if (!d || !d.state) return;
    const st = d.state;
    const settings = st.settings || {};
    const stats = st.influence_stats || {};

    const modeBadge = document.getElementById("pl-mode-badge");
    const pendingBadge = document.getElementById("pl-pending-badge");
    const evoBadge = document.getElementById("pl-evo-count-badge");
    const blockedBadge = document.getElementById("pl-blocked-badge");
    if (modeBadge) modeBadge.textContent = settings.evolution_mode === "approval" ? "提案审批" : "全自动生长";
    if (pendingBadge) pendingBadge.textContent = `${(st.pending_impressions || []).length} / ${settings.auto_settle_threshold ?? 4}`;
    if (evoBadge) evoBadge.textContent = `${(st.evolution_log || []).length} 次`;
    if (blockedBadge) blockedBadge.textContent = `${stats.blocked_count ?? 0} 次`;

    const chkEnabled = document.getElementById("chk-pl-enabled");
    const selMode = document.getElementById("sel-pl-mode");
    if (chkEnabled) chkEnabled.checked = settings.enabled !== false;
    if (selMode) selMode.value = settings.evolution_mode || "auto";

    const setInput = (id, val) => {
      const el = document.getElementById(id);
      if (el && document.activeElement !== el && val !== undefined && val !== null) el.value = val;
    };
    setInput("inp-pl-rate", settings.plasticity_rate ?? 1.0);
    setInput("inp-pl-max-step", settings.max_axis_step_per_cycle ?? 8.0);
    setInput("inp-pl-threshold", settings.auto_settle_threshold ?? 4);
    setInput("inp-pl-window", settings.private_history_window ?? 22);

    const previewEl = document.getElementById("pl-prompt-preview");
    if (previewEl) {
      previewEl.textContent = d.prompt_preview || "（性格养成已暂停，当前对话不注入额外养成上下文）";
    }

    this.renderProposalBanner();
    this.renderRadar();
    this.renderSliders();
    this.renderNarrative();
    this.renderExemplars();
    this.renderContributors();
    this.renderTimeline();
  },

  renderProposalBanner() {
    const banner = document.getElementById("pl-proposal-banner");
    const detail = document.getElementById("pl-proposal-detail");
    const proposal = this.cachedData?.state?.pending_proposal;
    if (!banner || !detail) return;
    if (!proposal) {
      banner.classList.remove("show");
      return;
    }
    const meta = this.cachedData?.traits_meta || {};
    const tDiff = proposal.diff?.traits || {};
    const chips = Object.entries(tDiff).map(([axis, ch]) => {
      const lbl = meta[axis]?.label || axis;
      const sign = ch.delta >= 0 ? "+" : "";
      return `<span class="pl-diff-chip">${this.escapeHtml(lbl)} ${Number(ch.before).toFixed(1)} → ${Number(ch.after).toFixed(1)} (${sign}${Number(ch.delta).toFixed(1)})</span>`;
    });
    const nDiff = Object.keys(proposal.diff?.narrative || {});
    if (nDiff.length) {
      chips.push(`<span class="pl-diff-chip">画像更新: ${this.escapeHtml(nDiff.join(", "))}</span>`);
    }
    detail.innerHTML = chips.length ? `<div class="pl-diff-chips">${chips.join("")}</div>` : `<span class="wl-panel-desc">本次提案无实质变动。</span>`;
    banner.classList.add("show");
  },

  renderRadar() {
    const dom = document.getElementById("pl-radar-chart");
    if (!dom || typeof echarts === "undefined") return;
    if (!this.radarChart) {
      this.radarChart = echarts.init(dom);
    }
    const traits = this.cachedData?.state?.traits || {};
    const meta = this.cachedData?.traits_meta || {};
    const indicators = this.AXIS_ORDER.map((key) => ({
      name: meta[key]?.label || key,
      max: 100
    }));
    const baselineVals = this.AXIS_ORDER.map((key) => Number(traits[key]?.baseline ?? meta[key]?.baseline ?? 50));
    const currentVals = this.AXIS_ORDER.map((key) => Number(traits[key]?.value ?? 50));

    this.radarChart.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "item", backgroundColor: "rgba(11,15,25,0.92)", borderColor: "rgba(236,72,153,0.4)", textStyle: { color: "#f3f4f6" } },
      legend: {
        bottom: 0,
        textStyle: { color: "#cbd5e1", fontSize: 12 },
        data: ["出厂基准线", "当前养成形态"]
      },
      radar: {
        radius: "66%",
        center: ["50%", "46%"],
        indicator: indicators,
        splitNumber: 4,
        axisName: { color: "#e2e8f0", fontSize: 12, fontWeight: 600 },
        splitLine: { lineStyle: { color: "rgba(255,255,255,0.1)" } },
        splitArea: { areaStyle: { color: ["rgba(139,92,246,0.04)", "rgba(6,182,212,0.03)"] } },
        axisLine: { lineStyle: { color: "rgba(255,255,255,0.12)" } }
      },
      series: [{
        type: "radar",
        data: [
          {
            value: baselineVals,
            name: "出厂基准线",
            symbol: "circle",
            symbolSize: 5,
            lineStyle: { color: "#06b6d4", width: 2, type: "dashed" },
            itemStyle: { color: "#22d3ee" },
            areaStyle: { color: "rgba(6, 182, 212, 0.12)" }
          },
          {
            value: currentVals,
            name: "当前养成形态",
            symbol: "circle",
            symbolSize: 7,
            lineStyle: { color: "#ec4899", width: 2.5 },
            itemStyle: { color: "#f472b6" },
            areaStyle: { color: "rgba(236, 72, 153, 0.28)" }
          }
        ]
      }]
    });
    setTimeout(() => this.radarChart?.resize(), 50);
  },

  renderSliders() {
    const container = document.getElementById("pl-sliders-list");
    if (!container) return;
    if (document.activeElement && container.contains(document.activeElement) && document.activeElement.matches("input[data-range-axis]")) {
      return;
    }
    const traits = this.cachedData?.state?.traits || {};
    const meta = this.cachedData?.traits_meta || {};

    container.innerHTML = this.AXIS_ORDER.map((axis) => {
      const t = traits[axis] || {};
      const m = meta[axis] || {};
      const val = Number(t.value ?? m.baseline ?? 50);
      const base = Number(t.baseline ?? m.baseline ?? 50);
      const delta = val - base;
      const locked = Boolean(t.locked);
      const deltaClass = delta > 0.05 ? "pos" : (delta < -0.05 ? "neg" : "");
      const deltaStr = Math.abs(delta) < 0.05 ? "基准 0.0" : `${delta > 0 ? "+" : ""}${delta.toFixed(1)}`;
      const cue = this.bandCueFor(m, val);

      return `
        <div class="pl-axis-row ${locked ? "is-locked" : ""}" data-axis="${axis}">
          <div class="pl-axis-head">
            <div class="pl-axis-name">
              <span>${this.escapeHtml(m.label || axis)}</span>
              <span class="pl-delta-pill ${deltaClass}">${deltaStr}</span>
            </div>
            <div class="pl-axis-score-group">
              <span class="pl-axis-val" id="pl-val-${axis}">${val.toFixed(1)}</span>
              <button type="button" class="pl-lock-btn ${locked ? "locked" : ""}" data-lock-axis="${axis}" data-locked="${locked ? "1" : "0"}">
                ${locked ? "🔒 已锁定" : "🔓 自由生长"}
              </button>
            </div>
          </div>
          <div class="pl-slider-wrap">
            <span class="pl-pole">${this.escapeHtml(m.low_label || "")}</span>
            <input type="range" class="pl-range" min="0" max="100" step="0.5" value="${val.toFixed(1)}" data-range-axis="${axis}" ${locked ? "disabled" : ""}>
            <span class="pl-pole">${this.escapeHtml(m.high_label || "")}</span>
          </div>
          <div class="pl-axis-cue" id="pl-cue-${axis}">${this.escapeHtml(cue)}</div>
        </div>
      `;
    }).join("");

    container.querySelectorAll("input[data-range-axis]").forEach((slider) => {
      const axis = slider.getAttribute("data-range-axis");
      const m = meta[axis] || {};
      slider.addEventListener("input", () => {
        const v = parseFloat(slider.value);
        const valEl = document.getElementById(`pl-val-${axis}`);
        const cueEl = document.getElementById(`pl-cue-${axis}`);
        if (valEl) valEl.textContent = v.toFixed(1);
        if (cueEl) cueEl.textContent = this.bandCueFor(m, v);
      });
      slider.addEventListener("change", async () => {
        const v = parseFloat(slider.value);
        await this.runAction({ action: "set_trait", axis, value: v }, `${m.label || axis} 已调至 ${v.toFixed(1)}`);
      });
    });

    container.querySelectorAll("button[data-lock-axis]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const axis = btn.getAttribute("data-lock-axis");
        const nextLocked = btn.getAttribute("data-locked") !== "1";
        await this.runAction({ action: "toggle_lock", axis, locked: nextLocked }, nextLocked ? "该性格轴已锁定" : "该性格轴已解除锁定");
      });
    });
  },

  renderNarrative() {
    const list = document.getElementById("pl-narrative-list");
    if (!list) return;
    const narrative = this.cachedData?.state?.narrative || {};
    const sec = this.activeSection;

    if (sec === "relational_stances") {
      const entries = Object.entries(narrative.relational_stances || {});
      if (!entries.length) {
        list.innerHTML = `<div class="pl-empty-hint">暂无分对象相处默契，相处后会自动记录或由你在上方手动添加。</div>`;
        return;
      }
      list.innerHTML = entries.map(([key, text]) => `
        <div class="pl-narrative-item">
          <div><span class="pl-narrative-key">${this.escapeHtml(key)}</span><span>${this.escapeHtml(text)}</span></div>
          <div class="pl-item-actions">
            <button type="button" class="pl-mini-btn" data-edit-rel="${this.escapeHtml(key)}">编辑</button>
            <button type="button" class="pl-mini-btn is-danger" data-del-rel="${this.escapeHtml(key)}">删除</button>
          </div>
        </div>
      `).join("");

      list.querySelectorAll("[data-edit-rel]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const key = btn.getAttribute("data-edit-rel");
          const cur = narrative.relational_stances?.[key] || "";
          const next = prompt(`修改「${key}」相处默契：`, cur);
          if (next === null || !next.trim()) return;
          await this.runAction({ action: "update_narrative", section: "relational_stances", index_or_key: key, text: next.trim() }, "相处默契已更新");
        });
      });
      list.querySelectorAll("[data-del-rel]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const key = btn.getAttribute("data-del-rel");
          await this.runAction({ action: "delete_narrative", section: "relational_stances", index_or_key: key }, "已移除该条相处默契");
        });
      });
      return;
    }

    const items = narrative[sec] || [];
    if (!items.length) {
      list.innerHTML = `<div class="pl-empty-hint">当前栏目暂无养成记录，等待对话自动沉淀或手动添加。</div>`;
      return;
    }
    list.innerHTML = items.map((text, idx) => `
      <div class="pl-narrative-item">
        <div>${this.escapeHtml(text)}</div>
        <div class="pl-item-actions">
          <button type="button" class="pl-mini-btn" data-edit-idx="${idx}">编辑</button>
          <button type="button" class="pl-mini-btn is-danger" data-del-idx="${idx}">删除</button>
        </div>
      </div>
    `).join("");

    list.querySelectorAll("[data-edit-idx]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = parseInt(btn.getAttribute("data-edit-idx"), 10);
        const cur = items[idx] || "";
        const next = prompt("编辑该条养成画像：", cur);
        if (next === null || !next.trim()) return;
        await this.runAction({ action: "update_narrative", section: sec, index_or_key: idx, text: next.trim() }, "画像条目已更新");
      });
    });
    list.querySelectorAll("[data-del-idx]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = parseInt(btn.getAttribute("data-del-idx"), 10);
        await this.runAction({ action: "delete_narrative", section: sec, index_or_key: idx }, "已删除该条画像");
      });
    });
  },

  renderExemplars() {
    const list = document.getElementById("pl-exemplars-list");
    const countEl = document.getElementById("pl-exemplars-count");
    if (!list) return;
    const exemplars = [...(this.cachedData?.state?.exemplars || [])].sort((a, b) => {
      if (Boolean(a.pinned) !== Boolean(b.pinned)) return a.pinned ? -1 : 1;
      return Number(b.created_at || 0) - Number(a.created_at || 0);
    });
    if (countEl) countEl.textContent = `${exemplars.length} / 24`;
    if (!exemplars.length) {
      list.innerHTML = `<div class="pl-empty-hint">暂无高光原话范例。与朋友及以上高共鸣对话时会自动收录，也可点上方手动录入神回复。</div>`;
      return;
    }

    list.innerHTML = exemplars.map((ex) => {
      const sceneTag = ex.scene === "general" ? "通用语感" : `${ex.scene}:${ex.target_id}`;
      return `
        <div class="pl-ex-card ${ex.pinned ? "is-pinned" : ""}">
          <div class="pl-ex-meta">
            <span>〔${this.escapeHtml(ex.vibe_tag || "对话")}〕 ${this.escapeHtml(sceneTag)} · ${this.formatTime(ex.created_at)}</span>
            <div class="pl-item-actions">
              <button type="button" class="pl-mini-btn ${ex.pinned ? "is-pinned" : ""}" data-pin-ex="${this.escapeHtml(ex.id)}" data-pinned="${ex.pinned ? "1" : "0"}">
                ${ex.pinned ? "📌 已置顶" : "📌 置顶"}
              </button>
              <button type="button" class="pl-mini-btn is-danger" data-del-ex="${this.escapeHtml(ex.id)}">删除</button>
            </div>
          </div>
          <div class="pl-ex-line">${this.escapeHtml(ex.speaker_name || "对方")}：${this.escapeHtml(ex.user_text)}</div>
          <div class="pl-ex-line is-bot">我：${this.escapeHtml(ex.bot_text)}</div>
        </div>
      `;
    }).join("");

    list.querySelectorAll("[data-pin-ex]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const ex_id = btn.getAttribute("data-pin-ex");
        const nextPinned = btn.getAttribute("data-pinned") !== "1";
        await this.runAction({ action: "pin_exemplar", ex_id, pinned: nextPinned }, nextPinned ? "已置顶为常驻语感锚点" : "已取消置顶");
      });
    });
    list.querySelectorAll("[data-del-ex]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const ex_id = btn.getAttribute("data-del-ex");
        await this.runAction({ action: "delete_exemplar", ex_id }, "已删除该条语感范例");
      });
    });
  },

  renderContributors() {
    const list = document.getElementById("pl-contrib-list");
    if (!list) return;
    const stats = this.cachedData?.state?.influence_stats || {};
    const entries = Object.entries(stats.contributors || {})
      .sort((a, b) => Number(b[1]?.weight_sum || 0) - Number(a[1]?.weight_sum || 0));

    if (!entries.length) {
      list.innerHTML = `<div class="pl-empty-hint">尚无性格影响力贡献记录（仅朋友 ≥500 / 挚友 / 姐妹 / 主人计入；已拦截 ${stats.blocked_count ?? 0} 次未达门槛互动）。</div>`;
      return;
    }

    const totalWeight = entries.reduce((acc, [, info]) => acc + Number(info?.weight_sum || 0), 0) || 1;
    list.innerHTML = entries.slice(0, 8).map(([uid, info]) => {
      const w = Number(info?.weight_sum || 0);
      const pct = Math.max(2, Math.round((w / totalWeight) * 100));
      const tierTxt = this.TIER_LABELS[info?.tier] || info?.tier || "朋友";
      return `
        <div class="pl-contrib-row">
          <div class="pl-contrib-top">
            <span><b>${this.escapeHtml(info?.name || uid)}</b> <span style="color:var(--text-muted);font-size:0.74rem;">(${this.escapeHtml(uid)} · ${this.escapeHtml(tierTxt)})</span></span>
            <span style="font-family:var(--font-mono);color:#f9a8d4;">${pct}% · ${info?.count ?? 0}次</span>
          </div>
          <div class="pl-contrib-track"><div class="pl-contrib-fill" style="width:${pct}%;"></div></div>
        </div>
      `;
    }).join("");
  },

  renderTimeline() {
    const list = document.getElementById("pl-timeline-list");
    if (!list) return;
    const st = this.cachedData?.state || {};
    const meta = this.cachedData?.traits_meta || {};
    const logs = [...(st.evolution_log || [])].reverse();
    const snapMap = new Map((st.snapshots || []).map((s) => [s.id, s]));

    if (!logs.length && !(st.snapshots || []).length) {
      list.innerHTML = `<div class="pl-empty-hint">暂无演化历史与快照。每次自动演化、审批生效或重置前均会自动留存可回滚快照。</div>`;
      return;
    }

    const cards = logs.slice(0, 12).map((entry) => {
      const tDiff = entry.diff?.traits || {};
      const chips = Object.entries(tDiff).map(([axis, ch]) => {
        const lbl = meta[axis]?.label || axis;
        const sign = ch.delta >= 0 ? "+" : "";
        return `<span class="pl-diff-chip">${this.escapeHtml(lbl)} ${sign}${Number(ch.delta).toFixed(1)} → ${Number(ch.after).toFixed(1)}</span>`;
      });
      const nKeys = Object.keys(entry.diff?.narrative || {});
      if (nKeys.length) {
        chips.push(`<span class="pl-diff-chip">画像变动(${nKeys.length})</span>`);
      }
      const canRollback = entry.snapshot_id && snapMap.has(entry.snapshot_id);
      const trigLabel = this.TRIGGER_LABELS[entry.trigger] || entry.trigger || "演化";
      return `
        <div class="pl-timeline-card">
          <div class="pl-ex-meta">
            <span><b>${this.escapeHtml(trigLabel)}</b> · 汇总 ${entry.impression_count ?? 0} 条印象 · ${this.formatTime(entry.created_at)}</span>
            ${canRollback ? `<button type="button" class="pl-mini-btn" data-rollback-snap="${this.escapeHtml(entry.snapshot_id)}">⏪ 回滚至此之前</button>` : ""}
          </div>
          <div class="pl-diff-chips">${chips.length ? chips.join("") : `<span style="color:var(--text-muted);font-size:0.76rem;">无数值波动</span>`}</div>
        </div>
      `;
    });

    // 追加非演化产生的安全快照（如 reset_all / reset_traits / rollback）
    const logSnapIds = new Set(logs.map((l) => l.snapshot_id));
    const extraSnaps = [...(st.snapshots || [])].reverse().filter((s) => !logSnapIds.has(s.id)).slice(0, 5);
    extraSnaps.forEach((snap) => {
      const trigLabel = this.TRIGGER_LABELS[snap.trigger] || snap.trigger || "安全快照";
      cards.push(`
        <div class="pl-timeline-card">
          <div class="pl-ex-meta">
            <span>🛡️ <b>${this.escapeHtml(trigLabel)}</b> · ${this.formatTime(snap.created_at)}</span>
            <button type="button" class="pl-mini-btn" data-rollback-snap="${this.escapeHtml(snap.id)}">⏪ 恢复此快照</button>
          </div>
        </div>
      `);
    });

    list.innerHTML = cards.join("");
    list.querySelectorAll("[data-rollback-snap]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const snapshot_id = btn.getAttribute("data-rollback-snap");
        if (!confirm("确认回滚到该快照状态？（回滚前当前状态也会自动备份一份新快照）")) return;
        await this.runAction({ action: "rollback", snapshot_id }, "已回滚至所选快照版本");
      });
    });
  }
};
