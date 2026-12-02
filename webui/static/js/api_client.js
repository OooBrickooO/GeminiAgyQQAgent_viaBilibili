/**
 * webui/static/js/api_client.js — 后端 REST API 与 WebSocket 全双工流客户端
 */
const ApiClient = {
  baseUrl: window.location.origin,
  currentAgent: new URLSearchParams(window.location.search).get("agent") || localStorage.getItem("qqagent_selected_agent") || "mi",
  ws: null,
  wsConnected: false,
  wsReconnectTimer: null,
  _manualWsClose: false,
  messageListeners: [],

  async _get(endpoint, params = {}) {
    const url = new URL(endpoint, this.baseUrl);
    const mergedParams = { ...params };
    if (endpoint !== "/api/agents" && !mergedParams.agent && this.currentAgent) {
      mergedParams.agent = this.currentAgent;
    }
    Object.keys(mergedParams).forEach(key => {
      if (mergedParams[key] !== undefined && mergedParams[key] !== null && mergedParams[key] !== "") {
        url.searchParams.append(key, mergedParams[key]);
      }
    });

    try {
      const response = await fetch(url.toString(), {
        method: "GET",
        headers: { "Accept": "application/json" }
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}: ${response.statusText}`);
      }
      return await response.json();
    } catch (err) {
      console.error(`API请求失败 [${endpoint}]:`, err);
      return { success: false, error: err.message };
    }
  },

  async getStatus() {
    return await this._get("/api/status");
  },

  async getMood() {
    return await this._get("/api/mood");
  },

  async getAffection() {
    return await this._get("/api/affection");
  },

  async manageAffection(action, userId, value = 0, reason = "") {
    return await this._get("/api/affection/manage", {
      action,
      user_id: userId,
      value,
      reason
    });
  },

  async getPermanentFacts(category = "all", status = "all", query = "", limit = 100) {
    return await this._get("/api/memory/facts", { category, status, query, limit });
  },

  async deletePermanentFact(factId) {
    return await this._get("/api/memory/facts/delete", { id: factId });
  },

  async searchMemory(query, targetId = "auto") {
    return await this._get("/api/memory/search", { q: query, target_id: targetId });
  },

  async getMidTermMemories() {
    return await this._get("/api/memory/mid_term");
  },

  async deleteMidTermMemory(memoryId, text = "") {
    return await this._get("/api/memory/mid_term/delete", { id: memoryId, text });
  },

  async getLogs(type = "all", lines = 100) {
    return await this._get("/api/logs", { type, lines });
  },

  async getMindGraph() {
    return await this._get("/api/graph");
  },

  async getWhitelist() {
    return await this._get("/api/whitelist");
  },

  async manageGroupWhitelist(action, groupId) {
    return await this._get("/api/whitelist/group", { action, group_id: groupId });
  },

  async manageBotWhitelist(action, target, name = "") {
    return await this._get("/api/whitelist/bot", { action, target, name });
  },

  async getQzoneCare() {
    return await this._get("/api/qzone/special_care");
  },

  async manageQzoneCare(action, userId, nickname = "", reason = "") {
    return await this._get("/api/qzone/special_care/manage", {
      action,
      user_id: userId,
      nickname,
      reason
    });
  },

  async getLowEffort() {
    return await this._get("/api/effort/low");
  },

  async manageLowEffort(action, chatId = "", label = "") {
    return await this._get("/api/effort/low/manage", {
      action,
      chat_id: chatId,
      label
    });
  },

  async getSisterOverview() {
    return await this._get("/api/sister");
  },

  async triggerSisterChat(topicHint = "", force = "1") {
    return await this._post("/api/sister/trigger", {
      topic_hint: topicHint,
      force
    });
  },

  async getLibido() {
    return await this._get("/api/libido");
  },

  async getAgents() {
    return await this._get("/api/agents");
  },

  async getDeskpet() {
    return await this._get("/api/deskpet");
  },

  async _post(endpoint, params = {}) {
    const url = new URL(endpoint, this.baseUrl);
    const mergedParams = { ...params };
    if (endpoint !== "/api/agents" && !mergedParams.agent && this.currentAgent) {
      mergedParams.agent = this.currentAgent;
    }
    Object.keys(mergedParams).forEach(key => {
      if (mergedParams[key] !== undefined && mergedParams[key] !== null && mergedParams[key] !== "") {
        url.searchParams.append(key, mergedParams[key]);
      }
    });

    try {
      const response = await fetch(url.toString(), {
        method: "POST",
        headers: { "Accept": "application/json" }
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}: ${response.statusText}`);
      }
      return await response.json();
    } catch (err) {
      console.error(`API POST请求失败 [${endpoint}]:`, err);
      return { success: false, error: err.message };
    }
  },

  async manageDeskpet(params = {}) {
    return await this._post("/api/deskpet/manage", params);
  },

  async manageLibido(params = {}) {
    return await this._get("/api/libido/manage", params);
  },

  async _postJson(endpoint, body = {}) {
    const url = new URL(endpoint, this.baseUrl);
    if (endpoint !== "/api/agents" && this.currentAgent) {
      url.searchParams.set("agent", this.currentAgent);
    }
    try {
      const response = await fetch(url.toString(), {
        method: "POST",
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/json"
        },
        body: JSON.stringify(body || {})
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}: ${response.statusText}`);
      }
      return await response.json();
    } catch (err) {
      console.error(`API JSON POST请求失败 [${endpoint}]:`, err);
      return { success: false, error: err.message, message: err.message };
    }
  },

  async getPlasticity() {
    return await this._get("/api/plasticity");
  },

  async managePlasticity(payload = {}) {
    return await this._postJson("/api/plasticity/manage", payload);
  },

  async getSandbox() {
    return await this._get("/api/sandbox");
  },

  async getSandboxPublic() {
    return await this._get("/api/sandbox/public");
  },

  async manageSandbox(payload = {}) {
    return await this._postJson("/api/sandbox/manage", payload);
  },

  async getSandboxStudio() {
    return await this._get("/api/sandbox/studio");
  },

  async getSandboxStudioPublic() {
    return await this._get("/api/sandbox/studio/public");
  },

  async manageSandboxStudio(payload = {}) {
    return await this._postJson("/api/sandbox/studio/manage", payload);
  },

  getSandboxArtifactUrl(artifactId, { publicOnly = false } = {}) {
    const cleanId = String(artifactId || "").trim();
    if (!/^[0-9a-f]{32}$/.test(cleanId)) return "";
    const agentParam = encodeURIComponent(this.currentAgent || "mi");
    return `/api/sandbox/artifact/${cleanId}?agent=${agentParam}${publicOnly ? "" : "&public_only=false"}`;
  },

  async getSandboxShowcase() {
    return await this._get("/api/sandbox/showcase");
  },

  async manageSandboxShowcase(payload = {}) {
    return await this._postJson("/api/sandbox/showcase/manage", payload);
  },

  switchAgent(agentId) {
    if (!agentId || agentId === this.currentAgent) return;
    this.currentAgent = agentId;
    try {
      localStorage.setItem("qqagent_selected_agent", agentId);
      const nextUrl = new URL(window.location.href);
      nextUrl.searchParams.set("agent", agentId);
      window.history.replaceState({}, "", nextUrl.toString());
    } catch (e) {}

    if (this.wsReconnectTimer) {
      clearTimeout(this.wsReconnectTimer);
      this.wsReconnectTimer = null;
    }
    if (this.ws) {
      this._manualWsClose = true;
      try {
        this.ws.close();
      } catch (e) {}
      this.ws = null;
    }
    this.connectWebSocket();
  },

  // WebSocket 实时流管理
  connectWebSocket(onDataCallback) {
    if (onDataCallback) {
      this.messageListeners.push(onDataCallback);
    }

    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const agentParam = encodeURIComponent(this.currentAgent || "mi");
    const wsUrl = `${protocol}//${window.location.host}/ws?agent=${agentParam}`;

    try {
      this._manualWsClose = false;
      this.ws = new WebSocket(wsUrl);

      this.ws.onopen = () => {
        this.wsConnected = true;
        this.updateWsBadge(true);
        console.log("⚡ [WebSocket] 已建立与星见弥后端的实时全双工长连接！");
      };

      this.ws.onmessage = (event) => {
        try {
          const payload = JSON.parse(event.data);
          this.messageListeners.forEach(fn => fn(payload));
        } catch (e) {
          console.warn("WS 消息解析异常:", e);
        }
      };

      this.ws.onclose = () => {
        this.wsConnected = false;
        this.updateWsBadge(false);
        if (!this._manualWsClose) {
          this._scheduleReconnect();
        }
        this._manualWsClose = false;
      };

      this.ws.onerror = () => {
        this.wsConnected = false;
        this.updateWsBadge(false);
      };
    } catch (_) {
      this._scheduleReconnect();
    }
  },

  _scheduleReconnect() {
    if (this.wsReconnectTimer) return;
    this.wsReconnectTimer = setTimeout(() => {
      this.wsReconnectTimer = null;
      this.connectWebSocket();
    }, 4000);
  },

  updateWsBadge(connected) {
    const badge = document.getElementById("ws-status-badge");
    if (!badge) return;
    if (connected) {
      badge.innerHTML = `<span class="ws-dot active"></span> <span>WS 实时推送: 极速在线</span>`;
      badge.className = "ws-badge ws-online";
    } else {
      badge.innerHTML = `<span class="ws-dot"></span> <span>WS 重连中 (切HTTP轮询)</span>`;
      badge.className = "ws-badge ws-fallback";
    }
  }
};
