document.addEventListener("DOMContentLoaded", function () {
  const form = document.getElementById("excel-upload-form");
  if (!form) return;
  const fileInput = document.getElementById("excel-workbook");
  const nameInput = form.querySelector('input[name="workbook_name"]');
  const dataInput = form.querySelector('input[name="workbook_data"]');
  const status = document.getElementById("excel-upload-status");
  form.addEventListener("submit", function (event) {
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    event.preventDefault();
    const reader = new FileReader();
    reader.onload = function () {
      const result = String(reader.result || "");
      const separator = result.indexOf(",");
      if (separator < 0) {
        status.textContent = form.dataset.readError;
        return;
      }
      nameInput.value = file.name;
      dataInput.value = result.slice(separator + 1);
      form.submit();
    };
    reader.onerror = function () { status.textContent = form.dataset.readError; };
    reader.readAsDataURL(file);
  });
});
