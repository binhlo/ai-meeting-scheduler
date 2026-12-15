from langchain_google_genai import ChatGoogleGenerativeAI
from app.config import DEFAULT_CLOUD_MODEL, GEMINI_API_KEY


def get_llm(provider: str = "cloud", timeout: int = 20, max_retries: int = 1):
    if provider == "cloud":
        if not GEMINI_API_KEY or "dan_api_key" in GEMINI_API_KEY:
            raise ValueError(
                "Chưa cấu hình GEMINI_API_KEY hợp lệ trong file .env. "
                "Hãy lấy khóa miễn phí tại aistudio.google.com và dán vào file .env."
            )
        return ChatGoogleGenerativeAI(
            model=DEFAULT_CLOUD_MODEL,
            google_api_key=GEMINI_API_KEY,
            timeout=timeout,
            max_retries=max_retries,
        )

    raise ValueError(f"Provider '{provider}' chưa được hỗ trợ ở bản Demo v1.")
