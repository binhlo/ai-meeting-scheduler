import pytest

from app.agent.llm_factory import classify_llm_error_friendly
from app.agent.nodes import (
    _extract_selected_alt_index_fallback,
    _mentions_vague_date,
    chat_fallback_node,
    resolve_effective_priority,
    solve_schedule_node,
)
from app.config import DEMO_ANCHOR_DATETIME
from app.database.repository import SchedulerRepository
from app.solver.cpsat_scheduler import _find_same_day_alternatives, solve_schedule
from app.solver.time_utils import hhmm_to_slot, minutes_to_slots, slot_to_hhmm


@pytest.fixture
def temp_repo(tmp_path):
    db_file = tmp_path / "test_scheduler.db"
    repo = SchedulerRepository(db_file)
    repo.reset_database()
    return repo


def test_scenario_1_normal_booking_thursday_afternoon(temp_repo):
    """Kịch bản 1: Đặt họp 1 tiếng chiều Thứ Năm với team Kỹ thuật cần máy chiếu -> 0 dời lịch."""
    target_date = "2027-03-18"
    meetings = temp_repo.get_meetings_in_range(target_date)
    rooms = temp_repo.get_all_rooms()

    res = solve_schedule(
        target_date=target_date,
        existing_meetings=meetings,
        rooms=rooms,
        new_meeting_spec={
            "title": "Rà soát kiến trúc hệ thống",
            "organizer_id": 3,
            "participant_ids": [3, 4, 5, 6, 7],
            "duration_minutes": 60,
            "priority": 2,
            "window_start": "13:30",
            "window_end": "17:30",
            "require_projector": True,
        },
    )

    assert res["status"] in ("OPTIMAL", "FEASIBLE")
    assert len(res["rescheduled_meetings"]) == 0
    assert res["new_meeting"]["start_time"] == "2027-03-18T14:30:00"
    assert res["new_meeting"]["end_time"] == "2027-03-18T15:30:00"
    assert res["new_meeting"]["room_name"] == "Phòng Sao Mai"

    temp_repo.apply_schedule_changes(res["new_meeting"], res["rescheduled_meetings"])
    assert temp_repo.check_conflicts("2027-03-15", "2027-03-19") == []


def test_scenario_3_urgent_reschedule_tuesday_afternoon(temp_repo):
    """Kịch bản 3: Họp khẩn chiều Thứ Ba -> dời đúng 1 lịch ưu tiên thấp, giữ nguyên lịch cố định."""
    target_date = "2027-03-16"
    meetings = temp_repo.get_meetings_in_range(target_date)
    rooms = temp_repo.get_all_rooms()

    res = solve_schedule(
        target_date=target_date,
        existing_meetings=meetings,
        rooms=rooms,
        new_meeting_spec={
            "title": "Xử lý sự cố hệ thống khẩn cấp",
            "organizer_id": 1,
            "participant_ids": [1, 3, 4, 5, 6, 7],
            "duration_minutes": 60,
            "priority": 4,
            "window_start": "13:30",
            "window_end": "17:30",
            "require_projector": True,
        },
    )

    assert res["status"] in ("OPTIMAL", "FEASIBLE")
    assert res["new_meeting"]["start_time"] == "2027-03-16T15:00:00"
    assert res["new_meeting"]["end_time"] == "2027-03-16T16:00:00"
    assert res["new_meeting"]["room_name"] == "Phòng Sao Mai"
    assert len(res["rescheduled_meetings"]) == 1
    assert res["rescheduled_meetings"][0]["title"] == "Chia sẻ công cụ nội bộ team Kỹ thuật"

    temp_repo.apply_schedule_changes(res["new_meeting"], res["rescheduled_meetings"])
    assert temp_repo.check_conflicts("2027-03-15", "2027-03-19") == []


def test_scenario_4_infeasible_locked_meeting(temp_repo):
    """Kịch bản 4: Đặt đè lên lịch cố định sáng Thứ Tư của Giám đốc -> báo INFEASIBLE & gợi ý chiều."""
    target_date = "2027-03-17"
    meetings = temp_repo.get_meetings_in_range(target_date)
    rooms = temp_repo.get_all_rooms()

    res = solve_schedule(
        target_date=target_date,
        existing_meetings=meetings,
        rooms=rooms,
        new_meeting_spec={
            "title": "Họp trao đổi chiến lược",
            "organizer_id": 1,
            "participant_ids": [1, 3],
            "duration_minutes": 120,
            "priority": 4,
            "window_start": "09:00",
            "window_end": "11:00",
        },
    )

    assert res["status"] == "INFEASIBLE"
    assert res["new_meeting"] is None
    assert len(res["alternatives"]) >= 1


def test_infeasible_exceeds_room_capacity(temp_repo):
    """Kiểm tra từ chối an toàn khi số người vượt quá phòng lớn nhất (20 chỗ)."""
    target_date = "2027-03-18"
    meetings = temp_repo.get_meetings_in_range(target_date)
    rooms = temp_repo.get_all_rooms()

    res = solve_schedule(
        target_date=target_date,
        existing_meetings=meetings,
        rooms=rooms,
        new_meeting_spec={
            "title": "Họp toàn thể mở rộng",
            "organizer_id": 1,
            "participant_ids": list(range(1, 26)),
            "duration_minutes": 60,
            "priority": 2,
        },
    )

    assert res["status"] == "INFEASIBLE"


def test_equal_priority_cannot_displace_existing_meeting(temp_repo):
    """Lịch ưu tiên bình thường (mức 2) không được phép đẩy lịch mức 2 khác."""
    target_date = "2027-03-17"
    meetings = temp_repo.get_meetings_in_range(target_date)
    rooms = temp_repo.get_all_rooms()

    res = solve_schedule(
        target_date=target_date,
        existing_meetings=meetings,
        rooms=rooms,
        new_meeting_spec={
            "title": "Họp thường trùng giờ",
            "organizer_id": 3,
            "participant_ids": [3, 4],
            "duration_minutes": 60,
            "priority": 2,
            "window_start": "09:00",
            "window_end": "10:00",
        },
    )

    assert res["status"] == "INFEASIBLE"
    assert len(res["alternatives"]) >= 1


def test_weekend_past_and_lunch_validation(temp_repo):
    """Chặn cuối tuần, ngày quá khứ và gợi ý giờ thay thế khi đặt trúng giờ nghỉ trưa."""
    rooms = temp_repo.get_all_rooms()

    res_weekend = solve_schedule(
        target_date="2027-03-20",
        existing_meetings=[],
        rooms=rooms,
        new_meeting_spec={"title": "Họp cuối tuần", "organizer_id": 1, "participant_ids": [1, 2], "duration_minutes": 60},
    )
    assert res_weekend["status"] == "INFEASIBLE"
    assert "cuối tuần" in res_weekend["reason"].lower()

    res_past = solve_schedule(
        target_date="2027-03-14",
        existing_meetings=[],
        rooms=rooms,
        new_meeting_spec={"title": "Họp quá khứ", "organizer_id": 1, "participant_ids": [1, 2], "duration_minutes": 60},
    )
    assert res_past["status"] == "INFEASIBLE"
    assert "quá khứ" in res_past["reason"].lower()

    res_lunch = solve_schedule(
        target_date="2027-03-18",
        existing_meetings=temp_repo.get_meetings_in_range("2027-03-18"),
        rooms=rooms,
        new_meeting_spec={
            "title": "Họp giờ trưa",
            "organizer_id": 1,
            "participant_ids": [1, 2],
            "duration_minutes": 60,
            "window_start": "12:00",
            "window_end": "13:00",
        },
    )
    assert res_lunch["status"] == "INFEASIBLE"
    assert len(res_lunch["alternatives"]) >= 1


def test_preserve_room_equipment_when_moving_existing_meeting(temp_repo):
    """Khi họp khẩn dời 1 lịch cũ đang dùng phòng có máy chiếu, phòng mới vẫn phải có máy chiếu."""
    target_date = "2027-03-17"
    meetings = temp_repo.get_meetings_in_range(target_date)
    rooms = temp_repo.get_all_rooms()
    rooms_by_id = {r["id"]: r for r in rooms}

    res = solve_schedule(
        target_date=target_date,
        existing_meetings=meetings,
        rooms=rooms,
        new_meeting_spec={
            "title": "Xử lý khẩn cấp thanh toán",
            "organizer_id": 1,
            "participant_ids": [3, 4, 5],
            "duration_minutes": 60,
            "priority": 4,
            "window_start": "09:00",
            "window_end": "10:00",
        },
    )

    assert res["status"] in ("OPTIMAL", "FEASIBLE")
    assert len(res["rescheduled_meetings"]) == 1
    moved = res["rescheduled_meetings"][0]
    assert rooms_by_id[moved["new_room_id"]]["has_projector"] == 1


def test_entity_resolution_and_fuzzy_meeting_lookup(temp_repo):
    """Kiểm tra phân giải dấu ngoặc, chức danh, tên+phòng ban, cụm mơ hồ và tìm lịch mờ/#ID."""
    r1 = temp_repo.resolve_mention("Trần Hoài Nam (Kinh doanh)")
    assert r1["status"] == "matched"
    assert [e["full_name"] for e in r1["employees"]] == ["Trần Hoài Nam"]

    r2 = temp_repo.resolve_mention("Trưởng phòng Kỹ thuật")
    assert r2["status"] == "matched"
    assert [e["full_name"] for e in r2["employees"]] == ["Phạm Đức Anh"]

    r3 = temp_repo.resolve_mention("Nam phòng Kinh doanh")
    assert r3["status"] == "matched"
    assert [e["full_name"] for e in r3["employees"]] == ["Trần Hoài Nam"]

    r4 = temp_repo.resolve_mention("Nam team Dev")
    assert r4["status"] == "matched"
    assert [e["full_name"] for e in r4["employees"]] == ["Nguyễn Văn Nam"]

    r5 = temp_repo.resolve_mention("một nhân sự bất kỳ")
    assert r5["status"] == "not_found"
    assert r5["match_type"] == "vague"

    # Tìm cuộc họp bằng từ khóa có từ nhiễu 'họp' và theo #ID
    fuzzy = temp_repo.find_meetings(keyword="họp tổng kết")
    assert len(fuzzy) == 2

    by_id = temp_repo.find_meetings(meeting_id=11)
    assert len(by_id) == 1
    assert by_id[0]["title"] == "Review code module thanh toán"


def test_time_utils_rounding_and_validation():
    """window_start làm tròn lên, window_end làm tròn xuống, thời lượng <= 0 báo lỗi."""
    assert slot_to_hhmm(hhmm_to_slot("10:10", round_up=True)) == "10:15"
    assert slot_to_hhmm(hhmm_to_slot("10:40", round_up=False)) == "10:30"
    with pytest.raises(ValueError):
        minutes_to_slots(0)
    with pytest.raises(ValueError):
        minutes_to_slots(-15)


def test_v12_multiple_same_day_alternatives_distinct_and_diverse(temp_repo):
    """Demo v1.2: Gợi ý tối đa 3 khung giờ thay thế khác nhau trong cùng ngày, phân bổ sáng & chiều."""
    # Trường hợp 1: INFEASIBLE sáng thứ Tư (Kịch bản 4) -> trả về 2-3 khung chiều không trùng giờ bắt đầu
    wed = "2027-03-17"
    wed_meetings = temp_repo.get_meetings_in_range(wed)
    rooms = temp_repo.get_all_rooms()

    res_infeasible = solve_schedule(
        target_date=wed,
        existing_meetings=wed_meetings,
        rooms=rooms,
        new_meeting_spec={
            "title": "Họp trao đổi chiến lược",
            "organizer_id": 1,
            "participant_ids": [1, 3],
            "duration_minutes": 120,
            "priority": 4,
            "window_start": "09:00",
            "window_end": "11:00",
        },
    )
    assert res_infeasible["status"] == "INFEASIBLE"
    alts_wed = res_infeasible["alternatives"]
    assert 2 <= len(alts_wed) <= 3
    starts_wed = [a["start_time"] for a in alts_wed]
    assert len(set(starts_wed)) == len(starts_wed)

    # Trường hợp 2: Ngày thứ Năm (team Dev bận kín sáng 1h, trống chiều), loại trừ khung 14:30 đã đề xuất
    thu = "2027-03-18"
    thu_meetings = temp_repo.get_meetings_in_range(thu)
    alts_thu = _find_same_day_alternatives(
        target_date=thu,
        existing_meetings=thu_meetings,
        rooms=rooms,
        new_meeting_spec={
            "title": "Review kỹ thuật",
            "organizer_id": 3,
            "participant_ids": [3, 4, 5, 6, 7],
            "duration_minutes": 60,
            "priority": 2,
            "require_projector": True,
        },
        anchor_iso=DEMO_ANCHOR_DATETIME,
        max_alternatives=3,
        exclude_start_slots=[hhmm_to_slot("14:30", round_up=False)],
    )
    assert 2 <= len(alts_thu) <= 3
    starts_thu = [a["start_time"] for a in alts_thu]
    assert len(set(starts_thu)) == len(starts_thu)
    assert "2027-03-18T14:30:00" not in starts_thu

    # Trường hợp 3: Ngày thứ Sáu có cả khe trống sáng (10:30-12:00) và chiều (13:30-17:30)
    fri = "2027-03-19"
    fri_meetings = temp_repo.get_meetings_in_range(fri)
    alts_fri = _find_same_day_alternatives(
        target_date=fri,
        existing_meetings=fri_meetings,
        rooms=rooms,
        new_meeting_spec={
            "title": "Review kỹ thuật cuối tuần",
            "organizer_id": 3,
            "participant_ids": [3, 4, 5, 6, 7],
            "duration_minutes": 60,
            "priority": 2,
            "require_projector": True,
        },
        anchor_iso=DEMO_ANCHOR_DATETIME,
        max_alternatives=3,
    )
    assert len(alts_fri) == 3
    starts_fri = [a["start_time"] for a in alts_fri]
    assert len(set(starts_fri)) == 3
    has_morning = any(a["start_time"][11:16] < "12:00" for a in alts_fri)
    has_afternoon = any(a["start_time"][11:16] >= "13:30" for a in alts_fri)
    assert has_morning and has_afternoon


def test_v12_executive_auto_priority_elevation(temp_repo, monkeypatch):
    """Demo v1.2: Nếu priority=None và có Ban Giám đốc (seniority_level == 3) -> tự nâng lên 3."""
    employees = temp_repo.get_all_employees()
    director = next(e for e in employees if e["seniority_level"] == 3)
    dev_member = next(e for e in employees if e["seniority_level"] == 1)

    assert resolve_effective_priority(None, [director, dev_member]) == 3
    assert resolve_effective_priority(None, [dev_member]) == 2
    assert resolve_effective_priority(1, [director]) == 1
    assert resolve_effective_priority(4, [dev_member]) == 4

    # Kiểm chứng trực tiếp qua solve_schedule_node dùng temp_repo
    monkeypatch.setattr("app.agent.nodes._get_repo", lambda: temp_repo)
    out = solve_schedule_node(
        {
            "draft_request": {
                "intent": "create",
                "title": "Trao đổi lộ trình quý 2",
                "target_date": "2027-03-19",
                "duration_minutes": 60,
                "priority": None,
                "window_start": "13:30",
                "window_end": "17:30",
            },
            "resolved_employees": [director, dev_member],
            "debug_info": {},
        }
    )
    assert out["pending_action"] is not None
    assert out["pending_action"]["new_meeting"]["priority"] == 3
    assert out["debug_info"]["effective_priority"] == 3


def test_v12_friendly_errors_greeting_and_helpers():
    """Demo v1.2: Kiểm chứng thông báo lỗi 503/504 thân thiện, lời chào 5 chức năng và helper."""
    msg_503 = classify_llm_error_friendly("503 UNAVAILABLE: {'error': {'code': 503, 'status': 'UNAVAILABLE'}}")
    assert "503" in msg_503
    assert "{'error'" not in msg_503

    msg_504 = classify_llm_error_friendly("504 DEADLINE_EXCEEDED: grpc context deadline exceeded")
    assert "504" in msg_504
    assert "grpc" not in msg_504.lower()

    msg_unknown = classify_llm_error_friendly("google.api_core.exceptions.InternalServerError: raw trace")
    assert "InternalServerError" not in msg_unknown
    assert "Log kỹ thuật" in msg_unknown

    greet = chat_fallback_node({})["assistant_response"]
    for keyword in ("Đặt lịch", "Dời lịch", "#ID", "Hủy lịch", "Tra cứu", "thôi"):
        assert keyword.lower() in greet.lower()

    assert _extract_selected_alt_index_fallback("chọn khung thứ 2") == 2
    assert _extract_selected_alt_index_fallback("lấy phương án 3 giúp tôi") == 3
    assert _mentions_vague_date("đổi sang hôm khác đi") is True
    assert _mentions_vague_date("xếp vào tuần sau nhé") is True
    assert _mentions_vague_date("xếp vào thứ Ba tuần sau") is False
