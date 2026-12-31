// The server sends every list open, so all of it is reachable without this script. With it, the lists start closed
// (data-close), the column search works and a form cannot be sent twice.
for (const list of document.querySelectorAll("details[data-close]")) list.open = false;
for (const box of document.querySelectorAll(".layer-search-box")) box.hidden = false;
const wrong = document.querySelector("[autofocus]");
const asked = location.hash && document.getElementById(location.hash.slice(1));
if (wrong) wrong.scrollIntoView({block: "center"});
else if (asked) asked.scrollIntoView();

document.addEventListener("input", (event) => {
  if (!event.target.matches(".layer-search")) return;
  const query = event.target.value.trim().toLocaleLowerCase();
  const section = event.target.closest(".finished-layer");
  for (const column of section.querySelectorAll(".layer-column")) {
    column.hidden = query !== "" && !column.dataset.search.toLocaleLowerCase().includes(query);
  }
  const heading = section.querySelector(".layer-attention");  // no heading over nothing
  if (heading) heading.hidden = section.querySelector(":scope > .layer-column:not([hidden])") === null;
  const table = section.querySelector(".layer-table");
  if (table) table.open = query !== "" && table.querySelector(".layer-column:not([hidden])") !== null;
});

// the search field under "Advanced": shows the settings that hold every word, in opened groups; empty = closed again
document.addEventListener("input", (event) => {
  if (!event.target.matches(".opt-search")) return;
  const words = event.target.value.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  for (const group of event.target.closest(".advanced").querySelectorAll(":scope > details")) {
    let found = false;
    for (const setting of group.querySelectorAll(".opt")) {
      const text = setting.textContent.toLocaleLowerCase();
      setting.hidden = !words.every((word) => text.includes(word));
      found = found || !setting.hidden;
    }
    group.hidden = !found;
    group.open = words.length > 0 && found;
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.matches(".opt-search")) event.preventDefault();  // never saves the page
});

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.dataset.sent) event.preventDefault();
  else form.dataset.sent = "1";
});
window.addEventListener("pageshow", () => {
  for (const form of document.querySelectorAll("form[data-sent]")) delete form.dataset.sent;
});
