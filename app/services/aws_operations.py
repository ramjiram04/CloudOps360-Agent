from datetime import datetime, timedelta, timezone
from typing import Any
import re

import boto3
from botocore.exceptions import ClientError

from app.config import Settings


class AWSOperations:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.session = boto3.Session(
            region_name=settings.aws_region,
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=settings.aws_secret_access_key,
            aws_session_token=settings.aws_session_token,
        )

    def instance_type_inventory(self) -> dict[str, Any]:
        result = self.list_instances()
        instances = result["instances"]
        if not instances:
            return {"message": f"There are no EC2 instances to compare in {self.settings.aws_region}."}
        type_names = sorted({item["type"] for item in instances})
        response = self.session.client("ec2").describe_instance_types(InstanceTypes=type_names)
        specifications = {
            item["InstanceType"]: {
                "vcpus": item["VCpuInfo"]["DefaultVCpus"],
                "memory_mib": item["MemoryInfo"]["SizeInMiB"],
            }
            for item in response["InstanceTypes"]
        }
        return {
            "region": self.settings.aws_region,
            "instances": instances,
            "instance_type_specifications": specifications,
        }

    def list_instances(self, state: str | None = None) -> dict[str, Any]:
        filters = [{"Name": "instance-state-name", "Values": [state]}] if state else []
        response = self.session.client("ec2").describe_instances(Filters=filters)
        items = []
        for reservation in response["Reservations"]:
            for instance in reservation["Instances"]:
                tags = {tag["Key"]: tag["Value"] for tag in instance.get("Tags", [])}
                items.append({
                    "id": instance["InstanceId"], "name": tags.get("Name"),
                    "type": instance["InstanceType"], "state": instance["State"]["Name"],
                    "launched_at": instance["LaunchTime"].isoformat(),
                    "availability_zone": instance["Placement"]["AvailabilityZone"],
                })
        return {"region": self.settings.aws_region, "count": len(items), "instances": items}

    def instances_launched_today(self) -> dict[str, Any]:
        start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        result = self.list_instances()
        result["instances"] = [i for i in result["instances"] if datetime.fromisoformat(i["launched_at"]) >= start]
        result["count"] = len(result["instances"])
        return result

    def instances_missing_tags(self) -> dict[str, Any]:
        response = self.session.client("ec2").describe_instances()
        required = {"Name", "ManagedBy", "Environment", "Owner"}
        items = []
        for reservation in response["Reservations"]:
            for instance in reservation["Instances"]:
                keys = {tag["Key"] for tag in instance.get("Tags", [])}
                missing = sorted(required - keys)
                if missing:
                    items.append({"id": instance["InstanceId"], "missing_tags": missing})
        return {"count": len(items), "instances": items, "required_tags": sorted(required)}

    def highest_cpu_instance(self) -> dict[str, Any]:
        instances = self.list_instances("running")["instances"]
        if not instances:
            return {"message": "No running EC2 instances found."}
        end = datetime.now(timezone.utc)
        cloudwatch = self.session.client("cloudwatch")
        values = []
        for instance in instances:
            metrics = cloudwatch.get_metric_statistics(
                Namespace="AWS/EC2", MetricName="CPUUtilization",
                Dimensions=[{"Name": "InstanceId", "Value": instance["id"]}],
                StartTime=end - timedelta(hours=1), EndTime=end, Period=300, Statistics=["Average"],
            )
            average = max((point["Average"] for point in metrics["Datapoints"]), default=0.0)
            values.append({**instance, "cpu_percent": round(average, 2)})
        return {"instance": max(values, key=lambda item: item["cpu_percent"]), "period": "last_hour"}

    def list_buckets(self) -> dict[str, Any]:
        buckets = self.session.client("s3").list_buckets().get("Buckets", [])
        return {"count": len(buckets), "buckets": [{"name": b["Name"], "created_at": b["CreationDate"].isoformat()} for b in buckets]}

    def public_buckets(self) -> dict[str, Any]:
        s3 = self.session.client("s3")
        public = []
        for bucket in self.list_buckets()["buckets"]:
            try:
                block = s3.get_public_access_block(Bucket=bucket["name"])["PublicAccessBlockConfiguration"]
                if not all(block.values()):
                    public.append(bucket["name"])
            except ClientError:
                public.append(bucket["name"])
        return {"count": len(public), "buckets": public}

    def unencrypted_buckets(self) -> dict[str, Any]:
        s3 = self.session.client("s3")
        missing = []
        for bucket in self.list_buckets()["buckets"]:
            try:
                s3.get_bucket_encryption(Bucket=bucket["name"])
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "ServerSideEncryptionConfigurationNotFoundError":
                    missing.append(bucket["name"])
                else:
                    raise
        return {"count": len(missing), "buckets": missing}

    def unattached_volumes(self) -> dict[str, Any]:
        volumes = self.session.client("ec2").describe_volumes(Filters=[{"Name": "status", "Values": ["available"]}])["Volumes"]
        return {"count": len(volumes), "volumes": [{"id": v["VolumeId"], "size_gib": v["Size"], "type": v["VolumeType"], "az": v["AvailabilityZone"]} for v in volumes]}

    def list_efs(self) -> dict[str, Any]:
        systems = self.session.client("efs").describe_file_systems().get("FileSystems", [])
        return {"count": len(systems), "file_systems": [{"id": f["FileSystemId"], "name": f.get("Name"), "size_bytes": f["SizeInBytes"]["Value"], "encrypted": f["Encrypted"]} for f in systems]}

    def inventory(self) -> dict[str, Any]:
        return {"account_id": self.settings.aws_account_id, "region": self.settings.aws_region, "ec2": self.list_instances(), "ebs_unattached": self.unattached_volumes(), "efs": self.list_efs(), "s3": self.list_buckets()}

    def diagnose_lambda_logs(self, function_name: str, lookback_hours: int = 24) -> dict[str, Any]:
        lookback_hours = min(max(lookback_hours, 1), 168)
        lambda_client = self.session.client("lambda")
        try:
            configuration = lambda_client.get_function_configuration(FunctionName=function_name)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                raise ValueError(f"Lambda function '{function_name}' was not found in {self.settings.aws_region}.") from exc
            raise
        log_group = configuration.get("LoggingConfig", {}).get("LogGroup") or f"/aws/lambda/{configuration['FunctionName']}"
        logs = self.cloudwatch_log_events(log_group, lookback_hours)
        return {
            "region": self.settings.aws_region,
            "function": {
                "name": configuration["FunctionName"],
                "arn": configuration.get("FunctionArn"),
                "runtime": configuration.get("Runtime"),
                "state": configuration.get("State"),
                "state_reason": configuration.get("StateReason"),
                "last_update_status": configuration.get("LastUpdateStatus"),
                "last_update_status_reason": configuration.get("LastUpdateStatusReason"),
                "memory_mb": configuration.get("MemorySize"),
                "timeout_seconds": configuration.get("Timeout"),
                "handler": configuration.get("Handler"),
                "role_arn": configuration.get("Role"),
                "architecture": configuration.get("Architectures", []),
            },
            "cloudwatch": logs,
        }

    def cloudwatch_log_events(self, log_group_name: str, lookback_hours: int = 24) -> dict[str, Any]:
        lookback_hours = min(max(lookback_hours, 1), 168)
        logs = self.session.client("logs")
        try:
            logs.describe_log_groups(logGroupNamePrefix=log_group_name, limit=50)
            response = logs.filter_log_events(
                logGroupName=log_group_name,
                startTime=int((datetime.now(timezone.utc) - timedelta(hours=lookback_hours)).timestamp() * 1000),
                limit=10000,
                interleaved=True,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return {
                    "log_group": log_group_name, "log_group_exists": False,
                    "lookback_hours": lookback_hours, "event_count": 0, "events": [],
                }
            raise
        events = sorted(response.get("events", []), key=lambda item: item.get("timestamp", 0))
        selected: list[dict] = []
        used_characters = 0
        for event in reversed(events):
            message = self._redact_log_message(event.get("message", "").strip())
            if not message:
                continue
            if selected and used_characters + len(message) > 80_000:
                break
            selected.append({
                "timestamp": datetime.fromtimestamp(event["timestamp"] / 1000, tz=timezone.utc).isoformat(),
                "log_stream": event.get("logStreamName"),
                "message": message[:12_000],
            })
            used_characters += len(message)
            if len(selected) >= 400:
                break
        selected.reverse()
        return {
            "log_group": log_group_name, "log_group_exists": True,
            "lookback_hours": lookback_hours, "event_count": len(events),
            "events_returned": len(selected), "events": selected,
            "results_truncated": bool(response.get("nextToken")) or len(selected) < len(events),
        }

    @staticmethod
    def _redact_log_message(message: str) -> str:
        patterns = (
            (r"AKIA[0-9A-Z]{16}", "[REDACTED_AWS_ACCESS_KEY]"),
            (r"(?i)(authorization\s*[:=]\s*(?:bearer\s+)?)[^\s,;]+", r"\1[REDACTED]"),
            (r"(?i)((?:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*)[^\s,;]+", r"\1[REDACTED]"),
        )
        for pattern, replacement in patterns:
            message = re.sub(pattern, replacement, message)
        return message

    def account_cost_and_utilization(self, lookback_days: int = 14, include_all_resources: bool = False) -> dict[str, Any]:
        lookback_days = min(max(lookback_days, 7), 90)
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=lookback_days)
        cost_summary = self._cost_explorer_summary(start, now)
        ec2_summary = self._ec2_utilization(start, now)
        ebs_summary = self._ebs_utilization(start, now)
        efs = self.list_efs()
        opportunities: list[dict[str, Any]] = []
        for instance in ec2_summary:
            if instance["utilization"] in {"stopped", "low"}:
                opportunities.append({
                    "resource_type": "EC2", "resource_id": instance["id"],
                    "name": instance.get("name"), "signal": instance["utilization"],
                    "evidence": f"state={instance['state']}, average_cpu={instance.get('average_cpu_percent')}",
                    "suggestion": "Review whether this instance can be stopped, scheduled, downsized, or terminated after confirming ownership and workload requirements.",
                })
        for volume in ebs_summary:
            if volume["utilization"] in {"unattached", "low"}:
                opportunities.append({
                    "resource_type": "EBS", "resource_id": volume["id"],
                    "name": volume.get("name"), "signal": volume["utilization"],
                    "evidence": f"state={volume['state']}, size={volume['size_gib']} GiB, operations={volume.get('io_operations')}",
                    "suggestion": "Review attachment and retention requirements; snapshot important data before deleting or reducing provisioned storage.",
                })
        if include_all_resources:
            resource_utilization: dict[str, Any] = {"ec2": ec2_summary, "ebs": ebs_summary, "efs": efs["file_systems"]}
            reported_opportunities = opportunities
        else:
            ec2_counts = self._utilization_counts(ec2_summary)
            ebs_counts = self._utilization_counts(ebs_summary)
            ec2_highlights = sorted(
                (item for item in ec2_summary if item["utilization"] in {"high", "low"}),
                key=lambda item: (item["utilization"] != "high", -(item.get("peak_cpu_percent") or 0)),
            )[:4]
            ebs_highlights = [item for item in ebs_summary if item["utilization"] in {"unattached", "low"}][:3]
            resource_utilization = {
                "summary": {
                    "ec2_total": len(ec2_summary), "ec2_by_utilization": ec2_counts,
                    "ebs_total": len(ebs_summary), "ebs_by_utilization": ebs_counts,
                    "efs_total": len(efs["file_systems"]),
                },
                "highlights": {"ec2": ec2_highlights, "ebs": ebs_highlights},
                "full_inventory_included": False,
            }
            stopped_count = ec2_counts.get("stopped", 0)
            reported_opportunities = []
            if stopped_count:
                reported_opportunities.append({
                    "resource_type": "EC2", "resource_id": f"{stopped_count} stopped instances",
                    "signal": "stopped", "evidence": "Compute is stopped, but attached EBS storage can continue to incur charges.",
                    "suggestion": "Review the stopped fleet as a group; retain only required recovery storage and confirm ownership before cleanup.",
                })
            reported_opportunities.extend(
                item for item in opportunities
                if item["signal"] in {"low", "unattached"}
            )
            reported_opportunities = reported_opportunities[:5]
        return {
            "account_id": self.settings.aws_account_id,
            "region": self.settings.aws_region,
            "analysis_period": {"start": start.date().isoformat(), "end": now.date().isoformat(), "days": lookback_days},
            "cost_explorer": cost_summary,
            "resource_utilization": resource_utilization,
            "optimization_opportunities": reported_opportunities,
            "methodology": {
                "ec2_low": "running with average CPU below 10% during the analysis period",
                "ec2_high": "average CPU at least 60% or peak CPU at least 80%",
                "ebs_low": "attached volume with fewer than 100 read/write operations during the analysis period",
                "cost_scope": "Actual unblended service cost from AWS Cost Explorer; resource utilization is a separate CloudWatch signal and not an exact per-resource bill.",
            },
        }

    @staticmethod
    def _utilization_counts(resources: list[dict[str, Any]]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for resource in resources:
            label = resource["utilization"]
            counts[label] = counts.get(label, 0) + 1
        return counts

    def _cost_explorer_summary(self, start: datetime, end: datetime) -> dict[str, Any]:
        try:
            response = self.session.client("ce", region_name="us-east-1").get_cost_and_usage(
                TimePeriod={"Start": start.date().isoformat(), "End": end.date().isoformat()},
                Granularity="DAILY", Metrics=["UnblendedCost"],
                GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
            )
        except ClientError as exc:
            return {"available": False, "error": exc.response.get("Error", {}).get("Message", str(exc))}
        services: dict[str, float] = {}
        currency = "USD"
        for period in response.get("ResultsByTime", []):
            for group in period.get("Groups", []):
                metric = group.get("Metrics", {}).get("UnblendedCost", {})
                service = group.get("Keys", ["Unknown"])[0]
                services[service] = services.get(service, 0.0) + float(metric.get("Amount", 0))
                currency = metric.get("Unit", currency)
        ranked = [
            {"service": service, "cost": round(cost, 4), "currency": currency}
            for service, cost in sorted(services.items(), key=lambda item: item[1], reverse=True)
            if abs(cost) >= 0.0001
        ]
        return {
            "available": True, "total_unblended_cost": round(sum(services.values()), 4),
            "currency": currency, "services": ranked, "estimated": bool(response.get("ResultsByTime") and response["ResultsByTime"][-1].get("Estimated")),
        }

    def _ec2_utilization(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        instances = [
            item for item in self.list_instances()["instances"]
            if item["state"] not in {"terminated", "shutting-down"}
        ]
        cloudwatch = self.session.client("cloudwatch")
        result: list[dict[str, Any]] = []
        for instance in instances:
            points = []
            if instance["state"] == "running":
                metrics = cloudwatch.get_metric_statistics(
                    Namespace="AWS/EC2", MetricName="CPUUtilization",
                    Dimensions=[{"Name": "InstanceId", "Value": instance["id"]}],
                    StartTime=start, EndTime=end, Period=3600, Statistics=["Average", "Maximum"],
                )
                points = metrics.get("Datapoints", [])
            average = round(sum(point["Average"] for point in points) / len(points), 2) if points else None
            peak = round(max((point["Maximum"] for point in points), default=0.0), 2) if points else None
            if instance["state"] == "stopped":
                utilization = "stopped"
            elif average is None:
                utilization = "no_data"
            elif average >= 60 or (peak or 0) >= 80:
                utilization = "high"
            elif average < 10:
                utilization = "low"
            else:
                utilization = "normal"
            result.append({
                **instance, "average_cpu_percent": average, "peak_cpu_percent": peak,
                "metric_samples": len(points), "utilization": utilization,
            })
        return result

    def _ebs_utilization(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        ec2 = self.session.client("ec2")
        volumes = ec2.describe_volumes().get("Volumes", [])
        cloudwatch = self.session.client("cloudwatch")
        result: list[dict[str, Any]] = []
        for volume in volumes:
            total_operations = 0.0
            if volume["State"] == "in-use":
                for metric_name in ("VolumeReadOps", "VolumeWriteOps"):
                    metrics = cloudwatch.get_metric_statistics(
                        Namespace="AWS/EBS", MetricName=metric_name,
                        Dimensions=[{"Name": "VolumeId", "Value": volume["VolumeId"]}],
                        StartTime=start, EndTime=end, Period=86400, Statistics=["Sum"],
                    )
                    total_operations += sum(point["Sum"] for point in metrics.get("Datapoints", []))
            if volume["State"] == "available" or not volume.get("Attachments"):
                utilization = "unattached"
            elif total_operations < 100:
                utilization = "low"
            else:
                utilization = "active"
            tags = {tag["Key"]: tag["Value"] for tag in volume.get("Tags", [])}
            result.append({
                "id": volume["VolumeId"], "name": tags.get("Name"), "state": volume["State"],
                "size_gib": volume["Size"], "volume_type": volume["VolumeType"],
                "availability_zone": volume["AvailabilityZone"],
                "attached_instance_ids": [item["InstanceId"] for item in volume.get("Attachments", [])],
                "io_operations": round(total_operations), "utilization": utilization,
            })
        return result
