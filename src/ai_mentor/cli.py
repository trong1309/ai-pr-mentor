"""
Module 4: CLI Entrypoint (`ai-review`) với Cơ chế Xin phép Tường minh (Human-in-the-Loop)
-----------------------------------------------------------------------------------------
- Đứng ở bất kỳ repo nào trên máy, gõ `ai-review`:
  1. Quét cục bộ 100% trên máy (không gửi mạng): Liệt kê các file sẽ gửi, các file đã loại bỏ,
     và số mật khẩu nhạy cảm đã tự che.
  2. Hỏi xin phép `[y/N]` rõ ràng trước khi gửi bất kỳ đoạn diff nào lên Gemini/Groq API!
- Trên GitHub Actions: Chỉ thực thi sau khi chủ sở hữu repo đã chủ động gõ `/review` hoặc `/viva`.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv

from ai_mentor.diff_filter import ProcessedDiff, prepare_diff
from ai_mentor.github_client import GitHubClient, parse_github_event
from ai_mentor.reviewer import (
    LLMConfig,
    PR_REVIEW_SYSTEM_PROMPT,
    VIVA_COACH_SYSTEM_PROMPT,
    build_user_prompt,
    call_llm_markdown,
    render_offline_fallback,
)


def read_repo_context_file(repo_root: Path) -> str:
    ctx_file = repo_root / ".ai-mentor.md"
    if ctx_file.exists():
        return ctx_file.read_text(encoding="utf-8")
    return ""


def format_preflight_summary(processed: ProcessedDiff, provider: str, model: str) -> str:
    """Bảng xem trước (100% offline) để người dùng kiểm tra trước khi cho phép gửi API."""
    lines = [
        "=== KIỂM TRA TRƯỚC KHI GỬI (100% CỤC BỘ TRÊN MÁY) ===",
        f"- Các file sẽ phân tích ({len(processed.included_files)}): "
        + ", ".join(f"{f.path} (+{f.added_lines}/-{f.removed_lines})" for f in processed.included_files),
    ]
    if processed.skipped_files:
        lines.append(f"- Đã tự động bỏ qua ({len(processed.skipped_files)}): " + ", ".join(processed.skipped_files[:10]))
    redacted = sum(1 for f in processed.findings if f.category == "SECRET_REDACTED")
    if redacted:
        lines.append(f"- Đã tự động che {redacted} chuỗi bí mật thành `<REDACTED_SECRET>`.")
    for f in processed.findings:
        lines.append(f"  * [{f.category}] {f.file_path}: {f.message}")
    lines.append(f"- Tổng dung lượng diff sau khi lọc: {processed.total_chars} ký tự -> Đích: {provider.upper()} ({model})")
    return "\n".join(lines)


def format_final_comment(
    body_md: str,
    mode: str,
    model_name: str,
    files_count: int,
    skipped_count: int,
    redacted_count: int,
    head_sha: str = "",
) -> str:
    header = (
        "## AI PR Mentor — Đánh giá Code"
        if mode == "review"
        else "## AI PR Mentor — Phòng Tập Vấn Đáp Đồ Án (`/viva`)"
    )
    sha_badge = f" | Commit `{head_sha}`" if head_sha else ""
    privacy_note = (
        f" | Đã tự che `{redacted_count}` chuỗi nhạy cảm" if redacted_count > 0 else ""
    )
    footer = (
        f"\n\n---\n"
        f"*Model: `{model_name}` | Đã phân tích `{files_count}` file (bỏ qua `{skipped_count}` file lock/binary){privacy_note}{sha_badge}. "
        f"Gõ `/viva` trong bình luận PR khi bạn muốn luyện câu hỏi bảo vệ đồ án.*"
    )
    return f"{header}\n\n{body_md}{footer}"


def run_review_pipeline(
    raw_diff: str,
    title: str,
    body: str = "",
    mode: str = "review",
    repo_root: Path | None = None,
    max_total_chars: int = 28000,
    extra_comment: str = "",
    head_sha: str = "",
    require_confirmation: bool = False,
    confirm_fn: Callable[[str], str] = input,
) -> str:
    root = repo_root or Path.cwd()
    processed = prepare_diff(raw_diff, repo_root=root, max_total_chars=max_total_chars)

    if not processed.included_files:
        return (
            "## AI PR Mentor\n\n"
            "Không có thay đổi mã nguồn nào cần review (chưa có thay đổi `git diff` hoặc chỉ chứa file lock/binary)."
        )

    project_ctx = read_repo_context_file(root)
    user_prompt = build_user_prompt(
        pr_title=title,
        pr_body=body,
        processed=processed,
        project_context=project_ctx,
        extra_question=extra_comment,
    )
    sys_prompt = VIVA_COACH_SYSTEM_PROMPT if mode == "viva" else PR_REVIEW_SYSTEM_PROMPT
    llm_cfg = LLMConfig.from_env()
    redacted_count = sum(1 for f in processed.findings if f.category == "SECRET_REDACTED")

    # Nếu có API key và đang chạy trên máy cá nhân, bắt buộc hiện bảng xem trước và hỏi xin phép!
    if llm_cfg.api_key and require_confirmation:
        preview = format_preflight_summary(processed, llm_cfg.provider, llm_cfg.model)
        print(preview)
        answer = confirm_fn("\nBạn có cho phép gửi bản diff đã lọc ở trên tới API để AI phân tích không? [y/N]: ")
        if answer.strip().lower() not in {"y", "yes"}:
            return (
                "Đã hủy gửi dữ liệu ra ngoài theo yêu cầu của bạn. "
                "Không có bất kỳ dòng code nào được gửi tới API bên thứ ba."
            )

    if llm_cfg.api_key:
        review_md = call_llm_markdown(sys_prompt, user_prompt, llm_cfg)
        active_model_label = llm_cfg.model
    else:
        review_md = render_offline_fallback(user_prompt)
        active_model_label = "offline-static-scanner"

    return format_final_comment(
        body_md=review_md,
        mode=mode,
        model_name=active_model_label,
        files_count=len(processed.included_files),
        skipped_count=len(processed.skipped_files),
        redacted_count=redacted_count,
        head_sha=head_sha,
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    # Nạp .env ở thư mục hiện tại hoặc thư mục cài đặt gốc của ai-pr-mentor
    load_dotenv()
    package_env = Path(__file__).resolve().parents[2] / ".env"
    if package_env.exists():
        load_dotenv(package_env, override=False)

    parser = argparse.ArgumentParser(
        prog="ai-review",
        description="AI PR Mentor (Human-in-the-loop): Chỉ chạy và gửi dữ liệu khi có sự cho phép rõ ràng của bạn.",
    )
    parser.add_argument("--github-action", action="store_true", help="Chạy trong môi trường GitHub Actions")
    parser.add_argument("--diff-file", type=str, help="Đường dẫn tới file .diff cục bộ để kiểm thử")
    parser.add_argument(
        "--git-dir",
        type=str,
        default=".",
        help="Thư mục git repo cần kiểm tra `git diff HEAD` (mặc định: thư mục đang đứng)",
    )
    parser.add_argument("--title", type=str, default="Local Working Tree Review", help="Tiêu đề thay đổi")
    parser.add_argument("--mode", choices=["review", "viva"], default="review", help="Chế độ review hoặc viva")
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Đồng ý trước việc gửi diff đã lọc lên API (nếu không truyền cờ này, CLI sẽ hỏi [y/N] mỗi lần)",
    )
    parser.add_argument("--max-chars", type=int, default=int(os.getenv("MAX_TOTAL_CHARS", "28000")))
    args = parser.parse_args()

    if args.github_action:
        token = os.getenv("GITHUB_TOKEN", "").strip()
        repo = os.getenv("GITHUB_REPOSITORY", "").strip()
        if not token or not repo:
            print("Thiếu GITHUB_TOKEN hoặc GITHUB_REPOSITORY trong môi trường GitHub Actions.", file=sys.stderr)
            return 1

        gh = GitHubClient(token=token, repo=repo)
        ctx = parse_github_event(gh)
        if ctx is None:
            print("Không có lệnh cho phép tường minh (/review hoặc /viva từ chủ sở hữu). Bỏ qua an toàn.")
            return 0

        raw_diff = gh.fetch_pr_diff(ctx.pr_number)
        workspace = Path(os.getenv("GITHUB_WORKSPACE", ".")).resolve()
        final_comment = run_review_pipeline(
            raw_diff=raw_diff,
            title=ctx.title,
            body=ctx.body,
            mode=ctx.trigger_mode,
            repo_root=workspace,
            max_total_chars=args.max_chars,
            extra_comment=ctx.extra_comment,
            head_sha=ctx.head_sha,
            require_confirmation=False,  # Chủ repo đã trực tiếp gõ lệnh /review hoặc /viva
        )
        url = gh.upsert_pr_comment(
            pr_number=ctx.pr_number,
            markdown_body=final_comment,
            update_existing=(ctx.trigger_mode == "review"),
        )
        print(f"Đã đăng kết quả theo lệnh của @{ctx.actor} lên PR #{ctx.pr_number}: {url}")
        return 0

    if args.diff_file:
        diff_path = Path(args.diff_file)
        raw_diff = diff_path.read_text(encoding="utf-8")
        result = run_review_pipeline(
            raw_diff=raw_diff,
            title=args.title,
            mode=args.mode,
            max_total_chars=args.max_chars,
            require_confirmation=(not args.yes),
        )
        print(result)
        return 0

    # Mặc định khi gõ `ai-review` không tham số: đọc `git diff HEAD` tại thư mục đang đứng
    repo_path = Path(args.git_dir).resolve()
    proc = subprocess.run(
        ["git", "-C", str(repo_path), "diff", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        print(
            f"Thư mục '{repo_path}' chưa phải là Git repository hoặc chưa có commit gốc. "
            "Bạn có thể dùng `ai-review --diff-file <file.diff>` để test file rời.",
            file=sys.stderr,
        )
        return 1

    result = run_review_pipeline(
        raw_diff=proc.stdout,
        title=args.title,
        mode=args.mode,
        repo_root=repo_path,
        max_total_chars=args.max_chars,
        require_confirmation=(not args.yes),
    )
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
