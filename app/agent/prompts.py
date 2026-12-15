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
    lines = []
    for i in range(days):
        d = anchor + timedelta(days=i)
        tag = " (Hôm nay)" if i == 0 else (" (Ngày mai)" if i == 1 else "")
        lines.append(f"- {WEEKDAY_VN[d.weekday()]}, ngày {d.strftime('%Y-%m-%d')}{tag}")
    return "\n".join(lines)


def build_extraction_prompt(
    user_message: str,
    draft_request: Optional[Dict[str, Any]] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
) -> str:
    calendar_ref = build_calendar_reference()
    recent_turns = (chat_history or [])[-4:]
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

    return f"""Bạn là module trích xuất thông tin lập lịch họp doanh nghiệp bằng tiếng Việt.
Thời điểm hiện tại: Thứ Hai, {DEMO_ANCHOR_DATETIME} (giờ hành chính: sáng 08:30-12:00, chiều 13:30-17:30).

BẢNG THAM CHIẾU NGÀY TRONG 2 TUẦN TỚI:
{calendar_ref}

QUY TẮC BẮT BUỘC:
1. Chỉ trích xuất dữ liệu có thật từ câu nói của người dùng kết hợp bản nháp hiện tại (nếu đang trả lời câu hỏi làm rõ). Không tự bịa thời lượng hoặc ngày nếu người dùng chưa nói.
2. Phân biệt rõ 6 ý định (`intent`):
   - `create`: đặt/xếp một cuộc họp MỚI.
   - `reschedule`: dời/chuyển/đổi giờ/đổi ngày/lùi một cuộc họp ĐÃ CÓ sẵn (VD: "Dời cuộc họp Review code sang 15h chiều thứ Tư", "Chuyển lịch #11 sang sáng thứ Năm"). Khi là `reschedule`: trích `meeting_id` (nếu có `#ID`) và/hoặc `meeting_keyword` (tên cuộc họp cũ, bỏ từ nhiễu "họp/cuộc họp/lịch"), đồng thời trích ngày/giờ MỚI vào `target_date`, `window_start`, `window_end`.
   - `query`: xem/tra cứu lịch ("xem lịch", "trống không", "bận gì").
   - `cancel`: hủy/xóa một cuộc họp ĐÃ CÓ ("hủy họp ...", "xóa lịch #20"). Trích `meeting_id` (nếu có `#ID`) và/hoặc `meeting_keyword` (bỏ từ nhiễu như "họp", "cuộc họp", "lịch").
   - `abort`: người dùng muốn dừng/hủy ngang/bỏ qua chuỗi hỏi làm rõ đang dở ("thôi", "dừng lại", "bỏ qua", "không đặt nữa", "hủy yêu cầu đang nhập"). Đặt `is_new_request=true`.
   - `chat`: chào hỏi hoặc hỏi về khả năng của trợ lý.
3. Hội thoại bổ sung nhiều lượt:
   - Nếu người dùng đang trả lời câu hỏi làm rõ (VD: chọn rõ "Nam bên Kinh doanh" và nói "họp 45 phút", hoặc đồng ý khung giờ gợi ý, hoặc chọn "#20"), hãy GIỮ NGUYÊN các thông tin cũ trong bản nháp, cập nhật trường mới, đặt `is_new_request = false`.
   - Khi ghi tên nhân sự vào `participant_mentions`, chỉ ghi tên sạch KHÔNG kèm dấu ngoặc chú thích (VD: ghi `"Trần Hoài Nam"` hoặc `"Nam bên Kinh doanh"`, KHÔNG ghi `"Trần Hoài Nam (Kinh doanh)"`).
4. Xử lý tên nhân sự/phòng ban và cụm từ mơ hồ:
   - Tách riêng từng đối tượng vào `participant_mentions` (VD: "Giám đốc và team Dev" -> `["Giám đốc", "team Dev"]`).
   - Giữ nguyên chức danh đầy đủ (VD: `"Trưởng phòng Kỹ thuật"`).
   - Nếu người dùng nói các từ mơ hồ như "ngẫu nhiên", "bất kỳ", "ai cũng được" (VD: "một nhân sự bất kỳ", "người ngẫu nhiên"), TUYỆT ĐỐI KHÔNG rút gọn thành `"nhân sự"` (vì sẽ bị nhầm thành Phòng Nhân sự). Hãy giữ nguyên cụm mơ hồ đó (VD: `["một nhân sự bất kỳ"]` hoặc `["ngẫu nhiên"]`).
5. Nếu người dùng chuyển sang yêu cầu HOÀN TOÀN MỚI, đặt `is_new_request = true` và chỉ trích xuất theo câu mới nhất.
6. Quy đổi khung giờ:
   - "sáng" -> window_start="08:30", window_end="12:00"
   - "chiều" -> window_start="13:30", window_end="17:30"
   - "từ 9h đến 11h" -> window_start="09:00", window_end="11:00" (và nếu chưa nói riêng thời lượng với `create` thì hiểu duration_minutes=120)
   - "lúc 14h họp 1 tiếng" -> window_start="14:00", window_end="15:00", duration_minutes=60
   - Với `reschedule`: nếu nói "sang 15h chiều thứ Tư" (chỉ có mốc giờ bắt đầu mà không có giờ kết thúc) -> đặt `window_start="15:00"`, để `window_end=null` (hệ thống tự giữ nguyên thời lượng cũ của cuộc họp).
7. Độ ưu tiên: "gấp", "khẩn", "sự cố", "ngay" -> priority=4; "quan trọng", "đối tác", "giám đốc" -> priority=3; bình thường -> priority=2 (hoặc null nếu chưa rõ).

LỊCH SỬ HỘI THOẠI GẦN NHẤT:
{history_text}

BẢN NHÁP YÊU CẦU HIỆN TẠI:
{draft_text}

TIN NHẮN MỚI NHẤT CỦA NGƯỜI DÙNG:
"{user_message}"
"""
