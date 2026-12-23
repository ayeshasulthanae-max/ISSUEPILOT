"""GitHub Issue Analysis and Automatic Classification Assistant API."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

app = Flask(__name__, static_folder=str(ROOT / "frontend"), static_url_path="")
CORS(app)

GITHUB_API = "https://api.github.com"
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta/models"
CATEGORIES = ["Bug", "Feature Request", "Documentation", "Enhancement", "Question", "Security", "Other"]
PRIORITIES = ["Critical", "High", "Medium", "Low"]


class ConfigurationError(RuntimeError):
    """Raised when a required integration setting is missing."""


class IntegrationError(RuntimeError):
    """Raised when an external service returns an actionable error."""


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value or value.startswith("your_"):
        raise ConfigurationError(f"Missing {name}. Add it to the project .env file.")
    return value


class SupabaseClient:
    """Small REST client that keeps the backend independent of a DB SDK."""

    def __init__(self) -> None:
        self.url = required_env("SUPABASE_URL").rstrip("/")
        self.key = required_env("SUPABASE_KEY")
        self.headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
        }

    def request(self, method: str, table: str, **kwargs: Any) -> list[dict[str, Any]]:
        response = requests.request(
            method,
            f"{self.url}/rest/v1/{table}",
            headers={**self.headers, "Prefer": "return=representation,resolution=merge-duplicates"},
            timeout=20,
            **kwargs,
        )
        if not response.ok:
            raise IntegrationError(f"Supabase error ({response.status_code}): {response.text[:300]}")
        return response.json() if response.content else []

    def select(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        return self.request("GET", table, params=params)

    def insert(self, table: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        return self.request("POST", table, json=payload)

    def upsert(self, table: str, payload: dict[str, Any], on_conflict: str) -> list[dict[str, Any]]:
        return self.request("POST", table, params={"on_conflict": on_conflict}, json=payload)


def db() -> SupabaseClient:
    return SupabaseClient()


def github_headers() -> dict[str, str]:
    token = required_env("GITHUB_TOKEN")
    return {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}", "X-GitHub-Api-Version": "2022-11-28"}


def parse_repository_url(value: str) -> tuple[str, str]:
    parsed = urlparse(value.strip())
    if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
        raise ValueError("Use a GitHub repository URL such as https://github.com/owner/repository")
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) != 2:
        raise ValueError("The repository URL must include both owner and repository name.")
    return parts[0], re.sub(r"\.git$", "", parts[1])


def github_get(path: str, params: dict[str, Any] | None = None) -> Any:
    response = requests.get(f"{GITHUB_API}{path}", headers=github_headers(), params=params, timeout=20)
    if response.status_code == 403:
        raise IntegrationError("GitHub rate limit or permission denied. Check GITHUB_TOKEN and try again later.")
    if response.status_code == 404:
        raise IntegrationError("GitHub repository was not found or is not accessible with this token.")
    if not response.ok:
        raise IntegrationError(f"GitHub error ({response.status_code}): {response.text[:300]}")
    return response.json()


def fetch_issues(owner: str, repo: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for page in range(1, 11):
        batch = github_get(f"/repos/{owner}/{repo}/issues", {"state": "all", "per_page": 100, "page": page, "sort": "updated"})
        if not batch:
            break
        issues.extend(item for item in batch if "pull_request" not in item)
        if len(batch) < 100:
            break
    return issues


def normalize_issue(issue: dict[str, Any], repository_id: str) -> dict[str, Any]:
    return {
        "repository_id": repository_id,
        "github_issue_number": issue["number"],
        "title": issue.get("title", "Untitled issue"),
        "description": issue.get("body") or "No description provided.",
        "author": (issue.get("user") or {}).get("login", "Unknown"),
        "status": issue.get("state", "open"),
        "github_url": issue.get("html_url"),
        "created_at": issue.get("created_at"),
        "updated_at": issue.get("updated_at"),
    }


def gemini_analyze(title: str, description: str) -> dict[str, Any]:
    key = required_env("GEMINI_API_KEY")
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    prompt = f"""You are a senior GitHub issue triage assistant. Analyze this issue and return only valid JSON.
Allowed category values: {CATEGORIES}
Allowed priority values: {PRIORITIES}
Return exactly these keys: category, priority, summary, keywords, suggested_solution, recommendations.
keywords and recommendations must be arrays of short strings. Keep summary and suggested_solution concise.

Issue title: {title}
Issue description:
{description[:12000]}"""
    response = requests.post(
        f"{GEMINI_API}/{model}:generateContent",
        params={"key": key},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        },
        timeout=60,
    )
    if not response.ok:
        raise IntegrationError(f"Gemini error ({response.status_code}): {response.text[:300]}")
    try:
        text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        result = json.loads(text)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise IntegrationError("Gemini returned an invalid analysis response. Please retry.") from exc
    result["category"] = result.get("category") if result.get("category") in CATEGORIES else "Other"
    result["priority"] = result.get("priority") if result.get("priority") in PRIORITIES else "Medium"
    for field in ("keywords", "recommendations"):
        if not isinstance(result.get(field), list):
            result[field] = []
    return result


def error_response(exc: Exception) -> tuple[Any, int]:
    status = 400 if isinstance(exc, (ValueError, ConfigurationError)) else 502
    return jsonify({"error": str(exc)}), status


@app.get("/api/health")
def health() -> Any:
    return jsonify({"status": "ok", "service": "github-issue-assistant"})


@app.post("/api/repositories/connect")
def connect_repository() -> Any:
    try:
        payload = request.get_json(silent=True) or {}
        owner, name = parse_repository_url(payload.get("url", ""))
        details = github_get(f"/repos/{owner}/{name}")
        repository = db().upsert("repositories", {"repository_name": details["full_name"], "repository_url": details["html_url"], "owner": owner}, "repository_url")[0]
        raw_issues = fetch_issues(owner, name)
        client = db()
        saved = [client.upsert("issues", normalize_issue(issue, repository["id"]), "repository_id,github_issue_number")[0] for issue in raw_issues]
        return jsonify({"repository": repository, "issues": saved, "issue_count": len(saved)})
    except Exception as exc:
        return error_response(exc)


@app.get("/api/repositories/<repository_id>/issues")
def repository_issues(repository_id: str) -> Any:
    try:
        params: dict[str, str] = {"repository_id": f"eq.{repository_id}", "select": "*,issue_analysis(*)", "order": "updated_at.desc"}
        status = request.args.get("status")
        if status in {"open", "closed"}:
            params["status"] = f"eq.{status}"
        rows = db().select("issues", params)
        return jsonify({"issues": rows})
    except Exception as exc:
        return error_response(exc)


@app.post("/api/issues/<issue_id>/analyze")
def analyze_issue(issue_id: str) -> Any:
    try:
        client = db()
        rows = client.select("issues", {"id": f"eq.{issue_id}", "limit": "1"})
        if not rows:
            return jsonify({"error": "Issue not found."}), 404
        issue = rows[0]
        result = gemini_analyze(issue["title"], issue.get("description") or "")
        analysis = client.upsert(
            "issue_analysis",
            {
                "issue_id": issue_id,
                "category": result["category"],
                "priority": result["priority"],
                "summary": result.get("summary", ""),
                "keywords": result["keywords"],
                "suggested_solution": result.get("suggested_solution", ""),
                "recommendations": result["recommendations"],
                "analysed_at": datetime.now(timezone.utc).isoformat(),
            },
            "issue_id",
        )[0]
        return jsonify({"analysis": analysis})
    except Exception as exc:
        return error_response(exc)


@app.get("/api/history")
def history() -> Any:
    try:
        rows = db().select("issue_analysis", {"select": "*,issues(*)", "order": "analysed_at.desc", "limit": request.args.get("limit", "50")})
        return jsonify({"history": rows})
    except Exception as exc:
        return error_response(exc)


@app.get("/api/stats/<repository_id>")
def stats(repository_id: str) -> Any:
    try:
        rows = db().select("issues", {"repository_id": f"eq.{repository_id}", "select": "status,issue_analysis(category,priority)"})
        analyses = [row.get("issue_analysis") for row in rows if row.get("issue_analysis")]
        return jsonify({"total": len(rows), "open": sum(row.get("status") == "open" for row in rows), "closed": sum(row.get("status") == "closed" for row in rows), "critical": sum(item.get("priority") == "Critical" for item in analyses)})
    except Exception as exc:
        return error_response(exc)


@app.get("/")
def index() -> Any:
    return send_from_directory(app.static_folder, "index.html")


@app.errorhandler(404)
def not_found(error: Any) -> Any:
    if request.path.startswith("/api/"):
        return jsonify({"error": "Endpoint not found."}), 404
    return send_from_directory(app.static_folder, "index.html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
