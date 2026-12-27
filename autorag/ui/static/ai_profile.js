"use strict";

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-profile-reset]");
  if (!button) return;
  button.closest("fieldset").querySelectorAll("[data-recommended]").forEach((field) => {
    field.value = field.dataset.recommended;
  });
});
