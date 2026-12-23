from contextlib import contextmanager
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.config import DB_PATH, DEMO_DISPLAY_END, DEMO_DISPLAY_START
from app.database.seed_data import init_and_seed_db


# Bản đồ từ đồng nghĩa phòng ban / nhóm tiếng Việt thường dùng khi chat
DEPARTMENT_ALIASES = {
    "kỹ thuật": "Kỹ thuật",
    "dev": "Kỹ thuật",
    "it": "Kỹ thuật",
    "công nghệ": "Kỹ thuật",
    "kinh doanh": "Kinh doanh",
    "sales": "Kinh doanh",
    "sale": "Kinh doanh",
    "nhân sự": "Nhân sự",
    "hr": "Nhân sự",
    "hành chính": "Nhân sự",
    "ban giám đốc": "Ban Giám đốc",
    "bgđ": "Ban Giám đốc",
    "lãnh đạo": "Ban Giám đốc",
}

# Ánh xạ từ đơn phòng ban phục vụ so khớp một phần (VD: "Nam team Dev" -> "kỹ thuật")
TOKEN_DEPT_MAP = {
    "dev": "kỹ thuật",
    "it": "kỹ thuật",
    "sale": "kinh doanh",
    "sales": "kinh doanh",
    "hr": "nhân sự",
    "bgđ": "ban giám đốc",
}

HONORIFIC_PREFIXES = (
    "anh ",
    "chị ",
    "em ",
    "bạn ",
    "sếp ",
    "ông ",
    "bà ",
    "team ",
    "nhóm ",
    "phòng ",
    "bộ phận ",
    "bên ",
)

DEPT_ONLY_PREFIXES = (
    "toàn bộ ",
    "cả ",
    "team ",
    "nhóm ",
    "phòng ",
    "bộ phận ",
    "bên ",
)

VAGUE_PHRASES = (
    "ngẫu nhiên",
    "ngau nhien",
    "bất kỳ",
    "bat ky",
    "bất kì",
    "bat ki",
    "ai cũng được",
    "ai cung duoc",
    "tùy ý",
    "tuy y",
    "tuỳ ý",
    "random",
    "ai đó",
    "người nào đó",
)

ALL_COMPANY_PHRASES = {
    "cả công ty",
    "toàn công ty",
    "toàn thể công ty",
    "tất cả nhân viên",
    "tất cả mọi người",
    "mọi người",
}

MEETING_NOISE_PHRASES = (
    "cuộc họp",
    "buổi họp",
    "lịch họp",
    "cuộc",
    "buổi",
    "lịch",
    "họp",
)


class SchedulerRepository:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = Path(db_path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Mở và luôn đóng kết nối SQLite an toàn (tránh khóa file WinError 32 trên Windows)."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def reset_database(self) -> None:
        """Khôi phục toàn bộ CSDL về trạng thái hạt giống ban đầu."""
        init_and_seed_db(self.db_path)

    def get_all_employees(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM employees ORDER BY id").fetchall()
            return [dict(r) for r in rows]

    def get_all_rooms(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM rooms ORDER BY capacity ASC").fetchall()
            return [dict(r) for r in rows]

    def _strip_punctuation(self, text: str) -> str:
        s = re.sub(r"[^\w\s]", " ", text.strip().lower())
        return re.sub(r"\s+", " ", s).strip()

    def _normalize_mention(self, text: str) -> str:
        s = self._strip_punctuation(text)
        changed = True
        while changed:
            changed = False
            for prefix in HONORIFIC_PREFIXES:
                if s.startswith(prefix):
                    s = s[len(prefix):].strip()
                    changed = True
        return s

    def _normalize_dept_phrase(self, text: str) -> str:
        s = self._strip_punctuation(text)
        if s in DEPARTMENT_ALIASES:
            return s
        changed = True
        while changed:
            changed = False
            for prefix in DEPT_ONLY_PREFIXES:
                if s.startswith(prefix):
                    s = s[len(prefix):].strip()
                    changed = True
                    if s in DEPARTMENT_ALIASES:
                        return s
        return s

    def resolve_mention(self, mention: str) -> Dict[str, Any]:
        """
        Đối chiếu một cụm tên/phòng ban/chức danh tiếng Việt với bảng employees.
        Thứ tự ưu tiên:
          0. Phát hiện cụm mơ hồ ("ngẫu nhiên", "bất kỳ"...) -> không tự chọn bừa.
          1. Khớp chính xác chức danh (VD: "Trưởng phòng Kỹ thuật", "Giám đốc").
          2. Khớp chính xác họ tên đầy đủ.
          3. Khớp tên gọi ngắn (VD: "Minh", "Nam", "Đức Anh").
          4. Khớp cụm phòng ban thuần (VD: "team Dev", "phòng Kỹ thuật", "Ban Giám đốc").
          5. Khớp một phần theo token (VD: "Nam bên Kinh doanh", "Trần Hoài Nam (Kinh doanh)", "Nam team Dev").
        """
        raw_clean = self._strip_punctuation(mention)
        cleaned = self._normalize_mention(mention)

        if not raw_clean:
            return {"status": "not_found", "match_type": None, "employees": []}

        # 0. Chặn các cụm từ mơ hồ / ngẫu nhiên
        if any(vp in raw_clean for vp in VAGUE_PHRASES):
            return {"status": "not_found", "match_type": "vague", "employees": []}

        employees = self.get_all_employees()

        # 0b. Khớp toàn công ty (nếu người dùng mời rõ toàn công ty)
        if raw_clean in ALL_COMPANY_PHRASES:
            return {"status": "matched", "match_type": "all_company", "employees": employees}

        # 1. Kiểm tra khớp chính xác chức danh (VD: "Giám đốc", "Phó Giám đốc", "Trưởng phòng Kỹ thuật")
        exact_role = [
            e for e in employees
            if e["role_title"].lower() == raw_clean or e["role_title"].lower() == cleaned
        ]
        if len(exact_role) == 1:
            return {"status": "matched", "match_type": "role", "employees": exact_role}
        if len(exact_role) > 1:
            return {"status": "ambiguous", "match_type": "role", "employees": exact_role}

        # 2. Kiểm tra khớp họ tên đầy đủ
        exact_full = [e for e in employees if e["full_name"].lower() == cleaned]
        if len(exact_full) == 1:
            return {"status": "matched", "match_type": "full_name", "employees": exact_full}

        # 3. Kiểm tra khớp tên gọi ngắn (VD: "Minh", "Nam", "Đức Anh")
        short_matches = [e for e in employees if e["short_name"].lower() == cleaned]
        if len(short_matches) == 1:
            return {"status": "matched", "match_type": "short_name", "employees": short_matches}
        if len(short_matches) > 1:
            return {"status": "ambiguous", "match_type": "short_name", "employees": short_matches}

        # 4. Chỉ mở rộng phòng ban khi là cụm phòng ban thuần (không lẫn tên người/chức danh/số lượng)
        dept_candidate = self._normalize_dept_phrase(mention)
        if dept_candidate in DEPARTMENT_ALIASES:
            dept_name = DEPARTMENT_ALIASES[dept_candidate]
            dept_members = [e for e in employees if e["department"] == dept_name]
            if dept_members:
                return {"status": "matched", "match_type": "department", "employees": dept_members}

        # 5. Kiểm tra khớp một phần (VD: "Nam bên Kinh doanh", "Trần Hoài Nam (Kinh doanh)", "Nam team Dev")
        stopwords = {"bên", "phòng", "team", "nhóm", "bộ", "phận", "của", "ở", "anh", "chị", "em", "bạn", "ông", "bà", "sếp"}
        raw_tokens = [t for t in cleaned.split() if len(t) > 1 and t not in stopwords]
        tokens: List[str] = []
        for tok in raw_tokens:
            mapped = TOKEN_DEPT_MAP.get(tok, tok)
            tokens.extend(mapped.split())

        partial_matches = []
        for e in employees:
            haystack = self._strip_punctuation(f"{e['full_name']} {e['department']} {e['role_title']}")
            if tokens and all(tok in haystack for tok in tokens):
                partial_matches.append(e)

        if len(partial_matches) == 1:
            return {"status": "matched", "match_type": "partial", "employees": partial_matches}
        if len(partial_matches) > 1:
            return {"status": "ambiguous", "match_type": "partial", "employees": partial_matches}

        return {"status": "not_found", "match_type": None, "employees": []}

    def _hydrate_meetings(self, conn: sqlite3.Connection, rows: List[sqlite3.Row]) -> List[Dict[str, Any]]:
        results = []
        for row in rows:
            meeting = dict(row)
            parts = conn.execute(
                """
                SELECT e.id, e.full_name, e.short_name, e.department, e.seniority_level
                FROM meeting_participants mp
                JOIN employees e ON mp.employee_id = e.id
                WHERE mp.meeting_id = ?
                ORDER BY e.seniority_level DESC, e.id ASC
                """,
                (meeting["id"],),
            ).fetchall()
            part_list = [dict(p) for p in parts]
            meeting["participants"] = part_list
            meeting["participant_ids"] = [p["id"] for p in part_list]
            meeting["max_seniority"] = max((p["seniority_level"] for p in part_list), default=1)
            results.append(meeting)
        return results

    def get_meeting_by_id(self, meeting_id: int, status: Optional[str] = "scheduled") -> Optional[Dict[str, Any]]:
        """Tra cứu chi tiết 1 cuộc họp theo mã định danh #ID."""
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    """
                    SELECT m.*, r.name AS room_name, r.capacity AS room_capacity,
                           r.has_projector AS room_has_projector, r.has_video_conf AS room_has_video_conf
                    FROM meetings m
                    LEFT JOIN rooms r ON m.room_id = r.id
                    WHERE m.id = ? AND m.status = ?
                    """,
                    (meeting_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT m.*, r.name AS room_name, r.capacity AS room_capacity,
                           r.has_projector AS room_has_projector, r.has_video_conf AS room_has_video_conf
                    FROM meetings m
                    LEFT JOIN rooms r ON m.room_id = r.id
                    WHERE m.id = ?
                    """,
                    (meeting_id,),
                ).fetchall()
            hydrated = self._hydrate_meetings(conn, rows)
            return hydrated[0] if hydrated else None

    def get_meetings_in_range(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        status: str = "scheduled",
    ) -> List[Dict[str, Any]]:
        """Lấy danh sách cuộc họp kèm danh sách người tham gia, phòng và thiết bị phòng."""
        with self._connect() as conn:
            if start_date:
                end_date = end_date or start_date
                start_iso = f"{start_date}T00:00:00"
                end_iso = f"{end_date}T23:59:59"
                rows = conn.execute(
                    """
                    SELECT m.*, r.name AS room_name, r.capacity AS room_capacity,
                           r.has_projector AS room_has_projector, r.has_video_conf AS room_has_video_conf
                    FROM meetings m
                    LEFT JOIN rooms r ON m.room_id = r.id
                    WHERE m.status = ?
                      AND m.start_time >= ?
                      AND m.start_time <= ?
                    ORDER BY m.start_time ASC
                    """,
                    (status, start_iso, end_iso),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT m.*, r.name AS room_name, r.capacity AS room_capacity,
                           r.has_projector AS room_has_projector, r.has_video_conf AS room_has_video_conf
                    FROM meetings m
                    LEFT JOIN rooms r ON m.room_id = r.id
                    WHERE m.status = ?
                    ORDER BY m.start_time ASC
                    """,
                    (status,),
                ).fetchall()
            return self._hydrate_meetings(conn, rows)

    def _clean_meeting_keyword(self, keyword: str) -> str:
        s = self._strip_punctuation(keyword)
        for phrase in MEETING_NOISE_PHRASES:
            s = re.sub(rf"\b{re.escape(phrase)}\b", " ", s)
        return re.sub(r"\s+", " ", s).strip()

    def find_meetings(
        self,
        meeting_id: Optional[int] = None,
        keyword: Optional[str] = None,
        target_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Tìm cuộc họp đang hoạt động theo mã #ID hoặc từ khóa mờ (tự bỏ từ nhiễu 'họp', 'lịch', 'cuộc họp').
        """
        if meeting_id is not None:
            found = self.get_meeting_by_id(int(meeting_id), status="scheduled")
            return [found] if found else []

        meetings = self.get_meetings_in_range(target_date, target_date) if target_date else self.get_meetings_in_range()
        if not keyword or not keyword.strip():
            return meetings if (target_date and len(meetings) == 1) else []

        raw_kw = self._strip_punctuation(keyword)
        clean_kw = self._clean_meeting_keyword(keyword)
        kw_tokens = [t for t in clean_kw.split() if len(t) > 1]

        exact_sub_matches: List[Dict[str, Any]] = []
        token_matches: List[Dict[str, Any]] = []

        for m in meetings:
            title_norm = self._strip_punctuation(m["title"])
            if (raw_kw and raw_kw in title_norm) or (clean_kw and clean_kw in title_norm):
                exact_sub_matches.append(m)
            elif kw_tokens and all(tok in title_norm for tok in kw_tokens):
                token_matches.append(m)

        return exact_sub_matches if exact_sub_matches else token_matches

    def create_meeting(
        self,
        title: str,
        organizer_id: int,
        room_id: Optional[int],
        start_time: str,
        end_time: str,
        participant_ids: List[int],
        priority: int = 2,
        is_locked: int = 0,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO meetings (title, organizer_id, room_id, start_time, end_time, priority, is_locked, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled')
                """,
                (title, organizer_id, room_id, start_time, end_time, priority, is_locked),
            )
            meeting_id = cur.lastrowid
            unique_parts = sorted(set(participant_ids))
            conn.executemany(
                "INSERT INTO meeting_participants (meeting_id, employee_id, is_required) VALUES (?, ?, 1)",
                [(meeting_id, eid) for eid in unique_parts],
            )
            return int(meeting_id)

    def apply_schedule_changes(
        self,
        new_meeting: Optional[Dict[str, Any]] = None,
        rescheduled_meetings: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[int]:
        """
        Thực thi nguyên tử (atomic transaction): vừa dời các lịch cũ (nếu có) vừa tạo lịch mới.
        """
        rescheduled_meetings = rescheduled_meetings or []
        created_id = None
        with self._connect() as conn:
            for item in rescheduled_meetings:
                conn.execute(
                    """
                    UPDATE meetings
                    SET start_time = ?, end_time = ?, room_id = COALESCE(?, room_id)
                    WHERE id = ?
                    """,
                    (item["new_start_time"], item["new_end_time"], item.get("new_room_id"), item["id"]),
                )

            if new_meeting:
                cur = conn.execute(
                    """
                    INSERT INTO meetings (title, organizer_id, room_id, start_time, end_time, priority, is_locked, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled')
                    """,
                    (
                        new_meeting["title"],
                        new_meeting["organizer_id"],
                        new_meeting["room_id"],
                        new_meeting["start_time"],
                        new_meeting["end_time"],
                        new_meeting.get("priority", 2),
                        new_meeting.get("is_locked", 0),
                    ),
                )
                created_id = int(cur.lastrowid)
                unique_parts = sorted(set(new_meeting["participant_ids"]))
                conn.executemany(
                    "INSERT INTO meeting_participants (meeting_id, employee_id, is_required) VALUES (?, ?, 1)",
                    [(created_id, eid) for eid in unique_parts],
                )
        return created_id

    def cancel_meeting(self, meeting_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE meetings SET status = 'cancelled' WHERE id = ? AND status = 'scheduled'",
                (meeting_id,),
            )
            return cur.rowcount > 0

    @staticmethod
    def _detect_meeting_conflicts(meetings: List[Dict[str, Any]]) -> List[str]:
        """Kiểm tra xung đột cứng (trùng phòng hoặc trùng nhân sự) trên một danh sách cuộc họp."""
        conflicts: List[str] = []
        for i in range(len(meetings)):
            for j in range(i + 1, len(meetings)):
                m1, m2 = meetings[i], meetings[j]
                if m1["start_time"] < m2["end_time"] and m2["start_time"] < m1["end_time"]:
                    if m1.get("room_id") is not None and m1.get("room_id") == m2.get("room_id"):
                        conflicts.append(
                            f"Trùng phòng {m1.get('room_name')}: #{m1.get('id', 'NEW')} và #{m2.get('id', 'NEW')}"
                        )
                    shared_emps = set(m1.get("participant_ids") or []) & set(
                        m2.get("participant_ids") or []
                    )
                    if shared_emps:
                        conflicts.append(
                            f"Trùng nhân sự {sorted(shared_emps)}: #{m1.get('id', 'NEW')} và #{m2.get('id', 'NEW')}"
                        )
        return conflicts

    def check_conflicts(self, start_date: str, end_date: str) -> List[str]:
        """Hàm kiểm tra độc lập đảm bảo CSDL hiện tại có 0 xung đột cứng."""
        meetings = self.get_meetings_in_range(start_date, end_date)
        return self._detect_meeting_conflicts(meetings)

    def get_dashboard_metrics(
        self,
        start_date: str = DEMO_DISPLAY_START,
        end_date: str = DEMO_DISPLAY_END,
    ) -> Dict[str, Any]:
        """
        Đọc 100% số liệu thật từ SQLite cho Sidebar Footer và 4 thẻ KPI Màn hình 1.
        Không dùng số liệu cứng hoặc trang trí.
        """
        scheduled_meetings = self.get_meetings_in_range(start_date, end_date, status="scheduled")
        cancelled_meetings = self.get_meetings_in_range(start_date, end_date, status="cancelled")
        conflicts = self._detect_meeting_conflicts(scheduled_meetings)
        locked_count = sum(1 for m in scheduled_meetings if int(m.get("is_locked") or 0) == 1)

        with self._connect() as conn:
            employees_count = int(conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0])
            rooms_count = int(conn.execute("SELECT COUNT(*) FROM rooms").fetchone()[0])

        return {
            "start_date": start_date,
            "end_date": end_date,
            "scheduled_meetings_count": len(scheduled_meetings),
            "cancelled_meetings_count": len(cancelled_meetings),
            "locked_meetings_count": locked_count,
            "conflicts": conflicts,
            "conflict_count": len(conflicts),
            "is_conflict_free": len(conflicts) == 0,
            "employees_count": employees_count,
            "rooms_count": rooms_count,
        }

    def get_day_comparison_snapshot(
        self,
        target_date: str,
        pending_action: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Tạo ảnh chụp đối chiếu 1 ngày (Trước -> Sau) trong bộ nhớ (không ghi xuống SQLite)
        phục vụ Dải đối chiếu lịch 08:30-17:30 và kiểm chứng xung đột của Màn hình Sandbox.
        """
        before_raw = self.get_meetings_in_range(target_date, target_date, status="scheduled")
        before_conflicts = self._detect_meeting_conflicts(before_raw)
        before_meetings = [dict(m, change_type="existing") for m in before_raw]

        if not pending_action:
            return {
                "target_date": target_date,
                "before_meetings": before_meetings,
                "after_meetings": [dict(m, change_type="unchanged") for m in before_raw],
                "removed_meetings": [],
                "before_conflicts": before_conflicts,
                "before_conflict_count": len(before_conflicts),
                "after_conflicts": before_conflicts,
                "after_conflict_count": len(before_conflicts),
                "is_after_conflict_free": len(before_conflicts) == 0,
            }

        after_by_id: Dict[int, Dict[str, Any]] = {
            int(m["id"]): dict(m, change_type="unchanged") for m in before_raw
        }
        removed_meetings: List[Dict[str, Any]] = []
        extra_new_meetings: List[Dict[str, Any]] = []

        atype = pending_action.get("type")

        if atype in ("create", "reschedule"):
            moves: List[Dict[str, Any]] = []
            if atype == "reschedule" and pending_action.get("target_meeting"):
                moves.append(pending_action["target_meeting"])
            moves.extend(pending_action.get("rescheduled_meetings") or [])

            for move in moves:
                mid = int(move["id"])
                base_m = after_by_id.pop(mid, None)
                if base_m is not None:
                    removed_meetings.append(dict(base_m, change_type="moved_from"))
                else:
                    base_m = self.get_meeting_by_id(mid, status="scheduled")

                new_start = move["new_start_time"]
                if new_start[:10] == target_date:
                    updated = dict(base_m or {})
                    updated.update(
                        {
                            "id": mid,
                            "title": move["title"],
                            "start_time": new_start,
                            "end_time": move["new_end_time"],
                            "room_id": move.get("new_room_id", updated.get("room_id")),
                            "room_name": move.get("new_room_name", updated.get("room_name")),
                            "participant_ids": updated.get("participant_ids") or [],
                            "change_type": "moved_to",
                        }
                    )
                    after_by_id[mid] = updated

        if atype == "create" and pending_action.get("new_meeting"):
            nm = pending_action["new_meeting"]
            if nm["start_time"][:10] == target_date:
                extra_new_meetings.append(
                    {
                        "id": None,
                        "title": nm["title"],
                        "organizer_id": nm.get("organizer_id"),
                        "room_id": nm.get("room_id"),
                        "room_name": nm.get("room_name"),
                        "start_time": nm["start_time"],
                        "end_time": nm["end_time"],
                        "priority": nm.get("priority", 2),
                        "is_locked": nm.get("is_locked", 0),
                        "participant_ids": list(nm.get("participant_ids") or []),
                        "change_type": "new",
                    }
                )

        if atype == "cancel" and pending_action.get("meeting"):
            cancel_m = pending_action["meeting"]
            cancel_id = int(cancel_m["id"])
            removed = after_by_id.pop(cancel_id, None)
            if removed is not None:
                removed_meetings.append(dict(removed, change_type="cancelled"))

        after_meetings = sorted(
            list(after_by_id.values()) + extra_new_meetings,
            key=lambda m: (m["start_time"], str(m.get("id") or "")),
        )
        after_conflicts = self._detect_meeting_conflicts(after_meetings)

        return {
            "target_date": target_date,
            "before_meetings": before_meetings,
            "after_meetings": after_meetings,
            "removed_meetings": removed_meetings,
            "before_conflicts": before_conflicts,
            "before_conflict_count": len(before_conflicts),
            "after_conflicts": after_conflicts,
            "after_conflict_count": len(after_conflicts),
            "is_after_conflict_free": len(after_conflicts) == 0,
        }


if __name__ == "__main__":
    repo = SchedulerRepository()
    print("--- Kiểm tra nhanh Repository ---")
    print("1. Tra 'team Dev':", [e["full_name"] for e in repo.resolve_mention("team Dev")["employees"]])
    print("2. Tra 'Trưởng phòng Kỹ thuật':", [e["full_name"] for e in repo.resolve_mention("Trưởng phòng Kỹ thuật")["employees"]])
    print("3. Tra 'Trần Hoài Nam (Kinh doanh)':", [e["full_name"] for e in repo.resolve_mention("Trần Hoài Nam (Kinh doanh)")["employees"]])
    print("4. Kiểm tra xung đột toàn 2 tuần mẫu:", repo.check_conflicts(DEMO_DISPLAY_START, DEMO_DISPLAY_END))
    print("5. Chỉ số thật SQLite (get_dashboard_metrics):", repo.get_dashboard_metrics())
