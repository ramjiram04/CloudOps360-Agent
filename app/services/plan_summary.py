import re
from typing import Any


RESOURCE_LABELS = {
    "ec2": "EC2 instance", "ebs": "EBS volume",
    "s3": "S3 bucket", "efs": "EFS file system",
}


def summarize_plan(plan: dict[str, Any], cost: dict[str, Any]) -> dict[str, Any]:
    actions = {"create": [], "update": [], "delete": [], "replace": []}
    logical: dict[tuple[str, str, str], dict[str, Any]] = {}
    for change in plan.get("resource_changes", []):
        resource_actions = change.get("change", {}).get("actions", [])
        action = _action_name(resource_actions)
        if not action:
            continue
        item = {"address": change.get("address"), "type": change.get("type"), "name": change.get("name")}
        actions[action].append(item)
        resource_type, resource_name = _logical_identity(change)
        key = (action, resource_type, resource_name)
        group = logical.setdefault(key, {
            "action": action, "resource_type": RESOURCE_LABELS.get(resource_type, _friendly_type(change.get("type"))),
            "name": resource_name, "details": [], "terraform_resource_count": 0,
        })
        group["terraform_resource_count"] += 1
        group["details"].extend(_resource_details(change, resource_type))

    logical_changes = []
    for group in logical.values():
        group["details"] = ", ".join(dict.fromkeys(value for value in group["details"] if value)) or "Configuration managed by Terraform"
        logical_changes.append(group)
    order = {"create": 0, "update": 1, "replace": 2, "delete": 3}
    logical_changes.sort(key=lambda item: (order[item["action"]], item["resource_type"], item["name"]))
    total = cost.get("estimated_monthly_cost_usd")
    return {
        "changes": actions,
        "counts": {key: len(value) for key, value in actions.items()},
        "logical_changes": logical_changes,
        "logical_counts": {
            key: sum(item["action"] == key for item in logical_changes)
            for key in actions
        },
        "estimated_monthly_cost_usd": total,
        "cost_details": cost,
        "cost_is_approximate": True,
        "requires_destructive_warning": bool(actions["delete"] or actions["replace"]),
    }


def _action_name(resource_actions: list[str]) -> str | None:
    if resource_actions == ["create"]:
        return "create"
    if resource_actions == ["delete"]:
        return "delete"
    if "delete" in resource_actions and "create" in resource_actions:
        return "replace"
    if resource_actions != ["no-op"]:
        return "update"
    return None


def _logical_identity(change: dict[str, Any]) -> tuple[str, str]:
    address = change.get("address") or ""
    match = re.search(r'module\.(ec2|ebs|s3|efs)\["([^"]+)"\]', address)
    if match:
        return match.group(1), match.group(2)
    return change.get("type") or "resource", change.get("name") or address


def _resource_details(change: dict[str, Any], resource_type: str) -> list[str]:
    after = change.get("change", {}).get("after") or {}
    terraform_type = change.get("type")
    details: list[str] = []
    if resource_type == "ec2" and terraform_type == "aws_instance":
        if after.get("instance_type"):
            details.append(f"type {after['instance_type']}")
        root = (after.get("root_block_device") or [{}])[0] or {}
        if root.get("volume_size"):
            details.append(f"{root['volume_size']} GiB {root.get('volume_type', '')} root disk".strip())
        if after.get("availability_zone"):
            details.append(f"in {after['availability_zone']}")
    elif resource_type == "ebs" and terraform_type == "aws_ebs_volume":
        if after.get("size"):
            details.append(f"{after['size']} GiB {after.get('type', '')}".strip())
        if after.get("availability_zone"):
            details.append(f"in {after['availability_zone']}")
    elif resource_type == "ebs" and terraform_type == "aws_volume_attachment":
        details.append(f"attach as {after.get('device_name', 'configured device')}")
    elif resource_type == "s3":
        features = {
            "aws_s3_bucket": "bucket",
            "aws_s3_bucket_server_side_encryption_configuration": "encryption enabled",
            "aws_s3_bucket_public_access_block": "public access blocked",
            "aws_s3_bucket_versioning": "versioning configured",
            "aws_s3_bucket_lifecycle_configuration": "lifecycle policy configured",
        }
        if terraform_type in features and features[terraform_type] != "bucket":
            details.append(features[terraform_type])
    elif resource_type == "efs":
        if terraform_type == "aws_efs_file_system":
            details.append("encrypted" if after.get("encrypted") else "unencrypted")
            if after.get("performance_mode"):
                details.append(f"{after['performance_mode']} performance mode")
        elif terraform_type == "aws_efs_mount_target":
            details.append("mount targets configured")
    return details


def _friendly_type(terraform_type: str | None) -> str:
    return (terraform_type or "Terraform resource").replace("aws_", "").replace("_", " ").title()
