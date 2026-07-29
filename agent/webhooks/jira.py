"""Jira webhook service and dispatch helpers."""

from __future__ import annotations

import uuid
from typing import Any

from ..utils.jira import get_jira_issue, post_jira_trace_comment
from ..utils.jira_adf import adf_to_text
from . import common


def generate_thread_id_from_jira_issue(site: str, issue_id: str) -> str:
    """Return a deterministic thread id scoped to a Jira site and issue."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"jira://{site.rstrip('/')}/{issue_id}"))


def normalize_jira_comment_body(body: Any) -> str:
    """Normalize Jira plain-text or ADF content."""
    return body.strip() if isinstance(body, str) else adf_to_text(body)


def normalize_jira_comments(
    comments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            "id": str(comment.get("id", "")),
            "body": normalize_jira_comment_body(comment.get("body")),
            "createdAt": str(comment.get("created", "")),
            "user": {
                "name": str((comment.get("author") or {}).get("displayName", "User")),
            },
        }
        for comment in comments
    ]


def build_jira_prompt(
    issue_id: str,
    issue_key: str,
    title: str,
    description: str,
    comments: list[dict[str, Any]],
    *,
    triggering_user_name: str = "",
) -> str:
    triggered_by = f"## Triggered by: {triggering_user_name}\n\n" if triggering_user_name else ""
    comments_text = ""
    if comments:
        rendered = "\n".join(
            f"\n**{comment.get('user', {}).get('name', 'User')}:** {comment.get('body', '')}"
            for comment in comments
        )
        comments_text = f"\n\n## Comments:\n{rendered}\n"

    return (
        "Please work on the following issue:\n\n"
        f"## Title: {title}\n\n"
        f"{triggered_by}"
        f"## Jira Ticket: {issue_key} - Ticket ID: {issue_id}\n\n"
        f"## Description:\n{description}\n"
        f"{comments_text}\n\n"
        "Please analyze this issue and implement the necessary changes."
    )


def build_jira_run_configurable(
    repo_config: dict[str, str],
    *,
    issue_id: str,
    issue_key: str,
    title: str,
    issue_url: str,
    user_name: str,
    user_email: str | None,
    project_key: str,
) -> dict[str, Any]:
    return {
        "repo": repo_config,
        "user_email": user_email,
        "source": "jira",
        "tracker": {
            "source": "jira",
            "issue_id": issue_id,
            "issue_ref": issue_key,
            "issue_title": title,
            "issue_url": issue_url,
            "reply_tool_name": "jira_comment",
            "triggering_user_name": user_name,
        },
        "jira_issue": {
            "id": issue_id,
            "key": issue_key,
            "url": issue_url,
            "project_key": project_key,
            "triggering_user_name": user_name,
        },
    }


def _issue_url(site: str, issue_key: str, fallback: str = "") -> str:
    if fallback:
        return fallback
    base = site if site.startswith(("http://", "https://")) else f"https://{site}"
    return f"{base.rstrip('/')}/browse/{issue_key}"


async def process_jira_issue(issue_data: dict[str, Any], repo_config: dict[str, str]) -> None:
    """Hydrate a Jira issue and dispatch it to the coding agent."""
    issue_id = str(issue_data.get("id", ""))
    issue_key = str(issue_data.get("key", ""))
    site = str(issue_data.get("site", ""))
    if not issue_id or not issue_key or not site:
        common.logger.warning("Missing Jira issue id/key/site, skipping")
        return

    result = await get_jira_issue(issue_key)
    full_issue = result.get("issue") if isinstance(result, dict) else None
    if not isinstance(full_issue, dict):
        full_issue = issue_data

    fields = full_issue.get("fields")
    fields = fields if isinstance(fields, dict) else {}
    title = str(fields.get("summary") or "No title")
    description = normalize_jira_comment_body(fields.get("description")) or "No description"
    issue_url = _issue_url(site, issue_key, str(issue_data.get("url", "")))

    reporter = fields.get("reporter") or {}
    assignee = fields.get("assignee") or {}
    trigger_author = issue_data.get("comment_author") or {}
    user_name = str(
        trigger_author.get("displayName")
        or reporter.get("displayName")
        or assignee.get("displayName")
        or ""
    )
    user_email = (
        reporter.get("emailAddress")
        or assignee.get("emailAddress")
        or trigger_author.get("emailAddress")
        or issue_data.get("comment_author_email")
        or None
    )

    comment_container = fields.get("comment") or {}
    raw_comments = comment_container.get("comments") or []
    comments = normalize_jira_comments(raw_comments if isinstance(raw_comments, list) else [])
    triggering_comment_id = str(issue_data.get("triggering_comment_id", ""))
    trigger_index = next(
        (index for index, comment in enumerate(comments) if comment["id"] == triggering_comment_id),
        None,
    )
    relevant_comments = (
        comments[trigger_index:]
        if trigger_index is not None
        else common.get_recent_comments(comments, ("On it!",)) or []
    )

    triggering_comment = issue_data.get("triggering_comment")
    if (
        isinstance(triggering_comment, dict)
        and triggering_comment_id
        and not any(comment["id"] == triggering_comment_id for comment in relevant_comments)
    ):
        relevant_comments.append(
            {
                "id": triggering_comment_id,
                "body": normalize_jira_comment_body(triggering_comment.get("body")),
                "createdAt": str(triggering_comment.get("created", "")),
                "user": {
                    "name": str(
                        (triggering_comment.get("author") or {}).get(
                            "displayName", user_name or "User"
                        )
                    )
                },
            }
        )

    project = fields.get("project") or {}
    project_key = str(
        project.get("key") or (issue_key.split("-", 1)[0] if "-" in issue_key else "")
    )
    configurable = build_jira_run_configurable(
        repo_config,
        issue_id=issue_id,
        issue_key=issue_key,
        title=title,
        issue_url=issue_url,
        user_name=user_name,
        user_email=user_email,
        project_key=project_key,
    )
    thread_id = generate_thread_id_from_jira_issue(site, issue_id)
    await common.upsert_agent_thread_owner_metadata(
        thread_id,
        source="jira",
        repo_config=repo_config,
        user_email=user_email or "",
        title=title or issue_key,
        source_context={"jira_issue": configurable["jira_issue"]},
    )
    run = await common.dispatch_agent_run(
        thread_id,
        build_jira_prompt(
            issue_id,
            issue_key,
            title,
            description,
            relevant_comments,
            triggering_user_name=user_name,
        ),
        configurable,
        source="jira",
        metadata=common._AGENT_VERSION_METADATA,
    )
    run_id = run.get("run_id") if isinstance(run, dict) else None
    if isinstance(run_id, str) and run_id:
        await post_jira_trace_comment(issue_key, run_id)
