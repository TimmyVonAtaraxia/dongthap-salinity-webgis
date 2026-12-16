import { $, node } from "../shared/ui.js";
import { requestJSON } from "../api.js";

export function renderOverview(summary) {
  $("modeBadge").textContent = summary.storage_mode === "postgres" ? "PostgreSQL" : "Snapshot có nguồn";
}

export function bindDatabaseCheck(host) {
  const button = node("button", "Kiểm tra kết nối dữ liệu", "secondary");
  button.type = "button";
  button.dataset.visibleForRoles = "FIELD_STAFF INSPECTOR";
  button.hidden = true;
  host.prepend(button);
  button.addEventListener("click", async () => {
    button.disabled = true;
    button.textContent = "Đang kiểm tra…";
    try {
      await requestJSON("/health");
      button.textContent = "Đã kết nối dữ liệu";
      button.title = "";
    } catch (error) {
      button.textContent = "Chưa kết nối được · thử lại";
      button.title = error.message;
    } finally {
      button.disabled = false;
    }
  });
}
