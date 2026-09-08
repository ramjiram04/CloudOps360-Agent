import json
from decimal import Decimal

import boto3

from app.config import Settings
from app.schemas import ProvisioningRequest


class PreliminaryCostEstimator:
    """AWS public-price estimate for fixed EC2 compute and gp3 storage only."""

    LOCATION = "US East (N. Virginia)"

    def __init__(self, settings: Settings):
        self.pricing = boto3.client(
            "pricing",
            region_name="us-east-1",
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=settings.aws_secret_access_key,
            aws_session_token=settings.aws_session_token,
        )

    def estimate(self, request: ProvisioningRequest) -> dict:
        monthly = Decimal("0")
        line_items = []
        for instance in request.ec2:
            hourly = self._ec2_hourly(instance.instance_type)
            compute = hourly * Decimal("730")
            storage = self._gp3_gb_month() * instance.root_volume_size
            monthly += compute + storage
            line_items.append({"resource": instance.name, "compute_monthly_usd": str(compute.quantize(Decimal('0.01'))), "root_storage_monthly_usd": str(storage.quantize(Decimal('0.01')))})
        gp3_rate = self._gp3_gb_month()
        for volume in request.ebs:
            amount = gp3_rate * volume.size
            monthly += amount
            line_items.append({"resource": volume.name, "storage_monthly_usd": str(amount.quantize(Decimal('0.01')))})
        return {
            "estimated_monthly_cost_usd": str(monthly.quantize(Decimal("0.01"))),
            "line_items": line_items,
            "status": "preliminary",
            "excludes": ["data transfer", "taxes", "usage-based S3 charges", "usage-based EFS storage", "Free Tier credits"],
            "message": "Cloud360 will recalculate the approval estimate from the final Jenkins Terraform plan.",
        }

    def estimate_plan(self, plan: dict) -> dict:
        monthly = Decimal("0")
        line_items: list[dict] = []
        usage_based: set[str] = set()
        gp3_rate: Decimal | None = None
        for resource in plan.get("resource_changes", []):
            actions = resource.get("change", {}).get("actions", [])
            if "create" not in actions:
                continue
            resource_type = resource.get("type")
            after = resource.get("change", {}).get("after") or {}
            address = resource.get("address", resource.get("name", "unknown"))
            if resource_type == "aws_instance":
                instance_type = after.get("instance_type")
                if instance_type:
                    compute = self._ec2_hourly(instance_type) * Decimal("730")
                    monthly += compute
                    line_items.append({"resource": address, "component": f"EC2 {instance_type}", "monthly_usd": str(compute.quantize(Decimal('0.01')))})
                root_blocks = after.get("root_block_device") or []
                for block in root_blocks:
                    if block.get("volume_type", "gp3") == "gp3" and block.get("volume_size"):
                        gp3_rate = gp3_rate or self._gp3_gb_month()
                        storage = gp3_rate * Decimal(str(block["volume_size"]))
                        monthly += storage
                        line_items.append({"resource": address, "component": f"gp3 root volume ({block['volume_size']} GiB)", "monthly_usd": str(storage.quantize(Decimal('0.01')))})
            elif resource_type == "aws_ebs_volume":
                if after.get("type", "gp3") == "gp3" and after.get("size"):
                    gp3_rate = gp3_rate or self._gp3_gb_month()
                    storage = gp3_rate * Decimal(str(after["size"]))
                    monthly += storage
                    line_items.append({"resource": address, "component": f"gp3 EBS volume ({after['size']} GiB)", "monthly_usd": str(storage.quantize(Decimal('0.01')))})
            elif resource_type.startswith("aws_s3_"):
                usage_based.add("S3 storage, requests, retrieval, and transfer")
            elif resource_type.startswith("aws_efs_"):
                usage_based.add("EFS stored data, access class, throughput, and transfer")
        return {
            "estimated_monthly_cost_usd": str(monthly.quantize(Decimal("0.01"))),
            "line_items": line_items,
            "status": "plan_based_approximation",
            "usage_based_costs_not_priced": sorted(usage_based),
            "assumptions": ["730 compute hours per month", "Linux on-demand shared tenancy", "public us-east-1 prices"],
            "excludes": ["data transfer", "taxes", "Free Tier credits", "variable usage not present in the Terraform plan"],
        }

    def _ec2_hourly(self, instance_type: str) -> Decimal:
        products = self.pricing.get_products(ServiceCode="AmazonEC2", Filters=[
            {"Type": "TERM_MATCH", "Field": "instanceType", "Value": instance_type},
            {"Type": "TERM_MATCH", "Field": "location", "Value": self.LOCATION},
            {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": "Linux"},
            {"Type": "TERM_MATCH", "Field": "tenancy", "Value": "Shared"},
            {"Type": "TERM_MATCH", "Field": "preInstalledSw", "Value": "NA"},
            {"Type": "TERM_MATCH", "Field": "capacitystatus", "Value": "Used"},
        ], MaxResults=100)["PriceList"]
        for raw in products:
            product = json.loads(raw)
            for term in product.get("terms", {}).get("OnDemand", {}).values():
                for dimension in term.get("priceDimensions", {}).values():
                    if dimension.get("unit") == "Hrs":
                        return Decimal(dimension["pricePerUnit"]["USD"])
        raise ValueError(f"No Linux on-demand price found for {instance_type} in us-east-1")

    def _gp3_gb_month(self) -> Decimal:
        products = self.pricing.get_products(ServiceCode="AmazonEC2", Filters=[
            {"Type": "TERM_MATCH", "Field": "location", "Value": self.LOCATION},
            {"Type": "TERM_MATCH", "Field": "volumeApiName", "Value": "gp3"},
        ], MaxResults=100)["PriceList"]
        for raw in products:
            product = json.loads(raw)
            for term in product.get("terms", {}).get("OnDemand", {}).values():
                for dimension in term.get("priceDimensions", {}).values():
                    if dimension.get("unit") == "GB-Mo" and "storage" in dimension.get("description", "").lower():
                        return Decimal(dimension["pricePerUnit"]["USD"])
        raise ValueError("No gp3 storage price found for us-east-1")
