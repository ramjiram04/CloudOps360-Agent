import uuid
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class EC2Request(BaseModel):
    name: str = Field(min_length=1)
    instance_type: str = Field(min_length=1)
    root_volume_size: int = Field(ge=8)


class EBSRequest(BaseModel):
    name: str = Field(min_length=1)
    size: int = Field(gt=0)
    instance_name: str = Field(min_length=1)
    device_name: str = Field(default="/dev/sdf", pattern=r"^/dev/[a-zA-Z0-9]+$")


class S3Request(BaseModel):
    # Detailed AWS naming feedback and live global availability checks are handled
    # by AWSProvisioningValidator before a pull request can be created.
    bucket_name: str = Field(min_length=1, max_length=255)


class EFSRequest(BaseModel):
    name: str = Field(min_length=1)


class ProvisioningRequest(BaseModel):
    ec2: list[EC2Request] = Field(default_factory=list)
    ebs: list[EBSRequest] = Field(default_factory=list)
    s3: list[S3Request] = Field(default_factory=list)
    efs: list[EFSRequest] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_attachments(self) -> "ProvisioningRequest":
        ec2_names = {item.name for item in self.ec2}
        for volume in self.ebs:
            if volume.instance_name not in ec2_names:
                raise ValueError(f"EBS {volume.name} refers to unknown EC2 {volume.instance_name}")
        return self


class DraftEC2Request(BaseModel):
    name: str | None = None
    instance_type: str | None = None
    root_volume_size: int | None = None


class DraftEBSRequest(BaseModel):
    name: str | None = None
    size: int | None = None
    instance_name: str | None = None
    device_name: str | None = "/dev/sdf"


class DraftS3Request(BaseModel):
    bucket_name: str | None = None


class DraftEFSRequest(BaseModel):
    name: str | None = None


class ProvisioningDraft(BaseModel):
    ec2: list[DraftEC2Request] = Field(default_factory=list)
    ebs: list[DraftEBSRequest] = Field(default_factory=list)
    s3: list[DraftS3Request] = Field(default_factory=list)
    efs: list[DraftEFSRequest] = Field(default_factory=list)


class IntentResult(BaseModel):
    intent: Literal["aws_query", "ec2_troubleshoot", "ec2_operation", "provision", "workflow", "general"]
    aws_operation: str | None = None
    ec2_operation: Literal["start", "stop", "restart"] | None = None
    ec2_name: str | None = None
    resources: ProvisioningDraft | None = None
    missing_fields: list[str] = Field(default_factory=list)
    response: str = ""


class ChatRequest(BaseModel):
    conversation_id: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=10000)


class ChatResponse(BaseModel):
    conversation_id: uuid.UUID
    message: str
    workflow_id: uuid.UUID | None = None
    workflow_status: str | None = None
    data: dict = Field(default_factory=dict)


class ApprovalRequest(BaseModel):
    approved_by: str = Field(default="poc-user", min_length=1)
