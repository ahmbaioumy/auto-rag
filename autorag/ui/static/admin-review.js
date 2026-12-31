"use strict";
document.addEventListener("click", (event) => {
  const button = event.target.closest("button[name='head_action'], button[name='undo_head']");
  if (!button) return;
  const form = document.getElementById("admin-review-form");
  if (!form) return;
  if (button.name === "undo_head") {
    form.querySelectorAll("li[data-review-id]").forEach((item) => {
      const input = form.querySelector(`input[name='staged:${CSS.escape(item.dataset.reviewId)}'][data-origin='head']`);
      if (input) input.remove();
    });
    return;
  }
  form.querySelectorAll("li[data-review-id]").forEach((item) => {
    const rowId = item.dataset.reviewId;
    if (form.querySelector(`input[name='staged:${CSS.escape(rowId)}'][data-origin='hand']`)) return;
    if (button.value === "accept" && (item.dataset.mayTickFromHead !== "true" || item.querySelector(".admin-review-no-proposal"))) return;
    if (button.value === "cross" && item.dataset.mayCrossFromHead !== "true") return;
    const priorHead = form.querySelector(`input[name='staged:${CSS.escape(rowId)}'][data-origin='head']`);
    if (priorHead) priorHead.remove();
    const hidden = document.createElement("input");
    hidden.type = "hidden";
    hidden.name = `staged:${rowId}`;
    hidden.value = button.value === "accept" ? "accepted:" : "open:";
    hidden.dataset.origin = "head";
    form.append(hidden);
  });
});
