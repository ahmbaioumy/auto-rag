/* Own page refresh for the build and update pages: works on a PC without internet. It reads the same attributes the pages
   already carry (hx-get, hx-trigger="every Ns", hx-select) and replaces that one block; "HX-Refresh: true" loads the page again. */
(function () {
  "use strict";
  function watch(element) {
    var found = /every\s+(\d+(?:\.\d+)?)\s*s/.exec(element.getAttribute("hx-trigger") || "");
    var url = element.getAttribute("hx-get");
    if (!found || !url) { return; }
    function again() { window.setTimeout(load, Number(found[1]) * 1000); }
    function load() {
      fetch(url, { credentials: "same-origin", headers: { "HX-Request": "true" }, cache: "no-store" }).then(function (reply) {
        if (reply.headers.get("HX-Refresh") === "true" || reply.redirected) { window.location.reload(); return null; }
        if (!reply.ok) { again(); return null; }
        return reply.text().then(function (text) {
          var page = new DOMParser().parseFromString(text, "text/html");
          var select = element.getAttribute("hx-select");
          var next = select ? page.querySelector(select) : page.body.firstElementChild;
          if (!next) { window.location.reload(); return; }
          /* an opened "details" stays as the reader left it: nothing is replaced while one is open */
          if (element.querySelector("details[open]")) { again(); return; }
          element.replaceWith(next);
          watch(next);
        });
      }).catch(again);
    }
    again();
  }
  Array.prototype.forEach.call(document.querySelectorAll("[hx-get][hx-trigger]"), watch);
}());
