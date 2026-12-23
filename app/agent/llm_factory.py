import time
from typing import Any, Dict, List, Optional, Tuple, Type

from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel

from app.config import (
    DEFAULT_CLOUD_MODEL,
    FALLBACK_CLOUD_MODEL,
    GEMINI_API_KEY,
    LLM_TIMEOUT_SECONDS,
)

TRANSIENT_ERROR_TOKENS = (
    "429",
    "RESOURCE_EXHAUSTED",
    "503",
    "UNAVAILABLE",
    "504",
    "DEADLINE_EXCEEDED",
    "TIMEOUT",
    "TIMED OUT",
    "OVERLOADED",
)

FALLBACK_TRIGGER_TOKENS = TRANSIENT_ERROR_TOKENS + ("404", "NOT_FOUND")


class LLMInvocationError(RuntimeError):
    """Lỗi có cấu trúc khi gọi mô hình AI, mang theo metadata cho debug_info."""

    def __init__(
        self,
        message: str,
        model_used: str,
        raw_error: str,
        used_fallback: bool = False,
        attempts: int = 1,
        attempt_errors: Optional[List[str]] = None,
    ):
        super().__init__(message)
        self.model_used = model_used
        self.raw_error = raw_error
        self.used_fallback = used_fallback
        self.attempts = attempts
        self.attempt_errors = attempt_errors or []


def _is_transient_error(err_text: str) -> bool:
    upper = err_text.upper()
    return any(tok in upper for tok in TRANSIENT_ERROR_TOKENS)


def _should_try_fallback(err_text: str) -> bool:
    upper = err_text.upper()
    return any(tok in upper for tok in FALLBACK_TRIGGER_TOKENS)


def classify_llm_error_friendly(raw_error: str) -> str:
    """Chuyển đổi lỗi kỹ thuật sang thông báo tiếng Việt thân thiện, không rò rỉ gRPC/JSON."""
    upper = (raw_error or "").upper()
    if "GEMINI_API_KEY" in upper or "AISTUDIO.GOOGLE.COM" in upper:
        return (
            "Chưa cấu hình GEMINI_API_KEY hợp lệ trong file .env. "
            "Hãy lấy khóa miễn phí tại aistudio.google.com và dán vào file .env."
        )
    if "503" in upper or "UNAVAILABLE" in upper or "OVERLOADED" in upper:
        return (
            "⏳ Máy chủ mô hình AI (Google Gemini) hiện đang tạm thời quá tải hoặc gián đoạn (503). "
            "Hệ thống đã thử chuyển sang mô hình dự phòng nhưng chưa thành công, bạn vui lòng thử gửi lại sau ít phút nhé."
        )
    if (
        "504" in upper
        or "DEADLINE_EXCEEDED" in upper
        or "TIMEOUT" in upper
        or "TIMED OUT" in upper
    ):
        return (
            f"⏳ Yêu cầu tới mô hình AI đã quá thời gian chờ ({LLM_TIMEOUT_SECONDS} giây / 504). "
            "Bạn vui lòng thử gửi lại câu ngắn gọn hơn hoặc kiểm tra kết nối mạng nhé."
        )
    if "429" in upper or "RESOURCE_EXHAUSTED" in upper:
        return (
            "⏳ Mô hình AI tạm thời đạt giới hạn lượt gọi miễn phí mỗi phút (429). "
            "Bạn vui lòng đợi khoảng 30–60 giây rồi gửi lại yêu cầu nhé."
        )
    return (
        "⚠️ Hiện không thể kết nối hoặc xử lý yêu cầu với mô hình AI. "
        "Bạn vui lòng thử lại sau giây lát (chi tiết kỹ thuật đã được ghi nhận trong tab Log kỹ thuật)."
    )


def get_llm(
    provider: str = "cloud",
    model_name: Optional[str] = None,
    timeout: int = LLM_TIMEOUT_SECONDS,
    max_retries: int = 0,
):
    if provider == "cloud":
        if not GEMINI_API_KEY or "dan_api_key" in GEMINI_API_KEY:
            raise ValueError(
                "Chưa cấu hình GEMINI_API_KEY hợp lệ trong file .env. "
                "Hãy lấy khóa miễn phí tại aistudio.google.com và dán vào file .env."
            )
        target_model = model_name or DEFAULT_CLOUD_MODEL
        return ChatGoogleGenerativeAI(
            model=target_model,
            google_api_key=GEMINI_API_KEY,
            timeout=timeout,
            max_retries=max_retries,
        )

    raise ValueError(f"Provider '{provider}' chưa được hỗ trợ ở bản Demo v1.2.")


def invoke_structured_with_fallback(
    prompt: str,
    schema: Type[BaseModel],
    provider: str = "cloud",
    timeout: int = LLM_TIMEOUT_SECONDS,
    retries_per_model: int = 1,
    retry_delay_seconds: float = 1.5,
    preferred_model: Optional[str] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """
    Gọi LLM Structured Output với timeout ngắn, retry delay ngắn khi gặp 429/503/504
    và tự động dự phòng sang FALLBACK_CLOUD_MODEL nếu model chính quá tải.
    """
    primary_model = preferred_model or DEFAULT_CLOUD_MODEL
    candidate_models: List[str] = [primary_model]
    for fallback_candidate in (DEFAULT_CLOUD_MODEL, FALLBACK_CLOUD_MODEL):
        if fallback_candidate and fallback_candidate not in candidate_models:
            candidate_models.append(fallback_candidate)

    attempt_errors: List[str] = []
    total_attempts = 0
    last_model = candidate_models[0]
    last_raw_error = ""

    for idx, model_name in enumerate(candidate_models):
        last_model = model_name
        max_tries = max(1, 1 + retries_per_model)
        for try_num in range(1, max_tries + 1):
            total_attempts += 1
            try:
                llm = get_llm(
                    provider=provider,
                    model_name=model_name,
                    timeout=timeout,
                    max_retries=0,
                )
                structured_llm = llm.with_structured_output(schema)
                result = structured_llm.invoke(prompt)
                return result, {
                    "model_used": model_name,
                    "used_fallback": idx > 0,
                    "attempts": total_attempts,
                    "attempt_errors": attempt_errors,
                }
            except ValueError as ve:
                # Lỗi cấu hình khóa API / provider không hợp lệ -> dừng ngay
                raw_err = str(ve)
                attempt_errors.append(f"[{model_name}#{try_num}] {raw_err}")
                raise LLMInvocationError(
                    classify_llm_error_friendly(raw_err),
                    model_used=model_name,
                    raw_error=raw_err,
                    used_fallback=idx > 0,
                    attempts=total_attempts,
                    attempt_errors=attempt_errors,
                ) from ve
            except Exception as exc:
                raw_err = str(exc)
                last_raw_error = raw_err
                attempt_errors.append(f"[{model_name}#{try_num}] {raw_err}")

                if _is_transient_error(raw_err) and try_num < max_tries:
                    time.sleep(retry_delay_seconds)
                    continue

                # Nếu gặp lỗi quá tải / không khả dụng và còn model dự phòng -> chuyển model
                if _should_try_fallback(raw_err) and idx + 1 < len(candidate_models):
                    time.sleep(1.0)
                    break

                raise LLMInvocationError(
                    classify_llm_error_friendly(raw_err),
                    model_used=model_name,
                    raw_error=raw_err,
                    used_fallback=idx > 0,
                    attempts=total_attempts,
                    attempt_errors=attempt_errors,
                ) from exc

    raise LLMInvocationError(
        classify_llm_error_friendly(last_raw_error),
        model_used=last_model,
        raw_error=last_raw_error,
        used_fallback=len(candidate_models) > 1,
        attempts=total_attempts,
        attempt_errors=attempt_errors,
    )
