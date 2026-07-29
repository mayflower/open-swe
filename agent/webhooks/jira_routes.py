"""Jira webhook HTTP routes."""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import Any

from fastapi import APIRouter

from ..utils.jira_project_repo_map import JIRA_PROJECT_TO_REPO
from . import common
from . import jira as service

router = APIRouter()


def verify_jira_signature(body: bytes, signature: str, secret: str) -> bool:
    if not secret:
        common.logger.warning("JIRA_WEBHOOK_SECRET is not configured; rejecting request")
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.removeprefix("sha256="))


def get_repo_config_from_jira_project_mapping(project_key: str) -> dict[str, str]:
    candidate = JIRA_PROJECT_TO_REPO.get(project_key)
    if not isinstance(candidate, dict):
        return {}
    owner = candidate.get("owner")
    name = candidate.get("name")
    return (
        {"owner": owner, "name": name}
        if isinstance(owner, str) and isinstance(name, str) and owner and name
        else {}
    )


@router.post("/webhooks/jira")
async def jira_webhook(
    request: common.Request, background_tasks: common.BackgroundTasks
) -> dict[str, str]:
    body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256") or request.headers.get(
        "X-Hub-Signature", ""
    )
    if not verify_jira_signature(body, signature, os.environ.get("JIRA_WEBHOOK_SECRET", "")):
        raise common.HTTPException(status_code=401, detail="Invalid Jira webhook signature")

    try:
        payload: dict[str, Any] = common.json.loads(body)
    except common.json.JSONDecodeError:
        return {"status": "error", "message": "Invalid JSON"}

    if payload.get("webhookEvent") != "comment_created":
        return {"status": "ignored", "reason": "Not a comment_created event"}
    issue = payload.get("issue")
    comment = payload.get("comment")
    if not isinstance(issue, dict) or not isinstance(comment, dict):
        return {"status": "ignored", "reason": "Missing issue or comment data"}

    comment_body = service.normalize_jira_comment_body(comment.get("body"))
    if "@openswe" not in comment_body.lower():
        return {"status": "ignored", "reason": "Comment does not mention @openswe"}

    author = comment.get("author") or {}
    if os.environ.get("JIRA_BOT_ACCOUNT_ID", "") == author.get("accountId"):
        return {"status": "ignored", "reason": "Comment is from configured bot account"}

    fields = issue.get("fields") or {}
    project = fields.get("project") or {}
    project_key = str(project.get("key", ""))
    repo_config = common.extract_repo_from_text(
        comment_body, default_owner=common.DEFAULT_REPO_OWNER
    )
    if not repo_config:
        author_email = author.get("emailAddress")
        try:
            profile_repo = await common.get_profile_default_repo(
                await common.resolve_login_from_email_async(author_email)
            )
        except Exception:  # noqa: BLE001
            common.logger.exception("Failed to apply dashboard default_repo for Jira user")
            profile_repo = None
        repo_config = profile_repo
    if not repo_config:
        repo_config = get_repo_config_from_jira_project_mapping(project_key)
    if not repo_config:
        repo_config = await common.get_team_default_repo() or {}
    if not repo_config:
        return {"status": "ignored", "reason": "No repository configured"}
    if not common._is_repo_allowed(repo_config):
        return {"status": "ignored", "reason": "Repository not in allowlist"}

    issue_payload = dict(issue)
    issue_payload.update(
        {
            "site": str(payload.get("baseUrl", "")),
            "triggering_comment_id": str(comment.get("id", "")),
            "triggering_comment": comment,
            "comment_author": author,
            "comment_author_email": author.get("emailAddress"),
        }
    )
    background_tasks.add_task(service.process_jira_issue, issue_payload, repo_config)
    title = str(fields.get("summary") or "No title")
    return {
        "status": "accepted",
        "message": f"Processing issue '{title}' for repo {repo_config['owner']}/{repo_config['name']}",
    }


@router.get("/webhooks/jira")
async def jira_webhook_verify() -> dict[str, str]:
    return {"status": "ok", "message": "Jira webhook endpoint is active"}
