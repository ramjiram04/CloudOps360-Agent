import json
import os
import re
import shutil
import subprocess
from typing import Literal

from app.config import Settings


EC2Action = Literal["start", "stop", "restart", "start_ssh"]


class EC2OperationsService:
    """Deterministic, allow-listed EC2 power operations executed through AWS CLI."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def resolve_name(self, name: str) -> dict:
        if not name.strip():
            raise ValueError("Please provide the EC2 instance name.")
        response = self._run("describe-instances", [])
        matches: list[dict] = []
        for reservation in response.get("Reservations", []):
            for instance in reservation.get("Instances", []):
                state = instance.get("State", {}).get("Name", "unknown")
                if state in {"shutting-down", "terminated"}:
                    continue
                instance_name = next(
                    (tag.get("Value") for tag in instance.get("Tags", []) if tag.get("Key") == "Name"),
                    "",
                )
                if instance_name.casefold() == name.strip().casefold():
                    matches.append({
                        "name": instance_name,
                        "instance_id": instance["InstanceId"],
                        "state": state,
                        "instance_type": instance.get("InstanceType", "unknown"),
                        "availability_zone": instance.get("Placement", {}).get("AvailabilityZone", "unknown"),
                        "private_ip": instance.get("PrivateIpAddress"),
                        "public_ip": instance.get("PublicIpAddress"),
                    })
        if not matches:
            raise ValueError(f"I could not find an active EC2 instance named '{name}' in {self.settings.aws_region}.")
        if len(matches) > 1:
            ids = ", ".join(item["instance_id"] for item in matches)
            raise ValueError(f"More than one EC2 instance is named '{name}' ({ids}). Please use the instance ID to avoid changing the wrong server.")
        return matches[0]

    @staticmethod
    def validate_action(action: EC2Action, target: dict) -> None:
        state = target["state"]
        if action == "start" and state != "stopped":
            raise ValueError(f"EC2 '{target['name']}' is {state}; only a stopped instance can be started.")
        if action in {"stop", "restart"} and state != "running":
            verb = "stopped" if action == "stop" else "restarted"
            raise ValueError(f"EC2 '{target['name']}' is {state}; only a running instance can be {verb}.")
        if action == "start_ssh" and state != "running":
            raise ValueError(f"EC2 '{target['name']}' is {state}; SSH can only be started on a running instance.")

    def execute(self, action: EC2Action, instance_id: str) -> dict:
        if action not in {"start", "stop", "restart", "start_ssh"}:
            raise ValueError(f"Unsupported EC2 action: {action}")
        if not re.fullmatch(r"i-[0-9a-f]{8,17}", instance_id):
            raise ValueError("Invalid EC2 instance ID")
        if action == "start_ssh":
            from app.services.ec2_troubleshooting import EC2TroubleshootingService
            response = EC2TroubleshootingService(self.settings).start_ssh_service(instance_id)
            return {"action": action, "instance_id": instance_id, "aws_response": response}
        operation = {"start": "start-instances", "stop": "stop-instances", "restart": "reboot-instances"}[action]
        response = self._run(operation, ["--instance-ids", instance_id])
        return {"action": action, "instance_id": instance_id, "aws_response": response}

    def _run(self, operation: str, arguments: list[str]) -> dict:
        allowed = {"describe-instances", "start-instances", "stop-instances", "reboot-instances"}
        if operation not in allowed:
            raise ValueError(f"AWS CLI operation is not allowed: {operation}")
        executable = shutil.which("aws")
        if not executable:
            raise RuntimeError("AWS CLI v2 is not installed or not available on PATH")
        environment = os.environ.copy()
        environment.update({
            "AWS_ACCESS_KEY_ID": self.settings.aws_access_key_id or "",
            "AWS_SECRET_ACCESS_KEY": self.settings.aws_secret_access_key or "",
            "AWS_SESSION_TOKEN": self.settings.aws_session_token or "",
            "AWS_REGION": self.settings.aws_region,
            "AWS_DEFAULT_REGION": self.settings.aws_region,
            "AWS_PAGER": "",
        })
        command = [
            executable, "ec2", operation, *arguments, "--region", self.settings.aws_region,
            "--output", "json", "--no-cli-pager",
        ]
        completed = subprocess.run(
            command, env=environment, capture_output=True, text=True, timeout=90,
            check=False, shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr.strip() or f"AWS CLI exited with code {completed.returncode}")
        return json.loads(completed.stdout.strip() or "{}")
