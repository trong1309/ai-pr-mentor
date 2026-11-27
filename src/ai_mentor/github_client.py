"""
Module 3: GitHub REST API Client (Strict Explicit-Consent Mode)
---------------------------------------------------------------
Nguyên tắc an toàn cốt lõi:
1. Bot CHỈ chạy khi người dùng được cấp phép (mặc định là chủ sở hữu repo) chủ động gõ
   lệnh `/review` hoặc `/viva` trong PR (trừ khi chủ repo bật rõ `ALLOW_AUTO_PR=true`).
2. Người lạ comment vào PR sẽ bị chặn ngay ở tầng Python (`is_actor_authorized`).
3. Chỉ đọc diff và đăng comment góp ý (Advisory Mode - không bao giờ sửa code hay merge PR).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Set

import httpx

REVIEW_COMMENT_MARKER = "<!-- ai-pr-mentor-summary -->"


@dataclass
class PRContext:
    repo: str
    pr_number: int
    title: str
    body: str
    head_sha: str
    actor: str
    trigger_mode: str  # "review" | "viva"
    extra_comment: str = ""


class GitHubClient:
    def __init__(self, token: str, repo: str) -> None:
        self.token = token.strip()
        self.repo = repo.strip()
        self.api_base = f"https://api.github.com/repos/{self.repo}"

    def _headers(self, accept: str = "application/vnd.github+json") -> Dict[str, str]:
        headers = {
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ai-pr-mentor/0.2",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def fetch_pr_details(self, pr_number: int) -> Dict[str, Any]:
        with httpx.Client(timeout=30.0) as client:
            resp = client.get(f"{self.api_base}/pulls/{pr_number}", headers=self._headers())
            resp.raise_for_status()
            return resp.json()

    def fetch_pr_diff(self, pr_number: int) -> str:
        with httpx.Client(timeout=45.0, follow_redirects=True) as client:
            resp = client.get(
                f"{self.api_base}/pulls/{pr_number}",
                headers=self._headers(accept="application/vnd.github.v3.diff"),
            )
            resp.raise_for_status()
            return resp.text

    def upsert_pr_comment(self, pr_number: int, markdown_body: str, update_existing: bool = True) -> str:
        tagged_body = f"{REVIEW_COMMENT_MARKER}\n{markdown_body}" if update_existing else markdown_body

        with httpx.Client(timeout=30.0) as client:
            if update_existing:
                comments_resp = client.get(
                    f"{self.api_base}/issues/{pr_number}/comments?per_page=100",
                    headers=self._headers(),
                )
                comments_resp.raise_for_status()
                for c in comments_resp.json():
                    if REVIEW_COMMENT_MARKER in (c.get("body") or ""):
                        comment_id = c["id"]
                        patch_resp = client.patch(
                            f"{self.api_base}/issues/comments/{comment_id}",
                            headers=self._headers(),
                            json={"body": tagged_body},
                        )
                        patch_resp.raise_for_status()
                        return patch_resp.json().get("html_url", "")

            post_resp = client.post(
                f"{self.api_base}/issues/{pr_number}/comments",
                headers=self._headers(),
                json={"body": tagged_body},
            )
            post_resp.raise_for_status()
            return post_resp.json().get("html_url", "")


def get_authorized_users(repo: str) -> Set[str]:
    """
    Lấy danh sách tài khoản GitHub được phép kích hoạt AI.
    Nếu không cấu hình `ALLOWED_USERS`, mặc định CHỈ cho phép chủ sở hữu repo (`owner` trong `owner/repo`).
    """
    raw_allowed = os.getenv("ALLOWED_USERS", "").strip()
    if raw_allowed:
        return {u.strip().lower() for u in raw_allowed.split(",") if u.strip()}
    if "/" in repo:
        owner = repo.split("/", 1)[0].strip().lower()
        if owner:
            return {owner}
    return set()


def parse_github_event(gh_client: GitHubClient) -> Optional[PRContext]:
    """Xác thực quyền của người kích hoạt và chỉ chạy khi có lệnh cho phép rõ ràng."""
    event_name = os.getenv("GITHUB_EVENT_NAME", "").strip()
    event_path = os.getenv("GITHUB_EVENT_PATH", "").strip()
    repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    actor = os.getenv("GITHUB_ACTOR", "").strip()

    if not event_path or not Path(event_path).exists():
        return None

    payload = json.loads(Path(event_path).read_text(encoding="utf-8"))
    allowed_users = get_authorized_users(repo)

    # 1. Kích hoạt tường minh qua bình luận `/review` hoặc `/viva` trên PR (Mặc định khuyên dùng)
    if event_name == "issue_comment":
        issue = payload.get("issue") or {}
        if "pull_request" not in issue:
            return None

        comment_obj = payload.get("comment") or {}
        comment_author = ((comment_obj.get("user") or {}).get("login") or actor).strip()
        if allowed_users and comment_author.lower() not in allowed_users:
            raise PermissionError(
                f"Từ chối thực thi: Tài khoản '{comment_author}' không nằm trong danh sách được phép ({sorted(allowed_users)})."
            )

        comment_body = (comment_obj.get("body") or "").strip()
        lower = comment_body.lower()
        if lower.startswith("/viva"):
            mode = "viva"
            extra = comment_body[5:].strip()
        elif lower.startswith("/review"):
            mode = "review"
            extra = comment_body[7:].strip()
        else:
            return None

        pr_num = int(issue["number"])
        pr_details = gh_client.fetch_pr_details(pr_num)
        return PRContext(
            repo=repo,
            pr_number=pr_num,
            title=pr_details.get("title") or "",
            body=pr_details.get("body") or "",
            head_sha=(pr_details.get("head") or {}).get("sha", "")[:7],
            actor=comment_author,
            trigger_mode=mode,
            extra_comment=extra,
        )

    # 2. Sự kiện mở PR tự động: Mặc định TẮT để AI không tự ý chạy khi chưa xin phép!
    allow_auto_pr = os.getenv("ALLOW_AUTO_PR", "false").strip().lower() == "true"
    if event_name in {"pull_request", "pull_request_target"} and allow_auto_pr:
        if allowed_users and actor.lower() not in allowed_users:
            return None
        pr = payload.get("pull_request") or {}
        return PRContext(
            repo=repo,
            pr_number=int(pr["number"]),
            title=pr.get("title") or "",
            body=pr.get("body") or "",
            head_sha=(pr.get("head") or {}).get("sha", "")[:7],
            actor=actor,
            trigger_mode="review",
        )

    return None
