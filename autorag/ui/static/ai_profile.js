"use strict";

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-profile-recommended]");
  if (!button) return;
  const form = button.closest("form");
  const profile = form && form.querySelector('select[name="profile"]');
  if (profile) profile.value = button.dataset.profileRecommended;
});
