document.addEventListener("click", async (event) => {
  const answer = event.target.closest("[data-copy-answer]");
  if (answer) {
    const status = answer.parentElement.querySelector(".answer-action-status");
    try {
      await navigator.clipboard.writeText(answer.dataset.copyAnswer);
      status.textContent = answer.dataset.copied;
    } catch (_error) {
      status.textContent = answer.dataset.copyFailed;
    }
    return;
  }
  const button = event.target.closest("[data-copy-details]");
  if (!button) return;
  await navigator.clipboard.writeText(button.dataset.copyDetails);
  button.nextElementSibling.textContent = button.dataset.copied;
});
