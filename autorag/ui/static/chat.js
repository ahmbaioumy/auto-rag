/* Chat page: working state, no double sending, empty box after success, Enter sends, visible failure. */
(() => {
  let busy = false;
  const byId = (id) => document.getElementById(id);
  const isAsk = (form) => form.getAttribute("action") === "/ask";

  function setBusy(on) {
    busy = on;
    byId("working").hidden = !on;
    document.querySelectorAll('form[action="/ask"] button').forEach((button) => { button.disabled = on; });
  }

  /* capture phase: runs before htmx, so a second send is stopped completely */
  document.addEventListener("submit", (event) => {
    const confirmation = event.target.dataset.confirm;
    if (confirmation && !window.confirm(confirmation)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    if (!isAsk(event.target)) return;
    if (busy) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    busy = true;
    /* later, so that the clicked button's own value is still sent */
    setTimeout(() => { if (busy) setBusy(true); }, 0);
  }, true);

  document.addEventListener("keydown", (event) => {
    if (event.target.id !== "question" || event.key !== "Enter" || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    if (!busy) event.target.form.requestSubmit();
  });

  document.addEventListener("htmx:beforeRequest", (event) => {
    const form = event.detail.elt;
    if (!form.closest || !form.closest('form[action="/ask"]')) return; /* "Answer without AI" must not end the waiting state */
    const xhr = event.detail.xhr;
    const typed = form.classList.contains("ask-form");
    byId("notice").replaceChildren();
    byId("send-failed").hidden = true;
    /* on the request itself: it ends for every outcome, also when the clicked button is already gone from the page */
    xhr.addEventListener("loadend", () => {
      setBusy(false);
      if (xhr.status === 0) byId("send-failed").hidden = false;
      if (typed && xhr.status === 200) byId("question").value = "";
      byId("question").focus({ preventScroll: true });
    });
  });

  document.addEventListener("htmx:afterSettle", () => {
    const last = document.querySelector("#answer article:last-of-type");
    if (last) last.scrollIntoView({ block: "nearest" });
  });

  window.addEventListener("pageshow", () => setBusy(false));
})();
