from urllib.parse import quote

import httpx

from app.config import Settings


class JenkinsService:
    def __init__(self, settings: Settings):
        if not settings.jenkins_username or not settings.jenkins_api_token:
            raise RuntimeError("Jenkins credentials are not configured")
        self.settings = settings
        self.base = f"{settings.jenkins_url.rstrip('/')}/job/{quote(settings.jenkins_job, safe='')}"
        self.client = httpx.Client(auth=(settings.jenkins_username, settings.jenkins_api_token), timeout=settings.request_timeout_seconds)

    def latest_build(self) -> dict:
        response = self.client.get(f"{self.base}/lastBuild/api/json")
        response.raise_for_status()
        data = response.json()
        return {"number": data["number"], "building": data["building"], "result": data["result"], "url": data["url"], "artifacts": data.get("artifacts", [])}

    def build_for_commit(self, commit_sha: str) -> dict:
        response = self.client.get(f"{self.base}/api/json", params={"tree": "builds[number,url,building,result,artifacts[*],actions[lastBuiltRevision[SHA1]]]", "depth": 2})
        response.raise_for_status()
        for build in response.json().get("builds", [])[:50]:
            revisions = [action.get("lastBuiltRevision", {}).get("SHA1") for action in build.get("actions", [])]
            if commit_sha in revisions:
                return build
        raise RuntimeError(f"No Jenkins build found for commit {commit_sha}")

    def artifact_json(self, build_number: int, name: str) -> dict:
        response = self.client.get(f"{self.base}/{build_number}/artifact/{name}")
        response.raise_for_status()
        return response.json()

    def pending_inputs(self, build_number: int) -> list[dict]:
        response = self.client.get(f"{self.base}/{build_number}/wfapi/pendingInputActions")
        response.raise_for_status()
        return response.json()

    def approve_input(self, build_number: int, input_id: str) -> None:
        crumb_response = self.client.get(f"{self.settings.jenkins_url.rstrip('/')}/crumbIssuer/api/json")
        headers = {}
        if crumb_response.is_success:
            crumb = crumb_response.json()
            headers[crumb["crumbRequestField"]] = crumb["crumb"]
        response = self.client.post(f"{self.base}/{build_number}/input/{input_id}/proceedEmpty", headers=headers)
        response.raise_for_status()
