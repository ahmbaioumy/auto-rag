// Sends the chosen report files as text of the form (the app takes no multipart upload). The files are only read.
document.addEventListener("DOMContentLoaded", function () {
  const form = document.getElementById("rule-add");
  if (!form) return;
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    const files = [];
    form.querySelectorAll('input[type="file"]').forEach(function (input) { files.push(...input.files); });
    if (!files.length) return;
    const holder = document.getElementById("rule-files");
    holder.textContent = "";
    Promise.all(files.map(function (file) {
      return new Promise(function (resolve, reject) {
        const reader = new FileReader();
        reader.onload = function () { resolve([file.name, String(reader.result).split(",")[1] || ""]); };
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
    })).then(function (read) {
      read.forEach(function (item) {
        const field = document.createElement("input");
        field.type = "hidden";
        field.name = "file:" + item[0];
        field.value = item[1];
        holder.appendChild(field);
      });
      HTMLFormElement.prototype.submit.call(form);
    });
  });
});
