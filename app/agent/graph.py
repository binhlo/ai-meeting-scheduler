import sqlite3
from typing import Any, Dict, Optional

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, StateGraph

from app.agent.nodes import (
    abort_node,
    ask_clarification_node,
    build_fast_abort_debug_info,
    chat_fallback_node,
    commit_db_node,
    extract_node,
    prepare_cancel_node,
    prepare_reschedule_node,
    query_db_node,
    resolve_entities_node,
    solve_schedule_node,
)
from app.agent.schemas import MeetingAgentState
from app.config import CHECKPOINT_DB_PATH


def _route_after_resolve(state: MeetingAgentState) -> str:
    if state.get("last_error"):
        return END

    intent = (state.get("draft_request") or {}).get("intent", "chat")
    if intent == "abort":
        return "abort_node"
    if intent == "chat":
        return "chat_fallback_node"
    if intent == "query":
        if (
            state.get("ambiguous_mentions")
            or state.get("not_found_mentions")
            or state.get("vague_mentions")
        ):
            return "ask_clarification_node"
        return "query_db_node"
    if intent == "reschedule":
        return "prepare_reschedule_node"
    if intent == "cancel":
        return "prepare_cancel_node"

    # intent == "create"
    if (
        state.get("ambiguous_mentions")
        or state.get("not_found_mentions")
        or state.get("vague_mentions")
        or state.get("missing_fields")
    ):
        return "ask_clarification_node"
    return "solve_schedule_node"


def _route_after_proposal(state: MeetingAgentState) -> str:
    if state.get("pending_action"):
        return "commit_db_node"
    return END


def build_agent_graph():
    builder = StateGraph(MeetingAgentState)

    builder.add_node("extract_node", extract_node)
    builder.add_node("resolve_entities_node", resolve_entities_node)
    builder.add_node("ask_clarification_node", ask_clarification_node)
    builder.add_node("abort_node", abort_node)
    builder.add_node("query_db_node", query_db_node)
    builder.add_node("solve_schedule_node", solve_schedule_node)
    builder.add_node("prepare_reschedule_node", prepare_reschedule_node)
    builder.add_node("prepare_cancel_node", prepare_cancel_node)
    builder.add_node("chat_fallback_node", chat_fallback_node)
    builder.add_node("commit_db_node", commit_db_node)

    builder.set_entry_point("extract_node")
    builder.add_edge("extract_node", "resolve_entities_node")

    builder.add_conditional_edges(
        "resolve_entities_node",
        _route_after_resolve,
        {
            "ask_clarification_node": "ask_clarification_node",
            "abort_node": "abort_node",
            "query_db_node": "query_db_node",
            "solve_schedule_node": "solve_schedule_node",
            "prepare_reschedule_node": "prepare_reschedule_node",
            "prepare_cancel_node": "prepare_cancel_node",
            "chat_fallback_node": "chat_fallback_node",
            END: END,
        },
    )

    builder.add_conditional_edges(
        "solve_schedule_node",
        _route_after_proposal,
        {"commit_db_node": "commit_db_node", END: END},
    )
    builder.add_conditional_edges(
        "prepare_reschedule_node",
        _route_after_proposal,
        {"commit_db_node": "commit_db_node", END: END},
    )
    builder.add_conditional_edges(
        "prepare_cancel_node",
        _route_after_proposal,
        {"commit_db_node": "commit_db_node", END: END},
    )

    builder.add_edge("ask_clarification_node", END)
    builder.add_edge("abort_node", END)
    builder.add_edge("query_db_node", END)
    builder.add_edge("chat_fallback_node", END)
    builder.add_edge("commit_db_node", END)

    CHECKPOINT_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(CHECKPOINT_DB_PATH), check_same_thread=False)
    checkpointer = SqliteSaver(conn)
    checkpointer.setup()

    return builder.compile(
        checkpointer=checkpointer,
        interrupt_before=["commit_db_node"],
    )


agent_graph = build_agent_graph()

APPROVE_WORDS = {"đồng ý", "dong y", "ok", "oke", "xác nhận", "xac nhan", "chốt", "chot", "lưu", "luu", "có", "co", "yes", "y"}
CANCEL_WORDS = {"hủy", "huy", "không", "khong", "thôi", "thoi", "bỏ", "bo", "no", "n", "cancel"}
ABORT_WORDS = {"dừng", "dung", "dừng lại", "dung lai", "thôi", "thoi", "bỏ qua", "bo qua", "hủy yêu cầu", "huy yeu cau", "không đặt nữa", "khong dat nua", "stop", "abort"}


def confirm_agent_action(
    thread_id: str, approved: bool, record_history: bool = True
) -> Dict[str, Any]:
    """Hàm xác nhận Đồng ý / Hủy khi Agent đang dừng ở điểm ngắt HITL."""
    config = {"configurable": {"thread_id": thread_id}}
    if not approved:
        agent_graph.update_state(config, {"action_cancelled": True})

    result = agent_graph.invoke(None, config=config)
    reply = result.get("assistant_response", "")

    if record_history:
        history = list(result.get("chat_history") or [])
        history.append({"role": "assistant", "content": reply})
        agent_graph.update_state(config, {"chat_history": history[-10:]})

    return {
        "response": reply,
        "waiting_confirmation": False,
        "pending_action": None,
        "debug_info": result.get("debug_info") or {},
    }


def run_agent_turn(
    thread_id: str,
    user_message: str,
    model_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Gửi 1 lượt tin nhắn tiếng Việt vào AI Agent."""
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = agent_graph.get_state(config)
    cleaned = user_message.strip().lower()

    # 1. Nếu đang chờ xác nhận HITL mà người dùng gõ chữ trực tiếp
    if snapshot.next and "commit_db_node" in snapshot.next:
        if cleaned in APPROVE_WORDS:
            return confirm_agent_action(thread_id, approved=True)
        if cleaned in CANCEL_WORDS or cleaned in ABORT_WORDS:
            return confirm_agent_action(thread_id, approved=False)

        # Người dùng không chốt mà hỏi thêm khung giờ khác / chỉnh sửa / đổi ý:
        # Hủy điểm ngắt treo cũ nhưng GIỮ LẠI bản nháp ngữ cảnh để lượt mới hiểu tiếp được
        snap_vals = snapshot.values or {}
        saved_draft = dict(snap_vals["draft_request"]) if snap_vals.get("draft_request") else None
        saved_alts = list(snap_vals.get("suggested_alternatives") or [])
        prev_pending = snap_vals.get("pending_action")
        if saved_draft is not None:
            saved_draft["awaiting_followup"] = True
            if prev_pending:
                if prev_pending.get("type") == "create" and prev_pending.get("new_meeting"):
                    saved_draft["last_proposed_start"] = prev_pending["new_meeting"]["start_time"][11:16]
                elif prev_pending.get("type") == "reschedule" and prev_pending.get("target_meeting"):
                    saved_draft["last_proposed_start"] = prev_pending["target_meeting"]["new_start_time"][11:16]
                    saved_draft["source_meeting_date"] = prev_pending["target_meeting"]["old_start_time"][:10]

        confirm_agent_action(thread_id, approved=False, record_history=False)
        if saved_draft is not None or saved_alts:
            agent_graph.update_state(
                config,
                {
                    "draft_request": saved_draft,
                    "suggested_alternatives": saved_alts,
                },
            )
        snapshot = agent_graph.get_state(config)

    # 2. Lối tắt dừng/hủy ngang tức thì khi đang có bản nháp hỏi làm rõ (không cần gọi LLM)
    prev_values = snapshot.values or {}
    if prev_values.get("draft_request") and cleaned in ABORT_WORDS:
        reply = "Đã dừng và xóa bản nháp yêu cầu hiện tại. Bạn có thể nhập yêu cầu mới bất cứ lúc nào."
        history = list(prev_values.get("chat_history") or [])
        history.append({"role": "user", "content": user_message})
        history.append({"role": "assistant", "content": reply})
        fast_abort_dbg = build_fast_abort_debug_info()
        agent_graph.update_state(
            config,
            {
                "draft_request": None,
                "pending_action": None,
                "suggested_alternatives": [],
                "ambiguous_mentions": [],
                "not_found_mentions": [],
                "vague_mentions": [],
                "missing_fields": [],
                "assistant_response": reply,
                "chat_history": history[-10:],
                "debug_info": fast_abort_dbg,
            },
        )
        return {
            "response": reply,
            "waiting_confirmation": False,
            "pending_action": None,
            "debug_info": fast_abort_dbg,
        }

    prev_history = list(prev_values.get("chat_history") or [])
    prev_history.append({"role": "user", "content": user_message})

    result = agent_graph.invoke(
        {
            "user_message": user_message,
            "chat_history": prev_history[-10:],
            "model_override": model_override,
        },
        config=config,
    )

    new_snapshot = agent_graph.get_state(config)
    waiting = bool(new_snapshot.next and "commit_db_node" in new_snapshot.next)
    reply = result.get("assistant_response", "")

    updated_history = list(result.get("chat_history") or prev_history)
    updated_history.append({"role": "assistant", "content": reply})
    agent_graph.update_state(config, {"chat_history": updated_history[-10:]})

    return {
        "response": reply,
        "waiting_confirmation": waiting,
        "pending_action": result.get("pending_action") if waiting else None,
        "debug_info": result.get("debug_info") or {},
    }


if __name__ == "__main__":
    print("=== CHẠY THỬ AI AGENT LẬP LỊCH (Gõ 'exit' để thoát) ===")
    session_id = "cli_test_session_1"
    while True:
        user_in = input("\nBạn: ").strip()
        if not user_in:
            continue
        if user_in.lower() in ("exit", "quit"):
            break
        out = run_agent_turn(session_id, user_in)
        print(f"\nAI Agent:\n{out['response']}")
        if out["waiting_confirmation"]:
            print("\n[Hệ thống đang chờ xác nhận -> Gõ 'đồng ý' để lưu hoặc 'hủy' để bỏ qua]")
