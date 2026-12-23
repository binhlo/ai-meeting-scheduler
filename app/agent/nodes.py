from datetime import datetime
import re
import time
from typing import Any, Dict, List, Optional

from app.agent.llm_factory import (
    LLMInvocationError,
    classify_llm_error_friendly,
    invoke_structured_with_fallback,
)
from app.agent.prompts import build_extraction_prompt
from app.agent.schemas import MeetingAgentState, SchedulingRequest
from app.config import (
    DEFAULT_CLOUD_MODEL,
    DEMO_ANCHOR_DATETIME,
    DEMO_DISPLAY_END,
    DEMO_DISPLAY_START,
    DEMO_WEEK_END,
    DEMO_WEEK_START,
)
from app.database.repository import SchedulerRepository
from app.solver.cpsat_scheduler import _find_same_day_alternatives, solve_schedule
from app.solver.time_utils import hhmm_to_slot


def _get_repo() -> SchedulerRepository:
    return SchedulerRepository()


def _init_turn_debug_info() -> Dict[str, Any]:
    """Khởi tạo cấu trúc debug_info chuẩn sạch cho mỗi lượt xử lý (tránh rò rỉ dữ liệu lượt cũ)."""
    return {
        "extract_time_ms": None,
        "solve_time_ms": None,
        "solver_status": None,
        "llm_model": None,
        "model_used": None,
        "used_fallback": False,
        "llm_attempts": 0,
        "llm_error": None,
        "error": None,
        "effective_priority": None,
        "affected_date": None,
        "source_date": None,
        "fast_abort": False,
        "execution_trace": [],
    }


def _make_trace_step(
    step: int,
    node: str,
    title: str,
    status: str,
    duration_ms: Optional[float] = None,
    used: str = "",
    did: str = "",
    found: str = "",
    skip_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Tạo một mục dấu vết thực thi chuẩn 3 lớp (Dùng gì / Đã làm gì / Tìm thấy gì)."""
    return {
        "step": step,
        "node": node,
        "title": title,
        "status": status,
        "duration_ms": duration_ms,
        "used": used,
        "did": did,
        "found": found,
        "skip_reason": skip_reason,
    }


def _upsert_trace_step(debug_info: Dict[str, Any], entry: Dict[str, Any]) -> None:
    """Chèn hoặc cập nhật bước theo số thứ tự `step` (1..4) và giữ đúng thứ tự tăng dần."""
    trace = list(debug_info.get("execution_trace") or [])
    replaced = False
    for idx, item in enumerate(trace):
        if item.get("step") == entry["step"]:
            trace[idx] = entry
            replaced = True
            break
    if not replaced:
        trace.append(entry)
    trace.sort(key=lambda item: int(item.get("step", 99)))
    debug_info["execution_trace"] = trace


def build_fast_abort_debug_info() -> Dict[str, Any]:
    """Tạo debug_info + execution_trace chuẩn khi kích hoạt lối tắt fast_abort (không gọi LLM/CP-SAT)."""
    dbg = _init_turn_debug_info()
    dbg["fast_abort"] = True
    dbg["extract_time_ms"] = 0.0
    _upsert_trace_step(
        dbg,
        _make_trace_step(
            step=1,
            node="extract_node",
            title="Trích xuất ngữ nghĩa (Neural)",
            status="skipped",
            duration_ms=0.0,
            used="run_agent_turn (lối tắt ABORT_WORDS)",
            did="Phát hiện từ khóa dừng phiên trước khi gọi LLM",
            found="Kích hoạt fast_abort, xóa bản nháp hiện tại",
            skip_reason="Lối tắt hủy ngang tức thì (fast_abort), không cần gọi mô hình LLM.",
        ),
    )
    _upsert_trace_step(
        dbg,
        _make_trace_step(
            step=2,
            node="resolve_entities_node",
            title="Đối chiếu danh bạ SQLite",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Không truy vấn bảng employees",
            found="Bỏ qua",
            skip_reason="Đã dừng phiên ở lối tắt fast_abort.",
        ),
    )
    _upsert_trace_step(
        dbg,
        _make_trace_step(
            step=3,
            node="solve_schedule_node",
            title="Bộ giải CP-SAT & Điều phối",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Không gọi bộ giải OR-Tools CP-SAT",
            found="Bỏ qua",
            skip_reason="Đã dừng phiên ở lối tắt fast_abort.",
        ),
    )
    _upsert_trace_step(
        dbg,
        _make_trace_step(
            step=4,
            node="hitl_gate",
            title="Cổng xác nhận HITL & Lưu SQLite",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Không ghi thay đổi xuống SQLite",
            found="CSDL giữ nguyên",
            skip_reason="Không có thao tác ghi dữ liệu vì bản nháp đã bị hủy.",
        ),
    )
    return dbg


def _summarize_extracted_data(data: Dict[str, Any]) -> str:
    intent = data.get("intent", "chat")
    parts = [f"intent='{intent}'"]
    if data.get("meeting_id") is not None:
        parts.append(f"meeting_id=#{data['meeting_id']}")
    elif data.get("meeting_keyword"):
        parts.append(f"keyword='{data['meeting_keyword']}'")
    if data.get("target_date"):
        parts.append(f"ngày={_format_date_vn(data['target_date'])}")
    if data.get("window_start") or data.get("window_end"):
        ws = data.get("window_start") or "…"
        we = data.get("window_end") or "…"
        parts.append(f"khung={ws}–{we}")
    if data.get("duration_minutes") is not None:
        parts.append(f"thời lượng={data['duration_minutes']}p")
    mentions = data.get("participant_mentions") or []
    if mentions:
        parts.append(f"thành phần={len(mentions)} cụm ({', '.join(mentions[:3])})")
    if data.get("request_alternatives"):
        parts.append("xin gợi ý khung giờ khác")
    return "; ".join(parts)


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


def _extract_meeting_id_fallback(text: str) -> Optional[int]:
    m = re.search(r"#(\d+)", text)
    if m:
        return int(m.group(1))
    return None


def _extract_selected_alt_index_fallback(text: str) -> Optional[int]:
    """Bắt dự phòng chỉ số phương án gợi ý (1-indexed) từ câu tiếng Việt."""
    lower = text.strip().lower()
    m = re.search(
        r"(?:khung|phương án|phuong an|lựa chọn|lua chon|option|cái|cai|số|so)\s*(?:thứ|thu|số|so)?\s*([1-9])\b",
        lower,
    )
    if m:
        return int(m.group(1))
    if re.search(r"(?:khung|phương án|phuong an|lựa chọn|cái)\s*(?:đầu|dau)\s*(?:tiên|tien)?", lower):
        return 1
    return None


def _is_requesting_alternatives_fallback(text: str) -> bool:
    """Nhận diện câu hỏi xin thêm các khung giờ trống khác trong cùng ngày."""
    lower = text.strip().lower()
    patterns = (
        "khung giờ nào khác",
        "khung gio nao khac",
        "giờ nào khác",
        "gio nao khac",
        "khung giờ khác",
        "khung gio khac",
        "phương án khác",
        "phuong an khac",
        "phương án nào khác",
        "khung nào khác",
        "còn giờ nào",
        "con gio nao",
        "giờ khác tốt hơn",
        "gio khac tot hon",
    )
    return any(p in lower for p in patterns)


def _mentions_vague_date(text: str) -> bool:
    """Phát hiện cụm chỉ ngày mơ hồ hoặc 'tuần sau' chung chung không nêu thứ/ngày cụ thể."""
    lower = text.strip().lower()
    vague_phrases = (
        "hôm khác",
        "hom khac",
        "ngày khác",
        "ngay khac",
        "bữa nào rảnh",
        "bua nao ranh",
        "lúc nào rảnh",
        "luc nao ranh",
        "khi nào rảnh",
        "khi nao ranh",
        "khi nào tiện",
        "khi nao tien",
    )
    if any(vp in lower for vp in vague_phrases):
        return True
    if "tuần sau" in lower or "tuan sau" in lower:
        has_specific_day = bool(
            re.search(
                r"(thứ\s*[2-7]|thu\s*[2-7]|thứ\s*(?:hai|ba|tư|tu|năm|nam|sáu|sau|bảy|bay)|chủ nhật|chu nhat|\bt[2-7]\b|\bcn\b|ngày\s*\d+|\d{1,2}/\d{1,2})",
                lower,
            )
        )
        if not has_specific_day:
            return True
    return False


def resolve_effective_priority(
    draft_priority: Optional[int], resolved_employees: List[Dict[str, Any]]
) -> int:
    """
    Quy tắc ưu tiên: nếu người dùng/LLM để priority là None nhưng danh sách tham gia
    có nhân sự Ban Giám đốc (seniority_level == 3), tự động nâng priority mặc định lên 3 (Cao).
    """
    if draft_priority is not None:
        return int(draft_priority)
    has_executive = any(int(e.get("seniority_level", 1)) >= 3 for e in resolved_employees)
    return 3 if has_executive else 2


def _format_alternatives_lines(alternatives: List[Dict[str, Any]], header: str) -> List[str]:
    lines = [header]
    for idx, alt in enumerate(alternatives, start=1):
        lines.append(f"{idx}. **{alt['label']}**")
    lines.append(
        "Bạn muốn chọn khung số mấy (VD: *\"chọn khung thứ 2\"*, *\"xếp khung 15h\"*) hoặc đổi sang ngày khác?"
    )
    return lines


def extract_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 1: Gọi LLM với Structured Output + Fallback để hiểu câu tiếng Việt và cập nhật bản nháp."""
    t0 = time.perf_counter()
    user_msg = state["user_message"]
    old_draft = state.get("draft_request")
    history = state.get("chat_history") or []
    prev_alts = state.get("suggested_alternatives") or (
        (old_draft or {}).get("suggested_alternatives") or []
    )
    debug_info = _init_turn_debug_info()

    try:
        prompt = build_extraction_prompt(user_msg, old_draft, history, prev_alts)
        extracted, llm_meta = invoke_structured_with_fallback(
            prompt=prompt,
            schema=SchedulingRequest,
            provider="cloud",
            preferred_model=state.get("model_override"),
        )
        data = extracted.model_dump()
        extract_ms = round((time.perf_counter() - t0) * 1000, 2)

        debug_info["extract_time_ms"] = extract_ms
        debug_info["llm_model"] = llm_meta["model_used"]
        debug_info["model_used"] = llm_meta["model_used"]
        debug_info["used_fallback"] = llm_meta["used_fallback"]
        debug_info["llm_attempts"] = llm_meta["attempts"]
        debug_info["llm_error"] = None
        debug_info["error"] = None
        if llm_meta.get("attempt_errors"):
            debug_info["llm_attempt_errors"] = llm_meta["attempt_errors"]

        # Bắt dự phòng mã #ID nếu người dùng gõ trực tiếp (VD: "#20")
        fallback_id = _extract_meeting_id_fallback(user_msg)
        if fallback_id is not None and data.get("meeting_id") is None:
            data["meeting_id"] = fallback_id

        # Bắt dự phòng lựa chọn phương án số thứ tự & hỏi thêm khung giờ khác
        if data.get("selected_alternative_index") is None and prev_alts:
            fallback_alt_idx = _extract_selected_alt_index_fallback(user_msg)
            if fallback_alt_idx is not None:
                data["selected_alternative_index"] = fallback_alt_idx

        if not data.get("request_alternatives") and _is_requesting_alternatives_fallback(user_msg):
            data["request_alternatives"] = True

        # Nếu đang có bản nháp create/reschedule và người dùng hỏi thêm giờ khác hoặc chọn phương án gợi ý,
        # giữ nguyên intent của bản nháp để tránh bị chuyển nhầm sang query/chat
        if old_draft and old_draft.get("intent") in ("create", "reschedule"):
            if data.get("request_alternatives") or data.get("selected_alternative_index") is not None:
                data["intent"] = old_draft["intent"]
                data["is_new_request"] = False

        # Nếu người dùng muốn dừng/hủy ngang chuỗi hỏi làm rõ
        if data.get("intent") == "abort":
            debug_info["extracted_json"] = data
            _upsert_trace_step(
                debug_info,
                _make_trace_step(
                    step=1,
                    node="extract_node",
                    title="Trích xuất ngữ nghĩa (Neural)",
                    status="fallback" if llm_meta["used_fallback"] else "done",
                    duration_ms=extract_ms,
                    used=(
                        f"{llm_meta['model_used']} (Structured Output)"
                        + (" · Fallback" if llm_meta["used_fallback"] else "")
                    ),
                    did="Phân tích yêu cầu tiếng Việt và phân loại ý định (SchedulingRequest)",
                    found=_summarize_extracted_data(data),
                ),
            )
            return {
                "draft_request": data,
                "last_error": None,
                "action_cancelled": False,
                "debug_info": debug_info,
            }

        # Gia cố logic hợp nhất draft_request: không phụ thuộc hoàn toàn vào cờ is_new_request của LLM
        same_intent = bool(old_draft) and data.get("intent") == old_draft.get("intent")
        in_followup_context = bool(
            state.get("missing_fields")
            or state.get("ambiguous_mentions")
            or state.get("not_found_mentions")
            or state.get("vague_mentions")
            or prev_alts
            or (old_draft or {}).get("awaiting_followup")
        )
        is_incomplete_create = data.get("intent") == "create" and (
            not data.get("participant_mentions")
            or data.get("duration_minutes") is None
            or not data.get("target_date")
            or bool(data.get("request_alternatives"))
            or data.get("selected_alternative_index") is not None
        )
        is_incomplete_reschedule = data.get("intent") == "reschedule" and (
            (data.get("meeting_id") is None and not data.get("meeting_keyword"))
            or bool(data.get("request_alternatives"))
            or data.get("selected_alternative_index") is not None
        )
        is_brand_new_same_intent = bool(data.get("is_new_request")) and not (
            is_incomplete_create or is_incomplete_reschedule
        )
        if (
            same_intent
            and old_draft.get("meeting_id") is not None
            and data.get("meeting_id") is not None
            and data.get("meeting_id") != old_draft.get("meeting_id")
        ):
            is_brand_new_same_intent = True

        should_merge = same_intent and (
            not data.get("is_new_request")
            or (in_followup_context and not is_brand_new_same_intent)
            or is_incomplete_create
            or is_incomplete_reschedule
        )

        if should_merge:
            merged = dict(old_draft)
            # Xóa các cờ thao tác nhất thời của lượt trước trước khi ghi đè từ lượt mới
            merged["request_alternatives"] = False
            merged["selected_alternative_index"] = None

            for k, v in data.items():
                if k == "is_new_request":
                    continue
                if k == "participant_mentions":
                    if v:
                        merged[k] = v
                elif k == "request_alternatives":
                    merged[k] = bool(v)
                elif v is not None:
                    merged[k] = v

            # Nếu người dùng nêu giờ bắt đầu mới (VD: "xếp khung 15h") mà không nêu giờ kết thúc mới,
            # xóa window_end cũ để tránh bị kẹt bởi khung giờ hẹp trước đó (VD: sáng 09:00-11:00).
            if data.get("window_start") is not None and data.get("window_end") is None:
                merged["window_end"] = None
        else:
            merged = data

        # Nếu người dùng nói cụm ngày mơ hồ ("hôm khác", "ngày khác", "tuần sau" không nêu thứ),
        # bắt buộc để target_date = None để hỏi lại ngày cụ thể.
        if _mentions_vague_date(user_msg):
            merged["target_date"] = None

        # Áp dụng phương án gợi ý nếu người dùng chọn theo số thứ tự (VD: "chọn khung thứ 2")
        sel_idx = merged.get("selected_alternative_index")
        if sel_idx is not None and prev_alts:
            idx_zero = int(sel_idx) - 1
            if 0 <= idx_zero < len(prev_alts):
                chosen = prev_alts[idx_zero]
                merged["target_date"] = chosen["start_time"][:10]
                merged["window_start"] = chosen["start_time"][11:16]
                merged["window_end"] = chosen["end_time"][11:16]
                merged["request_alternatives"] = False
                merged["selected_alternative_index"] = None

        debug_info["extracted_json"] = merged
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=1,
                node="extract_node",
                title="Trích xuất ngữ nghĩa (Neural)",
                status="fallback" if llm_meta["used_fallback"] else "done",
                duration_ms=extract_ms,
                used=(
                    f"{llm_meta['model_used']} (Structured Output)"
                    + (" · Fallback" if llm_meta["used_fallback"] else "")
                ),
                did=(
                    "Trích xuất JSON tiếng Việt & hợp nhất với bản nháp đang mở"
                    if should_merge
                    else "Trích xuất JSON yêu cầu tiếng Việt theo lược đồ SchedulingRequest"
                ),
                found=_summarize_extracted_data(merged),
            ),
        )

        return {
            "draft_request": merged,
            "last_error": None,
            "action_cancelled": False,
            "debug_info": debug_info,
        }
    except LLMInvocationError as e:
        extract_ms = round((time.perf_counter() - t0) * 1000, 2)
        debug_info["extract_time_ms"] = extract_ms
        debug_info["llm_model"] = e.model_used
        debug_info["model_used"] = e.model_used
        debug_info["used_fallback"] = e.used_fallback
        debug_info["llm_attempts"] = e.attempts
        debug_info["llm_error"] = e.raw_error
        debug_info["error"] = e.raw_error
        debug_info["llm_attempt_errors"] = e.attempt_errors
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=1,
                node="extract_node",
                title="Trích xuất ngữ nghĩa (Neural)",
                status="error",
                duration_ms=extract_ms,
                used=f"{e.model_used} ({e.attempts} lần thử)",
                did="Gọi LLM Structured Output trích xuất yêu cầu tiếng Việt",
                found=f"Gián đoạn API: {str(e)}",
            ),
        )
        for s_num, s_node, s_title in (
            (2, "resolve_entities_node", "Đối chiếu danh bạ SQLite"),
            (3, "solve_schedule_node", "Bộ giải CP-SAT & Điều phối"),
            (4, "hitl_gate", "Cổng xác nhận HITL & Lưu SQLite"),
        ):
            _upsert_trace_step(
                debug_info,
                _make_trace_step(
                    step=s_num,
                    node=s_node,
                    title=s_title,
                    status="skipped",
                    duration_ms=0.0,
                    used="Không kích hoạt",
                    did="Bỏ qua do Bước 1 gặp lỗi API",
                    found="Không có dữ liệu đầu vào",
                    skip_reason="Bỏ qua vì Bước 1 (LLM) gặp lỗi kết nối/quá tải API.",
                ),
            )
        return {
            "last_error": e.raw_error,
            "assistant_response": str(e),
            "debug_info": debug_info,
        }
    except Exception as e:
        extract_ms = round((time.perf_counter() - t0) * 1000, 2)
        raw_err = str(e)
        model_name = state.get("model_override") or DEFAULT_CLOUD_MODEL
        friendly_err = classify_llm_error_friendly(raw_err)
        debug_info["extract_time_ms"] = extract_ms
        debug_info["llm_model"] = model_name
        debug_info["model_used"] = model_name
        debug_info["used_fallback"] = False
        debug_info["llm_error"] = raw_err
        debug_info["error"] = raw_err
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=1,
                node="extract_node",
                title="Trích xuất ngữ nghĩa (Neural)",
                status="error",
                duration_ms=extract_ms,
                used=f"{model_name} (Structured Output)",
                did="Gọi LLM Structured Output trích xuất yêu cầu tiếng Việt",
                found=f"Lỗi xử lý: {friendly_err}",
            ),
        )
        for s_num, s_node, s_title in (
            (2, "resolve_entities_node", "Đối chiếu danh bạ SQLite"),
            (3, "solve_schedule_node", "Bộ giải CP-SAT & Điều phối"),
            (4, "hitl_gate", "Cổng xác nhận HITL & Lưu SQLite"),
        ):
            _upsert_trace_step(
                debug_info,
                _make_trace_step(
                    step=s_num,
                    node=s_node,
                    title=s_title,
                    status="skipped",
                    duration_ms=0.0,
                    used="Không kích hoạt",
                    did="Bỏ qua do Bước 1 gặp lỗi",
                    found="Không có dữ liệu đầu vào",
                    skip_reason="Bỏ qua vì Bước 1 (LLM) phát sinh ngoại lệ.",
                ),
            )
        return {
            "last_error": raw_err,
            "assistant_response": friendly_err,
            "debug_info": debug_info,
        }


def resolve_entities_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 2: Đối chiếu tên nhân sự/phòng ban với SQLite và kiểm tra trường bị thiếu."""
    if state.get("last_error"):
        return {}

    t0 = time.perf_counter()
    debug_info = dict(state.get("debug_info") or {})
    draft = dict(state.get("draft_request") or {})
    intent = draft.get("intent", "chat")
    mentions = draft.get("participant_mentions") or []

    # Với các nhánh không cần đối chiếu nhân sự SQLite -> ghi nhận rõ trạng thái `skipped`
    if intent in ("chat", "abort"):
        reason = (
            "Ý định là trò chuyện chung (intent='chat'), không cần truy vấn danh bạ SQLite."
            if intent == "chat"
            else "Người dùng yêu cầu dừng/hủy bản nháp (intent='abort'), không cần đối chiếu danh bạ."
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=2,
                node="resolve_entities_node",
                title="Đối chiếu danh bạ SQLite",
                status="skipped",
                duration_ms=0.0,
                used="Không kích hoạt",
                did="Không truy vấn bảng employees",
                found="Không có nhân sự cần đối chiếu",
                skip_reason=reason,
            ),
        )
        return {
            "resolved_employees": [],
            "ambiguous_mentions": [],
            "not_found_mentions": [],
            "vague_mentions": [],
            "missing_fields": [],
            "debug_info": debug_info,
        }

    if intent in ("reschedule", "cancel", "query") and not mentions:
        reason_map = {
            "reschedule": "Dời cuộc họp đã có theo #ID/từ khóa, giữ nguyên danh sách thành phần cũ.",
            "cancel": "Hủy cuộc họp đã có theo #ID/từ khóa, không cần đối chiếu danh bạ nhân sự.",
            "query": "Tra cứu lịch chung theo khoảng ngày, không lọc theo nhân sự cụ thể.",
        }
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=2,
                node="resolve_entities_node",
                title="Đối chiếu danh bạ SQLite",
                status="skipped",
                duration_ms=0.0,
                used="Không kích hoạt",
                did="Không có cụm tên nhân sự cần phân giải",
                found="Chuyển thẳng sang bước tra cứu/điều phối lịch họp",
                skip_reason=reason_map[intent],
            ),
        )
        return {
            "resolved_employees": [],
            "ambiguous_mentions": [],
            "not_found_mentions": [],
            "vague_mentions": [],
            "missing_fields": [],
            "debug_info": debug_info,
        }

    repo = _get_repo()
    resolved_map: Dict[int, Dict[str, Any]] = {}
    ambiguous: List[Dict[str, Any]] = []
    not_found: List[str] = []
    vague: List[str] = []

    for mention in mentions:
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

    resolve_ms = round((time.perf_counter() - t0) * 1000, 2)
    resolved_list = list(resolved_map.values())

    found_parts: List[str] = []
    if resolved_list:
        preview_names = ", ".join(e["full_name"] for e in resolved_list[:4])
        suffix = f" (+{len(resolved_list) - 4} người)" if len(resolved_list) > 4 else ""
        found_parts.append(f"Khớp {len(resolved_list)} nhân sự: {preview_names}{suffix}")
    if ambiguous:
        amb_labels = ", ".join(
            f"'{a['mention']}' ({len(a['candidates'])} ứng viên)" for a in ambiguous
        )
        found_parts.append(f"Trùng tên cần làm rõ: {amb_labels}")
    if vague:
        found_parts.append(f"Cụm mơ hồ bị chặn: {', '.join(vague)}")
    if not_found:
        found_parts.append(f"Không tìm thấy: {', '.join(not_found)}")
    if missing_fields:
        found_parts.append(f"Thiếu trường: {', '.join(missing_fields)}")
    if not found_parts:
        found_parts.append("Đủ điều kiện đầu vào để tiếp tục.")

    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=2,
            node="resolve_entities_node",
            title="Đối chiếu danh bạ SQLite",
            status="done",
            duration_ms=resolve_ms,
            used="SchedulerRepository.resolve_mention() (SQLite)",
            did=f"Đối chiếu {len(mentions)} cụm tên/phòng ban với bảng employees và kiểm tra trường bắt buộc",
            found=" | ".join(found_parts),
        ),
    )

    return {
        "resolved_employees": resolved_list,
        "ambiguous_mentions": ambiguous,
        "not_found_mentions": not_found,
        "vague_mentions": vague,
        "missing_fields": missing_fields,
        "debug_info": debug_info,
    }


def ask_clarification_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 3: Tạo câu hỏi làm rõ ngắn gọn, linh hoạt theo ý định (tra cứu vs đặt lịch)."""
    debug_info = dict(state.get("debug_info") or {})
    draft = dict(state.get("draft_request") or {})
    draft["awaiting_followup"] = True
    intent = draft.get("intent", "create")

    if intent == "query":
        header = "Để tôi tra cứu lịch chính xác, bạn vui lòng xác nhận thêm giúp:"
        action_verb = "xem lịch của"
    else:
        header = "Để tôi xếp lịch chính xác, bạn vui lòng xác nhận thêm giúp:"
        action_verb = "mời"

    lines = [header]
    reasons: List[str] = []

    for amb in state.get("ambiguous_mentions") or []:
        cand_text = " hay ".join(
            f"**{c['full_name']}** ({c['department']} - {c['role_title']})"
            for c in amb["candidates"]
        )
        lines.append(f"- Với tên **\"{amb['mention']}\"**, bạn muốn {action_verb} {cand_text}?")
        reasons.append(f"trùng tên '{amb['mention']}'")

    for vm in state.get("vague_mentions") or []:
        lines.append(
            f"- Hệ thống không hỗ trợ chọn nhân sự mơ hồ (**\"{vm}\"**). "
            "Bạn vui lòng nêu rõ tên nhân sự, chức danh hoặc phòng ban cụ thể (VD: *anh Đức Anh*, *team Dev*, *phòng Kinh doanh*)."
        )
        reasons.append(f"cụm mơ hồ '{vm}'")

    for nf in state.get("not_found_mentions") or []:
        lines.append(
            f"- Tôi chưa tìm thấy nhân sự hoặc nhóm **\"{nf}\"** trong danh bạ doanh nghiệp, bạn kiểm tra lại tên giúp tôi nhé."
        )
        reasons.append(f"không thấy '{nf}'")

    missing = state.get("missing_fields") or []
    if missing:
        lines.append(f"- Thông tin còn thiếu: **{', '.join(missing)}**.")
        reasons.append(f"thiếu {', '.join(missing)}")

    reason_text = ", ".join(reasons) if reasons else "cần bổ sung thông tin"
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=3,
            node="ask_clarification_node",
            title="Bộ giải CP-SAT & Điều phối",
            status="skipped",
            duration_ms=0.0,
            used="ask_clarification_node (không gọi OR-Tools CP-SAT)",
            did="Tạo câu hỏi làm rõ thông tin còn thiếu/mơ hồ cho người dùng",
            found=f"Yêu cầu xác nhận lại: {reason_text}",
            skip_reason=f"Chưa đủ thông tin xác định ({reason_text}), chưa gọi bộ giải tối ưu.",
        ),
    )
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=4,
            node="hitl_gate",
            title="Cổng xác nhận HITL & Lưu SQLite",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Chưa tạo pending_action",
            found="Đang chờ người dùng trả lời làm rõ",
            skip_reason="Đang ở bước hỏi làm rõ, chưa có phương án ghi CSDL.",
        ),
    )

    lines.append("\n*(Gõ **\"thôi\"** hoặc **\"dừng lại\"** nếu bạn muốn hủy yêu cầu hiện tại.)*")
    return {
        "draft_request": draft,
        "assistant_response": "\n".join(lines),
        "debug_info": debug_info,
    }


def abort_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút dừng ngang chuỗi hội thoại làm rõ và xóa bản nháp hiện tại."""
    debug_info = dict(state.get("debug_info") or {})
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=3,
            node="abort_node",
            title="Bộ giải CP-SAT & Điều phối",
            status="skipped",
            duration_ms=0.0,
            used="abort_node",
            did="Xóa bản nháp yêu cầu và trạng thái hỏi làm rõ",
            found="Phiên xử lý đã được đặt lại sạch",
            skip_reason="Người dùng yêu cầu dừng (intent='abort'), không gọi bộ giải CP-SAT.",
        ),
    )
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=4,
            node="hitl_gate",
            title="Cổng xác nhận HITL & Lưu SQLite",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Không ghi thay đổi xuống SQLite",
            found="CSDL giữ nguyên",
            skip_reason="Phiên đã dừng theo yêu cầu người dùng.",
        ),
    )
    return {
        "draft_request": None,
        "pending_action": None,
        "suggested_alternatives": [],
        "ambiguous_mentions": [],
        "not_found_mentions": [],
        "vague_mentions": [],
        "missing_fields": [],
        "action_cancelled": False,
        "assistant_response": "Đã dừng và xóa bản nháp yêu cầu hiện tại. Bạn có thể nhập yêu cầu mới bất cứ lúc nào.",
        "debug_info": debug_info,
    }


def query_db_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4a: Tra cứu lịch họp hiện có trong SQLite (hiển thị kèm mã định danh #ID)."""
    t0 = time.perf_counter()
    debug_info = dict(state.get("debug_info") or {})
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

    query_ms = round((time.perf_counter() - t0) * 1000, 2)
    scope = f"ngày {_format_date_vn(target_date)}" if target_date else "tuần này (15/03 – 19/03/2027)"
    who = f" của {', '.join(e['full_name'] for e in resolved)}" if resolved else ""

    if target_date:
        debug_info["affected_date"] = target_date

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

    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=3,
            node="query_db_node",
            title="Tra cứu lịch SQLite",
            status="done",
            duration_ms=query_ms,
            used="SchedulerRepository.get_meetings_in_range()",
            did=f"Truy vấn lịch họp đang hoạt động trong {scope}{who}",
            found=f"Tìm thấy {len(meetings)} cuộc họp khớp điều kiện.",
        ),
    )
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=4,
            node="hitl_gate",
            title="Cổng xác nhận HITL & Lưu SQLite",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Thao tác chỉ đọc dữ liệu",
            found="Không thay đổi CSDL SQLite",
            skip_reason="Ý định là tra cứu (intent='query'), không ghi thay đổi xuống CSDL.",
        ),
    )

    return {
        "assistant_response": msg,
        "draft_request": None,
        "suggested_alternatives": [],
        "debug_info": debug_info,
    }


def solve_schedule_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4b: Gọi bộ giải tối ưu Google OR-Tools CP-SAT để tìm lịch mới không xung đột."""
    repo = _get_repo()
    draft = dict(state.get("draft_request") or {})
    resolved = state.get("resolved_employees") or []

    target_date = draft["target_date"]
    existing_meetings = repo.get_meetings_in_range(target_date)
    rooms = repo.get_all_rooms()

    organizer = max(resolved, key=lambda e: e["seniority_level"])
    title = draft.get("title") or f"Cuộc họp với {', '.join(e['short_name'] for e in resolved[:3])}"
    effective_priority = resolve_effective_priority(draft.get("priority"), resolved)

    spec = {
        "title": title,
        "organizer_id": organizer["id"],
        "participant_ids": [e["id"] for e in resolved],
        "duration_minutes": int(draft["duration_minutes"]),
        "priority": effective_priority,
        "window_start": draft.get("window_start"),
        "window_end": draft.get("window_end"),
        "require_projector": bool(draft.get("require_projector")),
        "require_video_conf": bool(draft.get("require_video_conf")),
    }

    debug_info = dict(state.get("debug_info") or {})
    debug_info["effective_priority"] = effective_priority
    debug_info["affected_date"] = target_date

    # Nhánh 1: Người dùng đang hỏi thêm các khung giờ trống khác trong cùng ngày (kể cả sau đề xuất bình thường)
    if draft.get("request_alternatives"):
        t_alt = time.perf_counter()
        exclude_slots: List[int] = []
        last_start = draft.get("last_proposed_start")
        if last_start:
            exclude_slots.append(hhmm_to_slot(last_start, round_up=False))

        alts = _find_same_day_alternatives(
            target_date=target_date,
            existing_meetings=existing_meetings,
            rooms=rooms,
            new_meeting_spec=spec,
            anchor_iso=DEMO_ANCHOR_DATETIME,
            max_alternatives=3,
            exclude_start_slots=exclude_slots,
        )
        alt_ms = round((time.perf_counter() - t_alt) * 1000, 2)
        debug_info["solver_status"] = "ALTERNATIVES" if alts else "NO_ALTERNATIVES"
        debug_info["solve_time_ms"] = alt_ms

        draft["request_alternatives"] = False
        draft["awaiting_followup"] = True
        draft["suggested_alternatives"] = alts

        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="solve_schedule_node",
                title="Bộ giải CP-SAT & Điều phối",
                status="done" if alts else "infeasible",
                duration_ms=alt_ms,
                used="Google OR-Tools CP-SAT (_find_same_day_alternatives)",
                did=f"Tìm tối đa 3 khung giờ trống khác trong ngày {_format_date_vn(target_date)}",
                found=(
                    f"Tìm thấy {len(alts)} khung giờ thay thế: "
                    + ", ".join(a["label"] for a in alts)
                    if alts
                    else f"Không còn khung giờ trống nào khác trong ngày {_format_date_vn(target_date)}."
                ),
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="skipped",
                duration_ms=0.0,
                used="Không kích hoạt",
                did="Đang liệt kê danh sách gợi ý để người dùng chọn",
                found="Chưa chốt khung giờ để lưu DB",
                skip_reason="Người dùng đang xem thêm phương án thay thế, chưa chốt lưu SQLite.",
            ),
        )

        if alts:
            lines = _format_alternatives_lines(
                alts,
                f"Dưới đây là các khung giờ trống khả dụng khác trong ngày **{_format_date_vn(target_date)}** (0% xung đột):",
            )
            return {
                "draft_request": draft,
                "suggested_alternatives": alts,
                "pending_action": None,
                "assistant_response": "\n".join(lines),
                "debug_info": debug_info,
            }

        return {
            "draft_request": draft,
            "suggested_alternatives": [],
            "pending_action": None,
            "assistant_response": (
                f"Ngoài khung giờ đã đề xuất, trong ngày **{_format_date_vn(target_date)}** "
                "không còn khung giờ trống nào khác đáp ứng đủ thành phần và phòng họp. "
                "Bạn muốn giữ khung giờ trước đó hay đổi sang ngày khác?"
            ),
            "debug_info": debug_info,
        }

    # Nhánh 2: Giải bài toán tối ưu CP-SAT
    solver_res = solve_schedule(
        target_date=target_date,
        existing_meetings=existing_meetings,
        rooms=rooms,
        new_meeting_spec=spec,
        allow_reschedule=True,
    )

    debug_info["solver_status"] = solver_res["status"]
    debug_info["solve_time_ms"] = solver_res["solve_time_ms"]

    if solver_res["status"] in ("OPTIMAL", "FEASIBLE"):
        nm = solver_res["new_meeting"]
        moved = solver_res["rescheduled_meetings"]
        emp_names = ", ".join(e["full_name"] for e in resolved)

        draft["last_proposed_start"] = _format_hhmm(nm["start_time"])
        draft["awaiting_followup"] = True
        draft["suggested_alternatives"] = []
        debug_info["affected_date"] = nm["start_time"][:10]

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

        moved_summary = (
            f"; điều phối dời {len(moved)} lịch ("
            + ", ".join(
                f"#{it['id']} -> {_format_hhmm(it['new_start_time'])}–{_format_hhmm(it['new_end_time'])}"
                for it in moved
            )
            + ")"
            if moved
            else "; không cần dời lịch nào"
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="solve_schedule_node",
                title="Bộ giải CP-SAT & Điều phối",
                status="done",
                duration_ms=solver_res["solve_time_ms"],
                used="Google OR-Tools CP-SAT (solve_schedule)",
                did=(
                    f"Tối ưu khung giờ & phòng họp ngày {_format_date_vn(target_date)} "
                    f"cho {len(resolved)} nhân sự (priority={effective_priority}, đối chiếu {len(existing_meetings)} lịch hiện có)"
                ),
                found=(
                    f"{solver_res['status']}: {_format_hhmm(nm['start_time'])}–{_format_hhmm(nm['end_time'])} "
                    f"tại {nm['room_name']}{moved_summary}"
                ),
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="paused",
                duration_ms=0.0,
                used="LangGraph interrupt_before=['commit_db_node']",
                did="Tạm dừng trước khi ghi SQLite và tạo bản xem trước trực quan Visual HITL",
                found=(
                    f"Chờ xác nhận tạo lịch '{nm['title']}' ({_format_hhmm(nm['start_time'])}–{_format_hhmm(nm['end_time'])}, {nm['room_name']})"
                ),
            ),
        )

        pending_action = {
            "type": "create",
            "new_meeting": nm,
            "rescheduled_meetings": moved,
            "participant_names": emp_names,
            "solve_time_ms": solver_res["solve_time_ms"],
        }
        return {
            "draft_request": draft,
            "suggested_alternatives": [],
            "solver_result": solver_res,
            "pending_action": pending_action,
            "assistant_response": "\n".join(lines),
            "debug_info": debug_info,
        }

    # Trường hợp vô nghiệm (INFEASIBLE)
    alts = solver_res.get("alternatives") or []
    draft["awaiting_followup"] = True
    draft["suggested_alternatives"] = alts

    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=3,
            node="solve_schedule_node",
            title="Bộ giải CP-SAT & Điều phối",
            status="infeasible",
            duration_ms=solver_res["solve_time_ms"],
            used="Google OR-Tools CP-SAT (solve_schedule + _find_same_day_alternatives)",
            did=f"Kiểm tra ràng buộc cứng ngày {_format_date_vn(target_date)} và tìm khung giờ thay thế",
            found=(
                f"INFEASIBLE: {solver_res['reason']} | "
                f"Đã tìm thấy {len(alts)} khung giờ gợi ý thay thế."
            ),
        ),
    )
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=4,
            node="hitl_gate",
            title="Cổng xác nhận HITL & Lưu SQLite",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Không tạo pending_action do phương án vô nghiệm",
            found="CSDL SQLite giữ nguyên",
            skip_reason="Bài toán vô nghiệm (INFEASIBLE), không kích hoạt cổng ghi dữ liệu.",
        ),
    )

    lines = [f"Không thể xếp lịch như yêu cầu: {solver_res['reason']}"]
    if alts:
        lines.extend(
            _format_alternatives_lines(
                alts,
                f"Gợi ý các khung giờ trống khả dụng khác trong ngày **{_format_date_vn(target_date)}**:",
            )
        )

    return {
        "draft_request": draft,
        "suggested_alternatives": alts,
        "solver_result": solver_res,
        "pending_action": None,
        "assistant_response": "\n".join(lines),
        "debug_info": debug_info,
    }


def prepare_reschedule_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4c: Dời trực tiếp một cuộc họp đã có (UPDATE theo #ID cũ, không tạo trùng lặp)."""
    t0 = time.perf_counter()
    debug_info = dict(state.get("debug_info") or {})
    repo = _get_repo()
    draft = dict(state.get("draft_request") or {})
    meeting_id = draft.get("meeting_id")
    keyword = (draft.get("meeting_keyword") or draft.get("title") or "").strip()

    # Tìm cuộc họp cần dời trên toàn lịch (không giới hạn theo ngày mới)
    matched = repo.find_meetings(meeting_id=meeting_id, keyword=keyword)

    if not matched:
        lookup_ms = round((time.perf_counter() - t0) * 1000, 2)
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="prepare_reschedule_node",
                title="Bộ giải CP-SAT & Dời lịch",
                status="infeasible",
                duration_ms=lookup_ms,
                used="SchedulerRepository.find_meetings()",
                did="Tra cứu cuộc họp cần dời theo mã #ID hoặc từ khóa",
                found="Không tìm thấy cuộc họp nào khớp yêu cầu.",
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="skipped",
                duration_ms=0.0,
                used="Không kích hoạt",
                did="Không có cuộc họp hợp lệ để dời",
                found="CSDL giữ nguyên",
                skip_reason="Không tìm thấy cuộc họp cần dời.",
            ),
        )
        return {
            "pending_action": None,
            "assistant_response": (
                "Tôi không tìm thấy cuộc họp nào khớp yêu cầu để dời lịch. "
                "Bạn vui lòng nêu rõ **mã cuộc họp (VD: #11)** hoặc **tên cuộc họp** cụ thể nhé."
            ),
            "debug_info": debug_info,
        }

    if len(matched) > 1:
        lookup_ms = round((time.perf_counter() - t0) * 1000, 2)
        opts = "\n".join(
            f"- **[#{m['id']}]** {m['title']} ({_format_date_vn(m['start_time'])} {_format_hhmm(m['start_time'])}–{_format_hhmm(m['end_time'])}, {m['room_name']})"
            for m in matched
        )
        draft["awaiting_followup"] = True
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="prepare_reschedule_node",
                title="Bộ giải CP-SAT & Dời lịch",
                status="done",
                duration_ms=lookup_ms,
                used="SchedulerRepository.find_meetings()",
                did="Tra cứu cuộc họp cần dời theo từ khóa",
                found=f"Tìm thấy {len(matched)} cuộc họp khớp từ khóa — yêu cầu người dùng chọn rõ mã #ID.",
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="skipped",
                duration_ms=0.0,
                used="Không kích hoạt",
                did="Chờ người dùng chọn rõ 1 cuộc họp",
                found="CSDL giữ nguyên",
                skip_reason="Nhiều cuộc họp trùng từ khóa, chưa xác định đích danh #ID.",
            ),
        )
        return {
            "draft_request": draft,
            "pending_action": None,
            "assistant_response": f"Có nhiều cuộc họp khớp từ khóa, bạn muốn dời cuộc họp nào (nhập mã `#ID` hoặc tên cụ thể)?\n{opts}",
            "debug_info": debug_info,
        }

    old_m = matched[0]
    draft["meeting_id"] = old_m["id"]
    draft["source_meeting_date"] = old_m["start_time"][:10]
    debug_info["source_date"] = old_m["start_time"][:10]

    # Chặn dời lịch cố định (is_locked = 1)
    if old_m.get("is_locked"):
        lookup_ms = round((time.perf_counter() - t0) * 1000, 2)
        debug_info["affected_date"] = old_m["start_time"][:10]
        debug_info["solver_status"] = "LOCKED_BLOCKED"
        debug_info["solve_time_ms"] = lookup_ms
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="prepare_reschedule_node",
                title="Bộ giải CP-SAT & Dời lịch",
                status="infeasible",
                duration_ms=lookup_ms,
                used="SchedulerRepository.find_meetings() + Kiểm tra khóa is_locked",
                did=f"Kiểm tra điều kiện dời lịch cho cuộc họp #{old_m['id']} ({old_m['title']})",
                found=f"Bị chặn: lịch #{old_m['id']} đang được khóa bảo vệ (is_locked = 1).",
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="skipped",
                duration_ms=0.0,
                used="Không kích hoạt",
                did="Chặn thao tác dời lịch cố định",
                found="CSDL giữ nguyên",
                skip_reason="Cuộc họp có is_locked = 1, tuyệt đối không cho phép dời.",
            ),
        )
        return {
            "pending_action": None,
            "draft_request": None,
            "suggested_alternatives": [],
            "assistant_response": (
                f"⚠️ **Không thể dời lịch cố định 🔒 [#{old_m['id']}] {old_m['title']}** "
                f"({_format_hhmm(old_m['start_time'])}–{_format_hhmm(old_m['end_time'])}, ngày {_format_date_vn(old_m['start_time'])}).\n"
                "Cuộc họp này đã được khóa bảo vệ (`is_locked = 1`)."
            ),
            "debug_info": debug_info,
        }

    new_date = draft.get("target_date") or old_m["start_time"][:10]
    new_win_s = draft.get("window_start")
    new_win_e = draft.get("window_end")
    debug_info["affected_date"] = new_date

    # Nếu người dùng chưa nêu cả ngày mới lẫn khung giờ mới (và cũng không hỏi gợi ý giờ khác)
    if (
        not draft.get("target_date")
        and not new_win_s
        and not new_win_e
        and not draft.get("request_alternatives")
    ):
        lookup_ms = round((time.perf_counter() - t0) * 1000, 2)
        draft["awaiting_followup"] = True
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="prepare_reschedule_node",
                title="Bộ giải CP-SAT & Dời lịch",
                status="done",
                duration_ms=lookup_ms,
                used="SchedulerRepository.find_meetings()",
                did=f"Tìm thấy cuộc họp #{old_m['id']} và kiểm tra thông tin ngày/giờ mới",
                found=f"Khớp #{old_m['id']} '{old_m['title']}', nhưng chưa có ngày/giờ mới để chạy CP-SAT.",
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="skipped",
                duration_ms=0.0,
                used="Không kích hoạt",
                did="Hỏi người dùng ngày và khung giờ mới",
                found="CSDL giữ nguyên",
                skip_reason="Chưa có ngày/giờ đích để đề xuất dời lịch.",
            ),
        )
        return {
            "draft_request": draft,
            "pending_action": None,
            "assistant_response": (
                f"Tôi đã tìm thấy cuộc họp **[#{old_m['id']}] {old_m['title']}** "
                f"(hiện tại: {_format_hhmm(old_m['start_time'])}–{_format_hhmm(old_m['end_time'])}, ngày {_format_date_vn(old_m['start_time'])}).\n"
                "Bạn muốn dời sang **ngày và khung giờ nào**?"
            ),
            "debug_info": debug_info,
        }

    old_duration = _duration_minutes_from_iso(old_m["start_time"], old_m["end_time"])
    duration_minutes = int(draft["duration_minutes"]) if draft.get("duration_minutes") else old_duration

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

    # Nếu người dùng hỏi thêm khung giờ khác trong ngày khi đang dời lịch
    if draft.get("request_alternatives"):
        t_alt = time.perf_counter()
        exclude_slots: List[int] = []
        if draft.get("last_proposed_start"):
            exclude_slots.append(hhmm_to_slot(draft["last_proposed_start"], round_up=False))
        if new_date == old_m["start_time"][:10]:
            exclude_slots.append(hhmm_to_slot(_format_hhmm(old_m["start_time"]), round_up=False))

        alts = _find_same_day_alternatives(
            target_date=new_date,
            existing_meetings=existing_on_new_date,
            rooms=rooms,
            new_meeting_spec=spec,
            anchor_iso=DEMO_ANCHOR_DATETIME,
            max_alternatives=3,
            exclude_start_slots=exclude_slots,
        )
        alt_ms = round((time.perf_counter() - t_alt) * 1000, 2)
        debug_info["solver_status"] = "ALTERNATIVES" if alts else "NO_ALTERNATIVES"
        debug_info["solve_time_ms"] = alt_ms

        draft["request_alternatives"] = False
        draft["awaiting_followup"] = True
        draft["suggested_alternatives"] = alts

        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="prepare_reschedule_node",
                title="Bộ giải CP-SAT & Dời lịch",
                status="done" if alts else "infeasible",
                duration_ms=alt_ms,
                used="Google OR-Tools CP-SAT (_find_same_day_alternatives)",
                did=f"Tìm khung giờ trống khác ngày {_format_date_vn(new_date)} để dời lịch #{old_m['id']}",
                found=(
                    f"Tìm thấy {len(alts)} khung giờ thay thế cho #{old_m['id']}"
                    if alts
                    else f"Không còn khung giờ trống nào khác ngày {_format_date_vn(new_date)}."
                ),
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="skipped",
                duration_ms=0.0,
                used="Không kích hoạt",
                did="Liệt kê phương án thay thế để người dùng chọn",
                found="Chưa chốt giờ dời lịch",
                skip_reason="Đang chờ người dùng chọn phương án thay thế.",
            ),
        )

        if alts:
            lines = _format_alternatives_lines(
                alts,
                f"Các khung giờ trống khả dụng khác để dời **[#{old_m['id']}] {old_m['title']}** trong ngày **{_format_date_vn(new_date)}**:",
            )
            return {
                "draft_request": draft,
                "suggested_alternatives": alts,
                "pending_action": None,
                "assistant_response": "\n".join(lines),
                "debug_info": debug_info,
            }

        return {
            "draft_request": draft,
            "suggested_alternatives": [],
            "pending_action": None,
            "assistant_response": (
                f"Không còn khung giờ trống nào khác trong ngày **{_format_date_vn(new_date)}** "
                f"cho cuộc họp **[#{old_m['id']}] {old_m['title']}**. Bạn muốn chọn ngày khác không?"
            ),
            "debug_info": debug_info,
        }

    solver_res = solve_schedule(
        target_date=new_date,
        existing_meetings=existing_on_new_date,
        rooms=rooms,
        new_meeting_spec=spec,
        allow_reschedule=True,
    )

    debug_info["solver_status"] = solver_res["status"]
    debug_info["solve_time_ms"] = solver_res["solve_time_ms"]

    if solver_res["status"] in ("OPTIMAL", "FEASIBLE"):
        nm = solver_res["new_meeting"]
        displaced = solver_res["rescheduled_meetings"]
        draft["last_proposed_start"] = _format_hhmm(nm["start_time"])
        draft["awaiting_followup"] = True
        draft["suggested_alternatives"] = []
        debug_info["affected_date"] = nm["start_time"][:10]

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

        disp_note = f"; điều phối thêm {len(displaced)} lịch" if displaced else ""
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="prepare_reschedule_node",
                title="Bộ giải CP-SAT & Dời lịch",
                status="done",
                duration_ms=solver_res["solve_time_ms"],
                used="SchedulerRepository.find_meetings() + Google OR-Tools CP-SAT (solve_schedule)",
                did=(
                    f"Tối ưu khung giờ mới ngày {_format_date_vn(new_date)} cho lịch #{old_m['id']} "
                    f"(bảo toàn thiết bị phòng: máy chiếu={req_projector}, video={req_video_conf})"
                ),
                found=(
                    f"{solver_res['status']}: dời #{old_m['id']} sang "
                    f"{_format_hhmm(nm['start_time'])}–{_format_hhmm(nm['end_time'])} ngày {_format_date_vn(nm['start_time'])} ({nm['room_name']}){disp_note}"
                ),
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="paused",
                duration_ms=0.0,
                used="LangGraph interrupt_before=['commit_db_node']",
                did="Tạm dừng trước khi UPDATE SQLite và tạo bản xem trước Visual HITL",
                found=(
                    f"Chờ xác nhận dời #{old_m['id']} sang {_format_hhmm(nm['start_time'])}–{_format_hhmm(nm['end_time'])} ({_format_date_vn(nm['start_time'])})"
                ),
            ),
        )

        pending_action = {
            "type": "reschedule",
            "target_meeting": target_move,
            "rescheduled_meetings": displaced,
            "solve_time_ms": solver_res["solve_time_ms"],
        }
        return {
            "draft_request": draft,
            "suggested_alternatives": [],
            "solver_result": solver_res,
            "pending_action": pending_action,
            "assistant_response": "\n".join(lines),
            "debug_info": debug_info,
        }

    # Vô nghiệm khi dời lịch
    alts = solver_res.get("alternatives") or []
    draft["awaiting_followup"] = True
    draft["suggested_alternatives"] = alts

    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=3,
            node="prepare_reschedule_node",
            title="Bộ giải CP-SAT & Dời lịch",
            status="infeasible",
            duration_ms=solver_res["solve_time_ms"],
            used="Google OR-Tools CP-SAT (solve_schedule + _find_same_day_alternatives)",
            did=f"Tìm khung giờ mới cho lịch #{old_m['id']} trong ngày {_format_date_vn(new_date)}",
            found=f"INFEASIBLE: {solver_res['reason']} | Gợi ý thay thế: {len(alts)} khung giờ.",
        ),
    )
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=4,
            node="hitl_gate",
            title="Cổng xác nhận HITL & Lưu SQLite",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Không tạo pending_action do vô nghiệm",
            found="CSDL giữ nguyên",
            skip_reason="Phương án dời lịch vô nghiệm (INFEASIBLE).",
        ),
    )

    lines = [f"Không thể dời cuộc họp **[#{old_m['id']}] {old_m['title']}** như yêu cầu: {solver_res['reason']}"]
    if alts:
        lines.extend(
            _format_alternatives_lines(
                alts,
                f"Gợi ý các khung giờ trống khả dụng khác trong ngày **{_format_date_vn(new_date)}**:",
            )
        )

    return {
        "draft_request": draft,
        "suggested_alternatives": alts,
        "solver_result": solver_res,
        "pending_action": None,
        "assistant_response": "\n".join(lines),
        "debug_info": debug_info,
    }


def prepare_cancel_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4d: Tìm cuộc họp cần hủy theo #ID hoặc từ khóa mờ, chặn lịch cố định và tạo xác nhận HITL."""
    t0 = time.perf_counter()
    debug_info = dict(state.get("debug_info") or {})
    repo = _get_repo()
    draft = dict(state.get("draft_request") or {})
    meeting_id = draft.get("meeting_id")
    target_date = None if meeting_id is not None else draft.get("target_date")
    keyword = (draft.get("meeting_keyword") or draft.get("title") or "").strip()

    matched = repo.find_meetings(meeting_id=meeting_id, keyword=keyword, target_date=target_date)
    lookup_ms = round((time.perf_counter() - t0) * 1000, 2)

    if len(matched) == 1:
        m = matched[0]
        debug_info["affected_date"] = m["start_time"][:10]
        if m.get("is_locked"):
            debug_info["solver_status"] = "LOCKED_BLOCKED"
            debug_info["solve_time_ms"] = lookup_ms
            _upsert_trace_step(
                debug_info,
                _make_trace_step(
                    step=3,
                    node="prepare_cancel_node",
                    title="Kiểm tra & Chuẩn bị hủy lịch",
                    status="infeasible",
                    duration_ms=lookup_ms,
                    used="SchedulerRepository.find_meetings() + Kiểm tra khóa is_locked",
                    did=f"Tra cứu lịch #{m['id']} và kiểm tra ràng buộc bảo vệ is_locked",
                    found=f"Bị chặn: lịch #{m['id']} '{m['title']}' là lịch cố định (is_locked = 1).",
                ),
            )
            _upsert_trace_step(
                debug_info,
                _make_trace_step(
                    step=4,
                    node="hitl_gate",
                    title="Cổng xác nhận HITL & Lưu SQLite",
                    status="skipped",
                    duration_ms=0.0,
                    used="Không kích hoạt",
                    did="Chặn hủy lịch cố định",
                    found="CSDL giữ nguyên",
                    skip_reason="Lịch cố định (is_locked = 1) không cho phép hủy qua trợ lý.",
                ),
            )
            return {
                "pending_action": None,
                "draft_request": None,
                "suggested_alternatives": [],
                "assistant_response": (
                    f"⚠️ **Không thể hủy cuộc họp cố định 🔒 [#{m['id']}] {m['title']}** "
                    f"({_format_hhmm(m['start_time'])}–{_format_hhmm(m['end_time'])}, ngày {_format_date_vn(m['start_time'])}, {m['room_name']}).\n"
                    "Lịch này đang được khóa bảo vệ (`is_locked = 1`), không cho phép hủy qua trợ lý."
                ),
                "debug_info": debug_info,
            }

        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="prepare_cancel_node",
                title="Kiểm tra & Chuẩn bị hủy lịch",
                status="done",
                duration_ms=lookup_ms,
                used="SchedulerRepository.find_meetings()",
                did="Tra cứu cuộc họp cần hủy & kiểm tra cờ bảo vệ is_locked",
                found=(
                    f"Khớp #{m['id']} '{m['title']}' ({_format_hhmm(m['start_time'])}–{_format_hhmm(m['end_time'])}, "
                    f"ngày {_format_date_vn(m['start_time'])}, {m['room_name']}) — hợp lệ để hủy."
                ),
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="paused",
                duration_ms=0.0,
                used="LangGraph interrupt_before=['commit_db_node']",
                did="Tạm dừng trước khi hủy cuộc họp trong SQLite và tạo bản xem trước Visual HITL",
                found=f"Chờ xác nhận hủy lịch #{m['id']} '{m['title']}'",
            ),
        )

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
            "debug_info": debug_info,
        }

    if len(matched) > 1:
        opts = "\n".join(
            f"- **[#{m['id']}]** {m['title']} ({_format_date_vn(m['start_time'])} {_format_hhmm(m['start_time'])}–{_format_hhmm(m['end_time'])}, {m['room_name']})"
            for m in matched
        )
        draft["awaiting_followup"] = True
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=3,
                node="prepare_cancel_node",
                title="Kiểm tra & Chuẩn bị hủy lịch",
                status="done",
                duration_ms=lookup_ms,
                used="SchedulerRepository.find_meetings()",
                did="Tra cứu cuộc họp cần hủy theo từ khóa mờ",
                found=f"Tìm thấy {len(matched)} cuộc họp khớp từ khóa — yêu cầu người dùng chọn rõ #ID.",
            ),
        )
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="hitl_gate",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="skipped",
                duration_ms=0.0,
                used="Không kích hoạt",
                did="Chờ người dùng chọn rõ cuộc họp cần hủy",
                found="CSDL giữ nguyên",
                skip_reason="Có nhiều cuộc họp trùng từ khóa, chưa xác định 1 mã #ID duy nhất.",
            ),
        )
        return {
            "draft_request": draft,
            "pending_action": None,
            "assistant_response": f"Có nhiều cuộc họp khớp từ khóa, bạn muốn hủy cuộc họp nào (nhập mã `#ID` hoặc tên cụ thể)?\n{opts}",
            "debug_info": debug_info,
        }

    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=3,
            node="prepare_cancel_node",
            title="Kiểm tra & Chuẩn bị hủy lịch",
            status="infeasible",
            duration_ms=lookup_ms,
            used="SchedulerRepository.find_meetings()",
            did="Tra cứu cuộc họp cần hủy trong SQLite",
            found="Không tìm thấy cuộc họp nào khớp yêu cầu.",
        ),
    )
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=4,
            node="hitl_gate",
            title="Cổng xác nhận HITL & Lưu SQLite",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Không có cuộc họp để hủy",
            found="CSDL giữ nguyên",
            skip_reason="Không tìm thấy cuộc họp khớp yêu cầu trong SQLite.",
        ),
    )

    return {
        "pending_action": None,
        "draft_request": None,
        "suggested_alternatives": [],
        "assistant_response": "Tôi không tìm thấy cuộc họp nào khớp yêu cầu để hủy. Bạn vui lòng nêu rõ mã `#ID`, tên cuộc họp hoặc ngày họp nhé.",
        "debug_info": debug_info,
    }


def chat_fallback_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 4e: Trả lời các câu chào hỏi hoặc hỏi về khả năng của trợ lý (5 nhóm chức năng)."""
    debug_info = dict((state or {}).get("debug_info") or {})
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=3,
            node="chat_fallback_node",
            title="Bộ giải CP-SAT & Điều phối",
            status="skipped",
            duration_ms=0.0,
            used="chat_fallback_node (không gọi OR-Tools CP-SAT)",
            did="Trả lời trực tiếp giới thiệu 5 nhóm chức năng của trợ lý",
            found="Không gọi bộ giải tối ưu CP-SAT",
            skip_reason="Ý định là trò chuyện chung (intent='chat'), không cần giải tối ưu lịch họp.",
        ),
    )
    _upsert_trace_step(
        debug_info,
        _make_trace_step(
            step=4,
            node="hitl_gate",
            title="Cổng xác nhận HITL & Lưu SQLite",
            status="skipped",
            duration_ms=0.0,
            used="Không kích hoạt",
            did="Không có thao tác ghi CSDL",
            found="CSDL giữ nguyên",
            skip_reason="Ý định là trò chuyện chung (intent='chat'), không kích hoạt cổng HITL.",
        ),
    )
    return {
        "draft_request": None,
        "suggested_alternatives": [],
        "assistant_response": (
            "Xin chào! Tôi là **AI Agent điều phối lịch họp doanh nghiệp** (kiến trúc Neuro-Symbolic kết hợp Gemini & bộ giải tối ưu Google OR-Tools CP-SAT). "
            "Tôi có thể hỗ trợ bạn **5 nhóm chức năng chính**:\n"
            "1. **Đặt lịch họp mới:** *\"Xếp họp review kỹ thuật 1 tiếng chiều thứ Năm với team Dev, cần máy chiếu\"*\n"
            "2. **Dời lịch theo mã `#ID` (hoặc tên):** *\"Dời lịch #11 sang 15h chiều thứ Tư\"*\n"
            "3. **Hủy lịch họp:** *\"Hủy lịch #20\"*\n"
            "4. **Tra cứu lịch họp:** *\"Xem lịch họp ngày thứ Tư của Giám đốc\"*\n"
            "5. **Dừng ngang luồng đang hỏi dở bằng từ `\"thôi\"`:** *\"Thôi\"* (xóa ngay bản nháp đang trao đổi để bắt đầu yêu cầu mới)"
        ),
        "debug_info": debug_info,
    }


def commit_db_node(state: MeetingAgentState) -> Dict[str, Any]:
    """Nút 5 (Đứng sau điểm ngắt HITL): Chỉ chạy sau khi người dùng xác nhận Đồng ý hoặc Hủy."""
    t0 = time.perf_counter()
    debug_info = dict(state.get("debug_info") or {})

    if state.get("action_cancelled"):
        commit_ms = round((time.perf_counter() - t0) * 1000, 2)
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="commit_db_node",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="skipped",
                duration_ms=commit_ms,
                used="commit_db_node (HITL Cancel)",
                did="Hủy bỏ pending_action theo lựa chọn của người dùng",
                found="Giữ nguyên toàn bộ lịch họp trong SQLite.",
                skip_reason="Người dùng đã chọn Hủy bỏ tại cổng xác nhận HITL.",
            ),
        )
        return {
            "pending_action": None,
            "draft_request": None,
            "suggested_alternatives": [],
            "action_cancelled": False,
            "assistant_response": "Đã hủy thao tác. Lịch họp trong hệ thống vẫn giữ nguyên.",
            "debug_info": debug_info,
        }

    repo = _get_repo()
    action = state.get("pending_action")
    if not action:
        return {"draft_request": None, "suggested_alternatives": [], "debug_info": debug_info}

    if action["type"] == "create":
        nm = action["new_meeting"]
        moved = action.get("rescheduled_meetings") or []
        new_id = repo.apply_schedule_changes(nm, moved)
        post_conflicts = repo.check_conflicts(DEMO_DISPLAY_START, DEMO_DISPLAY_END)
        commit_ms = round((time.perf_counter() - t0) * 1000, 2)
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="commit_db_node",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="done",
                duration_ms=commit_ms,
                used="SchedulerRepository.apply_schedule_changes() + check_conflicts()",
                did=f"Ghi giao dịch nguyên tử: thêm lịch #{new_id} và cập nhật {len(moved)} lịch điều phối",
                found=f"Đã lưu lịch #{new_id} vào SQLite | check_conflicts() = {len(post_conflicts)} xung đột.",
            ),
        )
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
            "suggested_alternatives": [],
            "assistant_response": msg,
            "debug_info": debug_info,
        }

    if action["type"] == "reschedule":
        tm = action["target_meeting"]
        displaced = action.get("rescheduled_meetings") or []
        all_moves = [tm] + displaced
        repo.apply_schedule_changes(new_meeting=None, rescheduled_meetings=all_moves)
        post_conflicts = repo.check_conflicts(DEMO_DISPLAY_START, DEMO_DISPLAY_END)
        commit_ms = round((time.perf_counter() - t0) * 1000, 2)
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="commit_db_node",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="done",
                duration_ms=commit_ms,
                used="SchedulerRepository.apply_schedule_changes() + check_conflicts()",
                did=f"UPDATE trực tiếp lịch #{tm['id']} (và {len(displaced)} lịch điều phối) trong SQLite",
                found=f"Đã cập nhật lịch #{tm['id']} | check_conflicts() = {len(post_conflicts)} xung đột.",
            ),
        )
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
            "suggested_alternatives": [],
            "assistant_response": msg,
            "debug_info": debug_info,
        }

    if action["type"] == "cancel":
        m = action["meeting"]
        ok = repo.cancel_meeting(m["id"])
        post_conflicts = repo.check_conflicts(DEMO_DISPLAY_START, DEMO_DISPLAY_END)
        commit_ms = round((time.perf_counter() - t0) * 1000, 2)
        _upsert_trace_step(
            debug_info,
            _make_trace_step(
                step=4,
                node="commit_db_node",
                title="Cổng xác nhận HITL & Lưu SQLite",
                status="done",
                duration_ms=commit_ms,
                used="SchedulerRepository.cancel_meeting() + check_conflicts()",
                did=f"Chuyển trạng thái lịch #{m['id']} sang 'cancelled' trong SQLite",
                found=(
                    f"Đã hủy lịch #{m['id']} | check_conflicts() = {len(post_conflicts)} xung đột."
                    if ok
                    else f"Lịch #{m['id']} không còn ở trạng thái scheduled."
                ),
            ),
        )
        msg = (
            f"Đã hủy thành công cuộc họp **#{m['id']} – {m['title']}**."
            if ok
            else f"Cuộc họp **#{m['id']}** đã bị hủy trước đó hoặc không còn tồn tại."
        )
        return {
            "pending_action": None,
            "draft_request": None,
            "suggested_alternatives": [],
            "assistant_response": msg,
            "debug_info": debug_info,
        }

    return {"pending_action": None, "draft_request": None, "suggested_alternatives": [], "debug_info": debug_info}
