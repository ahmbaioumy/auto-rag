/* WO-APP5 point 5: htmx does not swap 4xx/5xx answers by default, so an error card would never appear in #answer.
   The server sends the escaped error card as the body of every error; swap it into the request's target like a normal answer. */
document.addEventListener("htmx:beforeSwap", (event) => {
  const status = event.detail.xhr ? event.detail.xhr.status : 0;
  if (status >= 400) {
    event.detail.shouldSwap = true;
    event.detail.isError = false;
  }
});
