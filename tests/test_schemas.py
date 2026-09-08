import pytest
from decimal import Decimal
from types import SimpleNamespace
from pydantic import ValidationError
from langchain_core.messages import AIMessage

from app.schemas import IntentResult, ProvisioningRequest
from app.aws_agent import AWSReadOnlyAgent
from app.services import aws_tools
from app.services.aws_operations import AWSOperations
from app.services.aws_tools import AWS_READ_ONLY_TOOLS, _run_aws_cli_read_only
from app.services.github_service import GitHubService
from app.services.plan_summary import summarize_plan
from app.services.preliminary_cost import PreliminaryCostEstimator
from app.services.aws_validation import AWSProvisioningValidator
from app.services.ec2_operations import EC2OperationsService
from app.services.ec2_troubleshooting import EC2TroubleshootingService
from app.main import _confirmation_decision


def test_ec2_and_attached_ebs_request_is_valid():
    request = ProvisioningRequest.model_validate({
        "ec2": [{"name": "web", "instance_type": "t3.micro", "root_volume_size": 20}],
        "ebs": [{"name": "web-data", "size": 20, "instance_name": "web", "device_name": "/dev/sdf"}],
    })
    assert request.ebs[0].instance_name == "web"


def test_ebs_must_reference_requested_ec2():
    with pytest.raises(ValidationError):
        ProvisioningRequest.model_validate({"ebs": [{"name": "data", "size": 20, "instance_name": "missing"}]})


def test_partial_provisioning_intent_accepts_missing_fields():
    intent = IntentResult.model_validate({
        "intent": "provision",
        "resources": {"ec2": [{"root_volume_size": 20}], "ebs": [{"size": 20}]},
        "missing_fields": ["EC2 name", "instance type", "EBS name", "target EC2"],
    })
    assert intent.resources.ec2[0].name is None


def test_append_only_rejects_duplicate_identifiers():
    with pytest.raises(ValueError):
        GitHubService._append_only([{"name": "web"}], [{"name": "web"}], "ec2")


def test_github_mcp_text_response_extracts_pr_identity():
    number, url = GitHubService._pr_identity({"text": "Pull request created successfully: https://github.com/example/repo/pull/42"})
    assert number == 42
    assert url == "https://github.com/example/repo/pull/42"


def test_aws_tool_registry_is_read_only():
    names = {item.name for item in AWS_READ_ONLY_TOOLS}
    assert "get_ec2_instances" in names
    assert "compare_deployed_ec2_instance_types" in names
    assert "run_aws_cli_read_only" in names
    assert "diagnose_lambda_cloudwatch_logs" in names
    assert "inspect_cloudwatch_log_group" in names
    assert "analyze_account_cost_and_utilization" in names
    assert not any(word in name for name in names for word in ("create", "delete", "terminate", "update", "apply"))


def test_aws_cli_read_only_gateway_uses_configured_credentials(monkeypatch):
    settings = SimpleNamespace(
        aws_access_key_id="access", aws_secret_access_key="secret",
        aws_session_token="session", aws_region="us-east-1",
    )
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        return SimpleNamespace(returncode=0, stdout='{"Volumes": []}', stderr="")

    monkeypatch.setattr(aws_tools, "get_settings", lambda: settings)
    monkeypatch.setattr(aws_tools.shutil, "which", lambda _: "aws.exe")
    monkeypatch.setattr(aws_tools.subprocess, "run", fake_run)

    result = _run_aws_cli_read_only("ec2", "describe-volumes")

    assert result == '{"Volumes": []}'
    assert captured["command"] == [
        "aws.exe", "ec2", "describe-volumes", "--region", "us-east-1",
        "--output", "json", "--no-cli-pager",
    ]
    assert captured["shell"] is False
    assert captured["env"]["AWS_ACCESS_KEY_ID"] == "access"
    assert captured["env"]["AWS_SECRET_ACCESS_KEY"] == "secret"


@pytest.mark.parametrize(("service", "operation", "arguments"), [
    ("ec2", "terminate-instances", []),
    ("secretsmanager", "get-secret-value", []),
    ("ec2", "describe-instances", ["--endpoint-url", "http://localhost"]),
    ("ec2", "describe-instances", ["--filters", "file://query.json"]),
])
def test_aws_cli_gateway_rejects_unsafe_requests(service, operation, arguments):
    with pytest.raises(ValueError):
        _run_aws_cli_read_only(service, operation, arguments)


def test_duplicate_resource_names_include_unused_suggestions():
    validator = AWSProvisioningValidator.__new__(AWSProvisioningValidator)
    request = ProvisioningRequest.model_validate({
        "ec2": [{"name": "web", "instance_type": "t3.micro", "root_volume_size": 20}],
    })
    errors = validator._duplicate_name_errors(request, {"EC2": {"web", "web-2"}, "EBS": set(), "EFS": set()})
    assert "EC2 name 'web' is already used" in errors[0]
    assert "web-3" in errors[0]


@pytest.mark.parametrize("name", [
    "UPPERCASE", "ab", "192.168.1.1", "bucket..name", "xn--reserved", "bucket-s3alias",
])
def test_s3_reserved_or_invalid_names_are_rejected(name):
    assert AWSProvisioningValidator._s3_name_error(name)


def test_valid_s3_name_passes_convention_check():
    assert AWSProvisioningValidator._s3_name_error("company-app-backup-351885858125") is None


def test_ec2_operation_intent_schema():
    intent = IntentResult.model_validate({
        "intent": "ec2_operation", "ec2_operation": "restart", "ec2_name": "web-server",
    })
    assert intent.ec2_operation == "restart"
    assert intent.ec2_name == "web-server"


def test_ec2_operation_resolves_exact_name_and_executes_allowlisted_cli(monkeypatch):
    service = EC2OperationsService(SimpleNamespace(aws_region="us-east-1"))
    calls = []

    def fake_run(operation, arguments):
        calls.append((operation, arguments))
        if operation == "describe-instances":
            return {"Reservations": [{"Instances": [{
                "InstanceId": "i-0123456789abcdef0",
                "InstanceType": "t3.micro",
                "State": {"Name": "running"},
                "Placement": {"AvailabilityZone": "us-east-1a"},
                "Tags": [{"Key": "Name", "Value": "Web-Server"}],
            }]}]}
        return {}

    monkeypatch.setattr(service, "_run", fake_run)
    target = service.resolve_name("web-server")
    service.validate_action("restart", target)
    result = service.execute("restart", target["instance_id"])

    assert target["name"] == "Web-Server"
    assert result["action"] == "restart"
    assert calls[-1] == ("reboot-instances", ["--instance-ids", "i-0123456789abcdef0"])


def test_ec2_operation_rejects_invalid_state_and_action():
    target = {"name": "web", "state": "stopped"}
    with pytest.raises(ValueError, match="only a running instance"):
        EC2OperationsService.validate_action("restart", target)
    service = EC2OperationsService(SimpleNamespace(aws_region="us-east-1"))
    with pytest.raises(ValueError, match="Unsupported"):
        service.execute("terminate", "i-0123456789abcdef0")


@pytest.mark.parametrize(("message", "expected"), [
    ("Yes, please", True), ("go ahead", True), ("cancel", False), ("show details", None),
])
def test_ec2_operation_confirmation_is_deterministic(message, expected):
    assert _confirmation_decision(message) is expected


def test_ec2_ssh_troubleshooting_stopped_instance_requires_start(monkeypatch):
    service = EC2TroubleshootingService.__new__(EC2TroubleshootingService)
    service.settings = SimpleNamespace(aws_region="us-east-1")
    monkeypatch.setattr(EC2OperationsService, "resolve_name", lambda self, name: {
        "name": name, "instance_id": "i-0123456789abcdef0", "state": "stopped",
        "instance_type": "t3.micro", "availability_zone": "us-east-1a",
        "private_ip": "10.0.0.10", "public_ip": None,
    })
    result = service.diagnose_ssh("web")
    assert result["required_action"] == "start"
    assert result["checks"][0]["status"] == "failed"


def test_ec2_ssh_troubleshooting_detects_inactive_ssh(monkeypatch):
    service = EC2TroubleshootingService.__new__(EC2TroubleshootingService)
    service.settings = SimpleNamespace(aws_region="us-east-1")
    monkeypatch.setattr(EC2OperationsService, "resolve_name", lambda self, name: {
        "name": name, "instance_id": "i-0123456789abcdef0", "state": "running",
        "instance_type": "t3.micro", "availability_zone": "us-east-1a",
        "private_ip": "10.0.0.10", "public_ip": "203.0.113.10",
    })
    monkeypatch.setattr(service, "_instance", lambda _: {})
    monkeypatch.setattr(service, "_status_checks", lambda _: {"passed": 3, "total": 3, "all_passed": True, "checks": {}})
    monkeypatch.setattr(service, "_security_group_check", lambda _: {"port_22_allowed": True, "summary": "TCP 22 allowed", "rules": []})
    monkeypatch.setattr(service, "_ssm_status", lambda _: {"online": True, "ping_status": "Online"})
    monkeypatch.setattr(service, "_ssh_service_status", lambda _: {"active": False, "service_status": "inactive", "command_status": "Success"})
    result = service.diagnose_ssh("web")
    assert result["required_action"] == "start_ssh"
    assert result["checks"][-1]["details"] == "inactive"


def test_aws_agent_executes_selected_tool_and_returns_analysis():
    class FakeModel:
        def __init__(self):
            self.calls = 0

        def invoke(self, _):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(content="", tool_calls=[{
                    "name": "get_ec2_instances", "args": {"state": "running"}, "id": "call-1", "type": "tool_call",
                }])
            return AIMessage(content="You have 2 running EC2 instances.")

    class FakeTool:
        def invoke(self, args):
            assert args == {"state": "running"}
            return '{"count": 2, "instances": []}'

    agent = AWSReadOnlyAgent.__new__(AWSReadOnlyAgent)
    agent.model = FakeModel()
    agent.tools = {"get_ec2_instances": FakeTool()}
    answer, tools_used = agent.answer([{"role": "user", "content": "How many EC2 instances are running?"}])
    assert answer == "You have 2 running EC2 instances."
    assert tools_used == ["get_ec2_instances"]


def test_lambda_diagnostic_combines_configuration_and_cloudwatch(monkeypatch):
    class FakeLambda:
        def get_function_configuration(self, FunctionName):
            assert FunctionName == "orders"
            return {
                "FunctionName": "orders", "FunctionArn": "arn:lambda:orders",
                "Runtime": "python3.13", "State": "Active", "LastUpdateStatus": "Successful",
                "MemorySize": 128, "Timeout": 3, "Handler": "handler.main",
                "Role": "arn:role:lambda", "Architectures": ["x86_64"],
            }

    class FakeSession:
        def client(self, service):
            assert service == "lambda"
            return FakeLambda()

    operations = AWSOperations.__new__(AWSOperations)
    operations.settings = SimpleNamespace(aws_region="us-east-1")
    operations.session = FakeSession()
    monkeypatch.setattr(operations, "cloudwatch_log_events", lambda group, hours: {
        "log_group": group, "event_count": 1,
        "events": [{"message": "Task timed out after 3.00 seconds"}],
    })

    result = operations.diagnose_lambda_logs("orders", 24)

    assert result["function"]["timeout_seconds"] == 3
    assert result["cloudwatch"]["log_group"] == "/aws/lambda/orders"
    assert "timed out" in result["cloudwatch"]["events"][0]["message"]


def test_cloudwatch_log_redaction_masks_common_secrets():
    message = "password=hunter2 Authorization: Bearer abc123 api_key=xyz AKIAABCDEFGHIJKLMNOP"
    redacted = AWSOperations._redact_log_message(message)
    assert "hunter2" not in redacted
    assert "abc123" not in redacted
    assert "xyz" not in redacted
    assert "AKIAABCDEFGHIJKLMNOP" not in redacted


def test_cost_explorer_services_are_aggregated_and_ranked():
    class FakeCostExplorer:
        def get_cost_and_usage(self, **kwargs):
            assert kwargs["Granularity"] == "DAILY"
            return {"ResultsByTime": [
                {"Estimated": False, "Groups": [
                    {"Keys": ["Amazon EC2"], "Metrics": {"UnblendedCost": {"Amount": "4.25", "Unit": "USD"}}},
                    {"Keys": ["Amazon S3"], "Metrics": {"UnblendedCost": {"Amount": "1.00", "Unit": "USD"}}},
                ]},
                {"Estimated": True, "Groups": [
                    {"Keys": ["Amazon EC2"], "Metrics": {"UnblendedCost": {"Amount": "3.75", "Unit": "USD"}}},
                ]},
            ]}

    class FakeSession:
        def client(self, service, **kwargs):
            assert service == "ce"
            return FakeCostExplorer()

    operations = AWSOperations.__new__(AWSOperations)
    operations.session = FakeSession()
    end = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    result = operations._cost_explorer_summary(end - __import__("datetime").timedelta(days=7), end)
    assert result["total_unblended_cost"] == 9.0
    assert result["services"][0]["service"] == "Amazon EC2"
    assert result["services"][0]["cost"] == 8.0
    assert result["estimated"] is True


def test_ec2_utilization_classifies_high_low_and_stopped(monkeypatch):
    class FakeCloudWatch:
        def get_metric_statistics(self, **kwargs):
            instance_id = kwargs["Dimensions"][0]["Value"]
            if instance_id == "i-high":
                return {"Datapoints": [{"Average": 65.0, "Maximum": 90.0}]}
            return {"Datapoints": [{"Average": 3.0, "Maximum": 8.0}]}

    class FakeSession:
        def client(self, service):
            assert service == "cloudwatch"
            return FakeCloudWatch()

    operations = AWSOperations.__new__(AWSOperations)
    operations.session = FakeSession()
    monkeypatch.setattr(operations, "list_instances", lambda: {"instances": [
        {"id": "i-high", "name": "busy", "state": "running", "type": "t3.micro", "launched_at": "now", "availability_zone": "us-east-1a"},
        {"id": "i-low", "name": "idle", "state": "running", "type": "t3.micro", "launched_at": "now", "availability_zone": "us-east-1a"},
        {"id": "i-stop", "name": "off", "state": "stopped", "type": "t3.micro", "launched_at": "now", "availability_zone": "us-east-1a"},
    ]})
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    result = operations._ec2_utilization(now - __import__("datetime").timedelta(days=7), now)
    assert {item["name"]: item["utilization"] for item in result} == {
        "busy": "high", "idle": "low", "off": "stopped",
    }


def test_default_cost_analysis_aggregates_full_resource_inventory(monkeypatch):
    operations = AWSOperations.__new__(AWSOperations)
    operations.settings = SimpleNamespace(aws_account_id="123", aws_region="us-east-1")
    ec2 = [
        {"id": f"i-{number}", "name": f"server-{number}", "state": "stopped", "utilization": "stopped", "average_cpu_percent": None}
        for number in range(10)
    ]
    monkeypatch.setattr(operations, "_cost_explorer_summary", lambda *_: {"available": True, "total_unblended_cost": 0})
    monkeypatch.setattr(operations, "_ec2_utilization", lambda *_: ec2)
    monkeypatch.setattr(operations, "_ebs_utilization", lambda *_: [])
    monkeypatch.setattr(operations, "list_efs", lambda: {"file_systems": []})

    summary = operations.account_cost_and_utilization(14)
    detailed = operations.account_cost_and_utilization(14, include_all_resources=True)

    assert summary["resource_utilization"]["summary"]["ec2_by_utilization"] == {"stopped": 10}
    assert "ec2" not in summary["resource_utilization"]
    assert summary["optimization_opportunities"][0]["resource_id"] == "10 stopped instances"
    assert len(detailed["resource_utilization"]["ec2"]) == 10


def test_plan_summary_flags_replacement():
    summary = summarize_plan({"resource_changes": [{"address": "aws_instance.web", "type": "aws_instance", "name": "web", "change": {"actions": ["delete", "create"]}}]}, {"estimated_monthly_cost_usd": "12.34"})
    assert summary["requires_destructive_warning"] is True
    assert summary["counts"]["replace"] == 1


def test_plan_summary_groups_components_into_user_facing_resources():
    plan = {"resource_changes": [
        {
            "address": 'module.ec2["web"].aws_instance.this', "type": "aws_instance", "name": "this",
            "change": {"actions": ["create"], "after": {
                "instance_type": "t3.medium",
                "root_block_device": [{"volume_size": 20, "volume_type": "gp3"}],
                "availability_zone": "us-east-1a",
            }},
        },
        {
            "address": 'module.s3["backup"].aws_s3_bucket.this', "type": "aws_s3_bucket", "name": "this",
            "change": {"actions": ["create"], "after": {"bucket": "backup"}},
        },
        {
            "address": 'module.s3["backup"].aws_s3_bucket_public_access_block.this',
            "type": "aws_s3_bucket_public_access_block", "name": "this",
            "change": {"actions": ["create"], "after": {}},
        },
    ]}
    summary = summarize_plan(plan, {"estimated_monthly_cost_usd": "12.00"})
    assert summary["counts"]["create"] == 3
    assert summary["logical_counts"]["create"] == 2
    ec2 = next(item for item in summary["logical_changes"] if item["resource_type"] == "EC2 instance")
    bucket = next(item for item in summary["logical_changes"] if item["resource_type"] == "S3 bucket")
    assert "type t3.medium" in ec2["details"]
    assert "20 GiB gp3 root disk" in ec2["details"]
    assert "public access blocked" in bucket["details"]


def test_plan_cost_estimator_prices_ec2_and_gp3(monkeypatch):
    estimator = PreliminaryCostEstimator.__new__(PreliminaryCostEstimator)
    monkeypatch.setattr(estimator, "_ec2_hourly", lambda _: Decimal("0.01"))
    monkeypatch.setattr(estimator, "_gp3_gb_month", lambda: Decimal("0.08"))
    plan = {"resource_changes": [
        {"address": "module.ec2.aws_instance.this", "type": "aws_instance", "change": {"actions": ["create"], "after": {"instance_type": "t3.micro", "root_block_device": [{"volume_type": "gp3", "volume_size": 20}]}}},
        {"address": "module.ebs.aws_ebs_volume.this", "type": "aws_ebs_volume", "change": {"actions": ["create"], "after": {"type": "gp3", "size": 20}}},
    ]}
    result = estimator.estimate_plan(plan)
    assert result["estimated_monthly_cost_usd"] == "10.50"
