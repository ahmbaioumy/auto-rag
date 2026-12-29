document.addEventListener("input", (event) => {
  if (!event.target.matches(".layer-search")) return;
  const query = event.target.value.trim().toLocaleLowerCase();
  const table = event.target.closest(".layer-table");
  for (const column of table.querySelectorAll(".layer-column")) {
    column.hidden = query !== "" && !column.dataset.search.toLocaleLowerCase().includes(query);
  }
});
