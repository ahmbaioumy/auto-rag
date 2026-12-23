document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy-details]");
  if (!button) return;
  await navigator.clipboard.writeText(button.dataset.copyDetails);
  button.nextElementSibling.textContent = button.dataset.copied;
});
