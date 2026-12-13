// inspect.js — page controller for site/inspect.html (#107 Inspect-a-Run gallery).
//
// Display published measurements without requesting the underlying mesh.
function setText(el, text) {
  el.textContent = String(text ?? "");
}

// ---------------------------------------------------------------------------
// DOM refs — wired at DOMContentLoaded
// ---------------------------------------------------------------------------

let railEl = null;   // .mb-inspect-rail (left picker)
let detailEl = null; // .mb-inspect-detail (right panel, replaced on each pick)
let currentId = null;

// ---------------------------------------------------------------------------
function buildHost(artifact) {
  const host = document.createElement("div");
  host.className = "mb-inspect";
  if (Array.isArray(artifact.metrics)) {
    const readout = document.createElement("div");
    readout.className = "mb-inspect-readout";
    for (const m of artifact.metrics) {
      const cell = document.createElement("div");
      cell.className = "mb-metric";
      const lbl = document.createElement("span");
      lbl.className = "l";
      setText(lbl, m.label);
      const val = document.createElement("span");
      val.className = "v";
      setText(val, m.value);
      cell.appendChild(lbl);
      cell.appendChild(val);
      readout.appendChild(cell);
    }
    host.appendChild(readout);
  }

  const score = document.createElement("p");
  setText(score, typeof artifact.score === "number" ? "Recorded score " + artifact.score + " / 4" : "Score unavailable");
  host.appendChild(score);
  if (artifact.source_sha256) {
    const source = document.createElement("p");
    source.className = "mb-inspect-note";
    setText(source, "Submission SHA-256 · " + artifact.source_sha256.slice(0, 12) + "…");
    host.appendChild(source);
  }
  return host;
}

// ---------------------------------------------------------------------------
// Picker rail
// ---------------------------------------------------------------------------

function buildPicker(artifacts) {
  railEl.innerHTML = "";

  for (const artifact of artifacts) {
    const btn = document.createElement("button");
    btn.className = "mb-rail-item";
    btn.setAttribute("type", "button");
    btn.setAttribute("data-id", artifact.id);
    btn.setAttribute("aria-pressed", "false");

    const topRow = document.createElement("span");
    topRow.className = "mb-rail-label";
    setText(topRow, artifact.label || artifact.id);

    const metaRow = document.createElement("span");
    metaRow.className = "mb-rail-meta";

    const modelSpan = document.createElement("span");
    modelSpan.className = "mb-rail-model";
    setText(modelSpan, artifact.model_identifier || "");

    const trackSpan = document.createElement("span");
    trackSpan.className = "mb-rail-track";
    setText(trackSpan, artifact.track || "");

    const scoreSpan = document.createElement("span");
    scoreSpan.className = "mb-rail-score";
    const scoreVal = typeof artifact.score === "number" ? artifact.score : "–";
    setText(scoreSpan, `score ${scoreVal}`);

    metaRow.appendChild(modelSpan);
    metaRow.appendChild(trackSpan);
    metaRow.appendChild(scoreSpan);

    btn.appendChild(topRow);
    btn.appendChild(metaRow);
    railEl.appendChild(btn);

    btn.addEventListener("click", () => selectArtifact(artifact, artifacts));
  }
}

// ---------------------------------------------------------------------------
// Select an artifact: update picker state and build the measurement panel.
// ---------------------------------------------------------------------------

function selectArtifact(artifact, artifacts) {
  currentId = artifact.id;

  // Update hash for deep-linking (no scroll jump — use replaceState).
  try {
    history.replaceState(null, "", "#" + encodeURIComponent(artifact.id));
  } catch (_) {}

  // Update picker aria-pressed states.
  railEl.querySelectorAll(".mb-rail-item").forEach((btn) => {
    const active = btn.getAttribute("data-id") === artifact.id;
    btn.setAttribute("aria-pressed", String(active));
    btn.classList.toggle("is-active", active);
  });

  // Replace the prior measurement panel.
  detailEl.innerHTML = "";

  const header = document.createElement("div");
  header.className = "mb-inspect-header";

  const title = document.createElement("h2");
  title.className = "mb-inspect-title";
  setText(title, artifact.label || artifact.id);
  header.appendChild(title);

  const sub = document.createElement("p");
  sub.className = "mb-inspect-sub";
  const parts = [];
  if (artifact.model_identifier) parts.push(artifact.model_identifier);
  if (artifact.track) parts.push("track: " + artifact.track);
  if (artifact.task_id) parts.push("task: " + artifact.task_id);
  if (typeof artifact.seed === "number") parts.push("seed " + artifact.seed);
  setText(sub, parts.join(" · "));
  header.appendChild(sub);

  detailEl.appendChild(header);

  const host = buildHost(artifact);
  detailEl.appendChild(host);
}

// ---------------------------------------------------------------------------
// Graceful empty-state
// ---------------------------------------------------------------------------

function showEmptyState(message) {
  if (detailEl) {
    detailEl.innerHTML = "";
    const note = document.createElement("p");
    note.className = "mb-inspect-note mb-inspect-empty";
    setText(note, message);
    detailEl.appendChild(note);
  }
  if (railEl) {
    railEl.innerHTML = "";
    const note = document.createElement("p");
    note.className = "mb-inspect-note";
    setText(note, "No artifacts to list.");
    railEl.appendChild(note);
  }
}

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------

document.addEventListener("DOMContentLoaded", () => {
  railEl   = document.getElementById("mb-inspect-rail");
  detailEl = document.getElementById("mb-inspect-detail");

  if (!railEl || !detailEl) {
    console.warn("inspect.js: missing #mb-inspect-rail or #mb-inspect-detail");
    return;
  }

  fetch("data/inspect.json")
    .then((r) => {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    })
    .then((payload) => {
      const artifacts = Array.isArray(payload.artifacts) ? payload.artifacts : [];
      if (!artifacts.length) {
        showEmptyState(
          "No inspectable artifacts yet. " +
          "Check the published run library for available records."
        );
        return;
      }

      buildPicker(artifacts);

      // Deep-link: honour location.hash if it matches an artifact id.
      let startId = null;
      try {
        const hash = decodeURIComponent(location.hash.slice(1));
        if (hash && artifacts.some((a) => a.id === hash)) startId = hash;
      } catch (_) {}

      const start = startId
        ? artifacts.find((a) => a.id === startId)
        : artifacts[0];

      if (start) selectArtifact(start, artifacts);
    })
    .catch((err) => {
      console.warn("inspect.js: could not load data/inspect.json —", err);
      showEmptyState(
        "No inspectable artifacts yet. " +
        "Check the published run library for available records."
      );
    });
});
