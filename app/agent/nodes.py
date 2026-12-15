from datetime import datetime
import re
import time
from typing import Any, Dict, List

from app.agent.llm_factory import get_llm
from app.agent.prompts import build_extraction_prompt
from app.agent.schemas import MeetingAgentState, SchedulingRequest
from app.config import DEMO_WEEK_END, DEMO_WEEK_START
from app.database.repository import SchedulerRepository
from app.solver.cpsat_scheduler import solve_schedule


def _get_repo() -> SchedulerRepository:
    return SchedulerRepository()


def _format_hhmm(iso_str: str) -> str:
    return iso_str[11:16]


def _format_date_vn(iso_or_date: str) -> str:
    d = iso_or_date[:10]
    y, m, day = d.split("-")
    return f"{day}/{m}/{y}"


def _duration_minutes_from_iso(start_iso: str, end_iso: str) -> int:
    s = datetime.fromisoformat(start_iso)
    e = datetime.fromisoformat(end_iso)
    return max(15, int((e - s).total_seconds() // 60))


def _extract_meeting_id_fallback(text: str) -> Any:
    m = re.search(r"#(\d+)", text)
    if m:
        return int(m.group(1))
    return None


def extract_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 1: Gọi LLM với Structured Output để hiểu câu tiếng Việt và cập nhật bản nháp."""
    t0 = time.perf_counter()
    user_msg = state["user_message"]
    old_draft = state.get("draft_request")
    history = state.get("chat_history") or []

    try:
        llm = get_llm(provider="cloud")
        structured_llm = llm.with_structured_output(SchedulingRequest)
        prompt = build_extraction_prompt(user_msg, old_draft, history)
        extracted: SchedulingRequest = structured_llm.invoke(prompt)
        data = extracted.model_dump()
        extract_ms = round((time.perf_counter() - t0) * 1000, 2)

        # Bắt dự phòng mã #ID nếu người dùng gõ trực tiếp (VD: "#20")
        fallback_id = _extract_meeting_id_fallback(user_msg)
        if fallback_id is not None and data.get("meeting_id") is None:
            data["meeting_id"] = fallback_id

        # Nếu người dùng muốn dừng/hủy ngang chuỗi hỏi làm rõ
        if data.get("intent") == "abort":
            debug_info = dict(state.get("debug_info") or {})
            debug_info["extracted_json"] = data
            debug_info["extract_time_ms"] = extract_ms
            return {
                "draft_request": data,
                "last_error": None,
                "action_cancelled": False,
                "debug_info": debug_info,
            }

        # Hợp nhất an toàn với bản nháp cũ nếu người dùng đang trả lời làm rõ
        if old_draft and not data.get("is_new_request") and data.get("intent") == old_draft.get("intent"):
            merged = dict(old_draft)
            for k, v in data.items():
                if k == "is_new_request":
                    continue
                if k == "participant_mentions":
                    if v:
                        merged[k] = v
                elif v is not None:
                    merged[k] = v
        else:
            merged = data

        debug_info = dict(state.get("debug_info") or {})
        debug_info["extracted_json"] = merged
        debug_info["extract_time_ms"] = extract_ms

        return {
            "draft_request": merged,
            "last_error": None,
            "action_cancelled": False,
            "debug_info": debug_info,
        }
    except Exception as e:
        err_text = str(e)
        if "429" in err_text or "RESOURCE_EXHAUSTED" in err_text:
            friendly = (
                "⏳ Mô hình AI tạm thời đạt giới hạn lượt gọi miễn phí mỗi phút (429). "
                "Bạn vui lòng đợi khoảng 30–60 giây rồi gửi lại yêu cầu nhé."
            )
        elif "timeout" in err_text.lower() or "timed out" in err_text.lower():
            friendly = "⏳ Quá thời gian chờ phản hồi từ mô hình AI (20 giây). Bạn vui lòng thử gửi lại nhé."
        else:
            friendly = f"Đã xảy ra lỗi khi gọi mô hình AI: {err_text}"
        return {
            "last_error": err_text,
            "assistant_response": friendly,
        }


def resolve_entities_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 2: Đối chiếu tên nhân sự/phòng ban với SQLite và kiểm tra trường bị thiếu."""
    if state.get("last_error"):
        return {}

    repo = _get_repo()
    draft = dict(state.get("draft_request") or {})
    intent = draft.get("intent", "chat")

    resolved_map: Dict[int, Dict[str, Any]] = {}
    ambiguous: List[Dict[str, Any]] = []
    not_found: List[str] = []
    vague: List[str] = []

    for mention in draft.get("participant_mentions") or []:
        res = repo.resolve_mention(mention)
        if res["status"] == "matched":
            for emp in res["employees"]:
                resolved_map[emp["id"]] = emp
        elif res["status"] == "ambiguous":
            ambiguous.append({"mention": mention, "candidates": res["employees"]})
        elif res.get("match_type") == "vague":
            vague.append(mention)
        else:
            not_found.append(mention)

    missing_fields: List[str] = []
    if intent == "create":
        if not draft.get("target_date"):
            missing_fields.append("ngày họp")
        dur = draft.get("duration_minutes")
        if dur is None:
            missing_fields.append("thời lượng cuộc họp")
        elif int(dur) <= 0:
            missing_fields.append("thời lượng hợp lệ (> 0 phút)")
        if not resolved_map and not ambiguous and not not_found and not vague:
            missing_fields.append("danh sách người tham gia")

    return {
        "resolved_employees": list(resolved_map.values()),
        "ambiguous_mentions": ambiguous,
        "not_found_mentions": not_found,
        "vague_mentions": vague,
        "missing_fields": missing_fields,
    }


def ask_clarification_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 3: Tạo câu hỏi làm rõ ngắn gọn, linh hoạt theo ý định (tra cứu vs đặt lịch)."""
    draft = state.get("draft_request") or {}
    intent = draft.get("intent", "create")

    if intent == "query":
        header = "Để tôi tra cứu lịch chính xác, bạn vui lòng xác nhận thêm giúp:"
        action_verb = "xem lịch của"
    else:
        header = "Để tôi xếp lịch chính xác, bạn vui lòng xác nhận thêm giúp:"
        action_verb = "mời"

    lines = [header]

    for amb in state.get("ambiguous_mentions") or []:
        cand_text = " hay ".join(
            f"**{c['full_name']}** ({c['department']} - {c['role_title']})"
            for c in amb["candidates"]
        )
        lines.append(f"- Với tên **\"{amb['mention']}\"**, bạn muốn {action_verb} {cand_text}?")

    for vm in state.get("vague_mentions") or []:
        lines.append(
            f"- Hệ thống không hỗ trợ chọn nhân sự mơ hồ (**\"{vm}\"**). "
            "Bạn vui lòng nêu rõ tên nhân sự, chức danh hoặc phòng ban cụ thể (VD: *anh Đức Anh*, *team Dev*, *phòng Kinh doanh*)."
        )

    for nf in state.get("not_found_mentions") or []:
        lines.append(
            f"- Tôi chưa tìm thấy nhân sự hoặc nhóm **\"{nf}\"** trong danh bạ doanh nghiệp, bạn kiểm tra lại tên giúp tôi nhé."
        )

    missing = state.get("missing_fields") or []
    if missing:
        lines.append(f"- Thông tin còn thiếu: **{', '.join(missing)}**.")

    lines.append("\n*(Gõ **\"thôi\"** hoặc **\"dừng lại\"** nếu bạn muốn hủy yêu cầu hiện tại.)*")
    return {"assistant_response": "\n".join(lines)}


def abort_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút dừng ngang chuỗi hội thoại làm rõ và xóa bản nháp hiện tại."""
    return {
        "draft_request": None,
        "pending_action": None,
        "ambiguous_mentions": [],
        "not_found_mentions": [],
        "vague_mentions": [],
        "missing_fields": [],
        "action_cancelled": False,
        "assistant_response": "Đã dừng và xóa bản nháp yêu cầu hiện tại. Bạn có thể nhập yêu cầu mới bất cứ lúc nào.",
    }


def query_db_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4a: Tra cứu lịch họp hiện có trong SQLite (hiển thị kèm mã định danh #ID)."""
    repo = _get_repo()
    draft = state.get("draft_request") or {}
    target_date = draft.get("target_date")
    start_d = target_date or DEMO_WEEK_START
    end_d = target_date or DEMO_WEEK_END

    meetings = repo.get_meetings_in_range(start_d, end_d)
    resolved = state.get("resolved_employees") or []
    filter_ids = {e["id"] for e in resolved}

    if filter_ids:
        meetings = [m for m in meetings if set(m["participant_ids"]) & filter_ids]

    scope = f"ngày {_format_date_vn(target_date)}" if target_date else "tuần này (15/03 – 19/03/2027)"
    who = f" của {', '.join(e['full_name'] for e in resolved)}" if resolved else ""

    if not meetings:
        msg = f"Hiện chưa có lịch họp nào{who} trong {scope}."
    else:
        lines = [f"Danh sách lịch họp{who} trong {scope} ({len(meetings)} cuộc họp):"]
        for m in meetings:
            lock_tag = " 🔒 [Cố định]" if m["is_locked"] else ""
            lines.append(
                f"- **[#{m['id']}] {_format_date_vn(m['start_time'])} | {_format_hhmm(m['start_time'])}–{_format_hhmm(m['end_time'])}**: "
                f"{m['title']} — *{m['room_name']}*{lock_tag}"
            )
        msg = "\n".join(lines)

    return {"assistant_response": msg, "draft_request": None}


def solve_schedule_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4b: Gọi bộ giải tối ưu Google OR-Tools CP-SAT để tìm lịch mới không xung đột."""
    repo = _get_repo()
    draft = state.get("draft_request") or {}
    resolved = state.get("resolved_employees") or []

    target_date = draft["target_date"]
    existing_meetings = repo.get_meetings_in_range(target_date)
    rooms = repo.get_all_rooms()

    organizer = max(resolved, key=lambda e: e["seniority_level"])
    title = draft.get("title") or f"Cuộc họp với {', '.join(e['short_name'] for e in resolved[:3])}"

    spec = {
        "title": title,
        "organizer_id": organizer["id"],
        "participant_ids": [e["id"] for e in resolved],
        "duration_minutes": int(draft["duration_minutes"]),
        "priority": int(draft.get("priority") or 2),
        "window_start": draft.get("window_start"),
        "window_end": draft.get("window_end"),
        "require_projector": bool(draft.get("require_projector")),
        "require_video_conf": bool(draft.get("require_video_conf")),
    }

    solver_res = solve_schedule(
        target_date=target_date,
        existing_meetings=existing_meetings,
        rooms=rooms,
        new_meeting_spec=spec,
        allow_reschedule=True,
    )

    debug_info = dict(state.get("debug_info") or {})
    debug_info["solver_status"] = solver_res["status"]
    debug_info["solve_time_ms"] = solver_res["solve_time_ms"]

    if solver_res["status"] in ("OPTIMAL", "FEASIBLE"):
        nm = solver_res["new_meeting"]
        moved = solver_res["rescheduled_meetings"]
        emp_names = ", ".join(e["full_name"] for e in resolved)

        lines = [
            "Tôi đã tìm được phương án xếp lịch tối ưu (0% xung đột):",
            f"- **Cuộc họp:** {nm['title']}",
            f"- **Thời gian:** {_format_hhmm(nm['start_time'])} – {_format_hhmm(nm['end_time'])}, ngày {_format_date_vn(nm['start_time'])}",
            f"- **Phòng họp:** {nm['room_name']}",
            f"- **Thành phần ({len(resolved)} người):** {emp_names}",
        ]
        if moved:
            lines.append("- **Điều phối xung đột (cần dời lịch ưu tiên thấp hơn):**")
            for item in moved:
                lines.append(
                    f"  - **[#{item['id']}]** *{item['title']}*: dời từ **{_format_hhmm(item['old_start_time'])}–{_format_hhmm(item['old_end_time'])}** "
                    f"sang **{_format_hhmm(item['new_start_time'])}–{_format_hhmm(item['new_end_time'])}** ({item['new_room_name']})"
                )

        lines.append("\nBạn có **đồng ý** lưu phương án này vào hệ thống không?")

        pending_action = {
            "type": "create",
            "new_meeting": nm,
            "rescheduled_meetings": moved,
            "participant_names": emp_names,
            "solve_time_ms": solver_res["solve_time_ms"],
        }
        return {
            "solver_result": solver_res,
            "pending_action": pending_action,
            "assistant_response": "\n".join(lines),
            "debug_info": debug_info,
        }

    # Trường hợp vô nghiệm (INFEASIBLE)
    lines = [f"Không thể xếp lịch như yêu cầu: {solver_res['reason']}"]
    if solver_res.get("alternatives"):
        lines.append("Gợi ý khung giờ trống khả dụng khác trong cùng ngày:")
        for alt in solver_res["alternatives"]:
            lines.append(f"- **{alt['label']}**")
        lines.append("Bạn có muốn tôi xếp sang khung giờ gợi ý trên không?")

    return {
        "solver_result": solver_res,
        "pending_action": None,
        "assistant_response": "\n".join(lines),
        "debug_info": debug_info,
    }


def prepare_reschedule_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4c: Dời trực tiếp một cuộc họp đã có (UPDATE theo #ID cũ, không tạo trùng lặp)."""
    repo = _get_repo()
    draft = dict(state.get("draft_request") or {})
    meeting_id = draft.get("meeting_id")
    keyword = (draft.get("meeting_keyword") or draft.get("title") or "").strip()

    # Tìm cuộc họp cần dời trên toàn lịch (không giới hạn theo ngày mới)
    matched = repo.find_meetings(meeting_id=meeting_id, keyword=keyword)

    if not matched:
        return {
            "pending_action": None,
            "assistant_response": (
                "Tôi không tìm thấy cuộc họp nào khớp yêu cầu để dời lịch. "
                "Bạn vui lòng nêu rõ **mã cuộc họp (VD: #11)** hoặc **tên cuộc họp** cụ thể nhé."
            ),
        }

    if len(matched) > 1:
        opts = "\n".join(
            f"- **[#{m['id']}]** {m['title']} ({_format_date_vn(m['start_time'])} {_format_hhmm(m['start_time'])}–{_format_hhmm(m['end_time'])}, {m['room_name']})"
            for m in matched
        )
        return {
            "pending_action": None,
            "assistant_response": f"Có nhiều cuộc họp khớp từ khóa, bạn muốn dời cuộc họp nào (nhập mã `#ID` hoặc tên cụ thể)?\n{opts}",
        }

    old_m = matched[0]
    draft["meeting_id"] = old_m["id"]

    # Chặn dời lịch cố định (is_locked = 1)
    if old_m.get("is_locked"):
        return {
            "pending_action": None,
            "draft_request": None,
            "assistant_response": (
                f"⚠️ **Không thể dời lịch cố định 🔒 [#{old_m['id']}] {old_m['title']}** "
                f"({_format_hhmm(old_m['start_time'])}–{_format_hhmm(old_m['end_time'])}, ngày {_format_date_vn(old_m['start_time'])}).\n"
                "Cuộc họp này đã được khóa bảo vệ (`is_locked = 1`)."
            ),
        }

    new_date = draft.get("target_date") or old_m["start_time"][:10]
    new_win_s = draft.get("window_start")
    new_win_e = draft.get("window_end")

    # Nếu người dùng chưa nêu cả ngày mới lẫn khung giờ mới
    if not draft.get("target_date") and not new_win_s and not new_win_e:
        return {
            "draft_request": draft,
            "pending_action": None,
            "assistant_response": (
                f"Tôi đã tìm thấy cuộc họp **[#{old_m['id']}] {old_m['title']}** "
                f"(hiện tại: {_format_hhmm(old_m['start_time'])}–{_format_hhmm(old_m['end_time'])}, ngày {_format_date_vn(old_m['start_time'])}).\n"
                "Bạn muốn dời sang **ngày và khung giờ nào**?"
            ),
        }

    old_duration = _duration_minutes_from_iso(old_m["start_time"], old_m["end_time"])
    duration_minutes = int(draft["duration_minutes"]) if draft.get("duration_minutes") else old_duration

    # Nếu chỉ có window_start cụ thể mà không có window_end (VD: "sang 15h"), đặt cửa sổ bắt đầu từ giờ đó đến cuối buổi
    existing_on_new_date = [
        m for m in repo.get_meetings_in_range(new_date) if m["id"] != old_m["id"]
    ]
    rooms = repo.get_all_rooms()

    req_projector = (
        bool(draft["require_projector"])
        if draft.get("require_projector") is not None
        else bool(old_m.get("room_has_projector"))
    )
    req_video_conf = (
        bool(draft["require_video_conf"])
        if draft.get("require_video_conf") is not None
        else bool(old_m.get("room_has_video_conf"))
    )

    spec = {
        "title": old_m["title"],
        "organizer_id": old_m["organizer_id"],
        "participant_ids": old_m["participant_ids"],
        "duration_minutes": duration_minutes,
        "priority": int(draft.get("priority") or old_m.get("priority") or 2),
        "window_start": new_win_s,
        "window_end": new_win_e,
        "require_projector": req_projector,
        "require_video_conf": req_video_conf,
    }

    solver_res = solve_schedule(
        target_date=new_date,
        existing_meetings=existing_on_new_date,
        rooms=rooms,
        new_meeting_spec=spec,
        allow_reschedule=True,
    )

    debug_info = dict(state.get("debug_info") or {})
    debug_info["solver_status"] = solver_res["status"]
    debug_info["solve_time_ms"] = solver_res["solve_time_ms"]

    if solver_res["status"] in ("OPTIMAL", "FEASIBLE"):
        nm = solver_res["new_meeting"]
        displaced = solver_res["rescheduled_meetings"]
        target_move = {
            "id": old_m["id"],
            "title": old_m["title"],
            "old_start_time": old_m["start_time"],
            "old_end_time": old_m["end_time"],
            "old_room_id": old_m["room_id"],
            "old_room_name": old_m["room_name"],
            "new_start_time": nm["start_time"],
            "new_end_time": nm["end_time"],
            "new_room_id": nm["room_id"],
            "new_room_name": nm["room_name"],
        }

        lines = [
            f"Tôi đã tìm được phương án **dời lịch** tối ưu (0% xung đột, cập nhật trực tiếp cuộc họp **[#{old_m['id']}]**):",
            f"- **Cuộc họp:** [#{old_m['id']}] {old_m['title']}",
            f"- **Lịch cũ:** {_format_hhmm(old_m['start_time'])}–{_format_hhmm(old_m['end_time'])}, ngày {_format_date_vn(old_m['start_time'])} ({old_m['room_name']})",
            f"- **Lịch mới:** **{_format_hhmm(nm['start_time'])}–{_format_hhmm(nm['end_time'])}**, ngày **{_format_date_vn(nm['start_time'])}** ({nm['room_name']})",
        ]
        if displaced:
            lines.append("- **Điều phối xung đột (dời lịch ưu tiên thấp hơn):**")
            for item in displaced:
                lines.append(
                    f"  - **[#{item['id']}]** *{item['title']}*: dời từ **{_format_hhmm(item['old_start_time'])}–{_format_hhmm(item['old_end_time'])}** "
                    f"sang **{_format_hhmm(item['new_start_time'])}–{_format_hhmm(item['new_end_time'])}** ({item['new_room_name']})"
                )

        lines.append("\nBạn có **đồng ý** cập nhật thay đổi lịch này không?")

        pending_action = {
            "type": "reschedule",
            "target_meeting": target_move,
            "rescheduled_meetings": displaced,
            "solve_time_ms": solver_res["solve_time_ms"],
        }
        return {
            "draft_request": draft,
            "solver_result": solver_res,
            "pending_action": pending_action,
            "assistant_response": "\n".join(lines),
            "debug_info": debug_info,
        }

    # Vô nghiệm khi dời lịch
    lines = [f"Không thể dời cuộc họp **[#{old_m['id']}] {old_m['title']}** như yêu cầu: {solver_res['reason']}"]
    if solver_res.get("alternatives"):
        lines.append("Gợi ý khung giờ trống khả dụng khác trong ngày:")
        for alt in solver_res["alternatives"]:
            lines.append(f"- **{alt['label']}**")
        lines.append("Bạn có muốn dời sang khung giờ gợi ý trên không?")

    return {
        "draft_request": draft,
        "solver_result": solver_res,
        "pending_action": None,
        "assistant_response": "\n".join(lines),
        "debug_info": debug_info,
    }


def prepare_cancel_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4d: Tìm cuộc họp cần hủy theo #ID hoặc từ khóa mờ, chặn lịch cố định và tạo xác nhận HITL."""
    repo = _get_repo()
    draft = state.get("draft_request") or {}
    meeting_id = draft.get("meeting_id")
    target_date = None if meeting_id is not None else draft.get("target_date")
    keyword = (draft.get("meeting_keyword") or draft.get("title") or "").strip()

    matched = repo.find_meetings(meeting_id=meeting_id, keyword=keyword, target_date=target_date)

    if len(matched) == 1:
        m = matched[0]
        if m.get("is_locked"):
            return {
                "pending_action": None,
                "draft_request": None,
                "assistant_response": (
                    f"⚠️ **Không thể hủy cuộc họp cố định 🔒 [#{m['id']}] {m['title']}** "
                    f"({_format_hhmm(m['start_time'])}–{_format_hhmm(m['end_time'])}, ngày {_format_date_vn(m['start_time'])}, {m['room_name']}).\n"
                    "Lịch này đang được khóa bảo vệ (`is_locked = 1`), không cho phép hủy qua trợ lý."
                ),
            }

        msg = (
            f"Tôi đã tìm thấy cuộc họp cần hủy:\n"
            f"- **Cuộc họp:** [#{m['id']}] {m['title']}\n"
            f"- **Thời gian:** {_format_hhmm(m['start_time'])} – {_format_hhmm(m['end_time'])}, ngày {_format_date_vn(m['start_time'])}\n"
            f"- **Phòng:** {m['room_name']}\n\n"
            f"Bạn có **đồng ý** hủy cuộc họp này không?"
        )
        return {
            "pending_action": {"type": "cancel", "meeting": m},
            "assistant_response": msg,
        }

    if len(matched) > 1:
        opts = "\n".join(
            f"- **[#{m['id']}]** {m['title']} ({_format_date_vn(m['start_time'])} {_format_hhmm(m['start_time'])}–{_format_hhmm(m['end_time'])}, {m['room_name']})"
            for m in matched
        )
        return {
            "pending_action": None,
            "assistant_response": f"Có nhiều cuộc họp khớp từ khóa, bạn muốn hủy cuộc họp nào (nhập mã `#ID` hoặc tên cụ thể)?\n{opts}",
        }

    return {
        "pending_action": None,
        "draft_request": None,
        "assistant_response": "Tôi không tìm thấy cuộc họp nào khớp yêu cầu để hủy. Bạn vui lòng nêu rõ mã `#ID`, tên cuộc họp hoặc ngày họp nhé.",
    }


def chat_fallback_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4e: Trả lời các câu chào hỏi hoặc hỏi về khả năng của trợ lý."""
    return {
        "draft_request": None,
        "assistant_response": (
            "Xin chào! Tôi là AI Agent điều phối lịch họp doanh nghiệp. Tôi có thể giúp bạn:\n"
            "- **Đặt lịch họp mới** (VD: *\"Xếp họp review kỹ thuật 1 tiếng chiều thứ Năm với team Dev, cần máy chiếu\"*)\n"
            "- **Dời lịch họp đã có** theo tên hoặc mã `#ID` (VD: *\"Dời lịch #11 sang 15h chiều thứ Tư\"*)\n"
            "- **Điều phối lịch khẩn** (tự động dời lịch ưu tiên thấp nếu bị trùng giờ)\n"
            "- **Tra cứu lịch họp** theo ngày hoặc theo nhân sự\n"
            "- **Hủy lịch họp** theo tên hoặc mã `#ID` với bước xác nhận an toàn."
        ),
    }


def commit_db_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 5 (Đứng sau điểm ngắt HITL): Chỉ chạy sau khi người dùng xác nhận Đồng ý hoặc Hủy."""
    if state.get("action_cancelled"):
        return {
            "pending_action": None,
            "draft_request": None,
            "action_cancelled": False,
            "assistant_response": "Đã hủy thao tác. Lịch họp trong hệ thống vẫn giữ nguyên.",
        }

    repo = _get_repo()
    action = state.get("pending_action")
    if not action:
        return {"draft_request": None}

    if action["type"] == "create":
        nm = action["new_meeting"]
        moved = action.get("rescheduled_meetings") or []
        new_id = repo.apply_schedule_changes(nm, moved)
        msg = (
            f"Đã lưu thành công cuộc họp **#{new_id} – {nm['title']}** "
            f"({_format_hhmm(nm['start_time'])}–{_format_hhmm(nm['end_time'])}, "
            f"ngày {_format_date_vn(nm['start_time'])}, {nm['room_name']})."
        )
        if moved:
            msg += f" Đồng thời đã cập nhật lại giờ cho {len(moved)} cuộc họp bị điều phối."
        return {
            "pending_action": None,
            "draft_request": None,
            "assistant_response": msg,
        }

    if action["type"] == "reschedule":
        tm = action["target_meeting"]
        displaced = action.get("rescheduled_meetings") or []
        all_moves = [tm] + displaced
        repo.apply_schedule_changes(new_meeting=None, rescheduled_meetings=all_moves)
        msg = (
            f"Đã dời thành công cuộc họp **#{tm['id']} – {tm['title']}** "
            f"từ {_format_hhmm(tm['old_start_time'])}–{_format_hhmm(tm['old_end_time'])} ({_format_date_vn(tm['old_start_time'])}) "
            f"sang **{_format_hhmm(tm['new_start_time'])}–{_format_hhmm(tm['new_end_time'])}** "
            f"(ngày {_format_date_vn(tm['new_start_time'])}, {tm['new_room_name']})."
        )
        if displaced:
            msg += f" Đồng thời đã điều phối lại {len(displaced)} cuộc họp ưu tiên thấp hơn."
        return {
            "pending_action": None,
            "draft_request": None,
            "assistant_response": msg,
        }

    if action["type"] == "cancel":
        m = action["meeting"]
        ok = repo.cancel_meeting(m["id"])
        msg = (
            f"Đã hủy thành công cuộc họp **#{m['id']} – {m['title']}**."
            if ok
            else f"Cuộc họp **#{m['id']}** đã bị hủy trước đó hoặc không còn tồn tại."
        )
        return {
            "pending_action": None,
            "draft_request": None,
            "assistant_response": msg,
        }

    return {"pending_action": None, "draft_request": None}
