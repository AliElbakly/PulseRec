const barState = {
  monitors: [],
  windows: [],
  status: null,
  settings: null,
  countingDown: false,
  busy: false,
  popTimer: false,
  popCursor: false,
};

function getToken() {
  return document.querySelector('meta[name="pulserec-token"]')?.getAttribute("content") || "";
}

async function api(path, options = {}) {
  const headers = {
    "X-PulseRec-Token": getToken(),
    ...(options.headers || {}),
  };
  if (!headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const res = await fetch(path, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function fmtTime(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

function fmtDisk(bytes) {
  if (!bytes || bytes <= 0) return "⚡ Local";
  const gb = bytes / (1024 ** 3);
  return gb >= 1024 ? `⚡ ${(gb / 1024).toFixed(1)} TB free` : `⚡ ${Math.round(gb)} GB free`;
}

function folderLeaf(p) {
  if (!p) return "Recordings";
  const parts = p.replace(/[\\/]+$/, "").split(/[\\/]/);
  return parts[parts.length - 1] || "Recordings";
}

function setHint(text, color = "#c6ff3d") {
  document.getElementById("footDot").style.background = color;
  document.getElementById("footHint").textContent = text;
}

function fitWindowToCard() {
  requestAnimationFrame(() => {
    const card = document.querySelector(".bar-card");
    if (!card) return;
    const chromeW = Math.max(0, window.outerWidth - window.innerWidth);
    const chromeH = Math.max(0, window.outerHeight - window.innerHeight);
    const targetW = Math.max(710, Math.ceil(card.scrollWidth + 12 + chromeW));
    const targetH = Math.ceil(card.getBoundingClientRect().height + 12 + chromeH);
    try {
      window.resizeTo(targetW, targetH);
    } catch {}
  });
}

function syncWindowHeight() {
  const anyPop = barState.popTimer || barState.popCursor;
  document.getElementById("popDrawer").classList.toggle("hidden", !anyPop);
  document.getElementById("popCursorCard").classList.toggle("hidden", !barState.popCursor);
  document.getElementById("popTimerCard").classList.toggle("hidden", !barState.popTimer);
  fitWindowToCard();
}

function renderBar() {
  const cfg = barState.settings;
  const st = barState.status;
  if (!cfg || !st) return;

  const mon = barState.monitors[Number(cfg.monitorId)] || barState.monitors[0] || { width: 2560, height: 1440 };
  const nativeTag = mon.height >= 2160 ? "4K" : `${mon.height}p`;
  const resCfg = cfg.resolution || "native";
  document.getElementById("btnBarRes").textContent = `${resCfg === "native" ? nativeTag : resCfg + "p"} ∨`;
  document.getElementById("btnBarFps").textContent = `${cfg.fps || 30} FPS ∨`;

  const mode = cfg.captureMode || "display";
  document.getElementById("btnModeScreen").classList.toggle("active", Boolean(cfg.recordScreen) && mode === "display");
  document.getElementById("btnModeWindow").classList.toggle("active", Boolean(cfg.recordScreen) && mode === "window");
  document.getElementById("btnModeArea").classList.toggle("active", Boolean(cfg.recordScreen) && mode === "area");

  const micBtn = document.getElementById("btnBarMic");
  micBtn.classList.toggle("active", Boolean(cfg.recordMic));
  const micRms = st.meters?.mic?.rms || 0;
  const bars = document.querySelectorAll("#micEqBars span");
  const baseH = [5, 9, 13, 16, 12, 8, 5];
  const energy = cfg.recordMic ? Math.min(1, micRms * 5.0) : 0;
  bars.forEach((b, i) => {
    b.style.height = cfg.recordMic ? `${Math.max(4, Math.round(baseH[i] * (0.45 + energy * 0.7)))}px` : "4px";
  });

  document.getElementById("btnBarSysAudio").classList.toggle("active", Boolean(cfg.recordSystemAudio));
  document.getElementById("btnPopTimer").classList.toggle("active", barState.popTimer || Number(cfg.autoStopSec || 0) > 0);
  document.getElementById("btnPopCursor").classList.toggle("active", barState.popCursor || Boolean(cfg.highlightClick || cfg.highlightCursor || cfg.showKeys));

  document.getElementById("chkShowCursor").checked = Boolean(cfg.drawMouse);
  document.getElementById("chkHighlightClick").checked = Boolean(cfg.highlightClick);
  document.getElementById("chkHighlightCursor").checked = Boolean(cfg.highlightCursor);
  document.getElementById("chkShowKeys").checked = Boolean(cfg.showKeys);
  document.getElementById("valCountdown").textContent = `${Number(cfg.countdownSec ?? 3)} s`;

  if (document.activeElement?.className !== "hms-input") {
    const a = Number(cfg.autoStopSec || 0);
    document.getElementById("timerH").value = String(Math.floor(a / 3600)).padStart(2, "0");
    document.getElementById("timerM").value = String(Math.floor((a % 3600) / 60)).padStart(2, "0");
    document.getElementById("timerS").value = String(a % 60).padStart(2, "0");
  }

  document.getElementById("footFolderName").textContent = folderLeaf(cfg.saveDir);
  document.getElementById("footDiskFree").textContent = fmtDisk(st.diskFreeBytes);

  const isRec = st.state === "recording" || st.state === "paused";
  const badge = document.getElementById("barReadyBadge");
  const recBtn = document.getElementById("btnBarRecord");
  badge.classList.toggle("live", isRec);
  recBtn.classList.toggle("recording", isRec);

  if (!barState.countingDown) {
    if (isRec) {
      document.getElementById("barReadyText").textContent = "Recording";
      document.getElementById("barRecLabel").textContent = "STOP";
      document.getElementById("barRecSub").textContent = st.autoStopRemaining > 0
        ? `Auto-stop ${fmtTime(st.autoStopRemaining)}`
        : fmtTime(st.elapsed);
    } else if (st.state === "finalizing") {
      document.getElementById("barReadyText").textContent = "Saving";
      document.getElementById("barRecLabel").textContent = "SAVING";
      document.getElementById("barRecSub").textContent = "Please wait";
    } else {
      document.getElementById("barReadyText").textContent = "Ready";
      document.getElementById("barRecLabel").textContent = "RECORD";
      document.getElementById("barRecSub").textContent = "Ctrl + Shift + R";
    }
  }
}

async function patch(updates) {
  try {
    const res = await api("/api/settings", { method: "POST", body: JSON.stringify(updates) });
    barState.settings = res.settings;
    barState.status = res.status;
    renderBar();
  } catch (err) {
    setHint(err.message, "#ff4b58");
  }
}

async function handleRecord() {
  if (barState.busy || barState.countingDown) return;
  const st = barState.status?.state || "idle";
  if (st === "finalizing") return;

  if (st === "idle") {
    const cd = Number(barState.settings?.countdownSec || 0);
    if (cd > 0) {
      barState.countingDown = true;
      for (let i = cd; i >= 1; i--) {
        document.getElementById("barRecLabel").textContent = `IN ${i}...`;
        document.getElementById("barRecSub").textContent = "Get ready";
        setHint(`Starting recording in ${i}s...`, "#ff4b58");
        await new Promise((r) => setTimeout(r, 1000));
      }
      barState.countingDown = false;
    }
    barState.busy = true;
    try {
      barState.status = await api("/api/record/start", { method: "POST" });
      setHint("Recording live — Click STOP or press Ctrl+Shift+R.", "#ff4b58");
    } catch (err) {
      setHint(err.message, "#ff4b58");
    } finally {
      barState.busy = false;
      renderBar();
    }
  } else {
    barState.busy = true;
    setHint("Saving recording...", "#c6ff3d");
    try {
      const res = await api("/api/record/stop", { method: "POST" });
      barState.status = res.status;
      if (res.status.lastRecording) {
        setHint(`Saved ${res.status.lastRecording.name}`, "#2ce284");
      }
    } catch (err) {
      setHint(err.message, "#ff4b58");
    } finally {
      barState.busy = false;
      renderBar();
    }
  }
}

async function init() {
  try {
    const data = await api("/api/bootstrap");
    barState.monitors = data.monitors || [];
    barState.windows = data.windows || [];
    barState.status = data.status;
    barState.settings = data.status.settings;
    renderBar();
    fitWindowToCard();
    const mon = barState.monitors[0] || { width: 2560, height: 1440 };
    const aud = (barState.settings.recordSystemAudio || barState.settings.recordMic) ? "Audio Enabled" : "Video Only";
    setHint(`Screen — Capture full display (${mon.width} × ${mon.height}) · ${barState.settings.fps || 30} FPS · ${aud}`);
  } catch (err) {
    setHint(err.message, "#ff4b58");
  }
}

function bind() {
  document.getElementById("btnOpenFullStudio").addEventListener("click", () => {
    window.resizeTo(1040, 585);
    window.location.href = "/";
  });
  document.getElementById("btnCloseBar").addEventListener("click", () => window.close());
  document.getElementById("btnOpenFolderBar").addEventListener("click", async () => {
    try {
      const res = await api("/api/folder/open", { method: "POST" });
      setHint(`Opened folder — ${res.path}`, "#2ce284");
    } catch (err) {
      setHint(err.message || "Could not open recordings folder.", "#ff4b58");
    }
  });

  document.getElementById("btnBarRes").addEventListener("click", () => {
    const order = ["native", "1080", "720", "540"];
    const cur = barState.settings?.resolution || "native";
    const nxt = order[(order.indexOf(cur) + 1) % order.length];
    patch({ resolution: nxt });
    setHint(`Output Resolution — Set to ${nxt === "native" ? "Native Display" : nxt + "p"}`);
  });

  document.getElementById("btnBarFps").addEventListener("click", () => {
    const cur = Number(barState.settings?.fps || 30);
    const nxt = cur === 30 ? 60 : (cur === 60 ? 24 : 30);
    patch({ fps: nxt });
    setHint(`Frame Rate — Set to ${nxt} FPS`);
  });

  document.getElementById("btnModeScreen").addEventListener("click", () => {
    const mons = barState.monitors || [];
    const curId = Number(barState.settings?.monitorId || 0);
    const nxtId = (barState.settings?.captureMode === "display" && mons.length > 1) ? (curId + 1) % mons.length : curId;
    const mon = mons[nxtId] || { shortName: "Display 1", width: 2560, height: 1440 };
    patch({ captureMode: "display", monitorId: nxtId, recordScreen: true });
    setHint(`Screen — Capture full display (${mon.width} × ${mon.height}) · ${barState.settings?.fps || 30} FPS`);
  });

  document.getElementById("btnModeWindow").addEventListener("click", async () => {
    try {
      const d = await api("/api/devices");
      barState.windows = d.windows || [];
    } catch {}
    const wins = barState.windows || [];
    if (!wins.length) { setHint("Window — No open windows found.", "#ff4b58"); return; }
    const titles = wins.map((w) => w.title);
    const cur = barState.settings?.windowTitle || "";
    const nxt = (barState.settings?.captureMode === "window" && titles.includes(cur) && titles.length > 1)
      ? titles[(titles.indexOf(cur) + 1) % titles.length]
      : (titles.includes(cur) ? cur : titles[0]);
    patch({ captureMode: "window", windowTitle: nxt, recordScreen: true });
    setHint(`Window — Capturing "${nxt}" (click again to switch)`);
  });

  document.getElementById("btnModeArea").addEventListener("click", async () => {
    setHint("Area — Drag a dashed lime box on your screen (ESC to cancel)...");
    try {
      const res = await api("/api/area/pick", { method: "POST" });
      if (res.picked) {
        barState.settings = res.settings;
        renderBar();
        setHint(`Area — Selected ${res.areaRect.width} × ${res.areaRect.height} region`);
      } else {
        setHint("Area — Selection cancelled.", "#8b94a5");
      }
    } catch (err) {
      setHint(err.message, "#ff4b58");
    }
  });

  document.getElementById("btnBarMic").addEventListener("click", () => {
    const nxt = !barState.settings?.recordMic;
    patch({ recordMic: nxt });
    setHint(nxt ? "Microphone ON — Recording your voice." : "Microphone OFF — Voice muted.", nxt ? "#2ce284" : "#8b94a5");
  });

  document.getElementById("btnBarSysAudio").addEventListener("click", () => {
    const nxt = !barState.settings?.recordSystemAudio;
    patch({ recordSystemAudio: nxt });
    setHint(nxt ? "System Audio ON — Capturing desktop & video sound." : "System Audio OFF — Desktop audio muted.", nxt ? "#38bdf8" : "#8b94a5");
  });

  document.getElementById("btnBarRecord").addEventListener("click", handleRecord);

  document.getElementById("btnPopTimer").addEventListener("click", () => {
    barState.popTimer = !barState.popTimer;
    syncWindowHeight();
    renderBar();
    setHint("Timer — Set start countdown and auto-stop duration.");
  });

  document.getElementById("btnPopCursor").addEventListener("click", () => {
    barState.popCursor = !barState.popCursor;
    syncWindowHeight();
    renderBar();
    setHint("Overlay — Toggle Show Cursor, Highlight Click, Highlight Cursor, or Show keys.");
  });

  document.getElementById("chkShowCursor").addEventListener("change", (e) => patch({ drawMouse: e.target.checked }));
  document.getElementById("chkHighlightClick").addEventListener("change", (e) => patch({ highlightClick: e.target.checked }));
  document.getElementById("chkHighlightCursor").addEventListener("change", (e) => patch({ highlightCursor: e.target.checked }));
  document.getElementById("chkShowKeys").addEventListener("change", (e) => patch({ showKeys: e.target.checked }));

  document.getElementById("btnCdMinus").addEventListener("click", () => {
    patch({ countdownSec: Math.max(0, Number(barState.settings?.countdownSec ?? 3) - 1) });
  });
  document.getElementById("btnCdPlus").addEventListener("click", () => {
    patch({ countdownSec: Math.min(30, Number(barState.settings?.countdownSec ?? 3) + 1) });
  });

  ["timerH", "timerM", "timerS"].forEach((id) => {
    document.getElementById(id).addEventListener("change", () => {
      const h = Math.max(0, Math.min(23, parseInt(document.getElementById("timerH").value || "0", 10) || 0));
      const m = Math.max(0, Math.min(59, parseInt(document.getElementById("timerM").value || "0", 10) || 0));
      const s = Math.max(0, Math.min(59, parseInt(document.getElementById("timerS").value || "0", 10) || 0));
      patch({ autoStopSec: h * 3600 + m * 60 + s });
    });
  });
}

bind();
init();
setInterval(async () => {
  try {
    const st = await api("/api/status");
    barState.status = st;
    if (st.settings) barState.settings = st.settings;
    renderBar();
  } catch {}
}, 250);
