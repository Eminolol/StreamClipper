let currentSourceTab = "url";
let currentProject = null;
let currentClip = null;
let pollTimer = null;
let subtitlePresets = {};
let currentSfxEvents = [];
let currentBrollEvents = [];

// OBS Visual Box Drawer State
let obsImg = new Image();
let drawTarget = "facecam"; // facecam | gameplay
let isDragging = false;
let dragStart = null;
let facecamRect = { x: 0.02, y: 0.05, w: 0.28, h: 0.30 };
let gameplayRect = { x: 0.18, y: 0.0, w: 0.64, h: 1.0 };

const $ = (id) => document.getElementById(id);

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    const txt = await res.text();
    throw new Error(txt || res.statusText);
  }
  return res.json();
}

function showView(name) {
  $("viewNew").classList.toggle("hidden", name !== "new");
  $("viewProject").classList.toggle("hidden", name !== "project");
  $("viewEditor").classList.toggle("hidden", name !== "editor");
}

async function init() {
  const health = await api("/api/health");
  updateWatcherBtn(health.watch_obs_running);
  subtitlePresets = await api("/api/subtitle-presets");
  const lm = await api("/api/live-marker/status");
  updateLiveMarkerBtn(lm.active);
  await loadPresets();
  await loadAssets();
  await loadProjects();
  await loadSchedule();
  setupListeners();
}

function updateLiveMarkerBtn(active) {
  $("btnLiveMarker").textContent = `Stream en Vivo (F9): ${active ? "ON" : "OFF"}`;
  $("btnLiveMarker").style.borderColor = active ? "#e74c3c" : "";
  $("btnMarkNow").classList.toggle("hidden", !active);
}

function updateWatcherBtn(running) {
  $("btnWatcher").textContent = `OBS Watch Folder: ${running ? "ON" : "OFF"}`;
  $("btnWatcher").style.borderColor = running ? "#2ecc71" : "";
}

async function loadPresets() {
  const presets = await api("/api/presets");
  const sel = $("selectPreset");
  sel.innerHTML = presets.map((p) => `<option value="${p.id}">${p.name}</option>`).join("");
}

async function loadAssets() {
  const assets = await api("/api/assets");
  $("edMusic").innerHTML = `<option value="">Sin música de fondo</option>` +
    (assets.music || []).map((m) => `<option value="${m}">${m.split("\\").pop()}</option>`).join("");
  $("edSfxSelect").innerHTML = `<option value="">Elige SFX (assets\\sfx\\)</option>` +
    (assets.sfx || []).map((s) => `<option value="${s}">${s.split("\\").pop()}</option>`).join("");
  $("edBrollSelect").innerHTML = `<option value="">Elige B-Roll (assets\\broll\\)</option>` +
    (assets.broll || []).map((b) => `<option value="${b.path}">${b.name}</option>`).join("");
}

async function loadProjects() {
  const projects = await api("/api/projects");
  const el = $("projectList");
  if (!projects.length) {
    el.innerHTML = `<div class="muted">Aún no hay proyectos.</div>`;
    return;
  }
  el.innerHTML = projects.map((p) => `
    <div class="proj-item ${currentProject && currentProject.id === p.id ? "active" : ""}" data-id="${p.id}">
      <div class="p-title">${p.title}</div>
      <div class="p-sub">${p.status} · ${p.progress}% · ${p.game_or_topic || "General"}</div>
    </div>
  `).join("");
  el.querySelectorAll(".proj-item").forEach((item) => {
    item.onclick = () => openProject(item.dataset.id);
  });
}

async function loadSchedule() {
  const items = await api("/api/schedule");
  const el = $("scheduleList");
  if (!items.length) {
    el.innerHTML = `<div class="muted">Sin publicaciones programadas.</div>`;
    return;
  }
  el.innerHTML = items.map((s) => `
    <div class="proj-item">
      <div class="p-title">${s.platform} · ${s.status}</div>
      <div class="p-sub">${s.title}<br/>${s.scheduled_at}</div>
    </div>
  `).join("");
}

async function openProject(projectId) {
  if (pollTimer) clearInterval(pollTimer);
  currentProject = await api(`/api/projects/${projectId}`);
  showView("project");
  renderProjectView();
  await loadProjects();

  if (currentProject.status === "queued" || currentProject.status === "processing") {
    pollTimer = setInterval(async () => {
      currentProject = await api(`/api/projects/${projectId}`);
      renderProjectView();
      if (currentProject.status === "ready" || currentProject.status === "error") {
        clearInterval(pollTimer);
        await loadProjects();
      }
    }, 2500);
  }
}

function renderProjectView() {
  const p = currentProject;
  $("projTitle").textContent = p.title;
  $("projMeta").textContent = `${p.game_or_topic || "General"} · ${Math.round(p.duration_sec || 0)}s · Estado: ${p.status}`;

  const inProgress = p.status === "queued" || p.status === "processing";
  $("progressBox").classList.toggle("hidden", !inProgress);
  $("progressMsg").textContent = p.progress_msg || "Procesando...";
  $("progressPct").textContent = `${p.progress || 0}%`;
  $("progressFill").style.width = `${p.progress || 0}%`;

  // Render Trends
  const tr = p.trend_report || {};
  const yt = (tr.youtube_rising_shorts || []).map((s) =>
    `<li><strong>${s.title}</strong> (${Math.round(s.views_per_day).toLocaleString()} vistas/día)</li>`
  ).join("") || "<li>Sin datos de YouTube aún</li>";
  const gt = (tr.google_rising_queries || []).map((g) =>
    `<li>${g.query} <span class="muted">(${g.growth})</span></li>`
  ).join("") || "<li>Sin datos de Google Trends aún</li>";
  const tags = (tr.suggested_hashtags || []).join(" ");
  $("trendsContent").innerHTML = `
    <div class="trend-box"><h4>YouTube Shorts Crecientes (${tr.primary_query || ""})</h4><ul>${yt}</ul></div>
    <div class="trend-box"><h4>Google Trends en Alza + Hashtags</h4><ul>${gt}</ul><p style="margin-top:8px;color:#2ecc71;">${tags}</p></div>
  `;

  // Render Clips
  const grid = $("clipsGrid");
  if (!p.clips || !p.clips.length) {
    grid.innerHTML = `<div class="muted">${inProgress ? "Generando clips..." : "No se generaron clips."}</div>`;
    return;
  }
  grid.innerHTML = p.clips.map((c) => {
    const hasVideo = c.status === "rendered";
    const mediaHtml = hasVideo
      ? `<video src="/api/clips/${c.id}/video?t=${Date.now()}" controls muted preload="metadata"></video>`
      : `<div class="muted">Sin renderizar (${c.start_sec}s - ${c.end_sec}s)</div>`;
    return `
      <div class="clip-card">
        <div class="clip-top">
          ${mediaHtml}
          <div class="score-pill">${c.virality_score}% Viral</div>
        </div>
        <div class="clip-body">
          <h4>${c.title}</h4>
          <div class="muted">${c.reason}</div>
          <div class="scores-mini">
            <span>Gancho: ${c.hook_score}%</span>
            <span>Emoción: ${c.emotion_score}%</span>
            <span>Tendencia: ${c.trend_alignment_score}%</span>
            <span>Ritmo: ${c.pacing_score}%</span>
          </div>
          <div class="clip-actions">
            <button class="btn btn-primary btn-small" onclick="openEditor('${c.id}')">Editar / Programar</button>
            ${!hasVideo ? `<button class="btn btn-secondary btn-small" onclick="quickRender('${c.id}')">Renderizar GPU</button>` : ""}
            <button class="btn btn-secondary btn-small" onclick="sendFeedback('${c.id}', 1)">👍</button>
            <button class="btn btn-secondary btn-small" onclick="sendFeedback('${c.id}', -1)">👎</button>
          </div>
        </div>
      </div>
    `;
  }).join("");
}

window.quickRender = async (clipId) => {
  await api(`/api/clips/${clipId}/render`, { method: "POST" });
  await openProject(currentProject.id);
};

window.sendFeedback = async (clipId, liked) => {
  await api(`/api/clips/${clipId}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ liked }),
  });
  alert(liked > 0 ? "Guardado en tu memoria de estilo (Me gusta)." : "Guardado en tu memoria de estilo (Descartado).");
};

window.openEditor = (clipId) => {
  const clip = currentProject.clips.find((c) => c.id === clipId);
  if (!clip) return;
  currentClip = clip;
  showView("editor");

  $("edClipTitle").textContent = `${clip.title} (${clip.virality_score}% Viral)`;
  $("edStart").value = clip.start_sec;
  $("edEnd").value = clip.end_sec;
  $("edHookTitle").value = clip.hook_title || "";

  const opts = clip.render_options || {};
  $("edMode").value = opts.mode || "split_screen";
  $("edJumpCuts").checked = !!opts.remove_silences;
  $("edNormAudio").checked = opts.normalize_audio !== false;
  $("edPunchZoom").checked = !!opts.punch_in_zoom;
  $("edSpeakerColors").checked = !!opts.speaker_colors;
  $("edDemucs").checked = !!opts.remove_copyright_music;
  $("edMusic").value = opts.music_path || "";

  const st = opts.subtitle_style || {};
  $("edSubPreset").value = st.preset || "hormozi";
  $("edColorPrimary").value = st.primary_color || "#ffffff";
  $("edColorHighlight").value = st.highlight_color || "#ffd700";

  currentSfxEvents = Array.isArray(opts.sfx_events) ? [...opts.sfx_events] : [];
  currentBrollEvents = Array.isArray(opts.broll_events) ? [...opts.broll_events] : [];
  renderSfxList();
  renderBrollList();
  updateLiveSubtitlePreview(0);

  facecamRect = opts.facecam_rect || { x: 0.02, y: 0.05, w: 0.28, h: 0.30 };
  gameplayRect = opts.gameplay_rect || { x: 0.18, y: 0.0, w: 0.64, h: 1.0 };

  $("edSubtitlesText").value = (clip.subtitles || [])
    .map((w) => `${w.start}-${w.end} | ${w.word}`)
    .join("\n");

  const seoYt = (clip.seo && clip.seo.youtube_shorts) || {};
  $("schedTitle").value = seoYt.title || clip.title;
  $("schedTags").value = seoYt.hashtags || "#Shorts";

  if (clip.status === "rendered") {
    $("edVideo").src = `/api/clips/${clip.id}/video?t=${Date.now()}`;
  } else {
    $("edVideo").removeAttribute("src");
  }

  obsImg = new Image();
  obsImg.onload = drawObsCanvas;
  obsImg.src = `/api/projects/${currentProject.id}/frame?t=${clip.start_sec + 2}`;
};

function drawObsCanvas() {
  const canvas = $("obsCanvas");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (obsImg.complete && obsImg.naturalWidth) {
    ctx.drawImage(obsImg, 0, 0, canvas.width, canvas.height);
  }
  // Draw gameplay rect (blue)
  ctx.strokeStyle = "#3b82f6";
  ctx.lineWidth = 2;
  ctx.strokeRect(
    gameplayRect.x * canvas.width,
    gameplayRect.y * canvas.height,
    gameplayRect.w * canvas.width,
    gameplayRect.h * canvas.height
  );
  // Draw facecam rect (green)
  ctx.strokeStyle = "#2ecc71";
  ctx.lineWidth = 2;
  ctx.strokeRect(
    facecamRect.x * canvas.width,
    facecamRect.y * canvas.height,
    facecamRect.w * canvas.width,
    facecamRect.h * canvas.height
  );
}

function parseSubtitlesTextarea() {
  const lines = $("edSubtitlesText").value.split("\n").map((l) => l.trim()).filter(Boolean);
  const words = [];
  for (const line of lines) {
    const parts = line.split("|");
    if (parts.length < 2) continue;
    const times = parts[0].trim().split("-");
    const s = parseFloat(times[0]) || 0;
    const e = parseFloat(times[1]) || (s + 0.25);
    words.push({ start: s, end: e, word: parts.slice(1).join("|").trim(), speaker: 0 });
  }
  return words;
}

function renderSfxList() {
  const el = $("sfxList");
  if (!currentSfxEvents.length) {
    el.innerHTML = `<span class="muted">Sin SFX añadidos.</span>`;
    return;
  }
  el.innerHTML = currentSfxEvents.map((s, i) => `
    <div class="mini-item">
      <span>${s.time}s · ${s.path.split("\\").pop()}</span>
      <button class="btn btn-small btn-secondary" onclick="removeSfx(${i})">✕</button>
    </div>
  `).join("");
}
window.removeSfx = (i) => { currentSfxEvents.splice(i, 1); renderSfxList(); };

function renderBrollList() {
  const el = $("brollList");
  if (!currentBrollEvents.length) {
    el.innerHTML = `<span class="muted">Sin B-Roll añadido.</span>`;
    return;
  }
  el.innerHTML = currentBrollEvents.map((b, i) => `
    <div class="mini-item">
      <span>${b.start}s–${b.end}s · ${b.path.split("\\").pop()}</span>
      <button class="btn btn-small btn-secondary" onclick="removeBroll(${i})">✕</button>
    </div>
  `).join("");
}
window.removeBroll = (i) => { currentBrollEvents.splice(i, 1); renderBrollList(); };

function updateLiveSubtitlePreview(currentTime) {
  const box = $("liveSubPreview");
  const preset = subtitlePresets[$("edSubPreset").value] || {};
  const primary = $("edColorPrimary").value || preset.primary_color || "#ffffff";
  const highlight = $("edColorHighlight").value || preset.highlight_color || "#ffd700";
  const outline = preset.outline_color || "#000000";
  const upper = preset.uppercase !== false;
  box.style.fontFamily = preset.font || "Arial";
  box.style.color = primary;
  box.style.textShadow = `-2px -2px 0 ${outline}, 2px -2px 0 ${outline}, -2px 2px 0 ${outline}, 2px 2px 0 ${outline}`;
  box.style.bottom = preset.position === "bottom" ? "10%" : "22%";

  const words = parseSubtitlesTextarea();
  if (!words.length) {
    const sample = upper ? "VISTA PREVIA <span style='color:" + highlight + "'>VIRAL</span>" : "Vista previa <span style='color:" + highlight + "'>viral</span>";
    box.innerHTML = sample;
    return;
  }
  let idx = words.findIndex((w) => currentTime >= w.start && currentTime <= w.end);
  if (idx === -1) idx = 0;
  const chunkStart = Math.floor(idx / 3) * 3;
  const chunk = words.slice(chunkStart, chunkStart + 3);
  box.innerHTML = chunk.map((w, j) => {
    const t = upper ? w.word.toUpperCase() : w.word;
    return (chunkStart + j === idx)
      ? `<span style="color:${highlight};font-size:1.12em;">${t}</span>`
      : t;
  }).join(" ");
}

function setupListeners() {
  $("btnNavNew").onclick = () => showView("new");
  $("btnBackProject").onclick = () => openProject(currentProject.id);

  $("btnLiveMarker").onclick = async () => {
    const res = await api("/api/live-marker/toggle", { method: "POST" });
    updateLiveMarkerBtn(res.active);
    if (res.active) alert("Sesión en vivo iniciada. Pulsa F9 en cualquier momento (incluso jugando) para marcar un clip.");
  };

  $("btnMarkNow").onclick = async () => {
    const m = await api("/api/live-marker/mark", { method: "POST" });
    alert(`Momento marcado en ${m.offset_sec}s (${m.session_name}).`);
  };

  $("edSubPreset").onchange = () => {
    const p = subtitlePresets[$("edSubPreset").value];
    if (p) {
      $("edColorPrimary").value = p.primary_color;
      $("edColorHighlight").value = p.highlight_color;
    }
    updateLiveSubtitlePreview($("edVideo").currentTime || 0);
  };
  $("edColorPrimary").oninput = () => updateLiveSubtitlePreview($("edVideo").currentTime || 0);
  $("edColorHighlight").oninput = () => updateLiveSubtitlePreview($("edVideo").currentTime || 0);
  $("edVideo").ontimeupdate = () => updateLiveSubtitlePreview($("edVideo").currentTime || 0);

  $("btnAddSfx").onclick = () => {
    const path = $("edSfxSelect").value;
    const t = parseFloat($("edSfxTime").value);
    if (!path || Number.isNaN(t)) return alert("Elige un archivo SFX y el segundo.");
    currentSfxEvents.push({ time: t, path, volume: 0.9 });
    renderSfxList();
  };

  $("btnSuggestSfx").onclick = async () => {
    if (!currentClip) return;
    const res = await api(`/api/clips/${currentClip.id}/suggest-sfx`);
    const s = res.suggestions || [];
    if (!s.length) return alert("No se detectaron picos de audio fuertes dentro de este clip.");
    $("edSfxTime").value = s[0].time;
    alert("Segundos sugeridos por picos de audio: " + s.map((x) => `${x.time}s`).join(", "));
  };

  $("btnAddBroll").onclick = () => {
    const path = $("edBrollSelect").value;
    const parts = ($("edBrollRange").value || "").split("-");
    const s = parseFloat(parts[0]);
    const e = parseFloat(parts[1]);
    if (!path || Number.isNaN(s) || Number.isNaN(e) || e <= s) return alert("Elige B-Roll y rango válido (ej. 4-7).");
    currentBrollEvents.push({ start: s, end: e, path });
    renderBrollList();
  };

  $("btnPexelsSearch").onclick = async () => {
    const q = prompt("¿Qué B-Roll quieres buscar en Pexels? (en inglés da más resultados, ej: gaming neon)");
    if (!q) return;
    try {
      const res = await api(`/api/broll/search?q=${encodeURIComponent(q)}`);
      if (!res.results.length) return alert("Sin resultados en Pexels.");
      const first = res.results[0];
      const dl = await api(`/api/broll/download?url=${encodeURIComponent(first.download_url)}&label=${encodeURIComponent(q)}`, { method: "POST" });
      await loadAssets();
      $("edBrollSelect").value = dl.path;
      alert(`B-Roll descargado en F:\\gemini\\stream-clipper\\assets\\broll\\${dl.name}`);
    } catch (err) {
      alert(err.message);
    }
  };

  $("btnDubEn").onclick = async () => {
    if (!currentClip) return;
    $("btnDubEn").textContent = "Doblando...";
    try {
      const res = await api(`/api/clips/${currentClip.id}/dub`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target_lang: "English" }),
      });
      $("edSubtitlesText").value = (res.translated_subtitles || []).map((w) => `${w.start}-${w.end} | ${w.word}`).join("\n");
      alert(`Doblaje generado en local (motor: ${res.engine}). Pulsa 'Guardar y Re-Renderizar GPU' para aplicarlo al video.`);
    } catch (err) {
      alert("Error doblaje: " + err.message);
    } finally {
      $("btnDubEn").textContent = "Doblar Voz EN";
    }
  };

  $("btnWatcher").onclick = async () => {
    const res = await api("/api/watcher/toggle", { method: "POST" });
    updateWatcherBtn(res.watch_obs_running);
  };

  document.querySelectorAll(".tab").forEach((t) => {
    t.onclick = () => {
      document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
      t.classList.add("active");
      currentSourceTab = t.dataset.src;
      $("fieldUrl").classList.toggle("hidden", currentSourceTab !== "url");
      $("fieldFile").classList.toggle("hidden", currentSourceTab !== "file");
      $("fieldUpload").classList.toggle("hidden", currentSourceTab !== "upload");
    };
  });

  $("newProjectForm").onsubmit = async (e) => {
    e.preventDefault();
    const topic = $("inputTopic").value.trim();
    const preset_id = $("selectPreset").value;
    const language = $("selectLang").value;
    const max_clips = parseInt($("inputMaxClips").value, 10) || 5;
    const ollama_model = $("selectOllama").value;
    const enable_visual_signals = $("chkVisual").checked;

    if (currentSourceTab === "upload") {
      const f = $("inputFileUpload").files[0];
      if (!f) return alert("Selecciona un archivo de video.");
      const fd = new FormData();
      fd.append("file", f);
      fd.append("title", f.name);
      fd.append("game_or_topic", topic);
      fd.append("language", language);
      fd.append("preset_id", preset_id);
      fd.append("max_clips", String(max_clips));
      fd.append("ollama_model", ollama_model);
      const res = await api("/api/projects/upload", { method: "POST", body: fd });
      await openProject(res.id);
    } else {
      const source_value = currentSourceTab === "url" ? $("inputUrl").value.trim() : $("inputFilePath").value.trim();
      if (!source_value) return alert("Ingresa una URL o ruta de archivo.");
      const res = await api("/api/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_type: currentSourceTab,
          source_value,
          game_or_topic: topic,
          language,
          preset_id,
          max_clips,
          ollama_model,
          enable_visual_signals,
        }),
      });
      await openProject(res.id);
    }
  };

  // OBS Canvas dragging
  $("btnDrawFace").onclick = () => { drawTarget = "facecam"; };
  $("btnDrawGame").onclick = () => { drawTarget = "gameplay"; };
  const canvas = $("obsCanvas");
  canvas.onmousedown = (e) => {
    const r = canvas.getBoundingClientRect();
    isDragging = true;
    dragStart = { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
  };
  canvas.onmousemove = (e) => {
    if (!isDragging || !dragStart) return;
    const r = canvas.getBoundingClientRect();
    const cx = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
    const cy = Math.max(0, Math.min(1, (e.clientY - r.top) / r.height));
    const rect = {
      x: Math.min(dragStart.x, cx),
      y: Math.min(dragStart.y, cy),
      w: Math.max(0.05, Math.abs(cx - dragStart.x)),
      h: Math.max(0.05, Math.abs(cy - dragStart.y)),
    };
    if (drawTarget === "facecam") facecamRect = rect;
    else gameplayRect = rect;
    drawObsCanvas();
  };
  window.addEventListener("mouseup", () => { isDragging = false; });

  $("btnSavePreset").onclick = async () => {
    const name = prompt("Nombre para este Preset de OBS:");
    if (!name) return;
    await api("/api/presets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        mode: $("edMode").value,
        facecam_rect: facecamRect,
        gameplay_rect: gameplayRect,
        subtitle_style: {
          primary_color: $("edColorPrimary").value,
          highlight_color: $("edColorHighlight").value,
        },
      }),
    });
    await loadPresets();
    alert("Preset de OBS guardado.");
  };

  $("btnSaveRender").onclick = async () => {
    if (!currentClip) return;
    $("btnSaveRender").textContent = "Renderizando en GPU...";
    try {
      await api(`/api/clips/${currentClip.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          hook_title: $("edHookTitle").value,
          start_sec: parseFloat($("edStart").value),
          end_sec: parseFloat($("edEnd").value),
          subtitles: parseSubtitlesTextarea(),
          render_options: {
            mode: $("edMode").value,
            facecam_rect: facecamRect,
            gameplay_rect: gameplayRect,
            remove_silences: $("edJumpCuts").checked,
            normalize_audio: $("edNormAudio").checked,
            punch_in_zoom: $("edPunchZoom").checked,
            speaker_colors: $("edSpeakerColors").checked,
            remove_copyright_music: $("edDemucs").checked,
            music_path: $("edMusic").value,
            sfx_events: currentSfxEvents,
            broll_events: currentBrollEvents,
            dub_audio_path: (currentClip.render_options || {}).dub_audio_path || "",
            subtitle_style: {
              preset: $("edSubPreset").value,
              primary_color: $("edColorPrimary").value,
              highlight_color: $("edColorHighlight").value,
            },
          },
        }),
      });
      await api(`/api/clips/${currentClip.id}/render`, { method: "POST" });
      $("edVideo").src = `/api/clips/${currentClip.id}/video?t=${Date.now()}`;
      alert("Clip re-renderizado con éxito.");
    } catch (err) {
      alert("Error: " + err.message);
    } finally {
      $("btnSaveRender").textContent = "Guardar y Re-Renderizar GPU";
    }
  };

  $("btnTranslateEn").onclick = async () => {
    if (!currentClip) return;
    const res = await api(`/api/clips/${currentClip.id}/translate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target_lang: "English" }),
    });
    $("edSubtitlesText").value = (res.subtitles || [])
      .map((w) => `${w.start}-${w.end} | ${w.word}`)
      .join("\n");
    alert("Subtítulos traducidos. Pulsa 'Guardar y Re-Renderizar GPU' para aplicarlos.");
  };

  $("btnScheduleClip").onclick = async () => {
    if (!currentClip) return;
    const dt = $("schedDate").value;
    if (!dt) return alert("Selecciona fecha y hora.");
    const iso = new Date(dt).toISOString();
    await api("/api/schedule", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        clip_id: currentClip.id,
        platform: $("schedPlatform").value,
        scheduled_at: iso,
        title: $("schedTitle").value,
        hashtags: $("schedTags").value,
      }),
    });
    await loadSchedule();
    alert("Añadido a la cola de publicación.");
  };

  $("btnRunSchedule").onclick = async () => {
    const res = await api("/api/schedule/run-now", { method: "POST" });
    await loadSchedule();
    alert(`Elementos procesados: ${(res.processed || []).length}`);
  };

  $("btnCompile169").onclick = async () => {
    if (!currentProject || !currentProject.clips.length) return;
    const ids = currentProject.clips.map((c) => c.id);
    const res = await api(`/api/projects/${currentProject.id}/compilation`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ clip_ids: ids }),
    });
    alert(`Compilación 16:9 creada en:\n${res.output_path}\n\nCapítulos YouTube:\n${res.chapters}`);
  };
}

init();
