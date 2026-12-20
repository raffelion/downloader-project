const CLIENT_PLATFORMS = [
  { id: "youtube", name: "YouTube", hosts: ["youtube.com", "youtu.be", "music.youtube.com"] },
  { id: "tiktok", name: "TikTok", hosts: ["tiktok.com", "vt.tiktok.com", "vm.tiktok.com"] },
  { id: "instagram", name: "Instagram", hosts: ["instagram.com", "instagr.am"] },
  { id: "twitter", name: "X (Twitter)", hosts: ["twitter.com", "x.com", "t.co"] },
  { id: "facebook", name: "Facebook", hosts: ["facebook.com", "fb.watch", "fb.com"] },
  { id: "soundcloud", name: "SoundCloud", hosts: ["soundcloud.com", "on.soundcloud.com"] },
  { id: "vimeo", name: "Vimeo", hosts: ["vimeo.com"] },
  { id: "twitch", name: "Twitch", hosts: ["twitch.tv", "clips.twitch.tv"] },
  { id: "reddit", name: "Reddit", hosts: ["reddit.com", "redd.it"] },
  { id: "bilibili", name: "Bilibili", hosts: ["bilibili.com", "b23.tv"] },
];

const els = {
  serverStatus: document.getElementById("server-status"),
  inspectForm: document.getElementById("inspect-form"),
  urlInput: document.getElementById("url-input"),
  liveBadge: document.getElementById("live-platform-badge"),
  livePlatformName: document.getElementById("live-platform-name"),
  pasteBtn: document.getElementById("paste-btn"),
  clearBtn: document.getElementById("clear-btn"),
  inspectBtn: document.getElementById("inspect-btn"),
  inspectSpinner: document.getElementById("inspect-spinner"),
  errorBanner: document.getElementById("error-banner"),
  errorText: document.getElementById("error-text"),
  skeletonCard: document.getElementById("skeleton-card"),
  resultCard: document.getElementById("result-card"),
  mediaThumb: document.getElementById("media-thumb"),
  mediaDuration: document.getElementById("media-duration"),
  platformPill: document.getElementById("result-platform-pill"),
  mediaUploader: document.getElementById("media-uploader"),
  mediaTitle: document.getElementById("media-title"),
  tabMp4: document.getElementById("tab-mp4"),
  tabMp3: document.getElementById("tab-mp3"),
  qualityHeading: document.getElementById("quality-heading"),
  qualityHint: document.getElementById("quality-hint"),
  qualityGrid: document.getElementById("quality-grid"),
  startDownloadBtn: document.getElementById("start-download-btn"),
  downloadBtnText: document.getElementById("download-btn-text"),
  progressPanel: document.getElementById("progress-panel"),
  progressDot: document.getElementById("progress-dot"),
  progressStageText: document.getElementById("progress-stage-text"),
  progressPercent: document.getElementById("progress-percent"),
  progressTrack: document.getElementById("progress-track"),
  progressFill: document.getElementById("progress-fill"),
  statSize: document.getElementById("stat-size"),
  statSpeed: document.getElementById("stat-speed"),
  statEta: document.getElementById("stat-eta"),
  completedBox: document.getElementById("completed-box"),
  completedFilename: document.getElementById("completed-filename"),
  completedFilesize: document.getElementById("completed-filesize"),
  manualSaveLink: document.getElementById("manual-save-link"),
};

let currentMedia = null;
let selectedFormat = "mp4";
let selectedQuality = "720";
let activeEventSource = null;

function detectPlatformFromUrl(rawUrl) {
  try {
    const parsed = new URL(rawUrl.trim());
    const host = parsed.hostname.toLowerCase().replace(/^www\./, "");
    for (const p of CLIENT_PLATFORMS) {
      if (p.hosts.some((h) => host === h || host.endsWith(`.${h}`))) {
        return p;
      }
    }
    return { id: "web", name: host };
  } catch {
    return null;
  }
}

function showError(message) {
  els.errorText.textContent = message;
  els.errorBanner.classList.remove("hidden");
}

function hideError() {
  els.errorBanner.classList.add("hidden");
  els.errorText.textContent = "";
}

function updateLiveBadge() {
  const val = els.urlInput.value.trim();
  els.clearBtn.classList.toggle("hidden", val.length === 0);

  const detected = detectPlatformFromUrl(val);
  if (detected) {
    els.livePlatformName.textContent = detected.name;
    els.liveBadge.classList.remove("hidden");
  } else {
    els.liveBadge.classList.add("hidden");
  }
}

function setInspectLoading(loading) {
  els.inspectBtn.disabled = loading;
  els.inspectSpinner.classList.toggle("hidden", !loading);
  els.inspectBtn.querySelector(".btn-label").textContent = loading ? "Menganalisis..." : "Analisis Link";
  els.skeletonCard.classList.toggle("hidden", !loading);
  if (loading) {
    els.resultCard.classList.add("hidden");
    hideError();
  }
}

function closeActiveStream() {
  if (activeEventSource) {
    activeEventSource.close();
    activeEventSource = null;
  }
}

function resetProgressUI() {
  closeActiveStream();
  els.progressPanel.classList.add("hidden");
  els.completedBox.classList.add("hidden");
  els.progressDot.className = "pulse-dot";
  els.progressFill.style.width = "0%";
  els.progressPercent.textContent = "0%";
  els.progressTrack.setAttribute("aria-valuenow", "0");
  els.statSize.textContent = "Ukuran: —";
  els.statSpeed.textContent = "Kecepatan: —";
  els.statEta.textContent = "Sisa waktu: —";
}

function renderQualityOptions() {
  if (!currentMedia) return;

  const isMp4 = selectedFormat === "mp4";
  const options = isMp4 ? currentMedia.mp4_options : currentMedia.mp3_options;

  els.tabMp4.classList.toggle("active", isMp4);
  els.tabMp4.setAttribute("aria-selected", String(isMp4));
  els.tabMp3.classList.toggle("active", !isMp4);
  els.tabMp3.setAttribute("aria-selected", String(!isMp4));

  els.qualityHeading.textContent = isMp4
    ? "Pilih Resolusi Video (MP4)"
    : "Pilih Kualitas Audio (MP3)";
  els.qualityHint.textContent = isMp4
    ? "Video & audio digabungkan otomatis menjadi MP4"
    : "Diekstrak dan dikonversi ke MP3 dengan FFmpeg";

  els.qualityGrid.innerHTML = "";

  if (!options || options.length === 0) {
    els.qualityGrid.innerHTML = `<p style="color: var(--text-muted); font-size: 0.88rem; margin: 0;">Tidak ada opsi tersedia untuk format ini.</p>`;
    els.startDownloadBtn.disabled = true;
    return;
  }

  // Ensure selectedQuality exists in current options
  if (!options.some((opt) => opt.quality === selectedQuality)) {
    if (isMp4) {
      const preferred = options.find((o) => o.width === 1920 && o.height === 1080)
        || options.find((o) => o.width === 1280 && o.height === 720) || options[0];
      selectedQuality = preferred.quality;
    } else {
      selectedQuality = "192";
    }
  }

  for (const opt of options) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `quality-option${opt.quality === selectedQuality ? " selected" : ""}`;
    btn.setAttribute("aria-pressed", String(opt.quality === selectedQuality));

    const badgeText = isMp4
      ? opt.fps
        ? `${opt.fps}fps`
        : "MP4"
      : "MP3";
    const sizeText = opt.estimated_size ? `Est. ${opt.estimated_size}` : "Ukuran otomatis";

    const main = document.createElement("span");
    main.className = "quality-main";
    const label = document.createElement("span");
    label.textContent = opt.label;
    const badge = document.createElement("span");
    badge.className = "quality-badge";
    badge.textContent = badgeText;
    main.append(label, badge);
    const sub = document.createElement("span");
    sub.className = "quality-sub";
    sub.textContent = sizeText;
    btn.append(main, sub);

    btn.addEventListener("click", () => {
      selectedQuality = opt.quality;
      renderQualityOptions();
    });

    els.qualityGrid.appendChild(btn);
  }

  updateDownloadButtonText();
}

function updateDownloadButtonText() {
  if (!currentMedia) return;
  if (selectedFormat === "mp4") {
    const label = currentMedia.mp4_options?.find((o) => o.quality === selectedQuality)?.label || "Terbaik";
    els.downloadBtnText.textContent = `Download MP4 (${label})`;
  } else {
    els.downloadBtnText.textContent = `Download MP3 (${selectedQuality} kbps)`;
  }
  els.startDownloadBtn.disabled = false;
}

function renderMediaResult(data) {
  currentMedia = data;
  resetProgressUI();

  els.mediaTitle.textContent = data.title;
  els.mediaUploader.textContent = data.uploader || "";
  els.mediaDuration.textContent = data.duration_formatted || "—";

  els.platformPill.textContent = data.platform.name;
  els.platformPill.setAttribute("data-platform", data.platform.id);

  if (data.thumbnail) {
    els.mediaThumb.src = data.thumbnail;
    els.mediaThumb.onerror = () => {
      els.mediaThumb.removeAttribute("src");
    };
  } else {
    els.mediaThumb.removeAttribute("src");
  }

  els.tabMp4.disabled = !data.has_video;
  selectedFormat = data.has_video ? "mp4" : "mp3";
  selectedQuality = data.has_video ? "" : "192";

  renderQualityOptions();
  els.resultCard.classList.remove("hidden");
}

async function inspectUrl(rawUrl) {
  const url = rawUrl.trim();
  if (!url) {
    showError("Masukkan link video atau musik terlebih dahulu.");
    return;
  }

  resetProgressUI();
  setInspectLoading(true);

  try {
    const response = await fetch("/api/inspect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });

    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || "Gagal menganalisis link.");
    }

    renderMediaResult(data);
  } catch (err) {
    showError(err.message || "Terjadi kesalahan saat menganalisis link.");
  } finally {
    setInspectLoading(false);
  }
}

async function startDownload() {
  if (!currentMedia) return;
  hideError();
  resetProgressUI();

  els.startDownloadBtn.disabled = true;
  els.downloadBtnText.textContent = "Memproses...";
  els.progressPanel.classList.remove("hidden");
  els.progressStageText.textContent = "Memulai proses unduhan...";

  try {
    const response = await fetch("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: currentMedia.url,
        format_type: selectedFormat,
        quality: selectedQuality,
      }),
    });

    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || "Gagal memulai proses download.");
    }

    listenProgress(data.job_id);
  } catch (err) {
    els.progressDot.className = "pulse-dot error";
    els.progressStageText.textContent = "Gagal memulai unduhan";
    showError(err.message);
    updateDownloadButtonText();
  }
}

function listenProgress(jobId) {
  closeActiveStream();
  const es = new EventSource(`/api/progress/${jobId}`);
  activeEventSource = es;

  es.onmessage = (event) => {
    const state = JSON.parse(event.data);
    const pct = Math.max(0, Math.min(100, Number(state.percent || 0)));

    els.progressStageText.textContent = state.stage_label || "Memproses...";
    els.progressPercent.textContent = `${pct.toFixed(pct % 1 === 0 ? 0 : 1)}%`;
    els.progressFill.style.width = `${pct}%`;
    els.progressTrack.setAttribute("aria-valuenow", String(Math.round(pct)));

    if (state.downloaded || state.total) {
      els.statSize.textContent = `Ukuran: ${state.downloaded || "?"} / ${state.total || "?"}`;
    }
    els.statSpeed.textContent = `Kecepatan: ${state.speed || "—"}`;
    els.statEta.textContent = `Sisa waktu: ${state.eta || "—"}`;

    if (state.status === "completed") {
      es.close();
      activeEventSource = null;
      els.progressDot.className = "pulse-dot done";
      els.completedFilename.textContent = state.filename || `media.${selectedFormat}`;
      els.completedFilesize.textContent = state.file_size
        ? `Ukuran akhir: ${state.file_size}`
        : "Unduhan selesai";

      const fileUrl = `/api/file/${jobId}`;
      els.manualSaveLink.href = fileUrl;
      els.manualSaveLink.setAttribute("download", state.filename || "");
      els.completedBox.classList.remove("hidden");

      // Trigger automatic browser download
      const a = document.createElement("a");
      a.href = fileUrl;
      a.download = state.filename || "";
      document.body.appendChild(a);
      a.click();
      a.remove();

      updateDownloadButtonText();
    } else if (state.status === "error") {
      es.close();
      activeEventSource = null;
      els.progressDot.className = "pulse-dot error";
      showError(state.error || "Terjadi kesalahan saat mengunduh atau mengonversi file.");
      updateDownloadButtonText();
    }
  };

  es.onerror = () => {
    if (activeEventSource) {
      es.close();
      activeEventSource = null;
      els.progressDot.className = "pulse-dot error";
      els.progressStageText.textContent = "Koneksi progres terputus";
      updateDownloadButtonText();
    }
  };
}

// Event Listeners
els.urlInput.addEventListener("input", () => {
  hideError();
  updateLiveBadge();
});

els.urlInput.addEventListener("paste", () => {
  setTimeout(() => {
    updateLiveBadge();
    const val = els.urlInput.value.trim();
    if (detectPlatformFromUrl(val)) {
      inspectUrl(val);
    }
  }, 30);
});

els.pasteBtn.addEventListener("click", async () => {
  try {
    const text = await navigator.clipboard.readText();
    if (text) {
      els.urlInput.value = text.trim();
      updateLiveBadge();
      inspectUrl(text.trim());
    }
  } catch {
    showError("Izin clipboard ditolak browser. Silakan tempel manual dengan Ctrl+V.");
  }
});

els.clearBtn.addEventListener("click", () => {
  els.urlInput.value = "";
  updateLiveBadge();
  hideError();
  els.resultCard.classList.add("hidden");
  resetProgressUI();
  els.urlInput.focus();
});

els.inspectForm.addEventListener("submit", (e) => {
  e.preventDefault();
  inspectUrl(els.urlInput.value);
});

els.tabMp4.addEventListener("click", () => {
  if (els.tabMp4.disabled) return;
  selectedFormat = "mp4";
  renderQualityOptions();
});

els.tabMp3.addEventListener("click", () => {
  selectedFormat = "mp3";
  renderQualityOptions();
});

els.startDownloadBtn.addEventListener("click", startDownload);

// Health check
fetch("/api/health")
  .then((res) => res.json())
  .then((data) => {
    if (data.status === "ok") {
      els.serverStatus.querySelector("span:last-child").textContent = "Ready 24/7";
    }
  })
  .catch(() => {
    els.serverStatus.classList.add("offline");
    els.serverStatus.querySelector("span:last-child").textContent = "Server Offline";
  });
