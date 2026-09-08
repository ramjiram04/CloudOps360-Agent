import uuid
import re
from contextlib import asynccontextmanager
from functools import lru_cache

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.agent import Cloud360Interpreter
from app.aws_agent import AWSReadOnlyAgent
from app.config import Settings, get_settings
from app.database import create_tables, get_db
from app.models import Approval, Conversation, EC2Operation, EC2OperationStatus, Message, ProvisioningWorkflow, WorkflowStatus
from app.schemas import ApprovalRequest, ChatRequest, ChatResponse, ProvisioningRequest
from app.services.aws_validation import AWSProvisioningValidator
from app.services.ec2_operations import EC2OperationsService
from app.services.ec2_troubleshooting import EC2TroubleshootingService
from app.services.github_service import GitHubService
from app.services.jenkins_service import JenkinsService
from app.services.plan_summary import summarize_plan
from app.services.preliminary_cost import PreliminaryCostEstimator


@asynccontextmanager
async def lifespan(_: FastAPI):
    create_tables()
    yield


app = FastAPI(title="Cloud360 Agent API", version="0.1.0", lifespan=lifespan)


@lru_cache(maxsize=1)
def _interpreter() -> Cloud360Interpreter:
    return Cloud360Interpreter(get_settings())


@lru_cache(maxsize=1)
def _aws_read_only_agent() -> AWSReadOnlyAgent:
    return AWSReadOnlyAgent(get_settings())


def _conversation(db: Session, conversation_id: uuid.UUID | None) -> Conversation:
    if conversation_id:
        conversation = db.get(Conversation, conversation_id)
        if not conversation:
            raise HTTPException(404, "Conversation not found")
        return conversation
    conversation = Conversation()
    db.add(conversation)
    db.flush()
    return conversation


def _workflow(db: Session, workflow_id: uuid.UUID) -> ProvisioningWorkflow:
    workflow = db.get(ProvisioningWorkflow, workflow_id)
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    return workflow


def _ec2_operation(db: Session, operation_id: uuid.UUID) -> EC2Operation:
    operation = db.get(EC2Operation, operation_id)
    if not operation:
        raise HTTPException(404, "EC2 operation not found")
    return operation


def _pending_ec2_operation(db: Session, conversation_id: uuid.UUID) -> EC2Operation | None:
    return db.scalar(
        select(EC2Operation)
        .where(
            EC2Operation.conversation_id == conversation_id,
            EC2Operation.status == EC2OperationStatus.AWAITING_CONFIRMATION,
        )
        .order_by(desc(EC2Operation.created_at))
        .limit(1)
    )


def _confirmation_decision(message: str) -> bool | None:
    normalized = re.sub(r"[^a-z ]", "", message.casefold()).strip()
    if normalized in {"yes", "confirm", "confirmed", "approve", "approved", "proceed", "go ahead", "do it", "yes please"}:
        return True
    if normalized in {"no", "cancel", "reject", "abort", "do not", "dont", "stop"}:
        return False
    return None


def _execute_ec2_operation(db: Session, operation: EC2Operation, settings: Settings, approved_by: str) -> str:
    if operation.status != EC2OperationStatus.AWAITING_CONFIRMATION:
        raise HTTPException(409, f"EC2 operation is {operation.status.value}")
    operation.status = EC2OperationStatus.EXECUTING
    operation.confirmed_by = approved_by
    try:
        operation.result = EC2OperationsService(settings).execute(operation.action, operation.instance_id)
        operation.status = EC2OperationStatus.COMPLETED
        if operation.action == "start_ssh":
            message = f"The SSH service was successfully started and enabled on '{operation.instance_name}' ({operation.instance_id})."
        else:
            message = (
                f"The {operation.action} command was successfully sent for EC2 instance "
                f"'{operation.instance_name}' ({operation.instance_id}). AWS is now processing the state change."
            )
    except Exception as exc:
        operation.status = EC2OperationStatus.FAILED
        operation.error_message = str(exc)
        db.commit()
        raise HTTPException(502, f"EC2 {operation.action} failed: {exc}") from exc
    db.commit()
    return message


def _approve(db: Session, workflow: ProvisioningWorkflow, kind: str, request: ApprovalRequest, evidence: dict) -> None:
    db.add(Approval(workflow_id=workflow.id, approval_type=kind, approved_by=request.approved_by, evidence=evidence))


def _friendly_missing_field(field: str) -> str:
    label = field.replace("_", " ")
    label = label.replace("ec2[0].", "EC2 ").replace("ebs[0].", "EBS ")
    label = label.replace("s3[0].", "S3 ").replace("efs[0].", "EFS ")
    label = label.replace("(GiB, minimum 8)", "(minimum 8 GiB)")
    return label.strip()


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/conversations")
def list_conversations(limit: int = 50, db: Session = Depends(get_db)) -> dict:
    limit = min(max(limit, 1), 100)
    first_message = (
        select(Message.content)
        .where(Message.conversation_id == Conversation.id, Message.role == "user")
        .order_by(Message.created_at)
        .limit(1)
        .correlate(Conversation)
        .scalar_subquery()
    )
    latest_message = (
        select(func.max(Message.created_at))
        .where(Message.conversation_id == Conversation.id)
        .correlate(Conversation)
        .scalar_subquery()
    )
    rows = db.execute(
        select(Conversation.id, Conversation.created_at, first_message.label("title"), latest_message.label("updated_at"))
        .where(first_message.is_not(None))
        .order_by(desc(latest_message))
        .limit(limit)
    ).all()
    return {
        "conversations": [
            {
                "id": row.id,
                "title": (row.title[:57] + "...") if len(row.title) > 60 else row.title,
                "created_at": row.created_at,
                "updated_at": row.updated_at or row.created_at,
            }
            for row in rows
        ]
    }


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    messages = db.scalars(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    ).all()
    workflow = db.scalar(
        select(ProvisioningWorkflow)
        .where(ProvisioningWorkflow.conversation_id == conversation_id)
        .order_by(desc(ProvisioningWorkflow.created_at))
        .limit(1)
    )
    ec2_operation = db.scalar(
        select(EC2Operation)
        .where(EC2Operation.conversation_id == conversation_id)
        .order_by(desc(EC2Operation.created_at))
        .limit(1)
    )
    return {
        "id": conversation.id,
        "messages": [
            {"role": item.role, "content": item.content, "created_at": item.created_at}
            for item in messages
        ],
        "workflow": None if not workflow else {
            "id": workflow.id,
            "status": workflow.status.value,
            "configuration": workflow.generated_config,
            "preliminary_estimate": workflow.preliminary_estimate,
            "plan_summary": workflow.plan_summary,
            "github": workflow.github_data,
        },
        "ec2_operation": None if not ec2_operation else {
            "id": ec2_operation.id,
            "action": ec2_operation.action,
            "status": ec2_operation.status.value,
            "target": ec2_operation.target,
            "result": ec2_operation.result,
            "error": ec2_operation.error_message,
        },
    }


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> ChatResponse:
    conversation = _conversation(db, request.conversation_id)
    db.add(Message(conversation_id=conversation.id, role="user", content=request.message))
    db.flush()
    pending_operation = _pending_ec2_operation(db, conversation.id)
    decision = _confirmation_decision(request.message) if pending_operation else None
    if pending_operation and decision is not None:
        if decision:
            answer = _execute_ec2_operation(db, pending_operation, settings, "poc-user")
        else:
            pending_operation.status = EC2OperationStatus.CANCELLED
            pending_operation.confirmed_by = "poc-user"
            answer = "The EC2 operation was cancelled. No AWS changes were made."
        db.add(Message(conversation_id=conversation.id, role="assistant", content=answer))
        db.commit()
        operation_data = {
            "id": str(pending_operation.id), "action": pending_operation.action,
            "status": pending_operation.status.value, "target": pending_operation.target,
        }
        return ChatResponse(conversation_id=conversation.id, message=answer, data={"ec2_operation": operation_data})
    history = db.scalars(select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at)).all()
    try:
        interpreter = _interpreter()
        message_history = [{"role": item.role, "content": item.content} for item in history]
        intent = interpreter.interpret(message_history)
        workflow_id = None
        status = None
        data: dict = {}
        if intent.intent == "aws_query":
            answer, tools_used = _aws_read_only_agent().answer(message_history)
            data = {"tools_used": tools_used}
        elif intent.intent == "ec2_troubleshoot":
            if not intent.ec2_name:
                answer = "Please provide the EC2 instance name that you cannot access."
            else:
                diagnostic = EC2TroubleshootingService(settings).diagnose_ssh(intent.ec2_name)
                target = diagnostic["target"]
                required_action = diagnostic.get("required_action")
                if required_action:
                    operation = EC2Operation(
                        conversation_id=conversation.id, action=required_action,
                        instance_name=target["name"], instance_id=target["instance_id"],
                        target={**target, "troubleshooting": diagnostic},
                        status=EC2OperationStatus.AWAITING_CONFIRMATION,
                    )
                    db.add(operation)
                    db.flush()
                    data = {
                        "troubleshooting": diagnostic,
                        "ec2_operation": {
                            "id": str(operation.id), "action": operation.action,
                            "status": operation.status.value, "target": operation.target,
                        },
                    }
                    action_label = "start the SSH service" if required_action == "start_ssh" else required_action
                    rows = "\n".join(
                        f"{item['check']} | {item['status']} | {item['details']}"
                        for item in diagnostic["checks"]
                    )
                    answer = (
                        f"I completed the available checks for '{target['name']}' ({target['instance_id']}). "
                        f"{diagnostic['summary']} Please confirm that you want me to {action_label}.\n\n"
                        f"Check | Status | Details\n{rows}"
                    )
                else:
                    rows = "\n".join(
                        f"{item['check']} | {item['status']} | {item['details']}"
                        for item in diagnostic["checks"]
                    )
                    answer = f"{diagnostic['summary']}\n\nCheck | Status | Details\n{rows}"
                    data = {"troubleshooting": diagnostic}
        elif intent.intent == "ec2_operation":
            if not intent.ec2_operation:
                answer = "Please tell me whether you want to start, stop, or restart the EC2 instance."
            elif not intent.ec2_name:
                answer = f"Please provide the EC2 instance name you want me to {intent.ec2_operation}."
            else:
                service = EC2OperationsService(settings)
                try:
                    target = service.resolve_name(intent.ec2_name)
                    service.validate_action(intent.ec2_operation, target)
                except ValueError as exc:
                    answer = str(exc)
                else:
                    operation = EC2Operation(
                        conversation_id=conversation.id,
                        action=intent.ec2_operation,
                        instance_name=target["name"],
                        instance_id=target["instance_id"],
                        target=target,
                        status=EC2OperationStatus.AWAITING_CONFIRMATION,
                    )
                    db.add(operation)
                    db.flush()
                    data = {"ec2_operation": {
                        "id": str(operation.id), "action": operation.action,
                        "status": operation.status.value, "target": target,
                    }}
                    answer = (
                        f"I found EC2 instance '{target['name']}' ({target['instance_id']}). It is currently "
                        f"{target['state']} in {target['availability_zone']}. Please confirm that you want me to "
                        f"{operation.action} this instance."
                    )
        elif intent.intent == "provision":
            if intent.missing_fields or not intent.resources:
                fields = "\n".join(f"• {_friendly_missing_field(field)}" for field in intent.missing_fields)
                answer = f"I can prepare that for you. Please provide the following remaining details:\n\n{fields}"
            else:
                try:
                    validated_resources = ProvisioningRequest.model_validate(intent.resources.model_dump())
                except ValueError as exc:
                    answer = "The collected configuration is not valid yet. Please correct the missing or inconsistent resource details."
                    db.add(Message(conversation_id=conversation.id, role="assistant", content=answer))
                    db.commit()
                    return ChatResponse(conversation_id=conversation.id, message=answer, data={"validation_error": str(exc)})
                generated = validated_resources.model_dump()
                try:
                    validation_errors = AWSProvisioningValidator(settings).validate(validated_resources)
                except Exception as exc:
                    raise RuntimeError(f"Live AWS validation is unavailable: {exc}") from exc
                if validation_errors:
                    answer = "I cannot prepare this configuration yet:\n" + "\n".join(f"- {item}" for item in validation_errors)
                    db.add(Message(conversation_id=conversation.id, role="assistant", content=answer))
                    db.commit()
                    return ChatResponse(conversation_id=conversation.id, message=answer, data={"validation_errors": validation_errors})
                try:
                    preliminary_estimate = PreliminaryCostEstimator(settings).estimate(validated_resources)
                except Exception as exc:
                    preliminary_estimate = {"status": "unavailable", "message": f"Preliminary AWS Pricing lookup was unavailable: {exc}. The agent will retry its approximate estimate after retrieving the Terraform plan."}
                workflow = ProvisioningWorkflow(
                    conversation_id=conversation.id,
                    status=WorkflowStatus.AWAITING_CONFIG_APPROVAL,
                    request_data=generated,
                    generated_config=generated,
                    preliminary_estimate=preliminary_estimate,
                )
                db.add(workflow)
                db.flush()
                try:
                    github = GitHubService(settings).create_provisioning_pr(str(workflow.id), generated)
                except Exception as exc:
                    workflow.error_message = f"GitHub PR creation failed: {exc}"
                    workflow.status = WorkflowStatus.FAILED
                    db.commit()
                    raise RuntimeError(workflow.error_message) from exc
                workflow.github_data = github
                workflow.status = WorkflowStatus.AWAITING_MERGE_APPROVAL
                workflow_id, status = workflow.id, workflow.status.value
                data = {"configuration": generated, "preliminary_estimate": workflow.preliminary_estimate, "github": github}
                answer = f"I validated the configuration and created GitHub pull request #{github['pr_number']}. Review the proposed resources and approximate cost below. Confirm when you want me to merge the pull request."
        else:
            answer = intent.response or "I can answer AWS operations questions or prepare a creation-only infrastructure request."
        db.add(Message(conversation_id=conversation.id, role="assistant", content=answer))
        db.commit()
        return ChatResponse(conversation_id=conversation.id, message=answer, workflow_id=workflow_id, workflow_status=status, data=data)
    except (RuntimeError, ValueError) as exc:
        db.rollback()
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/ec2-operations/{operation_id}/approve")
def approve_ec2_operation(operation_id: uuid.UUID, request: ApprovalRequest, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    operation = _ec2_operation(db, operation_id)
    message = _execute_ec2_operation(db, operation, settings, request.approved_by)
    return {"id": operation.id, "status": operation.status.value, "message": message, "result": operation.result}


@app.post("/api/ec2-operations/{operation_id}/reject")
def reject_ec2_operation(operation_id: uuid.UUID, request: ApprovalRequest, db: Session = Depends(get_db)) -> dict:
    operation = _ec2_operation(db, operation_id)
    if operation.status != EC2OperationStatus.AWAITING_CONFIRMATION:
        raise HTTPException(409, f"EC2 operation is {operation.status.value}")
    operation.status = EC2OperationStatus.CANCELLED
    operation.confirmed_by = request.approved_by
    db.commit()
    return {"id": operation.id, "status": operation.status.value, "message": "The EC2 operation was cancelled. No AWS changes were made."}


@app.get("/api/workflows/{workflow_id}")
def get_workflow(workflow_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    workflow = _workflow(db, workflow_id)
    return {"id": workflow.id, "status": workflow.status.value, "configuration": workflow.generated_config, "preliminary_estimate": workflow.preliminary_estimate, "plan_summary": workflow.plan_summary, "github": workflow.github_data, "jenkins": workflow.jenkins_data, "error": workflow.error_message}


@app.post("/api/workflows/{workflow_id}/approve-configuration")
def approve_configuration(workflow_id: uuid.UUID, request: ApprovalRequest, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    workflow = _workflow(db, workflow_id)
    if workflow.status != WorkflowStatus.AWAITING_CONFIG_APPROVAL:
        raise HTTPException(409, f"Workflow is {workflow.status.value}")
    try:
        github = GitHubService(settings).create_provisioning_pr(str(workflow.id), workflow.generated_config)
    except Exception as exc:
        raise HTTPException(502, f"GitHub PR creation failed: {exc}") from exc
    _approve(db, workflow, "configuration", request, {"configuration": workflow.generated_config})
    workflow.github_data = github
    workflow.status = WorkflowStatus.AWAITING_MERGE_APPROVAL
    db.commit()
    return {"status": workflow.status.value, **github}


@app.post("/api/workflows/{workflow_id}/approve-merge")
def approve_merge(workflow_id: uuid.UUID, request: ApprovalRequest, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    workflow = _workflow(db, workflow_id)
    if workflow.status != WorkflowStatus.AWAITING_MERGE_APPROVAL:
        raise HTTPException(409, f"Workflow is {workflow.status.value}")
    try:
        result = GitHubService(settings).merge_pr(workflow.github_data["pr_number"])
    except Exception as exc:
        raise HTTPException(502, f"GitHub merge failed: {exc}") from exc
    _approve(db, workflow, "merge", request, {"pr_number": workflow.github_data["pr_number"], "sha": result.get("sha")})
    workflow.github_data = {**workflow.github_data, "merge_sha": result.get("sha")}
    workflow.status = WorkflowStatus.PLANNING
    db.commit()
    return {"status": workflow.status.value, "merge_sha": result.get("sha")}


@app.post("/api/workflows/{workflow_id}/sync-plan")
def sync_plan(workflow_id: uuid.UUID, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    workflow = _workflow(db, workflow_id)
    if workflow.status not in {WorkflowStatus.PLANNING, WorkflowStatus.AWAITING_APPLY_APPROVAL}:
        raise HTTPException(409, f"Workflow is {workflow.status.value}")
    try:
        jenkins = JenkinsService(settings)
        merge_sha = workflow.github_data.get("merge_sha")
        build = jenkins.build_for_commit(merge_sha) if merge_sha else jenkins.latest_build()
        if build["building"] and not build["artifacts"]:
            return {"status": "planning", "build": build}
        plan = jenkins.artifact_json(build["number"], "tfplan.json")
        pending_inputs = jenkins.pending_inputs(build["number"])
        if not pending_inputs:
            return {"status": "planning", "message": "Terraform plan is ready; Jenkins has not exposed the approval gate yet.", "build": build}
        try:
            cost = PreliminaryCostEstimator(settings).estimate_plan(plan)
        except Exception as exc:
            cost = {"status": "unavailable", "estimated_monthly_cost_usd": None, "message": f"AWS Pricing lookup failed: {exc}"}
        summary = summarize_plan(plan, cost)
    except Exception as exc:
        raise HTTPException(502, f"Jenkins plan retrieval failed: {exc}") from exc
    workflow.jenkins_data = {"build_number": build["number"], "build_url": build["url"], "input_id": pending_inputs[0]["id"]}
    workflow.plan_summary = summary
    workflow.status = WorkflowStatus.AWAITING_APPLY_APPROVAL
    db.commit()
    return {"status": workflow.status.value, "plan": summary, "build": build}


@app.post("/api/workflows/{workflow_id}/approve-apply")
def approve_apply(workflow_id: uuid.UUID, request: ApprovalRequest, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    workflow = _workflow(db, workflow_id)
    if workflow.status != WorkflowStatus.AWAITING_APPLY_APPROVAL:
        raise HTTPException(409, f"Workflow is {workflow.status.value}")
    if workflow.plan_summary.get("requires_destructive_warning"):
        raise HTTPException(409, "Creation-only workflow contains deletion or replacement and cannot be applied")
    try:
        JenkinsService(settings).approve_input(workflow.jenkins_data["build_number"], workflow.jenkins_data["input_id"])
    except Exception as exc:
        raise HTTPException(502, f"Jenkins approval failed: {exc}") from exc
    _approve(db, workflow, "apply", request, {"build_number": workflow.jenkins_data["build_number"], "plan": workflow.plan_summary})
    workflow.status = WorkflowStatus.APPLYING
    db.commit()
    return {"status": workflow.status.value, "build_url": workflow.jenkins_data["build_url"]}


@app.post("/api/workflows/{workflow_id}/sync-deployment")
def sync_deployment(workflow_id: uuid.UUID, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    workflow = _workflow(db, workflow_id)
    if workflow.status not in {WorkflowStatus.APPLYING, WorkflowStatus.FAILED}:
        raise HTTPException(409, f"Workflow is {workflow.status.value}")
    try:
        jenkins = JenkinsService(settings)
        build = jenkins.build_for_commit(workflow.github_data["merge_sha"])
        if build["building"]:
            return {"status": WorkflowStatus.APPLYING.value, "build": build}
        if build["result"] == "SUCCESS":
            outputs = jenkins.artifact_json(build["number"], "terraform-output.json")
            workflow.jenkins_data = {**workflow.jenkins_data, "outputs": outputs, "result": "SUCCESS"}
            workflow.status = WorkflowStatus.COMPLETED
        else:
            workflow.error_message = f"Jenkins build {build['number']} finished with {build['result']}"
            rollback = workflow.github_data.get("rollback") or GitHubService(settings).create_rollback_pr(str(workflow.id), workflow.generated_config)
            workflow.github_data = {**workflow.github_data, "rollback": rollback}
            workflow.jenkins_data = {**workflow.jenkins_data, "result": build["result"]}
            workflow.status = WorkflowStatus.ROLLBACK_PR_OPEN
        db.commit()
        return {"status": workflow.status.value, "jenkins": workflow.jenkins_data, "github": workflow.github_data}
    except Exception as exc:
        raise HTTPException(502, f"Deployment status retrieval failed: {exc}") from exc


@app.post("/api/workflows/{workflow_id}/reject")
def reject_workflow(workflow_id: uuid.UUID, request: ApprovalRequest, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    workflow = _workflow(db, workflow_id)
    try:
        if workflow.status == WorkflowStatus.AWAITING_CONFIG_APPROVAL:
            workflow.status = WorkflowStatus.CANCELLED
        elif workflow.status == WorkflowStatus.AWAITING_MERGE_APPROVAL:
            GitHubService(settings).close_pr(workflow.github_data["pr_number"])
            workflow.status = WorkflowStatus.CANCELLED
        elif workflow.status in {WorkflowStatus.PLANNING, WorkflowStatus.AWAITING_APPLY_APPROVAL, WorkflowStatus.FAILED}:
            rollback = GitHubService(settings).create_rollback_pr(str(workflow.id), workflow.generated_config)
            workflow.github_data = {**workflow.github_data, "rollback": rollback}
            workflow.status = WorkflowStatus.ROLLBACK_PR_OPEN
        else:
            raise HTTPException(409, f"Workflow cannot be rejected while {workflow.status.value}")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Rejection handling failed: {exc}") from exc
    _approve(db, workflow, "rejection", request, {"resulting_status": workflow.status.value})
    db.commit()
    return {"status": workflow.status.value, "github": workflow.github_data}
