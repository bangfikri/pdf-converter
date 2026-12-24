// Page geometry comes from inspect. Only nearby pages own a canvas or render task.
const vendor = "/static/vendor/pdfjs-6.5.438/";
const gap = 36;
const inset = 18;
const handles = {
  nw: "Kiri atas", n: "Atas", ne: "Kanan atas", e: "Kanan",
  se: "Kanan bawah", s: "Bawah", sw: "Kiri bawah", w: "Kiri",
};
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

export class PdfPreview {
  constructor(file, sizes, onPage, onCrop) {
    this.file = file;
    this.sizes = sizes;
    this.onPage = onPage;
    this.onCrop = onCrop;
    this.wrap = document.getElementById("pdfCropStageWrap");
    this.list = document.getElementById("pdfPageList");
    this.pages = new Map();
    this.controller = new AbortController();
    const signal = this.controller.signal;
    this.wrap.addEventListener("scroll", () => {
      if (!this.frame) this.frame = requestAnimationFrame(() => this.refresh());
    }, { signal });
    this.list.addEventListener("pointerdown", e => this.startDrag(e), { signal });
    this.list.addEventListener("pointermove", e => this.moveDrag(e), { signal });
    for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
      this.list.addEventListener(event, e => {
        if (this.drag?.id === e.pointerId) {
          this.drag = null;
          this.setDrawing(false);
        }
      }, { signal });
    }
    this.zoom = 100;
    this.resize = new ResizeObserver(() => this.layout(this.zoom));
    this.resize.observe(this.wrap);
    this.layout(100);
  }

  async open() {
    const pdfjs = await import(vendor + "pdf.min.mjs");
    if (this.closed) return;
    pdfjs.GlobalWorkerOptions.workerSrc = vendor + "pdf.worker.min.mjs";
    const data = await this.file.arrayBuffer();
    if (this.closed) return;
    this.loading = pdfjs.getDocument({
      data, useWasm: false, wasmUrl: vendor, useWorkerFetch: true,
      isEvalSupported: false, stopAtErrors: true,
    });
    this.doc = await this.loading.promise;
    if (!this.closed) this.renderNext();
  }

  close() {
    this.closed = true;
    this.controller.abort();
    this.resize.disconnect();
    cancelAnimationFrame(this.frame);
    this.clearPages();
    this.loading?.destroy().catch(() => {});
    this.list.removeAttribute("style");
    this.setDrawing(false);
  }

  clearPages() {
    for (const page of this.pages.values()) this.remove(page);
    this.drag = null;
  }

  remove(page) {
    page.task?.cancel();
    page.request?.abort();
    if (page.canvas) page.canvas.width = page.canvas.height = 0;
    page.stage.remove();
    this.pages.delete(page.number);
  }

  // Binary search avoids a full document walk for each wheel event.
  indexAt(y) {
    let lo = 0, hi = this.sizes.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (this.tops[mid] <= y) lo = mid;
      else hi = mid - 1;
    }
    return lo;
  }

  layout(percent) {
    const zoom = clamp(percent, 50, 250);
    const width = Math.max(1, (this.wrap.clientWidth - 2 * inset) * zoom / 100);
    if (this.width === width && this.zoom === zoom && this.height === this.wrap.clientHeight) return;
    const mid = this.wrap.clientHeight / 2;
    const y = this.wrap.scrollTop + (this.height || 0) / 2;
    const index = this.tops ? this.indexAt(y) : 0;
    const fraction = this.width ? (y - this.tops[index]) / this.width : 0;
    const x = this.width ? (this.wrap.scrollLeft + this.wrap.clientWidth / 2 - this.left) / this.width : 0.5;
    this.clearPages();
    this.zoom = zoom;
    this.width = width;
    this.height = this.wrap.clientHeight;
    this.left = Math.max(inset, (this.wrap.clientWidth - width) / 2);
    this.heights = this.sizes.map(([w, h]) => width * h / w);
    // Leave enough space to center even the first/last short landscape page.
    let top = Math.max(gap, mid - this.heights[0] / 2);
    this.tops = this.heights.map(height => {
      const position = top;
      top += height + gap;
      return position;
    });
    top += Math.max(0, mid - this.heights[this.heights.length - 1] / 2 - gap);
    this.list.style.width = (width + this.left * 2) + "px";
    this.list.style.height = top + "px";
    this.wrap.scrollTop = this.tops[index] + fraction * width - mid;
    this.wrap.scrollLeft = this.left + x * width - this.wrap.clientWidth / 2;
    document.getElementById("pdfZoomReset").textContent = zoom + "%";
    document.getElementById("pdfZoomOut").disabled = zoom === 50;
    document.getElementById("pdfZoomIn").disabled = zoom === 250;
    this.refresh();
  }

  goTo(number) {
    const i = clamp(Math.round(number) || 1, 1, this.sizes.length) - 1;
    const offset = this.heights[i] + gap * 2 > this.wrap.clientHeight ? gap : (this.wrap.clientHeight - this.heights[i]) / 2;
    this.wrap.scrollTop = this.tops[i] - offset;
    this.refresh();
  }

  refresh() {
    cancelAnimationFrame(this.frame);
    this.frame = null;
    const start = this.wrap.scrollTop;
    const end = start + this.wrap.clientHeight;
    const first = this.indexAt(start - 120);
    const last = this.indexAt(end + 120);
    for (const page of this.pages.values()) {
      if (page.number < first + 1 || page.number > last + 1) this.remove(page);
    }
    for (let i = first; i <= last; i++) {
      if (!this.pages.has(i + 1)) this.add(i);
    }
    const active = start <= 1 ? 1 : end >= this.wrap.scrollHeight - 1 ? this.sizes.length :
      this.indexAt((start + end) / 2 + gap / 2) + 1;
    this.activate(active);
    this.renderNext();
  }

  activate(number) {
    if (this.current === number) return;
    this.current = number;
    this.onPage(number);
    this.paint();
  }

  add(index) {
    const number = index + 1;
    const stage = document.createElement("div");
    stage.className = "pdf-crop-stage";
    stage.dataset.page = number;
    Object.assign(stage.style, {
      top: this.tops[index] + "px", left: this.left + "px",
      width: this.width + "px", height: this.heights[index] + "px",
    });
    stage.innerHTML = '<span class="pdf-page-label"></span><div class="pdf-page-status">Memuat…</div>' +
      '<div class="pdf-crop-shade"></div><div class="pdf-crop-rect"></div>' +
      '<div class="pdf-deleted-overlay hidden"><span class="pdf-deleted-badge">Akan Dihapus</span></div>';
    stage.querySelector(".pdf-page-label").textContent = "Halaman " + number;
    const rect = stage.querySelector(".pdf-crop-rect");
    for (const [edge, title] of Object.entries(handles)) {
      const handle = document.createElement("span");
      handle.className = "pdf-crop-handle";
      handle.dataset.edge = edge;
      handle.title = title;
      handle.style.left = edge.includes("w") ? "0%" : edge.includes("e") ? "100%" : "50%";
      handle.style.top = edge.includes("n") ? "0%" : edge.includes("s") ? "100%" : "50%";
      handle.style.cursor = edge + "-resize";
      rect.append(handle);
    }
    const page = { number, stage, rect, status: stage.querySelector(".pdf-page-status") };
    this.pages.set(number, page);
    this.list.append(stage);
    if (this.options) this.paintPage(page);
  }

  async renderNext() {
    if (this.closed || this.busy || (!this.doc && !this.failed)) return;
    const page = [...this.pages.values()].filter(p => !p.started)
      .sort((a, b) => Math.abs(a.number - this.current) - Math.abs(b.number - this.current))[0];
    if (!page) return;
    page.started = true;
    this.busy = true;
    let source;
    try {
      if (!this.doc) throw new Error("Local renderer unavailable");
      source = await this.doc.getPage(page.number);
      if (!page.stage.isConnected) return;
      const base = source.getViewport({ scale: 1 });
      const scale = Math.min(
        this.width * Math.min(devicePixelRatio || 1, 2) / base.width,
        Math.sqrt(2_000_000 / (base.width * base.height)),
        8192 / Math.max(base.width, base.height)
      );
      const viewport = source.getViewport({ scale });
      const canvas = document.createElement("canvas");
      page.canvas = canvas;
      canvas.width = Math.ceil(viewport.width);
      canvas.height = Math.ceil(viewport.height);
      canvas.setAttribute("aria-label", "Halaman PDF " + page.number);
      page.task = source.render({ canvasContext: canvas.getContext("2d"), viewport });
      await page.task.promise;
      if (page.stage.isConnected) {
        page.stage.prepend(canvas);
        page.status.remove();
      }
    } catch {
      if (page.stage.isConnected) this.offerFallback(page);
    } finally {
      page.task = null;
      source?.cleanup();
      this.busy = false;
      this.renderNext();
    }
  }

  // Explicit fallback only. Never send a PDF for every scroll event.
  offerFallback(page) {
    page.status.textContent = "Pratinjau lokal tidak tersedia. ";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-secondary btn-sm";
    button.textContent = "Muat halaman dari server";
    page.status.append(button);
    button.onclick = async () => {
      button.disabled = true;
      page.request = new AbortController();
      const form = new FormData();
      form.append("file", this.file);
      form.append("page", page.number);
      try {
        const res = await fetch("/api/pdf/preview", { method: "POST", body: form, signal: page.request.signal });
        if (!res.ok) throw new Error();
        const url = URL.createObjectURL(await res.blob());
        try {
          const img = new Image();
          img.src = url;
          img.alt = "Halaman PDF " + page.number;
          await img.decode();
          page.stage.prepend(img);
          page.status.remove();
        } finally {
          URL.revokeObjectURL(url);
        }
      } catch {
        button.textContent = "Gagal memuat. Coba lagi";
        button.disabled = false;
      }
    };
  }

  paint(options = this.options) {
    if (!options) return;
    this.options = options;
    for (const page of this.pages.values()) this.paintPage(page);
  }

  paintPage({ number, stage, rect }) {
    const { deleted, selected, margins, unit } = this.options;
    const removed = deleted.has(number);
    const enabled = !removed && (!selected || selected.has(number));
    stage.classList.toggle("is-marked-deleted", removed);
    stage.classList.toggle("is-current", number === this.current);
    stage.querySelector(".pdf-deleted-overlay").classList.toggle("hidden", !removed);
    rect.hidden = !enabled;
    const shade = stage.querySelector(".pdf-crop-shade");
    shade.hidden = !enabled;
    if (!enabled) return;
    const [width, height] = this.sizes[number - 1];
    const percentages = margins.map((value, i) => unit === "pt" ?
      value * 100 / (i % 2 ? width : height) : clamp(value, 0, 45));
    rect.style.inset = percentages.map(v => v + "%").join(" ");
    const [t, r, b, l] = percentages;
    const x = 100 - r, y = 100 - b;
    shade.style.clipPath = 'polygon(evenodd, 0 0,100% 0,100% 100%,0 100%,0 0,' +
      [l + "% " + t + "%", l + "% " + y + "%", x + "% " + y + "%", x + "% " + t + "%", l + "% " + t + "%"].join(",") + ")";
  }

  setDrawing(enabled) {
    this.list.classList.toggle("is-drawing", enabled);
    document.getElementById("pdfDrawCrop").setAttribute("aria-pressed", String(enabled));
  }

  startDrag(e) {
    const stage = e.target.closest(".pdf-crop-stage");
    if (!stage || !this.options || !e.isPrimary || e.button !== 0 || e.target.closest("button")) return;
    const number = Number(stage.dataset.page);
    this.activate(number);
    if (this.pages.get(number).rect.hidden) return;
    const edge = e.target.dataset.edge;
    if (!edge && e.pointerType === "touch" && !this.list.classList.contains("is-drawing")) return;
    this.drag = { id: e.pointerId, edge, number, x: e.clientX, y: e.clientY,
      bounds: stage.getBoundingClientRect(), initial: [...this.options.margins] };
    this.list.setPointerCapture(e.pointerId);
    e.preventDefault();
  }

  moveDrag(e) {
    const drag = this.drag;
    if (!drag || drag.id !== e.pointerId) return;
    const { edge, bounds, number, x, y, initial } = drag;
    const [width, height] = this.sizes[number - 1];
    const dx = e.clientX - x, dy = e.clientY - y;
    if (!edge && (Math.abs(dx) < 8 || Math.abs(dy) < 8)) return;
    const delta = [dy, -dx, -dy, dx];
    const drawn = [Math.min(y, e.clientY) - bounds.top, bounds.right - Math.max(x, e.clientX),
      bounds.bottom - Math.max(y, e.clientY), Math.min(x, e.clientX) - bounds.left];
    const values = initial.map((value, i) => {
      if (edge && !edge.includes("nesw"[i])) return value;
      const points = this.options.unit === "pt";
      const size = points ? (i % 2 ? width : height) : 100;
      const scale = size / (i % 2 ? bounds.width : bounds.height);
      const next = edge ? value + delta[i] * scale : drawn[i] * scale;
      return clamp(Math.round(next * 2) / 2, 0, points ? Math.min(500, size * 0.45) : 45);
    });
    this.onCrop(values);
  }
}
