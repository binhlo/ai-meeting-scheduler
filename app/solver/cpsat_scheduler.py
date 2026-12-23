import time
from typing import Any, Dict, List, Optional

from ortools.sat.python import cp_model

from app.config import DEMO_ANCHOR_DATETIME
from app.solver.time_utils import (
    is_past_date,
    is_weekend,
    iso_to_slot,
    min_start_slot_for_date,
    minutes_to_slots,
    slot_to_iso,
    valid_start_intervals,
)


def _eligible_rooms(
    rooms: List[Dict[str, Any]],
    num_participants: int,
    require_projector: bool = False,
    require_video_conf: bool = False,
) -> List[Dict[str, Any]]:
    result = []
    for r in rooms:
        if r["capacity"] < num_participants:
            continue
        if require_projector and not r.get("has_projector", 0):
            continue
        if require_video_conf and not r.get("has_video_conf", 0):
            continue
        result.append(r)
    return result


def _find_same_day_alternatives(
    target_date: str,
    existing_meetings: List[Dict[str, Any]],
    rooms: List[Dict[str, Any]],
    new_meeting_spec: Dict[str, Any],
    anchor_iso: str,
    max_alternatives: int = 3,
    exclude_start_slots: Optional[List[int]] = None,
) -> List[Dict[str, Any]]:
    """
    Tự động tìm tối đa `max_alternatives` (mặc định 3) khung giờ trống khả dụng khác nhau
    trong cùng ngày làm việc, ưu tiên phân bổ cả buổi sáng và buổi chiều nếu có.
    """
    duration_minutes = int(new_meeting_spec.get("duration_minutes", 0))
    if duration_minutes <= 0:
        return []
    duration_slots = minutes_to_slots(duration_minutes)

    alternatives: List[Dict[str, Any]] = []
    seen_starts = {int(s) for s in (exclude_start_slots or [])}
    chosen_starts: List[int] = list(seen_starts)

    def _try_find(
        win_start: Optional[str],
        win_end: Optional[str],
        blocked_slots: set,
    ) -> Optional[Dict[str, Any]]:
        fallback_spec = dict(new_meeting_spec)
        fallback_spec["window_start"] = win_start
        fallback_spec["window_end"] = win_end
        alt_res = solve_schedule(
            target_date=target_date,
            existing_meetings=existing_meetings,
            rooms=rooms,
            new_meeting_spec=fallback_spec,
            allow_reschedule=False,
            time_limit_seconds=0.8,
            find_alternatives_on_infeasible=False,
            anchor_iso=anchor_iso,
            excluded_start_slots=sorted(blocked_slots),
        )
        if alt_res["status"] in ("OPTIMAL", "FEASIBLE") and alt_res["new_meeting"]:
            return alt_res["new_meeting"]
        return None

    def _record(nm: Optional[Dict[str, Any]]) -> bool:
        if not nm:
            return False
        s_slot = iso_to_slot(nm["start_time"])
        if s_slot in seen_starts:
            return False
        seen_starts.add(s_slot)
        chosen_starts.append(s_slot)
        alternatives.append(
            {
                "start_time": nm["start_time"],
                "end_time": nm["end_time"],
                "start_hhmm": nm["start_time"][11:16],
                "end_hhmm": nm["end_time"][11:16],
                "room_id": nm["room_id"],
                "room_name": nm["room_name"],
                "label": f"{nm['start_time'][11:16]} - {nm['end_time'][11:16]} ({nm['room_name']})",
            }
        )
        return True

    # Lượt 1: Ưu tiên phân bổ đa dạng cả buổi sáng và buổi chiều (nếu khả dụng)
    if len(alternatives) < max_alternatives:
        _record(_try_find("08:30", "12:00", seen_starts))
    if len(alternatives) < max_alternatives:
        _record(_try_find("13:30", "17:30", seen_starts))

    # Lượt 2: Tìm thêm các khung giờ hoàn toàn không chồng lấn với các khung đã chọn
    while len(alternatives) < max_alternatives:
        non_overlap_blocked = set(seen_starts)
        for cs in chosen_starts:
            for offset in range(-duration_slots + 1, duration_slots):
                if cs + offset >= 0:
                    non_overlap_blocked.add(cs + offset)
        if not _record(_try_find(None, None, non_overlap_blocked)):
            break

    # Lượt 3: Nếu ngày hẹp, nới dần khoảng cách tối thiểu 30 phút (2 khe) rồi 15 phút (loại đúng giờ bắt đầu)
    for min_gap in (2, 1):
        while len(alternatives) < max_alternatives:
            spaced_blocked = set(seen_starts)
            for cs in chosen_starts:
                for offset in range(-min_gap + 1, min_gap):
                    if cs + offset >= 0:
                        spaced_blocked.add(cs + offset)
            if not _record(_try_find(None, None, spaced_blocked)):
                break

    alternatives.sort(key=lambda item: item["start_time"])
    return alternatives[:max_alternatives]


find_same_day_alternatives = _find_same_day_alternatives


def solve_schedule(
    target_date: str,
    existing_meetings: List[Dict[str, Any]],
    rooms: List[Dict[str, Any]],
    new_meeting_spec: Dict[str, Any],
    allow_reschedule: bool = True,
    preserve_existing_equipment: bool = True,
    time_limit_seconds: float = 2.0,
    find_alternatives_on_infeasible: bool = True,
    anchor_iso: str = DEMO_ANCHOR_DATETIME,
    excluded_start_slots: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """
    Giải bài toán xếp lịch và điều phối xung đột bằng Google OR-Tools CP-SAT.
    """
    t0 = time.perf_counter()

    # 0. Kiểm tra tính hợp lệ của ngày và thời lượng
    try:
        if is_past_date(target_date, anchor_iso):
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            anchor_d = anchor_iso[:10].split("-")
            return {
                "status": "INFEASIBLE",
                "reason": f"Không thể xếp lịch vào ngày trong quá khứ (trước ngày hiện tại {anchor_d[2]}/{anchor_d[1]}/{anchor_d[0]}).",
                "new_meeting": None,
                "rescheduled_meetings": [],
                "alternatives": [],
                "solve_time_ms": elapsed_ms,
            }
        if is_weekend(target_date):
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            return {
                "status": "INFEASIBLE",
                "reason": "Không thể xếp lịch vào ngày nghỉ cuối tuần (Thứ Bảy / Chủ Nhật). Vui lòng chọn từ Thứ Hai đến Thứ Sáu.",
                "new_meeting": None,
                "rescheduled_meetings": [],
                "alternatives": [],
                "solve_time_ms": elapsed_ms,
            }
    except ValueError:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "status": "INFEASIBLE",
            "reason": f"Định dạng ngày '{target_date}' không hợp lệ.",
            "new_meeting": None,
            "rescheduled_meetings": [],
            "alternatives": [],
            "solve_time_ms": elapsed_ms,
        }

    participant_ids = sorted(set(new_meeting_spec["participant_ids"]))
    if not participant_ids:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "status": "INFEASIBLE",
            "reason": "Cần có ít nhất 1 nhân sự tham gia cuộc họp.",
            "new_meeting": None,
            "rescheduled_meetings": [],
            "alternatives": [],
            "solve_time_ms": elapsed_ms,
        }

    duration_minutes = int(new_meeting_spec["duration_minutes"])
    if duration_minutes <= 0:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "status": "INFEASIBLE",
            "reason": "Thời lượng cuộc họp phải lớn hơn 0 phút.",
            "new_meeting": None,
            "rescheduled_meetings": [],
            "alternatives": [],
            "solve_time_ms": elapsed_ms,
        }

    duration_slots = minutes_to_slots(duration_minutes)
    new_priority = int(new_meeting_spec.get("priority", 2))
    window_start = new_meeting_spec.get("window_start")
    window_end = new_meeting_spec.get("window_end")
    require_projector = bool(new_meeting_spec.get("require_projector", False))
    require_video_conf = bool(new_meeting_spec.get("require_video_conf", False))
    min_slot = min_start_slot_for_date(target_date, anchor_iso)

    # 1. Kiểm tra sơ bộ phòng họp và cửa sổ thời gian hợp lệ
    new_rooms = _eligible_rooms(rooms, len(participant_ids), require_projector, require_video_conf)
    if not new_rooms:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "status": "INFEASIBLE",
            "reason": "Không có phòng họp nào đáp ứng đủ sức chứa hoặc thiết bị yêu cầu.",
            "new_meeting": None,
            "rescheduled_meetings": [],
            "alternatives": [],
            "solve_time_ms": elapsed_ms,
        }

    new_start_domains = valid_start_intervals(duration_slots, window_start, window_end, min_slot=min_slot)
    if not new_start_domains:
        alternatives: List[Dict[str, Any]] = []
        if find_alternatives_on_infeasible and (window_start or window_end):
            alternatives = _find_same_day_alternatives(
                target_date, existing_meetings, rooms, new_meeting_spec, anchor_iso
            )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "status": "INFEASIBLE",
            "reason": "Khung giờ yêu cầu nằm ngoài giờ hành chính, trùng giờ nghỉ trưa (12:00–13:30), đã qua, hoặc không đủ thời lượng.",
            "new_meeting": None,
            "rescheduled_meetings": [],
            "alternatives": alternatives,
            "solve_time_ms": elapsed_ms,
        }

    model = cp_model.CpModel()
    rooms_by_id = {r["id"]: r for r in rooms}

    emp_intervals: Dict[int, List[Any]] = {}
    room_intervals: Dict[int, List[Any]] = {r["id"]: [] for r in rooms}
    objective_terms: List[Any] = []

    # 2. Tạo biến cho cuộc họp mới
    new_start = model.NewIntVarFromDomain(
        cp_model.Domain.FromIntervals(new_start_domains), "new_start"
    )
    if excluded_start_slots:
        for ex_slot in set(excluded_start_slots):
            model.Add(new_start != int(ex_slot))
    new_end = model.NewIntVar(0, 40, "new_end")
    model.Add(new_end == new_start + duration_slots)
    new_interval = model.NewIntervalVar(new_start, duration_slots, new_end, "new_interval")

    for eid in participant_ids:
        emp_intervals.setdefault(eid, []).append(new_interval)

    new_room_assign: Dict[int, Any] = {}
    for r in new_rooms:
        rid = r["id"]
        b = model.NewBoolVar(f"new_room_{rid}")
        new_room_assign[rid] = b
        opt_int = model.NewOptionalIntervalVar(
            new_start, duration_slots, new_end, b, f"new_opt_room_{rid}"
        )
        room_intervals[rid].append(opt_int)
        # Phạt nhẹ độ dư sức chứa phòng (ưu tiên phòng vừa khít)
        spare = r["capacity"] - len(participant_ids)
        objective_terms.append(spare * b)

    model.Add(sum(new_room_assign.values()) == 1)
    # Ưu tiên khe giờ sớm nhất trong cửa sổ tìm kiếm
    objective_terms.append(2 * new_start)

    # 3. Tạo biến và ràng buộc cho các cuộc họp hiện có trong ngày
    movable_meta: List[Dict[str, Any]] = []

    for m in existing_meetings:
        mid = m["id"]
        old_s = iso_to_slot(m["start_time"])
        old_e = iso_to_slot(m["end_time"])
        dur = max(1, old_e - old_s)
        old_rid = m.get("room_id")
        m_parts = m.get("participant_ids", [])

        # Chỉ cho phép dời lịch nếu:
        # - allow_reschedule=True
        # - không bị khóa (is_locked == 0)
        # - độ ưu tiên THẤP HƠN HẲN cuộc họp mới (<, tránh lịch thường đẩy lịch thường)
        # - chưa diễn ra trong quá khứ (nếu đang ở ngày hiện tại)
        already_started = min_slot is not None and old_s < min_slot
        can_move = (
            allow_reschedule
            and not already_started
            and int(m.get("is_locked", 0)) == 0
            and int(m.get("priority", 2)) < new_priority
        )

        if not can_move:
            fixed_int = model.NewFixedSizeIntervalVar(old_s, dur, f"fixed_m_{mid}")
            for eid in m_parts:
                emp_intervals.setdefault(eid, []).append(fixed_int)
            if old_rid in room_intervals:
                room_intervals[old_rid].append(fixed_int)
        else:
            day_domains = valid_start_intervals(dur, min_slot=min_slot)
            # Luôn đảm bảo vị trí gốc nằm trong miền giá trị
            day_domains.append((old_s, old_s))

            s_var = model.NewIntVarFromDomain(
                cp_model.Domain.FromIntervals(day_domains), f"start_m_{mid}"
            )
            e_var = model.NewIntVar(0, 40, f"end_m_{mid}")
            model.Add(e_var == s_var + dur)
            m_int = model.NewIntervalVar(s_var, dur, e_var, f"int_m_{mid}")

            for eid in m_parts:
                emp_intervals.setdefault(eid, []).append(m_int)

            # Biến cờ đánh dấu cuộc họp có bị dời hay không
            moved_var = model.NewBoolVar(f"moved_m_{mid}")
            model.Add(s_var == old_s).OnlyEnforceIf(moved_var.Not())

            # Biến tính độ dịch chuyển |s_var - old_s|
            diff_var = model.NewIntVar(-40, 40, f"diff_m_{mid}")
            shift_var = model.NewIntVar(0, 40, f"shift_m_{mid}")
            model.Add(diff_var == s_var - old_s)
            model.AddAbsEquality(shift_var, diff_var)

            # Ràng buộc phòng cho cuộc họp có thể dời (bảo toàn thiết bị phòng cũ nếu bật)
            old_room = rooms_by_id.get(old_rid)
            m_req_proj = bool(
                m.get("require_projector")
                or (preserve_existing_equipment and old_room and old_room.get("has_projector", 0))
            )
            m_req_vc = bool(
                m.get("require_video_conf")
                or (preserve_existing_equipment and old_room and old_room.get("has_video_conf", 0))
            )
            m_eligible = _eligible_rooms(rooms, len(m_parts), m_req_proj, m_req_vc)
            if old_room and all(r["id"] != old_rid for r in m_eligible):
                m_eligible.append(old_room)

            m_room_assign: Dict[int, Any] = {}
            for r in m_eligible:
                rid = r["id"]
                b = model.NewBoolVar(f"m_{mid}_room_{rid}")
                m_room_assign[rid] = b
                opt_int = model.NewOptionalIntervalVar(
                    s_var, dur, e_var, b, f"m_{mid}_opt_room_{rid}"
                )
                room_intervals[rid].append(opt_int)

            if m_room_assign:
                model.Add(sum(m_room_assign.values()) == 1)
                if old_rid in m_room_assign:
                    # Nếu không bị dời thì giữ nguyên phòng cũ
                    model.Add(m_room_assign[old_rid] == 1).OnlyEnforceIf(moved_var.Not())

            # Trọng số phạt: ưu tiên giữ nguyên lịch độ ưu tiên cao & cấp bậc cao
            weight = max(1, int(m.get("priority", 2)) * int(m.get("max_seniority", 1)))
            objective_terms.append(1000 * weight * moved_var)
            objective_terms.append(10 * weight * shift_var)

            movable_meta.append(
                {
                    "meeting": m,
                    "old_start": old_s,
                    "dur": dur,
                    "old_room_id": old_rid,
                    "s_var": s_var,
                    "moved_var": moved_var,
                    "room_assign": m_room_assign,
                }
            )

    # 4. Ràng buộc cứng: Không chồng lấn theo từng nhân sự và từng phòng họp
    for eid, intervals in emp_intervals.items():
        if len(intervals) > 1:
            model.AddNoOverlap(intervals)

    for rid, intervals in room_intervals.items():
        if len(intervals) > 1:
            model.AddNoOverlap(intervals)

    # 5. Giải bài toán tối ưu
    model.Minimize(sum(objective_terms))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_seconds

    status_code = solver.Solve(model)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    if status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        chosen_start = solver.Value(new_start)
        chosen_end = chosen_start + duration_slots
        chosen_rid = next(rid for rid, var in new_room_assign.items() if solver.Value(var) == 1)

        proposed_new = {
            "title": new_meeting_spec["title"],
            "organizer_id": new_meeting_spec["organizer_id"],
            "participant_ids": participant_ids,
            "room_id": chosen_rid,
            "room_name": rooms_by_id[chosen_rid]["name"],
            "start_time": slot_to_iso(target_date, chosen_start),
            "end_time": slot_to_iso(target_date, chosen_end),
            "priority": new_priority,
            "is_locked": int(new_meeting_spec.get("is_locked", 0)),
        }

        rescheduled: List[Dict[str, Any]] = []
        for meta in movable_meta:
            new_s = solver.Value(meta["s_var"])
            new_rid = next(
                (rid for rid, var in meta["room_assign"].items() if solver.Value(var) == 1),
                meta["old_room_id"],
            )
            if new_s != meta["old_start"] or new_rid != meta["old_room_id"]:
                m = meta["meeting"]
                rescheduled.append(
                    {
                        "id": m["id"],
                        "title": m["title"],
                        "old_start_time": m["start_time"],
                        "old_end_time": m["end_time"],
                        "old_room_id": meta["old_room_id"],
                        "old_room_name": m.get("room_name"),
                        "new_start_time": slot_to_iso(target_date, new_s),
                        "new_end_time": slot_to_iso(target_date, new_s + meta["dur"]),
                        "new_room_id": new_rid,
                        "new_room_name": rooms_by_id[new_rid]["name"] if new_rid in rooms_by_id else None,
                    }
                )

        return {
            "status": "OPTIMAL" if status_code == cp_model.OPTIMAL else "FEASIBLE",
            "reason": None,
            "new_meeting": proposed_new,
            "rescheduled_meetings": rescheduled,
            "alternatives": [],
            "solve_time_ms": elapsed_ms,
        }

    # 6. Nếu vô nghiệm trong khung giờ hẹp -> tự động tìm gợi ý khung giờ trống khác trong cùng ngày
    alternatives = []
    if find_alternatives_on_infeasible and (window_start or window_end):
        alternatives = _find_same_day_alternatives(
            target_date, existing_meetings, rooms, new_meeting_spec, anchor_iso
        )

    return {
        "status": "INFEASIBLE",
        "reason": "Không tìm được khung giờ phù hợp trong khoảng yêu cầu do xung đột với lịch cố định hoặc lịch ưu tiên cao hơn/bằng nhau.",
        "new_meeting": None,
        "rescheduled_meetings": [],
        "alternatives": alternatives,
        "solve_time_ms": elapsed_ms,
    }
