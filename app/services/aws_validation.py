import ipaddress
import re

import boto3
from botocore.exceptions import ClientError

from app.config import Settings
from app.schemas import ProvisioningRequest


class AWSProvisioningValidator:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.session = boto3.Session(
            region_name=settings.aws_region,
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=settings.aws_secret_access_key,
            aws_session_token=settings.aws_session_token,
        )

    def validate(self, request: ProvisioningRequest) -> list[str]:
        errors: list[str] = []
        account = self.session.client("sts").get_caller_identity()["Account"]
        if account != self.settings.aws_account_id:
            return [f"AWS credentials belong to account {account}, not configured account {self.settings.aws_account_id}."]

        ec2 = self.session.client("ec2")
        existing_names = self._existing_regional_names(ec2, request)
        errors.extend(self._duplicate_name_errors(request, existing_names))

        valid_types = set()
        if request.ec2:
            response = ec2.describe_instance_types(InstanceTypes=sorted({item.instance_type for item in request.ec2}))
            valid_types = {item["InstanceType"] for item in response["InstanceTypes"]}
        for instance in request.ec2:
            if instance.instance_type not in valid_types:
                errors.append(f"EC2 {instance.name}: instance type {instance.instance_type} is unavailable in {self.settings.aws_region}.")

        minimum_root = self._minimum_root_size(ec2)
        for instance in request.ec2:
            if instance.root_volume_size < minimum_root:
                errors.append(f"EC2 {instance.name}: root volume must be at least {minimum_root} GiB for AMI {self.settings.aws_ami_id}.")

        s3 = self.session.client("s3")
        requested_bucket_names: set[str] = set()
        for bucket in request.s3:
            name = bucket.bucket_name.lower()
            convention_error = self._s3_name_error(name)
            if convention_error:
                suggestions = self._available_s3_suggestions(s3, name)
                errors.append(
                    f"S3 bucket name '{bucket.bucket_name}' is invalid: {convention_error} "
                    f"Try one of these available names: {', '.join(suggestions)}."
                )
            elif name in requested_bucket_names:
                suggestions = self._available_s3_suggestions(s3, name)
                errors.append(
                    f"S3 bucket name '{bucket.bucket_name}' is repeated in this request. "
                    f"Try one of these available names: {', '.join(suggestions)}."
                )
            elif not self._s3_name_available(s3, name):
                suggestions = self._available_s3_suggestions(s3, name)
                errors.append(
                    f"S3 bucket name '{bucket.bucket_name}' is already in use globally. "
                    f"Please choose a different name, such as: {', '.join(suggestions)}."
                )
            requested_bucket_names.add(name)
        return errors

    def _existing_regional_names(self, ec2, request: ProvisioningRequest) -> dict[str, set[str]]:
        names: dict[str, set[str]] = {"EC2": set(), "EBS": set(), "EFS": set()}
        if request.ec2:
            paginator = ec2.get_paginator("describe_instances")
            for page in paginator.paginate(Filters=[{"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]}]):
                for reservation in page.get("Reservations", []):
                    for instance in reservation.get("Instances", []):
                        self._add_name_tag(names["EC2"], instance.get("Tags", []))
        if request.ebs:
            paginator = ec2.get_paginator("describe_volumes")
            for page in paginator.paginate():
                for volume in page.get("Volumes", []):
                    self._add_name_tag(names["EBS"], volume.get("Tags", []))
        if request.efs:
            efs = self.session.client("efs")
            paginator = efs.get_paginator("describe_file_systems")
            for page in paginator.paginate():
                for filesystem in page.get("FileSystems", []):
                    if filesystem.get("Name"):
                        names["EFS"].add(filesystem["Name"].casefold())
                    self._add_name_tag(names["EFS"], filesystem.get("Tags", []))
        return names

    @staticmethod
    def _add_name_tag(target: set[str], tags: list[dict]) -> None:
        for tag in tags:
            if tag.get("Key") == "Name" and tag.get("Value"):
                target.add(tag["Value"].casefold())

    def _duplicate_name_errors(self, request: ProvisioningRequest, existing: dict[str, set[str]]) -> list[str]:
        errors: list[str] = []
        resources = {
            "EC2": [item.name for item in request.ec2],
            "EBS": [item.name for item in request.ebs],
            "EFS": [item.name for item in request.efs],
        }
        for resource_type, requested_names in resources.items():
            seen: set[str] = set()
            unavailable = set(existing[resource_type])
            for name in requested_names:
                normalized = name.casefold()
                if normalized in unavailable or normalized in seen:
                    suggestions = self._name_suggestions(name, unavailable | seen)
                    location = "your AWS account" if normalized in unavailable else "this request"
                    errors.append(
                        f"{resource_type} name '{name}' is already used in {location}. "
                        f"Please provide a different name, such as: {', '.join(suggestions)}."
                    )
                seen.add(normalized)
        return errors

    @staticmethod
    def _name_suggestions(name: str, unavailable: set[str]) -> list[str]:
        suggestions: list[str] = []
        for suffix in range(2, 100):
            candidate = f"{name}-{suffix}"
            if candidate.casefold() not in unavailable:
                suggestions.append(candidate)
            if len(suggestions) == 3:
                break
        return suggestions

    @staticmethod
    def _s3_name_error(name: str) -> str | None:
        if not 3 <= len(name) <= 63:
            return "it must contain between 3 and 63 characters."
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*[a-z0-9]", name):
            return "use only lowercase letters, numbers, periods, and hyphens, beginning and ending with a letter or number."
        if ".." in name:
            return "adjacent periods are not permitted."
        try:
            ipaddress.ip_address(name)
            return "it must not be formatted as an IP address."
        except ValueError:
            pass
        if name.startswith(("xn--", "sthree-", "amzn_s3_demo_")):
            return "it uses an AWS-reserved prefix."
        if name.endswith(("-s3alias", "--ol-s3", ".mrap", "--x-s3", "--table-s3")):
            return "it uses an AWS-reserved suffix."
        return None

    @staticmethod
    def _s3_name_available(s3, name: str) -> bool:
        try:
            s3.head_bucket(Bucket=name)
            return False
        except ClientError as exc:
            return exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404

    def _available_s3_suggestions(self, s3, requested_name: str) -> list[str]:
        base = re.sub(r"[^a-z0-9-]+", "-", requested_name.lower()).strip("-") or "cloud360-resource"
        base = base[:45].rstrip("-")
        candidates = [
            f"{base}-{self.settings.aws_account_id}",
            f"{base}-{self.settings.aws_region}-{self.settings.aws_account_id[-4:]}",
        ]
        candidates.extend(f"{base}-{self.settings.aws_account_id[-6:]}-{number}" for number in range(2, 20))
        available: list[str] = []
        for candidate in candidates:
            candidate = candidate[:63].rstrip("-")
            if not self._s3_name_error(candidate) and self._s3_name_available(s3, candidate):
                available.append(candidate)
            if len(available) == 3:
                break
        return available or [f"{base}-{self.settings.aws_account_id}"]

    def _minimum_root_size(self, ec2) -> int:
        images = ec2.describe_images(ImageIds=[self.settings.aws_ami_id]).get("Images", [])
        if not images:
            raise ValueError(f"Configured AMI {self.settings.aws_ami_id} was not found")
        image = images[0]
        root_name = image.get("RootDeviceName")
        for mapping in image.get("BlockDeviceMappings", []):
            if mapping.get("DeviceName") == root_name:
                return int(mapping.get("Ebs", {}).get("VolumeSize", 8))
        return 8
