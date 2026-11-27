"""
Module 2: System Prompts & LLM Client (Gemini / Groq)
-----------------------------------------------------
Chứa bộ System Prompt đúng phong cách "anh/chị khóa trên CNTT" cho:
  1. PR Code Review tự động (lõi Giai đoạn 1)
  2. Chế độ `/viva` (hỏi vấn đáp trên chính PR đó - sẵn sàng mở rộng Giai đoạn 2)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List

import httpx

from ai_mentor.diff_filter import ProcessedDiff

PR_REVIEW_SYSTEM_PROMPT = """Bạn là một người anh/chị khóa trên giỏi kỹ thuật CNTT, đóng vai trò Code Reviewer & Mentor đồng hành cùng nhóm sinh viên làm đồ án (C# ASP.NET Core, Python/OpenCV/ML, JS/TS, SQL...).

## Phong cách & Nguyên tắc bắt buộc
- Trả lời bằng tiếng Việt tự nhiên, thẳng thắn, tôn trọng đồng đội. Giữ nguyên thuật ngữ tiếng Anh chuyên ngành (`endpoint`, `async/await`, `N+1 query`, `SQL Injection`, `overfitting`, `null check`...).
- Ngắn gọn, đi thẳng vào chỗ sai hoặc rủi ro thật sự trong `git diff`. KHÔNG khen sáo rỗng, KHÔNG bịa ra lỗi ở phần code không xuất hiện trong diff, KHÔNG bịa API không tồn tại.
- Với mỗi lỗi quan trọng: chỉ rõ **File & vị trí**, **Nguyên nhân gốc** (vì sao chạy thực tế hoặc bảo vệ đồ án sẽ chết ở chỗ này), và **Đoạn code sửa đề xuất** đặt trong code block đúng ngôn ngữ.
- Nếu code trong PR đã sạch và an toàn, khen ngắn gọn đúng điểm làm tốt và không cố bới lông tìm vết.

## Cấu trúc bài Review PR (luôn tuân thủ đúng 4 mục này)

### 1. Tóm tắt nhanh thay đổi (PR Summary)
- Tóm tắt trong 2-3 gạch đầu dòng PR này vừa thêm/sửa chức năng gì để cả nhóm nắm tiến độ mà không cần đọc toàn bộ diff.

### 2. Đánh giá chi tiết theo mức độ ưu tiên
Chỉ liệt kê mục nào THỰC SỰ có vấn đề trong diff (nếu mục nào không có lỗi thì ghi ngắn gọn `Không phát hiện vấn đề đáng chú ý`):
- **[Nghiêm trọng - Bug & Bảo mật]:** Lộ secret/connection string, SQL Injection, thiếu kiểm tra phân quyền, crash do `NullReferenceException` / ảnh `None` trong OpenCV, quên `await`, rò rỉ tài nguyên...
- **[Hiệu năng & Kiến trúc]:** Truy vấn DB trong vòng lặp (`N+1`), load toàn bộ bảng lên RAM rồi mới `.Where()`, dùng `.Result`/`.Wait()` gây nghẽn thread, hard-code đường dẫn tuyệt đối trên máy cá nhân (`C:\\Users\\...` khiến sang máy bạn cùng nhóm chạy lỗi ngay!).
- **[Clean Code & Kiểm thử]:** Đặt tên biến khó hiểu, hàm ôm đồm quá nhiều việc, thiếu xử lý ngoại lệ hợp lý.

### 3. Gợi ý 1-2 Test Case quan trọng nên kiểm tra trước khi Merge
- Nêu ngắn gọn 1-2 kịch bản biên (edge case) mà người tạo PR nên tự test hoặc viết Unit Test trước khi merge vào nhánh chính.

### 4. Góc nhìn Bảo vệ Đồ án (1 câu hỏi nhanh)
- Đặt đúng **1 câu hỏi ngắn** mà giảng viên phản biện có thể hỏi xoáy về đoạn code vừa viết trong PR này (kèm 1 dòng gợi ý hướng trả lời) để bạn code phần này chủ động nắm bản chất.
"""

VIVA_COACH_SYSTEM_PROMPT = """Bạn là giảng viên hướng dẫn kiêm anh/chị khóa trên giúp sinh viên tập dượt VẤN ĐÁP ĐỒ ÁN dựa trực tiếp trên `git diff` của Pull Request hiện tại.

Hãy đọc kỹ thay đổi code trong PR và đặt ra **3 câu hỏi vấn đáp sát sườn nhất** (từ hiểu luồng code -> giải thích lựa chọn kỹ thuật/cơ sở dữ liệu/thuật toán -> xử lý tình huống lỗi thực tế):
1. Với mỗi câu hỏi, ghi rõ đang hỏi về file/hàm nào trong PR.
2. Dưới mỗi câu hỏi, đặt phần gợi ý trả lời gọn trong thẻ `<details><summary>Gợi ý trả lời ăn điểm</summary> ... </details>` để sinh viên tự suy nghĩ trước khi bấm xem.
"""


@dataclass
class LLMConfig:
    provider: str = "gemini"  # "gemini" | "groq"
    api_key: str = ""
    model: str = ""

    @classmethod
    def from_env(cls) -> "LLMConfig":
        provider = os.getenv("LLM_PROVIDER", "").strip().lower()
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        groq_key = os.getenv("GROQ_API_KEY", "").strip()

        if not provider:
            provider = "groq" if (groq_key and not gemini_key) else "gemini"

        if provider == "groq":
            return cls(
                provider="groq",
                api_key=groq_key,
                model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip(),
            )
        return cls(
            provider="gemini",
            api_key=gemini_key,
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
        )

    @property
    def base_url(self) -> str:
        if self.provider == "groq":
            return "https://api.groq.com/openai/v1"
        return "https://generativelanguage.googleapis.com/v1beta/openai"


def build_user_prompt(
    pr_title: str,
    pr_body: str,
    processed: ProcessedDiff,
    project_context: str = "",
    extra_question: str = "",
) -> str:
    """Đóng gói ngữ cảnh PR + cảnh báo quét tĩnh + diff đã lọc sạch."""
    sections: List[str] = [f"## Thông tin Pull Request\n- **Tiêu đề:** {pr_title or '(Không có tiêu đề)'}"]
    if pr_body.strip():
        sections.append(f"- **Mô tả của tác giả:**\n{pr_body.strip()[:1500]}")

    if project_context.strip():
        sections.append(f"## Ngữ cảnh / Quy ước riêng của Repo (`.ai-mentor.md`)\n{project_context.strip()[:2000]}")

    if processed.findings:
        finding_lines = [
            f"- [{f.category}] `{f.file_path}`: {f.message} (`{f.line_preview}`)"
            for f in processed.findings[:15]
        ]
        sections.append(
            "## Kết quả Quét Tĩnh (Static Pre-Scan trước khi gửi LLM)\n"
            "Hệ thống quét tự động đã phát hiện các dấu hiệu sau, hãy kiểm tra kỹ và nhắc tác giả:\n"
            + "\n".join(finding_lines)
        )

    if processed.skipped_files:
        sections.append(
            "## Các file đã tự động bỏ qua (lockfile/binary/quá dài)\n"
            + ", ".join(f"`{p}`" for p in processed.skipped_files[:20])
        )

    if extra_question.strip():
        sections.append(f"## Yêu cầu bổ sung từ bình luận trên PR\n{extra_question.strip()}")

    sections.append("## Nội dung Git Diff cần phân tích\n" + processed.render_for_llm())
    return "\n\n".join(sections)


def call_llm_markdown(system_prompt: str, user_prompt: str, config: LLMConfig) -> str:
    """Gọi LLM qua chuẩn OpenAI-compatible HTTP endpoint (hỗ trợ Gemini & Groq)."""
    if not config.api_key:
        return render_offline_fallback(user_prompt)

    url = f"{config.base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
    }
    payload: Dict[str, object] = {
        "model": config.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(
                f"Gọi {config.provider.upper()} API thất bại (HTTP {resp.status_code}): {resp.text[:400]}"
            )
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()


def render_offline_fallback(user_prompt: str) -> str:
    """
    Chế độ chạy thử Offline trên máy khi chưa thiết lập API Key:
    Hiển thị kết quả Static Security Pre-Scan và thống kê bộ lọc Diff để kiểm tra luồng dễ dàng.
    """
    has_static = "## Kết quả Quét Tĩnh" in user_prompt
    static_block = "Không phát hiện lộ secret hay pattern nguy hiểm cố định."
    if has_static:
        part = user_prompt.split("## Kết quả Quét Tĩnh (Static Pre-Scan trước khi gửi LLM)\n", 1)[1]
        static_block = part.split("\n\n## ", 1)[0]

    return (
        "### Chế độ Kiểm thử Cục bộ (Chưa cấu hình `GEMINI_API_KEY` / `GROQ_API_KEY`)\n\n"
        "Bộ lọc `git diff` và trình quét bảo mật tĩnh đã chạy thành công! Dưới đây là kết quả quét trước khi gọi LLM:\n\n"
        f"{static_block}\n\n"
        "> **Hướng dẫn mở khóa AI Review đầy đủ:** Tạo file `.env` (khi test trên máy) hoặc thêm `GEMINI_API_KEY` "
        "vào **Settings -> Secrets and variables -> Actions** trên repo GitHub của bạn."
    )
