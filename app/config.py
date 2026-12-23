import os
from pathlib import Path
from dotenv import load_dotenv

# Đường dẫn gốc dự án
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "scheduler.db"
CHECKPOINT_DB_PATH = DATA_DIR / "langgraph_checkpoints.db"
SCHEMA_PATH = BASE_DIR / "app" / "database" / "schema.sql"

# Nạp biến môi trường từ file .env
load_dotenv(BASE_DIR / ".env")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
DEFAULT_CLOUD_MODEL = os.getenv("DEFAULT_CLOUD_MODEL", "gemini-3.5-flash-lite")
FALLBACK_CLOUD_MODEL = os.getenv("FALLBACK_CLOUD_MODEL", "gemini-3.8-flash")
AVAILABLE_CLOUD_MODELS = tuple(
    dict.fromkeys(m for m in (DEFAULT_CLOUD_MODEL, FALLBACK_CLOUD_MODEL) if m)
)
DEFAULT_LOCAL_MODEL = os.getenv("DEFAULT_LOCAL_MODEL", "qwen2.5:7b-instruct-q4_K_M")
LLM_TIMEOUT_SECONDS = int(os.getenv("LLM_TIMEOUT_SECONDS", "14"))

# Mốc thời gian giả lập cố định cho tuần demo (Thứ Hai 15/03/2027)
DEMO_ANCHOR_DATETIME = "2027-03-15T09:00:00"
DEMO_WEEK_START = "2027-03-15"
DEMO_WEEK_END = "2027-03-19"
DEMO_DISPLAY_START = DEMO_WEEK_START
DEMO_DISPLAY_END = "2027-03-26"  # Phạm vi hiển thị 2 tuần làm việc (khớp bảng 14 ngày)

# Quy định giờ hành chính (bước nhảy 15 phút, mốc 0 = 08:30)
SLOT_MINUTES = 15
WORKDAY_START_HOUR = 8
WORKDAY_START_MINUTE = 30
MORNING_SLOTS = (0, 14)     # 08:30 -> 12:00
AFTERNOON_SLOTS = (20, 36)  # 13:30 -> 17:30 (nghỉ trưa: 14..17)