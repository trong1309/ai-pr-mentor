from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_mentor.cli import run_review_pipeline
from ai_mentor.diff_filter import prepare_diff
from ai_mentor.github_client import GitHubClient, parse_github_event

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "samples"


def test_filter_ignores_lockfiles_and_redacts_secrets() -> None:
    raw = (SAMPLE_DIR / "shopdecor_csharp.diff").read_text(encoding="utf-8")
    processed = prepare_diff(raw)

    included_paths = [f.path for f in processed.included_files]
    assert "packages.lock.json" not in included_paths
    assert "packages.lock.json" in processed.skipped_files
    assert "ShopdecorBee.API/Controllers/ProductsController.cs" in included_paths

    llm_text = processed.render_for_llm()
    assert "BeeShop@2026Secret" not in llm_text
    assert "<REDACTED_SECRET>" in llm_text

    categories = [f.category for f in processed.findings]
    messages = " | ".join(f.message for f in processed.findings)
    assert "SECRET_REDACTED" in categories
    assert "SQL Injection" in messages
    assert ".Result" in messages


def test_filter_skips_binary_weights_and_flags_opencv_imread() -> None:
    raw = (SAMPLE_DIR / "vnst_cv_python.diff").read_text(encoding="utf-8")
    processed = prepare_diff(raw)

    included_paths = [f.path for f in processed.included_files]
    assert "weights/yolov8n.pt" not in included_paths
    assert any("yolov8n.pt" in s for s in processed.skipped_files)
    assert "src/preprocess.py" in included_paths
    assert any("cv2.imread" in f.message for f in processed.findings)


def test_unprompted_pull_request_is_ignored_by_default(tmp_path: Path, monkeypatch) -> None:
    """Đảm bảo mở PR bình thường sẽ KHÔNG tự ý kích hoạt AI khi chưa có lệnh cho phép."""
    event_file = tmp_path / "event.json"
    event_file.write_text(
        json.dumps(
            {
                "pull_request": {
                    "number": 42,
                    "title": "Feat: Search products",
                    "body": "Thêm tìm kiếm",
                    "head": {"sha": "abcdef1234567"},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_REPOSITORY", "trong1309/ShopdecorBee")
    monkeypatch.setenv("GITHUB_ACTOR", "trong1309")
    monkeypatch.delenv("ALLOW_AUTO_PR", raising=False)

    gh = GitHubClient(token="dummy", repo="trong1309/ShopdecorBee")
    assert parse_github_event(gh) is None


def test_unauthorized_user_comment_is_rejected(tmp_path: Path, monkeypatch) -> None:
    """Đảm bảo người lạ gõ /review trên PR sẽ bị từ chối quyền thực thi ngay lập tức."""
    event_file = tmp_path / "event.json"
    event_file.write_text(
        json.dumps(
            {
                "issue": {"number": 12, "pull_request": {"url": "https://api.github.com/..."}},
                "comment": {"body": "/review", "user": {"login": "stranger_user"}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issue_comment")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_REPOSITORY", "trong1309/ShopdecorBee")
    monkeypatch.setenv("ALLOWED_USERS", "trong1309")

    gh = GitHubClient(token="dummy", repo="trong1309/ShopdecorBee")
    with pytest.raises(PermissionError, match="stranger_user"):
        parse_github_event(gh)


def test_cli_aborts_network_call_when_user_declines_consent(monkeypatch) -> None:
    """Đảm bảo trên máy cá nhân nếu người dùng trả lời 'n' thì tuyệt đối không gọi API."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake_key_for_consent_test")
    raw = (SAMPLE_DIR / "shopdecor_csharp.diff").read_text(encoding="utf-8")

    output = run_review_pipeline(
        raw_diff=raw,
        title="Test consent rejection",
        require_confirmation=True,
        confirm_fn=lambda _prompt: "n",
    )
    assert "Đã hủy gửi dữ liệu ra ngoài" in output
