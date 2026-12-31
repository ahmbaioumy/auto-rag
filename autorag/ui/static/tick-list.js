// The head icons, the counts and Save of a list decided row by row. Every row also works without this script.
for (const form of document.querySelectorAll("form[data-tick-list]")) {
  const rows = [...form.querySelectorAll("[data-row]")];
  const save = form.querySelector("[data-save]");
  const head = form.querySelector(".tick-head");
  const field = (row) => row.querySelector("input[type=text]");
  const mark = (row, value) => row.querySelector(`input[type=radio][name^="mark:"][value="${value}"]`);
  const skip = (row) => row.querySelector("input[name^='skip:']");
  const shown = (row) => row.dataset.shown;

  function state(row) {
    const value = field(row).value.trim();
    if (skip(row).checked) return "skip";
    if (value && value !== shown(row)) return "own";
    if (value && mark(row, "ok")?.checked) return "ok";
    return "open";
  }

  function count() {
    const found = {ok: 0, no: 0, own: 0, skip: 0, open: 0, look: 0};
    for (const row of rows) {
      const now = state(row);
      found[now] += 1;
      if (mark(row, "no")?.checked) found.no += 1;
      if (now === "open" && row.dataset.look) found.look += 1;
      row.dataset.state = now;
    }
    for (const [name, number] of Object.entries(found)) form.querySelector(`[data-count="${name}"]`).textContent = number;
    save.disabled = found.open > 0;
  }

  // X refuses the shown value: the field is emptied for the right one. A tick brings the shown value back.
  function decide(row, value, byHead) {
    const radio = mark(row, value);
    if (!radio) return;
    radio.checked = true;
    field(row).value = value === "ok" ? shown(row) : "";
    skip(row).checked = false;
    row.dataset.by = byHead ? value : "";
    if (!byHead) row.dataset.hand = "1";
  }

  function undo(row) {
    for (const radio of row.querySelectorAll("input[name^='mark:']")) radio.checked = false;
    field(row).value = shown(row);
    row.dataset.by = "";
    delete row.dataset.hand;
  }

  head.hidden = false;
  for (const button of head.querySelectorAll("[data-all]")) {
    button.addEventListener("click", () => {
      const value = button.dataset.all;
      const press = button.getAttribute("aria-pressed") !== "true";
      for (const other of head.querySelectorAll("[data-all]")) other.setAttribute("aria-pressed", "false");
      button.setAttribute("aria-pressed", String(press));
      for (const row of rows) {
        if (row.dataset.hand || row.offsetParent === null || !shown(row)) continue;  // a choice made by hand wins
        if (!press) { if (row.dataset.by === value) undo(row); continue; }
        if (value === "ok" && row.dataset.look) { if (row.dataset.by) undo(row); continue; }
        decide(row, value, true);
      }
      count();
    });
  }

  for (const row of rows) {
    let was = row.querySelector("input[name^='mark:']:checked");
    for (const radio of row.querySelectorAll("input[name^='mark:']")) {
      radio.addEventListener("click", () => {  // the same icon again takes the choice back
        if (was === radio) { undo(row); was = null; } else { decide(row, radio.value, false); was = radio; }
        count();
      });
    }
    for (const pick of row.querySelectorAll("input[name^='pick:']")) {
      pick.addEventListener("click", () => {
        field(row).value = pick.value;
        skip(row).checked = false;
        row.dataset.hand = "1";
        count();
      });
    }
    field(row).addEventListener("input", () => {
      row.dataset.hand = "1";
      for (const radio of row.querySelectorAll("input[type=radio]")) radio.checked = false;
      was = null;
      count();
    });
    skip(row).addEventListener("change", () => { row.dataset.hand = "1"; count(); });
  }
  // Enter in a field saves nothing: only the Save button does
  form.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target.matches("input[type=text]")) event.preventDefault();
  });
  count();
}
