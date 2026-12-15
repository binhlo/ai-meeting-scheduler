import sqlite3
from contextlib import closing
from pathlib import Path
from app.config import DB_PATH, SCHEMA_PATH


EMPLOYEES_DATA = [
    # (id, full_name, short_name, email, department, role_title, seniority_level)
    (1, "Nguyễn Quang Minh", "Minh", "minh.nq@company.vn", "Ban Giám đốc", "Giám đốc", 3),
    (2, "Lê Thu Hương", "Hương", "huong.lt@company.vn", "Ban Giám đốc", "Phó Giám đốc", 3),
    (3, "Phạm Đức Anh", "Đức Anh", "anh.pd@company.vn", "Kỹ thuật", "Trưởng phòng Kỹ thuật", 2),
    (4, "Nguyễn Văn Nam", "Nam", "nam.nv@company.vn", "Kỹ thuật", "Kỹ sư Backend", 1),
    (5, "Trần Minh Tuấn", "Tuấn", "tuan.tm@company.vn", "Kỹ thuật", "Kỹ sư AI", 1),
    (6, "Vũ Thị Linh", "Linh", "linh.vt@company.vn", "Kỹ thuật", "Kỹ sư Frontend", 1),
    (7, "Đỗ Hoàng Long", "Long", "long.dh@company.vn", "Kỹ thuật", "QA Engineer", 1),
    (8, "Hoàng Thị Lan", "Lan", "lan.ht@company.vn", "Kinh doanh", "Trưởng phòng Kinh doanh", 2),
    (9, "Trần Hoài Nam", "Nam", "nam.th@company.vn", "Kinh doanh", "Chuyên viên Kinh doanh", 1),
    (10, "Bùi Quốc Bảo", "Bảo", "bao.bq@company.vn", "Kinh doanh", "Chuyên viên Kinh doanh", 1),
    (11, "Ngô Hải Yến", "Yến", "yen.nh@company.vn", "Kinh doanh", "Chăm sóc Khách hàng", 1),
    (12, "Đặng Thùy Trang", "Trang", "trang.dt@company.vn", "Nhân sự", "Trưởng phòng Nhân sự", 2),
    (13, "Lý Khánh Huyền", "Huyền", "huyen.lk@company.vn", "Nhân sự", "Chuyên viên Tuyển dụng", 1),
    (14, "Phan Gia Huy", "Huy", "huy.pg@company.vn", "Nhân sự", "Hành chính", 1),
    (15, "Đinh Trung Kiên", "Kiên", "kien.dt@company.vn", "Kinh doanh", "Chuyên viên Marketing", 1),
]

ROOMS_DATA = [
    # (id, name, capacity, has_projector, has_video_conf)
    (1, "Phòng Hoa Sen", 4, 0, 0),
    (2, "Phòng Sao Mai", 8, 1, 0),
    (3, "Phòng Bạch Dương", 12, 1, 1),
    (4, "Hội trường Lớn", 20, 1, 1),
]

# Các cuộc họp nền tuần 15/03/2027 (Thứ Hai) -> 19/03/2027 (Thứ Sáu)
# (title, organizer_id, room_id, start_time, end_time, priority, is_locked, participant_ids)
MEETINGS_DATA = [
    # --- THỨ HAI (2027-03-15) ---
    ("Giao ban đầu tuần Ban Giám đốc & Trưởng phòng", 1, 2, "2027-03-15T08:30:00", "2027-03-15T09:30:00", 3, 1, [1, 2, 3, 8, 12]),
    ("Lập kế hoạch Sprint tuần mới", 3, 2, "2027-03-15T09:45:00", "2027-03-15T10:45:00", 2, 0, [3, 4, 5, 6, 7]),
    ("Rà soát chỉ tiêu bán hàng tháng 3", 8, 3, "2027-03-15T10:00:00", "2027-03-15T11:00:00", 2, 0, [8, 9, 10, 11, 15]),
    ("Phỏng vấn ứng viên Backend", 12, 1, "2027-03-15T14:00:00", "2027-03-15T15:30:00", 3, 1, [3, 12, 13]),
    ("Trao đổi quy trình chăm sóc khách hàng", 8, 2, "2027-03-15T15:30:00", "2027-03-15T16:30:00", 1, 0, [8, 11, 15]),

    # --- THỨ BA (2027-03-16): Cài sẵn bẫy xung đột chiều cho Kịch bản 3 ---
    ("Họp cập nhật tiến độ tuyển dụng", 12, 1, "2027-03-16T08:30:00", "2027-03-16T09:30:00", 2, 0, [12, 13, 14]),
    ("Trao đổi báo giá khách hàng mới", 8, 1, "2027-03-16T10:00:00", "2027-03-16T11:00:00", 2, 0, [8, 9, 10]),
    # Chiều Thứ Ba: Anh Minh (1) bận cố định 13:30-15:00 và 16:15-17:30; Team Kỹ thuật bận 15:00-16:15 bởi lịch ưu tiên thấp (dời được)
    ("Họp duyệt ngân sách quý II", 1, 3, "2027-03-16T13:30:00", "2027-03-16T15:00:00", 3, 1, [1, 2, 8, 12]),
    ("Chia sẻ công cụ nội bộ team Kỹ thuật", 4, 2, "2027-03-16T15:00:00", "2027-03-16T16:15:00", 1, 0, [3, 4, 5, 6, 7]),
    ("Đón tiếp đối tác chiến lược", 1, 3, "2027-03-16T16:15:00", "2027-03-16T17:30:00", 4, 1, [1, 2, 10]),

    # --- THỨ TƯ (2027-03-17): Cài sẵn lịch cố định sáng Giám đốc cho Kịch bản 4 ---
    ("Review code module thanh toán", 3, 2, "2027-03-17T09:00:00", "2027-03-17T10:00:00", 2, 0, [3, 4, 5]),
    ("Họp ký kết hợp đồng đối tác Nhật Bản", 1, 3, "2027-03-17T09:30:00", "2027-03-17T11:00:00", 4, 1, [1, 2, 8, 9]),
    ("Họp đánh giá KPI thử việc", 12, 1, "2027-03-17T14:00:00", "2027-03-17T15:00:00", 2, 0, [12, 13, 6]),
    ("Cập nhật chiến dịch Marketing", 8, 2, "2027-03-17T15:30:00", "2027-03-17T16:30:00", 2, 0, [8, 11, 15]),

    # --- THỨ NĂM (2027-03-18): Chiều còn khe trống đẹp cho Kịch bản 1 ---
    ("Đào tạo an toàn thông tin nội bộ", 12, 4, "2027-03-18T08:30:00", "2027-03-18T10:00:00", 2, 1, [4, 5, 6, 7, 9, 10, 11, 13, 14, 15]),
    ("Họp định hướng sản phẩm quý II", 1, 2, "2027-03-18T10:30:00", "2027-03-18T11:30:00", 3, 0, [1, 2, 3, 8]),
    ("Đồng bộ API với đối tác tích hợp", 3, 2, "2027-03-18T13:30:00", "2027-03-18T14:30:00", 2, 0, [3, 4, 7]),
    ("Họp khách hàng phản hồi tính năng", 8, 1, "2027-03-18T14:30:00", "2027-03-18T15:30:00", 3, 0, [8, 9, 11]),

    # --- THỨ SÁU (2027-03-19) ---
    ("Demo sản phẩm nội bộ cuối tuần", 3, 3, "2027-03-19T09:00:00", "2027-03-19T10:30:00", 3, 0, [1, 2, 3, 4, 5, 6, 7, 8]),
    ("Tổng kết công tác hành chính nhân sự", 12, 1, "2027-03-19T14:00:00", "2027-03-19T15:00:00", 2, 0, [12, 13, 14]),
    ("Tổng kết doanh số tuần", 8, 2, "2027-03-19T15:30:00", "2027-03-19T16:30:00", 2, 0, [2, 8, 9, 10, 11, 15]),
]


def init_and_seed_db(db_path: Path = DB_PATH) -> None:
    """Tạo mới lược đồ SQLite và nạp toàn bộ dữ liệu mẫu."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")

    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(schema_sql)

        conn.executemany(
            """
            INSERT INTO employees (id, full_name, short_name, email, department, role_title, seniority_level)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            EMPLOYEES_DATA,
        )

        conn.executemany(
            """
            INSERT INTO rooms (id, name, capacity, has_projector, has_video_conf)
            VALUES (?, ?, ?, ?, ?)
            """,
            ROOMS_DATA,
        )

        for title, org_id, room_id, start_t, end_t, prio, locked, part_ids in MEETINGS_DATA:
            cur = conn.execute(
                """
                INSERT INTO meetings (title, organizer_id, room_id, start_time, end_time, priority, is_locked, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled')
                """,
                (title, org_id, room_id, start_t, end_t, prio, locked),
            )
            meeting_id = cur.lastrowid
            conn.executemany(
                """
                INSERT INTO meeting_participants (meeting_id, employee_id, is_required)
                VALUES (?, ?, 1)
                """,
                [(meeting_id, emp_id) for emp_id in part_ids],
            )
        conn.commit()


if __name__ == "__main__":
    init_and_seed_db()
    print(f"Đã khởi tạo CSDL mẫu thành công tại: {DB_PATH}")
    print(f"- Nhân sự: {len(EMPLOYEES_DATA)}")
    print(f"- Phòng họp: {len(ROOMS_DATA)}")
    print(f"- Cuộc họp nền: {len(MEETINGS_DATA)}")