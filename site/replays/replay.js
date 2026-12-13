(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  // The open transcript also works when only some scripts arrive.
  if (typeof catalog === "undefined" || typeof art === "undefined") return;
  const groups = document.querySelectorAll("[data-group]");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const scrub = $("scrub");
  let current, frame = 0, timer;
  const caption = item => item.parent ? item.title + " · " + item.change : item.title;
  const paused = () => timer === undefined;
  function stop() {
    clearInterval(timer);
    timer = undefined;
    $("play").title = $("play").ariaLabel = "Play";
    $("symbol").setAttribute("d","M6 3 21 12 6 21Z");
  }
  function draw(i) {
    frame = Math.max(0, Math.min(current.frames.length - 1, i));
    // Only locally authored SVG primitives enter innerHTML.
    $("scene").innerHTML = art.render(current.id,frame);
    scrub.value = frame + 1;
    scrub.setAttribute("aria-valuetext", `Synthetic frame ${frame + 1} of ${current.frames.length}`);
    $("count").textContent = `Synthetic frame ${frame + 1}/${current.frames.length}`;
    $("caption").textContent = current.frames[frame];
    // Native disabled buttons drop keyboard focus on reaching an endpoint.
    $("prev").setAttribute("aria-disabled", String(frame === 0));
    $("next").setAttribute("aria-disabled", String(frame === current.frames.length - 1));
    if (frame === current.frames.length - 1) stop();
  }
  function seek(i) {
    stop();
    draw(i);
  }
  function start() {
    if (reduced.matches || document.hidden || !paused()) return;
    if (frame === current.frames.length - 1) draw(0);
    $("play").title = $("play").ariaLabel = "Pause";
    $("symbol").setAttribute("d","M5 4h5v16H5zM14 4h5v16H14z");
    timer = setInterval(() => draw(frame+1), 2000 / Number($("speed").value));
  }
  function motionChanged() {
    stop();
    if (reduced.matches && document.activeElement === $("speed")) scrub.focus();
    $("speed").disabled = reduced.matches;
    $("play").setAttribute("aria-disabled", String(reduced.matches));
    $("motion").textContent = reduced.matches
      ? "Reduced motion is on. Use the frame buttons or slider to step through the story."
      : "";
  }
  function select(item) {
    stop();
    // Keep the link aligned with the visible story when choosing a new one.
    if (current && current.id !== item.id) {
      const url = "?story=" + encodeURIComponent(item.id);
      try { history.replaceState(null, "", url); } catch {
        // Some browsers only permit local files to update the fragment.
        history.replaceState(null, "", "#story=" + item.id);
      }
    }
    current = item;
    scrub.max = item.frames.length;
    $("picker").value = item.id;
    for (const button of $("library").children) {
      if (button.value === item.id) button.setAttribute("aria-current","true");
      else button.removeAttribute("aria-current");
    }
    $("kind").textContent = item.parent ? "Variant" : "Mission";
    $("version").textContent = item.parent ? "Draft variant" : "Sketch " + item.revision.slice(0,8);
    $("version").ariaLabel = $("version").textContent + " · Version and provenance";
    $("title").textContent = caption(item);
    for (const key of ["brief","gate","measure"]) $(key).textContent = item[key];
    draw(0);
  }
  function group(name, requested) {
    const items = catalog[name];
    for (const tab of groups) tab.setAttribute("aria-pressed", String(tab.dataset.group === name));
    $("note").textContent = name === "missions"
      ? "Explore five new missions. These four-frame sketches illustrate the questions each mission asks."
      : "Each variant changes a separate parent mission. Its grading rules and results stay separate.";
    $("library").replaceChildren();
    $("picker").replaceChildren();
    for (const item of items) {
      const button = document.createElement("button");
      button.value = item.id;
      button.innerHTML = art.render(item.id,0,true);
      const label = document.createElement("span");
      label.textContent = item.title;
      const sub = document.createElement("small");
      sub.textContent = item.change || "Mission";
      label.append(sub);
      button.append(label);
      button.onclick = () => select(item);
      $("library").append(button);
      $("picker").add(new Option(caption(item),item.id));
    }
    $("picker").onchange = () => select(items[$("picker").selectedIndex]);
    select(items.find(item => item.id === requested) || items[0]);
  }
  function dialog(title, paragraphs) {
    stop();
    $("subject").textContent = title;
    $("details").replaceChildren();
    for (const [text,value] of paragraphs) {
      const p = document.createElement("p");
      p.textContent = text;
      if (value) {
        const code = document.createElement("code");
        code.textContent = value;
        p.append(code);
      }
      $("details").append(p);
    }
    $("info").showModal();
  }
  $("version").onclick = () => dialog("Version and provenance",[
    [caption(current),current.id],
    ...(current.parent ? [["Internal draft version",current.version],["Parent mission",current.parent]] : []),
    [current.parent ? "Frozen parent commit" : "Original sketch revision", current.revision],
    ["Synthetic mock data · hand-drawn frames",catalog.schema],
    [current.parent ? "The revision identifies the parent mission, not a tested variant." : "The revision identifies the original mission sketch."],
    ["No graded run, measured difficulty or release is implied."]
  ]);
  $("guide").onclick = () => dialog("Replay guide",[
    ["Select a mission or a separately versioned variant. Open the version beside the title for its source revision."],
    ["Play advances four synthetic illustrations. Reduced motion keeps playback manual. Restart returns to the first frame."],
    ["On the slider or playback buttons, use Left and Right to step, Home or End to jump, and Escape to pause. Space on the slider toggles playback. Scrubbing pauses immediately."],
    ["Open “Read all storyboards as text” below the replay for every caption."],
    ["Qualification asks whether required checks were met. Performance measures how well a design did. Neither can be inferred from these sketches."],
    ["All data are synthetic. Frame numbers indicate story order only."]
  ]);
  $("play").onclick = () => paused() ? start() : stop();
  $("speed").onchange = () => { if (!paused()) { stop(); start(); } };
  scrub.onpointerdown = stop;
  scrub.oninput = () => seek(scrub.valueAsNumber - 1);
  $("prev").onclick = () => { if (frame > 0) seek(frame - 1); };
  $("next").onclick = () => { if (frame < current.frames.length - 1) seek(frame + 1); };
  $("reset").onclick = () => seek(0);
  $("replay").addEventListener("keydown", event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const {key, target} = event;
    if (target === $("speed") || target === $("version")) return;
    if (key === " " && (target === scrub || target === $("replay"))) {
      event.preventDefault();
      if (!event.repeat) $("play").click();
      return;
    }
    // Preserve native range stepping. Stop even when the value cannot change.
    if (target === scrub) {
      if (["ArrowUp","ArrowDown","ArrowLeft","ArrowRight","Home","End","PageUp","PageDown"].includes(key)) stop();
      return;
    }
    const positions = {ArrowLeft: frame - 1, ArrowRight: frame + 1, Home: 0, End: current.frames.length - 1};
    if (Object.hasOwn(positions, key)) {
      event.preventDefault();
      seek(positions[key]);
    }
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && !paused()) stop();
  });
  document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); });
  window.addEventListener("pagehide", stop);
  window.addEventListener("blur", stop);
  reduced.addEventListener("change", motionChanged);
  groups.forEach(tab => tab.onclick = () => group(tab.dataset.group));
  // Never substitute a different story or suggest a comparison for a stale link.
  const query = new URLSearchParams(location.search);
  const local = location.protocol === "file:" && location.hash.startsWith("#story=");
  const requested = local ? location.hash.slice(7) : query.get("story");
  if ([...query.keys()].some(key => key !== "story") ||
      query.getAll("story").length > 1 ||
      (requested !== null && ![...catalog.missions, ...catalog.variants].some(item => item.id === requested))) {
    $("unavailable").hidden = false;
    return;
  }
  const initial = catalog.variants.some(item => item.id === requested) ? "variants" : "missions";
  group(initial, requested);
  motionChanged();
  document.querySelector(".workspace").hidden = false;
  $("guide").hidden = false;
  document.querySelector(".skip").href = "#replay";
  $("transcript").open = false;
  $("transcript").addEventListener("toggle", () => { if ($("transcript").open) stop(); });
})();
