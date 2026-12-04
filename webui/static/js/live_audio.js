// 只有 FastAPI 控制台和本机小屋预览会加载此模块。
const roomBar = document.querySelector(".room-quick-bar");
const overview = document.querySelector("#tab-overview .stats-grid");
const buttonClass = roomBar ? "quick-chip" : "btn btn-outline";
const panel = document.createElement("div");
panel.className = roomBar ? "room-quick-bar" : "card-header";
panel.setAttribute("role", "group");
panel.setAttribute("aria-label", "实时音频");
panel.style.cssText = "display:flex;align-items:center;justify-content:flex-start;flex-wrap:wrap;gap:.75rem";
panel.innerHTML = `
  <button type="button" class="${buttonClass}" data-mode="bgm" aria-pressed="false">🎵 开启情绪 BGM</button>
  <label>音量 <input type="range" min="0" max="100" value="35" aria-label="情绪 BGM 音量"></label>
  <button type="button" class="${buttonClass}" data-mode="live_call" aria-pressed="false">开始语音连麦</button>
  <span role="status" aria-live="polite"></span>`;
const volume = panel.querySelector("input");
const status = panel.querySelector("[role=status]");
const active = new Map();
let agent = "";

function clearPlayback(call) {
  for (const node of call.playing) node.stop();
  call.playing.clear();
  call.nextTime = 0;
}

function playPCM(call, bytes) {
  // Lyria 输出 48 kHz 双声道，Gemini Live 输出 24 kHz 单声道，均为交错 PCM16LE。
  const channels = call.voice ? 1 : 2;
  const rate = call.voice ? 24000 : 48000;
  if (!bytes.byteLength || bytes.byteLength % (2 * channels)) return;
  const samples = new DataView(bytes);
  const buffer = call.ctx.createBuffer(channels, bytes.byteLength / (2 * channels), rate);
  for (let ch = 0; ch < channels; ch++) {
    const out = buffer.getChannelData(ch);
    for (let i = 0; i < out.length; i++) {
      out[i] = samples.getInt16((i * channels + ch) * 2, true) / 32768;
    }
  }
  const node = call.ctx.createBufferSource();
  node.buffer = buffer;
  node.connect(call.gain);
  node.onended = () => { node.disconnect(); call.playing.delete(node); };
  call.playing.add(node);
  const when = Math.max(call.ctx.currentTime + 0.025, call.nextTime);
  node.start(when);
  call.nextTime = when + buffer.duration;
}

function stop(mode) {
  const call = active.get(mode);
  if (!call) return;
  active.delete(mode);
  call.ws?.close();
  call.stream?.getTracks().forEach(track => track.stop());
  call.source?.disconnect();
  call.recorder?.disconnect();
  clearPlayback(call);
  call.ctx?.close().catch(() => {});
  call.button.textContent = call.label;
  call.button.setAttribute("aria-pressed", "false");
}

async function toggle(button) {
  const mode = button.dataset.mode;
  if (active.has(mode)) {
    stop(mode);
    status.textContent = "";
    return;
  }
  const voice = mode === "live_call";
  const call = { button, voice, label: button.textContent, playing: new Set(), nextTime: 0 };
  const current = () => active.get(mode) === call;
  active.set(mode, call);
  button.textContent = voice ? "挂断" : "关闭情绪 BGM";
  button.setAttribute("aria-pressed", "true");
  status.textContent = voice ? "正在打开麦克风…" : "正在连接音乐…";
  try {
    call.ctx = new AudioContext();
    await call.ctx.resume();
    if (!current()) return;
    call.gain = call.ctx.createGain();
    call.gain.gain.value = voice ? 1 : Number(volume.value) / 100;
    call.gain.connect(call.ctx.destination);
    if (voice) {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true }
      });
      if (!current()) { stream.getTracks().forEach(track => track.stop()); return; }
      call.stream = stream;
      stream.getAudioTracks()[0].onended = () => { if (current()) stop(mode); };
      await call.ctx.audioWorklet.addModule("/static/js/live_microphone.js");
      if (!current()) return;
      call.source = call.ctx.createMediaStreamSource(stream);
      call.recorder = new AudioWorkletNode(call.ctx, "live-microphone", { channelCount: 1, channelCountMode: "explicit" });
      call.recorder.port.onmessage = ({ data }) => {
        if (call.ready && call.ws?.readyState === WebSocket.OPEN && call.ws.bufferedAmount < 32768) call.ws.send(data);
      };
      call.source.connect(call.recorder);
      call.recorder.connect(call.ctx.destination); // worklet 输出静音，避免回授
    }
    const url = new URL("/ws/" + mode, location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    url.searchParams.set("agent", agent);
    const ws = call.ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    ws.onmessage = ({ data }) => {
      if (!current()) return;
      if (data === "ready") {
        call.ready = true;
        status.textContent = voice ? "麦克风已接通" : "情绪 BGM 播放中";
      } else if (data === "clear") {
        clearPlayback(call);
      } else if (data instanceof ArrayBuffer) {
        playPCM(call, data);
      }
    };
    ws.onclose = () => {
      if (current()) {
        stop(mode);
        status.textContent = "实时音频已断开，可点击重试。";
      }
    };
  } catch (error) {
    if (current()) {
      stop(mode);
      status.textContent = error.name === "NotAllowedError" ? "请允许使用麦克风后重试。" : "音频暂时无法开启。";
    }
  }
}

volume.oninput = () => {
  const call = active.get("bgm");
  if (call?.gain) call.gain.gain.value = Number(volume.value) / 100;
};
panel.querySelectorAll("button").forEach(button => { button.onclick = () => toggle(button); });
window.addEventListener("pagehide", () => { for (const mode of active.keys()) stop(mode); });

async function selectAgent(next) {
  if (agent === next) return;
  for (const mode of active.keys()) stop(mode);
  agent = next;
  panel.remove();
  status.textContent = "";
  try {
    const response = await fetch("/api/realtime?agent=" + encodeURIComponent(next), { cache: "no-store" });
    if (!response.ok) return;
    const features = await response.json();
    if (agent !== next || (!features.bgm && (roomBar || !features.live_call))) return;
    const music = panel.querySelector("[data-mode=bgm]");
    music.style.display = volume.parentElement.style.display = features.bgm ? "" : "none";
    const mic = panel.querySelector("[data-mode=live_call]");
    mic.style.display = features.live_call && !roomBar ? "" : "none";
    mic.disabled = !navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode;
    if (mic.disabled && !roomBar && features.live_call) status.textContent = "开麦需要 HTTPS 或 localhost 以及支持麦克风的浏览器。";
    (roomBar || overview)?.after(panel);
  } catch { /* HTTP 页面和离线页面保留原布局。 */ }
}

if (roomBar || overview) {
  window.addEventListener("webui-agent-selected", event => selectAgent(event.detail));
  const selected = roomBar ? new URLSearchParams(location.search).get("agent") : ApiClient.currentAgent;
  selectAgent(selected || "mi");
}
