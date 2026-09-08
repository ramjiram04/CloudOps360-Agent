import asyncio
import base64
import json
import re
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.config import Settings


class GitHubService:
    """GitHub repository gateway implemented with the official remote GitHub MCP server."""

    _paths = {
        "ec2": "config/ec2.json",
        "s3": "config/s3.json",
        "ebs": "config/ebs.json",
        "efs": "config/efs.json",
    }

    def __init__(self, settings: Settings):
        if not settings.github_token:
            raise RuntimeError("GITHUB_TOKEN is not configured")
        self.settings = settings

    async def _call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.settings.github_token}",
            "Accept": "application/json, text/event-stream",
        }
        timeout = httpx.Timeout(self.settings.request_timeout_seconds)
        async with httpx.AsyncClient(headers=headers, timeout=timeout) as client:
            async with streamable_http_client(self.settings.github_mcp_url, http_client=client) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(tool, arguments=arguments)
        if result.isError:
            message = "\n".join(getattr(item, "text", "") for item in result.content).strip()
            raise RuntimeError(message or f"GitHub MCP tool {tool} failed")
        dumped = result.model_dump(mode="json", by_alias=True)
        structured = dumped.get("structuredContent") or dumped.get("structured_content")
        if isinstance(structured, dict):
            return structured
        if any(item.get("type") != "text" for item in dumped.get("content", [])):
            return dumped
        text = "\n".join(getattr(item, "text", "") for item in result.content).strip()
        if text:
            try:
                parsed = json.loads(text)
                return parsed if isinstance(parsed, dict) else {"value": parsed}
            except json.JSONDecodeError:
                return {"text": text}
        return dumped

    def _call_sync(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self._call(tool, arguments))
        raise RuntimeError("Synchronous GitHub MCP service cannot run inside an active event loop")

    def _arguments(self, **extra: Any) -> dict[str, Any]:
        return {"owner": self.settings.github_owner, "repo": self.settings.github_repository, **extra}

    @staticmethod
    def _pr_identity(result: dict[str, Any]) -> tuple[int | None, str | None]:
        number = GitHubService._find(result, ("number", "pull_number", "pullNumber"))
        url = GitHubService._find(result, ("html_url", "url"))
        serialized = json.dumps(result)
        if number is None:
            match = re.search(r"(?:pull/|pull request\s+#?)(\d+)", serialized, re.IGNORECASE)
            number = int(match.group(1)) if match else None
        if not isinstance(url, str) or "/pull/" not in url:
            match = re.search(r"https://github\.com/[^\s\"']+/pull/\d+", serialized)
            url = match.group(0) if match else None
        return (int(number) if number is not None else None, url)

    @staticmethod
    def _find(data: Any, keys: tuple[str, ...]) -> Any:
        if isinstance(data, dict):
            for key in keys:
                if data.get(key) is not None:
                    return data[key]
            for value in data.values():
                found = GitHubService._find(value, keys)
                if found is not None:
                    return found
        elif isinstance(data, list):
            for value in data:
                found = GitHubService._find(value, keys)
                if found is not None:
                    return found
        return None

    def _read_json(self, path: str, ref: str) -> list[dict]:
        result = self._call_sync("get_file_contents", self._arguments(path=path, ref=ref))
        content = None
        for item in result.get("content", []):
            resource = item.get("resource", {}) if isinstance(item, dict) else {}
            if isinstance(resource, dict) and isinstance(resource.get("text"), str):
                content = resource["text"]
                break
        if content is None:
            content = self._find(result, ("content",))
        encoding = self._find(result, ("encoding",))
        if not isinstance(content, str):
            raise RuntimeError(f"GitHub MCP returned no content for {path}")
        if encoding == "base64":
            content = base64.b64decode(content).decode("utf-8")
        parsed = json.loads(content)
        if not isinstance(parsed, list):
            raise ValueError(f"{path} must contain a JSON array")
        return parsed

    def create_provisioning_pr(self, workflow_id: str, additions: dict[str, list[dict]]) -> dict:
        base = self.settings.github_base_branch
        branch = f"cloud360/request-{workflow_id}"
        self._call_sync("create_branch", self._arguments(branch=branch, from_branch=base))
        files = []
        for resource, path in self._paths.items():
            if not additions.get(resource):
                continue
            existing = self._read_json(path, branch)
            merged = self._append_only(existing, additions[resource], resource)
            files.append({"path": path, "content": json.dumps(merged, indent=2) + "\n"})
        if not files:
            raise ValueError("No infrastructure configuration changes were generated")
        self._call_sync(
            "push_files",
            self._arguments(
                branch=branch,
                message=f"Add Cloud360 infrastructure request {workflow_id}",
                files=files,
            ),
        )
        pr = self._call_sync(
            "create_pull_request",
            self._arguments(
                title=f"Cloud360 infrastructure request {workflow_id}",
                head=branch,
                base=base,
                body="Generated automatically by Cloud360 after collecting and validating the requested infrastructure details.\n\nCreation-only request; existing configuration entries are preserved. Merge requires explicit user approval.",
                draft=False,
            ),
        )
        number, url = self._pr_identity(pr)
        if number is None:
            raise RuntimeError(f"GitHub MCP created a PR but returned no PR number: {pr}")
        verified = self._call_sync("pull_request_read", self._arguments(pullNumber=number, method="get"))
        url = self._find(verified, ("html_url",)) or url
        return {"branch": branch, "pr_number": int(number), "pr_url": url, "files": [item["path"] for item in files]}

    @staticmethod
    def _append_only(existing: list[dict], additions: list[dict], resource: str) -> list[dict]:
        key = "bucket_name" if resource == "s3" else "name"
        current = {item[key] for item in existing}
        incoming = [item[key] for item in additions]
        duplicates = current.intersection(incoming)
        repeated = {name for name in incoming if incoming.count(name) > 1}
        if duplicates or repeated:
            raise ValueError(f"Duplicate {resource} identifiers: {sorted(duplicates | repeated)}")
        return [*existing, *additions]

    def merge_pr(self, number: int) -> dict:
        result = self._call_sync(
            "merge_pull_request",
            self._arguments(pullNumber=number, merge_method="squash", commit_title=f"Cloud360 infrastructure request #{number}"),
        )
        merged = self._find(result, ("merged",))
        if merged is False:
            raise RuntimeError(self._find(result, ("message",)) or "Pull request was not merged")
        return {**result, "sha": self._find(result, ("sha", "merge_commit_sha"))}

    def close_pr(self, number: int) -> dict:
        return self._call_sync("update_pull_request", self._arguments(pullNumber=number, state="closed"))

    def create_rollback_pr(self, workflow_id: str, additions: dict[str, list[dict]]) -> dict:
        base = self.settings.github_base_branch
        branch = f"cloud360/rollback-{workflow_id}"
        self._call_sync("create_branch", self._arguments(branch=branch, from_branch=base))
        files = []
        for resource, path in self._paths.items():
            requested = additions.get(resource, [])
            if not requested:
                continue
            key = "bucket_name" if resource == "s3" else "name"
            remove = {item[key] for item in requested}
            existing = self._read_json(path, branch)
            files.append({"path": path, "content": json.dumps([item for item in existing if item[key] not in remove], indent=2) + "\n"})
        self._call_sync(
            "push_files",
            self._arguments(branch=branch, message=f"Propose rollback for Cloud360 request {workflow_id}", files=files),
        )
        pr = self._call_sync(
            "create_pull_request",
            self._arguments(
                title=f"Rollback Cloud360 request {workflow_id}",
                head=branch,
                base=base,
                body="Rollback proposal generated after the merged deployment was rejected or failed.\n\nReview carefully: applying this rollback may destroy partially created resources. It is never merged automatically.",
                draft=False,
            ),
        )
        number, url = self._pr_identity(pr)
        if number is None:
            raise RuntimeError(f"GitHub MCP created a rollback PR but returned no PR number: {pr}")
        verified = self._call_sync("pull_request_read", self._arguments(pullNumber=number, method="get"))
        return {"branch": branch, "pr_number": number, "pr_url": self._find(verified, ("html_url",)) or url, "files": [item["path"] for item in files]}
