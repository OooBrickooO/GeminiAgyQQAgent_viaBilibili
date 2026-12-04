/**
 * webui/static/js/app.js — 前端主控制器与生命周期管理 (全功能增强版)
 */
const App = {
  activeTab: "tab-overview",
  autoRefresh: true,
  refreshIntervalMs: 5000,
  timerId: null,
  agentsList: [],

  async initAgentSwitcher() {
    const switcher = document.getElementById("agent-switcher");
    const wrap = document.getElementById("agent-switcher-dropdown");
    const btn = document.getElementById("agent-switcher-btn");
    const menu = document.getElementById("agent-switcher-menu");

    const closeMenu = () => {
      if (wrap) wrap.classList.remove("open");
      if (btn) btn.setAttribute("aria-expanded", "false");
    };

    const renderCustomMenu = () => {
      if (!menu) return;
      menu.innerHTML = this.agentsList.map(a => {
        const isCur = a.agent_id === ApiClient.currentAgent;
        const isSister = a.agent_id !== "mi";
        const fullName = a.full_name || a.name || a.agent_id;
        const sub = `${a.agent_id}${a.english_tag ? ` · ${a.english_tag}` : ""}${a.enabled === false ? " (待启用)" : ""}`;
        return `
          <button type="button" class="agent-option-item ${isCur ? "active" : ""}" data-agent-id="${a.agent_id}" role="option" aria-selected="${isCur}">
            <span class="agent-option-left">
              <span class="agent-dot ${isSister ? "dot-sister" : ""}"></span>
              <span class="agent-option-texts">
                <span class="agent-option-title">${fullName}</span>
                <span class="agent-option-sub">${sub}</span>
              </span>
            </span>
            ${isCur ? `<span class="agent-option-check">✓</span>` : ""}
          </button>
        `;
      }).join("");

      menu.querySelectorAll(".agent-option-item").forEach(item => {
        item.addEventListener("click", async () => {
          const newId = item.getAttribute("data-agent-id");
          closeMenu();
          if (!newId || newId === ApiClient.currentAgent) return;
          if (typeof SFX !== "undefined") SFX.playChime();
          ApiClient.switchAgent(newId);
          if (switcher) switcher.value = newId;
          const meta = this.agentsList.find(a => a.agent_id === newId);
          this.applyAgentProfileUI(meta);
          renderCustomMenu();
          await this.fetchAllData();
          this.refreshActiveTabExtra();
        });
      });
    };

    try {
      const res = await ApiClient.getAgents();
      if (res?.success && Array.isArray(res.agents) && res.agents.length > 0) {
        this.agentsList = res.agents;
        const validIds = new Set(res.agents.map(a => a.agent_id));
        if (!validIds.has(ApiClient.currentAgent)) {
          ApiClient.currentAgent = res.default_agent || res.agents[0].agent_id;
        }
        if (switcher) {
          switcher.innerHTML = "";
          res.agents.forEach(a => {
            const opt = document.createElement("option");
            opt.value = a.agent_id;
            const disabledTag = a.enabled === false ? " (待启用)" : "";
            opt.textContent = `${a.full_name || a.name || a.agent_id} [${a.agent_id}]${disabledTag}`;
            switcher.appendChild(opt);
          });
          switcher.value = ApiClient.currentAgent;
        }

        renderCustomMenu();

        if (btn && wrap && !btn.dataset.bound) {
          btn.dataset.bound = "1";
          btn.addEventListener("click", (e) => {
            e.stopPropagation();
            const isOpen = wrap.classList.toggle("open");
            btn.setAttribute("aria-expanded", isOpen ? "true" : "false");
            if (typeof SFX !== "undefined") SFX.playPulse();
          });
          document.addEventListener("click", (e) => {
            if (wrap && !wrap.contains(e.target)) closeMenu();
          });
          document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") closeMenu();
          });
        }

        const initialMeta = this.agentsList.find(a => a.agent_id === ApiClient.currentAgent);
        this.applyAgentProfileUI(initialMeta);
      }
    } catch (err) {
      console.warn("初始化智能体列表失败:", err);
    }
  },

  applyAgentProfileUI(agentMeta) {
    if (!agentMeta) return;
    window.dispatchEvent(new CustomEvent("webui-agent-selected", { detail: agentMeta.agent_id }));
    const fullName = agentMeta.full_name || agentMeta.name || agentMeta.agent_id;
    const englishTag = agentMeta.english_tag || agentMeta.agent_id || "";
    const features = agentMeta.features || {};
    const isSister = agentMeta.agent_id !== "mi";

    const nameEl = document.getElementById("header-bot-name");
    const tagEl = document.getElementById("header-bot-tag");
    const footerEl = document.getElementById("footer-brand-title");
    const trigLabel = document.getElementById("agent-switcher-label");
    const trigId = document.getElementById("agent-switcher-id");
    const trigDot = document.getElementById("agent-switcher-dot");

    if (nameEl) nameEl.textContent = fullName;
    if (tagEl) tagEl.textContent = englishTag;
    if (trigLabel) trigLabel.textContent = fullName;
    if (trigId) {
      trigId.textContent = agentMeta.agent_id;
      trigId.classList.toggle("tag-sister", isSister);
    }
    if (trigDot) trigDot.classList.toggle("dot-sister", isSister);
    if (footerEl) footerEl.textContent = `${fullName} (${englishTag}) 认知与情绪可视化仪表盘 · 异地双机高算力协同架构`;
    document.title = `${fullName} · 认知与情绪全景仪表盘`;

    const deskpetTabBtn = document.querySelector('.tab-item[data-tab="tab-deskpet"]');
    const deskpetPanel = document.getElementById("tab-deskpet");
    const hasDeskpet = features.deskpet !== false;
    if (deskpetTabBtn) deskpetTabBtn.style.display = hasDeskpet ? "" : "none";
    if (!hasDeskpet && this.activeTab === "tab-deskpet") {
      if (deskpetPanel) deskpetPanel.classList.remove("active");
      const overviewTabBtn = document.querySelector('.tab-item[data-tab="tab-overview"]');
      overviewTabBtn?.click();
    }

    const plasticityTabBtn = document.querySelector('.tab-item[data-tab="tab-plasticity"]');
    const plasticityPanel = document.getElementById("tab-plasticity");
    const hasPlasticity = features.plasticity === true;
    if (plasticityTabBtn) plasticityTabBtn.style.display = hasPlasticity ? "" : "none";
    if (!hasPlasticity && this.activeTab === "tab-plasticity") {
      if (plasticityPanel) plasticityPanel.classList.remove("active");
      const overviewTabBtn = document.querySelector('.tab-item[data-tab="tab-overview"]');
      overviewTabBtn?.click();
    }

    const sandboxTabBtn = document.querySelector('.tab-item[data-tab="tab-sandbox"]');
    const sandboxPanel = document.getElementById("tab-sandbox");
    const hasSandbox = features.sandbox === true;
    if (sandboxTabBtn) sandboxTabBtn.style.display = hasSandbox ? "" : "none";
    if (!hasSandbox && this.activeTab === "tab-sandbox") {
      if (sandboxPanel) sandboxPanel.classList.remove("active");
      const overviewTabBtn = document.querySelector('.tab-item[data-tab="tab-overview"]');
      overviewTabBtn?.click();
    }

    const biliBtn = document.getElementById("btn-log-type-bili");
    const hasBili = features.bili !== false;
    if (biliBtn) biliBtn.style.display = hasBili ? "" : "none";
    if (!hasBili && typeof LogsView !== "undefined" && LogsView.activeType === "bili") {
      const allBtn = document.querySelector('#log-type-buttons .btn[data-type="all"]');
      allBtn?.click();
    }
  },

  refreshActiveTabExtra() {
    if (this.activeTab === "tab-qzone-care" && typeof QzoneCareView !== "undefined") {
      QzoneCareView.refresh();
    } else if (this.activeTab === "tab-libido" && typeof LibidoView !== "undefined") {
      setTimeout(() => LibidoView.refresh(), 60);
    } else if (this.activeTab === "tab-plasticity" && typeof PlasticityView !== "undefined") {
      setTimeout(() => PlasticityView.refresh(), 60);
    } else if (this.activeTab === "tab-sandbox" && typeof SandboxView !== "undefined") {
      setTimeout(() => SandboxView.refresh(), 60);
    }
  },

  async init() {
    console.log("🌟 多 Agent 认知与情绪可视化仪表盘初始化中...");

    // 1. 初始化各视觉、音效与功能模块
    Starfield.init();
    SFX.init();
    MoodView.initCharts();
    AffectionView.init();
    MemoryView.init();
    WhitelistView.init();
    QzoneCareView.init();
    LibidoView.init();
    if (typeof PlasticityView !== "undefined") PlasticityView.init();
    if (typeof SandboxView !== "undefined") SandboxView.init();
    if (typeof DeskPetView !== "undefined") DeskPetView.init();
    LogsView.init();
    GraphView.init();

    // 2. 绑定选项卡切换事件 + 导航条滚轮横滑
    const tabBar = document.querySelector(".tab-bar");
    if (tabBar) {
      tabBar.addEventListener("wheel", (e) => {
        if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && tabBar.scrollWidth > tabBar.clientWidth) {
          e.preventDefault();
          tabBar.scrollLeft += e.deltaY * 0.9;
        }
      }, { passive: false });
    }
    const tabs = document.querySelectorAll(".tab-item");
    tabs.forEach(tab => {
      tab.addEventListener("click", () => {
        tabs.forEach(t => t.classList.remove("active"));
        tab.classList.add("active");
        this.activeTab = tab.getAttribute("data-tab");

        document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
        const targetPanel = document.getElementById(this.activeTab);
        if (targetPanel) {
          targetPanel.classList.add("active");
        }

        // 播放切换科幻音效
        SFX.playChime();

        // 切换后特定视图专属刷新/重绘
        if (this.activeTab === "tab-overview") {
          setTimeout(() => {
            MoodView.radarChart?.resize();
            MoodView.ekgChart?.resize();
          }, 60);
        } else if (this.activeTab === "tab-graph") {
          setTimeout(() => {
            GraphView.chart?.resize();
            GraphView.refreshGraph();
          }, 80);
        } else if (this.activeTab === "tab-memory-l3") {
          MemoryView.refreshPermanentFacts();
        } else if (this.activeTab === "tab-memory-l2") {
          MemoryView.refreshMidTermMemories();
        } else if (this.activeTab === "tab-whitelist") {
          WhitelistView.refresh();
        } else if (this.activeTab === "tab-qzone-care") {
          QzoneCareView.refresh();
        } else if (this.activeTab === "tab-libido") {
          setTimeout(() => LibidoView.refresh(), 60);
        } else if (this.activeTab === "tab-plasticity") {
          setTimeout(() => {
            if (typeof PlasticityView !== "undefined") {
              PlasticityView.refresh();
              PlasticityView.radarChart?.resize();
            }
          }, 60);
        } else if (this.activeTab === "tab-sandbox") {
          setTimeout(() => {
            if (typeof SandboxView !== "undefined") SandboxView.refresh();
          }, 60);
        } else if (this.activeTab === "tab-deskpet") {
          if (typeof DeskPetView !== "undefined") DeskPetView.refresh();
        } else if (this.activeTab === "tab-logs") {
          LogsView.refreshLogs();
        }
      });
    });

    // 3. 绑定顶部刷新控制
    const btnAuto = document.getElementById("btn-toggle-auto-refresh");
    const autoText = document.getElementById("auto-refresh-text");
    if (btnAuto) {
      btnAuto.addEventListener("click", () => {
        this.autoRefresh = !this.autoRefresh;
        SFX.playPulse();
        if (this.autoRefresh) {
          autoText.textContent = "自动刷新: 开 (5s)";
          btnAuto.classList.add("btn-outline");
          this.startPolling();
        } else {
          autoText.textContent = "自动刷新: 暂停";
          this.stopPolling();
        }
      });
    }

    const btnManual = document.getElementById("btn-manual-refresh");
    if (btnManual) {
      btnManual.addEventListener("click", () => {
        SFX.playPulse();
        this.fetchAllData();
      });
    }

    // 4. 初始化智能体切换器并初次拉取全量数据
    await this.initAgentSwitcher();
    await this.fetchAllData();

    // 5. 启动 WebSocket 实时推送长连接与保底轮询
    ApiClient.connectWebSocket((wsData) => this.onWebSocketMessage(wsData));
    this.startPolling();
  },

  onWebSocketMessage(payload) {
    if (!payload) return;
    // 收到 WebSocket 毫秒级推送时实时更新
    if (payload.type === "state_push") {
      if (payload.status) this.updateGlobalHeader(payload.status, payload.mood);
      if (payload.mood) {
        this.updateStatsCards(payload.status, payload.mood);
        MoodView.updateView(payload.mood);
      }
    }
  },

  async fetchAllData() {
    try {
      const [statusRes, moodRes, affRes] = await Promise.all([
        ApiClient.getStatus(),
        ApiClient.getMood(),
        ApiClient.getAffection()
      ]);

      // 更新顶部全局状态
      this.updateGlobalHeader(statusRes, moodRes);

      // 概览核心指标保持同步
      this.updateStatsCards(statusRes, moodRes);

      // 分发至各专属视图
      MoodView.updateView(moodRes);
      AffectionView.updateView(affRes);

      if (this.activeTab === "tab-graph") {
        GraphView.refreshGraph();
      } else if (this.activeTab === "tab-memory-l3") {
        MemoryView.refreshPermanentFacts();
      } else if (this.activeTab === "tab-memory-l2") {
        MemoryView.refreshMidTermMemories();
      } else if (this.activeTab === "tab-whitelist") {
        WhitelistView.refresh();
      } else if (this.activeTab === "tab-qzone-care") {
        QzoneCareView.refresh();
      } else if (this.activeTab === "tab-libido") {
        LibidoView.refresh();
      } else if (this.activeTab === "tab-plasticity") {
        if (typeof PlasticityView !== "undefined") PlasticityView.refresh();
      } else if (this.activeTab === "tab-sandbox") {
        if (typeof SandboxView !== "undefined") SandboxView.refresh();
      } else if (this.activeTab === "tab-deskpet") {
        if (typeof DeskPetView !== "undefined") DeskPetView.refresh();
      } else if (this.activeTab === "tab-logs") {
        LogsView.refreshLogs();
      }
    } catch (err) {
      console.warn("拉取聚合数据异常:", err);
    }
  },

  updateGlobalHeader(statusRes, moodRes) {
    if (!statusRes?.success) return;

    const b = statusRes.bot_info || {};
    const m = statusRes.mood_summary || {};

    const timeEl = document.getElementById("sys-time");
    const uptimeEl = document.getElementById("sys-uptime");
    const moodBadgeEl = document.getElementById("sys-mood-badge");

    if (timeEl) timeEl.textContent = b.server_time || "";
    if (uptimeEl) uptimeEl.textContent = `运行时长: ${b.uptime_human || ""}`;
    if (moodBadgeEl) moodBadgeEl.textContent = `心境: ${m.current_mood?.toFixed(1) || '--'} · ${m.mood_label || ''}`;
  },

  updateStatsCards(statusRes, moodRes) {
    if (!statusRes?.success) return;

    const stats = statusRes.stats || {};
    const mood = moodRes?.mood || {};

    const moodScoreEl = document.getElementById("stat-mood-score");
    const factsActiveEl = document.getElementById("stat-facts-active");
    const factsSupersededEl = document.getElementById("stat-facts-superseded");
    const midMemoriesEl = document.getElementById("stat-mid-memories");
    const chatArchiveEl = document.getElementById("stat-chat-archive");
    const trackedUsersEl = document.getElementById("stat-tracked-users");

    if (moodScoreEl && mood.current !== undefined) {
      moodScoreEl.textContent = mood.current.toFixed(1);
    }
    if (factsActiveEl) factsActiveEl.textContent = stats.permanent_facts_active ?? 0;
    if (factsSupersededEl) factsSupersededEl.textContent = `${stats.permanent_facts_superseded ?? 0} 条已迭代历史事实`;
    if (midMemoriesEl) midMemoriesEl.textContent = stats.mid_term_memories ?? 0;
    if (chatArchiveEl) chatArchiveEl.textContent = stats.chat_archive_messages ?? 0;
    if (trackedUsersEl) trackedUsersEl.textContent = `已追踪 ${stats.user_profiles_tracked ?? 0} 位社交对象`;
  },

  startPolling() {
    this.stopPolling();
    this.timerId = setInterval(() => {
      // 若 WebSocket 正常在线，轮询放缓至低频兜底 (15s)，减少网络负荷
      if (this.autoRefresh && !ApiClient.wsConnected) {
        this.fetchAllData();
      }
    }, this.refreshIntervalMs);
  },

  stopPolling() {
    if (this.timerId) {
      clearInterval(this.timerId);
      this.timerId = null;
    }
  }
};

// 页面 DOM 加载完成后启动
document.addEventListener("DOMContentLoaded", () => {
  App.init();
});
