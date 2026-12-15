import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List

import streamlit as st
from streamlit_calendar import calendar

# Đảm bảo Python luôn nhận diện được gói `app` khi chạy từ thư mục `ui/`
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.agent.graph import confirm_agent_action, run_agent_turn
from app.config import DEMO_WEEK_END, DEMO_WEEK_START
from app.database.repository import SchedulerRepository

st.set_page_config(
    page_title="AI Agent Điều Phối Lịch Họp Doanh Nghiệp",
    page_icon="📅",
    layout="wide",
)

PRIORITY_LABELS = {
    1: "Thấp",
    2: "Bình thường",
    3: "Cao",
    4: "Khẩn cấp",
}

DEMO_PROMPTS = [
    (
        "Kịch bản 1: Đặt lịch đa ràng buộc",
        "Xếp họp review kỹ thuật 1 tiếng chiều thứ Năm với team Dev, cần phòng có máy chiếu",
    ),
    (
        "Kịch bản 2: Trùng tên & thiếu thông tin",
        "Đặt lịch gặp Nam sáng mai",
    ),
    (
        "Kịch bản 3: Họp khẩn & dời lịch xung đột",
        "Xếp gấp cuộc họp xử lý sự cố 1 tiếng chiều thứ Ba với Giám đốc và team Dev",
    ),
    (
        "Kịch bản 4: Chặn ghi đè lịch cố định",
        "Đặt họp trao đổi chiến lược 2 tiếng sáng thứ Tư từ 9h đến 11h với Giám đốc và anh Đức Anh",
    ),
]


def get_event_color(meeting: Dict[str, Any]) -> str:
    if meeting.get("is_locked"):
        return "#64748B"  # Xám: Lịch cố định không được dời
    prio = int(meeting.get("priority", 2))
    return {
        4: "#DC2626",  # Đỏ: Khẩn cấp
        3: "#EA580C",  # Cam: Cao
        2: "#2563EB",  # Xanh dương: Bình thường
        1: "#16A34A",  # Xanh lá: Thấp
    }.get(prio, "#2563EB")


def init_session_state() -> None:
    if "thread_id" not in st.session_state:
        st.session_state.thread_id = f"ui_{uuid.uuid4().hex[:8]}"
    if "messages" not in st.session_state:
        st.session_state.messages = [
            {
                "role": "assistant",
                "content": (
                    "Xin chào! Tôi là **AI Agent điều phối lịch họp doanh nghiệp**.\n\n"
                    "Mốc thời gian tuần demo hiện tại là **Thứ Hai 15/03/2027 – Thứ Sáu 19/03/2027**. "
                    "Bạn có thể gõ yêu cầu tiếng Việt bên dưới hoặc chọn nhanh 1 kịch bản ở thanh bên trái."
                ),
            }
        ]
    if "waiting_confirmation" not in st.session_state:
        st.session_state.waiting_confirmation = False
    if "pending_action" not in st.session_state:
        st.session_state.pending_action = None
    if "last_debug" not in st.session_state:
        st.session_state.last_debug = {}
    if "calendar_version" not in st.session_state:
        st.session_state.calendar_version = 0


def handle_user_input(prompt_text: str) -> None:
    st.session_state.messages.append({"role": "user", "content": prompt_text})
    with st.spinner("AI Agent đang phân tích và tối ưu lịch..."):
        out = run_agent_turn(st.session_state.thread_id, prompt_text)
    st.session_state.messages.append({"role": "assistant", "content": out["response"]})
    st.session_state.waiting_confirmation = out["waiting_confirmation"]
    st.session_state.pending_action = out["pending_action"]
    st.session_state.last_debug = out.get("debug_info") or {}
    if not out["waiting_confirmation"]:
        st.session_state.calendar_version += 1


def handle_confirmation(approved: bool) -> None:
    label = "Đồng ý lưu phương án" if approved else "Hủy thao tác"
    st.session_state.messages.append({"role": "user", "content": f"[{label}]"})
    with st.spinner("Đang cập nhật hệ thống..."):
        out = confirm_agent_action(st.session_state.thread_id, approved=approved)
    st.session_state.messages.append({"role": "assistant", "content": out["response"]})
    st.session_state.waiting_confirmation = False
    st.session_state.pending_action = None
    st.session_state.calendar_version += 1


def build_calendar_events(meetings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    events = []
    for m in meetings:
        color = get_event_color(m)
        lock_prefix = "🔒 " if m.get("is_locked") else ""
        events.append(
            {
                "id": str(m["id"]),
                "title": f"{lock_prefix}#{m['id']} {m['title']} ({m['room_name']})",
                "start": m["start_time"],
                "end": m["end_time"],
                "backgroundColor": color,
                "borderColor": color,
                "extendedProps": {
                    "meeting_id": m["id"],
                    "title_raw": m["title"],
                    "room": m["room_name"],
                    "priority": PRIORITY_LABELS.get(int(m.get("priority", 2)), "Bình thường"),
                    "is_locked": "Có (Không tự dời)" if m.get("is_locked") else "Không",
                    "participants": ", ".join(p["full_name"] for p in m["participants"]),
                },
            }
        )
    return events


init_session_state()
repo = SchedulerRepository()
employees = repo.get_all_employees()
rooms = repo.get_all_rooms()

# ==================== THANH CÔNG CỤ BÊN TRÁI (SIDEBAR) ====================
with st.sidebar:
    st.header("Điều khiển Demo")

    st.subheader("Bộ lọc bảng lịch")
    emp_options = {"Tất cả nhân sự": None}
    for e in employees:
        emp_options[f"{e['full_name']} ({e['department']})"] = e["id"]
    selected_emp_label = st.selectbox("Lọc theo nhân sự", list(emp_options.keys()))
    selected_emp_id = emp_options[selected_emp_label]

    room_options = {"Tất cả phòng họp": None}
    for r in rooms:
        tags = []
        if r["has_projector"]:
            tags.append("Máy chiếu")
        if r["has_video_conf"]:
            tags.append("Họp trực tuyến")
        spec = f"{r['capacity']} chỗ" + (f", {', '.join(tags)}" if tags else "")
        room_options[f"{r['name']} ({spec})"] = r["id"]
    selected_room_label = st.selectbox("Lọc theo phòng họp", list(room_options.keys()))
    selected_room_id = room_options[selected_room_label]

    st.divider()
    st.subheader("Kịch bản chạy nhanh")
    queued_prompt = None
    for btn_label, prompt_val in DEMO_PROMPTS:
        if st.button(btn_label, use_container_width=True):
            queued_prompt = prompt_val

    st.divider()
    show_debug = st.toggle("Hiện log kỹ thuật (JSON & OR-Tools)", value=True)

    col_reset, col_new = st.columns(2)
    with col_reset:
        if st.button("Khôi phục mẫu", type="secondary", use_container_width=True):
            repo.reset_database()
            st.session_state.thread_id = f"ui_{uuid.uuid4().hex[:8]}"
            st.session_state.messages = st.session_state.messages[:1]
            st.session_state.waiting_confirmation = False
            st.session_state.pending_action = None
            st.session_state.last_debug = {}
            st.session_state.calendar_version += 1
            st.toast("Đã khôi phục 21 lịch họp mẫu ban đầu!")
            st.rerun()

    with col_new:
        if st.button("Chat mới", type="secondary", use_container_width=True):
            st.session_state.thread_id = f"ui_{uuid.uuid4().hex[:8]}"
            st.session_state.messages = st.session_state.messages[:1]
            st.session_state.waiting_confirmation = False
            st.session_state.pending_action = None
            st.session_state.last_debug = {}
            st.rerun()

    st.divider()
    st.caption(
        "**Chú thích màu lịch:**\n"
        "- ⬜ Xám (`🔒`): Lịch cố định\n"
        "- 🟥 Đỏ: Khẩn cấp (Mức 4)\n"
        "- 🟧 Cam: Ưu tiên cao (Mức 3)\n"
        "- 🟦 Xanh dương: Bình thường (Mức 2)\n"
        "- 🟩 Xanh lá: Ưu tiên thấp (Mức 1)"
    )

# Xử lý nếu người dùng vừa bấm nút kịch bản chạy nhanh
if queued_prompt:
    handle_user_input(queued_prompt)
    st.rerun()

# ==================== TIÊU ĐỀ CHÍNH ====================
st.title("AI Agent Lập và Điều Phối Lịch Họp Doanh Nghiệp")
st.caption("Kiến trúc Lai Neuro-Symbolic: LangGraph + Gemini Structured Output + Bộ giải tối ưu Google OR-Tools CP-SAT")

col_chat, col_cal = st.columns([4.2, 5.8], gap="large")

# ==================== CỘT TRÁI: KHUNG CHAT + XÁC NHẬN HITL ====================
with col_chat:
    st.subheader("Trò chuyện với AI Agent")

    chat_box = st.container(height=470, border=True)
    with chat_box:
        for msg in st.session_state.messages:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

    # Thẻ xác nhận an toàn Human-in-the-loop
    if st.session_state.waiting_confirmation and st.session_state.pending_action:
        action = st.session_state.pending_action
        with st.container(border=True):
            if action["type"] == "create":
                nm = action["new_meeting"]
                moved = action.get("rescheduled_meetings") or []
                st.warning(
                    f"**Chờ xác nhận lưu lịch:** {nm['title']} "
                    f"({nm['start_time'][11:16]}–{nm['end_time'][11:16]}, {nm['room_name']})"
                    + (f" — Điều phối dời {len(moved)} cuộc họp." if moved else "")
                )
            elif action["type"] == "reschedule":
                tm = action["target_meeting"]
                moved = action.get("rescheduled_meetings") or []
                st.warning(
                    f"**Chờ xác nhận dời lịch #{tm['id']}:** {tm['title']} "
                    f"({tm['old_start_time'][11:16]}–{tm['old_end_time'][11:16]} → "
                    f"{tm['new_start_time'][11:16]}–{tm['new_end_time'][11:16]}, {tm['new_room_name']})"
                    + (f" — Điều phối thêm {len(moved)} cuộc họp." if moved else "")
                )
            elif action["type"] == "cancel":
                m = action["meeting"]
                st.warning(f"**Chờ xác nhận hủy lịch #{m['id']}:** {m['title']} ({m['start_time'][11:16]}–{m['end_time'][11:16]})")

            b_ok, b_cancel = st.columns(2)
            with b_ok:
                if st.button("✅ Đồng ý cập nhật", type="primary", use_container_width=True):
                    handle_confirmation(approved=True)
                    st.rerun()
            with b_cancel:
                if st.button("❌ Hủy bỏ", use_container_width=True):
                    handle_confirmation(approved=False)
                    st.rerun()

    user_text = st.chat_input("Nhập yêu cầu tiếng Việt (VD: Xếp họp 1 tiếng chiều thứ Năm với team Dev...)")
    if user_text:
        handle_user_input(user_text)
        st.rerun()

    if show_debug and st.session_state.last_debug:
        with st.expander("Log kỹ thuật lượt gần nhất (JSON trích xuất & OR-Tools)", expanded=False):
            dbg = st.session_state.last_debug
            c1, c2, c3 = st.columns(3)
            c1.metric("Trích xuất LLM", f"{dbg.get('extract_time_ms', 0)} ms")
            c2.metric("Giải OR-Tools", f"{dbg.get('solve_time_ms', 0)} ms")
            c3.metric("Trạng thái Solver", dbg.get("solver_status", "N/A"))
            if "extracted_json" in dbg:
                st.json(dbg["extracted_json"])

# ==================== CỘT PHẢI: BẢNG LỊCH TUẦN TRỰC QUAN ====================
with col_cal:
    all_meetings = repo.get_meetings_in_range(DEMO_WEEK_START, DEMO_WEEK_END)

    filtered_meetings = all_meetings
    if selected_emp_id is not None:
        filtered_meetings = [m for m in filtered_meetings if selected_emp_id in m["participant_ids"]]
    if selected_room_id is not None:
        filtered_meetings = [m for m in filtered_meetings if m["room_id"] == selected_room_id]

    m1, m2 = st.columns(2)
    m1.metric("Cuộc họp hiển thị", f"{len(filtered_meetings)} / {len(all_meetings)}")
    m2.metric("Phòng họp khả dụng", len(rooms))

    tab_cal, tab_table = st.tabs(["📅 Lịch tuần trực quan", "📋 Danh sách chi tiết"])

    with tab_cal:
        cal_options = {
            "editable": False,
            "selectable": False,
            "initialView": "timeGridWeek",
            "initialDate": DEMO_WEEK_START,
            "firstDay": 1,
            "weekends": False,
            "allDaySlot": False,
            "slotMinTime": "08:00:00",
            "slotMaxTime": "18:00:00",
            "slotDuration": "00:30:00",
            "height": 580,
            "headerToolbar": {
                "left": "title",
                "center": "",
                "right": "timeGridWeek,timeGridDay,listWeek",
            },
            "locale": "vi",
        }
        events = build_calendar_events(filtered_meetings)
        cal_key = f"cal_v{st.session_state.calendar_version}_e{selected_emp_id}_r{selected_room_id}"
        cal_state = calendar(events=events, options=cal_options, key=cal_key)

        if cal_state and cal_state.get("callback") == "eventClick":
            ev = cal_state.get("eventClick", {}).get("event", {})
            props = ev.get("extendedProps", {})
            st.info(
                f"**Chi tiết cuộc họp #{props.get('meeting_id')} – {props.get('title_raw')}**\n\n"
                f"- **Phòng:** {props.get('room')} | **Ưu tiên:** {props.get('priority')} | **Cố định:** {props.get('is_locked')}\n"
                f"- **Thành phần:** {props.get('participants')}"
            )

    with tab_table:
        table_rows = []
        for m in filtered_meetings:
            table_rows.append(
                {
                    "ID": m["id"],
                    "Ngày": m["start_time"][:10],
                    "Giờ": f"{m['start_time'][11:16]}–{m['end_time'][11:16]}",
                    "Tên cuộc họp": m["title"],
                    "Phòng": m["room_name"],
                    "Ưu tiên": PRIORITY_LABELS.get(int(m["priority"]), "Bình thường"),
                    "Cố định": "🔒" if m["is_locked"] else "",
                    "Thành phần": ", ".join(p["short_name"] for p in m["participants"]),
                }
            )
        st.dataframe(table_rows, use_container_width=True, hide_index=True, height=540)