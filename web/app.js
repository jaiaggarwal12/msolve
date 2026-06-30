/* MCQ Ensemble Voter + Code Solver — single app, mode dropdown at top.
 * MCQ mode: unchanged (streaming multi-model vote).
 * Code mode: photo(s) + optional text hint -> best-of generation + repair + stress test.
 */
const $ = (id) => document.getElementById(id);
const HARD_LIMIT_MS = 15000;  // MCQ hard guarantee
const MAX_EDGE = 1600;

/* ========== Theme ========== */
function setTheme(t) {
  document.documentElement.setAttribute("data-theme", t);
  localStorage.setItem("theme", t);
  $("theme-btn").innerHTML = t === "dark"
    ? '<svg viewBox="0 0 24 24" width="20" height="20"><path d="M21 12.8A9 9 0 1111.2 3a7 7 0 009.8 9.8z" fill="currentColor"/></svg>'
    : '<svg viewBox="0 0 24 24" width="20" height="20"><circle cx="12" cy="12" r="4.5" fill="currentColor"/><g stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M19 5l-1.5 1.5M6.5 17.5L5 19"/></g></svg>';
  document.querySelector('meta[name=theme-color]').content =
    getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
}
(function initTheme() {
  const saved = localStorage.getItem("theme");
  const sys = matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  setTheme(saved || sys);
})();
$("theme-btn").onclick = () =>
  setTheme(document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark");

/* ========== Mode dropdown ========== */
let mode = localStorage.getItem("mode") || "mcq";

function applyMode(m) {
  mode = m;
  localStorage.setItem("mode", m);
  $("mode-label").textContent = m === "mcq" ? "MCQ\u00a0Solve" : "⌨\u00a0Code Solve";
  document.querySelectorAll(".mode-opt").forEach(o =>
    o.classList.toggle("active", o.dataset.mode === m));
  $("empty-title").textContent = m === "mcq" ? "Snap a question" : "Snap a coding problem";
  $("empty-sub").innerHTML = m === "mcq"
    ? "Tap <b>+</b> to add a photo. Five top AIs vote, you get the answer in seconds."
    : "Tap <b>+</b> to add photos of the problem. The solver generates, runs & stress-tests code for you.";
  $("split-wrap").style.display = m === "mcq" ? "" : "none";
  $("hint").placeholder = m === "mcq" ? "Add a note (optional)…" : "Language hint (e.g. C++) or notes…";
}

applyMode(mode);

$("mode-btn").onclick = (e) => {
  e.stopPropagation();
  const open = $("mode-menu").classList.toggle("open");
  $("mode-btn").classList.toggle("open", open);
};
$("mode-menu").querySelectorAll(".mode-opt").forEach(b => {
  b.onclick = () => {
    applyMode(b.dataset.mode);
    $("mode-menu").classList.remove("open");
    $("mode-btn").classList.remove("open");
  };
});
document.addEventListener("click", () => {
  $("mode-menu").classList.remove("open");
  $("mode-btn").classList.remove("open");
});

/* ========== Image helpers ========== */
function downscale(blobOrFile) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(blobOrFile);
    const im = new Image();
    im.onload = () => {
      let { width: w, height: h } = im;
      const s = Math.min(1, MAX_EDGE / Math.max(w, h));
      w = Math.round(w * s); h = Math.round(h * s);
      const c = document.createElement("canvas");
      c.width = w; c.height = h;
      c.getContext("2d").drawImage(im, 0, 0, w, h);
      URL.revokeObjectURL(url);
      c.toBlob((b) => resolve(b || blobOrFile), "image/jpeg", 0.82);
    };
    im.onerror = () => { URL.revokeObjectURL(url); resolve(blobOrFile); };
    im.src = url;
  });
}

/* ========== Attachments ========== */
let attachments = [];

async function addFiles(fileList) {
  for (const f of fileList) {
    const blob = await downscale(f);
    attachments.push({ blob, url: URL.createObjectURL(blob) });
  }
  renderAttachments();
}
function renderAttachments() {
  const box = $("attachments");
  box.innerHTML = "";
  attachments.forEach((a, i) => {
    const d = document.createElement("div");
    d.className = "thumb";
    d.innerHTML = `<img src="${a.url}"><button class="x" data-i="${i}">✕</button>`;
    box.appendChild(d);
  });
  $("send-btn").disabled = attachments.length === 0;
}
$("attachments").onclick = (e) => {
  const i = e.target.dataset.i;
  if (i !== undefined) { attachments.splice(+i, 1); renderAttachments(); }
};

/* ========== Attachment sheet ========== */
function openSheet(o) {
  $("sheet").classList.toggle("show", o);
  $("sheet-backdrop").classList.toggle("show", o);
}
$("plus-btn").onclick = () => openSheet(!$("sheet").classList.contains("show"));
$("sheet-backdrop").onclick = () => openSheet(false);
document.querySelectorAll(".sheet-item").forEach((b) => {
  b.onclick = () => {
    openSheet(false);
    const act = b.dataset.act;
    $(act === "camera" ? "in-camera" : act === "photos" ? "in-photos" : "in-files").click();
  };
});
["in-camera", "in-photos", "in-files"].forEach((id) => {
  $(id).addEventListener("change", async (e) => {
    if (e.target.files.length) await addFiles(e.target.files);
    e.target.value = "";
  });
});

/* ========== Chat helpers ========== */
function clearEmpty() { const e = $("empty"); if (e) e.remove(); }
function scrollDown() { const c = $("chat"); c.scrollTop = c.scrollHeight; }

function addUserMessage(imgUrls, note) {
  clearEmpty();
  const row = document.createElement("div");
  row.className = "row user";
  const imgs = imgUrls.map((u) => `<img src="${u}">`).join("");
  row.innerHTML = `<div class="bubble">
      <div class="imgs">${imgs}</div>
      ${note ? `<div class="note">${escapeHtml(note)}</div>` : ""}
    </div>`;
  $("chat").appendChild(row);
  scrollDown();
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* ========== MCQ answer card (unchanged logic) ========== */
function addAnswerCard(modelIds) {
  const row = document.createElement("div");
  row.className = "row bot";
  const chips = modelIds.map((id) =>
    `<div class="chip spin" data-id="${id}"><span class="dot"></span><span class="nm">${id}</span></div>`).join("");
  row.innerHTML = `<div class="answer">
      <div class="big"><div class="letter pending">Voting…</div><div class="full"></div></div>
      <div class="bar"><i></i></div>
      <div class="sub"></div>
      <div class="chips">${chips}</div>
    </div>`;
  $("chat").appendChild(row);
  scrollDown();
  return row.querySelector(".answer");
}

function updateChip(card, m) {
  const chip = card.querySelector(`.chip[data-id="${m.id}"]`);
  if (!chip) return;
  chip.classList.remove("spin");
  if (m.error || !m.answer) { chip.classList.add("fail"); }
  else {
    chip.classList.add("voted");
    chip.innerHTML = `<span class="dot"></span><span class="nm">${m.id}</span><span class="v">${m.answer}</span>`;
  }
}

function finalizeCard(card, final) {
  const letter = card.querySelector(".letter");
  const full = card.querySelector(".full");
  const sub = card.querySelector(".sub");
  const bar = card.querySelector(".bar > i");
  if (!final.answer) {
    letter.className = "letter none"; letter.textContent = "—";
    full.textContent = "No confident answer (models disagreed or unreadable).";
  } else {
    letter.className = "letter"; letter.textContent = final.answer;
    full.textContent = final.answer_text || "";
    card.querySelectorAll(".chip.voted .v").forEach((v) => {
      if (v.textContent === final.answer) v.closest(".chip").classList.add("win");
    });
  }
  const pct = Math.round((final.confidence || 0) * 100);
  bar.style.width = pct + "%";
  sub.textContent = `${pct}% agreement · ${final.voters || 0} models voted`;
  scrollDown();
}

function localTally(votes) {
  const scores = {};
  let voters = 0;
  votes.forEach((m) => {
    if (!m.answer) return;
    voters++;
    scores[m.answer] = (scores[m.answer] || 0) + (m.confidence || 0.6);
  });
  const entries = Object.entries(scores).sort((a, b) => b[1] - a[1]);
  if (!entries.length) return { answer: null, answer_text: "", confidence: 0, voters: 0 };
  const [ans, top] = entries[0];
  const total = entries.reduce((s, [, v]) => s + v, 0);
  const winner = votes.find((m) => m.answer === ans && m.answer_text);
  return { answer: ans, answer_text: winner ? winner.answer_text : "",
           confidence: total ? top / total : 0, voters };
}

function rebuildChips(card, ids) {
  const box = card.querySelector(".chips");
  box.innerHTML = ids.map((id) =>
    `<div class="chip spin" data-id="${id}"><span class="dot"></span><span class="nm">${id}</span></div>`).join("");
}

/* ========== MCQ streaming solver (untouched) ========== */
async function solveQuestion(imgBlobs, note) {
  const card = addAnswerCard([]);
  const fd = new FormData();
  imgBlobs.forEach((b, i) => fd.append("images", b, `img_${i}.jpg`));
  if (note) fd.append("text", note);

  const ctrl = new AbortController();
  const votes = [];
  let finished = false;
  const finish = (final) => {
    if (finished) return;
    finished = true;
    clearTimeout(timer);
    ctrl.abort();
    finalizeCard(card, final);
  };
  const timer = setTimeout(() => finish(localTally(votes)), HARD_LIMIT_MS);

  try {
    const res = await fetch("/solve_stream", { method: "POST", body: fd, signal: ctrl.signal });
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
        let ev = "message", data = "";
        chunk.split("\n").forEach((l) => {
          if (l.startsWith("event:")) ev = l.slice(6).trim();
          else if (l.startsWith("data:")) data += l.slice(5).trim();
        });
        if (!data) continue;
        const d = JSON.parse(data);
        if (ev === "start") { rebuildChips(card, d.models); }
        else if (ev === "model") { votes.push(d); updateChip(card, d); }
        else if (ev === "done") { finish(d); return; }
      }
    }
    if (!finished) finish(localTally(votes));
  } catch (e) {
    if (!finished) finish(localTally(votes));
  }
}

/* ========== Code mode card ========== */
function addCodeCard() {
  const row = document.createElement("div");
  row.className = "row bot";
  row.innerHTML = `<div class="code-answer">
      <div class="phase"><span class="phase-dot"></span><span class="phase-text">Starting…</span></div>
      <div class="code-content"></div>
    </div>`;
  $("chat").appendChild(row);
  scrollDown();
  return row.querySelector(".code-answer");
}

function updatePhase(card, text) {
  card.querySelector(".phase-text").textContent = text;
  scrollDown();
}

function finalizeCodeCard(card, d) {
  card.querySelector(".phase-dot").classList.add("done");
  card.querySelector(".phase-text").textContent =
    d.error ? "Error" :
    d.all_passed ? `Done · ${d.elapsed_s}s` : `Completed · best effort · ${d.elapsed_s}s`;

  const confClass = d.confidence === "high" ? "conf-high" : d.confidence === "medium" ? "conf-medium" : "conf-low";
  const confLabel = d.confidence === "high" ? "✓ High confidence" : d.confidence === "medium" ? "~ Medium confidence" : "⚠ Low confidence";
  const stressLine = d.stress_checked > 0
    ? `Stress-tested: ${d.stress_checked} random cases — ${d.stress_counterexample ? "⚠ counterexample found" : "all matched brute force ✓"}`
    : "";

  const sampLine = (d.samples_total > 0)
    ? `Samples: ${d.samples_passed}/${d.samples_total} passed`
    : "";

  const code = d.code || "";
  const content = card.querySelector(".code-content");
  if (d.error || !code) {
    content.innerHTML = `<div class="full" style="color:var(--bad)">Could not generate a solution: ${escapeHtml(d.error || "unknown")}</div>`;
    return;
  }
  content.innerHTML = `
    <span class="conf-badge ${confClass}">${confLabel}</span>
    ${stressLine ? `<div class="stress-line">${escapeHtml(stressLine)}</div>` : ""}
    ${sampLine ? `<div class="stress-line">${escapeHtml(sampLine)}</div>` : ""}
    <div class="code-block-wrap">
      <pre class="code-block">${escapeHtml(code)}</pre>
      <button class="copy-btn" data-code="${encodeURIComponent(code)}">Copy</button>
    </div>`;
  content.querySelector(".copy-btn").onclick = async (e) => {
    const c = decodeURIComponent(e.target.dataset.code);
    await navigator.clipboard.writeText(c).catch(() => {});
    e.target.textContent = "Copied!";
    setTimeout(() => { e.target.textContent = "Copy"; }, 1500);
  };
  scrollDown();
}

/* ========== Code streaming solver ========== */
async function solveCode(imgBlobs, note) {
  const card = addCodeCard();
  const fd = new FormData();
  imgBlobs.forEach((b, i) => fd.append("images", b, `img_${i}.jpg`));
  if (note) fd.append("text", note);

  try {
    const res = await fetch("/code_stream", { method: "POST", body: fd });
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
        let ev = "message", data = "";
        chunk.split("\n").forEach((l) => {
          if (l.startsWith("event:")) ev = l.slice(6).trim();
          else if (l.startsWith("data:")) data += l.slice(5).trim();
        });
        if (!data) continue;
        const d = JSON.parse(data);
        if (ev === "phase") updatePhase(card, d.phase);
        else if (ev === "candidate") updatePhase(card, `Model: ${d.model} · ${d.passed}/${d.total} samples`);
        else if (ev === "done") { finalizeCodeCard(card, d); return; }
      }
    }
  } catch (e) {
    finalizeCodeCard(card, { error: String(e), code: "", all_passed: false,
                             confidence: "low", elapsed_s: 0 });
  }
}

/* ========== Send dispatcher ========== */
async function send() {
  if (!attachments.length) return;
  const note = $("hint").value.trim();
  const items = attachments.slice();
  attachments = [];
  $("hint").value = "";
  renderAttachments();

  if (mode === "code") {
    addUserMessage(items.map(i => i.url), note || "Code Solve");
    await solveCode(items.map(i => i.blob), note);
    return;
  }

  // MCQ mode
  const split = $("split").checked;
  if (split) {
    let active = 0, idx = 0;
    const queue = items.slice();
    await new Promise((resolve) => {
      const pump = () => {
        if (idx >= queue.length && active === 0) return resolve();
        while (active < 4 && idx < queue.length) {
          const it = queue[idx++]; active++;
          addUserMessage([it.url], note);
          solveQuestion([it.blob], note).finally(() => { active--; pump(); });
        }
      };
      pump();
    });
  } else {
    addUserMessage(items.map(i => i.url), note);
    await solveQuestion(items.map(i => i.blob), note);
  }
}
$("send-btn").onclick = send;
$("hint").addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });

/* ========== New chat ========== */
$("new-btn").onclick = () => {
  $("chat").innerHTML = `<div id="empty" class="empty">
      <div class="empty-logo">✦</div>
      <h1 id="empty-title">${mode === "code" ? "Snap a coding problem" : "Snap a question"}</h1>
      <p id="empty-sub">${mode === "code"
        ? "Tap <b>+</b> to add photos of the problem. The solver generates, runs &amp; stress-tests code for you."
        : "Tap <b>+</b> to add a photo. Five top AIs vote, you get the answer in seconds."}</p>
    </div>`;
  attachments = []; renderAttachments();
};

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
