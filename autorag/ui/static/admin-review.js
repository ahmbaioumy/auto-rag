"use strict";
// The review list without a reload: the head icons mark the rows on the screen, only Save (or another page) sends.
(() => {
  const form = document.getElementById("admin-review-form");
  if (!form) return;
  const rows = () => form.querySelectorAll("tbody tr[data-row]");
  const mark = (row) => row.querySelector(".ar-marks input[type=radio]:checked");
  const head = (row) => row.querySelector("input[type=hidden][name^='h:']");
  const picked = (row) => row.querySelector("input[name^='v:']:checked")
    || [...row.querySelectorAll("input[name^='t:']")].find((field) => field.value.trim());
  const remember = () => form.querySelectorAll("input[type=radio]").forEach((r) => { r.dataset.was = r.checked ? "1" : ""; });

  function recount() {
    const save = form.querySelector("[data-save]");
    const counts = {};
    const names = ["accepted", "corrected", "refused", "left_out", "later", "open", "need_own_look"];
    const attr = (kind, name) => save.getAttribute(`data-${kind}-${name.replaceAll("_", "-")}`);
    names.forEach((name) => { counts[name] = Number(attr("other", name)); });
    rows().forEach((row) => {
      const chosen = mark(row);
      const choice = picked(row);
      if (chosen && chosen.value === "accept") counts.accepted += 1;
      else if (choice) counts[choice.value === "__out" ? "left_out" : choice.value === "__later" ? "later" : "corrected"] += 1;
      else if (chosen) counts.refused += 1;
      else if (row.dataset.done !== "1") counts[row.querySelector(".ar-own") ? "need_own_look" : "open"] += 1;
    });
    const always = ["accepted", "refused", "open", "need_own_look"];
    save.textContent = `${save.dataset.save}: ` + names.filter((n) => counts[n] || always.includes(n))
      .map((n) => `${attr("word", n)} ${counts[n]}`).join(", ");
  }

  function headAction(action) {
    rows().forEach((row) => {
      const chosen = mark(row);
      const byHead = chosen && head(row).value === chosen.value;
      if (action === "undo") {
        if (byHead) { chosen.checked = false; head(row).value = ""; }
        return;
      }
      if ((chosen && !byHead) || picked(row) || row.dataset[action === "accept" ? "tick" : "cross"] !== "1") return;
      const radio = row.querySelector(`.ar-marks input[value="${action}"]`);
      radio.checked = true;
      head(row).value = action;
    });
    remember();
    recount();
  }

  form.addEventListener("click", (event) => {
    const button = event.target.closest("button[name=head]");
    if (button) {
      event.preventDefault();
      headAction(button.value);
      return;
    }
    const radio = event.target;
    if (!radio.matches("input[type=radio]")) return;
    if (radio.dataset.was === "1") radio.checked = false;  // a second click takes the choice back
    const row = radio.closest("tr");
    if (row) head(row).value = "";
    remember();
    recount();
  });
  form.addEventListener("keyup", (event) => {  // the space bar on a ticked mark takes it back, as a click does
    const radio = event.target;
    if (event.key !== " " || !radio.matches("input[type=radio]") || radio.dataset.was !== "1") return;
    event.preventDefault();
    radio.checked = false;
    const row = radio.closest("tr");
    if (row) head(row).value = "";
    remember();
    recount();
  });
  form.addEventListener("input", recount);
  window.addEventListener("pageshow", () => { remember(); recount(); });
  remember();
  recount();
})();
