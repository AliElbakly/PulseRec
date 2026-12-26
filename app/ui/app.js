const state = {
  monitors: [],
  windows: [],
  audio: { render: [], capture: [] },
  status: null,
  settings: null,
  recordings: [],
  previewFile: null,
  busy: false,
  wavePhase: 0,
  smoothEnergy: 0.28,
};

function getSessionToken() {
  return document.querySelector('meta[name="pulserec-token"]')?.getAttribute("content") || "";
}

async function api(path, options = {}) {
  const headers = {
    "X-PulseRec-Token": getSessionToken(),
    ...(options.headers || {}),
  };
  if (!(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, {
    ...options,
    headers,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

let toastTimer = null;
function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3200);
}

function formatDuration(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  const mm = String(mins).padStart(2, "0");
  const ss = String(rem).padStart(2, "0");
  return hrs > 0 ? `${String(hrs).padStart(2, "0")}:${mm}:${ss}` : `${mm}:${ss}`;
}

function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return "0 KB";
  const units = ["B", "KB", "MB", "GB"];
  let idx = 0;
  let val = bytes;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx++;
  }
  return `${val.toFixed(idx >= 2 ? 1 : 0)} ${units[idx]}`;
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function applyTheme(theme) {
  const resolved = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", resolved);
  document.getElementById("btnThemeLight").classList.toggle("active", resolved === "light");
  document.getElementById("btnThemeDark").classList.toggle("active", resolved === "dark");
}

function populateSelects() {
  const cfg = state.settings;
  if (!cfg) return;

  const modeSel = document.getElementById("selectCaptureMode");
  const capMode = cfg.captureMode === "window" ? "window" : "display";
  if (modeSel) modeSel.value = capMode;

  const monSel = document.getElementById("selectMonitor");
  monSel.innerHTML = "";
  if (capMode === "window") {
    const wins = state.windows || [];
    if (!wins.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No open windows found";
      monSel.appendChild(opt);
    } else {
      wins.forEach((w) => {
        const opt = document.createElement("option");
        opt.value = w.title;
        opt.textContent = w.title.length > 48 ? w.title.slice(0, 45) + "..." : w.title;
        if (w.title === cfg.windowTitle) opt.selected = true;
        monSel.appendChild(opt);
      });
    }
  } else {
    state.monitors.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = String(m.id);
      opt.textContent = `${m.shortName} (${m.width}×${m.height})`;
      if (m.id === Number(cfg.monitorId)) opt.selected = true;
      monSel.appendChild(opt);
    });
  }

  const sysSel = document.getElementById("selectSystemAudio");
  sysSel.innerHTML = "";
  const defSys = document.createElement("option");
  defSys.value = "";
  defSys.textContent = "Default Speakers";
  sysSel.appendChild(defSys);
  (state.audio.render || []).forEach((d) => {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.name;
    if (d.id === cfg.systemDeviceId) opt.selected = true;
    sysSel.appendChild(opt);
  });

  const micSel = document.getElementById("selectMic");
  micSel.innerHTML = "";
  const defMic = document.createElement("option");
  defMic.value = "";
  defMic.textContent = "Default Microphone";
  micSel.appendChild(defMic);
  (state.audio.capture || []).forEach((d) => {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.name;
    if (d.id === cfg.micDeviceId) opt.selected = true;
    micSel.appendChild(opt);
  });

  const encSel = document.getElementById("setEncoder");
  if (encSel && state.status?.availableEncoders) {
    encSel.innerHTML = `<option value="auto">Auto (${escapeHtml(state.status.activeEncoderLabel || "Best Available")})</option>`;
    state.status.availableEncoders.forEach((enc) => {
      const opt = document.createElement("option");
      opt.value = enc.id;
      opt.textContent = enc.label;
      if (enc.id === cfg.encoder) opt.selected = true;
      encSel.appendChild(opt);
    });
    if ((cfg.encoder || "auto") === "auto") encSel.value = "auto";
  }

  document.getElementById("setResolution").value = cfg.resolution || "native";
  document.getElementById("setFps").value = String(cfg.fps || 30);
  document.getElementById("setVideoFormat").value = cfg.videoFormat || "mp4";
  document.getElementById("setAudioFormat").value = cfg.audioFormat || "m4a";
  document.getElementById("setAudioBitrate").value = cfg.audioBitrate || "96k";
  document.getElementById("setQuality").value = cfg.quality || "balanced";
  document.getElementById("setRealtimeEnhance").checked = Boolean(cfg.realtimeEnhance);
  document.getElementById("setEnhanceStrength").value = cfg.enhanceStrength || "medium";
  document.getElementById("setDrawMouse").checked = Boolean(cfg.drawMouse);
  document.getElementById("setSaveDirDesc").textContent = cfg.saveDir || "";

  populateLiveSelects();
}

function populateLiveSelects() {
  const modeSel = document.getElementById("liveMode");
  const inSel = document.getElementById("liveInputDevice");
  const outSel = document.getElementById("liveOutputDevice");
  if (!modeSel || !inSel || !outSel) return;

  const mode = modeSel.value || "loopback";
  const prevIn = inSel.value;
  const prevOut = outSel.value;
  const renders = state.audio.render || [];
  const captures = state.audio.capture || [];

  const routingBtn = document.getElementById("btnOpenAudioRouting");
  if (routingBtn) routingBtn.classList.toggle("hidden", mode !== "loopback");

  inSel.innerHTML = "";
  const inList = mode === "loopback" ? renders : captures;
  let autoInId = "";
  if (mode === "loopback") {
    // Prefer a universal silent/virtual output (VB-Cable / Digital S/PDIF / HDMI) — never NVIDIA Broadcast
    const nonDefault = renders.filter((d) => !d.default && !/nvidia broadcast/i.test(d.name));
    const secondary = nonDefault.find((d) => /cable|virtual|digital|s\/pdif/i.test(d.name)) || nonDefault[0];
    if (secondary) autoInId = secondary.id;
  } else {
    const defCap = captures.find((d) => d.default) || captures[0];
    if (defCap) autoInId = defCap.id;
  }

  inList.forEach((d) => {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.name + (d.default ? " (Default)" : "");
    if (prevIn ? d.id === prevIn : d.id === autoInId) opt.selected = true;
    inSel.appendChild(opt);
  });

  outSel.innerHTML = "";
  const defaultRender = renders.find((d) => d.default) || renders[0];
  renders.forEach((d) => {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.name + (d.default ? " (Default)" : "");
    if (prevOut ? d.id === prevOut : (defaultRender && d.id === defaultRender.id)) opt.selected = true;
    outSel.appendChild(opt);
  });

  updateLiveHint();
}

function updateLiveHint() {
  const mode = document.getElementById("liveMode")?.value || "loopback";
  const inSel = document.getElementById("liveInputDevice");
  const outSel = document.getElementById("liveOutputDevice");
  const hint = document.getElementById("liveInputNameHint");
  const srcNameEl = document.getElementById("liveSourceActiveName");
  const srcSubEl = document.getElementById("liveSourceSub");
  const outNameEl = document.getElementById("liveOutputActiveName");
  const outSubEl = document.getElementById("liveOutputSub");

  const inLabel = inSel?.selectedOptions?.[0]?.textContent?.replace(" (Default)", "") || "No input found";
  const outLabel = outSel?.selectedOptions?.[0]?.textContent?.replace(" (Default)", "") || "Default Headset";

  if (hint) hint.textContent = inLabel;
  if (srcNameEl) srcNameEl.textContent = inLabel;
  if (outNameEl) outNameEl.textContent = outLabel;

  const live = state.status?.liveClarity;
  const connected = Boolean(live?.connected);
  if (srcSubEl) {
    srcSubEl.textContent = connected
      ? (mode === "loopback" ? "Video / System Source · Streaming live" : "Microphone Source · Streaming live")
      : (mode === "loopback" ? "Audio Source · Auto-selected" : "Microphone Source · Ready");
  }
  if (outSubEl) {
    outSubEl.textContent = connected
      ? (live.bypass ? "Headset Output · Playing original" : "Headset Output · Playing enhanced voice")
      : "Headset Output · Auto-selected default";
  }
}

function getSelectedDeviceName(list, id, fallback) {
  if (!id) return fallback;
  const found = (list || []).find((d) => d.id === id);
  return found ? found.name : fallback;
}

function renderAll() {
  const cfg = state.settings;
  const st = state.status;
  if (!cfg || !st) return;

  const isRec = st.state === "recording";
  const isFin = st.state === "finalizing";
  const mon = state.monitors[Number(cfg.monitorId)] || state.monitors[0] || {
    shortName: "Display 1",
    width: 2560,
    height: 1440,
  };
  const clipCount = state.recordings.length;

  // Topbar clips counter
  document.getElementById("topClipsCount").textContent =
    clipCount === 1 ? "1 clip saved" : `${clipCount} clips saved`;

  // Hero header
  const activeNames = [];
  if (cfg.recordScreen) activeNames.push(mon.shortName);
  if (cfg.recordSystemAudio) activeNames.push("System Audio");
  if (cfg.recordMic) activeNames.push("Microphone");

  let sourcesStr = "no sources";
  if (activeNames.length === 1) sourcesStr = activeNames[0];
  else if (activeNames.length === 2) sourcesStr = `${activeNames[0]} and ${activeNames[1]}`;
  else if (activeNames.length === 3) sourcesStr = `${activeNames[0]}, ${activeNames[1]}, and ${activeNames[2]}`;

  const statusPill = document.getElementById("heroStatusPill");
  statusPill.classList.toggle("recording", isRec);

  if (isRec) {
    document.getElementById("heroTitle").textContent = "Recording in Progress";
    document.getElementById("heroStatusText").textContent = `Live · ${formatDuration(st.elapsed)}`;
    document.getElementById("heroSubtitle").textContent =
      `Capturing ${sourcesStr} · ${formatBytes(st.bytes)} written so far.`;
  } else if (isFin) {
    document.getElementById("heroTitle").textContent = "Saving Recording";
    document.getElementById("heroStatusText").textContent = "Finalizing...";
    document.getElementById("heroSubtitle").textContent =
      "Muxing video and audio tracks into your save folder.";
  } else {
    document.getElementById("heroTitle").textContent = "Ready to Record";
    document.getElementById("heroStatusText").textContent = "System Ready";
    document.getElementById("heroSubtitle").textContent =
      `Capturing ${sourcesStr}. Press Start to begin recording.`;
  }

  // Left Cards Active States
  document.getElementById("card-screen").classList.toggle("active", Boolean(cfg.recordScreen));
  document.getElementById("card-system").classList.toggle("active", Boolean(cfg.recordSystemAudio));
  document.getElementById("card-mic").classList.toggle("active", Boolean(cfg.recordMic));

  // Display / Window Card
  const isWinMode = cfg.captureMode === "window";
  const winLabel = cfg.windowTitle || (state.windows?.[0]?.title) || "Select Window";
  document.getElementById("screenTitle").textContent = isWinMode
    ? (winLabel.length > 26 ? winLabel.slice(0, 24) + "…" : winLabel)
    : mon.shortName;
  document.getElementById("screenSub").textContent = cfg.recordScreen
    ? (isWinMode
        ? `Window Capture · ${cfg.fps || 30} fps · ${(cfg.videoFormat || "mp4").toUpperCase()}`
        : `${mon.width} × ${mon.height} · ${cfg.fps || 30} fps · ${(cfg.videoFormat || "mp4").toUpperCase()}`)
    : "Disabled · Click card to enable screen capture";

  // System Audio Card
  const sysM = (st.meters && st.meters.system) || { rms: 0, db: -90, sr: 48000, ch: 2 };
  const sysDevName = getSelectedDeviceName(state.audio.render, cfg.systemDeviceId, "Default Speakers");
  const srKhz = Math.round((sysM.sr || 48000) / 1000);
  const chLabel = sysM.ch === 1 ? "mono" : "stereo";
  document.getElementById("systemSub").textContent = cfg.recordSystemAudio
    ? `${sysDevName} · ${srKhz} kHz ${chLabel}`
    : `${sysDevName} · Disabled`;

  const meterPct = cfg.recordSystemAudio
    ? Math.max(12, Math.min(100, Math.round((sysM.rms || 0) * 320) + 18))
    : 0;
  document.getElementById("meterFillSystem").style.width = `${meterPct}%`;

  // Microphone Card
  const micM = (st.meters && st.meters.mic) || { rms: 0, db: -90, sr: 48000, ch: 1 };
  const micDevName = getSelectedDeviceName(state.audio.capture, cfg.micDeviceId, "Default Microphone");
  const micDb = micM.db <= -75 ? "Listening" : `${micM.db.toFixed(1)} dB`;
  document.getElementById("micSub").textContent = cfg.recordMic
    ? `${micDevName} · ${micDb}`
    : `${micDevName} · Muted`;

  const micToggle = document.getElementById("btnMicToggle");
  micToggle.classList.toggle("on", Boolean(cfg.recordMic));
  micToggle.setAttribute("aria-pressed", String(Boolean(cfg.recordMic)));
  document.getElementById("micSwitchLabel").textContent = cfg.recordMic ? "On" : "Off";

  // Save Location Card
  document.getElementById("saveDirText").textContent = cfg.saveDir || "";
  document.getElementById("setSaveDirDesc").textContent = cfg.saveDir || "";

  // Right Recording Panel
  const panel = document.getElementById("recordPanel");
  panel.classList.toggle("recording", isRec);

  document.getElementById("iconRecDot").classList.toggle("hidden", isRec);
  document.getElementById("iconRecStop").classList.toggle("hidden", !isRec);
  document.getElementById("recordBtnText").textContent = isRec
    ? "Stop Recording"
    : (isFin ? "Saving..." : "Start Recording");
  document.getElementById("btnRecordToggle").setAttribute("aria-pressed", String(isRec));

  // 3-Column Metrics
  if (isRec || isFin) {
    document.getElementById("statVal1").textContent = formatDuration(st.elapsed);
    document.getElementById("statLbl1").textContent = "Elapsed";
    document.getElementById("statVal2").textContent = formatBytes(st.bytes);
    document.getElementById("statLbl2").textContent = "Captured";
  } else {
    document.getElementById("statVal1").textContent = cfg.recordScreen ? String(cfg.fps || 30) : (cfg.audioFormat || "wav").toUpperCase();
    document.getElementById("statLbl1").textContent = cfg.recordScreen ? "FPS" : "Format";
    document.getElementById("statVal2").textContent = cfg.recordScreen ? `${mon.height}p` : `${srKhz} kHz`;
    document.getElementById("statLbl2").textContent = cfg.recordScreen ? "Resolution" : "Sample Rate";
  }

  let modeTop = "Audio Only";
  let modeBot = "WASAPI";
  if (cfg.recordScreen && cfg.recordSystemAudio && cfg.recordMic) {
    modeTop = "Screen +";
    modeBot = "System & Mic";
  } else if (cfg.recordScreen && cfg.recordSystemAudio) {
    modeTop = "Screen +";
    modeBot = "System Audio";
  } else if (cfg.recordScreen && cfg.recordMic) {
    modeTop = "Screen +";
    modeBot = "Microphone";
  } else if (cfg.recordScreen) {
    modeTop = "Screen";
    modeBot = "Video Only";
  } else if (cfg.recordSystemAudio && cfg.recordMic) {
    modeTop = "Dual Audio";
    modeBot = "System & Mic";
  } else if (cfg.recordSystemAudio) {
    modeTop = "Audio";
    modeBot = "System Audio";
  } else if (cfg.recordMic) {
    modeTop = "Audio";
    modeBot = "Microphone";
  } else {
    modeTop = "None";
    modeBot = "Select source";
  }
  document.getElementById("statVal3").textContent = modeTop;
  document.getElementById("statLbl3").textContent = modeBot;

  const enhNote = cfg.realtimeEnhance ? " · Clarity ON" : "";
  document.getElementById("panelFooterText").textContent = isRec
    ? `Shortcut: Ctrl + Space · Recording live${enhNote}`
    : (isFin ? "Finalizing output file..." : `Shortcut: Ctrl + Space · Capture ready${enhNote}`);

  const locateBtn = document.getElementById("btnLocateLast");
  if (!isRec && !isFin && st.lastRecording && st.lastRecording.name) {
    locateBtn.classList.remove("hidden");
  } else {
    locateBtn.classList.add("hidden");
  }

  // Recordings Tab Header
  document.getElementById("libCountText").textContent = clipCount === 1 ? "1 file" : `${clipCount} files`;
  document.getElementById("libFullPath").textContent = cfg.saveDir || "";

  // Independent Live Headset Clarity state
  const live = st.liveClarity;
  if (live) {
    const pill = document.getElementById("liveStatusPill");
    const txt = document.getElementById("liveStatusText");
    const btn = document.getElementById("btnLiveConnect");
    const btnTxt = document.getElementById("liveConnectText");
    const bypassBtn = document.getElementById("btnLiveBypass");
    const livePanel = document.getElementById("livePanel");
    if (livePanel) livePanel.classList.toggle("recording", Boolean(live.connected));
    if (pill && txt && btn && btnTxt) {
      pill.classList.toggle("recording", Boolean(live.connected));
      txt.textContent = live.connected
        ? (live.bypass ? "Connected · Original" : "Connected · Enhanced")
        : "Disconnected";
      btnTxt.textContent = live.connected ? "Disconnect" : "Connect Headset";
    }
    if (bypassBtn) {
      bypassBtn.classList.toggle("hidden", !live.connected);
      bypassBtn.textContent = live.bypass
        ? "Original (Bypass) · Click to Enhance"
        : "Enhanced (ON) · Click for Original";
      bypassBtn.classList.toggle("primary", !live.bypass);
    }
    const fmtDb = (v) => (v == null || v <= -80 ? "-∞ dB" : `${Number(v).toFixed(1)} dB`);
    const inEl = document.getElementById("liveInDb");
    const outEl = document.getElementById("liveOutDb");
    const nrEl = document.getElementById("liveNrDb");
    if (inEl) inEl.textContent = live.connected ? fmtDb(live.inDb) : "-∞ dB";
    if (outEl) outEl.textContent = live.connected ? fmtDb(live.outDb) : "-∞ dB";
    if (nrEl) nrEl.textContent = live.connected ? `-${Number(live.nrDb || 0).toFixed(1)} dB` : "0.0 dB";
    updateLiveHint();
  }
}

function renderRecordings() {
  const list = document.getElementById("recordingsList");
  if (!state.recordings.length) {
    list.innerHTML = `
      <div class="empty-state">
        <h3>No recordings saved yet</h3>
        <p>Start a recording from the Recorder tab, or choose another folder.</p>
      </div>
    `;
    return;
  }

  list.innerHTML = state.recordings
    .map((rec) => {
      const dt = new Date(rec.modified * 1000);
      const dateStr = dt.toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
      const iconSvg =
        rec.kind === "audio"
          ? `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"></path><circle cx="6" cy="18" r="3"></circle><circle cx="18" cy="16" r="3"></circle></svg>`
          : `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polygon points="23 7 16 12 23 17 23 7"></polygon><rect x="1" y="5" width="15" height="14" rx="2" ry="2"></rect></svg>`;

      return `
        <div class="rec-card">
          <div class="icon-tile">
            ${iconSvg}
            <span class="tile-dot" style="background: var(--accent)"></span>
          </div>
          <div class="rec-info">
            <div class="rec-name" title="${escapeHtml(rec.name)}">${escapeHtml(rec.name)}</div>
            <div class="rec-meta">
              <span class="ext-badge">${escapeHtml(rec.ext)}</span>
              <span>${escapeHtml(formatBytes(rec.size))}</span>
              <span>${escapeHtml(dateStr)}</span>
            </div>
          </div>
          <div class="rec-actions">
            <button class="btn-card-action" data-act="play" data-name="${escapeHtml(rec.name)}" data-kind="${escapeHtml(rec.kind)}">Play</button>
            <button class="btn-card-action primary" data-act="enhance" data-name="${escapeHtml(rec.name)}" title="Remove noise & boost clarity (creates enhanced copy)">Enhance</button>
            <button class="btn-card-action" data-act="locate" data-name="${escapeHtml(rec.name)}">Locate</button>
            <button class="btn-card-action" data-act="open" data-name="${escapeHtml(rec.name)}">Open</button>
            <button class="btn-card-action danger" data-act="delete" data-name="${escapeHtml(rec.name)}">Delete</button>
          </div>
        </div>
      `;
    })
    .join("");
}

/* Smooth Animated Glowing Sine Waveform */
function animateWave() {
  const pathMain = document.getElementById("wavePathMain");
  const pathBg = document.getElementById("wavePathBg");
  if (pathMain && pathBg) {
    const cfg = state.settings;
    const st = state.status;
    const sysRms = cfg?.recordSystemAudio ? (st?.meters?.system?.rms || 0) : 0;
    const micRms = cfg?.recordMic ? (st?.meters?.mic?.rms || 0) : 0;
    const isRec = st?.state === "recording";

    const targetEnergy = Math.min(
      1.0,
      Math.max(isRec ? 0.42 : 0.28, Math.max(sysRms, micRms) * 4.8)
    );
    state.smoothEnergy += (targetEnergy - state.smoothEnergy) * 0.14;
    state.wavePhase += isRec ? 0.085 : 0.042;

    const W = 420;
    const midY = 45;
    const maxAmp = 34 * state.smoothEnergy;
    const steps = 84;
    let d = "";

    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      const x = t * W;
      // Gaussian envelope so the wave peaks smoothly in the center like the reference
      const dist = (t - 0.5) * 2;
      const envelope = Math.exp(-dist * dist * 5.2);
      const y =
        midY -
        (Math.sin(t * Math.PI * 6.5 - state.wavePhase) * 0.78 +
          Math.sin(t * Math.PI * 11.0 + state.wavePhase * 1.3) * 0.22) *
          maxAmp *
          envelope;
      d += i === 0 ? `M ${x.toFixed(1)} ${y.toFixed(1)}` : ` L ${x.toFixed(1)} ${y.toFixed(1)}`;
    }

    pathMain.setAttribute("d", d);
    pathBg.setAttribute("d", d);
  }
  requestAnimationFrame(animateWave);
}

async function patchSettings(patch) {
  try {
    const res = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify(patch),
    });
    state.settings = res.settings;
    state.status = res.status;
    state.recordings = res.recordings;
    populateSelects();
    renderAll();
    renderRecordings();
    // Keep standalone app window tightly proportioned with zero unused bottom space
    if (window.outerHeight - window.innerHeight < 90 && (window.outerHeight > 740 || window.outerWidth > 1240)) {
      try { window.resizeTo(1120, 680); } catch {}
    }
  } catch (err) {
    showToast(err.message);
  }
}

async function chooseFolder() {
  try {
    const res = await api("/api/folder/choose", { method: "POST" });
    if (res.changed) {
      state.settings = res.settings;
      state.recordings = res.recordings;
      renderAll();
      renderRecordings();
      showToast("Save folder updated");
    }
  } catch (err) {
    showToast(err.message);
  }
}

async function openFolder() {
  try {
    await api("/api/folder/open", { method: "POST" });
  } catch (err) {
    showToast(err.message);
  }
}

async function toggleRecording() {
  if (state.busy) return;
  const current = state.status?.state || "idle";
  if (current === "finalizing") return;

  state.busy = true;
  try {
    if (current === "idle") {
      state.status = await api("/api/record/start", { method: "POST" });
      showToast("Recording started");
    } else {
      state.status.state = "finalizing";
      renderAll();
      const res = await api("/api/record/stop", { method: "POST" });
      state.status = res.status;
      state.recordings = res.recordings;
      renderRecordings();
      if (res.status.lastRecording) {
        showToast(`Saved ${res.status.lastRecording.name}`);
      } else if (res.status.error) {
        showToast(`Error: ${res.status.error}`);
      }
    }
    renderAll();
  } catch (err) {
    showToast(err.message);
  } finally {
    state.busy = false;
  }
}

function openPreview(name, kind) {
  state.previewFile = name;
  const box = document.getElementById("previewBox");
  const vid = document.getElementById("previewVideo");
  const aud = document.getElementById("previewAudio");
  document.getElementById("previewTitle").textContent = name;

  vid.pause();
  aud.pause();
  vid.removeAttribute("src");
  aud.removeAttribute("src");

  const url = `/api/recordings/${encodeURIComponent(name)}/stream`;
  if (kind === "audio") {
    vid.classList.add("hidden");
    aud.classList.remove("hidden");
    aud.src = url;
    aud.play().catch(() => {});
  } else {
    aud.classList.add("hidden");
    vid.classList.remove("hidden");
    vid.src = url;
    vid.play().catch(() => {});
  }
  box.classList.remove("hidden");
}

function closePreview() {
  const vid = document.getElementById("previewVideo");
  const aud = document.getElementById("previewAudio");
  vid.pause();
  aud.pause();
  vid.removeAttribute("src");
  aud.removeAttribute("src");
  document.getElementById("previewBox").classList.add("hidden");
  state.previewFile = null;
}

async function pollStatus() {
  try {
    const st = await api("/api/status");
    state.status = st;
    if (st.settings) state.settings = st.settings;
    renderAll();
  } catch {
    // ignore transient poll errors
  }
}

async function bootstrap() {
  try {
    const data = await api("/api/bootstrap");
    state.monitors = data.monitors || [];
    state.windows = data.windows || [];
    state.audio = data.audio || { render: [], capture: [] };
    state.status = data.status;
    state.settings = data.status.settings;
    state.recordings = data.recordings || [];
    // Default to dark theme to match the sleek studio design unless user chose light
    applyTheme(state.settings.theme === "light" ? "light" : "dark");
    populateSelects();
    renderAll();
    renderRecordings();
    // Keep standalone app window tightly proportioned with zero unused bottom space
    if (window.outerHeight - window.innerHeight < 90 && (window.outerHeight > 740 || window.outerWidth > 1240)) {
      try { window.resizeTo(1120, 680); } catch {}
    }
  } catch (err) {
    showToast(`Failed to connect: ${err.message}`);
  }
}

function bindEvents() {
  // Tabs
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".nav-tab").forEach((b) => {
        b.classList.toggle("active", b === btn);
        b.setAttribute("aria-selected", String(b === btn));
      });
      document.querySelectorAll(".tab-panel").forEach((p) => {
        p.classList.toggle("active", p.id === `panel-${target}`);
      });
    });
  });

  // Theme segmented toggle
  document.getElementById("btnThemeLight").addEventListener("click", () => {
    applyTheme("light");
    patchSettings({ theme: "light" });
  });
  document.getElementById("btnThemeDark").addEventListener("click", () => {
    applyTheme("dark");
    patchSettings({ theme: "dark" });
  });

  // Folder, Compact Bar (tucks main window into Windows system tray) & Quit actions
  document.getElementById("btnOpenCompactBar").addEventListener("click", async () => {
    try {
      await api("/api/bar/open", { method: "POST" });
      // Close main app window so PulseRec stays tucked inside the Windows tray while Floating Bar is active
      setTimeout(() => window.close(), 150);
    } catch (err) {
      showToast(err.message);
    }
  });
  document.getElementById("btnTopChooseFolder").addEventListener("click", chooseFolder);
  document.getElementById("btnQuitApp").addEventListener("click", async () => {
    try {
      await api("/api/shutdown", { method: "POST" });
    } catch {}
    window.close();
  });
  document.getElementById("btnCardChangeFolder").addEventListener("click", (e) => {
    e.stopPropagation();
    chooseFolder();
  });
  document.getElementById("saveDirText").addEventListener("click", openFolder);
  document.getElementById("btnLibOpenFolder").addEventListener("click", openFolder);
  document.getElementById("btnLibChangeFolder").addEventListener("click", chooseFolder);
  document.getElementById("btnSetOpenFolder").addEventListener("click", openFolder);
  document.getElementById("btnSetChangeFolder").addEventListener("click", chooseFolder);

  // Source toggles
  document.getElementById("card-screen").addEventListener("click", (e) => {
    if (e.target.closest(".chevron-select-wrap, select") || state.status?.state !== "idle") return;
    patchSettings({ recordScreen: !state.settings.recordScreen });
  });
  document.getElementById("card-system").addEventListener("click", (e) => {
    if (e.target.closest("select") || state.status?.state !== "idle") return;
    patchSettings({ recordSystemAudio: !state.settings.recordSystemAudio });
  });
  document.getElementById("card-mic").addEventListener("click", (e) => {
    if (e.target.closest("select") || e.target.closest("#btnMicToggle") || state.status?.state !== "idle") return;
    patchSettings({ recordMic: !state.settings.recordMic });
  });
  document.getElementById("btnMicToggle").addEventListener("click", (e) => {
    e.stopPropagation();
    if (state.status?.state !== "idle") return;
    patchSettings({ recordMic: !state.settings.recordMic });
  });

  // Device & Capture Mode selectors
  document.getElementById("selectCaptureMode").addEventListener("change", async (e) => {
    const mode = e.target.value;
    if (mode === "window") {
      try {
        const d = await api("/api/devices");
        state.windows = d.windows || [];
      } catch {}
      const firstWin = state.settings.windowTitle || state.windows?.[0]?.title || "";
      await patchSettings({ captureMode: "window", windowTitle: firstWin });
    } else {
      await patchSettings({ captureMode: "display" });
    }
    populateSelects();
  });
  document.getElementById("selectMonitor").addEventListener("change", (e) => {
    if (state.settings?.captureMode === "window") {
      patchSettings({ windowTitle: e.target.value });
    } else {
      patchSettings({ monitorId: Number(e.target.value) });
    }
  });
  document.getElementById("selectSystemAudio").addEventListener("change", (e) => {
    patchSettings({ systemDeviceId: e.target.value });
  });
  document.getElementById("selectMic").addEventListener("change", (e) => {
    patchSettings({ micDeviceId: e.target.value });
  });

  // Record button + Ctrl + Space shortcut
  document.getElementById("btnRecordToggle").addEventListener("click", toggleRecording);
  window.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.code === "Space") {
      e.preventDefault();
      toggleRecording();
    }
  });

  // Locate last recording
  document.getElementById("btnLocateLast").addEventListener("click", async () => {
    const last = state.status?.lastRecording;
    if (!last?.name) return;
    try {
      await api("/api/recordings/locate", {
        method: "POST",
        body: JSON.stringify({ name: last.name }),
      });
    } catch (err) {
      showToast(err.message);
    }
  });

  // Drag-and-Drop DeepFilterNet3 File Enhancer
  const dropzone = document.getElementById("enhanceDropzone");
  const fileInput = document.getElementById("enhanceFileInput");
  const pickBtn = document.getElementById("btnPickEnhanceFile");

  async function handleDropEnhanceFile(file) {
    if (!file) return;
    const titleEl = document.getElementById("dropzoneTitle");
    const subEl = document.getElementById("dropzoneSub");
    pickBtn.disabled = true;
    titleEl.textContent = `Enhancing ${file.name}...`;
    subEl.textContent = "Running DeepFilterNet3 AI noise removal & clarity...";
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("strength", state.settings?.enhanceStrength || "medium");
      const res = await api("/api/recordings/upload-enhance", { method: "POST", body: fd });
      state.recordings = res.recordings || [];
      renderRecordings();
      renderAll();
      showToast(`Saved ${res.created?.name || "enhanced file"}`);
    } catch (err) {
      showToast(err.message);
    } finally {
      pickBtn.disabled = false;
      fileInput.value = "";
      titleEl.textContent = "Enhance Any Video or Audio File";
      subEl.textContent = "Drag & drop a noisy file here to clean with DeepFilterNet3 AI";
    }
  }

  pickBtn.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    if (fileInput.files && fileInput.files[0]) handleDropEnhanceFile(fileInput.files[0]);
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    if (e.dataTransfer?.files?.[0]) handleDropEnhanceFile(e.dataTransfer.files[0]);
  });

  // Preview controls
  document.getElementById("btnPreviewClose").addEventListener("click", closePreview);
  document.getElementById("btnPreviewLocate").addEventListener("click", async () => {
    if (!state.previewFile) return;
    await api("/api/recordings/locate", {
      method: "POST",
      body: JSON.stringify({ name: state.previewFile }),
    });
  });

  // Recordings list actions
  document.getElementById("recordingsList").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    const act = btn.dataset.act;
    const name = btn.dataset.name;
    try {
      if (act === "play") {
        openPreview(name, btn.dataset.kind);
      } else if (act === "enhance") {
        const prevText = btn.textContent;
        btn.disabled = true;
        btn.textContent = "Enhancing...";
        showToast(`Denoising & boosting clarity for ${name}...`);
        try {
          const res = await api("/api/recordings/enhance", {
            method: "POST",
            body: JSON.stringify({ name, strength: state.settings?.enhanceStrength || "medium" }),
          });
          state.recordings = res.recordings || [];
          renderRecordings();
          renderAll();
          showToast(`Created ${res.created?.name || "enhanced file"}`);
        } finally {
          btn.disabled = false;
          btn.textContent = prevText;
        }
      } else if (act === "locate") {
        await api("/api/recordings/locate", {
          method: "POST",
          body: JSON.stringify({ name }),
        });
      } else if (act === "open") {
        await api("/api/recordings/open", {
          method: "POST",
          body: JSON.stringify({ name }),
        });
      } else if (act === "delete") {
        const res = await api(`/api/recordings/${encodeURIComponent(name)}`, {
          method: "DELETE",
        });
        if (state.previewFile === name) closePreview();
        state.recordings = res.recordings || [];
        renderRecordings();
        renderAll();
        showToast(`Deleted ${name}`);
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  // Settings tab controls
  document.getElementById("setEncoder").addEventListener("change", (e) => {
    patchSettings({ encoder: e.target.value });
  });
  document.getElementById("setResolution").addEventListener("change", (e) => {
    patchSettings({ resolution: e.target.value });
  });
  document.getElementById("setFps").addEventListener("change", (e) => {
    patchSettings({ fps: Number(e.target.value) });
  });
  document.getElementById("setVideoFormat").addEventListener("change", (e) => {
    patchSettings({ videoFormat: e.target.value });
  });
  document.getElementById("setAudioFormat").addEventListener("change", (e) => {
    patchSettings({ audioFormat: e.target.value });
  });
  document.getElementById("setAudioBitrate").addEventListener("change", (e) => {
    patchSettings({ audioBitrate: e.target.value });
  });
  document.getElementById("setQuality").addEventListener("change", (e) => {
    patchSettings({ quality: e.target.value });
  });
  document.getElementById("setRealtimeEnhance").addEventListener("change", (e) => {
    patchSettings({ realtimeEnhance: e.target.checked });
  });
  document.getElementById("setEnhanceStrength").addEventListener("change", (e) => {
    patchSettings({ enhanceStrength: e.target.value });
  });
  document.getElementById("setDrawMouse").addEventListener("change", (e) => {
    patchSettings({ drawMouse: e.target.checked });
  });

  // Live Headset Clarity controls (completely independent of recording)
  document.getElementById("liveMode").addEventListener("change", () => {
    populateLiveSelects();
  });
  document.getElementById("liveInputDevice").addEventListener("change", updateLiveHint);
  document.getElementById("liveOutputDevice").addEventListener("change", updateLiveHint);
  document.getElementById("btnOpenAudioRouting").addEventListener("click", async () => {
    try {
      await api("/api/live/open-mixer", { method: "POST" });
    } catch (err) {
      showToast(err.message);
    }
  });
  document.getElementById("btnLiveBypass").addEventListener("click", async () => {
    const nextBypass = !Boolean(state.status?.liveClarity?.bypass);
    try {
      const res = await api("/api/live/bypass", {
        method: "POST",
        body: JSON.stringify({ bypass: nextBypass }),
      });
      if (state.status) state.status.liveClarity = res.liveClarity;
      renderAll();
      showToast(nextBypass ? "Switched to Original audio (Bypass)" : "Voice Clarity Enhancement ON");
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("btnLiveConnect").addEventListener("click", async () => {
    const isConnected = Boolean(state.status?.liveClarity?.connected);
    try {
      if (isConnected) {
        const res = await api("/api/live/disconnect", { method: "POST" });
        if (state.status) state.status.liveClarity = res.liveClarity;
        renderAll();
        showToast("Live Headset Clarity disconnected");
      } else {
        const payload = {
          mode: document.getElementById("liveMode").value,
          inDeviceId: document.getElementById("liveInputDevice").value,
          outDeviceId: document.getElementById("liveOutputDevice").value,
          strength: document.getElementById("liveStrength").value,
        };
        const res = await api("/api/live/connect", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        if (state.status) state.status.liveClarity = res.liveClarity;
        renderAll();
        showToast("Live Headset Clarity connected");
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  // Topbar Offline Shield popover toggle
  const shieldBtn = document.getElementById("btnOfflineShield");
  const shieldPop = document.getElementById("offlineShieldPopover");
  if (shieldBtn && shieldPop) {
    shieldBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = shieldPop.classList.contains("hidden");
      shieldPop.classList.toggle("hidden", !willOpen);
      shieldBtn.setAttribute("aria-expanded", String(willOpen));
    });
    document.addEventListener("click", (e) => {
      if (!shieldPop.classList.contains("hidden") && !e.target.closest(".offline-shield-wrap")) {
        shieldPop.classList.add("hidden");
        shieldBtn.setAttribute("aria-expanded", "false");
      }
    });
  }
}

const LOCKED_WIN_W = 1040;
const LOCKED_WIN_H = 585;

function ensureMainWindowSize() {
  try {
    const isStandalone = window.matchMedia && window.matchMedia("(display-mode: standalone)").matches;
    if (isStandalone) {
      window.resizeTo(LOCKED_WIN_W, LOCKED_WIN_H);
    }
  } catch {
    // Ignore when opened as a normal browser tab.
  }
}

// Lock zoom level (block Ctrl+wheel and Ctrl +/-/0) so the scale never drifts
window.addEventListener("wheel", (e) => {
  if (e.ctrlKey) e.preventDefault();
}, { passive: false });

window.addEventListener("keydown", (e) => {
  if (e.ctrlKey && ["+", "-", "=", "_", "0"].includes(e.key)) {
    e.preventDefault();
  }
});

let resizeLockTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeLockTimer);
  resizeLockTimer = setTimeout(ensureMainWindowSize, 120);
});

ensureMainWindowSize();
bindEvents();
bootstrap();
requestAnimationFrame(animateWave);
setInterval(pollStatus, 250);
