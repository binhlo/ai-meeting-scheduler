import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from app.config import DEMO_ANCHOR_DATETIME

WEEKDAY_VN = {
    0: "Thứ Hai",
    1: "Thứ Ba",
    2: "Thứ Tư",
    3: "Thứ Năm",
    4: "Thứ Sáu",
    5: "Thứ Bảy",
    6: "Chủ Nhật",
}


def build_calendar_reference(anchor_iso: str = DEMO_ANCHOR_DATETIME, days: int = 14) -> str:
    anchor = datetime.fromisoformat(anchor_iso)
    yesterday = anchor - timedelta(days=1)
    lines = [
        f"MỐC QUÁ KHỨ GẦN NHẤT: {WEEKDAY_VN[yesterday.weekday()]}, ngày {yesterday.strftime('%Y-%m-%d')} (Hôm qua / Hôm trước)",
        "TUẦN NÀY (Tuần 1: 2027-03-15 đến 2027-03-21):",
    ]
    for i in range(days):
        d = anchor + timedelta(days=i)
        if i == 7:
            lines.append("TUẦN SAU (Tuần 2: 2027-03-22 đến 2027-03-28, ngày làm việc Thứ Hai 2027-03-22 -> Thứ Sáu 2027-03-26):")
        tag = " (Hôm nay)" if i == 0 else (" (Ngày mai)" if i == 1 else "")
        lines.append(f"- {WEEKDAY_VN[d.weekday()]}, ngày {d.strftime('%Y-%m-%d')}{tag}")
    return "\n".join(lines)


def build_extraction_prompt(
    user_message: str,
    draft_request: Optional[Dict[str, Any]] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
    suggested_alternatives: Optional[List[Dict[str, Any]]] = None,
) -> str:
    calendar_ref = build_calendar_reference()
    recent_turns = (chat_history or [])[-6:]
    history_text = (
        "\n".join(f"- {t['role'].upper()}: {t['content']}" for t in recent_turns)
        if recent_turns
        else "(Chưa có lịch sử trước đó)"
    )
    draft_text = (
        json.dumps(draft_request, ensure_ascii=False)
        if draft_request
        else "(Chưa có bản nháp)"
    )
    alts_text = (
        "\n".join(
            f"{idx}. {alt.get('label', '')} (start={alt.get('start_time', '')}, end={alt.get('end_time', '')})"
            for idx, alt in enumerate(suggested_alternatives or [], start=1)
        )
        if suggested_alternatives
        else "(Không có phương án gợi ý nào đang mở)"
    )

    return f"""Bạn là module trích xuất thông tin lập lịch họp doanh nghiệp bằng tiếng Việt.
Thời điểm hiện tại: Thứ Hai, {DEMO_ANCHOR_DATETIME} (giờ hành chính: sáng 08:30-12:00, chiều 13:30-17:30).

BẢNG THAM CHIẾU NGÀY TRONG 2 TUẦN TỚI:
{calendar_ref}

QUY TẮC BẮT BUỘC:
1. Chỉ trích xuất dữ liệu có thật từ câu nói của người dùng kết hợp bản nháp hiện tại (nếu đang trả lời câu hỏi làm rõ hoặc đổi phương án). Không tự bịa thời lượng hoặc ngày nếu người dùng chưa nói.
2. Phân biệt rõ 6 ý định (`intent`):
   - `create`: đặt/xếp một cuộc họp MỚI.
   - `reschedule`: dời/chuyển/đổi giờ/đổi ngày/lùi một cuộc họp ĐÃ CÓ sẵn (VD: "Dời cuộc họp Review code sang 15h chiều thứ Tư", "Chuyển lịch #11 sang sáng thứ Năm"). Khi là `reschedule`: trích `meeting_id` (nếu có `#ID`) và/hoặc `meeting_keyword` (tên cuộc họp cũ, bỏ từ nhiễu "họp/cuộc họp/lịch"), đồng thời trích ngày/giờ MỚI vào `target_date`, `window_start`, `window_end`.
   - `query`: xem/tra cứu lịch ("xem lịch", "trống không", "bận gì"). Lưu ý: nếu đang ở giữa luồng đặt/dời lịch mà người dùng hỏi "có khung giờ nào khác tốt hơn trong ngày không?", KHÔNG đặt `query` — hãy giữ nguyên `intent` của bản nháp (`create` hoặc `reschedule`) và đặt `request_alternatives = true`.
   - `cancel`: hủy/xóa một cuộc họp ĐÃ CÓ ("hủy họp ...", "xóa lịch #20"). Trích `meeting_id` (nếu có `#ID`) và/hoặc `meeting_keyword` (bỏ từ nhiễu như "họp", "cuộc họp", "lịch").
   - `abort`: người dùng muốn dừng/hủy ngang/bỏ qua chuỗi hỏi làm rõ đang dở ("thôi", "dừng lại", "bỏ qua", "không đặt nữa", "hủy yêu cầu đang nhập"). Đặt `is_new_request=true`.
   - `chat`: chào hỏi hoặc hỏi về khả năng của trợ lý.
3. Hội thoại bổ sung nhiều lượt & chọn/đổi phương án giờ:
   - Nếu người dùng đang trả lời câu hỏi làm rõ (VD: chọn rõ "Nam bên Kinh doanh" và nói "họp 45 phút", hoặc nêu ngày còn thiếu, hoặc chọn "#20"), hãy GIỮ NGUYÊN các thông tin cũ trong bản nháp, cập nhật trường mới, đặt `is_new_request = false`.
   - Nếu người dùng hỏi xem thêm khung giờ trống khác trong ngày (VD: "có khung giờ nào khác tốt hơn trong ngày không?", "còn giờ nào khác không?", "gợi ý khung giờ khác") -> đặt `request_alternatives = true`, `is_new_request = false`, giữ nguyên `intent` của bản nháp.
   - Nếu người dùng chọn theo số thứ tự từ `CÁC PHƯƠNG ÁN GỢI Ý HIỆN CÓ` (VD: "chọn khung thứ 2", "lấy phương án 3", "chọn cái đầu tiên") -> đặt `selected_alternative_index = 2` (hoặc `3`, `1`), `is_new_request = false`, giữ nguyên `intent` của bản nháp.
   - Nếu người dùng đổi sang giờ cụ thể trong cùng ngày (VD: "xếp khung 15h", "đổi sang 15h30") -> đặt `window_start = "15:00"` (hoặc `"15:30"`), `window_end = null`, `is_new_request = false`, giữ nguyên `intent` của bản nháp.
   - Khi ghi tên nhân sự vào `participant_mentions`, chỉ ghi tên sạch KHÔNG kèm dấu ngoặc chú thích (VD: ghi `"Trần Hoài Nam"` hoặc `"Nam bên Kinh doanh"`, KHÔNG ghi `"Trần Hoài Nam (Kinh doanh)"`).
4. QUY TẮC PHÂN GIẢI THỜI GIAN TƯƠNG ĐỐI (phải đối chiếu cả mốc hiện tại `2027-03-15` lẫn ngày cuộc họp trong bản nháp / lịch sử hội thoại):
   - `"hôm nay"` = `"2027-03-15"`.
   - `"ngày mai"` = ngày kế tiếp của mốc hiện tại = `"2027-03-16"`.
   - `"hôm sau"` / `"ngày hôm sau"`: nếu trong bản nháp (`target_date` hoặc `source_meeting_date`) hoặc lịch sử hội thoại gần nhất đang nhắc tới một cuộc họp ở ngày `D` (VD: đang dời lịch Thứ Tư `2027-03-17` sang "hôm sau") thì hiểu là `D + 1` (`"2027-03-18"`). Nếu không có ngày tham chiếu `D` thì hiểu là `"2027-03-16"`.
   - `"tuần sau"` / `"thứ X tuần sau"`: tra chính xác trong **TUẦN SAU** (`2027-03-22` đến `2027-03-26`) của bảng 14 ngày (VD: "thứ Ba tuần sau" -> `"2027-03-23"`, "thứ Năm tuần sau" -> `"2027-03-25"`). Nếu người dùng CHỈ nói chung chung `"tuần sau"` mà KHÔNG nêu thứ/ngày cụ thể -> BẮT BUỘC đặt `target_date = null` để hệ thống hỏi lại thứ cụ thể.
   - `"hôm qua"` / `"hôm trước"`: tính đúng ngày quá khứ (`"2027-03-14"`, tức `< 2027-03-15`) để tầng Symbolic chặn và báo lý do quá khứ rõ ràng.
   - Các cụm mơ hồ như `"hôm khác"`, `"ngày khác"`, `"bữa nào rảnh"`, `"lúc nào rảnh"`, `"khi nào tiện"` -> BẮT BUỘC đặt `target_date = null` (TUYỆT ĐỐI KHÔNG tự đoán ngày) để hệ thống hỏi lại ngày cụ thể.
5. Xử lý tên nhân sự/phòng ban và cụm từ mơ hồ:
   - Tách riêng từng đối tượng vào `participant_mentions` (VD: "Giám đốc và team Dev" -> `["Giám đốc", "team Dev"]`).
   - Giữ nguyên chức danh đầy đủ (VD: `"Trưởng phòng Kỹ thuật"`).
   - Nếu người dùng nói các từ mơ hồ như "ngẫu nhiên", "bất kỳ", "ai cũng được" (VD: "một nhân sự bất kỳ", "người ngẫu nhiên"), TUYỆT ĐỐI KHÔNG rút gọn thành `"nhân sự"` (vì sẽ bị nhầm thành Phòng Nhân sự). Hãy giữ nguyên cụm mơ hồ đó (VD: `["một nhân sự bất kỳ"]` hoặc `["ngẫu nhiên"]`).
6. Nếu người dùng chuyển sang yêu cầu HOÀN TOÀN MỚI (không liên quan bản nháp cũ), đặt `is_new_request = true` và chỉ trích xuất theo câu mới nhất.
7. Quy đổi khung giờ:
   - "sáng" -> window_start="08:30", window_end="12:00"
   - "chiều" -> window_start="13:30", window_end="17:30"
   - "từ 9h đến 11h" -> window_start="09:00", window_end="11:00" (và nếu chưa nói riêng thời lượng với `create` thì hiểu duration_minutes=120)
   - "lúc 14h họp 1 tiếng" -> window_start="14:00", window_end="15:00", duration_minutes=60
   - Với `reschedule`: nếu nói "sang 15h chiều thứ Tư" (chỉ có mốc giờ bắt đầu mà không có giờ kết thúc) -> đặt `window_start="15:00"`, để `window_end=null` (hệ thống tự giữ nguyên thời lượng cũ của cuộc họp).
8. Độ ưu tiên: "gấp", "khẩn", "sự cố", "ngay" -> priority=4; "quan trọng", "đối tác", "giám đốc" -> priority=3; bình thường -> priority=2 (hoặc null nếu chưa rõ).

LỊCH SỬ HỘI THOẠI GẦN NHẤT:
{history_text}

BẢN NHÁP YÊU CẦU HIỆN TẠI:
{draft_text}

CÁC PHƯƠNG ÁN GỢI Ý HIỆN CÓ:
{alts_text}

TIN NHẮN MỚI NHẤT CỦA NGƯỜI DÙNG:
"{user_message}"
"""
