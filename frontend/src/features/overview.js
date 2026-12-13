import { $ } from "../shared/ui.js";
import { requestJSON } from "../api.js";

export function renderOverview(summary) {
  $("modeBadge").textContent = summary.storage_mode === "postgres" ? "PostgreSQL" : "Snapshot có nguồn";
}

export function bindDatabaseCheck() {
  $("checkDatabase").addEventListener("click", async () => {
    $("checkDatabase").disabled = true;
    $("dbStatus").textContent = "Đang kiểm tra kết nối dữ liệu…";
    try {
      await requestJSON("/health");
      $("dbStatus").textContent = "Đã kết nối dữ liệu. Xem lịch sử ngay trong mục Quan trắc.";
    } catch (error) {
      $("dbStatus").textContent = error.message;
    } finally {
      $("checkDatabase").disabled = false;
    }
  });
}
