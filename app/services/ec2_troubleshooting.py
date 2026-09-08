import time
from typing import Any

import boto3

from app.config import Settings
from app.services.ec2_operations import EC2OperationsService


class EC2TroubleshootingService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.session = boto3.Session(
            region_name=settings.aws_region,
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=settings.aws_secret_access_key,
            aws_session_token=settings.aws_session_token,
        )

    def diagnose_ssh(self, instance_name: str) -> dict[str, Any]:
        target = EC2OperationsService(self.settings).resolve_name(instance_name)
        result: dict[str, Any] = {
            "target": target, "checks": [], "required_action": None,
            "summary": None,
        }
        self._check(result, "EC2 state", target["state"] == "running", target["state"])
        if target["state"] == "stopped":
            result.update(required_action="start", summary="The instance is stopped and must be started before SSH diagnostics can continue.")
            return result
        if target["state"] != "running":
            result.update(summary=f"The instance is currently {target['state']}; wait for a stable running or stopped state before continuing.")
            return result

        instance = self._instance(target["instance_id"])
        status = self._status_checks(target["instance_id"])
        result["status_checks"] = status
        self._check(result, "EC2 status checks", status["all_passed"], f"{status['passed']}/{status['total']} available checks passed")
        if not status["all_passed"]:
            result.update(required_action="restart", summary="One or more AWS health checks are impaired; a controlled reboot is the next remediation step.")
            return result

        security = self._security_group_check(instance)
        result["security_groups"] = security
        self._check(result, "Security group SSH access", security["port_22_allowed"], security["summary"])
        if not security["port_22_allowed"]:
            result.update(summary="The instance is healthy, but none of its security groups allows inbound TCP port 22.")
            return result

        ssm = self._ssm_status(target["instance_id"])
        result["ssm"] = ssm
        self._check(result, "SSM connectivity", ssm["online"], ssm["ping_status"])
        if not ssm["online"]:
            result.update(summary="AWS and security-group checks pass, but SSM is offline, so Cloud360 cannot inspect the operating system.")
            return result

        ssh = self._ssh_service_status(target["instance_id"])
        result["ssh"] = ssh
        self._check(result, "Ubuntu SSH service", ssh["active"], ssh["service_status"])
        if not ssh["active"]:
            result.update(required_action="start_ssh", summary="The operating-system SSH service is not active and can be started through SSM.")
            return result
        result.update(summary="The instance, AWS health checks, security-group SSH rule, SSM connection, and Ubuntu SSH service all pass.")
        return result

    @staticmethod
    def _check(result: dict, name: str, passed: bool, details: str) -> None:
        result["checks"].append({"check": name, "status": "passed" if passed else "failed", "details": details})

    def _instance(self, instance_id: str) -> dict:
        response = self.session.client("ec2").describe_instances(InstanceIds=[instance_id])
        return response["Reservations"][0]["Instances"][0]

    def _status_checks(self, instance_id: str) -> dict[str, Any]:
        response = self.session.client("ec2").describe_instance_status(InstanceIds=[instance_id], IncludeAllInstances=True)
        statuses = response.get("InstanceStatuses", [])
        if not statuses:
            return {"passed": 0, "total": 2, "all_passed": False, "checks": {"system": "not-available", "instance": "not-available"}}
        item = statuses[0]
        checks = {
            "system": item.get("SystemStatus", {}).get("Status", "not-available"),
            "instance": item.get("InstanceStatus", {}).get("Status", "not-available"),
        }
        attached = item.get("AttachedEbsStatus", {}).get("Status")
        if attached:
            checks["attached_ebs"] = attached
        passed = sum(value == "ok" for value in checks.values())
        return {"passed": passed, "total": len(checks), "all_passed": passed == len(checks), "checks": checks}

    def _security_group_check(self, instance: dict) -> dict[str, Any]:
        group_ids = [item["GroupId"] for item in instance.get("SecurityGroups", [])]
        groups = self.session.client("ec2").describe_security_groups(GroupIds=group_ids).get("SecurityGroups", []) if group_ids else []
        rules: list[dict[str, Any]] = []
        for group in groups:
            for permission in group.get("IpPermissions", []):
                protocol = permission.get("IpProtocol")
                from_port, to_port = permission.get("FromPort"), permission.get("ToPort")
                covers_ssh = protocol == "-1" or (protocol in {"tcp", "6"} and from_port is not None and from_port <= 22 <= to_port)
                if not covers_ssh:
                    continue
                sources = [item["CidrIp"] for item in permission.get("IpRanges", [])]
                sources += [item["CidrIpv6"] for item in permission.get("Ipv6Ranges", [])]
                sources += [item["GroupId"] for item in permission.get("UserIdGroupPairs", [])]
                sources += [item["PrefixListId"] for item in permission.get("PrefixListIds", [])]
                rules.append({"group_id": group["GroupId"], "group_name": group.get("GroupName"), "sources": sources})
        public_ip = instance.get("PublicIpAddress")
        if rules:
            summary = f"TCP 22 is allowed by {len(rules)} rule(s); sources: {', '.join(source for rule in rules for source in rule['sources']) or 'unspecified'}"
        else:
            summary = "No inbound security-group rule permits TCP port 22."
        return {"port_22_allowed": bool(rules), "rules": rules, "public_ip": public_ip, "summary": summary}

    def _ssm_status(self, instance_id: str) -> dict[str, Any]:
        response = self.session.client("ssm").describe_instance_information(Filters=[{"Key": "InstanceIds", "Values": [instance_id]}])
        items = response.get("InstanceInformationList", [])
        status = items[0].get("PingStatus") if items else "NotRegistered"
        return {"online": status == "Online", "ping_status": status, "agent_version": items[0].get("AgentVersion") if items else None}

    def _ssh_service_status(self, instance_id: str) -> dict[str, Any]:
        command = "systemctl is-active ssh 2>/dev/null || systemctl is-active sshd 2>/dev/null || true"
        result = self._run_ssm(instance_id, command, "Cloud360 SSH diagnostic check")
        status = result["stdout"].strip().splitlines()[-1] if result["stdout"].strip() else "unknown"
        return {"active": status == "active", "service_status": status, "command_status": result["status"]}

    def start_ssh_service(self, instance_id: str) -> dict[str, Any]:
        result = self._run_ssm(
            instance_id,
            "sudo systemctl start ssh && sudo systemctl enable ssh && systemctl is-active ssh",
            "Cloud360 approved SSH service recovery",
        )
        if result["status"] != "Success" or "active" not in result["stdout"].splitlines():
            raise RuntimeError(result["stderr"] or result["stdout"] or f"SSM command finished with {result['status']}")
        return result

    def _run_ssm(self, instance_id: str, command: str, comment: str) -> dict[str, Any]:
        ssm = self.session.client("ssm")
        response = ssm.send_command(
            InstanceIds=[instance_id], DocumentName="AWS-RunShellScript",
            Parameters={"commands": [command]}, Comment=comment, TimeoutSeconds=45,
        )
        command_id = response["Command"]["CommandId"]
        for _ in range(25):
            try:
                invocation = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance_id)
            except ssm.exceptions.InvocationDoesNotExist:
                time.sleep(1)
                continue
            if invocation["Status"] not in {"Pending", "InProgress", "Delayed"}:
                return {
                    "command_id": command_id, "status": invocation["Status"],
                    "stdout": invocation.get("StandardOutputContent", "").strip(),
                    "stderr": invocation.get("StandardErrorContent", "").strip(),
                }
            time.sleep(1)
        raise RuntimeError("Timed out waiting for the SSM command result")
