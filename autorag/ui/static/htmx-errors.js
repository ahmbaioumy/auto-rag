/* WO-APP5 point 5: htmx does not swap 4xx/5xx answers by default, so an error card would never appear.
   The server sends the escaped error card as the body of every error. It goes into the notice box next to the question
   (the conversation above stays); without that box it goes into the request's own target. */
document.addEventListener("htmx:beforeSwap", (event) => {
  const status = event.detail.xhr ? event.detail.xhr.status : 0;
  if (status >= 400) {
    const notice = document.getElementById("notice");
    if (notice) event.detail.target = notice;
    event.detail.shouldSwap = true;
    event.detail.isError = false;
  }
});
