// Control Room Morning Review (#1105): one stacked card per design, ranked best first.
// Every design can be re-ranked (drag or ▲▼), annotated, and sent back for revision with
// its own note. "Save review" writes morning-review.json into the run folder.

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "preact/hooks";

import { html } from "../html.js";
import { api } from "../lib/api.js";
import { buildHash } from "../lib/route.js";
import { plural } from "../lib/format.js";
import { webgl2Available } from "../lib/webgl.js";
import {
  acousticStatusLabel,
  acousticSummaryLine,
  clearDraft,
  costText,
  dropOn,
  failedIds,
  formatCents,
  initialState,
  loadDraft,
  minutesText,
  move,
  nightLabel,
  nightStatusLabel,
  payload,
  retryResultText,
  saveDraft,
  setNote,
  spendText,
  statusHeadline,
  toggleRevise,
  trayCounts,
  turnKind,
} from "../lib/review.js";
import { useResource } from "../hooks/useResource.js";
import { Empty, ErrorState, Loading } from "../components/states.js";
import { ModelViewer } from "../components/modelViewer.js";
import { ControlRoomTabs } from "../components/controlRoomTabs.js";

const EXTRA_TURNS = 3;

function base(runId) {
  return `/api/review/${encodeURIComponent(runId)}`;
}

function NightPicker({ nights, runId }) {
  return html`
    <nav class="review-nights" aria-label="Choose night">
      ${nights.map(
        (night) => html`
          <a
            key=${night.run_id}
            class="review-night"
            href=${buildHash("review", [night.run_id])}
            aria-current=${night.run_id === runId ? "page" : undefined}
            >${nightLabel(night)}${nightStatusLabel(night.status) &&
            html`<span class="review-night-status" data-state=${night.status}>${nightStatusLabel(night.status)}</span>`}</a
          >
        `,
      )}
    </nav>
  `;
}

function Summary({ view }) {
  const s = view.summary;
  const finished = s.finished_utc ? new Date(s.finished_utc) : null;
  return html`
    <p class="review-summary" data-testid="review-summary">
      <span><b>${s.designs}</b> designs</span>
      <span><b>${s.all_pass}</b> pass every check</span>
      <span><b>${typeof s.cost_usd === "number" ? `$${s.cost_usd.toFixed(2)}` : "not recorded"}</b> spend</span>
      <span><b>${s.turns ?? "not recorded"}</b> turns</span>
      <span>Finished <b>${finished && !Number.isNaN(finished.getTime()) ? finished.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", timeZone: "UTC" }) + " UTC" : "not recorded"}</b></span>
    </p>
    <${NightBanner} summary=${s} />
  `;
}

// A night that is not fully votable (#1158): the runner's verdict, which entrants failed and
// why (one line each), the spend, and the one next action. Nothing here is recomputed.
function NightBanner({ summary }) {
  const headline = statusHeadline(summary);
  if (!headline) return null;
  const failed = summary.failed_entrants || [];
  return html`
    <section class="review-block" data-state=${summary.status} role=${summary.status === "blocked" ? "alert" : "status"} data-testid="night-banner">
      <h2>${headline}</h2>
      ${summary.safety_block && html`<p class="review-block-reason">${summary.safety_block}</p>`}
      ${failed.length > 0 &&
      html`<ul class="review-block-list" aria-label="Failed entrants">
        ${failed.map(
          (entry) => html`<li key=${entry.trial_id}><b>${entry.name}</b> <span class="review-route">${entry.route}</span> — ${entry.reason}</li>`,
        )}
      </ul>`}
      <p class="review-block-spend">${spendText(summary.spend)}</p>
      ${summary.next_action && html`<p class="review-block-next"><b>Next:</b> ${summary.next_action}</p>`}
    </section>
  `;
}

function Brief({ view }) {
  const brief = view.brief || {};
  return html`
    <aside class="review-brief" aria-label="Brief">
      ${brief.has_reference
        ? html`<img src=${`${base(view.run_id)}/reference`} alt="Reference photo for this night's brief" />`
        : html`<p class="hint">No reference photo in this run folder.</p>`}
      <div class="review-brief-text">
        <h2>The brief</h2>
        <dl class="review-spec">
          ${brief.mode && html`<dt>Mode</dt><dd>${brief.mode}</dd>`}
          ${(brief.spec || []).map(([label, value]) => html`<dt key=${label}>${label}</dt><dd>${value}</dd>`)}
        </dl>
        ${brief.text && html`<p>${brief.text}</p>`}
        ${view.morning_vote?.pair_files?.length > 0 &&
        html`<p class="hint">Blind morning vote: <a href="#/morning">${plural(view.morning_vote.pair_files.length, "pair")}</a>.</p>`}
      </div>
    </aside>
  `;
}

function Viewer({ runId, design, useWebgl }) {
  const [failed, setFailed] = useState(false);
  const tid = encodeURIComponent(design.trial_id);
  let inner;
  if (design.has_mesh && useWebgl && !failed) {
    inner = html`<${ModelViewer}
      src=${`${base(runId)}/mesh/${tid}`}
      label=${`3D view of ${design.name}'s design`}
      onFailure=${() => setFailed(true)}
    />
    <span class="review-viewer-hint">drag to spin</span>`;
  } else if (design.has_render) {
    inner = html`<img class="review-render" src=${`${base(runId)}/render/${tid}`} alt=${`Render of ${design.name}'s design`} />`;
  } else {
    inner = html`<p class="review-viewer-empty">No shape to show.</p>`;
  }
  return html`<div class="review-viewer">${inner}${!design.all_pass && html`<span class="review-fail-flag">fails a check</span>`}</div>`;
}

function Assembly({ assembly }) {
  const rows = assembly.cut_list || [];
  return html`
    <details class="review-assembly">
      <summary>Parts (${assembly.parts.length}) and cut list (${rows.length} rows)</summary>
      <p class="hint">Parts: ${assembly.parts.join(", ") || "none listed"}</p>
      ${rows.length > 0
        ? html`<div class="table-scroll">
            <table class="data-table">
              <caption class="visually-hidden">Cut list</caption>
              <thead><tr><th scope="col">Part</th><th scope="col">Material</th><th scope="col" class="num">T × W × L mm</th><th scope="col">Grain</th><th scope="col" class="num">Qty</th></tr></thead>
              <tbody>
                ${rows.map((row) => html`<tr key=${row.part_id}>
                  <th scope="row">${row.part_id}</th><td>${row.material}</td>
                  <td class="num measure">${row.stock_thickness_mm} × ${row.stock_width_mm} × ${row.stock_length_mm}</td>
                  <td>${row.grain_direction}</td><td class="num">${row.quantity}</td></tr>`)}
              </tbody>
            </table>
          </div>`
        : html`<p class="hint">No cut list recorded for this design.</p>`}
    </details>
  `;
}

function AcousticCheck({ acoustic }) {
  const tongues = acoustic.tongues || [];
  const cross = acoustic.wolfram_cross_check || {};
  const prov = acoustic.provenance || {};
  const limits = acoustic.limitations || [];
  const summaryLine = acousticSummaryLine(acoustic);
  const tolText = typeof acoustic.tolerance_cents === "number" ? `±${acoustic.tolerance_cents} ¢` : null;
  const metaBits = [
    acoustic.family && acoustic.family.replaceAll("_", " "),
    acoustic.species && acoustic.species.replaceAll("_", " "),
    tolText && (acoustic.status === "targets_unavailable" ? `candidate tol ${tolText}` : `tol ${tolText}`),
    prov.solver_version,
  ].filter(Boolean);
  return html`
    <section class="review-acoustic" data-state=${acoustic.status} data-testid="review-acoustic" aria-label="Separate acoustic check">
      <div class="review-acoustic-head">
        <span class="review-acoustic-title">Acoustic check <span class="hint">(separate · not in base score)</span></span>
        <span class="check-chip review-acoustic-pill" data-state=${acoustic.status === "pass" ? "pass" : acoustic.status === "out_of_tolerance" ? "fail" : "unknown"}>
          ${acousticStatusLabel(acoustic.status)}
        </span>
      </div>
      ${summaryLine && html`<p class="review-acoustic-summary">${summaryLine}</p>`}
      ${metaBits.length > 0 && html`<p class="hint review-acoustic-meta">${metaBits.join(" · ")}</p>`}
      <p class="hint review-acoustic-cross">
        Wolfram cross-check: <b>${cross.status || "skipped"}</b>${cross.is_stub ? " (deterministic stub · no live calls)" : ""}${cross.reason ? ` — ${cross.reason}` : ""}
      </p>
      ${tongues.length > 0 &&
      html`<details class="review-acoustic-details">
        <summary>Per-tongue predictions (${tongues.length})</summary>
        <div class="table-scroll">
          <table class="data-table">
            <caption class="visually-hidden">Separate acoustic predictions per tongue</caption>
            <thead>
              <tr>
                <th scope="col">ID</th>
                <th scope="col">Side</th>
                <th scope="col" class="num">Free L (mm)</th>
                <th scope="col" class="num">Predicted</th>
                <th scope="col" class="num">Target</th>
                <th scope="col" class="num">Error</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              ${tongues.map(
                (t) => html`<tr key=${t.tongue_id}>
                  <th scope="row">${t.tongue_id}</th>
                  <td>${t.side || "—"}</td>
                  <td class="num measure">${t.free_length_mm ?? "—"}</td>
                  <td class="num measure">${t.predicted_hz} Hz${t.predicted_note ? ` (${t.predicted_note})` : ""}</td>
                  <td class="num measure">${t.target_hz != null ? `${t.target_hz} Hz${t.target_note ? ` (${t.target_note})` : ""}` : "—"}</td>
                  <td class="num measure">${formatCents(t.cents_from_target)}</td>
                  <td>${t.status === "no_target" ? "no target" : t.status === "pass" ? "within tol" : "out of tol"}</td>
                </tr>`,
              )}
            </tbody>
          </table>
        </div>
      </details>`}
      ${limits.length > 0 &&
      html`<details class="review-acoustic-limits">
        <summary>Model provenance &amp; limitations</summary>
        ${prov.material_species && html`<p class="hint">Material assumption: ${prov.material_species}${prov.material_basis ? ` (${prov.material_basis})` : ""}</p>`}
        ${prov.brep_sha256 && html`<p class="hint">BREP SHA-256: <code>${prov.brep_sha256.slice(0, 12)}</code>${prov.freecad_version ? ` · FreeCAD ${prov.freecad_version}` : ""}</p>`}
        <ul>${limits.map((text) => html`<li key=${text}>${text}</li>`)}</ul>
      </details>`}
    </section>
  `;
}

function Card({ runId, design, index, count, state, useWebgl, onMove, onNote, onRevise, onOpen, onPromote, onRetry, failed, drag }) {
  const revise = Boolean(state.revise[design.trial_id]);
  const noteId = `note-${index}`;
  const tid = encodeURIComponent(design.trial_id);
  return html`
    <li
      class=${`review-card${drag.over === design.trial_id ? " is-over" : ""}${drag.id === design.trial_id ? " is-dragging" : ""}`}
      data-trial=${design.trial_id}
      draggable="true"
      onDragStart=${(event) => drag.start(event, design.trial_id)}
      onDragOver=${(event) => drag.over_(event, design.trial_id)}
      onDrop=${(event) => drag.drop(event, design.trial_id)}
      onDragEnd=${drag.end}
    >
      <div class="review-rank" title="Drag to re-rank">
        <span class="review-rank-n" aria-label=${`Rank ${index + 1}`}>${index + 1}</span>
        <button type="button" aria-label=${`Move ${design.name} up`} disabled=${index === 0} onClick=${() => onMove(design.trial_id, -1)}>▲</button>
        <button type="button" aria-label=${`Move ${design.name} down`} disabled=${index === count - 1} onClick=${() => onMove(design.trial_id, 1)}>▼</button>
      </div>
      <${Viewer} runId=${runId} design=${design} useWebgl=${useWebgl} />
      <div class="review-body">
        <div class="review-who"><h3>${design.name}</h3><span class="review-route">${design.route}</span></div>
        <ul class="review-chips" aria-label="Checks">
          ${design.checks.map(
            (check) => html`<li key=${check.name} class="check-chip" data-state=${check.state} title=${check.detail || ""}>
              ${check.name}${check.state === "fail" ? " ✕" : check.state === "unknown" ? " ?" : ""}
            </li>`,
          )}
        </ul>
        ${design.placeholder && html`<p class="review-placeholder">The runner recorded an outcome for this entrant but no trial: nothing was built or graded.</p>`}
        ${design.failures.map((text) => html`<p class="review-fail-note">${text}</p>`)}
        ${design.failure_detail &&
        html`<details class="review-failure" data-testid="failure-detail">
          <summary>Full failure text</summary>
          <pre>${design.failure_detail}</pre>
        </details>`}
        ${(design.transcripts || []).length > 0 &&
        html`<p class="review-texts" aria-label="Recorded texts">
          ${design.transcripts.map(
            (text) => html`<a key=${text.kind} href=${`${base(runId)}/text/${tid}/${text.kind}`} target="_blank" rel="noopener noreferrer">${text.label}</a>`,
          )}
        </p>`}
        ${(design.joint_notes || []).map((text) => html`<p class="review-joint-note">${text}</p>`)}
        ${(design.diagnostics || []).length > 0 &&
        html`<p class="hint review-diagnostics">
          Grader diagnostics (STL only; wood is built, not printed):
          ${design.diagnostics.map((item) => `${item.name} ${item.state === "pass" ? "✓" : item.state === "fail" ? "✕" : "?"}`).join(" · ")}
        </p>`}
        <p class="review-stats">
          <span>Editable: <b>${design.editability ? `${design.editability.aliases} params · ${design.editability.bodies} bodies` : design.editable_parameters == null ? "not recorded" : plural(design.editable_parameters, "parameter")}</b></span>
          <span>Time <b>${minutesText(design.time_s)}</b></span>
          <span>Cost <b>${costText(design.cost)}</b></span>
        </p>
        <div class="review-turns" aria-label="Checks passed per turn">
          <span>Turns</span>
          ${design.turns.length === 0
            ? html`<span class="hint">not recorded</span>`
            : design.turns.map(
                (turn) => html`<span key=${turn.turn} class="review-turn" data-kind=${turnKind(turn)} title=${`Turn ${turn.turn}: ${turn.passed}/${turn.total} checks`}>${turn.passed}</span>`,
              )}
        </div>
        ${design.assembly && html`<${Assembly} assembly=${design.assembly} />`}
        ${design.acoustic && html`<${AcousticCheck} acoustic=${design.acoustic} />`}
        <label class="field-label" for=${noteId}>Your notes</label>
        <textarea
          id=${noteId}
          class="review-note"
          maxlength="4000"
          placeholder="What should change? For example: pegs too small, neck should lean back more."
          value=${state.notes[design.trial_id] || ""}
          onInput=${(event) => onNote(design.trial_id, event.currentTarget.value)}
        ></textarea>
        <div class="actions">
          ${design.native
            ? html`<button type="button" class="button button-quiet" data-open onClick=${() => onOpen(design)}>Open ${design.native.file} in ${design.native.app}</button>`
            : html`<span class="hint">No native file recorded.</span>`}
          <button type="button" class="button button-quiet review-revise" aria-pressed=${revise ? "true" : "false"} onClick=${() => onRevise(design.trial_id, noteId)}>
            ${revise ? "Marked for revision" : "Revise with my notes"}
          </button>
          ${failed.has(design.trial_id)
            ? html`<button type="button" class="button button-quiet review-retry" data-retry onClick=${() => onRetry(design, noteId)}>Retry this entrant</button>`
            : html`<button type="button" class="button button-quiet" data-promote onClick=${() => onPromote(design)}>Promote to library</button>`}
        </div>
      </div>
    </li>
  `;
}

function useDrag(setOrder) {
  // The dragged id lives in a ref: drag events fire faster than a re-render.
  const dragged = useRef(null);
  const [drag, setDrag] = useState({ id: null, over: null });
  const reset = () => {
    dragged.current = null;
    setDrag({ id: null, over: null });
  };
  return {
    ...drag,
    start(event, id) {
      if (event.target.closest?.("textarea, model-viewer, button, a, summary")) {
        event.preventDefault();
        return;
      }
      event.dataTransfer?.setData("text/plain", id);
      dragged.current = id;
      setDrag({ id, over: null });
    },
    over_(event, id) {
      if (!dragged.current) return;
      event.preventDefault();
      setDrag((prev) => (prev.over === id ? prev : { ...prev, over: id }));
    },
    drop(event, id) {
      const from = dragged.current;
      if (!from) return;
      event.preventDefault();
      setOrder((order) => dropOn(order, from, id));
      reset();
    },
    end: reset,
  };
}

function Night({ view, voter }) {
  const runId = view.run_id;
  const [state, setState] = useState(() => initialState(view, loadDraft(runId)));
  const [toast, setToast] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(null);
  const dialog = useRef(null);
  const useWebgl = useMemo(() => webgl2Available(), []);
  const byId = useMemo(() => Object.fromEntries(view.designs.map((d) => [d.trial_id, d])), [view]);

  // Layout effect: the draft is written with the DOM change, so an immediate reload keeps it.
  useLayoutEffect(() => saveDraft(runId, state), [runId, state]);
  useEffect(() => {
    if (!toast) return undefined;
    const timer = setTimeout(() => setToast(null), 4000);
    return () => clearTimeout(timer);
  }, [toast]);
  useEffect(() => {
    if (saved) dialog.current?.showModal?.();
  }, [saved]);

  const setOrder = (fn) => setState((prev) => ({ ...prev, order: fn(prev.order) }));
  const drag = useDrag(setOrder);
  const counts = trayCounts(state);

  const onRevise = (id, noteId) => {
    const { state: next, error } = toggleRevise(state, id);
    if (error) {
      setToast(error);
      document.getElementById(noteId)?.focus();
      return;
    }
    setState(next);
  };
  const onOpen = async (design) => {
    try {
      const result = await api(`${base(runId)}/open/${encodeURIComponent(design.trial_id)}`, { method: "POST" });
      setToast(`Opening ${result.opened} in ${result.app}.`);
    } catch (error) {
      setToast(error.message);
    }
  };
  const [promoting, setPromoting] = useState(null);
  const [promoted, setPromoted] = useState(null);
  const promoteDialog = useRef(null);
  useEffect(() => {
    if (promoting) promoteDialog.current?.showModal?.();
  }, [promoting]);
  const confirmPromote = async () => {
    const design = promoting;
    promoteDialog.current?.close();
    try {
      const result = await api(`${base(runId)}/promote/${encodeURIComponent(design.trial_id)}`, { method: "POST" });
      setPromoted(result);
      setToast(
        result.pr_url
          ? `Opened a PR in ${result.repo}: ${result.pr_url}`
          : `Committed on branch ${result.branch} in ${result.repo}. Not pushed: promotion publishing is off.`,
      );
    } catch (error) {
      setToast(error.message);
    }
  };

  const [retrying, setRetrying] = useState(null);
  const [retryNote, setRetryNote] = useState("");
  const retryDialog = useRef(null);
  useEffect(() => {
    if (retrying) retryDialog.current?.showModal?.();
  }, [retrying]);
  const onRetry = (design) => {
    setRetryNote(state.notes[design.trial_id] || "");
    setRetrying(design);
  };
  const confirmRetry = async () => {
    const design = retrying;
    retryDialog.current?.close();
    try {
      const result = await api(`${base(runId)}/retry/${encodeURIComponent(design.trial_id)}`, {
        method: "POST",
        body: { note: retryNote, extra_turns: EXTRA_TURNS },
      });
      setToast(retryResultText(result, design));
    } catch (error) {
      setToast(error.message);
    }
  };
  const failed = useMemo(() => failedIds(view.summary), [view]);

  const onSave = async () => {
    setSaving(true);
    try {
      const result = await api(base(runId), { method: "POST", body: payload(state, { reviewer: voter, extraTurns: EXTRA_TURNS }) });
      clearDraft(runId);
      setSaved(result.review);
    } catch (error) {
      setToast(error.message);
    } finally {
      setSaving(false);
    }
  };

  const requests = saved?.revision_requests || [];
  return html`
    <${Summary} view=${view} />
    <div class="review-layout">
      <${Brief} view=${view} />
      <ol class="review-stack" aria-label="Designs, best first">
        ${state.order.map(
          (id, index) => html`<${Card}
            key=${id}
            runId=${runId}
            design=${byId[id]}
            index=${index}
            count=${state.order.length}
            state=${state}
            useWebgl=${useWebgl}
            drag=${drag}
            onMove=${(trialId, delta) => setOrder((order) => move(order, trialId, delta))}
            onNote=${(trialId, text) => setState((prev) => setNote(prev, trialId, text))}
            onRevise=${onRevise}
            onOpen=${onOpen}
            onPromote=${setPromoting}
            onRetry=${onRetry}
            failed=${failed}
          />`,
        )}
      </ol>
    </div>
    <div class="review-tray" role="region" aria-label="Review tray">
      <div class="review-tray-in">
        <p class="review-tray-msg" data-testid="tray">
          Your ranking: <b>${state.order.map((id) => byId[id].name).join(" › ")}</b>${" · "}
          <b>${plural(counts.notes, "note")}</b>${" · "}<b>${counts.revise}</b> marked for revision
        </p>
        <div class="actions">
          <button type="button" class="button button-quiet" onClick=${() => {
            setOrder(() => [...view.grader_order]);
            setToast("Ranking reset to the grader's order.");
          }}>Reset ranking</button>
          <button type="button" class="button" disabled=${saving} onClick=${onSave}>${saving ? "Saving…" : "Save review"}</button>
        </div>
      </div>
    </div>
    <p class="review-toast" role="status" aria-live="polite" hidden=${!toast}>${toast || ""}</p>
    <dialog class="review-dialog" ref=${promoteDialog} onClose=${() => setPromoting(null)} data-testid="promote-dialog">
      ${promoting && html`
        <h2>Promote ${promoting.name}'s design?</h2>
        <p>This adds to the instrument repo, on a new branch: the native file, a 3D model for the explorer, the render as a hero image, and a provenance note (tool, model, date, checks passed).</p>
        <p>Scores and the other entrants' designs stay in MakerBench. The repo's release status does not change. You merge the PR yourself.</p>
        <p data-testid="promote-explorer-note">The explorer is regenerated in a separate step, so the new model shows there only after that.</p>
        <div class="actions">
          <button type="button" class="button button-quiet" onClick=${() => promoteDialog.current?.close()}>Cancel</button>
          <button type="button" class="button" onClick=${confirmPromote}>Promote</button>
        </div>
      `}
    </dialog>
    <dialog class="review-dialog" ref=${retryDialog} onClose=${() => setRetrying(null)} data-testid="retry-dialog">
      ${retrying && html`
        <h2>Retry ${retrying.name}?</h2>
        <p>This writes one revision-queue job for ${retrying.name} only, continued from its best turn with ${EXTRA_TURNS} more turns, the same way Revise does. ${view.queue_writes ? "Queue writes are on, so it goes straight into the Control Room revision queue." : "Queue writes are off, so it is kept as a draft in the run folder."}</p>
        <p class="hint">${retrying.retry?.note}</p>
        <label class="field-label" for="retry-note">Note for the retry (optional)</label>
        <textarea id="retry-note" class="review-note" maxlength="4000" value=${retryNote} onInput=${(event) => setRetryNote(event.currentTarget.value)}></textarea>
        <div class="actions">
          <button type="button" class="button button-quiet" onClick=${() => retryDialog.current?.close()}>Cancel</button>
          <button type="button" class="button" data-confirm-retry onClick=${confirmRetry}>Retry this entrant</button>
        </div>
      `}
    </dialog>
    ${promoted && html`<p class="hint" role="status" data-testid="promoted">Last promotion: ${promoted.repo}, branch <code>${promoted.branch}</code>${promoted.pr_url ? html`, <a href=${promoted.pr_url} target="_blank" rel="noopener noreferrer">pull request</a>` : ", not pushed"}. The explorer is regenerated in a separate step.</p>`}
    <dialog class="review-dialog" ref=${dialog} onClose=${() => setSaved(null)} data-testid="save-dialog">
      ${saved && html`
        <h2>Review saved</h2>
        <p>
          ${requests.length
            ? `${plural(requests.length, "revision request")} saved for the revision runner, each with your note, ${EXTRA_TURNS} more turns from its best turn. `
            : "Ranking and notes recorded. No design is marked for revision. "}
          Written to <code>morning-review.json</code> in the run folder.
          ${requests.length > 0 && (saved.queued
            ? " Also added to the Control Room revision queue. Nothing runs these requests until the revision runner (#1116) exists."
            : " Queue writes are off, so no queue was changed. Nothing runs these requests until the revision runner (#1116) exists.")}
        </p>
        <pre class="review-json">${JSON.stringify({ ranking: saved.ranking, notes: saved.notes, revision_requests: requests }, null, 2)}</pre>
        <div class="actions"><button type="button" class="button" onClick=${() => dialog.current?.close()}>Done</button></div>
      `}
    </dialog>
  `;
}

export function ReviewScreen({ route, voter }) {
  const nights = useResource("/api/review/nights");
  const list = nights.status === "ready" ? nights.data.nights : [];
  const runId = route.args[0] || list[0]?.run_id || null;
  const view = useResource(runId ? `${base(runId)}` : null);
  const current = list.find((night) => night.run_id === runId);

  let body;
  if (nights.status === "loading" || nights.status === "idle") body = html`<${Loading} label="Looking for finished nights…" />`;
  else if (nights.status === "error") body = html`<${ErrorState} error=${nights.error} onRetry=${nights.reload} />`;
  else if (list.length === 0) {
    body = html`<${Empty} title="No nights to review yet">
      <p>A night appears here once the nightly runner writes <code>morning-summary.json</code> into its run folder under <code>runs/</code>.</p>
    <//>`;
  } else if (view.status === "error") body = html`<${ErrorState} error=${view.error} onRetry=${view.reload} />`;
  else if (view.status !== "ready") body = html`<${Loading} label="Reading the night's designs…" />`;
  else body = html`<${Night} key=${runId} view=${view.data} voter=${voter} />`;

  const when = current?.night ? new Date(current.night) : null;
  return html`
    <div class="screen screen-review">
      <header class="review-top">
        <div>
          <p class="review-eyebrow">
            Morning Review${when && !Number.isNaN(when.getTime()) ? ` · Night of ${when.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" })}` : ""}
          </p>
          <h1 tabindex="-1">${view.status === "ready" ? view.data.title : current?.title || "Morning Review"}</h1>
        </div>
        <${ControlRoomTabs} current="review" />
      </header>
      ${list.length > 0 && html`<${NightPicker} nights=${list} runId=${runId} />`}
      ${body}
    </div>
  `;
}
