import html
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import streamlit as st
from streamlit_calendar import calendar

# Đảm bảo Python luôn nhận diện được gói `app` khi chạy từ thư mục gốc hoặc `ui/`
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.agent.graph import confirm_agent_action, run_agent_turn
from app.agent.llm_factory import classify_llm_error_friendly
from app.agent.prompts import build_extraction_prompt
from app.agent.schemas import SchedulingRequest
from app.config import (
    AVAILABLE_CLOUD_MODELS,
    DEFAULT_CLOUD_MODEL,
    DEMO_ANCHOR_DATETIME,
    DEMO_DISPLAY_END,
    DEMO_DISPLAY_START,
    DEMO_WEEK_START,
    FALLBACK_CLOUD_MODEL,
    LLM_TIMEOUT_SECONDS,
    SLOT_MINUTES,
)
from app.database.repository import SchedulerRepository

st.set_page_config(
    page_title="AI Meeting Scheduler — Demo v1.2",
    layout="wide",
    initial_sidebar_state="expanded",
)

NAV_PAGES = [
    "Lịch & Điều phối",
    "Kiến trúc Agent",
    "Ràng buộc & Mã nguồn",
    "Kiểm thử & Sandbox",
]

PRIORITY_LABELS = {
    1: "Thấp",
    2: "Bình thường",
    3: "Cao",
    4: "Khẩn cấp",
}

MAIN_DEMO_PROMPTS: List[Tuple[str, str]] = [
    (
        "TC01 · Đặt lịch",
        "Xếp họp review kỹ thuật 1 tiếng chiều thứ Năm với team Dev, cần phòng có máy chiếu",
    ),
    (
        "TC02 · Trùng tên",
        "Đặt lịch gặp Nam sáng mai",
    ),
    (
        "TC03 · Họp khẩn",
        "Xếp gấp cuộc họp xử lý sự cố 1 tiếng chiều thứ Ba với Giám đốc và team Dev",
    ),
    (
        "TC04 · Lịch khóa",
        "Đặt họp trao đổi chiến lược 2 tiếng sáng thứ Tư từ 9h đến 11h với Giám đốc và anh Đức Anh",
    ),
]

V12_QUICK_PROMPTS: List[Tuple[str, str]] = [
    (
        "TC11 · Dời #11 tuần sau",
        "Dời cuộc họp #11 sang 9h sáng thứ Ba tuần sau",
    ),
    (
        "TC08 · Hủy tổng kết",
        "Hủy họp tổng kết",
    ),
    (
        "TC07 · Xem lịch Thứ Sáu",
        "Xem lịch họp ngày thứ Sáu",
    ),
]

SANDBOX_SCENARIOS: List[Dict[str, str]] = [
    {
        "id": "TC03",
        "title": "TC03 · Họp khẩn dời #9",
        "desc": "Kiểm chứng ưu tiên Khẩn cấp (4) tự động điều phối lịch ưu tiên Thấp (#9) mà không chạm lịch cố định.",
        "prompt": "Xếp gấp cuộc họp xử lý sự cố 1 tiếng chiều thứ Ba với Giám đốc và team Dev",
        "mode": "agent",
    },
    {
        "id": "TC04",
        "title": "TC04 · Đụng #12 + 3 gợi ý",
        "desc": "Kiểm chứng chặn đè lịch cố định #12 (INFEASIBLE) và sinh tối đa 3 khung giờ thay thế cùng ngày.",
        "prompt": "Đặt họp trao đổi chiến lược 2 tiếng sáng thứ Tư từ 9h đến 11h với Giám đốc và anh Đức Anh",
        "mode": "agent",
    },
    {
        "id": "TC11",
        "title": "TC11 · Dời #11 sang Tuần 2",
        "desc": "Kiểm chứng ngày tương đối 'thứ Ba tuần sau' (23/03/2027) và UPDATE trực tiếp theo mã #11.",
        "prompt": "Dời cuộc họp #11 sang 9h sáng thứ Ba tuần sau",
        "mode": "agent",
    },
    {
        "id": "TC02",
        "title": "TC02 · Trùng tên Nam",
        "desc": "Kiểm chứng phân giải thực thể phát hiện 2 ứng viên tên Nam và bỏ qua CP-SAT để hỏi làm rõ.",
        "prompt": "Đặt lịch gặp Nam sáng mai",
        "mode": "agent",
    },
    {
        "id": "TC18",
        "title": "TC18 · Chào hỏi (Nhánh Bỏ qua)",
        "desc": "Kiểm chứng intent='chat' KHÔNG gọi SQLite/CP-SAT và đánh dấu chính xác trạng thái 'Bỏ qua'.",
        "prompt": "Xin chào, bạn có thể hỗ trợ những chức năng nào?",
        "mode": "agent",
    },
    {
        "id": "TC_ERR",
        "title": "Kiểm thử lỗi API (503 / 504)",
        "desc": "Kiểm chứng lớp lọc thông báo lỗi tiếng Việt thân thiện, không rò rỉ raw gRPC/JSON và ngắt sạch Bước 2–4.",
        "prompt": "503 UNAVAILABLE: {'error': {'code': 503, 'status': 'UNAVAILABLE', 'message': 'Model overloaded'}}",
        "mode": "error_sim",
    },
]

DESIGN_SYSTEM_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

:root {
    --bg-canvas: #f8fafc;
    --bg-card: #ffffff;
    --border-subtle: #e2e8f0;
    --border-strong: #cbd5e1;
    --text-heading: #101a2e;
    --text-primary: #172238;
    --text-secondary: #64748b;
    --accent-blue: #2563eb;
    --accent-blue-bg: #eaf2ff;
    --accent-blue-text: #2059d1;
    --success-bg: #e5f7ee;
    --success-text: #15704b;
    --success-dot: #22a06b;
    --warn-bg: #fff2d9;
    --warn-text: #976018;
    --warn-dot: #d68d23;
    --danger-bg: #feebeb;
    --danger-text: #ad3138;
    --danger-dot: #d84a55;
    --purple-bg: #f2ebff;
    --purple-text: #6439a9;
    --purple-dot: #7c3aed;
}

html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    color: var(--text-primary);
}

.stApp {
    background-color: var(--bg-canvas);
}

/* Giữ nguyên vùng header và nút mở lại Sidebar trên Streamlit 1.69+ */
header[data-testid="stHeader"] {
    background: transparent !important;
}
[data-testid="stAppDeployButton"],
.stAppDeployButton,
.stDeployButton,
[data-testid="stMainMenu"],
#MainMenu,
[data-testid="stDecoration"],
footer {
    display: none !important;
}
[data-testid="stExpandSidebarButton"],
[data-testid="stSidebarCollapsedControl"],
[data-testid="collapsedControl"] {
    display: flex !important;
    visibility: visible !important;
    opacity: 1 !important;
    pointer-events: auto !important;
    background-color: #ffffff !important;
    border: 1px solid #cbd5e1 !important;
    border-radius: 8px !important;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06) !important;
}
.block-container {
    padding-top: 1.2rem !important;
    padding-bottom: 2rem !important;
    padding-left: 1.75rem !important;
    padding-right: 1.75rem !important;
    max-width: 1680px !important;
}

/* ==================== SIDEBAR ==================== */
section[data-testid="stSidebar"] {
    background-color: #ffffff !important;
    border-right: 1px solid var(--border-subtle) !important;
}
section[data-testid="stSidebar"] > div {
    padding-top: 1.15rem !important;
}

.brand-header {
    padding: 0.25rem 0.25rem 0.9rem 0.25rem;
    border-bottom: 1px solid var(--border-subtle);
    margin-bottom: 0.85rem;
}
.brand-title {
    font-size: 16px;
    font-weight: 700;
    color: var(--text-heading);
    letter-spacing: -0.02em;
    line-height: 1.25;
}
.brand-sub {
    font-size: 11px;
    font-weight: 600;
    color: var(--text-secondary);
    letter-spacing: 0.06em;
    text-transform: uppercase;
    margin-top: 3px;
}

/* 4 nút điều hướng phẳng Enterprise Nav Pills */
.st-key-sidebar_nav_pills {
    gap: 4px !important;
}
.st-key-sidebar_nav_pills button {
    justify-content: flex-start !important;
    text-align: left !important;
    border-radius: 9px !important;
    padding: 0.48rem 0.78rem !important;
    min-height: 38px !important;
    box-shadow: none !important;
    transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease !important;
}
.st-key-sidebar_nav_pills button > div {
    width: 100%;
    text-align: left;
}
.st-key-sidebar_nav_pills button p {
    font-size: 13.5px !important;
    text-align: left !important;
}
.st-key-sidebar_nav_pills button[kind="primary"] {
    background-color: #eaf2ff !important;
    color: #2059d1 !important;
    border: 1px solid #bfd5ff !important;
    font-weight: 600 !important;
}
.st-key-sidebar_nav_pills button[kind="primary"] p {
    color: #2059d1 !important;
    font-weight: 600 !important;
}
.st-key-sidebar_nav_pills button[kind="primary"]:hover {
    background-color: #ddeaff !important;
    border-color: #a9c7ff !important;
}
.st-key-sidebar_nav_pills button[kind="secondary"] {
    background-color: transparent !important;
    border: none !important;
    color: #475569 !important;
    font-weight: 500 !important;
}
.st-key-sidebar_nav_pills button[kind="secondary"] p {
    color: #475569 !important;
    font-weight: 500 !important;
}
.st-key-sidebar_nav_pills button[kind="secondary"]:hover {
    background-color: #f1f5f9 !important;
    color: #101a2e !important;
}
.st-key-sidebar_nav_pills button[kind="secondary"]:hover p {
    color: #101a2e !important;
}

.st-key-sidebar_reset_box button {
    background-color: #ffffff !important;
    border: 1px solid #e2e8f0 !important;
    color: #172238 !important;
    border-radius: 9px !important;
    font-weight: 500 !important;
}
.st-key-sidebar_reset_box button:hover {
    background-color: #f8fafc !important;
    border-color: #cbd5e1 !important;
}

.sidebar-section-label {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--text-secondary);
    margin: 0.25rem 0 0.45rem 0.15rem;
}

.sidebar-status-card {
    background: #f8fafc;
    border: 1px solid var(--border-subtle);
    border-radius: 10px;
    padding: 0.7rem 0.8rem;
    margin-top: 0.6rem;
    margin-bottom: 0.65rem;
}
.sidebar-status-line {
    font-size: 12px;
    color: var(--text-secondary);
    line-height: 1.45;
}
.sidebar-status-strong {
    color: var(--text-primary);
    font-weight: 600;
}
.sidebar-db-row {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12.5px;
    font-weight: 600;
    margin-top: 6px;
}

.profile-card {
    display: flex;
    align-items: center;
    gap: 10px;
    background: #ffffff;
    border: 1px solid var(--border-subtle);
    border-radius: 10px;
    padding: 0.6rem 0.75rem;
    margin-top: 0.7rem;
}
.profile-avatar {
    width: 34px;
    height: 34px;
    border-radius: 999px;
    background: var(--accent-blue-bg);
    color: var(--accent-blue-text);
    border: 1px solid #cfe0ff;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 12.5px;
    font-weight: 700;
    flex-shrink: 0;
}
.profile-name {
    font-size: 13px;
    font-weight: 600;
    color: var(--text-heading);
    line-height: 1.25;
}
.profile-role {
    font-size: 12px;
    color: var(--text-secondary);
    line-height: 1.25;
    margin-top: 2px;
}

/* ==================== TOPBAR ==================== */
.topbar-shell {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px;
    background: var(--bg-card);
    border: 1px solid var(--border-subtle);
    border-radius: 12px;
    padding: 0.75rem 1.1rem;
    margin-bottom: 1rem;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}
.topbar-breadcrumb {
    font-size: 14px;
    font-weight: 600;
    color: var(--text-heading);
    display: flex;
    align-items: center;
    gap: 8px;
}
.topbar-muted {
    color: var(--text-secondary);
    font-weight: 500;
}
.topbar-sep {
    color: #94a3b8;
    font-weight: 400;
}

/* ==================== PILLS & DOTS ==================== */
.status-dot {
    display: inline-block;
    width: 6px;
    height: 6px;
    border-radius: 999px;
    flex-shrink: 0;
}
.status-pill {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    line-height: 1.3;
    border: 1px solid transparent;
}
.pill-success { background: var(--success-bg); color: var(--success-text); border-color: #b7ebd0; }
.pill-warn    { background: var(--warn-bg); color: var(--warn-text); border-color: #f6d598; }
.pill-danger  { background: var(--danger-bg); color: var(--danger-text); border-color: #f6b8bc; }
.pill-blue    { background: var(--accent-blue-bg); color: var(--accent-blue-text); border-color: #cfe0ff; }
.pill-purple  { background: var(--purple-bg); color: var(--purple-text); border-color: #dcc8ff; }
.pill-neutral { background: #f1f5f9; color: #475569; border-color: #cbd5e1; }

/* ==================== KPI CARDS ==================== */
.kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    margin-bottom: 1rem;
}
@media (max-width: 1024px) {
    .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.kpi-card {
    background: var(--bg-card);
    border: 1px solid var(--border-subtle);
    border-radius: 11px;
    padding: 16px 18px;
    min-height: 104px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}
.kpi-label {
    font-size: 12px;
    font-weight: 600;
    color: var(--text-secondary);
    display: flex;
    align-items: center;
    justify-content: space-between;
}
.kpi-value {
    font-size: 26px;
    font-weight: 700;
    color: #101a2e;
    letter-spacing: -0.02em;
    margin-top: 6px;
    line-height: 1.15;
}
.kpi-value-success { color: var(--success-text); }
.kpi-value-warn    { color: var(--warn-text); }
.kpi-value-danger  { color: var(--danger-text); }
.kpi-value-purple  { color: var(--purple-text); }
.kpi-value-slate   { color: #0f172a; }
.kpi-sub {
    font-size: 12px;
    color: var(--text-secondary);
    margin-top: 4px;
    line-height: 1.35;
}

/* ==================== GENERIC ENTERPRISE CARDS ==================== */
.ent-card {
    background: var(--bg-card);
    border: 1px solid var(--border-subtle);
    border-radius: 12px;
    padding: 1rem 1.15rem;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
    margin-bottom: 0.85rem;
}
.ent-card-title {
    font-size: 14px;
    font-weight: 700;
    color: var(--text-heading);
    margin-bottom: 4px;
}
.ent-card-sub {
    font-size: 12.5px;
    color: var(--text-secondary);
    line-height: 1.45;
}

/* ==================== LEGEND & VISUAL HITL BAR ==================== */
.legend-strip {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px 14px;
    background: #ffffff;
    border: 1px solid var(--border-subtle);
    border-radius: 10px;
    padding: 0.5rem 0.8rem;
    margin-bottom: 0.6rem;
    font-size: 12px;
    color: var(--text-secondary);
}
.legend-item {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--text-primary);
    font-weight: 500;
}

.hitl-legend-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    background: #f8fafc;
    border: 1px solid var(--border-subtle);
    border-radius: 10px;
    padding: 0.55rem 0.75rem;
    margin-bottom: 0.65rem;
}
.hitl-legend-title {
    font-size: 12px;
    font-weight: 700;
    color: var(--text-heading);
    margin-right: 4px;
}
.hitl-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 3px 9px;
    border-radius: 7px;
    font-size: 12px;
    font-weight: 600;
    border: 1px dashed transparent;
}
.hitl-chip-new {
    background: #ecfeff;
    color: #0e7490;
    border-color: #06b6d4;
}
.hitl-chip-old {
    background: #ffffff;
    color: #94a3b8;
    border: 1.5px dashed #94a3b8;
    opacity: 0.8;
}
.hitl-chip-moved {
    background: #faf5ff;
    color: #7e22ce;
    border: 2px dashed #9333ea;
}
.hitl-chip-cancel {
    background: var(--danger-bg);
    color: var(--danger-text);
    border-color: var(--danger-dot);
}
.hitl-strike-text {
    text-decoration: line-through;
}

/* ==================== HITL CONFIRMATION CARD ==================== */
.hitl-confirm-banner {
    background: #fffbeb;
    border: 1px solid #f6d598;
    border-left: 4px solid #d68d23;
    border-radius: 10px;
    padding: 0.7rem 0.85rem;
    margin-bottom: 0.6rem;
    font-size: 13px;
    color: #7c4a0d;
    line-height: 1.45;
}
.hitl-confirm-title {
    font-weight: 700;
    color: #7c4a0d;
    margin-bottom: 2px;
}

/* ==================== ARCHITECTURE FLOW ==================== */
.arch-flow {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 10px;
    margin-bottom: 1rem;
}
@media (max-width: 1100px) {
    .arch-flow { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.arch-node {
    background: var(--bg-card);
    border: 1px solid var(--border-subtle);
    border-radius: 12px;
    padding: 0.85rem 0.9rem;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}
.arch-step-badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 11.5px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 999px;
    margin-bottom: 6px;
}
.arch-node-name {
    font-size: 13.5px;
    font-weight: 700;
    color: var(--text-heading);
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
.arch-node-desc {
    font-size: 12px;
    color: var(--text-secondary);
    margin-top: 5px;
    line-height: 1.45;
}

/* ==================== EXECUTION TRACE 3 LỚP ==================== */
.trace-card {
    background: var(--bg-card);
    border: 1px solid var(--border-subtle);
    border-radius: 12px;
    padding: 0.85rem 1rem;
    margin-bottom: 10px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}
.trace-card-skipped {
    background: #f8fafc;
    border-style: dashed;
}
.trace-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    margin-bottom: 0.5rem;
}
.trace-title {
    font-size: 13.5px;
    font-weight: 700;
    color: var(--text-heading);
}
.trace-node-tag {
    font-size: 12px;
    color: var(--text-secondary);
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    margin-left: 6px;
}
.trace-rows {
    display: grid;
    gap: 5px;
    font-size: 12.5px;
    line-height: 1.45;
}
.trace-row {
    display: grid;
    grid-template-columns: 96px 1fr;
    gap: 8px;
}
.trace-key {
    font-weight: 600;
    color: var(--text-secondary);
}
.trace-val {
    color: var(--text-primary);
}

/* ==================== 1-DAY TIMELINE COMPARISON STRIP ==================== */
.timeline-card {
    background: var(--bg-card);
    border: 1px solid var(--border-subtle);
    border-radius: 12px;
    padding: 0.95rem 1.05rem;
    margin-top: 0.6rem;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}
.timeline-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 0.75rem;
}
.timeline-axis {
    position: relative;
    height: 20px;
    margin-left: 168px;
    margin-bottom: 6px;
    font-size: 11.5px;
    color: var(--text-secondary);
}
.timeline-tick {
    position: absolute;
    transform: translateX(-50%);
    font-weight: 500;
}
.timeline-lane {
    display: grid;
    grid-template-columns: 160px 1fr;
    gap: 8px;
    align-items: center;
    margin-bottom: 10px;
}
.timeline-lane-label {
    font-size: 12.5px;
    font-weight: 600;
    color: var(--text-primary);
}
.timeline-track {
    position: relative;
    height: 46px;
    background: #f8fafc;
    border: 1px solid var(--border-subtle);
    border-radius: 8px;
    overflow: hidden;
}
.timeline-lunch {
    position: absolute;
    top: 0;
    bottom: 0;
    background: repeating-linear-gradient(
        -45deg,
        #f1f5f9,
        #f1f5f9 5px,
        #e2e8f0 5px,
        #e2e8f0 10px
    );
    border-left: 1px dashed #cbd5e1;
    border-right: 1px dashed #cbd5e1;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 11px;
    font-weight: 600;
    color: #64748b;
    pointer-events: none;
}
.timeline-block {
    position: absolute;
    top: 5px;
    bottom: 5px;
    border-radius: 6px;
    padding: 3px 6px;
    font-size: 11.5px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    display: flex;
    align-items: center;
    border: 1px solid transparent;
    box-sizing: border-box;
}
.tb-existing { background: #eaf2ff; color: #1d4ed8; border-color: #bfdbfe; }
.tb-locked   { background: #1e293b; color: #ffffff; border: 1px solid #0f172a; font-weight: 600; }
.tb-new      { background: #ecfeff; color: #0e7490; border: 1.5px dashed #06b6d4; z-index: 3; }
.tb-moved    { background: #faf5ff; color: #7e22ce; border: 2px dashed #9333ea; z-index: 3; }
.tb-old      { background: #ffffff; color: #94a3b8; border: 1.5px dashed #94a3b8; opacity: 0.65; z-index: 2; }
.tb-cancel   { background: #feebeb; color: #ad3138; border: 1.5px dashed #d84a55; text-decoration: line-through; z-index: 2; }

/* ==================== CHAT BUBBLES & QUICK CHIPS ==================== */
.st-key-chat_scroll_box {
    background-color: #f1f5f9 !important;
    border: 1px solid #cbd5e1 !important;
    border-radius: 12px !important;
    padding: 0.75rem 0.85rem !important;
}
.st-key-chat_scroll_box [data-testid="stMarkdownContainer"] {
    width: 100% !important;
}
[data-testid="stChatMessageAvatarUser"],
[data-testid="stChatMessageAvatarAssistant"],
.stChatMessageAvatar {
    display: none !important;
}
div[data-testid="stChatMessage"] {
    width: 100% !important;
    background: transparent !important;
    border: none !important;
    padding: 4px 0 !important;
    gap: 0 !important;
    justify-content: flex-start !important;
}
div[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarAssistant"]) [data-testid="stChatMessageContent"] {
    background: #ffffff !important;
    color: #0f172a !important;
    border: 1px solid #cbd5e1 !important;
    border-left: 3px solid #2563eb !important;
    border-radius: 11px !important;
    padding: 10px 14px !important;
    max-width: 90% !important;
    margin-left: 0 !important;
    margin-right: auto !important;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06) !important;
}
.st-key-chat_scroll_box div[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarAssistant"]) [data-testid="stChatMessageContent"] p,
.st-key-chat_scroll_box div[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarAssistant"]) [data-testid="stChatMessageContent"] li {
    color: #0f172a !important;
    font-size: 15px !important;
    line-height: 1.55 !important;
}

/* Đồng bộ vạch nhấn trái phản hồi AI sau khi Đồng ý / Hủy bỏ HITL */
[class*="st-key-ai_ok_"] div[data-testid="stChatMessage"] [data-testid="stChatMessageContent"] {
    border-left: 3px solid #16a34a !important;
}
[class*="st-key-ai_cancel_"] div[data-testid="stChatMessage"] [data-testid="stChatMessageContent"] {
    border-left: 3px solid #dc2626 !important;
}

/* Bong bóng tin nhắn người dùng căn sát lề phải chuẩn (thường / Đồng ý / Hủy bỏ) */
.chat-user-row {
    width: 100%;
    display: flex;
    justify-content: flex-end;
    margin: 6px 0;
}
.chat-user-bubble {
    max-width: 80%;
    width: fit-content;
    padding: 11px 16px !important;
    border-radius: 14px 14px 4px 14px;
    text-align: left;
    font-size: 15px !important;
    line-height: 1.55 !important;
    font-weight: 400;
    letter-spacing: 0.01em;
    color: #ffffff;
    word-break: break-word;
}
.chat-user-default {
    background-color: #2563eb;
    box-shadow: 0 1px 2px rgba(37, 99, 235, 0.22);
}
.chat-user-approve {
    background-color: #16a34a;
    border: 1px solid #15803d;
    font-weight: 600;
    display: inline-flex;
    align-items: center;
    gap: 7px;
    box-shadow: 0 1px 2px rgba(22, 163, 74, 0.22);
}
.chat-user-cancel {
    background-color: #dc2626;
    border: 1px solid #b91c1c;
    font-weight: 600;
    display: inline-flex;
    align-items: center;
    gap: 7px;
    box-shadow: 0 1px 2px rgba(220, 38, 38, 0.22);
}

/* Nút xác nhận HITL: Đồng ý (Xanh lá) & Hủy bỏ (Đỏ) */
.st-key-hitl_btn_ok button {
    background-color: #16a34a !important;
    border: 1px solid #15803d !important;
    color: #ffffff !important;
    font-weight: 600 !important;
}
.st-key-hitl_btn_ok button p {
    color: #ffffff !important;
    font-weight: 600 !important;
}
.st-key-hitl_btn_ok button:hover {
    background-color: #15803d !important;
    border-color: #166534 !important;
}
.st-key-hitl_btn_cancel button {
    background-color: #fef2f2 !important;
    border: 1px solid #ef4444 !important;
    color: #b91c1c !important;
    font-weight: 600 !important;
}
.st-key-hitl_btn_cancel button p {
    color: #b91c1c !important;
    font-weight: 600 !important;
}
.st-key-hitl_btn_cancel button:hover {
    background-color: #fee2e2 !important;
    border-color: #dc2626 !important;
}

/* Chip kịch bản chạy nhanh siêu gọn */
.st-key-quick_prompt_chips button {
    padding: 4px 10px !important;
    font-size: 12px !important;
    min-height: 30px !important;
    line-height: 1.25 !important;
    border-radius: 8px !important;
    background: #ffffff !important;
    border: 1px solid #e2e8f0 !important;
    color: #172238 !important;
}
.st-key-quick_prompt_chips button:hover {
    background: #eaf2ff !important;
    border-color: #bfd5ff !important;
    color: #2059d1 !important;
}

/* Thanh nhập chat & nút dừng đồng bộ chiều cao 40px */
.st-key-chat_bottom_bar [data-testid="stChatInput"] > div {
    min-height: 40px !important;
    border-radius: 9px !important;
    border-color: #cbd5e1 !important;
    background: #ffffff !important;
}
.st-key-chat_bottom_bar [data-testid="stChatInput"] textarea {
    min-height: 38px !important;
    padding-top: 8px !important;
    padding-bottom: 8px !important;
    font-size: 13px !important;
}
.st-key-chat_bottom_bar button[kind="secondary"] {
    height: 40px !important;
    min-height: 40px !important;
    border-radius: 9px !important;
    font-size: 12.5px !important;
    white-space: nowrap !important;
    background: #ffffff !important;
    border: 1px solid #cbd5e1 !important;
    color: #172238 !important;
}
.st-key-chat_bottom_bar button[kind="secondary"]:hover {
    background: #f8fafc !important;
    border-color: #94a3b8 !important;
}

/* ==================== CODE BLOCKS & FOCUS RING ==================== */
[data-testid="stCode"] pre,
[data-testid="stCodeBlock"] pre {
    background-color: #f5f8fd !important;
    color: #1e3a8a !important;
    border: 1px solid #e2e8f0 !important;
    border-radius: 10px !important;
}
div[data-baseweb="select"] > div:focus-within,
div[data-baseweb="input"] > div:focus-within {
    border-color: #2563eb !important;
    box-shadow: 0 0 0 1px #2563eb !important;
}

/* Tinh chỉnh nút và tabs chuẩn Linear/Stripe */
div[data-testid="stButton"] button {
    border-radius: 8px !important;
    font-size: 13px !important;
    font-weight: 500 !important;
}
button[data-baseweb="tab"] {
    font-size: 13.5px !important;
    font-weight: 600 !important;
}
</style>
"""

CALENDAR_PREVIEW_CSS = """
.fc {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif !important;
    font-size: 12.5px !important;
    background: #ffffff !important;
}
.fc .fc-toolbar-title {
    font-size: 15px !important;
    font-weight: 700 !important;
    color: #101a2e !important;
}
.fc .fc-button-primary {
    background-color: #ffffff !important;
    border-color: #e2e8f0 !important;
    color: #172238 !important;
    font-weight: 500 !important;
    font-size: 12px !important;
}
.fc .fc-button-primary:hover,
.fc .fc-button-primary.fc-button-active {
    background-color: #eaf2ff !important;
    border-color: #bfd5ff !important;
    color: #2059d1 !important;
}
.fc-day-today {
    background-color: #f8fbff !important;
}
.fc-theme-standard td,
.fc-theme-standard th {
    border-color: #f1f5f9 !important;
}
.fc .fc-col-header-cell {
    background-color: #f8fafc !important;
    color: #475569 !important;
    font-weight: 600 !important;
    padding: 4px 0 !important;
}
.fc-timegrid-event,
.fc-event {
    border-radius: 6px !important;
    padding: 1px 4px !important;
    font-size: 11.5px !important;
    line-height: 1.24 !important;
}
.fc-timegrid-event .fc-event-main {
    padding: 1px 2px !important;
    overflow: hidden !important;
}
.fc-timegrid-event .fc-event-title {
    font-weight: 600 !important;
    line-height: 1.22 !important;
}
.fc-event.event-locked {
    background-color: #1e293b !important;
    border-color: #0f172a !important;
    border-style: solid !important;
    border-width: 1px !important;
    color: #ffffff !important;
    font-weight: 600 !important;
}
.fc-event.event-locked .fc-event-main,
.fc-event.event-locked .fc-event-time,
.fc-event.event-locked .fc-event-title {
    color: #ffffff !important;
}
.fc-event.preview-new {
    border-style: dashed !important;
    border-width: 2px !important;
    font-weight: 700 !important;
}
.fc-event.preview-moved {
    border-style: dashed !important;
    border-width: 2px !important;
    font-weight: 700 !important;
}
.fc-event.preview-old {
    border-style: dashed !important;
    border-width: 1.5px !important;
    opacity: 0.65 !important;
}
.fc-event.preview-cancel {
    border-style: dashed !important;
    border-width: 2px !important;
    opacity: 0.88 !important;
}
.fc-event.preview-cancel .fc-event-title {
    text-decoration: line-through !important;
}
"""


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val))


def _format_date_vn(iso_or_date: str) -> str:
    d = iso_or_date[:10]
    parts = d.split("-")
    if len(parts) == 3:
        return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return d


def get_event_style(meeting: Dict[str, Any]) -> Tuple[str, str, str]:
    """Trả về (backgroundColor, borderColor, textColor) chuẩn Light Mode doanh nghiệp."""
    if meeting.get("is_locked"):
        return ("#1e293b", "#0f172a", "#ffffff")
    prio = int(meeting.get("priority", 2))
    return {
        4: ("#feebeb", "#d84a55", "#991b1b"),
        3: ("#fff2d9", "#d68d23", "#92400e"),
        2: ("#eaf2ff", "#2563eb", "#1e3a8a"),
        1: ("#e5f7ee", "#22a06b", "#14532d"),
    }.get(prio, ("#eaf2ff", "#2563eb", "#1e3a8a"))


def get_preview_focus_date(pending_action: Optional[Dict[str, Any]]) -> Optional[str]:
    if not pending_action:
        return None
    action_type = pending_action.get("type")
    if action_type == "create" and pending_action.get("new_meeting"):
        return pending_action["new_meeting"]["start_time"][:10]
    if action_type == "reschedule" and pending_action.get("target_meeting"):
        return pending_action["target_meeting"]["new_start_time"][:10]
    if action_type == "cancel" and pending_action.get("meeting"):
        return pending_action["meeting"]["start_time"][:10]
    return None


def init_session_state() -> None:
    if "active_page" not in st.session_state:
        st.session_state.active_page = NAV_PAGES[0]
    if "thread_id" not in st.session_state:
        st.session_state.thread_id = f"ui_{uuid.uuid4().hex[:8]}"
    if "selected_model" not in st.session_state:
        st.session_state.selected_model = DEFAULT_CLOUD_MODEL
    if "messages" not in st.session_state:
        st.session_state.messages = [
            {
                "role": "assistant",
                "content": (
                    "Xin chào! Tôi là **AI Agent điều phối lịch họp doanh nghiệp** (Demo v1.2).\n\n"
                    "Mốc thời gian hiện tại là **Thứ Hai, 15/03/2027 · 09:00** "
                    "(bảng lịch hiển thị trọn **2 tuần làm việc: 15/03 – 26/03/2027**). "
                    "Bạn có thể nhập yêu cầu tiếng Việt bên dưới hoặc chọn nhanh một kịch bản mẫu."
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
    if "calendar_focus_date" not in st.session_state:
        st.session_state.calendar_focus_date = DEMO_WEEK_START
    if "sandbox_result" not in st.session_state:
        st.session_state.sandbox_result = None
    if "sandbox_thread_id" not in st.session_state:
        st.session_state.sandbox_thread_id = None
    if "sandbox_prompt_text" not in st.session_state:
        st.session_state.sandbox_prompt_text = SANDBOX_SCENARIOS[0]["prompt"]


def reset_processing_session(keep_messages: bool = True) -> None:
    """Đặt lại phiên xử lý hiện tại (hủy thao tác HITL/bản nháp đang dở nếu có)."""
    if st.session_state.waiting_confirmation:
        try:
            confirm_agent_action(st.session_state.thread_id, approved=False)
        except Exception:
            pass
    st.session_state.thread_id = f"ui_{uuid.uuid4().hex[:8]}"
    st.session_state.waiting_confirmation = False
    st.session_state.pending_action = None
    st.session_state.calendar_version += 1
    if not keep_messages:
        st.session_state.messages = st.session_state.messages[:1]
        st.session_state.last_debug = {}
        st.session_state.calendar_focus_date = DEMO_WEEK_START
        st.session_state.sandbox_result = None
        st.session_state.sandbox_thread_id = None
    else:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": "Đã dừng và đặt lại phiên xử lý hiện tại. Bạn có thể nhập yêu cầu mới ngay bây giờ.",
            }
        )


def handle_user_input(prompt_text: str) -> None:
    st.session_state.messages.append({"role": "user", "content": prompt_text})
    active_model = st.session_state.get("selected_model") or DEFAULT_CLOUD_MODEL
    with st.status("Đang phân tích yêu cầu Neuro-Symbolic...", expanded=True) as status_box:
        st.write(f"Bước 1: Trích xuất ngữ nghĩa tiếng Việt với {active_model}...")
        st.write("Bước 2: Đối chiếu danh bạ SQLite và chạy bộ giải tối ưu OR-Tools CP-SAT...")
        out = run_agent_turn(
            st.session_state.thread_id,
            prompt_text,
            model_override=active_model,
        )
        dbg = out.get("debug_info") or {}
        if dbg.get("error") or dbg.get("llm_error"):
            status_box.update(
                label="Không thể kết nối mô hình AI — xem chi tiết tại Log kỹ thuật",
                state="error",
            )
        elif out.get("waiting_confirmation"):
            status_box.update(
                label="Đã tạo phương án xem trước trực quan — chờ bạn xác nhận HITL",
                state="complete",
            )
        else:
            status_box.update(label="Hoàn tất xử lý yêu cầu", state="complete")

    st.session_state.messages.append({"role": "assistant", "content": out["response"]})
    st.session_state.waiting_confirmation = out["waiting_confirmation"]
    st.session_state.pending_action = out["pending_action"]
    st.session_state.last_debug = out.get("debug_info") or {}

    focus_d = get_preview_focus_date(out["pending_action"])
    if focus_d:
        st.session_state.calendar_focus_date = focus_d
    st.session_state.calendar_version += 1


def handle_confirmation(approved: bool) -> None:
    focus_d = get_preview_focus_date(st.session_state.pending_action)
    label = "Đồng ý cập nhật" if approved else "Hủy bỏ"
    st.session_state.messages.append({"role": "user", "content": f"[{label}]"})
    with st.status("Đang cập nhật lịch vào SQLite...", expanded=False) as status_box:
        out = confirm_agent_action(st.session_state.thread_id, approved=approved)
        status_box.update(label="Đã hoàn tất cập nhật hệ thống", state="complete")

    st.session_state.messages.append(
        {
            "role": "assistant",
            "content": out["response"],
            "tone": "approved" if approved else "cancelled",
        }
    )
    st.session_state.waiting_confirmation = False
    st.session_state.pending_action = None
    if out.get("debug_info"):
        st.session_state.last_debug = out["debug_info"]
    if approved and focus_d:
        st.session_state.calendar_focus_date = focus_d
    st.session_state.calendar_version += 1


def run_sandbox_scenario(prompt_text: str, mode: str = "agent") -> None:
    """Chạy thử cô lập trong Sandbox (không gọi commit_db_node xuống SQLite gốc)."""
    if mode == "error_sim":
        friendly_msg = classify_llm_error_friendly(prompt_text)
        sim_debug = {
            "extract_time_ms": 0.4,
            "solve_time_ms": None,
            "solver_status": None,
            "llm_model": st.session_state.get("selected_model") or DEFAULT_CLOUD_MODEL,
            "model_used": st.session_state.get("selected_model") or DEFAULT_CLOUD_MODEL,
            "used_fallback": True,
            "llm_attempts": 2,
            "llm_error": prompt_text,
            "error": prompt_text,
            "affected_date": None,
            "execution_trace": [
                {
                    "step": 1,
                    "node": "extract_node",
                    "title": "Trích xuất ngữ nghĩa (Neural)",
                    "status": "error",
                    "duration_ms": 0.4,
                    "used": f"{DEFAULT_CLOUD_MODEL} -> {FALLBACK_CLOUD_MODEL} (classify_llm_error_friendly)",
                    "did": "Mô phỏng lỗi 503 từ API và kiểm chứng lớp lọc thông báo tiếng Việt thân thiện",
                    "found": friendly_msg,
                    "skip_reason": None,
                },
                {
                    "step": 2,
                    "node": "resolve_entities_node",
                    "title": "Đối chiếu danh bạ SQLite",
                    "status": "skipped",
                    "duration_ms": 0.0,
                    "used": "Không kích hoạt",
                    "did": "Không truy vấn SQLite khi Bước 1 lỗi API",
                    "found": "Bỏ qua",
                    "skip_reason": "Bỏ qua vì Bước 1 (LLM) gặp lỗi kết nối/quá tải API (503).",
                },
                {
                    "step": 3,
                    "node": "solve_schedule_node",
                    "title": "Bộ giải CP-SAT & Điều phối",
                    "status": "skipped",
                    "duration_ms": 0.0,
                    "used": "Không kích hoạt",
                    "did": "Không chạy bộ giải CP-SAT",
                    "found": "Bỏ qua",
                    "skip_reason": "Bỏ qua vì không có dữ liệu đầu vào từ Bước 1.",
                },
                {
                    "step": 4,
                    "node": "hitl_gate",
                    "title": "Cổng xác nhận HITL & Lưu SQLite",
                    "status": "skipped",
                    "duration_ms": 0.0,
                    "used": "Không kích hoạt",
                    "did": "Không ghi thay đổi xuống SQLite",
                    "found": "CSDL giữ nguyên",
                    "skip_reason": "Tiến trình dừng an toàn sau lỗi API.",
                },
            ],
        }
        st.session_state.sandbox_thread_id = None
        st.session_state.sandbox_result = {
            "prompt": prompt_text,
            "response": friendly_msg,
            "waiting_confirmation": False,
            "pending_action": None,
            "debug_info": sim_debug,
            "is_error_sim": True,
        }
        return

    sb_tid = f"sandbox_{uuid.uuid4().hex[:8]}"
    active_model = st.session_state.get("selected_model") or DEFAULT_CLOUD_MODEL
    with st.status("Đang chạy thử cô lập trong Sandbox...", expanded=False) as status_box:
        out = run_agent_turn(sb_tid, prompt_text, model_override=active_model)
        dbg = out.get("debug_info") or {}
        if dbg.get("error") or dbg.get("llm_error"):
            status_box.update(label="Sandbox ghi nhận lỗi API từ mô hình AI", state="error")
        else:
            status_box.update(label="Hoàn tất phân tích dấu vết thực thi (chưa ghi DB)", state="complete")

    st.session_state.sandbox_thread_id = sb_tid
    st.session_state.sandbox_result = {
        "prompt": prompt_text,
        "response": out.get("response", ""),
        "waiting_confirmation": bool(out.get("waiting_confirmation")),
        "pending_action": out.get("pending_action"),
        "debug_info": out.get("debug_info") or {},
        "is_error_sim": False,
    }


def promote_sandbox_to_main_hitl() -> None:
    """Chuyển kết quả Sandbox đang chờ HITL sang Màn hình 1 để xem trước trên lịch và xác nhận."""
    sb = st.session_state.get("sandbox_result")
    sb_tid = st.session_state.get("sandbox_thread_id")
    if not sb or not sb_tid or not sb.get("pending_action"):
        return

    if st.session_state.waiting_confirmation and st.session_state.thread_id != sb_tid:
        try:
            confirm_agent_action(st.session_state.thread_id, approved=False)
        except Exception:
            pass

    st.session_state.thread_id = sb_tid
    st.session_state.waiting_confirmation = True
    st.session_state.pending_action = sb["pending_action"]
    st.session_state.last_debug = sb.get("debug_info") or {}
    st.session_state.messages.append({"role": "user", "content": f"[Từ Sandbox] {sb['prompt']}"})
    st.session_state.messages.append({"role": "assistant", "content": sb["response"]})

    focus_d = get_preview_focus_date(sb["pending_action"])
    if focus_d:
        st.session_state.calendar_focus_date = focus_d
    st.session_state.calendar_version += 1
    st.session_state.active_page = NAV_PAGES[0]


def build_calendar_events(
    meetings: List[Dict[str, Any]],
    pending_action: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Tạo danh sách sự kiện FullCalendar sạch emoji kèm lớp Visual HITL Preview."""
    events: List[Dict[str, Any]] = []

    moved_old_map: Dict[int, Dict[str, Any]] = {}
    cancel_id: Optional[int] = None

    if pending_action:
        atype = pending_action.get("type")
        if atype == "create":
            for item in pending_action.get("rescheduled_meetings") or []:
                moved_old_map[int(item["id"])] = item
        elif atype == "reschedule":
            tm = pending_action.get("target_meeting")
            if tm:
                moved_old_map[int(tm["id"])] = tm
            for item in pending_action.get("rescheduled_meetings") or []:
                moved_old_map[int(item["id"])] = item
        elif atype == "cancel" and pending_action.get("meeting"):
            cancel_id = int(pending_action["meeting"]["id"])

    rendered_ids = set()

    for m in meetings:
        mid = int(m["id"])
        rendered_ids.add(mid)
        participants_str = ", ".join(p["full_name"] for p in m["participants"])

        if cancel_id is not None and mid == cancel_id:
            events.append(
                {
                    "id": f"preview_cancel_{mid}",
                    "title": f"[SẮP HỦY] #{mid} {m['title']} ({m['room_name']})",
                    "start": m["start_time"],
                    "end": m["end_time"],
                    "backgroundColor": "#feebeb",
                    "borderColor": "#d84a55",
                    "textColor": "#ad3138",
                    "classNames": ["preview-cancel"],
                    "extendedProps": {
                        "meeting_id": f"#{mid} (Sắp hủy)",
                        "title_raw": m["title"],
                        "room": m["room_name"],
                        "priority": PRIORITY_LABELS.get(int(m.get("priority", 2)), "Bình thường"),
                        "is_locked": "Không",
                        "participants": participants_str,
                    },
                }
            )
            continue

        if mid in moved_old_map:
            events.append(
                {
                    "id": f"preview_old_{mid}",
                    "title": f"[CŨ - SẮP DỜI] #{mid} {m['title']} ({m['room_name']})",
                    "start": m["start_time"],
                    "end": m["end_time"],
                    "backgroundColor": "#ffffff",
                    "borderColor": "#94a3b8",
                    "textColor": "#94a3b8",
                    "classNames": ["preview-old"],
                    "extendedProps": {
                        "meeting_id": f"#{mid} (Vị trí cũ sắp dời)",
                        "title_raw": m["title"],
                        "room": m["room_name"],
                        "priority": PRIORITY_LABELS.get(int(m.get("priority", 2)), "Bình thường"),
                        "is_locked": "Không",
                        "participants": participants_str,
                    },
                }
            )
            continue

        bg_c, border_c, text_c = get_event_style(m)
        lock_prefix = "[CỐ ĐỊNH] " if m.get("is_locked") else ""
        ev_classes = ["event-locked"] if m.get("is_locked") else []
        events.append(
            {
                "id": str(mid),
                "title": f"{lock_prefix}#{mid} {m['title']} ({m['room_name']})",
                "start": m["start_time"],
                "end": m["end_time"],
                "backgroundColor": bg_c,
                "borderColor": border_c,
                "textColor": text_c,
                "classNames": ev_classes,
                "extendedProps": {
                    "meeting_id": f"#{mid}",
                    "title_raw": m["title"],
                    "room": m["room_name"],
                    "priority": PRIORITY_LABELS.get(int(m.get("priority", 2)), "Bình thường"),
                    "is_locked": "Có (Không tự dời)" if m.get("is_locked") else "Không",
                    "participants": participants_str,
                },
            }
        )

    if pending_action:
        atype = pending_action.get("type")

        if atype == "create" and pending_action.get("new_meeting"):
            nm = pending_action["new_meeting"]
            events.append(
                {
                    "id": "preview_new_meeting",
                    "title": f"[DỰ KIẾN MỚI] {nm['title']} ({nm['room_name']})",
                    "start": nm["start_time"],
                    "end": nm["end_time"],
                    "backgroundColor": "#ecfeff",
                    "borderColor": "#06b6d4",
                    "textColor": "#0e7490",
                    "classNames": ["preview-new"],
                    "extendedProps": {
                        "meeting_id": "Dự kiến mới (chưa lưu)",
                        "title_raw": nm["title"],
                        "room": nm["room_name"],
                        "priority": PRIORITY_LABELS.get(int(nm.get("priority", 2)), "Bình thường"),
                        "is_locked": "Không",
                        "participants": pending_action.get("participant_names", ""),
                    },
                }
            )

        if atype in ("create", "reschedule"):
            moves_to_draw: List[Dict[str, Any]] = []
            if atype == "reschedule" and pending_action.get("target_meeting"):
                moves_to_draw.append(pending_action["target_meeting"])
            moves_to_draw.extend(pending_action.get("rescheduled_meetings") or [])

            for item in moves_to_draw:
                mid = int(item["id"])
                if mid not in rendered_ids:
                    events.append(
                        {
                            "id": f"preview_old_extra_{mid}",
                            "title": f"[CŨ - SẮP DỜI] #{mid} {item['title']} ({item.get('old_room_name', '')})",
                            "start": item["old_start_time"],
                            "end": item["old_end_time"],
                            "backgroundColor": "#ffffff",
                            "borderColor": "#94a3b8",
                            "textColor": "#94a3b8",
                            "classNames": ["preview-old"],
                            "extendedProps": {
                                "meeting_id": f"#{mid} (Vị trí cũ sắp dời)",
                                "title_raw": item["title"],
                                "room": item.get("old_room_name", ""),
                                "priority": "Đang điều phối",
                                "is_locked": "Không",
                                "participants": "(Theo lịch gốc)",
                            },
                        }
                    )
                events.append(
                    {
                        "id": f"preview_moved_{mid}",
                        "title": f"[DỰ KIẾN DỜI TỚI] #{mid} {item['title']} ({item.get('new_room_name', '')})",
                        "start": item["new_start_time"],
                        "end": item["new_end_time"],
                        "backgroundColor": "#faf5ff",
                        "borderColor": "#9333ea",
                        "textColor": "#7e22ce",
                        "classNames": ["preview-moved"],
                        "extendedProps": {
                            "meeting_id": f"#{mid} (Dự kiến dời tới)",
                            "title_raw": item["title"],
                            "room": item.get("new_room_name", ""),
                            "priority": "Đang điều phối",
                            "is_locked": "Không",
                            "participants": "(Giữ nguyên thành phần lịch gốc)",
                        },
                    }
                )

        if atype == "cancel" and pending_action.get("meeting"):
            m = pending_action["meeting"]
            mid = int(m["id"])
            if mid not in rendered_ids:
                events.append(
                    {
                        "id": f"preview_cancel_extra_{mid}",
                        "title": f"[SẮP HỦY] #{mid} {m['title']} ({m.get('room_name', '')})",
                        "start": m["start_time"],
                        "end": m["end_time"],
                        "backgroundColor": "#feebeb",
                        "borderColor": "#d84a55",
                        "textColor": "#ad3138",
                        "classNames": ["preview-cancel"],
                        "extendedProps": {
                            "meeting_id": f"#{mid} (Sắp hủy)",
                            "title_raw": m["title"],
                            "room": m.get("room_name", ""),
                            "priority": PRIORITY_LABELS.get(int(m.get("priority", 2)), "Bình thường"),
                            "is_locked": "Không",
                            "participants": ", ".join(p["full_name"] for p in m.get("participants", [])),
                        },
                    }
                )

    return events


def render_topbar(active_page: str, last_debug: Dict[str, Any]) -> None:
    err = last_debug.get("error") or last_debug.get("llm_error")
    used_fallback = bool(last_debug.get("used_fallback"))
    model_used = (
        last_debug.get("model_used")
        or last_debug.get("llm_model")
        or st.session_state.get("selected_model")
        or DEFAULT_CLOUD_MODEL
    )

    if err:
        pill_cls = "pill-danger"
        dot_color = "#d84a55"
        badge_text = "API gián đoạn (503/Timeout)"
    elif used_fallback:
        pill_cls = "pill-warn"
        dot_color = "#d68d23"
        badge_text = f"Fallback: {model_used}"
    else:
        pill_cls = "pill-success"
        dot_color = "#22a06b"
        badge_text = f"Model: {model_used}"

    st.markdown(
        f"""
        <div class="topbar-shell">
            <div class="topbar-breadcrumb">
                <span class="topbar-muted">Workspace</span>
                <span class="topbar-sep">&gt;</span>
                <span>{_esc(active_page)}</span>
            </div>
            <div class="status-pill {pill_cls}">
                <span class="status-dot" style="background:{dot_color};"></span>
                <span>{_esc(badge_text)}</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpi_row(metrics: Dict[str, Any], last_debug: Dict[str, Any]) -> None:
    scheduled_count = int(metrics["scheduled_meetings_count"])
    conflict_count = int(metrics["conflict_count"])
    locked_count = int(metrics["locked_meetings_count"])

    conflict_val_cls = "kpi-value-success" if conflict_count == 0 else "kpi-value-danger"
    conflict_dot = "#22a06b" if conflict_count == 0 else "#d84a55"

    err = last_debug.get("error") or last_debug.get("llm_error")
    solve_ms = last_debug.get("solve_time_ms")
    solver_status = last_debug.get("solver_status")

    if err:
        solver_val = "Lỗi API"
        solver_val_cls = "kpi-value-danger"
        solver_sub = "Gián đoạn tầng Neural (xem Log kỹ thuật)"
        solver_dot = "#d84a55"
    elif solve_ms is not None and solver_status in ("OPTIMAL", "FEASIBLE", "ALTERNATIVES"):
        solver_val = f"{solve_ms} ms"
        solver_val_cls = "kpi-value-success"
        solver_sub = f"{solve_ms} ms · {solver_status}"
        solver_dot = "#22a06b"
    elif solve_ms is not None and solver_status in ("INFEASIBLE", "NO_ALTERNATIVES", "LOCKED_BLOCKED"):
        solver_val = f"{solve_ms} ms"
        solver_val_cls = "kpi-value-warn"
        solver_sub = f"{solve_ms} ms · Vô nghiệm"
        solver_dot = "#d68d23"
    elif last_debug:
        solver_val = "—"
        solver_val_cls = ""
        solver_sub = "Lượt gần nhất không gọi Solver"
        solver_dot = "#94a3b8"
    else:
        solver_val = "—"
        solver_val_cls = ""
        solver_sub = "Chưa có lượt chạy"
        solver_dot = "#94a3b8"

    st.markdown(
        f"""
        <div class="kpi-grid">
            <div class="kpi-card">
                <div class="kpi-label">
                    <span>Lịch họp hiện có</span>
                    <span class="status-dot" style="background:#2563eb;"></span>
                </div>
                <div class="kpi-value">{scheduled_count}</div>
                <div class="kpi-sub">Phạm vi 2 tuần (15/03 – 26/03/2027)</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">
                    <span>Xung đột trong DB</span>
                    <span class="status-dot" style="background:{conflict_dot};"></span>
                </div>
                <div class="kpi-value {conflict_val_cls}">{conflict_count}</div>
                <div class="kpi-sub">Đo trực tiếp bởi check_conflicts()</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">
                    <span>Lịch cố định bảo vệ</span>
                    <span class="status-dot" style="background:#1e293b;"></span>
                </div>
                <div class="kpi-value kpi-value-slate">{locked_count}</div>
                <div class="kpi-sub">Tuyệt đối không ghi đè (is_locked = 1)</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">
                    <span>Độ trễ Solver gần nhất</span>
                    <span class="status-dot" style="background:{solver_dot};"></span>
                </div>
                <div class="kpi-value {solver_val_cls}">{_esc(solver_val)}</div>
                <div class="kpi-sub">{_esc(solver_sub)}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_execution_trace(debug_info: Dict[str, Any], key_prefix: str = "sb") -> None:
    trace = debug_info.get("execution_trace") or []
    if not trace:
        st.info("Chưa có dữ liệu dấu vết thực thi (`execution_trace`) cho lượt này.")
        return

    status_meta = {
        "done": ("pill-success", "#22a06b", "Đã chạy"),
        "skipped": ("pill-neutral", "#94a3b8", "Bỏ qua"),
        "infeasible": ("pill-warn", "#d68d23", "Vô nghiệm"),
        "fallback": ("pill-warn", "#d68d23", "Fallback"),
        "paused": ("pill-blue", "#2563eb", "Đang tạm dừng"),
        "error": ("pill-danger", "#d84a55", "Lỗi API"),
    }

    for item in trace:
        step_num = item.get("step", "")
        node_name = item.get("node", "")
        title = item.get("title", "")
        status = item.get("status", "skipped")
        dur = item.get("duration_ms")
        pill_cls, dot_color, label = status_meta.get(status, ("pill-neutral", "#94a3b8", status))

        if status in ("done", "infeasible", "fallback", "error") and dur is not None:
            badge_text = f"{label} ({dur} ms)"
        else:
            badge_text = label

        if status == "skipped":
            reason = item.get("skip_reason") or "Bước này không cần thực thi trong luồng hiện tại."
            st.markdown(
                f"""
                <div class="trace-card trace-card-skipped">
                    <div class="trace-header">
                        <div>
                            <span class="trace-title">Bước {_esc(step_num)} · {_esc(title)}</span>
                            <span class="trace-node-tag">{_esc(node_name)}</span>
                        </div>
                        <span class="status-pill {pill_cls}">
                            <span class="status-dot" style="background:{dot_color};"></span>
                            <span>{_esc(badge_text)}</span>
                        </span>
                    </div>
                    <div class="trace-rows">
                        <div class="trace-row">
                            <span class="trace-key">Lý do bỏ qua</span>
                            <span class="trace-val">{_esc(reason)}</span>
                        </div>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                f"""
                <div class="trace-card">
                    <div class="trace-header">
                        <div>
                            <span class="trace-title">Bước {_esc(step_num)} · {_esc(title)}</span>
                            <span class="trace-node-tag">{_esc(node_name)}</span>
                        </div>
                        <span class="status-pill {pill_cls}">
                            <span class="status-dot" style="background:{dot_color};"></span>
                            <span>{_esc(badge_text)}</span>
                        </span>
                    </div>
                    <div class="trace-rows">
                        <div class="trace-row">
                            <span class="trace-key">Dùng gì</span>
                            <span class="trace-val">{_esc(item.get("used", "—"))}</span>
                        </div>
                        <div class="trace-row">
                            <span class="trace-key">Đã làm gì</span>
                            <span class="trace-val">{_esc(item.get("did", "—"))}</span>
                        </div>
                        <div class="trace-row">
                            <span class="trace-key">Tìm thấy gì</span>
                            <span class="trace-val">{_esc(item.get("found", "—"))}</span>
                        </div>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        if step_num == 1 and debug_info.get("extracted_json"):
            with st.expander("Xem JSON trích xuất", expanded=False):
                st.json(debug_info["extracted_json"])


def _time_pct(hhmm: str) -> float:
    """Chuyển HH:MM sang phần trăm trên trục 08:30 (510p) -> 17:30 (1050p), tổng 540 phút."""
    try:
        h, m = map(int, hhmm.split(":"))
    except Exception:
        return 0.0
    total_min = h * 60 + m
    pct = ((total_min - 510) / 540.0) * 100.0
    return max(0.0, min(100.0, pct))


def _render_timeline_blocks(
    meetings: List[Dict[str, Any]],
    removed_meetings: Optional[List[Dict[str, Any]]] = None,
) -> str:
    blocks_html: List[str] = []

    # Vùng nghỉ trưa 12:00 - 13:30
    lunch_left = _time_pct("12:00")
    lunch_width = _time_pct("13:30") - lunch_left
    blocks_html.append(
        f'<div class="timeline-lunch" style="left:{lunch_left:.2f}%;width:{lunch_width:.2f}%;">Nghỉ trưa</div>'
    )

    for rem in removed_meetings or []:
        s_hhmm = rem["start_time"][11:16]
        e_hhmm = rem["end_time"][11:16]
        left = _time_pct(s_hhmm)
        width = max(3.0, _time_pct(e_hhmm) - left)
        ctype = rem.get("change_type")
        cls = "tb-cancel" if ctype == "cancelled" else "tb-old"
        label = f"#{rem['id']} {rem['title']}" if rem.get("id") else rem["title"]
        tooltip = f"{label} ({s_hhmm}–{e_hhmm}, {rem.get('room_name', '')})"
        blocks_html.append(
            f'<div class="timeline-block {cls}" title="{_esc(tooltip)}" '
            f'style="left:{left:.2f}%;width:{width:.2f}%;">{_esc(label)}</div>'
        )

    for m in meetings:
        s_hhmm = m["start_time"][11:16]
        e_hhmm = m["end_time"][11:16]
        left = _time_pct(s_hhmm)
        width = max(3.0, _time_pct(e_hhmm) - left)
        ctype = m.get("change_type", "existing")
        if ctype == "new":
            cls = "tb-new"
            prefix = "[MỚI] "
        elif ctype == "moved_to":
            cls = "tb-moved"
            prefix = "[DỜI] "
        elif m.get("is_locked"):
            cls = "tb-locked"
            prefix = ""
        else:
            cls = "tb-existing"
            prefix = ""
        mid_str = f"#{m['id']} " if m.get("id") else ""
        label = f"{prefix}{mid_str}{m['title']}"
        tooltip = f"{label} ({s_hhmm}–{e_hhmm}, {m.get('room_name', '')})"
        blocks_html.append(
            f'<div class="timeline-block {cls}" title="{_esc(tooltip)}" '
            f'style="left:{left:.2f}%;width:{width:.2f}%;">{_esc(label)}</div>'
        )

    return "".join(blocks_html)


def render_day_comparison_strip(
    repo: SchedulerRepository,
    target_date: str,
    pending_action: Optional[Dict[str, Any]],
) -> None:
    snap = repo.get_day_comparison_snapshot(target_date, pending_action)
    after_cnt = int(snap["after_conflict_count"])
    pill_cls = "pill-success" if after_cnt == 0 else "pill-danger"
    dot_color = "#22a06b" if after_cnt == 0 else "#d84a55"

    ticks = ["08:30", "10:00", "12:00", "13:30", "15:30", "17:30"]
    ticks_html = "".join(
        f'<span class="timeline-tick" style="left:{_time_pct(t):.2f}%;">{t}</span>'
        for t in ticks
    )

    before_blocks = _render_timeline_blocks(snap["before_meetings"])
    after_blocks = _render_timeline_blocks(snap["after_meetings"], snap["removed_meetings"])

    st.markdown(
        f"""
        <div class="timeline-card">
            <div class="timeline-header">
                <div>
                    <div class="ent-card-title">Dải đối chiếu lịch 1 ngày (Trước → Sau) · {_esc(_format_date_vn(target_date))}</div>
                    <div class="ent-card-sub">Trục hành chính 08:30 – 17:30 (vùng nghỉ trưa 12:00 – 13:30 luôn được bảo vệ)</div>
                </div>
                <span class="status-pill {pill_cls}">
                    <span class="status-dot" style="background:{dot_color};"></span>
                    <span>check_conflicts() = {after_cnt} xung đột</span>
                </span>
            </div>
            <div class="timeline-axis">{ticks_html}</div>
            <div class="timeline-lane">
                <div class="timeline-lane-label">Hiện tại trong DB</div>
                <div class="timeline-track">{before_blocks}</div>
            </div>
            <div class="timeline-lane">
                <div class="timeline-lane-label">Dự kiến sau điều phối</div>
                <div class="timeline-track">{after_blocks}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# ==================== MÀN HÌNH 1: LỊCH & ĐIỀU PHỐI ====================
def render_screen_schedule(
    repo: SchedulerRepository,
    employees: List[Dict[str, Any]],
    rooms: List[Dict[str, Any]],
    metrics: Dict[str, Any],
) -> None:
    render_kpi_row(metrics, st.session_state.last_debug)

    col_cal, col_chat = st.columns([7, 5], gap="large")

    # ---- CỘT TRÁI (7): LỊCH HỌP 2 TUẦN & VISUAL HITL ----
    with col_cal:
        f_view, f_emp, f_room = st.columns([2.6, 3.7, 3.7])
        with f_view:
            view_mode = st.segmented_control(
                "Chế độ xem",
                options=["Lịch tuần", "Danh sách (#ID)"],
                default="Lịch tuần",
                label_visibility="collapsed",
            ) or "Lịch tuần"
        with f_emp:
            emp_options: Dict[str, Optional[int]] = {"Tất cả nhân sự (15)": None}
            for e in employees:
                emp_options[f"{e['full_name']} · {e['department']}"] = e["id"]
            selected_emp_label = st.selectbox(
                "Lọc nhân sự",
                list(emp_options.keys()),
                label_visibility="collapsed",
            )
            selected_emp_id = emp_options[selected_emp_label]
        with f_room:
            room_options: Dict[str, Optional[int]] = {"Tất cả phòng họp (4)": None}
            for r in rooms:
                tags = []
                if r["has_projector"]:
                    tags.append("Máy chiếu")
                if r["has_video_conf"]:
                    tags.append("Video")
                spec = f"{r['capacity']} chỗ" + (f", {', '.join(tags)}" if tags else "")
                room_options[f"{r['name']} ({spec})"] = r["id"]
            selected_room_label = st.selectbox(
                "Lọc phòng họp",
                list(room_options.keys()),
                label_visibility="collapsed",
            )
            selected_room_id = room_options[selected_room_label]

        all_meetings = repo.get_meetings_in_range(DEMO_DISPLAY_START, DEMO_DISPLAY_END)
        filtered_meetings = all_meetings
        if selected_emp_id is not None:
            filtered_meetings = [m for m in filtered_meetings if selected_emp_id in m["participant_ids"]]
        if selected_room_id is not None:
            filtered_meetings = [m for m in filtered_meetings if m["room_id"] == selected_room_id]

        # Chú thích trạng thái cơ bản (sạch emoji, chấm 6px)
        st.markdown(
            """
            <div class="legend-strip">
                <span style="font-weight:600;color:#475569;">Phân loại lịch:</span>
                <span class="legend-item"><span class="status-dot" style="background:#1e293b;"></span>Cố định (is_locked)</span>
                <span class="legend-item"><span class="status-dot" style="background:#d84a55;"></span>Khẩn cấp</span>
                <span class="legend-item"><span class="status-dot" style="background:#d68d23;"></span>Cao</span>
                <span class="legend-item"><span class="status-dot" style="background:#2563eb;"></span>Bình thường</span>
                <span class="legend-item"><span class="status-dot" style="background:#22a06b;"></span>Thấp</span>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # Thanh chú thích Visual HITL (chỉ hiện khi có pending_action, KHÔNG emoji)
        if st.session_state.pending_action:
            st.markdown(
                """
                <div class="hitl-legend-bar">
                    <span class="hitl-legend-title">Xem trước HITL:</span>
                    <span class="hitl-chip hitl-chip-new">
                        <span class="status-dot" style="background:#06b6d4;"></span>
                        <span>Dự kiến mới</span>
                    </span>
                    <span class="hitl-chip hitl-chip-old">
                        <span class="status-dot" style="background:#94a3b8;"></span>
                        <span>Cũ - sắp dời</span>
                    </span>
                    <span class="hitl-chip hitl-chip-moved">
                        <span class="status-dot" style="background:#9333ea;"></span>
                        <span>Dự kiến dời tới</span>
                    </span>
                    <span class="hitl-chip hitl-chip-cancel">
                        <span class="status-dot" style="background:#d84a55;"></span>
                        <span class="hitl-strike-text">Sắp hủy</span>
                    </span>
                </div>
                """,
                unsafe_allow_html=True,
            )

        if view_mode == "Lịch tuần":
            active_focus_date = (
                get_preview_focus_date(st.session_state.pending_action)
                or st.session_state.calendar_focus_date
                or DEMO_WEEK_START
            )
            cal_options = {
                "editable": False,
                "selectable": False,
                "initialView": "timeGridWeek",
                "initialDate": active_focus_date,
                "now": DEMO_ANCHOR_DATETIME,
                "firstDay": 1,
                "weekends": False,
                "allDaySlot": False,
                "slotMinTime": "08:00:00",
                "slotMaxTime": "18:00:00",
                "slotDuration": "00:30:00",
                "height": 560,
                "headerToolbar": {
                    "left": "prev,next today",
                    "center": "title",
                    "right": "timeGridWeek,timeGridDay,listWeek",
                },
                "locale": "vi",
            }
            events = build_calendar_events(filtered_meetings, st.session_state.pending_action)
            cal_key = (
                f"cal_v{st.session_state.calendar_version}"
                f"_e{selected_emp_id}_r{selected_room_id}_d{active_focus_date}"
            )
            cal_state = calendar(
                events=events,
                options=cal_options,
                custom_css=CALENDAR_PREVIEW_CSS,
                key=cal_key,
            )

            if cal_state and cal_state.get("callback") == "eventClick":
                ev = cal_state.get("eventClick", {}).get("event", {})
                props = ev.get("extendedProps", {})
                st.markdown(
                    f"""
                    <div class="ent-card" style="margin-top:0.5rem;">
                        <div class="ent-card-title">Chi tiết cuộc họp {_esc(props.get('meeting_id', ''))} · {_esc(props.get('title_raw', ''))}</div>
                        <div class="ent-card-sub">
                            <strong>Phòng:</strong> {_esc(props.get('room', ''))} &nbsp;|&nbsp;
                            <strong>Ưu tiên:</strong> {_esc(props.get('priority', ''))} &nbsp;|&nbsp;
                            <strong>Cố định:</strong> {_esc(props.get('is_locked', ''))}<br/>
                            <strong>Thành phần:</strong> {_esc(props.get('participants', ''))}
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
        else:
            st.caption(
                f"Hiển thị {len(filtered_meetings)} / {len(all_meetings)} cuộc họp đang hoạt động "
                "(phạm vi 15/03/2027 – 26/03/2027)."
            )
            table_rows = []
            for m in filtered_meetings:
                table_rows.append(
                    {
                        "ID": f"#{m['id']}",
                        "Ngày": _format_date_vn(m["start_time"]),
                        "Giờ": f"{m['start_time'][11:16]}–{m['end_time'][11:16]}",
                        "Tên cuộc họp": m["title"],
                        "Phòng": m["room_name"],
                        "Ưu tiên": PRIORITY_LABELS.get(int(m["priority"]), "Bình thường"),
                        "Cố định": "Có" if m["is_locked"] else "Không",
                        "Thành phần": ", ".join(p["short_name"] for p in m["participants"]),
                    }
                )
            st.dataframe(table_rows, width="stretch", hide_index=True, height=560)

    # ---- CỘT PHẢI (5): TRỢ LÝ AI & XÁC NHẬN HITL (2 TAB) ----
    with col_chat:
        tab_chat, tab_log = st.tabs(["Hội thoại & HITL", "Log kỹ thuật"])

        with tab_chat:
            queued_prompt: Optional[str] = None

            # Thu gọn 7 nút kịch bản chạy nhanh vào expander chip gọn để ưu tiên 65-70% chiều cao cho khung chat
            with st.expander("Kịch bản chạy nhanh (7 mẫu)", expanded=False):
                with st.container(key="quick_prompt_chips"):
                    r1_c1, r1_c2 = st.columns(2)
                    r2_c1, r2_c2 = st.columns(2)
                    for slot, (label, prompt_val) in zip([r1_c1, r1_c2, r2_c1, r2_c2], MAIN_DEMO_PROMPTS):
                        with slot:
                            if st.button(label, help=prompt_val, width="stretch", key=f"btn_{label}"):
                                queued_prompt = prompt_val

                    q_cols = st.columns(3)
                    for slot, (label, prompt_val) in zip(q_cols, V12_QUICK_PROMPTS):
                        with slot:
                            if st.button(label, help=prompt_val, width="stretch", key=f"btn_v12_{label}"):
                                queued_prompt = prompt_val

            if queued_prompt:
                handle_user_input(queued_prompt)
                st.rerun()

            # Luồng tin nhắn chat sạch Markdown (dành 65-70% chiều cao cột phải)
            chat_height = 385 if (st.session_state.waiting_confirmation and st.session_state.pending_action) else 475
            chat_box = st.container(height=chat_height, border=True, key="chat_scroll_box")
            with chat_box:
                for idx, msg in enumerate(st.session_state.messages):
                    role = msg["role"]
                    content = msg["content"]
                    trimmed = content.strip()

                    if role == "user":
                        if trimmed == "[Đồng ý cập nhật]":
                            st.markdown(
                                """
                                <div class="chat-user-row">
                                    <div class="chat-user-bubble chat-user-approve">
                                        <span class="status-dot" style="background:#bbf7d0;"></span>
                                        <span>[Đồng ý cập nhật]</span>
                                    </div>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                        elif trimmed == "[Hủy bỏ]":
                            st.markdown(
                                """
                                <div class="chat-user-row">
                                    <div class="chat-user-bubble chat-user-cancel">
                                        <span class="status-dot" style="background:#fecaca;"></span>
                                        <span>[Hủy bỏ]</span>
                                    </div>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                        else:
                            safe_html = _esc(content).replace("\n", "<br/>")
                            st.markdown(
                                f"""
                                <div class="chat-user-row">
                                    <div class="chat-user-bubble chat-user-default">{safe_html}</div>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                        continue

                    if role == "assistant":
                        tone = msg.get("tone")
                        if not tone:
                            if trimmed.startswith(("Đã lưu thành công", "Đã dời thành công", "Đã hủy thành công")):
                                tone = "approved"
                            elif trimmed.startswith("Đã hủy thao tác"):
                                tone = "cancelled"
                        if tone == "approved":
                            with st.container(key=f"ai_ok_{idx}"):
                                with st.chat_message("assistant"):
                                    st.markdown(content)
                            continue
                        if tone == "cancelled":
                            with st.container(key=f"ai_cancel_{idx}"):
                                with st.chat_message("assistant"):
                                    st.markdown(content)
                            continue

                    with st.chat_message(role):
                        st.markdown(content)

            # Thẻ xác nhận Human-in-the-Loop neo gọn ngay trên ô nhập chat
            if st.session_state.waiting_confirmation and st.session_state.pending_action:
                action = st.session_state.pending_action
                if action["type"] == "create":
                    nm = action["new_meeting"]
                    moved = action.get("rescheduled_meetings") or []
                    summary_html = (
                        f"<div class='hitl-confirm-title'>Chờ xác nhận lưu lịch mới</div>"
                        f"<strong>{_esc(nm['title'])}</strong> · "
                        f"{_esc(nm['start_time'][11:16])}–{_esc(nm['end_time'][11:16])}, "
                        f"{_esc(_format_date_vn(nm['start_time']))}, {_esc(nm['room_name'])}"
                        + (f" (điều phối dời {len(moved)} cuộc họp)" if moved else "")
                    )
                elif action["type"] == "reschedule":
                    tm = action["target_meeting"]
                    moved = action.get("rescheduled_meetings") or []
                    summary_html = (
                        f"<div class='hitl-confirm-title'>Chờ xác nhận dời lịch #{_esc(tm['id'])}</div>"
                        f"<strong>{_esc(tm['title'])}</strong> · "
                        f"{_esc(tm['old_start_time'][11:16])}–{_esc(tm['old_end_time'][11:16])} → "
                        f"{_esc(tm['new_start_time'][11:16])}–{_esc(tm['new_end_time'][11:16])}, "
                        f"{_esc(_format_date_vn(tm['new_start_time']))}, {_esc(tm['new_room_name'])}"
                        + (f" (điều phối thêm {len(moved)} cuộc họp)" if moved else "")
                    )
                else:
                    m = action["meeting"]
                    summary_html = (
                        f"<div class='hitl-confirm-title'>Chờ xác nhận hủy lịch #{_esc(m['id'])}</div>"
                        f"<strong>{_esc(m['title'])}</strong> · "
                        f"{_esc(m['start_time'][11:16])}–{_esc(m['end_time'][11:16])}, "
                        f"{_esc(_format_date_vn(m['start_time']))}"
                    )

                st.markdown(f"<div class='hitl-confirm-banner'>{summary_html}</div>", unsafe_allow_html=True)
                b_ok, b_cancel = st.columns(2)
                with b_ok:
                    with st.container(key="hitl_btn_ok"):
                        if st.button("Đồng ý cập nhật", type="primary", width="stretch", key="hitl_ok"):
                            handle_confirmation(approved=True)
                            st.rerun()
                with b_cancel:
                    with st.container(key="hitl_btn_cancel"):
                        if st.button("Hủy bỏ", type="secondary", width="stretch", key="hitl_cancel"):
                            handle_confirmation(approved=False)
                            st.rerun()

            # Thanh nhập chat đặt ngang hàng nút Dừng / Đặt lại phiên xử lý (cùng chiều cao 40px)
            with st.container(key="chat_bottom_bar"):
                in_col, stop_col = st.columns([6.8, 3.2], vertical_alignment="center")
                with in_col:
                    user_text = st.chat_input(
                        "Nhập yêu cầu tiếng Việt (VD: Xếp họp 1 tiếng chiều thứ Năm...)",
                        key="main_chat_input",
                    )
                with stop_col:
                    if st.button(
                        "Dừng / Đặt lại phiên xử lý",
                        help="Hủy bản nháp hoặc thao tác chờ xác nhận đang mở và đặt lại phiên xử lý",
                        type="secondary",
                        width="stretch",
                        key="btn_reset_session_inline",
                    ):
                        reset_processing_session(keep_messages=True)
                        st.rerun()

            if user_text:
                handle_user_input(user_text)
                st.rerun()

        with tab_log:
            dbg = st.session_state.last_debug
            if not dbg:
                st.info(
                    "Chưa có dữ liệu log kỹ thuật. Hãy gửi một yêu cầu trong khung hội thoại để xem "
                    "`model_used`, độ trễ LLM/CP-SAT, `solver_status` và JSON trích xuất."
                )
            else:
                model_val = dbg.get("model_used") or dbg.get("llm_model") or "N/A"
                extract_val = (
                    f"{dbg['extract_time_ms']} ms"
                    if dbg.get("extract_time_ms") is not None
                    else "—"
                )
                solve_val = (
                    f"{dbg['solve_time_ms']} ms"
                    if dbg.get("solve_time_ms") is not None
                    else "—"
                )

                d1, d2 = st.columns(2)
                d1.metric("model_used", model_val)
                d2.metric("solver_status", dbg.get("solver_status") or "N/A")

                d3, d4 = st.columns(2)
                d3.metric("extract_time_ms", extract_val)
                d4.metric("solve_time_ms", solve_val)

                d5, d6 = st.columns(2)
                d5.metric("used_fallback", "Có" if dbg.get("used_fallback") else "Không")
                d6.metric("effective_priority", str(dbg.get("effective_priority") or "N/A"))

                err_text = dbg.get("error") or dbg.get("llm_error")
                if err_text:
                    st.error(f"Lỗi API gần nhất: {err_text}")

                if dbg.get("llm_attempt_errors"):
                    with st.expander("Chi tiết các lần thử gọi LLM", expanded=False):
                        for line in dbg["llm_attempt_errors"]:
                            st.code(line, language="text")

                if dbg.get("extracted_json"):
                    st.markdown("**extracted_json**")
                    st.json(dbg["extracted_json"])

                if dbg.get("execution_trace"):
                    with st.expander("Dấu vết thực thi 4 bước (execution_trace)", expanded=False):
                        render_execution_trace(dbg, key_prefix="main_log")


# ==================== MÀN HÌNH 2: KIẾN TRÚC AGENT ====================
def render_screen_architecture() -> None:
    st.markdown(
        """
        <div class="ent-card">
            <div class="ent-card-title">Kiến trúc Lai Neuro-Symbolic (5 nút LangGraph)</div>
            <div class="ent-card-sub">
                Tách bạch tầng <strong>Neural</strong> (hiểu ngôn ngữ tiếng Việt và xuất JSON theo lược đồ Pydantic)
                khỏi tầng <strong>Symbolic</strong> (đối chiếu SQLite và giải tối ưu ràng buộc cứng bằng Google OR-Tools CP-SAT),
                được bảo vệ bởi điểm ngắt <strong>Human-in-the-Loop</strong> trước khi ghi CSDL.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        """
        <div class="arch-flow">
            <div class="arch-node">
                <div class="arch-step-badge pill-blue">Bước 1 · Neural</div>
                <div class="arch-node-name">extract_node</div>
                <div class="arch-node-desc">Gọi Gemini Structured Output (auto-fallback), hợp nhất ngữ cảnh bản nháp và phân giải ngày tương đối 14 ngày.</div>
            </div>
            <div class="arch-node">
                <div class="arch-step-badge pill-purple">Bước 2 · SQLite</div>
                <div class="arch-node-name">resolve_entities_node</div>
                <div class="arch-node-desc">Đối chiếu danh bạ 15 nhân sự, 4 phòng ban, phát hiện trùng tên hoặc cụm mơ hồ và kiểm tra trường bắt buộc.</div>
            </div>
            <div class="arch-node">
                <div class="arch-step-badge pill-success">Bước 3 · CP-SAT</div>
                <div class="arch-node-name">solve_schedule_node</div>
                <div class="arch-node-desc">Giải tối ưu OR-Tools CP-SAT với ràng buộc cứng 0% xung đột, bảo vệ lịch khóa và sinh tối đa 3 khung gợi ý.</div>
            </div>
            <div class="arch-node">
                <div class="arch-step-badge pill-warn">Bước 4 · HITL Gate</div>
                <div class="arch-node-name">interrupt_before</div>
                <div class="arch-node-desc">Tạm dừng trạng thái trong SqliteSaver, hiển thị Visual HITL trên bảng lịch 2 tuần để quản trị viên duyệt.</div>
            </div>
            <div class="arch-node">
                <div class="arch-step-badge pill-success">Bước 5 · Commit</div>
                <div class="arch-node-name">commit_db_node</div>
                <div class="arch-node-desc">Chỉ chạy sau khi bấm Đồng ý: ghi giao dịch nguyên tử xuống SQLite và hậu kiểm bằng check_conflicts().</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    c_left, c_right = st.columns([5.5, 4.5], gap="large")

    with c_left:
        st.markdown(
            """
            <div class="ent-card">
                <div class="ent-card-title">Node Inspector · Cấu hình thật từ app/config.py</div>
                <div class="ent-card-sub">Đọc trực tiếp từ biến cấu hình đang nạp trong tiến trình Python hiện tại (không lộ API key).</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        cfg_rows = [
            {"Tham số": "DEFAULT_CLOUD_MODEL", "Giá trị hiện tại": DEFAULT_CLOUD_MODEL, "Vai trò": "Mô hình chính tầng Neural"},
            {"Tham số": "FALLBACK_CLOUD_MODEL", "Giá trị hiện tại": FALLBACK_CLOUD_MODEL, "Vai trò": "Mô hình dự phòng tự động khi 429/503/504"},
            {"Tham số": "LLM_TIMEOUT_SECONDS", "Giá trị hiện tại": f"{LLM_TIMEOUT_SECONDS} giây", "Vai trò": "Giới hạn chờ mỗi lượt gọi LLM"},
            {"Tham số": "temperature", "Giá trị hiện tại": "0.0 (Structured Output)", "Vai trò": "Đảm bảo đầu ra JSON ổn định, xác định"},
            {"Tham số": "SLOT_MINUTES", "Giá trị hiện tại": f"{SLOT_MINUTES} phút / khe", "Vai trò": "Độ phân giải thời gian CP-SAT (08:30–17:30)"},
            {"Tham số": "DEMO_DISPLAY_RANGE", "Giá trị hiện tại": f"{DEMO_DISPLAY_START} → {DEMO_DISPLAY_END}", "Vai trò": "Phạm vi hiển thị 2 tuần làm việc"},
        ]
        st.dataframe(cfg_rows, width="stretch", hide_index=True)

    with c_right:
        st.markdown(
            """
            <div class="ent-card">
                <div class="ent-card-title">Chọn mô hình phiên chạy hiện tại</div>
                <div class="ent-card-sub">Chỉ liệt kê các mô hình thực sự được cấu hình trong dự án và áp dụng trực tiếp vào <code>st.session_state.selected_model</code>.</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        model_choices = list(AVAILABLE_CLOUD_MODELS) or [DEFAULT_CLOUD_MODEL]
        curr_idx = (
            model_choices.index(st.session_state.selected_model)
            if st.session_state.selected_model in model_choices
            else 0
        )
        chosen_model = st.selectbox(
            "Mô hình ưu tiên cho phiên này",
            options=model_choices,
            index=curr_idx,
            key="inspector_model_select",
        )
        if chosen_model != st.session_state.selected_model:
            st.session_state.selected_model = chosen_model
            st.success(f"Đã cập nhật mô hình ưu tiên của phiên sang: {chosen_model}")
            st.rerun()

        node_details = {
            "extract_node": (
                "Đầu vào: câu tiếng Việt + 6 lượt hội thoại gần nhất + bản nháp cũ + danh sách gợi ý đang mở. "
                "Đầu ra: JSON chuẩn hóa theo SchedulingRequest và dấu vết Bước 1."
            ),
            "resolve_entities_node": (
                "Đầu vào: participant_mentions từ bản nháp. Truy vấn bảng employees trong SQLite theo 5 tầng ưu tiên "
                "(chặn cụm mơ hồ -> chức danh -> họ tên -> tên ngắn -> phòng ban -> khớp token)."
            ),
            "solve_schedule_node": (
                "Đầu vào: lịch hiện có trong ngày + danh sách phòng họp + thông số cuộc họp. "
                "Chạy CP-SAT với time_limit = 2.0s; nếu INFEASIBLE tự động gọi _find_same_day_alternatives() tìm tối đa 3 khung."
            ),
            "HITL Gate": (
                "Cấu hình interrupt_before=['commit_db_node'] trên LangGraph SqliteSaver. "
                "Cho phép xem trước thay đổi trực quan (tạo mới / dời / hủy) trước khi ghi xuống DB."
            ),
            "commit_db_node": (
                "Ghi nguyên tử qua SchedulerRepository.apply_schedule_changes() hoặc cancel_meeting(), "
                "sau đó gọi check_conflicts() để hậu kiểm 0 xung đột."
            ),
        }
        selected_node = st.selectbox("Xem đặc tả chi tiết nút", list(node_details.keys()))
        st.info(node_details[selected_node])


# ==================== MÀN HÌNH 3: RÀNG BUỘC & MÃ NGUỒN ====================
def render_screen_constraints() -> None:
    constraints = [
        (
            "1. Bảo vệ giờ nghỉ trưa (12:00 – 13:30)",
            "Mọi khe thời gian từ 12:00 đến 13:30 (slot 14..19) đều bị loại khỏi miền nghiệm của CP-SAT. Cuộc họp chỉ được phép rơi trọn trong buổi sáng (08:30–12:00) hoặc buổi chiều (13:30–17:30).",
            "app/solver/time_utils.py · valid_start_intervals()",
        ),
        (
            "2. Khóa lịch cố định (is_locked = 1)",
            "Các cuộc họp có cờ is_locked = 1 được cố định hoàn toàn tọa độ thời gian và phòng họp trong mô hình CP-SAT; đồng thời bị chặn tuyệt đối ở cả hai nút prepare_reschedule_node và prepare_cancel_node.",
            "app/solver/cpsat_scheduler.py & app/agent/nodes.py",
        ),
        (
            "3. Bảo toàn thiết bị phòng khi dời lịch",
            "Khi dời một cuộc họp hiện có (dời trực tiếp hoặc bị lịch ưu tiên cao hơn đẩy), phòng mới bắt buộc thỏa mãn đủ sức chứa và bảo toàn các thiết bị phòng cũ đang dùng (has_projector, has_video_conf).",
            "app/solver/cpsat_scheduler.py · preserve_existing_equipment=True",
        ),
        (
            "4. Tự nâng ưu tiên Ban Giám đốc",
            "Nếu người dùng không nêu rõ độ ưu tiên (priority = None) nhưng thành phần có nhân sự thuộc Ban Giám đốc (seniority_level == 3), hệ thống tự động nâng mức ưu tiên hiệu lực lên 3 (Cao).",
            "app/agent/nodes.py · resolve_effective_priority()",
        ),
        (
            "5. Chỉ đẩy lịch ưu tiên thấp hơn hẳn",
            "Bộ giải chỉ được phép điều phối dời cuộc họp cũ khi existing.priority < new.priority và existing.is_locked == 0. Hai cuộc họp ngang cấp ưu tiên tuyệt đối không được đẩy nhau.",
            "app/solver/cpsat_scheduler.py · allow_reschedule=True",
        ),
    ]

    st.markdown(
        """
        <div class="ent-card">
            <div class="ent-card-title">5 Ràng Buộc Symbolic Cốt Lõi (Đảm Bảo 0% Xung Đột Cứng)</div>
            <div class="ent-card-sub">Mọi đề xuất lịch họp đều được xác minh toán học bằng Google OR-Tools CP-SAT trước khi gửi tới cổng HITL.</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    for title, desc, source_ref in constraints:
        st.markdown(
            f"""
            <div class="ent-card" style="padding:0.8rem 1rem;margin-bottom:0.55rem;">
                <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;">
                    <span class="ent-card-title" style="margin:0;">{_esc(title)}</span>
                    <span class="status-pill pill-neutral" style="font-family:ui-monospace,monospace;">{_esc(source_ref)}</span>
                </div>
                <div class="ent-card-sub" style="margin-top:5px;">{_esc(desc)}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # System Prompt tiếng Việt ở chế độ chỉ xem (Read-only), thu gọn mặc định
    sample_prompt = build_extraction_prompt(
        user_message="(Nội dung tin nhắn người dùng sẽ được chèn tại đây ở thời điểm chạy)",
        draft_request=None,
        chat_history=None,
        suggested_alternatives=None,
    )
    with st.expander("System Prompt tiếng Việt (chế độ chỉ xem · Read-only)", expanded=False):
        st.code(sample_prompt, language="markdown")

    # Khung xem mã nguồn 2 tab đọc trực tiếp từ mã nguồn và Pydantic schema
    st.markdown("#### Mã nguồn tầng Symbolic & Lược đồ JSON")
    tab_solver, tab_schema = st.tabs(["cpsat_scheduler.py", "scheduling_schema.json"])

    with tab_solver:
        solver_path = BASE_DIR / "app" / "solver" / "cpsat_scheduler.py"
        if solver_path.exists():
            st.code(solver_path.read_text(encoding="utf-8"), language="python")
        else:
            st.error("Không tìm thấy tệp app/solver/cpsat_scheduler.py.")

    with tab_schema:
        schema_json = json.dumps(
            SchedulingRequest.model_json_schema(),
            indent=2,
            ensure_ascii=False,
        )
        st.code(schema_json, language="json")


# ==================== MÀN HÌNH 4: KIỂM THỬ & SANDBOX ====================
def render_screen_sandbox(repo: SchedulerRepository) -> None:
    st.markdown(
        """
        <div class="ent-card">
            <div class="ent-card-title">Kiểm thử & Sandbox · Phân Tích Dấu Vết Thực Thi 3 Lớp</div>
            <div class="ent-card-sub">
                Chạy thử cô lập trên luồng riêng (không gọi <code>commit_db_node</code> xuống <code>data/scheduler.db</code> gốc).
                Kiểm tra trực tiếp <strong>Dùng gì / Đã làm gì / Tìm thấy gì</strong> ở từng bước và <strong>Dải đối chiếu lịch 1 ngày</strong>
                trước khi quyết định chuyển sang màn hình chính để xác nhận HITL.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 6 thẻ kịch bản mẫu v1.2 (lưới 3x2)
    st.markdown("#### 6 Kịch bản kiểm thử mẫu v1.2")
    for row_start in (0, 3):
        cols = st.columns(3, gap="medium")
        for col, sc in zip(cols, SANDBOX_SCENARIOS[row_start : row_start + 3]):
            with col:
                st.markdown(
                    f"""
                    <div class="ent-card" style="min-height:112px;margin-bottom:0.45rem;">
                        <div class="ent-card-title">{_esc(sc['title'])}</div>
                        <div class="ent-card-sub">{_esc(sc['desc'])}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                if st.button(
                    f"Chạy thử {sc['id']}",
                    width="stretch",
                    key=f"sb_run_{sc['id']}",
                ):
                    st.session_state.sandbox_prompt_text = sc["prompt"]
                    run_sandbox_scenario(sc["prompt"], mode=sc["mode"])
                    st.rerun()

    st.markdown("#### Chạy câu yêu cầu tùy chỉnh trong Sandbox")
    sb_in_col, sb_btn_col = st.columns([8, 2], vertical_alignment="bottom")
    with sb_in_col:
        custom_prompt = st.text_input(
            "Nhập câu tiếng Việt cần phân tích",
            value=st.session_state.sandbox_prompt_text,
            key="sb_custom_input",
        )
    with sb_btn_col:
        run_custom = st.button("Chạy phân tích", type="primary", width="stretch", key="sb_run_custom")

    if run_custom and custom_prompt.strip():
        st.session_state.sandbox_prompt_text = custom_prompt.strip()
        run_sandbox_scenario(custom_prompt.strip(), mode="agent")
        st.rerun()

    sb = st.session_state.get("sandbox_result")
    if not sb:
        st.info("Chọn một trong 6 kịch bản mẫu phía trên hoặc nhập câu tiếng Việt để xem Dấu vết thực thi 4 bước và Dải đối chiếu lịch 1 ngày.")
        return

    sb_dbg = sb.get("debug_info") or {}
    sb_pending = sb.get("pending_action")

    # Thanh hành động chuyển sang Lịch & Xác nhận HITL nếu có pending_action
    res_head_l, res_head_r = st.columns([6.5, 3.5], vertical_alignment="center")
    with res_head_l:
        st.markdown("#### Kết quả phản hồi & Dấu vết thực thi 4 bước")
    with res_head_r:
        if sb.get("waiting_confirmation") and sb_pending and not sb.get("is_error_sim"):
            if st.button(
                "Chuyển sang Lịch & Xác nhận HITL",
                type="primary",
                width="stretch",
                key="sb_promote_hitl",
            ):
                promote_sandbox_to_main_hitl()
                st.rerun()

    # Hiển thị phản hồi trợ lý từ lượt Sandbox
    with st.container(border=True):
        st.caption(f"Đầu vào Sandbox: {sb.get('prompt', '')}")
        st.markdown(sb.get("response", ""))

    # Dấu vết thực thi 4 bước (3 lớp)
    render_execution_trace(sb_dbg, key_prefix="sandbox_main")

    # Dải đối chiếu lịch 1 ngày (Trước -> Sau) khi có affected_date
    affected_date = sb_dbg.get("affected_date") or get_preview_focus_date(sb_pending)
    if affected_date:
        render_day_comparison_strip(repo, affected_date, sb_pending)


# ==================== KHỞI TẠO & APP SHELL CHÍNH ====================
init_session_state()

st.markdown(DESIGN_SYSTEM_CSS, unsafe_allow_html=True)

repo = SchedulerRepository()
employees = repo.get_all_employees()
rooms = repo.get_all_rooms()
dashboard_metrics = repo.get_dashboard_metrics(DEMO_DISPLAY_START, DEMO_DISPLAY_END)

# ==================== SIDEBAR CỐ ĐỊNH ====================
with st.sidebar:
    st.markdown(
        """
        <div class="brand-header">
            <div class="brand-title">AI Meeting Scheduler</div>
            <div class="brand-sub">NEURO-SYMBOLIC · v1.2</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown('<div class="sidebar-section-label">Điều hướng</div>', unsafe_allow_html=True)
    with st.container(key="sidebar_nav_pills"):
        for idx, page_name in enumerate(NAV_PAGES):
            is_selected = st.session_state.active_page == page_name
            if st.button(
                page_name,
                type="primary" if is_selected else "secondary",
                width="stretch",
                key=f"nav_pill_{idx}",
            ):
                if not is_selected:
                    st.session_state.active_page = page_name
                    st.rerun()

    active_page = st.session_state.active_page

    st.divider()
    st.markdown('<div class="sidebar-section-label">Trạng thái Symbolic & Dữ liệu</div>', unsafe_allow_html=True)

    n_conflicts = int(dashboard_metrics["conflict_count"])
    db_dot_color = "#22a06b" if n_conflicts == 0 else "#d84a55"
    db_text_color = "#15704b" if n_conflicts == 0 else "#ad3138"

    st.markdown(
        f"""
        <div class="sidebar-status-card">
            <div class="sidebar-status-line">
                Mốc thời gian Demo:<br/>
                <span class="sidebar-status-strong">Thứ Hai, 15/03/2027 · 09:00</span>
            </div>
            <div class="sidebar-db-row" style="color:{db_text_color};">
                <span class="status-dot" style="background:{db_dot_color};"></span>
                <span>SQLite: {n_conflicts} xung đột cứng</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.container(key="sidebar_reset_box"):
        if st.button("Khôi phục mẫu (21 lịch)", type="secondary", width="stretch", key="sidebar_reset_db"):
            repo.reset_database()
            reset_processing_session(keep_messages=False)
            st.toast("Đã khôi phục 21 lịch họp mẫu ban đầu trong SQLite.")
            st.rerun()

    st.markdown(
        """
        <div class="profile-card">
            <div class="profile-avatar">NA</div>
            <div>
                <div class="profile-name">Nguyễn Văn A</div>
                <div class="profile-role">Admin - Demo v1.2</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

# ==================== TOPBAR & NỘI DUNG MÀN HÌNH ====================
render_topbar(active_page, st.session_state.last_debug)

if active_page == NAV_PAGES[0]:
    render_screen_schedule(repo, employees, rooms, dashboard_metrics)
elif active_page == NAV_PAGES[1]:
    render_screen_architecture()
elif active_page == NAV_PAGES[2]:
    render_screen_constraints()
else:
    render_screen_sandbox(repo)
