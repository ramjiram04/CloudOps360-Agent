import json
import os
import re
import shutil
import subprocess
from typing import Literal

from langchain_core.tools import BaseTool, tool

from app.config import get_settings
from app.services.aws_operations import AWSOperations


def _operations() -> AWSOperations:
    return AWSOperations(get_settings())


def _json(data: dict) -> str:
    return json.dumps(data, default=str)


_READ_OPERATION_PREFIXES = (
    "describe-", "list-", "get-", "batch-get-", "lookup-", "filter-",
    "search-", "head-", "scan", "query", "select-", "simulate-", "test-",
)
_BLOCKED_SERVICES = {"secretsmanager"}
_SENSITIVE_TERMS = ("password", "secret", "credential", "authorization-token", "access-key", "session-token")
_BLOCKED_OPTIONS = ("--profile", "--endpoint-url", "--no-sign-request", "--cli-input-yaml")


def _run_aws_cli_read_only(service: str, operation: str, arguments: list[str] | None = None) -> str:
    service = service.strip().lower()
    operation = operation.strip().lower()
    arguments = arguments or []
    if not re.fullmatch(r"[a-z0-9-]+", service) or not re.fullmatch(r"[a-z0-9-]+", operation):
        raise ValueError("AWS CLI service and operation must use letters, numbers, and hyphens only")
    if service in _BLOCKED_SERVICES:
        raise ValueError(f"AWS CLI service {service} is blocked because it can return secret values")
    if service == "sts" and operation != "get-caller-identity":
        raise ValueError("Only sts get-caller-identity is allowed")
    if not operation.startswith(_READ_OPERATION_PREFIXES):
        raise ValueError(f"AWS CLI operation {service} {operation} is not recognized as read-only")
    if any(term in operation for term in _SENSITIVE_TERMS):
        raise ValueError(f"AWS CLI operation {service} {operation} may expose credentials or secrets")
    if len(arguments) > 40 or any(len(item) > 4000 for item in arguments):
        raise ValueError("AWS CLI argument limits exceeded")
    for item in arguments:
        lowered = item.lower()
        if any(lowered == option or lowered.startswith(option + "=") for option in _BLOCKED_OPTIONS):
            raise ValueError(f"AWS CLI option {item} is not allowed")
        if "file://" in lowered or "fileb://" in lowered:
            raise ValueError("AWS CLI file arguments are not allowed")
    executable = shutil.which("aws")
    if not executable:
        raise RuntimeError("AWS CLI v2 is not installed or not available on PATH")
    settings = get_settings()
    environment = os.environ.copy()
    environment.update({
        "AWS_ACCESS_KEY_ID": settings.aws_access_key_id or "",
        "AWS_SECRET_ACCESS_KEY": settings.aws_secret_access_key or "",
        "AWS_SESSION_TOKEN": settings.aws_session_token or "",
        "AWS_REGION": settings.aws_region,
        "AWS_DEFAULT_REGION": settings.aws_region,
        "AWS_PAGER": "",
    })
    command = [executable, service, operation, *arguments, "--region", settings.aws_region, "--output", "json", "--no-cli-pager"]
    completed = subprocess.run(
        command,
        env=environment,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
        shell=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or f"AWS CLI exited with code {completed.returncode}")
    output = completed.stdout.strip() or "{}"
    if len(output) > 500_000:
        raise RuntimeError("AWS CLI result is too large to analyze safely; narrow the query with filters")
    return output


@tool
def get_ec2_instances(
    state: Literal["pending", "running", "shutting-down", "terminated", "stopping", "stopped"] | None = None,
    instance_type: str | None = None,
) -> str:
    """List EC2 instances and their names, IDs, types, states, launch times, and availability zones. Optionally filter by exact state and/or instance type."""
    result = _operations().list_instances(state)
    if instance_type:
        result["instances"] = [item for item in result["instances"] if item["type"].lower() == instance_type.lower()]
        result["count"] = len(result["instances"])
        result["requested_instance_type"] = instance_type
    return _json(result)


@tool
def compare_deployed_ec2_instance_types() -> str:
    """Return every deployed EC2 instance plus AWS-reported vCPU and memory specifications for each instance type. Use for largest, smallest, class, capacity, or type comparisons."""
    return _json(_operations().instance_type_inventory())


@tool
def get_highest_ec2_cpu_utilization() -> str:
    """Find the running EC2 instance with the highest CPU utilization during the last hour using CloudWatch metrics."""
    return _json(_operations().highest_cpu_instance())


@tool
def get_ec2_instances_missing_required_tags() -> str:
    """List EC2 instances missing required Name, ManagedBy, Environment, or Owner tags."""
    return _json(_operations().instances_missing_tags())


@tool
def get_s3_buckets() -> str:
    """List S3 buckets with their names and creation dates, or count all buckets."""
    return _json(_operations().list_buckets())


@tool
def get_public_s3_buckets() -> str:
    """Audit S3 public-access-block settings and list buckets that may permit public access."""
    return _json(_operations().public_buckets())


@tool
def get_unencrypted_s3_buckets() -> str:
    """List S3 buckets that do not have a server-side encryption configuration."""
    return _json(_operations().unencrypted_buckets())


@tool
def get_unattached_ebs_volumes() -> str:
    """List unattached EBS volumes with IDs, sizes, types, and availability zones."""
    return _json(_operations().unattached_volumes())


@tool
def get_efs_file_systems() -> str:
    """List EFS file systems with IDs, names, sizes, and encryption status."""
    return _json(_operations().list_efs())


@tool
def get_aws_resource_inventory() -> str:
    """Return a high-level inventory of EC2, S3, unattached EBS, and EFS resources in the configured AWS account and region."""
    return _json(_operations().inventory())


@tool
def diagnose_lambda_cloudwatch_logs(function_name: str, lookback_hours: int = 24) -> str:
    """Diagnose a named AWS Lambda function using its current configuration and recent CloudWatch invocation logs. Use when the user reports a Lambda error, failure, timeout, exception, or unexpected behavior. lookback_hours must be between 1 and 168."""
    return _json(_operations().diagnose_lambda_logs(function_name, lookback_hours))


@tool
def inspect_cloudwatch_log_group(log_group_name: str, lookback_hours: int = 24) -> str:
    """Retrieve recent events from an exact CloudWatch log group for root-cause analysis. Use for application or AWS service log diagnostics when the user supplies the log group name. lookback_hours must be between 1 and 168."""
    return _json(_operations().cloudwatch_log_events(log_group_name, lookback_hours))


@tool
def analyze_account_cost_and_utilization(lookback_days: int = 14, include_all_resources: bool = False) -> str:
    """Analyze AWS account costs and resource utilization for cost optimization. Returns actual Cost Explorer spend plus EC2/EBS/EFS utilization. Keep include_all_resources false for normal summaries; set it true only when the user explicitly requests a complete resource-by-resource inventory. lookback_days must be between 7 and 90."""
    return _json(_operations().account_cost_and_utilization(lookback_days, include_all_resources))


@tool
def run_aws_cli_read_only(service: str, operation: str, arguments: list[str] | None = None) -> str:
    """Run any AWS CLI read-only operation when a typed tool does not expose the requested data. Supply the AWS service, operation, and CLI argument tokens separately. Examples: service='ec2', operation='describe-volumes', arguments=[]; or service='efs', operation='describe-mount-targets', arguments=['--file-system-id','fs-123']. Write operations and secret retrieval are rejected."""
    return _run_aws_cli_read_only(service, operation, arguments)


AWS_READ_ONLY_TOOLS: list[BaseTool] = [
    get_ec2_instances,
    compare_deployed_ec2_instance_types,
    get_highest_ec2_cpu_utilization,
    get_ec2_instances_missing_required_tags,
    get_s3_buckets,
    get_public_s3_buckets,
    get_unencrypted_s3_buckets,
    get_unattached_ebs_volumes,
    get_efs_file_systems,
    get_aws_resource_inventory,
    diagnose_lambda_cloudwatch_logs,
    inspect_cloudwatch_log_group,
    analyze_account_cost_and_utilization,
    run_aws_cli_read_only,
]
