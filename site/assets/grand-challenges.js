(() => {
  "use strict";
  const panel = document.getElementById("planetary-engineering");
  const filters = panel.querySelector(".gc-filters");
  const fields = Array.from(filters.querySelectorAll("select"));
  const domain = filters.querySelector('[name="domain"]');
  const cards = panel.querySelectorAll("article");
  const count = document.getElementById("gc-count");
  const planetary = "Planetary Engineering";

  function filter() {
    let shown = 0;
    for (const card of cards) {
      card.hidden = fields.some(field => field.value && card.dataset[field.name] !== field.value);
      if (!card.hidden) shown++;
    }
    count.textContent = shown
      ? `${shown} of ${cards.length} stories`
      : "No stories match these filters. Choose Show all stories to reset.";
  }

  // Restore the shared view on direct visits and history navigation. A story
  // permalink must always reveal its target, even after filtering.
  function restore() {
    for (const field of fields) field.value = "";
    if (location.hash === "#" + panel.id) domain.value = planetary;
    if (location.hash.startsWith("#filters=")) {
      const values = new URLSearchParams(location.hash.slice(9));
      for (const field of fields) {
        const value = values.get(field.name);
        if (Array.from(field.options).some(o => o.value === value)) field.value = value;
      }
    }
    filter();
  }

  filters.addEventListener("change", () => {
    const onlyPlanetary = domain.value === planetary && fields.every(f => f === domain || !f.value);
    const selected = new URLSearchParams();
    for (const field of fields) if (field.value) selected.set(field.name, field.value);
    const hash = selected.size ? "#filters=" + selected.toString() : "#catalog";
    history.replaceState(null, "", onlyPlanetary ? "#" + panel.id : hash);
    filter();
  });
  panel.classList.add("enhanced");
  filters.hidden = false;
  window.addEventListener("hashchange", restore);
  window.addEventListener("pageshow", restore);
  panel.querySelector('a[href$="#catalog"]').addEventListener("click", restore);
  restore();
})();

// A diagram only. All measurements are SVG coordinates, never grading inputs.
(() => {
  const lab = document.getElementById("crossing-lab");
  if (!lab) return;
  const level = document.getElementById("gc-water");
  const animal = document.getElementById("gc-animal");
  function draw() {
    const y = [192,145,104][level.valueAsNumber];
    const desc = ["Low","Rising","Flood"][level.valueAsNumber];
    const height = Number(animal.value);
    level.setAttribute("aria-valuetext",desc);
    document.getElementById("gc-level").textContent = desc;
    const outcomes = [166,118].map((bank,i) => {
      const box = lab.querySelectorAll(".gc-space")[i];
      const wet = y <= bank, tight = bank-height < 68;
      box.setAttribute("height",height);
      box.setAttribute("y",bank-height);
      box.classList.toggle("tight",tight);
      const state = wet ? "flooded" : tight ? "too tight" : "open";
      const name = i ? "High bank" : "Low bank";
      document.getElementById(i ? "gc-high" : "gc-low").textContent = name+" · "+state;
      return name+" "+(wet ? "is flooded" : tight ? "lacks headroom" : "is open");
    });
    lab.querySelectorAll(".gc-river").forEach(river => {
      river.setAttribute("y",y);
      river.setAttribute("height",216-y);
    });
    document.getElementById("gc-result").textContent = outcomes.join(". ")+". The dotted box shows the space the animal needs.";
  }
  level.addEventListener("input",draw);
  animal.addEventListener("change",draw);
  window.addEventListener("pageshow",draw);
  draw();
  lab.hidden = false;
  lab.parentElement.querySelector("img").hidden = true;
})();
