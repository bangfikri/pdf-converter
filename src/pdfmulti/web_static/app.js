(() => {
  const $ = (id) => document.getElementById(id);

  let selectedPdfs = [];
  let selectedCover = null;
  let coverObjectUrl = null;
  let currentJobId = null;
  let pollTimer = null;
  let deferredInstallPrompt = null;
  const ACTIVE_JOB_STORAGE_KEY = "pdf2ebook_active_job_id";

  const saveActiveJobId = (jobId) => {
    try {
      if (jobId) localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, jobId);
      else localStorage.removeItem(ACTIVE_JOB_STORAGE_KEY);
    } catch {}
  };

  const getSavedActiveJobId = () => {
    try {
      return localStorage.getItem(ACTIVE_JOB_STORAGE_KEY) || null;
    } catch {
      return null;
    }
  };

  const formatDuration = (seconds) => {
    if (typeof seconds !== "number" || !isFinite(seconds) || seconds < 0) return "-";
    if (seconds < 60) return `${seconds.toFixed(1)} dtk`;
    const total = Math.round(seconds);
    const hrs = Math.floor(total / 3600);
    const mins = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (hrs > 0) return `${hrs} jam ${mins} mnt ${secs} dtk`;
    return `${mins} mnt ${secs} dtk`;
  };

  const formatTtl = (seconds) => {
    if (typeof seconds !== "number" || !isFinite(seconds)) return "";
    if (seconds <= 0) return "segera dihapus";
    const mins = Math.ceil(seconds / 60);
    if (mins >= 60) {
      const h = Math.floor(mins / 60);
      const m = mins % 60;
      return m > 0 ? `sisa ${h}j ${m}m` : `sisa ${h}j`;
    }
    return `sisa ${mins} mnt`;
  };

  const formatTimestamp = (ts) => {
    if (!ts) return "-";
    try {
      return new Date(ts * 1000).toLocaleString("id-ID", {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return "-";
    }
  };

  const formatBytes = (bytes) => {
    if (!bytes || bytes <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
    return `${(bytes / Math.pow(1024, idx)).toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
  };

  const showToast = (msg) => {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.add("hidden"), 3000);
  };

  // Register PWA Service Worker
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    $("installBtn").classList.remove("hidden");
  });

  $("installBtn").addEventListener("click", async () => {
    if (!deferredInstallPrompt) return;
    deferredInstallPrompt.prompt();
    await deferredInstallPrompt.userChoice;
    deferredInstallPrompt = null;
    $("installBtn").classList.add("hidden");
  });

  // Dependency status & defaults
  async function loadHealth() {
    try {
      const res = await fetch("/api/health");
      if (!res.ok) throw new Error("Gagal memuat status server");
      const data = await res.json();
      const deps = data.dependencies || {};
      const items = [
        { label: `PDF (${data.pdf_backend || "-"})`, ok: deps.pdf_backend },
        { label: "Tesseract OCR", ok: deps.tesseract_ocr },
        { label: "Calibre (AZW3)", ok: deps.calibre_ebook_convert },
        { label: "EPUBCheck", ok: deps.epubcheck },
        { label: "LZ4 (XTCZ)", ok: deps.lz4 },
      ];
      $("depPills").innerHTML = items
        .map((it) => `<span class="pill ${it.ok ? "ok" : "warn"}">${it.ok ? "✓" : "!"} ${escapeHtml(it.label)}</span>`)
        .join("");
      applyDefaults(data.defaults || {});
      resetSection3Form();
    } catch {
      $("depPills").innerHTML = `<span class="pill warn">Server lokal tidak merespons status dependensi</span>`;
    }
  }

  function applyDefaults(d) {
    if (typeof d.remove_blank_pages === "boolean") $("removeBlankPages").checked = d.remove_blank_pages;
    if (typeof d.preserve_display_pages_as_image === "boolean") $("preserveDisplayPages").checked = d.preserve_display_pages_as_image;
    if (typeof d.non_latin_as_image === "boolean") $("nonLatinAsImage").checked = d.non_latin_as_image;
    if (typeof d.center_align_as_image === "boolean") $("centerAlignAsImage").checked = d.center_align_as_image;
    if (typeof d.format_dialogue === "boolean") $("formatDialogue").checked = d.format_dialogue;
    if (typeof d.preserve_font_styles === "boolean") $("preserveFontStyles").checked = d.preserve_font_styles;
    if (typeof d.toc_from_metadata_only === "boolean") $("tocMetadataOnly").checked = d.toc_from_metadata_only;
    if (typeof d.remove_page_numbers === "boolean") $("removePageNumbers").checked = d.remove_page_numbers;
    if (typeof d.separate_footnotes === "boolean") $("separateFootnotes").checked = d.separate_footnotes;
    if (typeof d.cover_from_first_page === "boolean") $("coverFromFirstPage").checked = d.cover_from_first_page;
    if (typeof d.ocr_enabled === "boolean") $("ocrEnabled").checked = d.ocr_enabled;
    if (typeof d.extract_images === "boolean") $("extractImages").checked = d.extract_images;
    if (typeof d.continuous_flow === "boolean") $("continuousFlow").checked = d.continuous_flow;
    if (typeof d.mask_embedded_images === "boolean") $("maskEmbeddedImages").checked = d.mask_embedded_images;
    if (typeof d.filter_diagram_noise === "boolean") $("filterDiagramNoise").checked = d.filter_diagram_noise;
    if (typeof d.optimize_images === "boolean") $("optimizeImages").checked = d.optimize_images;
    if (d.footnote_font_ratio) {
      $("footnoteRatio").value = d.footnote_font_ratio;
      $("footnoteRatioVal").textContent = `${Math.round(d.footnote_font_ratio * 100)}%`;
    }
    if (d.image_quality) {
      $("imageQuality").value = d.image_quality;
      $("imageQualityVal").textContent = String(d.image_quality);
    }
    if (d.display_page_dpi) $("displayPageDpi").value = d.display_page_dpi;
    if (d.display_page_font_ratio) $("displayFontRatio").value = d.display_page_font_ratio;
    if (d.ocr_dpi) $("ocrDpi").value = d.ocr_dpi;
    if (typeof d.min_ocr_confidence === "number") $("minOcrConfidence").value = d.min_ocr_confidence;
  }

  // Range sliders live feedback
  $("footnoteRatio").addEventListener("input", (e) => {
    $("footnoteRatioVal").textContent = `${Math.round(parseFloat(e.target.value) * 100)}%`;
  });
  $("imageQuality").addEventListener("input", (e) => {
    $("imageQualityVal").textContent = e.target.value;
  });

  // Format tiles styling
  function syncFormatTiles() {
    document.querySelectorAll(".format-tile").forEach((tile) => {
      const cb = tile.querySelector("input");
      tile.classList.toggle("selected", cb.checked);
    });
    updateCtaState();
  }
  document.querySelectorAll('input[name="formats"]').forEach((cb) => {
    cb.addEventListener("change", syncFormatTiles);
  });
  $("selectAllFormatsBtn").addEventListener("click", () => {
    const boxes = Array.from(document.querySelectorAll('input[name="formats"]'));
    const allChecked = boxes.every((b) => b.checked);
    boxes.forEach((b, i) => { b.checked = allChecked ? i === 0 : true; });
    syncFormatTiles();
  });

  // PDF upload & drag-drop
  function updateCtaState() {
    const hasFormats = document.querySelectorAll('input[name="formats"]:checked').length > 0;
    const ready = selectedPdfs.length > 0 && hasFormats;
    $("convertBtn").disabled = !ready;
    if (selectedPdfs.length === 0) {
      $("ctaHint").innerHTML = `Unggah minimal 1 file PDF lalu klik <strong>Mulai Konversi</strong>.`;
    } else if (!hasFormats) {
      $("ctaHint").innerHTML = `Pilih minimal 1 format output.`;
    } else {
      const totalSize = selectedPdfs.reduce((acc, f) => acc + f.size, 0);
      $("ctaHint").innerHTML = `Siap mengonversi <strong>${selectedPdfs.length} file PDF</strong> (${formatBytes(totalSize)}).`;
    }
  }

  function renderPdfList() {
    const container = $("pdfFileList");
    container.innerHTML = selectedPdfs
      .map((file, idx) => {
        const editedBadge = file._edited ? `<span class="chip-edited-badge">diedit</span>` : "";
        return `<span class="file-chip">${escapeHtml(file.name)} (${formatBytes(file.size)})${editedBadge} <button type="button" class="chip-edit-btn" data-edit-idx="${idx}" title="Baca metadata, hapus halaman, atau crop PDF sebelum konversi">Edit PDF</button> <button type="button" class="chip-del-btn" data-idx="${idx}" aria-label="Hapus">×</button></span>`;
      })
      .join("");
    container.querySelectorAll("button.chip-edit-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        openEditPdfModal(Number(btn.dataset.editIdx));
      });
    });
    container.querySelectorAll("button.chip-del-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedPdfs.splice(Number(btn.dataset.idx), 1);
        renderPdfList();
      });
    });
    updateCtaState();
  }

  function addPdfFiles(fileList) {
    const incoming = Array.from(fileList || []).filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (incoming.length === 0) {
      showToast("Pilih file berekstensi .pdf");
      return;
    }
    for (const f of incoming) {
      if (!selectedPdfs.some((x) => x.name === f.name && x.size === f.size)) {
        selectedPdfs.push(f);
      }
    }
    renderPdfList();
  }

  function bindDropzone(el, onFiles) {
    ["dragenter", "dragover"].forEach((ev) => {
      el.addEventListener(ev, (e) => {
        e.preventDefault();
        el.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((ev) => {
      el.addEventListener(ev, (e) => {
        e.preventDefault();
        el.classList.remove("dragover");
      });
    });
    el.addEventListener("drop", (e) => onFiles(e.dataTransfer.files));
  }

  $("pdfInput").addEventListener("change", (e) => {
    addPdfFiles(e.target.files);
    e.target.value = "";
  });
  bindDropzone($("pdfDropzone"), addPdfFiles);

  // External cover upload & preview
  function setCoverFile(file) {
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      showToast("File cover harus berupa gambar (JPG/PNG/WebP).");
      return;
    }
    selectedCover = file;
    if (coverObjectUrl) URL.revokeObjectURL(coverObjectUrl);
    coverObjectUrl = URL.createObjectURL(file);
    $("coverPreview").src = coverObjectUrl;
    $("coverFileName").textContent = `${file.name} (${formatBytes(file.size)})`;
    $("coverPreviewWrap").classList.remove("hidden");
  }

  $("coverInput").addEventListener("change", (e) => {
    if (e.target.files && e.target.files[0]) setCoverFile(e.target.files[0]);
    e.target.value = "";
  });
  bindDropzone($("coverDropzone"), (files) => {
    if (files && files[0]) setCoverFile(files[0]);
  });

  $("removeCoverBtn").addEventListener("click", () => {
    selectedCover = null;
    if (coverObjectUrl) URL.revokeObjectURL(coverObjectUrl);
    coverObjectUrl = null;
    $("coverPreviewWrap").classList.add("hidden");
  });

  // Reset form
  $("resetBtn").addEventListener("click", () => {
    $("convertForm").reset();
    selectedPdfs = [];
    renderPdfList();
    $("removeCoverBtn").click();
    syncFormatTiles();
  
    resetSection3Form();
    loadHealth();
    showToast("Opsi dikembalikan ke default.");
  });

  // Collect all options into JSON payload
  function collectOptions() {
    const formats = Array.from(document.querySelectorAll('input[name="formats"]:checked')).map((el) => el.value);
    return {
      formats,
      image_only_pages: $("imageOnlyPages").value.trim(),
      exclude_pages: $("excludePages").value.trim(),
      remove_blank_pages: $("removeBlankPages").checked,
      preserve_display_pages_as_image: $("preserveDisplayPages").checked,
      non_latin_as_image: $("nonLatinAsImage").checked,
      center_align_as_image: $("centerAlignAsImage").checked,
      display_page_font_ratio: parseFloat($("displayFontRatio").value || "1.65"),
      display_page_dpi: parseInt($("displayPageDpi").value || "180", 10),
      format_dialogue: $("formatDialogue").checked,
      preserve_font_styles: $("preserveFontStyles").checked,
      toc_from_metadata_only: $("tocMetadataOnly").checked,
      remove_page_numbers: $("removePageNumbers").checked,
      separate_footnotes: $("separateFootnotes").checked,
      footnote_font_ratio: parseFloat($("footnoteRatio").value || "0.82"),
      cover_from_first_page: $("coverFromFirstPage").checked,
      use_source_filename: $("useSourceFilename").checked,
      ocr_enabled: $("ocrEnabled").checked,
      ocr_languages: $("ocrLanguages").value,
      batch_mode: $("batchMode") ? $("batchMode").value : "parallel",
      ocr_dpi: parseInt($("ocrDpi").value || "300", 10),
      min_ocr_confidence: parseFloat($("minOcrConfidence").value || "40"),
      mask_embedded_images: $("maskEmbeddedImages").checked,
      filter_diagram_noise: $("filterDiagramNoise").checked,
      extract_images: $("extractImages").checked,
      optimize_images: $("optimizeImages").checked,
      image_quality: parseInt($("imageQuality").value || "82", 10),
      continuous_flow: $("continuousFlow").checked,
    };
  }

  const LAYOUT_SETTINGS_STORAGE_KEY = "pdf2ebook_layout_settings_v1";
  const LAYOUT_SETTING_MAP = [
    ["image_only_pages", "imageOnlyPages", "value"],
    ["exclude_pages", "excludePages", "value"],
    ["ocr_languages", "ocrLanguages", "value"],
    ["batch_mode", "batchMode", "value"],
    ["remove_blank_pages", "removeBlankPages", "checked"],
    ["preserve_display_pages_as_image", "preserveDisplayPages", "checked"],
    ["non_latin_as_image", "nonLatinAsImage", "checked"],
    ["center_align_as_image", "centerAlignAsImage", "checked"],
    ["format_dialogue", "formatDialogue", "checked"],
    ["preserve_font_styles", "preserveFontStyles", "checked"],
    ["toc_from_metadata_only", "tocMetadataOnly", "checked"],
    ["remove_page_numbers", "removePageNumbers", "checked"],
    ["separate_footnotes", "separateFootnotes", "checked"],
    ["cover_from_first_page", "coverFromFirstPage", "checked"],
    ["use_source_filename", "useSourceFilename", "checked"],
    ["ocr_enabled", "ocrEnabled", "checked"],
    ["extract_images", "extractImages", "checked"],
    ["continuous_flow", "continuousFlow", "checked"],
    ["footnote_font_ratio", "footnoteRatio", "float"],
    ["image_quality", "imageQuality", "int"],
    ["display_page_dpi", "displayPageDpi", "int"],
    ["display_page_font_ratio", "displayFontRatio", "float"],
    ["ocr_dpi", "ocrDpi", "int"],
    ["min_ocr_confidence", "minOcrConfidence", "float"],
    ["mask_embedded_images", "maskEmbeddedImages", "checked"],
    ["filter_diagram_noise", "filterDiagramNoise", "checked"],
    ["optimize_images", "optimizeImages", "checked"],
  ];
  let saveSettingsTimer = null;

  function collectLayoutSettings() {
    const out = {};
    LAYOUT_SETTING_MAP.forEach(([key, id, type]) => {
      const el = $(id);
      if (!el) return;
      if (type === "checked") out[key] = !!el.checked;
      else if (type === "int") out[key] = parseInt(el.value, 10);
      else if (type === "float") out[key] = parseFloat(el.value);
      else out[key] = String(el.value || "").trim();
    });
    return out;
  }

  const DEFAULT_SECTION3_SETTINGS = {
    image_only_pages: "",
    exclude_pages: "",
    ocr_languages: "ind+eng",
    batch_mode: "parallel",
    remove_blank_pages: true,
    preserve_display_pages_as_image: false,
    non_latin_as_image: false,
    center_align_as_image: false,
    format_dialogue: false,
    preserve_font_styles: true,
    toc_from_metadata_only: false,
    remove_page_numbers: false,
    separate_footnotes: true,
    cover_from_first_page: true,
    use_source_filename: false,
    ocr_enabled: true,
    extract_images: true,
    continuous_flow: false,
  };

  function resetSection3Form() {
    applyLayoutSettings(DEFAULT_SECTION3_SETTINGS);
    try {
      localStorage.removeItem(LAYOUT_SETTINGS_STORAGE_KEY);
    } catch {}
  }

  function applyLayoutSettings(cfg) {
    if (!cfg || typeof cfg !== "object") return;
    LAYOUT_SETTING_MAP.forEach(([key, id, type]) => {
      if (!(key in cfg)) return;
      const el = $(id);
      if (!el) return;
      const val = cfg[key];
      if (type === "checked") {
        el.checked = !!val;
      } else if (type === "int" || type === "float") {
        if (val !== null && val !== undefined && !Number.isNaN(Number(val))) {
          el.value = String(val);
        }
      } else if (val !== null && val !== undefined) {
        el.value = String(val);
      }
    });
    if ($("footnoteRatio") && $("footnoteRatioVal")) {
      $("footnoteRatioVal").textContent = `${Math.round(parseFloat($("footnoteRatio").value || "0.82") * 100)}%`;
    }
    if ($("imageQuality") && $("imageQualityVal")) {
      $("imageQualityVal").textContent = String($("imageQuality").value || "82");
    }
  }

  async function saveLayoutSettingsNow(settingsOverride = null) {
    const payload = settingsOverride || collectLayoutSettings();
    try {
      localStorage.setItem(LAYOUT_SETTINGS_STORAGE_KEY, JSON.stringify(payload));
    } catch {}
    try {
      await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings: payload }),
      });
    } catch {}
  }

  function scheduleSaveLayoutSettings() {
    clearTimeout(saveSettingsTimer);
    saveSettingsTimer = setTimeout(() => {
      saveLayoutSettingsNow();
    }, 300);
  }

  async function loadLayoutSettings() {
    resetSection3Form();
  }

  LAYOUT_SETTING_MAP.forEach(([, id, type]) => {
    const el = $(id);
    if (!el) return;
    el.addEventListener(type === "checked" ? "change" : "input", scheduleSaveLayoutSettings);
    if (type !== "checked") el.addEventListener("change", scheduleSaveLayoutSettings);
  });

  const openBookLogKeys = new Set();

  function renderBookProgress(books) {
    const container = $("bookProgressList");
    if (!container) return;
    if (!Array.isArray(books) || books.length === 0) {
      container.classList.add("hidden");
      container.innerHTML = "";
      return;
    }
    container.classList.remove("hidden");

    const statusLabels = {
      queued: "Antre",
      running: "Berjalan",
      completed: "Selesai",
      failed: "Gagal",
      cancelled: "Dibatalkan",
    };

    // Remember which <details> drawers are currently open before re-rendering
    container.querySelectorAll("details[data-book-key]").forEach((el) => {
      const key = el.getAttribute("data-book-key");
      if (el.open) openBookLogKeys.add(key);
      else openBookLogKeys.delete(key);
    });

    container.innerHTML = books.map((b, i) => {
      const key = String(b.index || i + 1);
      const st = b.status || "queued";
      const pct = Math.max(0, Math.min(100, Number(b.progress_pct || 0)));
      const label = statusLabels[st] || st;
      const countText = b.total > 0 ? ` (${b.current}/${b.total})` : "";
      const stageText = `${b.stage || ""}${countText}`;
      const isOpen = openBookLogKeys.has(key);
      const logText = Array.isArray(b.logs) && b.logs.length > 0
        ? b.logs.join("\n")
        : "Belum ada log untuk buku ini.";

      return `
        <div class="book-progress-card">
          <div class="book-progress-header">
            <div class="book-progress-title">
              <span class="status-badge ${escapeHtml(st)}">${escapeHtml(label)}</span>
              <span>${escapeHtml(b.filename || `Buku ${key}`)}</span>
            </div>
            <span class="book-progress-pct">${pct}%</span>
          </div>
          <div class="book-progress-stage">${escapeHtml(stageText)}</div>
          <div class="book-progress-track">
            <div class="book-progress-fill ${escapeHtml(st)}" style="width:${pct}%"></div>
          </div>
          ${b.error ? `<div class="alert-error" style="margin-top:0.35rem; font-size:0.78rem;">${escapeHtml(b.error)}</div>` : ""}
          <details data-book-key="${escapeHtml(key)}" ${isOpen ? "open" : ""}>
            <summary>Lihat log buku ini${Array.isArray(b.logs) && b.logs.length > 0 ? ` (${b.logs.length})` : ""}</summary>
            <div class="log-box">${escapeHtml(logText)}</div>
          </details>
        </div>
      `;
    }).join("");

    // Keep open book logs scrolled to latest line
    container.querySelectorAll("details[data-book-key][open] .log-box").forEach((box) => {
      box.scrollTop = box.scrollHeight;
    });
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // Submit conversion job
  $("convertForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (selectedPdfs.length === 0) return;

    const formData = new FormData();
    selectedPdfs.forEach((f) => formData.append("pdfs", f, f.name));
    if (selectedCover) formData.append("cover", selectedCover, selectedCover.name);
    formData.append("options", JSON.stringify(collectOptions()));

    $("convertBtn").disabled = true;
    $("progressCard").classList.remove("hidden");
    $("resultsCard").classList.add("hidden");
    $("errorBanner").classList.add("hidden");
    $("progressTitle").textContent = "Mengunggah & memulai konversi...";
    if ($("cancelJobBtn")) {
      $("cancelJobBtn").classList.add("hidden");
      $("cancelJobBtn").disabled = false;
      $("cancelJobBtn").textContent = "Stop / Batalkan";
    }
    $("progressStage").textContent = "Mengirim file ke server lokal...";
    $("progressPct").textContent = "0%";
    $("progressFill").style.width = "0%";
    $("logBox").textContent = "";
    openBookLogKeys.clear();
    renderBookProgress([]);
    $("progressCard").scrollIntoView({ behavior: "smooth", block: "nearest" });

    try {
      const res = await fetch("/api/convert", { method: "POST", body: formData });
      const rawText = await res.text();
      let data = null;
      try {
        data = rawText ? JSON.parse(rawText) : {};
      } catch {
        data = null;
      }
      if (!res.ok) {
        const rawDetail = data && (data.detail || data.message);
        let msg = "";
        if (typeof rawDetail === "string") {
          msg = rawDetail;
        } else if (Array.isArray(rawDetail)) {
          msg = rawDetail.map((d) => (d && d.msg ? `${(d.loc || []).join(".")}: ${d.msg}` : JSON.stringify(d))).join(" | ");
        } else if (rawDetail && typeof rawDetail === "object") {
          msg = JSON.stringify(rawDetail);
        } else {
          msg = rawText.slice(0, 300) || `HTTP ${res.status}`;
        }
        throw new Error(msg);
      }
      if (!data || !data.job_id) {
        throw new Error("Respons server tidak valid (job_id tidak ditemukan).");
      }
      currentJobId = data.job_id;
      saveActiveJobId(currentJobId);
      resetSection3Form();
      if ($("cancelJobBtn")) {
        $("cancelJobBtn").classList.remove("hidden");
        $("cancelJobBtn").disabled = false;
        $("cancelJobBtn").textContent = "Stop / Batalkan";
      }
      startPolling(currentJobId);
    } catch (err) {
      $("progressCard").classList.add("hidden");
      $("resultsCard").classList.remove("hidden");
      renderSubmittedOptions(null);
      $("errorBanner").textContent = err.message || "Terjadi kesalahan saat mengunggah.";
      $("errorBanner").classList.remove("hidden");
      updateCtaState();
    }
  });

  function startPolling(jobId) {
    clearInterval(pollTimer);
    pollTimer = setInterval(async () => {
      try {
        const res = await fetch(`/api/jobs/${jobId}`);
        if (!res.ok) {
          if (res.status === 404) saveActiveJobId(null);
          throw new Error("Job tidak ditemukan (mungkin sudah terhapus oleh auto-cleanup).");
        }
        const job = await res.json();
        $("progressPct").textContent = `${job.progress_pct || 0}%`;
        $("progressFill").style.width = `${job.progress_pct || 0}%`;
        const countLabel = job.total > 0 ? ` (${job.current}/${job.total})` : "";
        $("progressStage").textContent = `${job.stage || ""}${countLabel}`;
        renderBookProgress(job.books || []);
        if (Array.isArray(job.logs) && job.logs.length > 0) {
          $("logBox").textContent = job.logs.join("\n");
          $("logBox").scrollTop = $("logBox").scrollHeight;
        }
        const cancelBtn = $("cancelJobBtn");
        if (cancelBtn) {
          if (job.status === "queued" || job.status === "running") {
            cancelBtn.classList.remove("hidden");
            cancelBtn.disabled = !!job.cancel_requested;
            cancelBtn.textContent = job.cancel_requested ? "Membatalkan..." : "Stop / Batalkan";
          } else {
            cancelBtn.classList.add("hidden");
          }
        }
        if (job.status === "completed" || job.status === "failed" || job.status === "cancelled") {
          clearInterval(pollTimer);
          renderResults(job);
          updateCtaState();
          refreshHistoryBadge();
        }
      } catch (err) {
        clearInterval(pollTimer);
        showToast(err.message || "Koneksi terputus saat memantau proses.");
        updateCtaState();
      }
    }, 700);
  }

  function renderSubmittedOptions(options) {
    const box = $("submittedOptionsBox");
    if (!box) return;
    if (!options || typeof options !== "object" || Object.keys(options).length === 0) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }

    const fmtList = Array.isArray(options.formats) && options.formats.length
      ? options.formats.map((f) => String(f).toUpperCase()).join(", ")
      : "EPUB";
    const metaPairs = [
      `Format: ${fmtList}`,
      `OCR Lang: ${options.ocr_languages || "eng+ind"}`,
      `Mode batch: ${options.batch_mode === "sequential" ? "Berurutan" : "Paralel"}`,
    ];
    if (options.image_only_pages) metaPairs.push(`Hal. wajib gambar: ${options.image_only_pages}`);
    if (options.exclude_pages) metaPairs.push(`Hal. dihapus: ${options.exclude_pages}`);

    const toggleDefs = [
      ["remove_blank_pages", "Hapus hal. kosong"],
      ["preserve_font_styles", "Pertahankan bold/italic"],
      ["separate_footnotes", "Pisahkan footnote"],
      ["cover_from_first_page", "Cover dari hal. 1"],
      ["ocr_enabled", "OCR aktif"],
      ["extract_images", "Gambar & ikon konten"],
      ["non_latin_as_image", "Non-Latin jadi gambar inline"],
      ["center_align_as_image", "Rata tengah jadi gambar"],
      ["preserve_display_pages_as_image", "Hal. judul/border jadi gambar"],
      ["format_dialogue", "Format dialog"],
      ["toc_from_metadata_only", "TOC metadata saja"],
      ["remove_page_numbers", "Hapus no. halaman"],
      ["use_source_filename", "Nama file sumber"],
      ["continuous_flow", "Continuous flow"],
    ];

    const metaHtml = metaPairs
      .map((t) => `<span class="stat-badge">${escapeHtml(t)}</span>`)
      .join("");
    const toggleHtml = toggleDefs
      .filter(([key]) => typeof options[key] === "boolean")
      .map(([key, label]) => {
        const on = !!options[key];
        const style = on
          ? "border-color:rgba(34,197,94,0.45); color:#86efac;"
          : "opacity:0.55;";
        return `<span class="stat-badge" style="${style}">${on ? "✓" : "✗"} ${escapeHtml(label)}</span>`;
      })
      .join("");

    box.innerHTML =
      `<div style="font-size:0.8rem; font-weight:700; margin-bottom:0.45rem; color:var(--text);">Parameter yang dipakai saat submit</div>` +
      `<div class="summary-stats" style="margin-top:0;">${metaHtml}${toggleHtml}</div>`;
    box.classList.remove("hidden");
  }

  function renderResults(job) {
    const durationSec = typeof job.duration_seconds === "number"
      ? job.duration_seconds
      : (job.finished_at && job.created_at ? Math.max(0, job.finished_at - job.created_at) : null);
    const durText = durationSec !== null ? ` (${formatDuration(durationSec)})` : "";
    const cancelBtn = $("cancelJobBtn");
    if (cancelBtn) cancelBtn.classList.add("hidden");
    const statusHeading = job.status === "completed"
      ? "Konversi Selesai"
      : (job.status === "cancelled" ? "Konversi Dibatalkan" : "Konversi Gagal");
    $("progressTitle").textContent = statusHeading + durText;
    renderBookProgress(job.books || []);
    if (durationSec !== null) {
      $("progressStage").textContent = `${job.stage || ""} • Lama proses: ${formatDuration(durationSec)}`;
    }
    $("resultsCard").classList.remove("hidden");
    const errEl = $("errorBanner");
    if (job.error) {
      errEl.textContent = job.error;
      errEl.classList.remove("hidden");
    } else {
      errEl.classList.add("hidden");
    }

    const dlAll = $("downloadAllBtn");
    if (job.outputs && job.outputs.length > 1) {
      dlAll.href = `/api/jobs/${job.job_id}/download-all`;
      dlAll.classList.remove("hidden");
    } else {
      dlAll.classList.add("hidden");
    }

    const summaries = job.summaries || [];
    $("summaryList").innerHTML = summaries
      .map((s) => {
        const st = s.stats || {};
        const badges = [
          `Hal.: ${st.page_count ?? 0}`,
          `OCR: ${st.ocr_pages ?? 0}`,
          `Hal. gambar: ${st.display_pages_count ?? 0}`,
          `Hal. dihapus: ${st.excluded_pages_count ?? 0}`,
          `Hal. kosong: ${st.blank_pages_count ?? 0}`,
          `No. hal. dihapus: ${st.removed_page_numbers ?? 0}`,
          `Footnote: ${st.footnotes_count ?? 0}`,
          `Ilustrasi: ${st.content_images_count ?? 0}`,
          `Blok non-Latin: ${st.non_latin_image_blocks ?? 0}`,
          `Blok center: ${st.center_image_blocks ?? 0}`,
          ...(durationSec !== null ? [`Durasi: ${formatDuration(durationSec)}`] : []),
        ]
          .map((t) => `<span class="stat-badge">${escapeHtml(t)}</span>`)
          .join("");

        const downloads = (s.formats || [])
          .filter((f) => f.success && f.filename)
          .map((f) => {
            const url = `/api/jobs/${job.job_id}/download/${encodeURIComponent(f.filename)}`;
            const exp = f.experimental ? " *" : "";
            return `<a class="btn btn-primary btn-sm" href="${url}" download>Unduh ${escapeHtml(f.format.toUpperCase())}${exp} (${formatBytes(f.size_bytes)})</a>` +
              `<button type="button" class="btn btn-secondary btn-sm" data-inspect-job="${escapeHtml(job.job_id)}" data-inspect-file="${escapeHtml(f.filename)}">Info</button>`
              + (String(f.filename || "").toLowerCase().endsWith(".epub")
                ? ` <button type="button" class="btn btn-secondary btn-sm" data-edit-job="${escapeHtml(job.job_id)}" data-edit-file="${escapeHtml(f.filename)}">Edit</button>`
                : "");
          })
          .join("");

        const failedNotes = (s.formats || [])
          .filter((f) => !f.success)
          .map((f) => `<div class="alert-error">${escapeHtml(f.format.toUpperCase())}: ${escapeHtml(f.message)}</div>`)
          .join("");

        return `
          <div class="summary-item">
            <div style="font-weight:700;">${escapeHtml(s.title || s.source_name)}</div>
            <div style="font-size:0.78rem; color:var(--text-muted);">Sumber: ${escapeHtml(s.source_name)}</div>
            ${s.error ? `<div class="alert-error">${escapeHtml(s.error)}</div>` : `<div class="summary-stats">${badges}</div>`}
            <div class="download-list">${downloads}</div>
            ${failedNotes}
          </div>
        `;
      })
      .join("");

    $("resultsCard").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  $("cleanupBtn").addEventListener("click", async () => {
    const ok = window.confirm(
      "Hapus semua folder riwayat upload & hasil konversi yang sudah selesai?\n(Proses yang sedang berjalan tidak akan dihapus.)"
    );
    if (!ok) return;
    const btn = $("cleanupBtn");
    btn.disabled = true;
    try {
      const res = await fetch("/api/jobs/cleanup", { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal membersihkan riwayat (HTTP ${res.status})`);
      }
      const deleted = data.deleted ?? 0;
      const skipped = data.skipped_active ?? 0;
      const msg = skipped > 0
        ? `Riwayat dibersihkan: ${deleted} job dihapus (${skipped} job aktif dilewati).`
        : `Riwayat dibersihkan: ${deleted} job dihapus.`;
      showToast(msg);
      if (!currentJobId || skipped === 0) {
        $("resultsCard").classList.add("hidden");
      }
    } catch (err) {
      showToast(err.message || "Gagal membersihkan riwayat.");
    } finally {
      btn.disabled = false;
    }
  });

  $("newJobBtn").addEventListener("click", () => {
    clearInterval(pollTimer);
    currentJobId = null;
    saveActiveJobId(null);
    $("resultsCard").classList.add("hidden");
    $("progressCard").classList.add("hidden");
    updateCtaState();
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  // Tab navigation
  function switchTab(tab) {
    const isHistory = tab === "history";
    $("tabConvertBtn").classList.toggle("active", !isHistory);
    $("tabConvertBtn").setAttribute("aria-selected", String(!isHistory));
    $("tabHistoryBtn").classList.toggle("active", isHistory);
    $("tabHistoryBtn").setAttribute("aria-selected", String(isHistory));
    $("convertView").classList.toggle("hidden", isHistory);
    $("historyView").classList.toggle("hidden", !isHistory);
    if (isHistory) loadHistory();
  }

  $("tabConvertBtn").addEventListener("click", () => switchTab("convert"));
  $("tabHistoryBtn").addEventListener("click", () => switchTab("history"));
  $("refreshHistoryBtn").addEventListener("click", () => loadHistory());

  async function refreshHistoryBadge() {
    try {
      const res = await fetch("/api/jobs");
      if (!res.ok) return;
      const data = await res.json();
      $("historyCountBadge").textContent = String((data.jobs || []).length);
    } catch {}
  }

  async function loadHistory() {
    const listEl = $("historyList");
    listEl.innerHTML = `<div class="empty-state">Memuat riwayat file di server...</div>`;
    try {
      const res = await fetch("/api/jobs");
      if (!res.ok) throw new Error(`Gagal memuat riwayat (HTTP ${res.status})`);
      const data = await res.json();
      const jobs = data.jobs || [];
      $("historyCountBadge").textContent = String(jobs.length);
      const ttlMin = data.ttl_seconds ? Math.round(data.ttl_seconds / 60) : 0;
      $("historyHint").textContent = ttlMin > 0
        ? `File upload & hasil konversi otomatis dihapus ${ttlMin} menit setelah job selesai. Kamu bisa mengunduh ulang atau memeriksa metadata/chapter selama masih tersedia.`
        : "Auto-cleanup sedang dinonaktifkan. File upload & hasil konversi akan tersimpan di server hingga dihapus manual.";

      if (jobs.length === 0) {
        listEl.innerHTML = `<div class="empty-state">Belum ada file riwayat di server.</div>`;
        return;
      }

      listEl.innerHTML = jobs.map((job) => {
        const statusLabel = {
          completed: "Selesai",
          running: "Berjalan",
          queued: "Antre",
          failed: "Gagal",
          cancelled: "Dibatalkan",
        }[job.status] || job.status;

        const dur = typeof job.duration_seconds === "number"
          ? `Durasi: ${formatDuration(job.duration_seconds)}`
          : "";
        const ttlText = typeof job.ttl_remaining_seconds === "number"
          ? formatTtl(job.ttl_remaining_seconds)
          : "";

        const uploadedHtml = (job.uploaded_files || []).length
          ? job.uploaded_files.map((u) => `
              <div class="history-file-row">
                <span style="word-break:break-word;">📄 ${escapeHtml(u.filename)}</span>
                <span style="color:var(--text-muted); font-size:0.78rem;">${formatBytes(u.size_bytes)}</span>
              </div>
            `).join("")
          : `<div style="font-size:0.8rem; color:var(--text-muted);">Tidak ada file PDF tersisa.</div>`;

        const outputsHtml = (job.outputs || []).length
          ? job.outputs.map((o) => {
              const dlUrl = `/api/jobs/${encodeURIComponent(job.job_id)}/download/${encodeURIComponent(o.filename)}`;
              return `
                <div class="history-file-row">
                  <div style="min-width:0; flex:1;">
                    <div style="font-weight:600; word-break:break-word;">${escapeHtml(o.filename)}</div>
                    <div style="font-size:0.76rem; color:var(--text-muted);">${escapeHtml((o.format || "").toUpperCase())} • ${formatBytes(o.size_bytes)}</div>
                  </div>
                  <div class="history-file-actions">
                    <button type="button" class="btn btn-secondary btn-sm" data-inspect-job="${escapeHtml(job.job_id)}" data-inspect-file="${escapeHtml(o.filename)}">Info</button>
                    ${String(o.filename || "").toLowerCase().endsWith(".epub") ? `<button type="button" class="btn btn-secondary btn-sm" data-edit-job="${escapeHtml(job.job_id)}" data-edit-file="${escapeHtml(o.filename)}">Edit</button>` : ""}
                    <a class="btn btn-primary btn-sm" href="${dlUrl}" download>Unduh</a>
                  </div>
                </div>
              `;
            }).join("")
          : `<div style="font-size:0.8rem; color:var(--text-muted);">${job.status === "running" || job.status === "queued" ? (job.cancel_requested ? "Membatalkan proses..." : "Sedang memproses...") : (job.status === "cancelled" ? "Proses dibatalkan." : "Belum ada file hasil.")}</div>`;

        const isJobActive = job.status === "running" || job.status === "queued";
        const cancelLabel = job.cancel_requested ? "Membatalkan..." : "Stop / Batalkan";
        const activeBtn = isJobActive
          ? `<button type="button" class="btn btn-primary btn-sm" data-resume-job="${escapeHtml(job.job_id)}">Pantau Progres</button>`
            + `<button type="button" class="btn btn-danger btn-sm" data-cancel-job="${escapeHtml(job.job_id)}" ${job.cancel_requested ? "disabled" : ""}>${cancelLabel}</button>`
          : (job.outputs && job.outputs.length > 1
              ? `<a class="btn btn-secondary btn-sm" href="/api/jobs/${encodeURIComponent(job.job_id)}/download-all">ZIP Semua</a>`
              : "");

        const deleteBtn = (job.status === "running" || job.status === "queued")
          ? ""
          : `<button type="button" class="btn btn-secondary btn-sm" data-delete-job="${escapeHtml(job.job_id)}">Hapus</button>`;

        return `
          <div class="history-card">
            <div class="history-header">
              <div class="history-meta">
                <span class="status-badge ${escapeHtml(job.status)}">${escapeHtml(statusLabel)}</span>
                <strong>#${escapeHtml(job.job_id)}</strong>
                <span>${formatTimestamp(job.created_at)}</span>
                ${dur ? `<span>• ${escapeHtml(dur)}</span>` : ""}
                ${ttlText ? `<span>• ${escapeHtml(ttlText)}</span>` : ""}
              </div>
              <div class="history-file-actions">
                ${activeBtn}
                ${deleteBtn}
              </div>
            </div>
            ${job.error ? `<div class="alert-error" style="margin-bottom:0.5rem;">${escapeHtml(job.error)}</div>` : ""}
            <div class="history-section-label">File PDF Asli</div>
            ${uploadedHtml}
            <div class="history-section-label">File Hasil Konversi</div>
            ${outputsHtml}
          </div>
        `;
      }).join("");
    } catch (err) {
      listEl.innerHTML = `<div class="alert-error">${escapeHtml(err.message || "Gagal memuat riwayat.")}</div>`;
    }
  }

  // Delegated clicks for Inspect, Resume, and Delete buttons
  document.addEventListener("click", async (e) => {
    const inspectBtn = e.target.closest("[data-inspect-job]");
    if (inspectBtn) {
      const jobId = inspectBtn.getAttribute("data-inspect-job");
      const filename = inspectBtn.getAttribute("data-inspect-file");
      openInspectModal(jobId, filename);
      return;
    }

    const editBtn = e.target.closest("[data-edit-job]");
    if (editBtn) {
      const jobId = editBtn.getAttribute("data-edit-job");
      const filename = editBtn.getAttribute("data-edit-file");
      openEditEpubModal(jobId, filename);
      return;
    }

    const resumeBtn = e.target.closest("[data-resume-job]");
    if (resumeBtn) {
      const jobId = resumeBtn.getAttribute("data-resume-job");
      switchTab("convert");
      resumeJob(jobId);
      return;
    }

    const cancelJobBtn = e.target.closest("[data-cancel-job]");
    if (cancelJobBtn) {
      const jobId = cancelJobBtn.getAttribute("data-cancel-job");
      await requestCancelJob(jobId, cancelJobBtn);
      return;
    }

    const deleteBtn = e.target.closest("[data-delete-job]");
    if (deleteBtn) {
      const jobId = deleteBtn.getAttribute("data-delete-job");
      if (!window.confirm(`Hapus job #${jobId} beserta file upload dan hasilnya?`)) return;
      try {
        const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
        if (!res.ok) throw new Error(`Gagal menghapus job (HTTP ${res.status})`);
        if (currentJobId === jobId) {
          currentJobId = null;
          saveActiveJobId(null);
        }
        showToast(`Job #${jobId} dihapus.`);
        loadHistory();
      } catch (err) {
        showToast(err.message || "Gagal menghapus job.");
      }
    }
  });

  // Metadata & Chapter Modal
  async function openInspectModal(jobId, filename) {
    const modal = $("inspectModal");
    $("inspectTitle").textContent = filename;
    $("inspectSubtitle").textContent = `Job #${jobId}`;
    $("inspectBody").innerHTML = `<div class="empty-state">Membaca metadata &amp; daftar chapter...</div>`;
    modal.classList.remove("hidden");

    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/inspect/${encodeURIComponent(filename)}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Gagal membaca file (HTTP ${res.status})`);

      $("inspectSubtitle").textContent = `${(data.format || "").toUpperCase()} • ${formatBytes(data.size_bytes)}${data.supported ? ` • ${data.xhtml_count} XHTML • ${data.image_count} gambar` : ""}`;

      const meta = data.metadata || {};
      const metaLabels = {
        title: "Judul",
        creator: "Penulis",
        language: "Bahasa",
        publisher: "Penerbit",
        date: "Tanggal",
        identifier: "ID / ISBN",
        subject: "Subjek",
        description: "Deskripsi",
        rights: "Hak Cipta",
      };
      const metaRows = Object.entries(meta)
        .filter(([, v]) => Boolean(v))
        .map(([k, v]) => `<tr><th>${escapeHtml(metaLabels[k] || k)}</th><td>${escapeHtml(String(v))}</td></tr>`)
        .join("");

      const chapters = data.chapters || [];
      const chaptersHtml = chapters.length
        ? `<ul class="chapter-list">${chapters
            .map((c) => {
              const pad = Math.min(4, c.depth || 0) * 16;
              return `<li style="padding-left:${8 + pad}px;">${escapeHtml(c.title)}</li>`;
            })
            .join("")}</ul>`
        : `<div style="color:var(--text-muted); font-size:0.84rem;">Tidak ada metadata chapter/TOC pada file ini.</div>`;

      $("inspectBody").innerHTML = `
        ${data.note ? `<div class="pill warn" style="display:inline-block; margin-bottom:0.8rem;">${escapeHtml(data.note)}</div>` : ""}
        <h4 style="margin:0 0 0.45rem; font-size:0.9rem;">Metadata</h4>
        ${metaRows ? `<table class="meta-table"><tbody>${metaRows}</tbody></table>` : `<div style="color:var(--text-muted); font-size:0.84rem; margin-bottom:0.9rem;">Tidak ada metadata tambahan.</div>`}
        <h4 style="margin:0.4rem 0 0.45rem; font-size:0.9rem;">Daftar Chapter (${chapters.length})</h4>
        ${chaptersHtml}
      `;
    } catch (err) {
      $("inspectBody").innerHTML = `<div class="alert-error">${escapeHtml(err.message || "Gagal memuat informasi file.")}</div>`;
    }
  }

  $("closeInspectBtn").addEventListener("click", () => $("inspectModal").classList.add("hidden"));
  $("inspectModal").addEventListener("click", (e) => {
    if (e.target === $("inspectModal")) $("inspectModal").classList.add("hidden");
  });

  // --- Edit EPUB Modal Logic ---
  let editState = {
    jobId: null,
    filename: null,
    chapters: [],
    coverFile: null,
    coverPreviewUrl: null,
    originalCoverUrl: "",
  };

  function switchEditTab(tabName) {
    document.querySelectorAll(".edit-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-edit-tab") === tabName);
    });
    const map = {
      meta: "editTabMeta",
      chapters: "editTabChapters",
      font: "editTabFont",
      cover: "editTabCover",
    };
    Object.entries(map).forEach(([k, id]) => {
      const el = $(id);
      if (el) el.classList.toggle("hidden", k !== tabName);
    });
  }

  document.querySelectorAll(".edit-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchEditTab(btn.getAttribute("data-edit-tab")));
  });

  function renderEditChapters() {
    const listEl = $("editChaptersList");
    if (!listEl) return;
    if (!editState.chapters.length) {
      listEl.innerHTML = `<div class="empty-state" style="padding:1rem;">Belum ada chapter di TOC. Klik "+ Tambah Chapter" untuk menambah.</div>`;
      return;
    }
    listEl.innerHTML = editState.chapters.map((ch, i) => `
      <div class="edit-chapter-row" data-ch-idx="${i}">
        <span style="font-size:0.78rem; color:var(--text-muted); width:24px; text-align:right;">${i + 1}.</span>
        <input type="text" value="${escapeHtml(ch.title || "")}" data-ch-title="${i}" placeholder="Judul chapter" />
        <button type="button" class="btn btn-secondary btn-sm" data-ch-up="${i}" ${i === 0 ? "disabled" : ""} title="Naik">↑</button>
        <button type="button" class="btn btn-secondary btn-sm" data-ch-down="${i}" ${i === editState.chapters.length - 1 ? "disabled" : ""} title="Turun">↓</button>
        <button type="button" class="btn btn-danger btn-sm" data-ch-del="${i}" title="Hapus">✕</button>
      </div>
    `).join("");
  }

  function syncChapterTitlesFromDom() {
    document.querySelectorAll("[data-ch-title]").forEach((inp) => {
      const idx = parseInt(inp.getAttribute("data-ch-title"), 10);
      if (!Number.isNaN(idx) && editState.chapters[idx]) {
        editState.chapters[idx].title = inp.value;
      }
    });
  }

  $("editChaptersList").addEventListener("click", (e) => {
    const up = e.target.closest("[data-ch-up]");
    if (up) {
      syncChapterTitlesFromDom();
      const idx = parseInt(up.getAttribute("data-ch-up"), 10);
      if (idx > 0) {
        const tmp = editState.chapters[idx - 1];
        editState.chapters[idx - 1] = editState.chapters[idx];
        editState.chapters[idx] = tmp;
        renderEditChapters();
      }
      return;
    }
    const down = e.target.closest("[data-ch-down]");
    if (down) {
      syncChapterTitlesFromDom();
      const idx = parseInt(down.getAttribute("data-ch-down"), 10);
      if (idx < editState.chapters.length - 1) {
        const tmp = editState.chapters[idx + 1];
        editState.chapters[idx + 1] = editState.chapters[idx];
        editState.chapters[idx] = tmp;
        renderEditChapters();
      }
      return;
    }
    const del = e.target.closest("[data-ch-del]");
    if (del) {
      syncChapterTitlesFromDom();
      const idx = parseInt(del.getAttribute("data-ch-del"), 10);
      editState.chapters.splice(idx, 1);
      renderEditChapters();
    }
  });

  $("addEditChapterBtn").addEventListener("click", () => {
    syncChapterTitlesFromDom();
    const defaultHref = editState.chapters.length > 0 ? (editState.chapters[0].href || "content.xhtml").split("#")[0] : "content.xhtml";
    editState.chapters.push({ title: `Chapter ${editState.chapters.length + 1}`, href: defaultHref, depth: 0 });
    renderEditChapters();
  });

  $("editFontPreset").addEventListener("change", () => {
    const v = $("editFontPreset").value;
    if (v && v !== "custom") $("editFontFamily").value = v;
    else if (!v) $("editFontFamily").value = "";
  });

  $("editCoverInput").addEventListener("change", () => {
    const file = $("editCoverInput").files && $("editCoverInput").files[0];
    if (!file) return;
    if (editState.coverPreviewUrl) URL.revokeObjectURL(editState.coverPreviewUrl);
    editState.coverFile = file;
    editState.coverPreviewUrl = URL.createObjectURL(file);
    $("editCoverPreview").src = editState.coverPreviewUrl;
    $("editCoverPreview").classList.remove("hidden");
    $("editCoverEmpty").classList.add("hidden");
    $("clearEditCoverBtn").classList.remove("hidden");
  });

  $("clearEditCoverBtn").addEventListener("click", () => {
    if (editState.coverPreviewUrl) URL.revokeObjectURL(editState.coverPreviewUrl);
    editState.coverFile = null;
    editState.coverPreviewUrl = null;
    $("editCoverInput").value = "";
    $("clearEditCoverBtn").classList.add("hidden");
    if (editState.originalCoverUrl) {
      $("editCoverPreview").src = editState.originalCoverUrl;
      $("editCoverPreview").classList.remove("hidden");
      $("editCoverEmpty").classList.add("hidden");
    } else {
      $("editCoverPreview").classList.add("hidden");
      $("editCoverEmpty").classList.remove("hidden");
    }
  });

  function closeEditEpubModal() {
    if (editState.coverPreviewUrl) URL.revokeObjectURL(editState.coverPreviewUrl);
    editState.coverPreviewUrl = null;
    editState.coverFile = null;
    $("editEpubModal").classList.add("hidden");
  }

  $("closeEditEpubBtn").addEventListener("click", closeEditEpubModal);
  $("cancelEditEpubBtn").addEventListener("click", closeEditEpubModal);
  $("editEpubModal").addEventListener("click", (e) => {
    if (e.target === $("editEpubModal")) closeEditEpubModal();
  });

  async function openEditEpubModal(jobId, filename) {
    editState = {
      jobId,
      filename,
      chapters: [],
      coverFile: null,
      coverPreviewUrl: null,
      originalCoverUrl: "",
    };
    $("editEpubTitle").textContent = `Edit EPUB: ${filename}`;
    $("editEpubError").classList.add("hidden");
    $("editCoverInput").value = "";
    $("clearEditCoverBtn").classList.add("hidden");
    switchEditTab("meta");
    $("editEpubModal").classList.remove("hidden");

    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/inspect/${encodeURIComponent(filename)}`, { cache: "no-store" });
      if (!res.ok) throw new Error(`Gagal memuat data EPUB (HTTP ${res.status})`);
      const info = await res.json();
      const md = info.metadata || {};
      $("editMetaTitle").value = md.title || "";
      $("editMetaCreator").value = md.creator || "";
      $("editMetaLanguage").value = md.language || "id";
      $("editMetaPublisher").value = md.publisher || "";
      $("editMetaSubject").value = md.subject || "";
      $("editMetaDate").value = md.date || "";
      $("editMetaDescription").value = md.description || "";

      editState.chapters = Array.isArray(info.chapters) ? info.chapters.map((c) => ({
        title: c.title || "",
        href: c.href || "content.xhtml",
        depth: c.depth || 0,
      })) : [];
      renderEditChapters();

      const fnt = info.font || {};
      $("editFontFamily").value = fnt.font_family || "";
      const presetEl = $("editFontPreset");
      const matchedOpt = Array.from(presetEl.options).find((o) => o.value === (fnt.font_family || ""));
      presetEl.value = matchedOpt ? matchedOpt.value : ((fnt.font_family || "") ? "custom" : "");
      $("editFontSize").value = typeof fnt.font_size_em === "number" ? fnt.font_size_em.toFixed(2) : "1.00";
      $("editLineHeight").value = typeof fnt.line_height === "number" ? fnt.line_height.toFixed(2) : "1.55";
      $("editTextAlign").value = fnt.text_align || "";

      editState.originalCoverUrl = info.cover_url || "";
      if (editState.originalCoverUrl) {
        $("editCoverPreview").src = editState.originalCoverUrl;
        $("editCoverPreview").classList.remove("hidden");
        $("editCoverEmpty").classList.add("hidden");
      } else {
        $("editCoverPreview").classList.add("hidden");
        $("editCoverEmpty").classList.remove("hidden");
      }
    } catch (err) {
      $("editEpubError").textContent = err.message || "Gagal memuat data EPUB.";
      $("editEpubError").classList.remove("hidden");
    }
  }

  $("saveEditEpubBtn").addEventListener("click", async () => {
    if (!editState.jobId || !editState.filename) return;
    syncChapterTitlesFromDom();
    const saveBtn = $("saveEditEpubBtn");
    saveBtn.disabled = true;
    saveBtn.textContent = "Menyimpan...";
    $("editEpubError").classList.add("hidden");

    const payload = {
      metadata: {
        title: $("editMetaTitle").value.trim(),
        creator: $("editMetaCreator").value.trim(),
        language: $("editMetaLanguage").value.trim(),
        publisher: $("editMetaPublisher").value.trim(),
        subject: $("editMetaSubject").value.trim(),
        date: $("editMetaDate").value.trim(),
        description: $("editMetaDescription").value.trim(),
      },
      chapters: editState.chapters
        .map((c) => ({ title: String(c.title || "").trim(), href: c.href || "content.xhtml", depth: c.depth || 0 }))
        .filter((c) => c.title),
      font: {
        font_family: $("editFontFamily").value.trim(),
        font_size_em: parseFloat($("editFontSize").value || "1.0"),
        line_height: parseFloat($("editLineHeight").value || "1.55"),
        text_align: $("editTextAlign").value,
      },
    };

    const formData = new FormData();
    formData.append("payload", JSON.stringify(payload));
    if (editState.coverFile) {
      formData.append("cover", editState.coverFile, editState.coverFile.name);
    }

    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(editState.jobId)}/edit/${encodeURIComponent(editState.filename)}`, {
        method: "POST",
        body: formData,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Gagal menyimpan perubahan (HTTP ${res.status})`);
      showToast(`Perubahan pada ${editState.filename} berhasil disimpan!`);
      closeEditEpubModal();
      if (!$("historyView").classList.contains("hidden")) {
        loadHistory();
      }
      refreshHistoryBadge();
    } catch (err) {
      $("editEpubError").textContent = err.message || "Gagal menyimpan perubahan.";
      $("editEpubError").classList.remove("hidden");
    } finally {
      saveBtn.disabled = false;
      saveBtn.textContent = "Simpan Perubahan";
    }
  });

  // Restore active job from localStorage when tab is reopened
  async function requestCancelJob(jobId, triggerBtn = null) {
    if (!jobId) return;
    if (!window.confirm(`Hentikan/batalkan proses konversi #${jobId}?`)) return;
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "Membatalkan...";
    }
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
      if (!res.ok) throw new Error(`Gagal membatalkan job (HTTP ${res.status})`);
      const job = await res.json();
      if (currentJobId === jobId) {
        $("progressStage").textContent = job.stage || "Membatalkan proses...";
        if (job.status === "cancelled") {
          clearInterval(pollTimer);
          renderResults(job);
          updateCtaState();
        }
      }
      showToast(job.status === "cancelled" ? `Job #${jobId} dibatalkan.` : `Permintaan pembatalan dikirim untuk #${jobId}.`);
      refreshHistoryBadge();
      if (!$("historyView").classList.contains("hidden")) {
        loadHistory();
      }
    } catch (err) {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = "Stop / Batalkan";
      }
      showToast(err.message || "Gagal membatalkan konversi.");
    }
  }

  if ($("cancelJobBtn")) {
    $("cancelJobBtn").addEventListener("click", () => {
      requestCancelJob(currentJobId, $("cancelJobBtn"));
    });
  }

  async function resumeJob(jobId) {
    if (!jobId) return;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
      if (!res.ok) {
        if (res.status === 404) saveActiveJobId(null);
        return;
      }
      const job = await res.json();
      currentJobId = job.job_id;
      saveActiveJobId(job.job_id);
      $("progressCard").classList.remove("hidden");
      $("progressPct").textContent = `${job.progress_pct || 0}%`;
      $("progressFill").style.width = `${job.progress_pct || 0}%`;
      const countLabel = job.total > 0 ? ` (${job.current}/${job.total})` : "";
      $("progressStage").textContent = `${job.stage || ""}${countLabel}`;
      renderBookProgress(job.books || []);
      if (Array.isArray(job.logs) && job.logs.length > 0) {
        $("logBox").textContent = job.logs.join("\n");
        $("logBox").scrollTop = $("logBox").scrollHeight;
      }
      const cancelBtn = $("cancelJobBtn");
      if (job.status === "completed" || job.status === "failed" || job.status === "cancelled") {
        if (cancelBtn) cancelBtn.classList.add("hidden");
        renderResults(job);
      } else {
        if (cancelBtn) {
          cancelBtn.classList.remove("hidden");
          cancelBtn.disabled = !!job.cancel_requested;
          cancelBtn.textContent = job.cancel_requested ? "Membatalkan..." : "Stop / Batalkan";
        }
        $("resultsCard").classList.add("hidden");
        $("progressTitle").textContent = "Memproses konversi...";
        startPolling(job.job_id);
      }
    } catch {}
  }

  // Also clear localStorage & refresh history after cleanup button runs
  $("cleanupBtn").addEventListener("click", () => {
    setTimeout(() => {
      if (!$("historyView").classList.contains("hidden")) loadHistory();
      else refreshHistoryBadge();
    }, 600);
  });

  function formatDurationShort(totalSeconds) {
    const s = Math.max(0, Math.floor(Number(totalSeconds) || 0));
    const days = Math.floor(s / 86400);
    const hrs = Math.floor((s % 86400) / 3600);
    const mins = Math.floor((s % 3600) / 60);
    const secs = s % 60;
    if (days > 0) return `${days}h ${hrs}j ${mins}m`;
    if (hrs > 0) return `${hrs}j ${mins}m ${secs}d`;
    if (mins > 0) return `${mins}m ${secs}d`;
    return `${secs}d`;
  }

  function formatTtlLabel(ttlSeconds) {
    const s = Math.max(0, Math.floor(Number(ttlSeconds) || 0));
    if (s <= 0) return "Nonaktif";
    if (s % 3600 === 0) return `${s / 3600} jam`;
    if (s % 60 === 0) return `${s / 60} menit`;
    return `${s} detik`;
  }

  function setChipLevel(el, level) {
    if (!el || !el.parentElement) return;
    el.parentElement.classList.remove("warn", "danger");
    if (level === "warn" || level === "danger") {
      el.parentElement.classList.add(level);
    }
  }

  async function loadServerStats() {
    const cpuEl = $("statCpu");
    if (!cpuEl) return;
    try {
      const res = await fetch("/api/system", { cache: "no-store" });
      if (!res.ok) return;
      const d = await res.json();

      if (d.cpu_load_1m !== null && d.cpu_load_1m !== undefined) {
        const pct = d.cpu_load_pct !== null && d.cpu_load_pct !== undefined ? ` (${d.cpu_load_pct}%)` : "";
        cpuEl.textContent = `${Number(d.cpu_load_1m).toFixed(2)} / ${d.cpu_cores}c${pct}`;
        const pctNum = Number(d.cpu_load_pct || 0);
        setChipLevel(cpuEl, pctNum >= 90 ? "danger" : pctNum >= 70 ? "warn" : "");
      } else {
        cpuEl.textContent = "N/A";
        setChipLevel(cpuEl, "");
      }

      const ramEl = $("statRam");
      if (ramEl) {
        if (d.ram_used_mb !== null && d.ram_total_mb) {
          const usedGb = (Number(d.ram_used_mb) / 1024).toFixed(2);
          const totalGb = (Number(d.ram_total_mb) / 1024).toFixed(2);
          ramEl.textContent = `${usedGb}/${totalGb} GB (${d.ram_percent}%)`;
          const rp = Number(d.ram_percent || 0);
          setChipLevel(ramEl, rp >= 90 ? "danger" : rp >= 75 ? "warn" : "");
        } else {
          ramEl.textContent = "N/A";
          setChipLevel(ramEl, "");
        }
      }

      const tempEl = $("statTemp");
      if (tempEl) {
        if (d.temp_c !== null && d.temp_c !== undefined) {
          const t = Number(d.temp_c);
          tempEl.textContent = `${t.toFixed(1)}°C`;
          setChipLevel(tempEl, t >= 80 ? "danger" : t >= 68 ? "warn" : "");
        } else {
          tempEl.textContent = "N/A";
          setChipLevel(tempEl, "");
        }
      }

      const upEl = $("statUptime");
      if (upEl) {
        upEl.textContent = formatDurationShort(d.app_uptime_seconds);
        if (d.system_uptime_seconds !== null && d.system_uptime_seconds !== undefined) {
          upEl.parentElement.title = `Uptime OS: ${formatDurationShort(d.system_uptime_seconds)} | Host: ${d.hostname || "-"}`;
        }
      }

      const ttlEl = $("statTtl");
      if (ttlEl) {
        const activeInfo = (d.active_jobs || d.queued_jobs)
          ? ` (${d.active_jobs} jalan, ${d.queued_jobs} antri)`
          : "";
        ttlEl.textContent = `${formatTtlLabel(d.job_ttl_seconds)}${activeInfo}`;
      }
    } catch (_err) {
      // ignore transient network errors during background poll
    }
  }

  let serverStatsTimer = null;
  function startServerStatsPolling() {
    loadServerStats();
    if (serverStatsTimer) clearInterval(serverStatsTimer);
    serverStatsTimer = setInterval(() => {
      if (!document.hidden) loadServerStats();
    }, 5000);
    const refreshBtn = $("refreshStatsBtn");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", () => loadServerStats());
    }
  }


  // Pre-conversion optional PDF editor modal
  let editPdfIndex = -1;
  let editPdfPageCount = 1;
  let editPdfCurrentPage = 1;
  let editPdfPreviewObjectUrl = "";

  function parsePageRangesToSet(spec, maxPages) {
    const result = new Set();
    const raw = String(spec || "").trim();
    if (!raw) return result;
    const limit = Math.max(1, Number(maxPages) || 1);
    raw.split(",").forEach((part) => {
      const token = part.trim();
      if (!token) return;
      if (token.includes("-")) {
        const bounds = token.split("-");
        if (bounds.length === 2) {
          const a = parseInt(bounds[0].trim(), 10);
          const b = parseInt(bounds[1].trim(), 10);
          if (!Number.isNaN(a) && !Number.isNaN(b)) {
            const start = Math.max(1, Math.min(a, b));
            const end = Math.min(limit, Math.max(a, b));
            for (let p = start; p <= end; p++) result.add(p);
          }
        }
      } else {
        const n = parseInt(token, 10);
        if (!Number.isNaN(n) && n >= 1 && n <= limit) result.add(n);
      }
    });
    return result;
  }

  function formatPageSetToRanges(pageSet) {
    const sorted = Array.from(pageSet).sort((a, b) => a - b);
    if (sorted.length === 0) return "";
    const parts = [];
    let start = sorted[0];
    let prev = sorted[0];
    for (let i = 1; i < sorted.length; i++) {
      const cur = sorted[i];
      if (cur === prev + 1) {
        prev = cur;
      } else {
        parts.push(start === prev ? String(start) : `${start}-${prev}`);
        start = cur;
        prev = cur;
      }
    }
    parts.push(start === prev ? String(start) : `${start}-${prev}`);
    return parts.join(", ");
  }

  function updatePdfDeleteUi() {
    const inputEl = $("pdfDeletePages");
    const btn = $("pdfToggleDeletePageBtn");
    const overlay = $("pdfDeletedOverlay");
    const stage = $("pdfCropStage");
    const summary = $("pdfDeleteSummary");
    if (!inputEl || !btn) return;

    const delSet = parsePageRangesToSet(inputEl.value, editPdfPageCount);
    const isDeleted = delSet.has(editPdfCurrentPage);

    btn.textContent = isDeleted
      ? `Batalkan Hapus Hal. ${editPdfCurrentPage}`
      : `Hapus Hal. ${editPdfCurrentPage}`;
    btn.classList.toggle("btn-danger-active", isDeleted);
    btn.classList.toggle("btn-danger-outline", !isDeleted);

    if (overlay) overlay.classList.toggle("hidden", !isDeleted);
    if (stage) stage.classList.toggle("is-marked-deleted", isDeleted);

    if (summary) {
      if (delSet.size > 0) {
        summary.textContent = `${delSet.size} halaman akan dihapus: ${formatPageSetToRanges(delSet)}`;
        summary.classList.remove("hidden");
      } else {
        summary.textContent = "";
        summary.classList.add("hidden");
      }
    }
  }

  function closeEditPdfModal() {
    const modal = $("editPdfModal");
    if (modal) modal.classList.add("hidden");
    if (editPdfPreviewObjectUrl) {
      URL.revokeObjectURL(editPdfPreviewObjectUrl);
      editPdfPreviewObjectUrl = "";
    }
    editPdfIndex = -1;
  }

  function updateCropRectFromInputs() {
    const rect = $("pdfCropRect");
    if (!rect) return;
    if ($("pdfCropUnit").value !== "percent") {
      rect.classList.add("hidden");
      return;
    }
    const t = Math.max(0, Math.min(45, parseFloat($("pdfCropTop").value) || 0));
    const r = Math.max(0, Math.min(45, parseFloat($("pdfCropRight").value) || 0));
    const b = Math.max(0, Math.min(45, parseFloat($("pdfCropBottom").value) || 0));
    const l = Math.max(0, Math.min(45, parseFloat($("pdfCropLeft").value) || 0));
    if (t === 0 && r === 0 && b === 0 && l === 0) {
      rect.classList.add("hidden");
      return;
    }
    rect.style.top = `${t}%`;
    rect.style.right = `${r}%`;
    rect.style.bottom = `${b}%`;
    rect.style.left = `${l}%`;
    rect.classList.remove("hidden");
  }

  async function loadPdfPreviewPage(pageNum) {
    const file = selectedPdfs[editPdfIndex];
    if (!file) return;
    const clamped = Math.max(1, Math.min(editPdfPageCount || 1, Number(pageNum) || 1));
    editPdfCurrentPage = clamped;
    $("pdfPreviewPageInput").value = String(clamped);
    updatePdfDeleteUi();
    $("pdfPreviewLoading").classList.remove("hidden");
    $("pdfPreviewLoading").textContent = `Memuat preview halaman ${clamped}...`;
    $("pdfCropStage").classList.add("hidden");

    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("page", String(clamped));
      const res = await fetch("/api/pdf/preview", { method: "POST", body: fd });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Gagal merender preview halaman.");
      }
      const totalHdr = Number(res.headers.get("X-PDF-Page-Count") || "0");
      if (totalHdr > 0) {
        editPdfPageCount = totalHdr;
        $("pdfPreviewPageTotal").textContent = `/ ${editPdfPageCount}`;
        $("pdfPreviewPageInput").max = String(editPdfPageCount);
      }
      const blob = await res.blob();
      if (editPdfPreviewObjectUrl) URL.revokeObjectURL(editPdfPreviewObjectUrl);
      editPdfPreviewObjectUrl = URL.createObjectURL(blob);
      const img = $("pdfCropImg");
      img.onload = () => {
        $("pdfPreviewLoading").classList.add("hidden");
        $("pdfCropStage").classList.remove("hidden");
        updateCropRectFromInputs();
        updatePdfDeleteUi();
      };
      img.src = editPdfPreviewObjectUrl;
    } catch (err) {
      $("pdfPreviewLoading").textContent = `Preview tidak tersedia: ${err.message || err}`;
    }
  }

  function renderPdfMetaGrid(info) {
    const grid = $("editPdfMetaGrid");
    if (!grid) return;
    const m = info.metadata || {};
    const sz = info.first_page_size;
    const sizeText = sz ? `${sz.width_mm} × ${sz.height_mm} mm (${sz.width_pt} × ${sz.height_pt} pt)` : "-";
    const items = [
      ["Halaman", `${info.page_count || 0}${info.encrypted ? " (terenkripsi)" : ""}`],
      ["Ukuran Hal. 1", sizeText],
      ["Judul", m.title || "-"],
      ["Penulis", m.author || "-"],
      ["Subjek", m.subject || "-"],
      ["Creator", m.creator || "-"],
      ["Producer", m.producer || "-"],
    ];
    grid.innerHTML = items
      .map(
        ([label, val]) =>
          `<div class="pdf-meta-item"><strong>${escapeHtml(label)}</strong><span>${escapeHtml(val)}</span></div>`
      )
      .join("");
  }

  async function openEditPdfModal(idx) {
    const file = selectedPdfs[idx];
    if (!file) return;
    editPdfIndex = idx;

    $("editPdfSubtitle").textContent = `${file.name} (${formatBytes(file.size)})`;
    $("editPdfMetaGrid").innerHTML = "";
    $("editPdfLoading").classList.remove("hidden");
    $("editPdfLoading").textContent = "Membaca metadata PDF...";
    $("pdfDeletePages").value = "";
    updatePdfDeleteUi();
    $("pdfCropScope").value = "all";
    $("pdfCropPages").value = "";
    $("pdfCropPagesWrap").classList.add("hidden");
    $("pdfCropUnit").value = "percent";
    ["pdfCropTop", "pdfCropRight", "pdfCropBottom", "pdfCropLeft"].forEach((id) => {
      $(id).value = "0";
      $(id).max = "45";
    });
    $("editPdfModal").classList.remove("hidden");

    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch("/api/pdf/inspect", { method: "POST", body: fd });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Gagal membaca metadata PDF.");
      renderPdfMetaGrid(data);
      editPdfPageCount = Math.max(1, Number(data.page_count || 1));
      editPdfCurrentPage = 1;
      $("pdfPreviewPageTotal").textContent = `/ ${editPdfPageCount}`;
      $("pdfPreviewPageInput").max = String(editPdfPageCount);
      $("pdfPreviewPageInput").value = "1";
      $("editPdfLoading").classList.add("hidden");
      loadPdfPreviewPage(1);
    } catch (err) {
      $("editPdfLoading").textContent = `Gagal membaca metadata: ${err.message || err}`;
    }
  }

  async function submitEditPdf(mode) {
    const file = selectedPdfs[editPdfIndex];
    if (!file) return;

    const dlBtn = $("downloadEditPdfBtn");
    const applyBtn = $("applyEditPdfBtn");
    dlBtn.disabled = true;
    applyBtn.disabled = true;

    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("delete_pages", $("pdfDeletePages").value.trim());
      fd.append("crop_scope", $("pdfCropScope").value);
      fd.append("crop_pages", $("pdfCropPages").value.trim());
      fd.append("crop_unit", $("pdfCropUnit").value);
      fd.append("crop_top", $("pdfCropTop").value || "0");
      fd.append("crop_right", $("pdfCropRight").value || "0");
      fd.append("crop_bottom", $("pdfCropBottom").value || "0");
      fd.append("crop_left", $("pdfCropLeft").value || "0");

      const res = await fetch("/api/pdf/edit", { method: "POST", body: fd });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || "Gagal memproses edit PDF.");
      }
      const blob = await res.blob();
      const outName = res.headers.get("X-PDF-Filename") || file.name.replace(/\.pdf$/i, "_edited.pdf");
      const outPages = res.headers.get("X-PDF-Output-Pages") || "?";
      const deletedCount = Number(res.headers.get("X-PDF-Deleted-Count") || "0");
      const croppedCount = Number(res.headers.get("X-PDF-Cropped-Count") || "0");

      if (mode === "download") {
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = outName;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1500);
        showToast(`PDF hasil edit diunduh (${outPages} hal, hapus ${deletedCount}, crop ${croppedCount}).`);
      } else {
        const editedFile = new File([blob], outName, { type: "application/pdf", lastModified: Date.now() });
        editedFile._edited = true;
        selectedPdfs[editPdfIndex] = editedFile;
        renderPdfList();
        closeEditPdfModal();
        showToast(`PDF diperbarui untuk konversi (${outPages} hal, hapus ${deletedCount}, crop ${croppedCount}).`);
      }
    } catch (err) {
      showToast(err.message || "Terjadi kesalahan saat mengedit PDF.");
    } finally {
      dlBtn.disabled = false;
      applyBtn.disabled = false;
    }
  }

  if ($("editPdfModal")) {
    $("closeEditPdfBtn").addEventListener("click", closeEditPdfModal);
    $("cancelEditPdfBtn").addEventListener("click", closeEditPdfModal);
    $("editPdfModal").addEventListener("click", (e) => {
      if (e.target === $("editPdfModal")) closeEditPdfModal();
    });
    $("pdfCropScope").addEventListener("change", () => {
      const isSelected = $("pdfCropScope").value === "selected";
      $("pdfCropPagesWrap").classList.toggle("hidden", !isSelected);
    });
    $("pdfCropUnit").addEventListener("change", () => {
      const isPct = $("pdfCropUnit").value === "percent";
      ["pdfCropTop", "pdfCropRight", "pdfCropBottom", "pdfCropLeft"].forEach((id) => {
        $(id).max = isPct ? "45" : "500";
      });
      updateCropRectFromInputs();
    });
    ["pdfCropTop", "pdfCropRight", "pdfCropBottom", "pdfCropLeft"].forEach((id) => {
      $(id).addEventListener("input", updateCropRectFromInputs);
    });
    $("pdfPrevPageBtn").addEventListener("click", () => {
      if (editPdfCurrentPage > 1) loadPdfPreviewPage(editPdfCurrentPage - 1);
    });
    $("pdfNextPageBtn").addEventListener("click", () => {
      if (editPdfCurrentPage < editPdfPageCount) loadPdfPreviewPage(editPdfCurrentPage + 1);
    });
    $("pdfPreviewPageInput").addEventListener("change", (e) => {
      loadPdfPreviewPage(Number(e.target.value) || 1);
    });
    $("pdfDeletePages").addEventListener("input", updatePdfDeleteUi);
    $("pdfToggleDeletePageBtn").addEventListener("click", () => {
      const inputEl = $("pdfDeletePages");
      const delSet = parsePageRangesToSet(inputEl.value, editPdfPageCount);
      if (delSet.has(editPdfCurrentPage)) {
        delSet.delete(editPdfCurrentPage);
        showToast(`Halaman ${editPdfCurrentPage} batal dihapus.`);
      } else {
        if (delSet.size >= Math.max(1, editPdfPageCount) - 1 && editPdfPageCount > 0) {
          showToast("Minimal 1 halaman harus tersisa di PDF.");
          return;
        }
        delSet.add(editPdfCurrentPage);
        showToast(`Halaman ${editPdfCurrentPage} ditandai untuk dihapus.`);
      }
      inputEl.value = formatPageSetToRanges(delSet);
      updatePdfDeleteUi();
    });
    $("pdfResetCropBtn").addEventListener("click", () => {
      ["pdfCropTop", "pdfCropRight", "pdfCropBottom", "pdfCropLeft"].forEach((id) => {
        $(id).value = "0";
      });
      updateCropRectFromInputs();
    });

    // Pointer-based drag-to-crop (mouse & touch)
    const stage = $("pdfCropStage");
    let dragActive = false;
    let dragStartX = 0;
    let dragStartY = 0;

    function clampVal(v, min, max) {
      return Math.max(min, Math.min(max, v));
    }

    function applyDragRect(clientX, clientY) {
      const bounds = stage.getBoundingClientRect();
      if (bounds.width <= 0 || bounds.height <= 0) return;
      const curX = clampVal(clientX - bounds.left, 0, bounds.width);
      const curY = clampVal(clientY - bounds.top, 0, bounds.height);
      const x1 = Math.min(dragStartX, curX);
      const x2 = Math.max(dragStartX, curX);
      const y1 = Math.min(dragStartY, curY);
      const y2 = Math.max(dragStartY, curY);
      if ((x2 - x1) < 8 || (y2 - y1) < 8) return;

      const leftPct = Math.round(((x1 / bounds.width) * 100) * 2) / 2;
      const rightPct = Math.round((((bounds.width - x2) / bounds.width) * 100) * 2) / 2;
      const topPct = Math.round(((y1 / bounds.height) * 100) * 2) / 2;
      const bottomPct = Math.round((((bounds.height - y2) / bounds.height) * 100) * 2) / 2;

      $("pdfCropUnit").value = "percent";
      ["pdfCropTop", "pdfCropRight", "pdfCropBottom", "pdfCropLeft"].forEach((id) => {
        $(id).max = "45";
      });
      $("pdfCropLeft").value = String(clampVal(leftPct, 0, 45));
      $("pdfCropRight").value = String(clampVal(rightPct, 0, 45));
      $("pdfCropTop").value = String(clampVal(topPct, 0, 45));
      $("pdfCropBottom").value = String(clampVal(bottomPct, 0, 45));
      updateCropRectFromInputs();
    }

    stage.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 && e.pointerType === "mouse") return;
      const bounds = stage.getBoundingClientRect();
      if (bounds.width <= 0 || bounds.height <= 0) return;
      dragActive = true;
      dragStartX = clampVal(e.clientX - bounds.left, 0, bounds.width);
      dragStartY = clampVal(e.clientY - bounds.top, 0, bounds.height);
      if (stage.setPointerCapture) {
        try { stage.setPointerCapture(e.pointerId); } catch (_err) {}
      }
      e.preventDefault();
    });
    stage.addEventListener("pointermove", (e) => {
      if (!dragActive) return;
      applyDragRect(e.clientX, e.clientY);
    });
    ["pointerup", "pointercancel"].forEach((evName) => {
      stage.addEventListener(evName, (e) => {
        if (!dragActive) return;
        applyDragRect(e.clientX, e.clientY);
        dragActive = false;
        if (stage.releasePointerCapture) {
          try { stage.releasePointerCapture(e.pointerId); } catch (_err) {}
        }
      });
    });
    $("downloadEditPdfBtn").addEventListener("click", () => submitEditPdf("download"));
    $("applyEditPdfBtn").addEventListener("click", () => submitEditPdf("apply"));
  }


  loadLayoutSettings();
  loadHealth();
  startServerStatsPolling();

  refreshHistoryBadge();
  const savedJobId = getSavedActiveJobId();
  if (savedJobId) {
    resumeJob(savedJobId);
  }
})();
