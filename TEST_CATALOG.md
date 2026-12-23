# TEST_CATALOG.md — Danh Mục Kịch Bản Kiểm Thử & Unit Tests (Demo v1.2)

- **Dự án:** AI Agent Lập và Điều Phối Lịch Họp Doanh Nghiệp (`ai-meeting-scheduler`)
- **Mốc thời gian giả lập chuẩn (`app/config.py`):** Thứ Hai, `2027-03-15T09:00:00` (phạm vi hiển thị 2 tuần làm việc: `15/03/2027 – 26/03/2027`, giờ hành chính `08:30–12:00` và `13:30–17:30`).
- **Dữ liệu hạt giống (`app/database/seed_data.py`):** `15` nhân sự (`4` phòng ban: Ban Giám đốc, Kỹ thuật, Kinh doanh, Nhân sự), `4` phòng họp (`Phòng Hoa Sen` 4 chỗ, `Phòng Sao Mai` 8 chỗ + máy chiếu, `Phòng Bạch Dương` 12 chỗ + máy chiếu + video, `Hội trường Lớn` 20 chỗ + máy chiếu + video) và `21` cuộc họp nền (trong đó có `6` lịch cố định `is_locked = 1`: `#1`, `#4`, `#8`, `#10`, `#12`, `#15`).

---

## Phần 1: 7 Kịch Bản Chạy Nhanh Ở Màn Hình 1 (`Lịch & Điều phối`)

Nguồn: `MAIN_DEMO_PROMPTS` và `V12_QUICK_PROMPTS` trong `ui/streamlit_app.py`.

| Mã | Tên nút | Câu tiếng Việt thực tế trong code | Mục đích & Kết quả kỳ vọng |
| :--- | :--- | :--- | :--- |
| `TC01` | `TC01 · Đặt lịch` | `"Xếp họp review kỹ thuật 1 tiếng chiều thứ Năm với team Dev, cần phòng có máy chiếu"` | Đặt họp mới bình thường cho 5 nhân sự phòng Kỹ thuật (`#3`–`#7`) chiều Thứ Năm (`18/03/2027`), yêu cầu máy chiếu. Kỳ vọng: `OPTIMAL`, không dời lịch nào, đề xuất `14:30–15:30` tại **Phòng Sao Mai**, tạo xem trước `[DỰ KIẾN MỚI]` và chờ xác nhận HITL. |
| `TC02` | `TC02 · Trùng tên` | `"Đặt lịch gặp Nam sáng mai"` | Kiểm tra phân giải thực thể trùng tên (`Nguyễn Văn Nam` — Kỹ thuật và `Trần Hoài Nam` — Kinh doanh) và thiếu thời lượng họp. Kỳ vọng: dừng ở `ask_clarification_node`, hỏi làm rõ người cần mời & thời lượng, chưa gọi CP-SAT. |
| `TC03` | `TC03 · Họp khẩn` | `"Xếp gấp cuộc họp xử lý sự cố 1 tiếng chiều thứ Ba với Giám đốc và team Dev"` | Kiểm tra điều phối xung đột ưu tiên cao (`priority = 4`, Khẩn cấp) chiều Thứ Ba (`16/03/2027`). Kỳ vọng: `OPTIMAL`, xếp cuộc họp mới `15:00–16:00` tại **Phòng Sao Mai**, tự động dời đúng 1 lịch ưu tiên Thấp (`#9` *Chia sẻ công cụ nội bộ team Kỹ thuật*), giữ nguyên 2 lịch cố định (`#8`, `#10`) và hiển thị Visual HITL (`[DỰ KIẾN MỚI]`, `[CŨ - SẮP DỜI]`, `[DỰ KIẾN DỜI TỚI]`). |
| `TC04` | `TC04 · Lịch khóa` | `"Đặt họp trao đổi chiến lược 2 tiếng sáng thứ Tư từ 9h đến 11h với Giám đốc và anh Đức Anh"` | Kiểm tra bảo vệ lịch cố định (`#12` *Họp ký kết hợp đồng đối tác Nhật Bản*, `09:30–11:00`, `is_locked = 1`) sáng Thứ Tư (`17/03/2027`). Kỳ vọng: trả về `INFEASIBLE`, từ chối ghi đè lịch khóa và gợi ý tối đa 3 khung giờ thay thế khả dụng cùng ngày. |
| `TC11` | `TC11 · Dời #11 tuần sau` | `"Dời cuộc họp #11 sang 9h sáng thứ Ba tuần sau"` | Kiểm tra phân giải ngày tương đối `"thứ Ba tuần sau"` (`23/03/2027`, Tuần 2) và dời trực tiếp theo mã `#11` (*Review code module thanh toán*). Kỳ vọng: `OPTIMAL`, đề xuất UPDATE trực tiếp `#11` sang `09:00–10:00` ngày `23/03/2027` (bảo toàn máy chiếu, 0 tạo trùng lặp) và chờ xác nhận HITL. |
| `TC08` | `TC08 · Hủy tổng kết` | `"Hủy họp tổng kết"` | Kiểm tra tìm kiếm mờ bỏ từ nhiễu (`"họp"`) khớp nhiều cuộc họp (`#20` *Tổng kết công tác hành chính nhân sự* và `#21` *Tổng kết doanh số tuần* ngày `19/03/2027`). Kỳ vọng: liệt kê rõ `#20` và `#21`, yêu cầu người dùng chọn đích danh mã `#ID` trước khi vào cổng HITL. |
| `TC07` | `TC07 · Xem lịch Thứ Sáu` | `"Xem lịch họp ngày thứ Sáu"` | Kiểm tra nhánh tra cứu chỉ đọc (`intent = "query"`) cho Thứ Sáu (`19/03/2027`). Kỳ vọng: liệt kê đủ 3 cuộc họp kèm `#ID` (`#19`, `#20`, `#21`), không gọi CP-SAT và không kích hoạt HITL. |

---

## Phần 2: 6 Kịch Bản Mẫu Ở Màn Hình 4 (`Kiểm thử & Sandbox`)

Nguồn: `SANDBOX_SCENARIOS` trong `ui/streamlit_app.py`. Mọi kịch bản chạy cô lập trên luồng `sandbox_<uuid>` (không ghi `data/scheduler.db` trừ khi người dùng chủ động bấm `Chuyển sang Lịch & Xác nhận HITL`).

| Mã | Câu tiếng Việt thực tế | Nhánh LangGraph đi qua (Chạy / Bỏ qua) | Kết quả kỳ vọng |
| :--- | :--- | :--- | :--- |
| `TC03` | `"Xếp gấp cuộc họp xử lý sự cố 1 tiếng chiều thứ Ba với Giám đốc và team Dev"` | **B1** `extract_node` (`done`/`fallback`) → **B2** `resolve_entities_node` (`done`: 6 nhân sự) → **B3** `solve_schedule_node` (`done`: CP-SAT `OPTIMAL`) → **B4** `hitl_gate` (`paused`) | Tìm được khung `15:00–16:00` (`16/03/2027`, Phòng Sao Mai), dời lịch `#9`, hiển thị Dải đối chiếu 1 ngày (`check_conflicts() = 0 xung đột`) và nút `Chuyển sang Lịch & Xác nhận HITL`. |
| `TC04` | `"Đặt họp trao đổi chiến lược 2 tiếng sáng thứ Tư từ 9h đến 11h với Giám đốc và anh Đức Anh"` | **B1** `extract_node` (`done`/`fallback`) → **B2** `resolve_entities_node` (`done`: 2 nhân sự) → **B3** `solve_schedule_node` (`infeasible`) → **B4** `hitl_gate` (`skipped`) | Báo `INFEASIBLE` do đụng lịch cố định `#12`, sinh 2–3 khung giờ chiều thay thế cùng ngày `17/03/2027`, Dải đối chiếu ngày `17/03/2027` giữ nguyên 0 xung đột. |
| `TC11` | `"Dời cuộc họp #11 sang 9h sáng thứ Ba tuần sau"` | **B1** `extract_node` (`done`/`fallback`) → **B2** `resolve_entities_node` (`skipped`: dời theo `#ID`) → **B3** `prepare_reschedule_node` (`done`: CP-SAT `OPTIMAL`) → **B4** `hitl_gate` (`paused`) | Dời `#11` sang `09:00–10:00` ngày `23/03/2027` (Tuần 2), giữ phòng có máy chiếu, Dải đối chiếu ngày `23/03/2027` hiển thị khối `[DỜI] #11` với `0 xung đột`. |
| `TC02` | `"Đặt lịch gặp Nam sáng mai"` | **B1** `extract_node` (`done`/`fallback`) → **B2** `resolve_entities_node` (`done`: phát hiện trùng tên + thiếu thời lượng) → **B3** `ask_clarification_node` (`skipped`) → **B4** `hitl_gate` (`skipped`) | Dừng hỏi làm rõ giữa `Nguyễn Văn Nam` (Kỹ thuật) và `Trần Hoài Nam` (Kinh doanh) cùng thời lượng họp; Bước 3 & 4 hiển thị rõ nhãn `Bỏ qua`. |
| `TC18` | `"Xin chào, bạn có thể hỗ trợ những chức năng nào?"` | **B1** `extract_node` (`done`/`fallback`, `intent='chat'`) → **B2** `resolve_entities_node` (`skipped`) → **B3** `chat_fallback_node` (`skipped`) → **B4** `hitl_gate` (`skipped`) | Trả lời giới thiệu 5 nhóm chức năng; **không gọi SQLite/CP-SAT**, Bước 2–4 bắt buộc mang trạng thái `Bỏ qua` kèm lý do (tuyệt đối không tích xanh giả). |
| `TC_ERR` | `"503 UNAVAILABLE: {'error': {'code': 503, 'status': 'UNAVAILABLE', 'message': 'Model overloaded'}}"` *(mô phỏng lỗi API qua `classify_llm_error_friendly`)* | **B1** `extract_node` (`error`) → **B2** `resolve_entities_node` (`skipped`) → **B3** `solve_schedule_node` (`skipped`) → **B4** `hitl_gate` (`skipped`) | Trả về thông báo tiếng Việt thân thiện báo quá tải 503, không rò rỉ chuỗi JSON/gRPC thô, ngắt sạch Bước 2–4 và giữ nguyên CSDL. |

---

## Phần 3: 12 Bài Unit Test Tự Động Trong `tests/test_solver.py`

Chạy bằng lệnh: `.venv\Scripts\python.exe -m pytest -v`.

| # | Tên hàm test | Tầng kiểm thử | Ràng buộc / Hành vi được kiểm chứng |
| :-: | :--- | :--- | :--- |
| 1 | `test_scenario_1_normal_booking_thursday_afternoon` | Symbolic Solver + SQLite | Đặt họp 60p chiều Thứ Năm (`18/03/2027`) cho team Kỹ thuật (`#3`–`#7`) cần máy chiếu → chọn `14:30–15:30` tại Phòng Sao Mai, 0 dời lịch, sau lưu `check_conflicts() == []`. |
| 2 | `test_scenario_3_urgent_reschedule_tuesday_afternoon` | Symbolic Solver + SQLite | Họp khẩn (`priority = 4`) chiều Thứ Ba (`16/03/2027`) → chọn `15:00–16:00` tại Phòng Sao Mai, dời đúng 1 lịch ưu tiên thấp (`#9`), bảo toàn lịch cố định, `check_conflicts() == []`. |
| 3 | `test_scenario_4_infeasible_locked_meeting` | Symbolic Solver | Đặt đè khung `09:00–11:00` sáng Thứ Tư (`17/03/2027`) lên lịch cố định `#12` của Giám đốc → trả `INFEASIBLE`, `new_meeting is None`, có ít nhất 1 khung gợi ý thay thế. |
| 4 | `test_infeasible_exceeds_room_capacity` | Symbolic Solver | Yêu cầu 25 người tham gia vượt quá sức chứa phòng lớn nhất (`20` chỗ — Hội trường Lớn) → từ chối an toàn với `INFEASIBLE`. |
| 5 | `test_equal_priority_cannot_displace_existing_meeting` | Symbolic Solver | Cuộc họp mới ưu tiên Bình thường (`priority = 2`) trùng giờ với lịch cũ cũng `priority = 2` → không được phép đẩy lịch ngang cấp (`INFEASIBLE` + gợi ý). |
| 6 | `test_weekend_past_and_lunch_validation` | Symbolic Solver + Time Utils | Chặn ngày cuối tuần (`20/03/2027`), chặn ngày quá khứ (`14/03/2027`), và từ chối khung giờ nghỉ trưa (`12:00–13:00`) kèm gợi ý khung giờ hành chính hợp lệ. |
| 7 | `test_preserve_room_equipment_when_moving_existing_meeting` | Symbolic Solver | Khi lịch khẩn đẩy một cuộc họp cũ đang dùng phòng có máy chiếu (`has_projector = 1`), phòng mới được gán cho lịch bị dời vẫn bắt buộc có máy chiếu. |
| 8 | `test_entity_resolution_and_fuzzy_meeting_lookup` | SQLite Repository | Phân giải tên kèm ngoặc (`"Trần Hoài Nam (Kinh doanh)"`), chức danh (`"Trưởng phòng Kỹ thuật"`), tên + phòng ban (`"Nam phòng Kinh doanh"`, `"Nam team Dev"`), chặn cụm mơ hồ (`"một nhân sự bất kỳ"` → `vague`), tìm lịch mờ bỏ từ nhiễu (`"họp tổng kết"` → 2 lịch) và tìm theo `#ID` (`#11`). |
| 9 | `test_time_utils_rounding_and_validation` | Time Utils | `hhmm_to_slot` làm tròn lên cho `window_start` (`10:10` → `10:15`), làm tròn xuống cho `window_end` (`10:40` → `10:30`); `minutes_to_slots` ném `ValueError` khi thời lượng `<= 0`. |
| 10 | `test_v12_multiple_same_day_alternatives_distinct_and_diverse` | Symbolic Solver (v1.2) | `_find_same_day_alternatives()` sinh tối đa 3 khung giờ thay thế khác nhau hoàn toàn trong ngày, loại trừ đúng khung đã đề xuất và phân bổ đa dạng cả sáng lẫn chiều khi khả dụng. |
| 11 | `test_v12_executive_auto_priority_elevation` | Agent Node (`solve_schedule_node`) | `resolve_effective_priority()` tự động nâng `priority` từ `None` lên `3` (Cao) khi thành phần có nhân sự Ban Giám đốc (`seniority_level == 3`), đồng thời giữ nguyên nếu người dùng đã chỉ định rõ mức ưu tiên. |
| 12 | `test_v12_friendly_errors_greeting_and_helpers` | LLM Factory + Agent Nodes | Kiểm chứng `classify_llm_error_friendly()` lọc sạch lỗi 503/504/nội bộ không rò rỉ gRPC/JSON thô, kiểm chứng `chat_fallback_node()` giới thiệu đủ 5 chức năng, và kiểm chứng các helper chọn phương án số thứ tự & phát hiện ngày mơ hồ (`"hôm khác"`, `"tuần sau"`). |
