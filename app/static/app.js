"use strict";

(() => {
  const API = "/api/erus";
  const KEY_STORE = "erus.apiKey";
  const POLL_MS = 5000;
  const KIND_LABEL = { video: "Video → Anime", text: "Text → Character", photo: "Photo → Video" };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  const state = {
    key: localStorage.getItem(KEY_STORE) || "",
    limits: { max_upload_mb: 4, max_video_seconds: 15, max_prompt_chars: 1500, direct_uploads: false },
    engines: {},
    jobs: new Map(),
    pollTimer: null,
  };

  // ---------------------------------------------------------------- API
  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (state.key) headers.set("X-API-Key", state.key);
    let res;
    try {
      res = await fetch(API + path, { ...options, headers });
    } catch {
      throw new Error("Network error. Check your connection and try again.");
    }
    let body = null;
    try { body = await res.json(); } catch { /* empty body */ }
    if (!res.ok) {
      const err = new Error(errorText(res.status, body));
      err.status = res.status;
      throw err;
    }
    return body;
  }

  function errorText(status, body) {
    const detail = body && body.detail;
    if (Array.isArray(detail)) {
      return detail.map((d) => `${(d.loc || []).slice(-1)[0] || "input"}: ${d.msg}`).join("; ");
    }
    if (typeof detail === "string") return detail;
    if (status === 413) return "That file is too large. Upload it somewhere and use the URL option.";
    return `Something went wrong (HTTP ${status}).`;
  }

  // ---------------------------------------------------------------- API key
  const keyDialog = $("#keyDialog");
  const keyInput = $("#keyInput");

  function renderKey() {
    $("#keyDot").classList.toggle("is-ok", Boolean(state.key));
    $("#keyLabel").textContent = state.key ? "Key saved" : "Add API key";
  }

  function openKeyDialog() {
    keyInput.value = state.key;
    keyDialog.showModal();
    keyInput.focus();
  }

  $("#keyBtn").addEventListener("click", openKeyDialog);
  keyDialog.addEventListener("close", () => {
    const action = keyDialog.returnValue;
    if (action === "save" && keyInput.value.trim()) {
      state.key = keyInput.value.trim();
      localStorage.setItem(KEY_STORE, state.key);
      loadJobs();
    } else if (action === "clear") {
      state.key = "";
      localStorage.removeItem(KEY_STORE);
      state.jobs.clear();
      renderJobs();
    }
    renderKey();
  });

  // ---------------------------------------------------------------- tabs
  const tabs = $$(".tab");

  function selectTab(tab) {
    tabs.forEach((t) => {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      $("#" + t.getAttribute("aria-controls")).hidden = !on;
    });
    hideNotice();
  }

  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (e) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (!step) return;
      const next = tabs[(i + step + tabs.length) % tabs.length];
      next.focus();
      selectTab(next);
    });
  });

  // ---------------------------------------------------------------- forms
  function setSource(form, value) {
    $$("[data-src]", form).forEach((el) => {
      const on = el.dataset.src === value;
      el.hidden = !on;
      $$("input", el).forEach((input) => { input.disabled = !on; });
    });
  }

  $$(".source-toggle").forEach((group) => {
    const form = group.closest("form");
    group.addEventListener("change", (e) => setSource(form, e.target.value));
    setSource(form, "file");
  });

  $$(".drop").forEach((drop) => {
    const input = $("input[type=file]", drop);
    const label = $(".drop__text strong", drop);
    const original = label.textContent;
    const preview = $(".drop__preview", drop);

    ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.add("is-over")));
    ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove("is-over")));

    input.addEventListener("change", () => {
      const file = input.files[0];
      drop.classList.toggle("has-file", Boolean(file));
      label.textContent = file ? file.name : original;
      if (preview) {
        if (preview.src) URL.revokeObjectURL(preview.src);
        preview.hidden = !file;
        if (file) preview.src = URL.createObjectURL(file);
      }
      const kind = input.name === "photo" ? "photo" : "video";
      const maxMb = fileLimitMb(kind);
      if (file && file.size > maxMb * 1024 * 1024) {
        showNotice(`That file is over ${maxMb} MB. Use a smaller file, or upload it somewhere and use “From URL”.`);
      } else {
        hideNotice();
      }
    });
  });

  $$("[data-counter]").forEach((counter) => {
    const field = counter.closest(".field").querySelector("textarea, input");
    const update = () => {
      const max = state.limits.max_prompt_chars;
      counter.textContent = `${field.value.length} / ${max}`;
      counter.classList.toggle("is-over", field.value.length > max);
    };
    field.addEventListener("input", update);
    counter.update = update;
    update();
  });

  // Largest file the browser can send: direct-to-storage when available,
  // otherwise through the API (limited by Vercel's request body cap).
  function fileLimitMb(kind) {
    const l = state.limits;
    if (!l.direct_uploads) return l.max_upload_mb;
    return kind === "photo" ? l.max_direct_photo_mb : l.max_direct_video_mb;
  }

  function formatMb(mb) {
    return mb >= 1024 ? `${+(mb / 1024).toFixed(1)} GB` : `${mb} MB`;
  }

  function renderLimits() {
    const { max_video_seconds: secs } = state.limits;
    $$('[data-limit="upload"]').forEach((el) => {
      const kind = el.closest(".drop").querySelector("input").name === "photo" ? "photo" : "video";
      el.textContent = `${el.textContent.split(" · ")[0]} · up to ${formatMb(fileLimitMb(kind))}`;
    });
    $$('[data-limit="seconds"]').forEach((el) => {
      el.textContent = `Clips are limited to ${secs} seconds.`;
    });
    $$("[data-counter]").forEach((c) => c.update && c.update());
    tabs.forEach((t) => {
      const off = state.engines[t.dataset.engine] === false;
      t.classList.toggle("is-off", off);
      t.title = off ? "Not available right now" : "";
      const panel = $("#" + t.getAttribute("aria-controls"));
      const button = $(".go", panel);
      button.disabled = off;
      if (off) button.textContent = "Not available right now";
    });
    // Open on the first feature that is actually available.
    const current = tabs.find((t) => t.getAttribute("aria-selected") === "true");
    if (current && current.classList.contains("is-off")) {
      const firstOn = tabs.find((t) => !t.classList.contains("is-off"));
      if (firstOn) selectTab(firstOn);
    }
  }

  function missingInput(form) {
    const toggle = $(".source-toggle input:checked", form);
    if (!toggle) return null;
    const what = form.dataset.endpoint === "photo-to-video" ? "photo" : "video";
    if (toggle.value === "file") {
      const file = $("input[type=file]", form).files[0];
      return file ? null : `Choose a ${what} first.`;
    }
    const url = $("input[type=url]", form).value.trim();
    return url ? null : `Paste a link to the ${what} first.`;
  }

  function renderStyles(styles) {
    $$("[data-styles]").forEach((box) => {
      box.replaceChildren(
        ...styles.map((s, i) => {
          const label = document.createElement("label");
          label.className = "chip";
          label.title = s.description;
          const input = document.createElement("input");
          input.type = "radio";
          input.name = "style";
          input.value = s.name;
          input.checked = i === 0;
          const span = document.createElement("span");
          span.textContent = s.name;
          label.append(input, span);
          return label;
        }),
      );
    });
  }

  // ---------------------------------------------------------------- direct uploads
  const CONTENT_TYPES = {
    mp4: "video/mp4", mov: "video/quicktime", webm: "video/webm", m4v: "video/x-m4v",
    jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp",
  };
  const EXT_FOR_TYPE = { "video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm", "video/x-m4v": "m4v",
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp" };
  let blobClient = null;

  async function uploadDirect(file, kind, onProgress) {
    blobClient = blobClient || (await import("/static/vendor/blob-client.js"));
    let ext = (file.name.split(".").pop() || "").toLowerCase();
    if (!CONTENT_TYPES[ext]) ext = EXT_FOR_TYPE[file.type] || "";
    if (!CONTENT_TYPES[ext]) throw new Error("That file type is not supported.");
    const base = (file.name.replace(/\.[^.]*$/, "").replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^[^A-Za-z0-9]+/, "") || kind).slice(0, 60);
    const blob = await blobClient.upload(`erus-uploads/${kind}/${base}.${ext}`, file, {
      access: "public",
      handleUploadUrl: API + "/uploads",
      headers: { "X-API-Key": state.key },
      contentType: CONTENT_TYPES[ext],
      multipart: file.size > 50 * 1024 * 1024,
      onUploadProgress: ({ percentage }) => onProgress(Math.round(percentage)),
    });
    return blob.url;
  }

  const notice = $("#notice");
  function showNotice(text, ok = false) {
    notice.textContent = text;
    notice.classList.toggle("is-ok", ok);
    notice.hidden = false;
  }
  function hideNotice() { notice.hidden = true; }

  $$("form.panel").forEach((form) => {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const missing = missingInput(form);
      if (missing) { showNotice(missing); return; }
      if (!state.key) { openKeyDialog(); return; }

      const data = new FormData(form);
      for (const [name, value] of [...data.entries()]) {
        if (["vsrc", "psrc"].includes(name)) data.delete(name);
        else if (value instanceof File && !value.size) data.delete(name);
        else if (typeof value === "string" && !value.trim()) data.delete(name);
      }

      const button = $(".go", form);
      const label = button.textContent;
      button.disabled = true;
      button.classList.add("is-busy");
      button.textContent = "Sending…";
      hideNotice();
      try {
        // Large files go straight from the browser to storage; the API only gets the link.
        const fileInput = $("input[type=file]:not([disabled])", form);
        const file = fileInput && fileInput.files[0];
        if (file && state.limits.direct_uploads) {
          const kind = fileInput.name === "photo" ? "photo" : "video";
          let url;
          try {
            url = await uploadDirect(file, kind, (pct) => { button.textContent = `Uploading… ${pct}%`; });
          } catch (err) {
            throw new Error(/Failed to +retrieve the client token/i.test(err.message)
              ? "Upload was refused. Check your API key and daily limit."
              : `Upload failed: ${err.message.replace(/^Vercel Blob: /, "")}`);
          }
          data.delete(fileInput.name);
          data.set(kind === "photo" ? "photo_url" : "video_url", url);
          button.textContent = "Starting…";
        }
        const res = await api("/" + form.dataset.endpoint, { method: "POST", body: data });
        showNotice("Started! It usually takes a few minutes. You can leave this page open.", true);
        const job = await api("/jobs/" + res.job_id).catch(() => ({ id: res.job_id, status: res.status }));
        state.jobs.set(job.id, job);
        renderJobs();
        schedulePoll();
        $("#jobsTitle").scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (err) {
        if (err.status === 401) openKeyDialog();
        showNotice(err.message);
      } finally {
        button.disabled = false;
        button.classList.remove("is-busy");
        button.textContent = label;
      }
    });
  });

  // ---------------------------------------------------------------- jobs
  const jobList = $("#jobList");
  const jobTpl = $("#jobTpl");

  function isActive(job) { return job.status === "queued" || job.status === "processing"; }

  function renderJob(job) {
    let li = jobList.querySelector(`[data-id="${CSS.escape(job.id)}"]`);
    if (!li) {
      li = jobTpl.content.firstElementChild.cloneNode(true);
      li.dataset.id = job.id;
    }
    li.classList.toggle("is-failed", job.status === "failed");
    const badge = $(".badge", li);
    badge.dataset.status = job.status;
    badge.textContent = job.status === "done" ? "Ready" : job.status;
    $(".job__kind", li).textContent = KIND_LABEL[job.kind] || job.kind || "";
    $(".job__text", li).textContent =
      job.status === "failed" ? job.error || "Failed" : job.style ? `Style: ${job.style}` : "";

    const media = $(".job__media", li);
    const dl = $(".job__dl", li);
    if (job.status === "done" && job.result_url) {
      let video = $("video", media);
      if (!video || video.dataset.src !== job.result_url) {
        video = document.createElement("video");
        video.controls = true;
        video.playsInline = true;
        video.loop = true;
        video.preload = "metadata";
        video.src = job.result_url;
        video.dataset.src = job.result_url;
        media.replaceChildren(video);
      }
      dl.href = job.result_url;
      dl.hidden = false;
    } else {
      dl.hidden = true;
      if (!$(".job__spinner", media)) {
        const spinner = document.createElement("div");
        spinner.className = "job__spinner";
        media.replaceChildren(spinner);
      }
    }
    return li;
  }

  function renderJobs() {
    const jobs = [...state.jobs.values()].sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
    jobList.replaceChildren(...jobs.map(renderJob));
    $("#emptyJobs").hidden = jobs.length > 0;
    $("#emptyJobs").textContent = state.key
      ? "Your creations will appear here."
      : "Add your API key to start creating.";
  }

  async function loadJobs() {
    if (!state.key) { renderJobs(); return; }
    try {
      const jobs = await api("/jobs?limit=30");
      state.jobs = new Map(jobs.map((j) => [j.id, j]));
      renderJobs();
      schedulePoll();
    } catch (err) {
      if (err.status === 401) showNotice("Your API key was not accepted. Check it and try again.");
    }
  }

  async function pollActive() {
    state.pollTimer = null;
    const active = [...state.jobs.values()].filter(isActive);
    await Promise.all(
      active.map(async (job) => {
        try {
          const fresh = await api("/jobs/" + job.id);
          state.jobs.set(fresh.id, fresh);
          jobList.querySelector(`[data-id="${CSS.escape(fresh.id)}"]`) && renderJob(fresh);
        } catch { /* try again next round */ }
      }),
    );
    schedulePoll();
  }

  function schedulePoll() {
    if (state.pollTimer || document.hidden) return;
    if ([...state.jobs.values()].some(isActive)) state.pollTimer = setTimeout(pollActive, POLL_MS);
  }

  document.addEventListener("visibilitychange", () => { if (!document.hidden) schedulePoll(); });
  $("#refreshBtn").addEventListener("click", loadJobs);

  // ---------------------------------------------------------------- boot
  async function boot() {
    renderKey();
    renderJobs();
    const [about, styles] = await Promise.allSettled([api("/about"), api("/styles")]);
    if (about.status === "fulfilled") {
      Object.assign(state.limits, about.value.limits || {});
      state.engines = about.value.engines || {};
    }
    if (styles.status === "fulfilled") renderStyles(styles.value.styles);
    renderLimits();
    loadJobs();
  }

  boot();
})();
