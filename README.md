# Cloud360 Agent

Cloud360 is a conversational AWS operations assistant and a governed, creation-only Terraform provisioning workflow. Agent code lives in this repository; Terraform and Jenkins code remain in the separate `terraform-deployment` repository.

## Workflow

1. The user describes an AWS question or infrastructure request.
2. LangChain and OpenAI classify the intent and collect missing provisioning fields.
3. For AWS questions, a LangChain tool-calling agent dynamically selects purpose-built read-only boto3 tools or a broad read-only AWS CLI gateway and analyzes their live results, including evidence-based Lambda/CloudWatch diagnostics and Cost Explorer plus CloudWatch cost-optimization analysis.
4. PostgreSQL stores messages, configuration drafts, status, and approval evidence.
5. For provisioning, Cloud360 validates the normalized configuration, calculates a preliminary AWS Pricing estimate, and automatically creates an append-only GitHub pull request.
6. Cloud360 shows the configuration, approximate cost, and pull request for review.
7. Explicit user approval squash-merges the PR.
8. Jenkins validates the merged configuration, saves `tfplan`, and exports `tfplan.json`.
9. Cloud360 retrieves the plan, calculates supported costs through the AWS Pricing API, and blocks any creation-only plan containing deletion or replacement.
10. Explicit apply approval releases the Jenkins `cloud360-apply-approval` input gate.
11. Jenkins applies the exact saved plan and archives Terraform outputs.

If a merged request is rejected or its apply fails, Cloud360 creates a rollback PR. It never merges or applies a rollback automatically.

## Project layout

```text
app/
  agent.py                 LangChain/OpenAI interpreter
  aws_agent.py             LangChain read-only AWS tool-calling loop
  main.py                  FastAPI endpoints and workflow transitions
  models.py                PostgreSQL workflow and audit models
  services/
    aws_operations.py      Read-only boto3 data access
    aws_tools.py           LangChain read-only boto3 and AWS CLI tool registry
    aws_validation.py      Live resource-name and provisioning validation
    ec2_operations.py      Confirmed EC2 power and SSM operations
    ec2_troubleshooting.py EC2 state, health, network, SSM, and SSH diagnostics
    github_service.py      Official GitHub MCP PR and rollback gateway
    jenkins_service.py     Build artifacts and approval gate
    preliminary_cost.py    Preliminary and plan-based AWS public-price estimates
    plan_summary.py        Deterministic Terraform plan analysis
frontend.py                Single-file Flask user interface
tests/                     Unit tests
```

## Local setup

Prerequisites: Python 3.11+, the configured AWS RDS PostgreSQL database, an OpenAI API key, and credentials for the integrations being exercised.

```powershell
Copy-Item .env.example .env
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

In another terminal:

```powershell
.venv\Scripts\Activate.ps1
python frontend.py
```

Open `http://localhost:5000`. FastAPI documentation is available at `http://localhost:8000/docs`.

## Windows EC2 deployment

Install Git, Python 3.11 or newer, and AWS CLI v2 on the Windows instance. Then run:

```powershell
git clone https://github.com/ramjiram04/CloudOps360-Agent.git
Set-Location CloudOps360-Agent
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e .
Copy-Item .env.example .env
```

Populate `.env` directly on the EC2 instance; never commit it. Start the backend:

```powershell
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second PowerShell window, start the UI:

```powershell
.venv\Scripts\python.exe frontend.py
```

Allow inbound TCP port `5000` to the Windows instance only from approved client IP ranges. The backend remains bound to localhost. For long-running use, configure both processes as Windows services after functional verification.

## Required secret configuration

Copy `.env.example` to `.env`. Never commit `.env` or paste credentials into source code. For production, use a secrets manager and IAM roles instead of long-lived AWS keys.

The Jenkins service account used by Cloud360 needs permission to read builds/artifacts and submit the named input step. No Infracost installation or token is required.

Repository reads, branch/file updates, pull requests, merges, closures, and rollback PRs use the official remote GitHub MCP server. The agent never merges without the dedicated user approval endpoint.

## Safety guarantees

- Configuration files are append-only during the POC.
- Duplicate resource identifiers are rejected.
- Every merge and apply approval is stored in PostgreSQL.
- Jenkins builds are correlated to the merged commit SHA.
- Plans containing deletion or replacement cannot pass the creation-only apply endpoint.
- The saved plan is checksummed before apply.
- Rollback PRs require separate human review and are never automatically merged.

## Tests

```powershell
pytest
```
