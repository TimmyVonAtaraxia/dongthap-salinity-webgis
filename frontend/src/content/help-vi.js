// Plain-language guides, opened from the "Hướng dẫn" button. Keys are section ids.
export const HELP = {
  observations: {
    title: 'Hướng dẫn xem bản đồ độ mặn',
    lead: 'Chỉ 3 bước đơn giản để biết nước quanh nơi bạn ở có bị mặn hay không.',
    steps: [
      {
        number: '1',
        title: 'Tìm nơi bạn ở',
        text: 'Gõ tên xã hoặc tên trạm gần nhà vào ô tìm kiếm, hoặc bấm trực tiếp lên điểm trạm và đoạn kênh trên bản đồ.',
        svg: '<svg viewBox="0 0 120 72" aria-hidden="true"><rect x="6" y="8" width="108" height="20" rx="5" fill="#f8fafc" stroke="#94a3b8" stroke-width="1.5"/><circle cx="18" cy="18" r="4.5" fill="none" stroke="#0369a1" stroke-width="1.8"/><line x1="21.5" y1="21.5" x2="25" y2="25" stroke="#0369a1" stroke-width="1.8" stroke-linecap="round"/><rect x="30" y="15" width="54" height="6" rx="3" fill="#cbd5e1"/><path d="M12 58 Q45 36 74 50 T110 42" fill="none" stroke="#0369a1" stroke-width="4" stroke-linecap="round"/><path d="M62 34c-5.5 0-10 4.3-10 9.6 0 7.1 10 17.4 10 17.4s10-10.3 10-17.4c0-5.3-4.5-9.6-10-9.6z" fill="#ef4444" stroke="#fff" stroke-width="1.5"/><circle cx="62" cy="43.5" r="3" fill="#fff"/></svg>',
      },
      {
        number: '2',
        title: 'Chọn mốc độ mặn',
        text: 'Chọn mốc phù hợp với nhu cầu (mặc định là ranh mặn 1 và 4 g/L). Màu trên sông, kênh và vạch trên biểu đồ sẽ tự đổi theo.',
        svg: '<svg viewBox="0 0 120 72" aria-hidden="true"><rect x="10" y="8" width="100" height="17" rx="4" fill="#e0f2fe" stroke="#0369a1" stroke-width="1.8"/><circle cx="20" cy="16.5" r="3.5" fill="#0369a1"/><rect x="28" y="13.5" width="48" height="6" rx="3" fill="#0369a1"/><rect x="82" y="12.5" width="22" height="8" rx="3" fill="#fff"/><rect x="10" y="29" width="100" height="15" rx="4" fill="#fff" stroke="#cbd5e1" stroke-width="1.2"/><rect x="20" y="34" width="56" height="5" rx="2.5" fill="#94a3b8"/><rect x="10" y="48" width="100" height="15" rx="4" fill="#fff" stroke="#cbd5e1" stroke-width="1.2"/><rect x="20" y="53" width="44" height="5" rx="2.5" fill="#94a3b8"/></svg>',
      },
      {
        number: '3',
        title: 'Xem hôm nay & 7 ngày tới',
        text: 'Bấm các nút ngày phía dưới để xem số đo hôm nay và dự báo 7 ngày tới. Bấm vào trạm để xem thêm triều, mưa và gió.',
        svg: '<svg viewBox="0 0 120 72" aria-hidden="true"><rect x="12" y="8" width="28" height="13" rx="4" fill="#0369a1"/><rect x="44" y="8" width="28" height="13" rx="4" fill="#f1f5f9" stroke="#cbd5e1"/><rect x="76" y="8" width="28" height="13" rx="4" fill="#f1f5f9" stroke="#cbd5e1"/><line x1="14" y1="44" x2="106" y2="44" stroke="#ef4444" stroke-width="1" stroke-dasharray="3 2"/><rect x="18" y="48" width="12" height="16" rx="2" fill="#22c55e"/><rect x="35" y="40" width="12" height="24" rx="2" fill="#f59e0b"/><rect x="52" y="32" width="12" height="32" rx="2" fill="#ef4444"/><rect x="69" y="36" width="12" height="28" rx="2" fill="#fca5a5" stroke="#ef4444" stroke-dasharray="2 2"/><rect x="86" y="45" width="12" height="19" rx="2" fill="#fde68a" stroke="#f59e0b" stroke-dasharray="2 2"/></svg>',
      },
    ],
    legend: [
      ['safe', 'Xanh · Chưa mặn'],
      ['caution', 'Vàng · Mặn nhẹ, cần chú ý'],
      ['risk', 'Đỏ · Mặn cao, không lấy nước'],
      ['unknown', 'Xám · Chưa đủ dữ liệu'],
    ],
    note: 'Lưu ý: Màu trong kênh là số ước tính tham khảo từ trạm gần nhất. Trước khi lấy nước qua cống, nên xem thêm mục Quản lý cống hoặc đo kiểm tại chỗ.',
  },
  gates: { title: 'Hướng dẫn kiểm tra cống', body: [
    '1. Chọn cống trong danh sách.',
    '2. Nhập số đo cùng một thời điểm ở hai phía cống: độ mặn (g/L) hoặc EC, mực nước cùng hệ cao độ, giờ đo, người đo, tình trạng công trình.',
    '3. Bấm kiểm tra và xem kết quả.',
    'Kết quả chỉ để tham khảo, không phát lệnh đóng hay mở cống. Làm theo quy trình của đơn vị quản lý công trình.',
    'Số đo bạn nhập là lời khai; ứng dụng không xác minh pháp lý hay đường nước thông nhau. Gần nhau trên bản đồ chưa chắc đã thông nước.',
    'Chưa có dự báo riêng cho từng cống. Phần Thông tin cống chỉ nêu xu thế tại trạm.',
    'Ai cũng gửi được thông tin công trình. Hồ sơ chờ duyệt, không hiển thị công khai. Muốn bổ sung cho cống có sẵn: chọn cống rồi bấm "Bổ sung hồ sơ cống đang chọn".'] },
};
