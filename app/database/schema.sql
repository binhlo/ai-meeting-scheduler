PRAGMA foreign_keys = ON;

DROP TABLE IF EXISTS meeting_participants;
DROP TABLE IF EXISTS meetings;
DROP TABLE IF EXISTS rooms;
DROP TABLE IF EXISTS employees;

-- 1. Bảng nhân sự doanh nghiệp
CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    short_name TEXT NOT NULL,           -- Tên gọi ngắn (VD: Minh, Nam)
    email TEXT UNIQUE NOT NULL,
    department TEXT NOT NULL,           -- Ban Giám đốc, Kỹ thuật, Kinh doanh, Nhân sự
    role_title TEXT NOT NULL,           -- Giám đốc, Trưởng phòng, Kỹ sư...
    seniority_level INTEGER NOT NULL    -- 1: Nhân viên, 2: Quản lý, 3: Ban Giám đốc
);

-- 2. Bảng phòng họp và thiết bị
CREATE TABLE rooms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    capacity INTEGER NOT NULL,
    has_projector INTEGER DEFAULT 0,    -- 1: Có máy chiếu, 0: Không
    has_video_conf INTEGER DEFAULT 0    -- 1: Có thiết bị họp trực tuyến
);

-- 3. Bảng lịch họp
CREATE TABLE meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    organizer_id INTEGER NOT NULL,
    room_id INTEGER,
    start_time TEXT NOT NULL,           -- ISO-8601: YYYY-MM-DDTHH:MM:SS
    end_time TEXT NOT NULL,             -- ISO-8601: YYYY-MM-DDTHH:MM:SS
    priority INTEGER DEFAULT 2,         -- 1: Thấp, 2: Trung bình, 3: Cao, 4: Khẩn cấp
    is_locked INTEGER DEFAULT 0,        -- 1: Cố định (không được phép tự dời)
    status TEXT DEFAULT 'scheduled',    -- scheduled | cancelled
    FOREIGN KEY (organizer_id) REFERENCES employees(id),
    FOREIGN KEY (room_id) REFERENCES rooms(id)
);

-- 4. Bảng liên kết cuộc họp - người tham gia
CREATE TABLE meeting_participants (
    meeting_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    is_required INTEGER DEFAULT 1,
    PRIMARY KEY (meeting_id, employee_id),
    FOREIGN KEY (meeting_id) REFERENCES meetings(id) ON DELETE CASCADE,
    FOREIGN KEY (employee_id) REFERENCES employees(id)
);