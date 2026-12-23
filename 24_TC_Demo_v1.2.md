# BỘ 24 KỊCH BẢN KIỂM THỬ TOÀN DIỆN — AI MEETING SCHEDULER (DEMO v1.2)

- **Đề tài ĐATN:** Thiết kế lập trình AI Agent trong lập và điều phối lịch họp doanh nghiệp
- **Sinh viên thực hiện:** Lò Thanh Bình — CNTT 17-02
- **Mốc thời gian giả lập:** Thứ Hai, `15/03/2027` lúc `09:00` (Phạm vi hiển thị 2 tuần: `15/03/2027 – 26/03/2027`)
- **Dữ liệu nền chuẩn (`seed_data.py`):** 15 nhân sự (4 phòng ban), 4 phòng họp, 21 cuộc họp nền (6 lịch cố định `is_locked = 1`: `#1, #4, #8, #10, #12, #15`)

> **Hướng dẫn trước khi kiểm thử:** Bấm nút **Khôi phục mẫu (21 lịch)** ở chân thanh công cụ bên trái trước khi bắt đầu và sau mỗi nhóm ca có bấm **Đồng ý cập nhật** để đảm bảo dữ liệu luôn sạch về đúng trạng thái nền.

---

## Nhóm 1: 4 Kịch bản cốt lõi (Trọng tâm trình diễn & bảo vệ)

| Mã | Mục đích kiểm thử | Câu lệnh / Thao tác | Kết quả kỳ vọng (Demo v1.2) | Cách chạy | Kết quả thực tế (PASS/FAIL & Ghi chú) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TC01** | Đặt lịch mới đa ràng buộc (nhóm + sức chứa + máy chiếu + Visual HITL) | `Xếp họp review kỹ thuật 1 tiếng chiều thứ Năm với team Dev, cần phòng có máy chiếu` | Mở rộng đủ 5 người team Dev (`#3–#7`), xếp `14:30–15:30` Thứ Năm (`18/03`) tại **Phòng Sao Mai** (8 chỗ, có máy chiếu), 0 lịch bị dời. Hiện khối `[DỰ KIẾN MỚI]` trước khi bấm Đồng ý. | Có nút sẵn ở Màn hình 1 | |
| **TC02** | Trùng tên nhân sự & thiếu thông tin (hội thoại 2 lượt) | **Lượt 1:** `Đặt lịch gặp Nam sáng mai`<br>**Lượt 2:** `Nam bên Kinh doanh, họp 45 phút` | **Lượt 1:** Báo trùng 2 người tên Nam (`#4` Kỹ thuật, `#9` Kinh doanh) và thiếu thời lượng, chưa gọi CP-SAT.<br>**Lượt 2:** Chọn đúng `#9 Trần Hoài Nam`, xếp `08:30–09:15` Thứ Ba (`16/03`) và chờ HITL. | Có nút sẵn ở Màn hình 1 & Sandbox | |
| **TC03** | Họp khẩn tự điều phối dời lịch ưu tiên thấp (`priority = 4`) | `Xếp gấp cuộc họp xử lý sự cố 1 tiếng chiều thứ Ba với Giám đốc và team Dev` | Xếp họp khẩn `15:00–16:00` Thứ Ba (`16/03`) tại Phòng Sao Mai; tự động dời đúng `#9` (`priority = 1`) sang `16:00–17:15` (giữ nguyên máy chiếu); không đụng lịch khóa `#8`, `#10`. Hiện đủ 3 khối xem trước Visual HITL. | Có nút sẵn ở Màn hình 1 & Sandbox | |
| **TC04** | Chặn ghi đè lịch cố định, đa gợi ý & đổi khung giờ | **Lượt 1:** `Đặt họp trao đổi chiến lược 2 tiếng sáng thứ Tư từ 9h đến 11h với Giám đốc và anh Đức Anh`<br>**Lượt 2:** `Chọn khung thứ 2` *(hoặc hỏi: `Có khung giờ nào khác tốt hơn trong ngày không?`)* | **Lượt 1:** Báo `INFEASIBLE` do đụng lịch cố định `#12` (`is_locked = 1`), gợi ý 2–3 khung giờ chiều trống cùng ngày.<br>**Lượt 2:** Đổi sang đúng khung đã chọn, giữ nguyên 2 người tham gia, thời lượng 2 tiếng và ngày `17/03`. | Có nút sẵn ở Màn hình 1 & Sandbox | |

---

## Nhóm 2: 6 Kịch bản nghiệp vụ & bắt lỗi biên

| Mã | Mục đích kiểm thử | Câu lệnh / Thao tác | Kết quả kỳ vọng (Demo v1.2) | Cách chạy | Kết quả thực tế (PASS/FAIL & Ghi chú) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TC05** | Dời lịch trực tiếp theo mã `#ID` (bảo toàn thiết bị, không tạo trùng) | `Dời lịch #11 sang 15h chiều thứ Tư` | Giữ nguyên 60 phút và yêu cầu máy chiếu của `#11`, đề xuất `15:00–16:00` Thứ Tư (`17/03`) tại Phòng Bạch Dương. Hiện `[CŨ - SẮP DỜI]` và `[DỰ KIẾN DỜI TỚI]`. Sau khi Đồng ý, tổng số lịch vẫn là 21 (`UPDATE` trực tiếp). | Tự gõ tay vào ô chat | |
| **TC06** | Bảo vệ tuyệt đối lịch cố định khi dời/hủy | `Hủy lịch #12`<br>*(Thử thêm: `Dời lịch #1 sang 10h`)* | Từ chối ngay vì là lịch cố định (`is_locked = 1`), không mở thẻ xác nhận HITL và không tạo khối xem trước trên lịch. | Tự gõ tay vào ô chat | |
| **TC07** | Tra cứu lịch chỉ đọc kèm mã `#ID` | `Xem lịch họp ngày thứ Sáu` | Liệt kê đủ 3 lịch `[#19]`, `[#20]`, `[#21]` ngày `19/03/2027` kèm giờ và phòng; không gọi CP-SAT và không mở HITL. | Có nút sẵn ở Màn hình 1 | |
| **TC08** | Hủy lịch theo từ khóa mờ (2 lượt + Visual HITL) | **Lượt 1:** `Hủy họp tổng kết`<br>**Lượt 2:** `#20` | **Lượt 1:** Liệt kê cả `[#20]` và `[#21]` để chọn mã `#ID`.<br>**Lượt 2:** Đánh dấu `#20` thành `[SẮP HỦY]` (đỏ gạch ngang) trên bảng Thứ Sáu và chờ xác nhận. Bấm Đồng ý là xóa khỏi lịch. | Có nút sẵn ở Màn hình 1 | |
| **TC09** | Chặn cụm từ mơ hồ & dừng ngang `fast_abort` | **Lượt 1:** `Đặt họp 1 tiếng sáng thứ Sáu với một nhân sự bất kỳ`<br>**Lượt 2:** `thôi` | **Lượt 1:** Chặn cụm mơ hồ, không ánh xạ nhầm sang Phòng Nhân sự.<br>**Lượt 2:** Kích hoạt `fast_abort` dừng tức thì (0 gọi LLM), xóa sạch bản nháp. | Tự gõ tay vào ô chat | |
| **TC10** | Chặn ngày cuối tuần & giờ nghỉ trưa kèm đa gợi ý | **10a:** `Đặt họp 1 tiếng sáng thứ Bảy với anh Đức Anh`<br>**10b:** `Đặt họp 1 tiếng từ 12h đến 13h thứ Năm với Giám đốc` | **10a:** Chặn thẳng vì là ngày nghỉ cuối tuần.<br>**10b:** Chặn vì trùng giờ nghỉ trưa (`12:00–13:30`) và tự động gợi ý tối đa 3 khung giờ trống hợp lệ cùng ngày Thứ Năm. | Tự gõ tay vào ô chat | |

---

## Nhóm 3: 7 Kịch bản nâng cấp mới của Demo v1.2

| Mã | Mục đích kiểm thử | Câu lệnh / Thao tác | Kết quả kỳ vọng (Demo v1.2) | Cách chạy | Kết quả thực tế (PASS/FAIL & Ghi chú) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TC11** | Quy đổi `"thứ X tuần sau"` & lịch 2 tuần | `Dời cuộc họp #11 sang 9h sáng thứ Ba tuần sau` | Quy đổi đúng sang `23/03/2027` (Tuần 2). Bảng lịch tự chuyển sang Tuần 2 (`22/03–26/03`) hiển thị khối `[DỰ KIẾN DỜI TỚI]`, bảo toàn 60 phút và máy chiếu. | Có nút sẵn ở Màn hình 1 & Sandbox | |
| **TC12** | Quy đổi `"ngày hôm sau"` bám theo ngày cuộc họp đang bàn | `Dời lịch #11 sang 10h ngày hôm sau` | Vì `#11` đang ở Thứ Tư (`17/03`), hiểu đúng `"ngày hôm sau"` là **Thứ Năm (`18/03/2027`)** (không nhầm thành `16/03`). | Tự gõ tay vào ô chat | |
| **TC13** | Chặn ngày quá khứ (`"hôm qua"` / `"hôm trước"`) | `Đặt họp 30 phút hôm qua với anh Đức Anh` | Quy đổi về ngày `< 15/03/2027` để tầng Symbolic chặn dứt khoát và giải thích rõ lý do ngày trong quá khứ. | Tự gõ tay vào ô chat | |
| **TC14** | Chặn ngày mơ hồ & kế thừa ràng buộc nhiều lượt | **Lượt 1:** `Đặt họp 1 tiếng tuần sau với team Dev, cần máy chiếu`<br>**Lượt 2:** `Thứ Ba tuần sau` | **Lượt 1:** Không đoán bừa ngày; hỏi lại thứ/ngày cụ thể.<br>**Lượt 2:** Kế thừa đủ team Dev (5 người), 60 phút và máy chiếu để xếp đúng vào `23/03/2027`. | Tự gõ tay vào ô chat | |
| **TC15** | Hỏi thêm khung giờ khác khi đặt lịch bình thường | **Lượt 1:** `Đặt họp 1 tiếng thứ Năm với anh Đức Anh`<br>**Lượt 2:** `Có khung giờ nào khác tốt hơn trong ngày không?`<br>**Lượt 3:** `Chọn khung thứ 2` | **Lượt 1:** Đề xuất khung trống đầu tiên.<br>**Lượt 2:** Liệt kê thêm các khung giờ trống khác cùng ngày Thứ Năm.<br>**Lượt 3:** Chuyển đúng sang khung thứ 2 và cập nhật khối xem trước trên lịch. | Tự gõ tay vào ô chat | |
| **TC16** | Tự động nâng ưu tiên cho Ban Giám đốc (`priority = 3`) | `Đặt họp 1 tiếng chiều thứ Năm với Giám đốc và anh Đức Anh` | Không nhắc chữ *"khẩn"* hay *"quan trọng"*, nhưng do có Giám đốc (`seniority_level = 3`), hệ thống tự nâng ưu tiên lên **`3 (Cao)`** (kiểm tra trên thẻ HITL & Log kỹ thuật). | Tự gõ tay vào ô chat | |
| **TC17** | Chuyển ý đột ngột khi đang treo thẻ HITL | **Lượt 1:** `Hủy lịch #20` *(chưa bấm nút)*<br>**Lượt 2:** `Xem lịch họp ngày thứ Năm` | Tự động hủy thao tác treo `#20` (khối `[SẮP HỦY]` biến mất, `#20` giữ nguyên trong DB) và trả về danh sách lịch Thứ Năm. | Tự gõ tay vào ô chat | |

---

## Nhóm 4: 3 Kịch bản hồi quy lỗi cũ (từ Demo v1)

| Mã | Mục đích kiểm thử | Câu lệnh / Thao tác | Kết quả kỳ vọng (Demo v1.2) | Cách chạy | Kết quả thực tế (PASS/FAIL & Ghi chú) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TC18** | Chào hỏi & kiểm chứng nhánh `Bỏ qua` (`REG01`) | `Xin chào, bạn có thể hỗ trợ những chức năng nào?` | Liệt kê đủ 5 nhóm chức năng kèm ví dụ tiếng Việt. Khi chạy trong Sandbox, Bước 2–4 bắt buộc mang trạng thái **`Bỏ qua`** (không tích xanh giả). | Có nút sẵn ở Sandbox | |
| **TC19** | Tra cứu nhân sự không tồn tại (`REG02`) | `Xem lịch anh Hùng tuần này` | Báo chưa tìm thấy *"anh Hùng"* trong danh bạ 15 nhân sự; tuyệt đối không xả toàn bộ 21 lịch của công ty. | Tự gõ tay vào ô chat | |
| **TC20** | Đặt lịch theo chức danh (`REG03`) | `Đặt họp 30 phút sáng thứ Năm với Trưởng phòng Kỹ thuật` | Chỉ mời đúng 1 người (`#3 Phạm Đức Anh`), không mở rộng nhầm thành cả 5 người phòng Kỹ thuật. | Tự gõ tay vào ô chat | |

---

## Nhóm 5: 4 Kịch bản Giao diện (UI/UX), Điều khiển phiên & Ổn định hệ thống

| Mã | Mục đích kiểm thử | Thao tác thực hiện | Kết quả kỳ vọng (Demo v1.2) | Cách chạy | Kết quả thực tế (PASS/FAIL & Ghi chú) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TC21** | Visual HITL tách màu rõ ràng & Hủy sạch xem trước | Chạy `TC03` hoặc `TC08`, đối chiếu màu lịch cố định (nền tối chữ trắng) với khối xem trước, sau đó bấm **Hủy bỏ**. | Khối `[CỐ ĐỊNH]` tách biệt hoàn toàn với `[DỰ KIẾN DỜI TỚI]` (tím nét đứt) và `[CŨ - SẮP DỜI]` (trắng mờ). Bấm Hủy bỏ là xóa sạch xem trước và dữ liệu giữ nguyên. | Thao tác trên UI | |
| **TC22** | Trạng thái xử lý, Nút dừng phiên & Thu gọn Sidebar | Gửi câu bất kỳ, quan sát tiến độ xử lý, thử bấm **Dừng / Đặt lại phiên xử lý**, thử thu gọn và mở lại thanh điều hướng bên trái. | Nút dừng hoạt động gọn gàng; đóng/mở thanh điều hướng bên trái bình thường (không bị mất nút mở lại). | Thao tác trên UI | |
| **TC23** | Số liệu thật trên 4 KPI & Tab `Log kỹ thuật` | Kiểm tra 4 thẻ KPI sau khi thêm/hủy lịch; mở tab `Log kỹ thuật` và Màn hình `Kiến trúc Agent`. | 4 KPI đọc 100% số liệu thật từ SQLite & `debug_info`; tab `Log kỹ thuật` ghi đủ `model_used`, `extract_time_ms`, `solve_time_ms`, JSON trích xuất và `execution_trace`. | Thao tác trên UI | |
| **TC24** | Bộ 12 Unit Tests tự động & Lọc lỗi API `503/504` | Chạy `.venv\Scripts\python.exe -m pytest -v` trong Terminal và bấm chạy **`TC_ERR`** trong Sandbox. | Terminal báo **`12 passed, 0 failed`**. Nút `TC_ERR` trả thông báo tiếng Việt thân thiện, không rò rỉ raw JSON/gRPC, ngắt sạch Bước 2–4. | Terminal + nút `TC_ERR` ở Sandbox | |

---
