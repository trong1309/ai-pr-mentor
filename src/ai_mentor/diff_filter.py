"""
Module 1: Diff Parser, Token Budgeter & Pre-LLM Privacy/Security Guard
----------------------------------------------------------------------
Giải quyết 3 bài toán thực tế khi đưa PR lên API bên thứ ba:
1. Lọc bỏ file lock, binary, thư mục build (bin/obj/node_modules), file migration tự sinh
   hoặc các file người dùng liệt kê trong `.aiignore`.
2. Cắt giới hạn kích thước từng file và tổng dung lượng diff để không lố token/chi phí.
3. Quét tĩnh (Static Scan) phát hiện lộ API key / Connection String mật khẩu / SQL nối chuỗi
   và TỰ ĐỘNG CHE (REDACT) chuỗi bí mật trước khi gửi diff ra ngoài API bên thứ ba!
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Sequence, Tuple

# Các mẫu file không mang giá trị review logic hoặc quá nặng
DEFAULT_IGNORE_PATTERNS: Tuple[str, ...] = (
    "*.lock",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "packages.lock.json",
    "poetry.lock",
    "uv.lock",
    "*.min.js",
    "*.min.css",
    "*.map",
    "*.svg",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.ico",
    "*.pdf",
    "*.zip",
    "*.pt",
    "*.pth",
    "*.onnx",
    "*.h5",
    "*.weights",
    "*.dll",
    "*.exe",
    "*.pdb",
    "bin/*",
    "*/bin/*",
    "obj/*",
    "*/obj/*",
    "dist/*",
    "build/*",
    "node_modules/*",
    "__pycache__/*",
    "*.Designer.cs",
    "*ModelSnapshot.cs",
)

# Nhận diện và che (redact) secret nhạy cảm trước khi gửi lên LLM bên ngoài
SECRET_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "Hardcoded Connection String Password (C#/.NET/SQL)",
        re.compile(r"(?i)(password|pwd)\s*=\s*([^;\s\"']{3,})"),
    ),
    (
        "Google / Gemini API Key",
        re.compile(r"\b(AIza[0-9A-Za-z\-_]{30,})\b"),
    ),
    (
        "OpenAI / Groq / Generic sk- API Key",
        re.compile(r"\b((?:sk|gsk)_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9\-_]{20,})\b"),
    ),
    (
        "GitHub Personal Access Token",
        re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{25,})\b"),
    ),
    (
        "Hardcoded Secret / JWT Key Assignment",
        re.compile(
            r"(?i)(jwt[_-]?secret|api[_-]?key|client[_-]?secret|secret[_-]?key)\s*[:=]\s*[\"']([^\"'\s]{8,})[\"']"
        ),
    ),
)

# Nhận diện nhanh các lỗi kinh điển trong đồ án C#/.NET & Python/CV để nhắc LLM chú ý
STATIC_HINT_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "Nguy cơ SQL Injection do nối chuỗi trực tiếp trong câu truy vấn",
        re.compile(
            r"(?i)(\$\"[^\"]*\b(SELECT|INSERT|UPDATE|DELETE)\b[^\"]*\{|f[\"'][^\"']*\b(SELECT|INSERT|UPDATE|DELETE)\b[^\"']*\{|\b(SELECT|INSERT|UPDATE|DELETE)\b.*\"\s*\+\s*\w+)"
        ),
    ),
    (
        "Nguy cơ Deadlock/Thread starvation trong ASP.NET Core do gọi đồng bộ `.Result` hoặc `.Wait()`",
        re.compile(r"\.(Result|Wait\(\))\b"),
    ),
    (
        "Dùng `eval()` hoặc `exec()` trực tiếp gây rủi ro thực thi mã tùy ý",
        re.compile(r"\b(eval|exec)\s*\("),
    ),
    (
        "Đọc ảnh `cv2.imread(...)` trong OpenCV: cần kiểm tra kết quả khác `None` trước khi xử lý tiếp",
        re.compile(r"\bcv2\.imread\s*\("),
    ),
)


@dataclass
class FileDiff:
    path: str
    patch: str
    added_lines: int = 0
    removed_lines: int = 0
    truncated: bool = False


@dataclass
class StaticFinding:
    file_path: str
    line_preview: str
    category: str  # "SECRET_REDACTED" | "STATIC_WARNING"
    message: str


@dataclass
class ProcessedDiff:
    included_files: List[FileDiff] = field(default_factory=list)
    skipped_files: List[str] = field(default_factory=list)
    findings: List[StaticFinding] = field(default_factory=list)
    total_chars: int = 0
    budget_exceeded: bool = False

    def render_for_llm(self) -> str:
        """Xuất chuỗi diff đã lọc sạch và che secret để gửi lên LLM."""
        blocks: List[str] = []
        for f in self.included_files:
            trunc_note = " [ĐÃ CẮT BỚT DO FILE DÀI]" if f.truncated else ""
            blocks.append(
                f"### File: `{f.path}` (+{f.added_lines}/-{f.removed_lines}){trunc_note}\n"
                f"```diff\n{f.patch}\n```"
            )
        return "\n\n".join(blocks)


def load_aiignore(repo_root: Path | None = None) -> List[str]:
    """Đọc file `.aiignore` ở gốc repo (nếu nhóm muốn cấm gửi một số file nhạy cảm lên AI)."""
    patterns = list(DEFAULT_IGNORE_PATTERNS)
    if repo_root:
        ignore_file = repo_root / ".aiignore"
        if ignore_file.exists():
            for raw in ignore_file.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if line and not line.startswith("#"):
                    patterns.append(line)
    return patterns


def should_ignore_file(file_path: str, patterns: Sequence[str]) -> bool:
    norm = file_path.replace("\\", "/").lstrip("./")
    basename = norm.split("/")[-1]
    for pat in patterns:
        if fnmatch.fnmatch(norm, pat) or fnmatch.fnmatch(basename, pat):
            return True
    return False


def split_unified_diff(raw_diff: str) -> List[Tuple[str, str]]:
    """Tách chuỗi `git diff` tổng thành danh sách `(file_path, patch_text)`."""
    if not raw_diff.strip():
        return []

    chunks = re.split(r"(?=^diff --git )", raw_diff, flags=re.MULTILINE)
    results: List[Tuple[str, str]] = []

    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue
        header_match = re.match(r"^diff --git a/(.+?) b/(.+)$", chunk.splitlines()[0])
        if header_match:
            file_path = header_match.group(2).strip()
        else:
            plus_match = re.search(r"^\+\+\+ b/(.+)$", chunk, flags=re.MULTILINE)
            file_path = plus_match.group(1).strip() if plus_match else "unknown_file"

        # Bỏ qua file đã xóa hoàn toàn (dev/null)
        if "+++ /dev/null" in chunk:
            continue
        results.append((file_path, chunk))

    return results


def scan_and_redact_patch(file_path: str, patch: str) -> Tuple[str, List[StaticFinding]]:
    """
    Quét từng dòng code mới thêm (`+`) để:
    1. Che (redact) các khóa bí mật/mật khẩu trước khi gửi tới API bên thứ ba.
    2. Ghi nhận các cảnh báo bảo mật & lỗi phổ biến.
    """
    findings: List[StaticFinding] = []
    redacted_lines: List[str] = []

    for line in patch.splitlines():
        # Chỉ quét các dòng mới thêm vào (bắt đầu bằng '+' nhưng không phải '+++')
        if line.startswith("+") and not line.startswith("+++"):
            working_line = line
            for label, pattern in SECRET_PATTERNS:
                if pattern.search(working_line):
                    # Thay thế phần giá trị nhạy cảm bằng <REDACTED_SECRET>
                    if pattern.groups >= 2:
                        working_line = pattern.sub(r"\1=<REDACTED_SECRET>", working_line)
                    else:
                        working_line = pattern.sub("<REDACTED_SECRET>", working_line)
                    findings.append(
                        StaticFinding(
                            file_path=file_path,
                            line_preview=working_line[:120],
                            category="SECRET_REDACTED",
                            message=f"Phát hiện {label} (đã tự động che trước khi gửi lên AI).",
                        )
                    )

            for hint_msg, hint_pat in STATIC_HINT_PATTERNS:
                if hint_pat.search(working_line):
                    findings.append(
                        StaticFinding(
                            file_path=file_path,
                            line_preview=working_line[:120],
                            category="STATIC_WARNING",
                            message=hint_msg,
                        )
                    )

            redacted_lines.append(working_line)
        else:
            redacted_lines.append(line)

    return "\n".join(redacted_lines), findings


def prepare_diff(
    raw_diff: str,
    repo_root: Path | None = None,
    max_file_chars: int = 6000,
    max_total_chars: int = 28000,
) -> ProcessedDiff:
    """Xử lý toàn diện bản diff trước khi đưa cho LLM review."""
    ignore_patterns = load_aiignore(repo_root)
    parsed = split_unified_diff(raw_diff)
    output = ProcessedDiff()

    for file_path, patch in parsed:
        if should_ignore_file(file_path, ignore_patterns):
            output.skipped_files.append(file_path)
            continue

        # Bỏ qua binary diff
        if "Binary files " in patch or "GIT binary patch" in patch:
            output.skipped_files.append(f"{file_path} (binary)")
            continue

        safe_patch, file_findings = scan_and_redact_patch(file_path, patch)
        output.findings.extend(file_findings)

        added = sum(
            1 for ln in safe_patch.splitlines() if ln.startswith("+") and not ln.startswith("+++")
        )
        removed = sum(
            1 for ln in safe_patch.splitlines() if ln.startswith("-") and not ln.startswith("---")
        )

        truncated = False
        if len(safe_patch) > max_file_chars:
            safe_patch = safe_patch[:max_file_chars] + "\n... [Cắt bớt phần sau của file để tiết kiệm token]"
            truncated = True

        if output.total_chars + len(safe_patch) > max_total_chars:
            output.budget_exceeded = True
            output.skipped_files.append(f"{file_path} (vượt ngân sách token PR)")
            continue

        output.included_files.append(
            FileDiff(
                path=file_path,
                patch=safe_patch,
                added_lines=added,
                removed_lines=removed,
                truncated=truncated,
            )
        )
        output.total_chars += len(safe_patch)

    return output
