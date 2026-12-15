import math
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from app.config import (
    AFTERNOON_SLOTS,
    DEMO_ANCHOR_DATETIME,
    MORNING_SLOTS,
    SLOT_MINUTES,
    WORKDAY_START_HOUR,
    WORKDAY_START_MINUTE,
)

WORKDAY_START_TOTAL_MINUTES = WORKDAY_START_HOUR * 60 + WORKDAY_START_MINUTE


def hhmm_to_slot(hhmm: str, round_up: bool = False) -> int:
    """
    Chuyển 'HH:MM' sang chỉ số khe 15 phút tính từ 08:30.
    - round_up=True (dùng cho window_start): làm tròn LÊN để không xếp sớm hơn giờ yêu cầu.
    - round_up=False (dùng cho window_end): làm tròn XUỐNG để không xếp trễ hơn giờ yêu cầu.
    """
    hour, minute = map(int, hhmm.strip().split(":")[:2])
    delta = (hour * 60 + minute) - WORKDAY_START_TOTAL_MINUTES
    if round_up:
        return math.ceil(delta / SLOT_MINUTES)
    return delta // SLOT_MINUTES


def iso_to_slot(iso_str: str) -> int:
    """Chuyển 'YYYY-MM-DDTHH:MM:SS' sang chỉ số khe 15 phút trong ngày."""
    dt = datetime.fromisoformat(iso_str)
    total_minutes = dt.hour * 60 + dt.minute
    return (total_minutes - WORKDAY_START_TOTAL_MINUTES) // SLOT_MINUTES


def slot_to_iso(date_str: str, slot: int) -> str:
    """Chuyển ngày và chỉ số khe sang chuỗi ISO-8601."""
    base_dt = datetime.fromisoformat(f"{date_str}T{WORKDAY_START_HOUR:02d}:{WORKDAY_START_MINUTE:02d}:00")
    target_dt = base_dt + timedelta(minutes=slot * SLOT_MINUTES)
    return target_dt.strftime("%Y-%m-%dT%H:%M:%S")


def slot_to_hhmm(slot: int) -> str:
    """Chuyển chỉ số khe sang chuỗi 'HH:MM' dễ đọc."""
    total_minutes = WORKDAY_START_TOTAL_MINUTES + slot * SLOT_MINUTES
    return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def minutes_to_slots(duration_minutes: int) -> int:
    """Chuyển thời lượng (phút) sang số khe 15 phút (báo lỗi nếu <= 0)."""
    if duration_minutes <= 0:
        raise ValueError("Thời lượng cuộc họp phải lớn hơn 0 phút.")
    return math.ceil(duration_minutes / SLOT_MINUTES)


def is_weekend(date_str: str) -> bool:
    """Kiểm tra ngày có rơi vào Thứ Bảy (5) hoặc Chủ Nhật (6) không."""
    return datetime.fromisoformat(date_str[:10]).weekday() >= 5


def is_past_date(date_str: str, anchor_iso: str = DEMO_ANCHOR_DATETIME) -> bool:
    """Kiểm tra ngày yêu cầu có nằm trước ngày hiện tại giả lập không."""
    target = datetime.fromisoformat(date_str[:10]).date()
    anchor = datetime.fromisoformat(anchor_iso).date()
    return target < anchor


def min_start_slot_for_date(date_str: str, anchor_iso: str = DEMO_ANCHOR_DATETIME) -> Optional[int]:
    """Nếu đặt lịch trong đúng ngày hiện tại, trả về khe bắt đầu tối thiểu (làm tròn lên theo giờ hiện tại)."""
    target = datetime.fromisoformat(date_str[:10]).date()
    anchor = datetime.fromisoformat(anchor_iso)
    if target == anchor.date():
        return hhmm_to_slot(anchor.strftime("%H:%M"), round_up=True)
    return None


def valid_start_intervals(
    duration_slots: int,
    window_start: Optional[str] = None,
    window_end: Optional[str] = None,
    min_slot: Optional[int] = None,
) -> List[Tuple[int, int]]:
    """
    Trả về danh sách các đoạn [min_start, max_start] hợp lệ cho khe bắt đầu,
    đảm bảo cuộc họp nằm trong giờ hành chính, không vắt qua giờ nghỉ trưa
    và không bắt đầu trước min_slot (nếu có).
    """
    win_s = hhmm_to_slot(window_start, round_up=True) if window_start else MORNING_SLOTS[0]
    if min_slot is not None:
        win_s = max(win_s, min_slot)
    win_e = hhmm_to_slot(window_end, round_up=False) if window_end else AFTERNOON_SLOTS[1]

    intervals: List[Tuple[int, int]] = []
    for session_start, session_end in (MORNING_SLOTS, AFTERNOON_SLOTS):
        s_lo = max(session_start, win_s)
        s_hi = min(session_end, win_e) - duration_slots
        if s_lo <= s_hi:
            intervals.append((s_lo, s_hi))
    return intervals
