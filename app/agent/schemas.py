from typing import Any, Dict, List, Literal, Optional, TypedDict
from pydantic import BaseModel, Field


class SchedulingRequest(BaseModel):
    is_new_request: bool = Field(
        default=False,
        description="True nếu người dùng bắt đầu một yêu cầu hoàn toàn mới, không liên quan đến bản nháp cũ.",
    )
    intent: Literal["create", "reschedule", "query", "cancel", "abort", "chat"] = Field(
        default="create",
        description=(
            "Ý định chính: "
            "create (đặt/xếp lịch họp mới), "
            "reschedule (dời/đổi giờ/đổi ngày một cuộc họp đã có), "
            "query (xem/tra cứu lịch), "
            "cancel (hủy một cuộc họp đã có), "
            "abort (dừng/hủy ngang quá trình hỏi làm rõ đang dở), "
            "chat (trò chuyện/hỏi chung)."
        ),
    )
    title: Optional[str] = Field(
        default=None,
        description="Tiêu đề ngắn gọn cho cuộc họp mới (VD: 'Review kỹ thuật', 'Xử lý sự cố').",
    )
    meeting_id: Optional[int] = Field(
        default=None,
        description="Mã định danh số nguyên của cuộc họp đã có (VD: 11 nếu người dùng nói '#11' hoặc 'cuộc họp số 11'). Dùng cho reschedule hoặc cancel.",
    )
    meeting_keyword: Optional[str] = Field(
        default=None,
        description="Tên hoặc từ khóa cốt lõi của cuộc họp cần hủy hoặc dời lịch (bỏ các từ nhiễu như 'họp', 'cuộc họp', 'lịch').",
    )
    target_date: Optional[str] = Field(
        default=None,
        description="Ngày diễn ra cuộc họp (hoặc ngày mới muốn dời tới) theo định dạng YYYY-MM-DD.",
    )
    window_start: Optional[str] = Field(
        default=None,
        description="Giờ bắt đầu sớm nhất dạng HH:MM (sáng='08:30', chiều='13:30', hoặc giờ cụ thể người dùng nói).",
    )
    window_end: Optional[str] = Field(
        default=None,
        description="Giờ kết thúc muộn nhất dạng HH:MM (sáng='12:00', chiều='17:30', hoặc giờ kết thúc cụ thể).",
    )
    duration_minutes: Optional[int] = Field(
        default=None,
        description="Thời lượng cuộc họp tính bằng phút (VD: 30 phút = 30, 1 tiếng = 60, 1 tiếng rưỡi = 90).",
    )
    participant_mentions: List[str] = Field(
        default_factory=list,
        description="Danh sách tên người, chức danh hoặc phòng ban tham gia (VD: ['Giám đốc', 'team Dev', 'Nam']). Không kèm dấu ngoặc chú thích.",
    )
    priority: Optional[int] = Field(
        default=None,
        description="Độ ưu tiên: 1 (Thấp), 2 (Bình thường), 3 (Cao/quan trọng), 4 (Khẩn cấp/gấp).",
    )
    require_projector: Optional[bool] = Field(
        default=None,
        description="True nếu người dùng yêu cầu phòng có máy chiếu.",
    )
    require_video_conf: Optional[bool] = Field(
        default=None,
        description="True nếu người dùng yêu cầu thiết bị họp trực tuyến/video.",
    )


class MeetingAgentState(TypedDict, total=False):
    user_message: str
    chat_history: List[Dict[str, str]]
    draft_request: Optional[Dict[str, Any]]
    resolved_employees: List[Dict[str, Any]]
    ambiguous_mentions: List[Dict[str, Any]]
    not_found_mentions: List[str]
    vague_mentions: List[str]
    missing_fields: List[str]
    solver_result: Optional[Dict[str, Any]]
    pending_action: Optional[Dict[str, Any]]
    action_cancelled: bool
    assistant_response: str
    last_error: Optional[str]
    debug_info: Dict[str, Any]
