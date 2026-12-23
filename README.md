# AI Agent Lập và Điều Phối Lịch Họp Doanh Nghiệp (Demo v1.2)

Hệ thống trợ lý AI lập lịch và điều phối xung đột cuộc họp doanh nghiệp bằng tiếng Việt tự nhiên, xây dựng theo **kiến trúc lai Neuro-Symbolic** kết hợp giữa **LLM Structured Output (Google Gemini)**, **LangGraph (có Human-in-the-Loop)**, **bộ giải tối ưu tổ hợp Google OR-Tools CP-SAT** và **SQLite**.

---

## 1. Tổng quan & Kiến trúc hệ thống

### 1.1. Mục tiêu bài toán
Trong môi trường doanh nghiệp, việc lập và điều chỉnh lịch họp qua hội thoại tự nhiên thường gặp các thách thức:
- Yêu cầu tiếng Việt đa dạng, có thể mơ hồ, trùng tên nhân sự hoặc thiếu thông tin ràng buộc.
- Ràng buộc cứng phức tạp: không trùng lịch nhân sự, không trùng phòng họp, đủ sức chứa, đúng trang thiết bị (máy chiếu / họp trực tuyến), tôn trọng giờ hành chính và khung nghỉ trưa.
- Xung đột lịch khi có cuộc họp khẩn cấp: cần tự động điều phối dời các lịch ưu tiên thấp hơn nhưng **tuyệt đối không xâm phạm lịch cố định (`is_locked = 1`)** và hạn chế tối đa xáo trộn.
- Yêu cầu an toàn dữ liệu: không tự ý ghi/sửa/xóa CSDL nếu chưa có xác nhận rõ ràng của người dùng.

Hệ thống tách bạch rõ hai trách nhiệm theo hướng **Neuro-Symbolic**:
- **Phần Neural (LLM — Gemini Structured Output):** Chỉ chịu trách nhiệm hiểu ngữ nghĩa tiếng Việt, bám ngữ cảnh hội thoại nhiều lượt và xuất dữ liệu có cấu trúc theo lược đồ Pydantic (`SchedulingRequest`). LLM **không** tự suy luận giờ trống hay tự sửa CSDL.
- **Phần Symbolic (Repository + Google OR-Tools CP-SAT + LangGraph HITL):** Đảm nhiệm phân giải thực thể từ CSDL, kiểm tra tính hợp lệ, giải bài toán thỏa mãn ràng buộc & tối ưu hóa để bảo đảm **0% xung đột cứng**, và tạm dừng tại điểm ngắt **Human-in-the-Loop (HITL)** chờ người dùng phê duyệt trước khi thực thi giao dịch nguyên tử xuống SQLite.

### 1.2. Kiến trúc phân tầng

| Tầng | Thành phần công nghệ | Vai trò chính trong mã nguồn |
|---|---|---|
| **Giao diện (UI / CLI)** | `Streamlit`, `streamlit-calendar`, CLI | Giao diện Web trực quan (Chat + `st.status` + Nút dừng phiên + Visual HITL trên lịch 2 tuần + Bảng chi tiết + Tab Log kỹ thuật riêng) tại `ui/streamlit_app.py` và chế độ CLI tại `app/agent/graph.py`. |
| **Hiểu ngôn ngữ (Neural)** | `langchain-google-genai`, `Pydantic` | Trích xuất ý định và thực thể tiếng Việt sang `SchedulingRequest`, hỗ trợ retry ngắn & tự động fallback model (`app/agent/llm_factory.py`, `app/agent/prompts.py`, `app/agent/schemas.py`). |
| **Điều phối & HITL** | `LangGraph`, `SqliteSaver` | Đồ thị trạng thái 10 nút (`app/agent/graph.py`, `app/agent/nodes.py`), lưu checkpoint theo `thread_id` (`data/langgraph_checkpoints.db`), chặn ghi bằng `interrupt_before=["commit_db_node"]`. |
| **Giải tối ưu (Symbolic)** | `Google OR-Tools CP-SAT` | Mô hình hóa biến khoảng (`IntervalVar`), ràng buộc `AddNoOverlap`, điều phối ưu tiên và tìm phương án thay thế (`app/solver/cpsat_scheduler.py`, `app/solver/time_utils.py`). |
| **Lưu trữ (Persistence)** | `SQLite 3` | Quản lý 4 bảng dữ liệu nghiệp vụ (`data/scheduler.db`), phân giải tên tiếng Việt, giao dịch nguyên tử và kiểm tra xung đột (`app/database/`). |

### 1.3. Sơ đồ luồng xử lý (LangGraph Workflow)

```mermaid
flowchart TD
    U(["Người dùng gửi câu tiếng Việt (Streamlit UI / CLI)"]) --> PRE{"Kiểm tra trạng thái trong run_agent_turn()"}

    PRE -->|"Đang chờ HITL & gõ đồng ý/hủy"| HITL_RES["confirm_agent_action()"]
    PRE -->|"Có draft_request & gõ từ khóa dừng"| FAST_ABORT["Lối tắt fast_abort (Xóa nháp, không gọi LLM)"] --> Z(["Kết thúc lượt"])
    PRE -->|"Yêu cầu mới / bổ sung làm rõ"| N1["extract_node (Gemini Structured Output + fallback #ID)"]

    N1 --> N2["resolve_entities_node (Đối chiếu SQLite & kiểm tra thiếu trường)"]
    N2 --> R1{"_route_after_resolve()"}

    R1 -->|"Lỗi LLM (429 / timeout)"| Z
    R1 -->|"intent = abort"| N_AB["abort_node (Xóa bản nháp)"] --> Z
    R1 -->|"intent = chat"| N_CH["chat_fallback_node (Chào hỏi & hướng dẫn)"] --> Z
    R1 -->|"intent = query (hợp lệ)"| N_Q["query_db_node (Tra cứu lịch kèm #ID)"] --> Z
    R1 -->|"Thiếu trường / trùng tên / không thấy / mơ hồ"| N_CL["ask_clarification_node (Hỏi làm rõ nhiều lượt)"] --> Z

    R1 -->|"intent = create (đủ thông tin)"| N_SOL["solve_schedule_node (Google OR-Tools CP-SAT)"]
    R1 -->|"intent = reschedule"| N_RS["prepare_reschedule_node (Tìm lịch cũ + chặn locked + CP-SAT)"]
    R1 -->|"intent = cancel"| N_CA["prepare_cancel_node (Tìm lịch cũ + chặn locked)"]

    N_SOL --> R2{"Có pending_action?"}
    N_RS --> R2
    N_CA --> R2

    R2 -->|"Không (INFEASIBLE / bị chặn / nhiều kết quả)"| Z
    R2 -->|"Có phương án hợp lệ"| GATE[["ĐIỂM NGẮT HITL: interrupt_before = commit_db_node"]]

    GATE --> HITL_RES
    HITL_RES --> N_CM["commit_db_node (Ghi/Sửa/Hủy nguyên tử SQLite hoặc hủy bỏ)"] --> Z
```

---

## 2. Các tính năng chính & Cải tiến ở bản Demo v1.2

### 2.0. Nâng cấp mới nổi bật trong bản Demo v1.2
1. **Visual HITL trực tiếp trên bảng lịch & Mở rộng lịch 2 tuần (`ui/streamlit_app.py`):**
   - Mở rộng phạm vi tải lịch và bảng danh sách sang trọn vẹn **2 tuần làm việc (`15/03/2027 – 26/03/2027`)**, hỗ trợ nút chuyển tuần `prev/next/today` khớp hoàn toàn với bảng tham chiếu 14 ngày.
   - Khi hệ thống dừng tại điểm ngắt HITL (`pending_action != None`), tự động nhảy tới đúng tuần chứa sự kiện (`initialDate`) và chồng lớp các khối xem trước trực quan ngay trên lịch:
     - `✨ [DỰ KIẾN MỚI]` (xanh ngọc `#06B6D4`) cho lịch sắp tạo mới.
     - `↪️ [CŨ - SẮP DỜI]` (xám nét đứt `#CBD5E1`) và `🔄 [DỰ KIẾN DỜI TỚI]` (tím nổi `#9333EA`) cho lịch sắp được dời/điều phối.
     - `🗑️ [SẮP HỦY]` (đỏ sẫm gạch ngang `#991B1B`) cho lịch sắp hủy.
   - Bổ sung chú thích màu (legend) ngay trên lịch, đưa **Log kỹ thuật** vào tab riêng (`🛠️ Log kỹ thuật`) và gom 4 nút kịch bản chạy nhanh thành lưới 2×2 gọn gàng.
2. **Đa phương án gợi ý khung giờ cùng ngày & đổi lựa chọn linh hoạt (`cpsat_scheduler.py`, `schemas.py`, `nodes.py`):**
   - Nâng cấp `_find_same_day_alternatives()` tìm tối đa **3 khung giờ trống khác nhau** trong cùng ngày, ưu tiên phân bổ cả sáng và chiều khi có thể.
   - Lưu danh sách `suggested_alternatives` vào state/draft; hỗ trợ người dùng chọn theo thứ tự (*"chọn khung thứ 2"*), chỉ định giờ mới (*"xếp khung 15h"*) hoặc hỏi thêm (*"có khung giờ nào khác tốt hơn trong ngày không?"*) ngay cả khi đặt lịch bình thường chứ không chỉ khi `INFEASIBLE`.
3. **Phân giải chặt thời gian tương đối & giữ ngữ cảnh nhiều lượt (`prompts.py`, `nodes.py`):**
   - Quy tắc rõ ràng cho `"ngày mai"`, `"hôm sau / ngày hôm sau"` (bám ngày `D` của cuộc họp đang trao đổi → `D+1`), `"thứ X tuần sau"` (tra tuần 2 `22/03 – 26/03`), `"hôm qua / hôm trước"` (ngày quá khứ để tầng Symbolic chặn rõ ràng), và các cụm mơ hồ (`"hôm khác"`, `"ngày khác"`, `"bữa nào rảnh"`, `"tuần sau"` không nêu thứ → bắt buộc `target_date = null` để hỏi lại).
   - Gia cố hợp nhất `draft_request` trong `extract_node`: tự kế thừa các trường quan trọng (`participants`, `duration_minutes`, `require_projector`, `require_video_conf`, `meeting_id`, `priority`) khi đang ở luồng làm rõ/chọn phương án mà không phụ thuộc hoàn toàn vào cờ `is_new_request`.
4. **Chống lỗi `503/504`, tự động fallback model & kiểm soát phiên xử lý (`config.py`, `llm_factory.py`, `nodes.py`, `ui/streamlit_app.py`):**
   - Bổ sung `FALLBACK_CLOUD_MODEL` (mặc định `gemini-3.8-flash`) và timeout ngắn (`14s`), tự động retry delay ngắn (`1–2s`) khi gặp `429/503/504/UNAVAILABLE/DEADLINE_EXCEEDED` và chuyển sang model dự phòng khi model chính quá tải.
   - Chặn hoàn toàn rò rỉ chuỗi lỗi gRPC/JSON ra khung chat, luôn ghi nhận đủ `extract_time_ms`, tên model thực chạy và lỗi kỹ thuật vào `debug_info`.
   - Giao diện dùng `st.status(...)` hiển thị tiến độ từng bước kèm nút **⏹️ Dừng / Đặt lại phiên xử lý** (và hướng dẫn bấm nút Stop góc trên phải khi mạng chậm).
5. **Hoàn thiện lời chào (`REG01`) & quy tắc ưu tiên Ban Giám đốc (`nodes.py`):**
   - Lời chào liệt kê đủ 5 nhóm chức năng chính (Đặt lịch mới, Dời lịch theo `#ID`, Hủy lịch, Tra cứu lịch, Dừng ngang bằng `"thôi"`) kèm ví dụ tiếng Việt ngắn gọn.
   - Trong `solve_schedule_node`, khi `priority` để trống (`None`) nhưng thành phần có nhân sự `seniority_level == 3` (Ban Giám đốc), hệ thống tự động nâng `priority` mặc định lên `3` (Cao).

### 2.1. Xử lý trọn vẹn 6 nhóm ý định (`intent`)
- **`create` (Đặt lịch mới):** Hỗ trợ hội thoại bổ sung nhiều lượt (hợp nhất thông tin mới vào `draft_request`), tự chọn người chủ trì (`organizer_id`) là nhân sự có `seniority_level` cao nhất trong nhóm tham gia, tự tạo tiêu đề mặc định nếu người dùng không nêu rõ.
- **`reschedule` (Dời lịch trực tiếp — cải tiến v1.1):** Tìm cuộc họp đã có theo `#ID` hoặc từ khóa, thực hiện `UPDATE` trực tiếp bản ghi gốc (không tạo lịch trùng lặp), tự bảo toàn thời lượng cũ và yêu cầu thiết bị phòng cũ nếu người dùng không chỉ định mới; chặn dời nếu cuộc họp đang khóa (`is_locked = 1`).
- **`cancel` (Hủy lịch):** Tìm theo `#ID` hoặc từ khóa mờ (tự bỏ từ nhiễu), cập nhật `status = 'cancelled'` sau xác nhận HITL; chặn hủy lịch cố định (`is_locked = 1`).
- **`query` (Tra cứu lịch):** Xem lịch theo ngày cụ thể hoặc toàn tuần demo (`15/03 – 19/03/2027`), hỗ trợ lọc theo nhân sự/phòng ban và hiển thị kèm mã định danh **`#ID`** cùng biểu tượng `🔒 [Cố định]`.
- **`abort` (Dừng ngang luồng làm rõ — cải tiến v1.1):** Hỗ trợ hủy ngang bản nháp đang hỏi dở qua cả nút `abort_node` lẫn **lối tắt `fast_abort`** (không cần gọi LLM khi gõ các từ như `thôi`, `dừng lại`, `bỏ qua`, `không đặt nữa`, `stop`, `abort`).
- **`chat` (Hội thoại chung):** Trả lời chào hỏi và hướng dẫn nhanh cú pháp sử dụng trợ lý.

### 2.2. Chuẩn hóa & phân giải thực thể tiếng Việt (`repository.py`)
Hàm `resolve_mention()` đối chiếu tên nhân sự/chức danh/phòng ban theo 6 tầng ưu tiên rõ ràng:
1. **Chặn cụm từ mơ hồ (`VAGUE_PHRASES`):** Phát hiện `"ngẫu nhiên"`, `"bất kỳ"`, `"ai cũng được"`, `"tùy ý"`, `"random"`, `"ai đó"`, `"người nào đó"` → trả về trạng thái `vague` và yêu cầu nêu đối tượng cụ thể, không chọn bừa và không hiểu nhầm `"nhân sự bất kỳ"` thành *Phòng Nhân sự*.
2. **Toàn công ty (`ALL_COMPANY_PHRASES`):** Nhận diện `"cả công ty"`, `"toàn công ty"`, `"mọi người"`, `"tất cả nhân viên"`.
3. **Khớp chính xác chức danh:** VD `"Giám đốc"`, `"Phó Giám đốc"`, `"Trưởng phòng Kỹ thuật"`.
4. **Khớp họ tên đầy đủ & tên gọi ngắn:** VD `"Nguyễn Quang Minh"`, `"Minh"`, `"Đức Anh"`. Nếu trùng tên gọi ngắn (VD `"Nam"` có 2 nhân sự) → trả về `ambiguous` để hỏi làm rõ.
5. **Mở rộng phòng ban thuần (`DEPARTMENT_ALIASES`):** Tự nhận diện từ đồng nghĩa phổ biến (`team Dev` / `IT` / `công nghệ` → *Kỹ thuật*; `sales` / `sale` → *Kinh doanh*; `HR` / `hành chính` → *Nhân sự*; `BGĐ` / `lãnh đạo` → *Ban Giám đốc*).
6. **Khớp một phần theo token (`TOKEN_DEPT_MAP`):** Tự loại bỏ dấu câu, dấu ngoặc và danh xưng/từ đệm (`anh`, `chị`, `sếp`, `bên`, `phòng`, `team`, ...) → phân giải chính xác các cụm kết hợp như `"Nam team Dev"`, `"Nam phòng Kinh doanh"`, `"Trần Hoài Nam (Kinh doanh)"`.

Ngoài ra, hàm `find_meetings()` hỗ trợ tra cuộc họp theo mã `#ID` (có regex dự phòng `#(\d+)` ở `extract_node`) hoặc từ khóa mờ tự loại bỏ từ nhiễu (`cuộc họp`, `buổi họp`, `lịch họp`, `họp`, ...).

### 2.3. Quy tắc ràng buộc & tối ưu hóa Google OR-Tools CP-SAT (`cpsat_scheduler.py`)
- **Rời rạc hóa thời gian:** Mỗi khe (slot) bằng **15 phút** tính từ `08:30`:
  - Buổi sáng: `08:30 – 12:00` (khe `0..14`).
  - Nghỉ trưa: `12:00 – 13:30` (không cho phép xếp hoặc vắt ngang giờ nghỉ trưa).
  - Buổi chiều: `13:30 – 17:30` (khe `20..36`).
  - Làm tròn biên an toàn: `window_start` làm tròn **lên** (`round_up=True`), `window_end` làm tròn **xuống** (`round_up=False`); kiểm tra thời lượng `> 0`.
- **Kiểm soát ngày/giờ hợp lệ:** Từ chối ngày trong quá khứ (trước mốc `15/03/2027`), ngày nghỉ cuối tuần (Thứ Bảy / Chủ Nhật) và các khung giờ đã trôi qua trong đúng ngày hiện tại (`min_start_slot_for_date`).
- **Ràng buộc cứng (0% xung đột):**
  - `AddNoOverlap` trên từng nhân sự và từng phòng họp.
  - Phòng được chọn phải thỏa sức chứa (`capacity >= số người tham gia`) và đầy đủ thiết bị yêu cầu (`has_projector`, `has_video_conf`).
- **Điều kiện điều phối dời lịch cũ:** Một cuộc họp hiện có chỉ được phép dời khi thỏa đồng thời:
  1. `allow_reschedule = True`
  2. Chưa bắt đầu trong quá khứ (`not already_started`)
  3. Không bị khóa bảo vệ (`is_locked == 0`)
  4. Độ ưu tiên **thấp hơn hẳn** cuộc họp mới (`old.priority < new.priority`, tránh lịch bình thường đẩy lịch bình thường).
- **Bảo toàn thiết bị khi dời lịch (`preserve_existing_equipment = True`):** Cuộc họp cũ nếu đang dùng phòng có máy chiếu hoặc họp trực tuyến thì khi bị điều phối vẫn được chuyển sang phòng có thiết bị tương ứng.
- **Hàm mục tiêu tối thiểu hóa tổng chi phí:**
  $$\min \sum_{m} \Big( 1000 \cdot w_m \cdot \text{moved}_m + 10 \cdot w_m \cdot |s_m - s_m^{\text{old}}| \Big) + 2 \cdot s_{\text{new}} + \sum_{r} (\text{cap}_r - n_{\text{new}}) \cdot b_r$$
  trong đó $w_m = \max(1,\; \text{priority}_m \times \text{max\_seniority}_m)$ nhằm ưu tiên giữ nguyên các cuộc họp quan trọng hoặc có lãnh đạo cấp cao, đồng thời chọn khung giờ sớm nhất và phòng vừa khít số người nhất.
- **Tự động gợi ý tối đa 3 khung giờ thay thế:** Khi khung giờ hẹp bị `INFEASIBLE` (đụng lịch cố định, giờ trưa hoặc lịch cùng ưu tiên) hoặc khi người dùng hỏi thêm khung giờ khác trong ngày, hệ thống tự chạy `_find_same_day_alternatives()` với `allow_reschedule = False` và ràng buộc loại trừ giờ bắt đầu để đề xuất tối đa **3 khung giờ trống khác nhau** (ưu tiên đa dạng sáng/chiều).

### 2.4. Cơ chế xác nhận an toàn HITL, Giao dịch nguyên tử & Hiển thị `#ID`
- **Human-in-the-Loop (HITL):** Mọi thao tác thay đổi dữ liệu (`create`, `reschedule`, `cancel`) đều tạm dừng trước `commit_db_node`. Người dùng có thể xác nhận bằng nút bấm UI (`✅ Đồng ý cập nhật` / `❌ Hủy bỏ`) hoặc gõ chữ trực tiếp (`đồng ý`, `ok`, `chốt`, `hủy`, `không`, ...). Nếu người dùng chuyển sang yêu cầu khác khi đang có thao tác treo, hệ thống tự động hủy thao tác treo cũ trước khi chạy câu mới.
- **Giao dịch nguyên tử (`apply_schedule_changes`):** Cập nhật giờ/phòng cho các lịch bị điều phối và chèn lịch mới trong cùng một transaction SQLite (tự rollback khi có lỗi) và luôn đóng kết nối an toàn trên Windows.
- **Đồng bộ mã định danh `#ID` trên toàn hệ thống:** Hiển thị nhất quán `#ID` trên lịch tuần trực quan (`#11 Review code...`), hộp thông tin chi tiết khi nhấp sự kiện (`eventClick`), tab bảng danh sách chi tiết, kết quả tra cứu chat và thẻ xác nhận HITL — giúp người dùng gọi nhanh thao tác dời/hủy chính xác theo mã (VD: `"Dời lịch #11 sang 15h chiều thứ Tư"`).
- **Giao diện Web Demo giàu công cụ hỗ trợ:** Lọc lịch theo nhân sự / phòng họp, 4 nút kịch bản chạy nhanh, mã màu trực quan theo mức ưu tiên & lịch khóa, nút **Khôi phục mẫu** (reset 21 lịch nền), nút **Chat mới**, và mục **Log kỹ thuật** hiển thị thời gian gọi LLM (ms), thời gian giải OR-Tools (ms), trạng thái Solver và JSON trích xuất.
- **Xử lý lỗi LLM thân thiện & tự động fallback:** Tự nhận diện lỗi `429`, `503/UNAVAILABLE`, `504/DEADLINE_EXCEEDED`, retry ngắn và tự chuyển sang `FALLBACK_CLOUD_MODEL` (`gemini-3.8-flash`), không rò rỉ lỗi gRPC/JSON ra khung chat và ghi đầy đủ log vào tab `🛠️ Log kỹ thuật`.

---

## 3. Cấu trúc thư mục mã nguồn

```text
ai-meeting-scheduler/
├── app/
│   ├── __init__.py
│   ├── config.py                   # Đường dẫn DB, nạp .env, mốc tuần demo & quy định khe giờ hành chính
│   ├── agent/
│   │   ├── __init__.py
│   │   ├── graph.py                # Xây dựng StateGraph (10 nút), SqliteSaver, điểm ngắt HITL & CLI chạy thử
│   │   ├── llm_factory.py          # Khởi tạo ChatGoogleGenerativeAI từ GEMINI_API_KEY & DEFAULT_CLOUD_MODEL
│   │   ├── nodes.py                # Logic 10 nút xử lý (trích xuất, phân giải, hỏi làm rõ, giải lịch, dời/hủy, commit)
│   │   ├── prompts.py              # Tạo prompt trích xuất tiếng Việt kèm bảng tham chiếu lịch 14 ngày
│   │   └── schemas.py              # Lược đồ Pydantic (SchedulingRequest) & trạng thái đồ thị (MeetingAgentState)
│   ├── database/
│   │   ├── __init__.py
│   │   ├── repository.py           # Truy vấn SQLite, phân giải thực thể tiếng Việt, giao dịch nguyên tử & check_conflicts
│   │   ├── schema.sql              # Lược đồ 4 bảng SQLite với khóa ngoại và xóa tầng (ON DELETE CASCADE)
│   │   └── seed_data.py            # Khởi tạo CSDL mẫu (15 nhân sự, 4 phòng họp, 21 cuộc họp nền)
│   └── solver/
│       ├── __init__.py
│       ├── cpsat_scheduler.py      # Bộ giải tối ưu Google OR-Tools CP-SAT & hàm tìm gợi ý thay thế cùng ngày
│       └── time_utils.py           # Quy đổi HH:MM / ISO-8601 ↔ khe 15 phút, kiểm tra cuối tuần / quá khứ / nghỉ trưa
├── data/                           # Thư mục dữ liệu SQLite tự sinh khi chạy (không commit lên Git)
│   ├── scheduler.db                # CSDL lịch họp doanh nghiệp
│   └── langgraph_checkpoints.db    # CSDL lưu trạng thái hội thoại & điểm ngắt HITL của LangGraph
├── tests/
│   ├── __init__.py
│   └── test_solver.py              # 12 unit test (pytest) kiểm chứng solver, đa gợi ý, ưu tiên BGĐ, phân giải tên & lỗi thân thiện
├── ui/
│   └── streamlit_app.py            # Ứng dụng Web Demo (Streamlit + streamlit-calendar)
├── .env                            # Biến môi trường cục bộ chứa API Key (tự tạo, không commit)
├── .gitignore                      # Loại trừ .venv/, .env, __pycache__/, data/*.db
├── requirements.txt                # Danh sách 9 gói thư viện Python
└── README.md                       # Tài liệu dự án
```

> **Lưu ý về cấu hình LLM trong bản Demo v1.2:** `app/config.py` định nghĩa `DEFAULT_CLOUD_MODEL` (mặc định `gemini-3.5-flash-lite`), `FALLBACK_CLOUD_MODEL` (mặc định `gemini-3.8-flash`), `LLM_TIMEOUT_SECONDS` (mặc định `14` giây) và `DEFAULT_LOCAL_MODEL` (dự phòng mở rộng). `app/agent/llm_factory.py` hỗ trợ tự động retry ngắn và fallback sang `FALLBACK_CLOUD_MODEL` khi model chính quá tải.

---

## 4. Mô tả dữ liệu mẫu (`data/scheduler.db`)

Hệ thống sử dụng mốc thời gian giả lập cố định là **Thứ Hai, 15/03/2027 lúc 09:00** (`DEMO_ANCHOR_DATETIME = "2027-03-15T09:00:00"`), với tuần dữ liệu nền từ **15/03/2027 (Thứ Hai)** đến **19/03/2027 (Thứ Sáu)**.

### 4.1. Lược đồ 4 bảng dữ liệu (`schema.sql`)
1. **`employees`** — Danh bạ nhân sự (`id`, `full_name`, `short_name`, `email`, `department`, `role_title`, `seniority_level`: `1` Nhân viên, `2` Quản lý, `3` Ban Giám đốc).
2. **`rooms`** — Danh mục phòng họp (`id`, `name`, `capacity`, `has_projector`, `has_video_conf`).
3. **`meetings`** — Lịch họp (`id`, `title`, `organizer_id`, `room_id`, `start_time`, `end_time`, `priority`: `1` Thấp → `4` Khẩn cấp, `is_locked`: `0`/`1`, `status`: `scheduled`/`cancelled`).
4. **`meeting_participants`** — Bảng trung gian liên kết cuộc họp và nhân sự tham gia (`meeting_id`, `employee_id`, `is_required`).

### 4.2. Danh mục nhân sự (15 người — 4 phòng ban)

| Phòng ban | Số lượng | Nhân sự (ID – Họ tên – Chức danh – Cấp bậc) |
|---|---:|---|
| **Ban Giám đốc** | 2 | `#1` Nguyễn Quang Minh (Giám đốc, cấp 3), `#2` Lê Thu Hương (Phó Giám đốc, cấp 3) |
| **Kỹ thuật** | 5 | `#3` Phạm Đức Anh (Trưởng phòng Kỹ thuật, cấp 2), `#4` **Nguyễn Văn Nam** (Kỹ sư Backend, cấp 1), `#5` Trần Minh Tuấn (Kỹ sư AI, cấp 1), `#6` Vũ Thị Linh (Kỹ sư Frontend, cấp 1), `#7` Đỗ Hoàng Long (QA Engineer, cấp 1) |
| **Kinh doanh** | 5 | `#8` Hoàng Thị Lan (Trưởng phòng Kinh doanh, cấp 2), `#9` **Trần Hoài Nam** (Chuyên viên Kinh doanh, cấp 1), `#10` Bùi Quốc Bảo (Chuyên viên Kinh doanh, cấp 1), `#11` Ngô Hải Yến (Chăm sóc Khách hàng, cấp 1), `#15` Đinh Trung Kiên (Chuyên viên Marketing, cấp 1) |
| **Nhân sự** | 3 | `#12` Đặng Thùy Trang (Trưởng phòng Nhân sự, cấp 2), `#13` Lý Khánh Huyền (Chuyên viên Tuyển dụng, cấp 1), `#14` Phan Gia Huy (Hành chính, cấp 1) |

### 4.3. Danh mục phòng họp (4 phòng)

| ID | Tên phòng | Sức chứa | Máy chiếu | Họp trực tuyến |
|---:|---|---:|:---:|:---:|
| 1 | Phòng Hoa Sen | 4 chỗ | Không | Không |
| 2 | Phòng Sao Mai | 8 chỗ | Có | Không |
| 3 | Phòng Bạch Dương | 12 chỗ | Có | Có |
| 4 | Hội trường Lớn | 20 chỗ | Có | Có |

### 4.4. Dữ liệu 21 cuộc họp nền & mục đích cài sẵn kịch bản (`seed_data.py`)
Toàn bộ 21 cuộc họp nền được thiết kế sạch **0 xung đột ban đầu**, gồm **6 lịch cố định (`is_locked = 1`: `#1, #4, #8, #10, #12, #15`)** và **15 lịch linh hoạt (`is_locked = 0`)**, phân bổ như sau:

| Ngày | Số lịch | Mục đích thiết kế kịch bản kiểm thử |
|---|---:|---|
| **Thứ Hai (15/03/2027)** | 5 (`#1–#5`) | Lịch nền đầu tuần; `#1` (Giao ban đầu tuần) và `#4` (Phỏng vấn Backend) được khóa cố định (`is_locked = 1`). |
| **Thứ Ba (16/03/2027)** | 5 (`#6–#10`) | **Cài bẫy cho Kịch bản 3 (Họp khẩn & điều phối xung đột):** Buổi chiều Giám đốc (`#1`) bận cố định `13:30–15:00` (`#8`) và `16:15–17:30` (`#10`); khe duy nhất Giám đốc trống (`15:00–16:15`) lại bị team Kỹ thuật vướng lịch `#9` ưu tiên thấp (`priority = 1`, `is_locked = 0`) → buộc CP-SAT dời đúng `#9` để chèn cuộc họp khẩn. |
| **Thứ Tư (17/03/2027)** | 4 (`#11–#14`) | **Cài bẫy cho Kịch bản 4 (Chặn ghi đè lịch cố định):** Sáng Thứ Tư Giám đốc có lịch cố định `🔒 #12` (`09:30–11:00`, `priority = 4`, `is_locked = 1`) → chặn đặt đè và gợi ý buổi chiều. Đồng thời `#11` (*Review code module thanh toán*, dùng Phòng Sao Mai có máy chiếu, `priority = 2`, `is_locked = 0`) dùng để kiểm thử dời lịch trực tiếp & bảo toàn thiết bị phòng. |
| **Thứ Năm (18/03/2027)** | 4 (`#15–#18`) | **Thiết kế cho Kịch bản 1 (Đặt lịch đa ràng buộc):** Chiều Thứ Năm từ `14:30` trở đi còn khe trống sạch cho toàn bộ team Kỹ thuật và Phòng Sao Mai (8 chỗ, có máy chiếu) → xếp mới tối ưu với 0 lịch bị dời. |
| **Thứ Sáu (19/03/2027)** | 3 (`#19–#21`) | Lịch cuối tuần làm việc; hai cuộc họp `#20` (*Tổng kết công tác hành chính nhân sự*) và `#21` (*Tổng kết doanh số tuần*) cùng chứa từ khóa *"Tổng kết"* để kiểm thử tra cứu/hủy mờ trả về nhiều lựa chọn `#ID`. |

> Ngoài ra, danh bạ cài sẵn **2 nhân sự trùng tên gọi ngắn `"Nam"`** (`#4 Nguyễn Văn Nam` – Kỹ thuật và `#9 Trần Hoài Nam` – Kinh doanh) nhằm phục vụ **Kịch bản 2 (Hỏi làm rõ trùng tên & bổ sung thông tin nhiều lượt)**.

---

## 5. Hướng dẫn cài đặt & khởi chạy từ đầu (Windows / VS Code)

### Yêu cầu trước khi cài đặt
- **Hệ điều hành:** Windows 10/11 (PowerShell hoặc Terminal tích hợp trong VS Code).
- **Python:** Phiên bản `3.10` trở lên (đã kiểm chứng trên Python `3.12`).
- **API Key:** Khóa miễn phí Google Gemini API lấy tại [Google AI Studio](https://aistudio.google.com/).

### Bước 1: Mở thư mục dự án trong VS Code / PowerShell
Mở Terminal tại thư mục gốc chứa mã nguồn `ai-meeting-scheduler`:
```powershell
cd ai-meeting-scheduler
```

### Bước 2: Tạo và kích hoạt môi trường ảo `.venv` ngay trong thư mục dự án
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```
> **Lưu ý:** Nếu PowerShell báo lỗi chặn thực thi script (`ExecutionPolicy`), chạy lệnh sau một lần rồi kích hoạt lại:
> ```powershell
> Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
> .\.venv\Scripts\Activate.ps1
> ```
> Trong VS Code, bạn có thể nhấn `Ctrl + Shift + P` → chọn **Python: Select Interpreter** → trỏ tới `.\.venv\Scripts\python.exe`.

### Bước 3: Cài đặt thư viện từ `requirements.txt`
File `requirements.txt` đã khai báo đầy đủ 9 thư viện cốt lõi (`langgraph`, `langgraph-checkpoint-sqlite`, `langchain-google-genai`, `ortools`, `pydantic`, `streamlit`, `streamlit-calendar`, `python-dotenv`, `pytest`):
```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Bước 4: Tạo file cấu hình `.env`
Tạo file `.env` ngay tại thư mục gốc `ai-meeting-scheduler/.env` với nội dung mẫu sau (thay bằng khóa API thật của bạn):
```env
GEMINI_API_KEY=your_gemini_api_key_here
DEFAULT_CLOUD_MODEL=gemini-3.5-flash-lite
FALLBACK_CLOUD_MODEL=gemini-3.8-flash
```
> **Bảo mật & Lưu ý mô hình:**
> - **TUYỆT ĐỐI KHÔNG** chia sẻ hoặc đẩy file `.env` chứa khóa thật lên Git/kho lưu trữ công khai (`.env` đã được khai báo trong `.gitignore`).
> - Nếu tài khoản Google AI Studio của bạn sử dụng tên model Gemini khác, chỉ cần cập nhật `DEFAULT_CLOUD_MODEL` hoặc `FALLBACK_CLOUD_MODEL` trong file `.env`.

### Bước 5: Kiểm tra nhanh từng tầng hệ thống (từ dưới lên)

1. **Khởi tạo & nạp dữ liệu mẫu SQLite (`data/scheduler.db`):**
   ```powershell
   python -m app.database.seed_data
   ```
   *Kỳ vọng:* In ra thông báo tạo thành công `15` nhân sự, `4` phòng họp, `21` cuộc họp nền.

2. **Kiểm tra tầng Repository (phân giải tên & xác nhận 0 xung đột):**
   ```powershell
   python -m app.database.repository
   ```
   *Kỳ vọng:* Tra đúng danh sách `team Dev`, `Trưởng phòng Kỹ thuật`, `Trần Hoài Nam (Kinh doanh)` và danh sách xung đột toàn tuần mẫu là `[]`.

3. **Chạy bộ 12 bài kiểm thử tự động (Unit Tests cho Solver, Đa gợi ý, Ưu tiên BGĐ & Entity Resolution):**
   ```powershell
   pytest -v
   ```
   *Kỳ vọng:* `12 passed` (kiểm chứng đầy đủ 9 bài test nền của v1.1 cùng 3 bài test mới của v1.2 về đa phương án cùng ngày, tự nâng ưu tiên Ban Giám đốc, thông báo lỗi 503/504 thân thiện và lời chào 5 chức năng).

4. **Kiểm tra AI Agent qua dòng lệnh (CLI):**
   ```powershell
   python -m app.agent.graph
   ```
   *Kỳ vọng:* Có thể nhập trực tiếp các câu yêu cầu tiếng Việt, nhận đề xuất tối ưu và gõ `đồng ý` / `hủy` tại điểm ngắt HITL (gõ `exit` để thoát).

### Bước 6: Khởi chạy giao diện Web Demo (Streamlit)
```powershell
streamlit run ui/streamlit_app.py
```
Sau khi chạy, mở trình duyệt tại địa chỉ mặc định `http://localhost:8501`. Trước mỗi lượt demo mới, bạn có thể bấm nút **Khôi phục mẫu** ở thanh công cụ bên trái để đưa CSDL về đúng 21 cuộc họp ban đầu.

---