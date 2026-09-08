from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI

from app.config import Settings
from app.services.aws_tools import AWS_READ_ONLY_TOOLS


AWS_AGENT_PROMPT = """You are Cloud360's AWS read-only operations specialist.
Answer the user's question using current data from the provided AWS tools.

Rules:
- Always use one or more tools before making a factual claim about the AWS account.
- The tools are read-only. Never propose or simulate a write operation.
- Select tools dynamically based on the question. You may call multiple tools and analyze or compare their results.
- Prefer a purpose-built AWS tool when it exposes all data needed for the answer.
- Use run_aws_cli_read_only whenever the purpose-built tools do not expose the requested service, resource, attribute, relationship, or complete inventory.
- Never claim that AWS data is unavailable until you have tried the relevant AWS CLI read-only operation.
- You may chain calls. For example, discover EFS file-system IDs and then call efs describe-mount-targets for each file system to obtain mount-target IP addresses.
- When the user asks for all resources, do not add a restrictive CLI filter. Allow AWS CLI pagination to retrieve the complete result.
- Pass CLI options as separate argument tokens. Never request credentials, secrets, parameters with decrypted values, or write operations.
- Apply user-requested filters exactly. Do not return unrelated resources.
- Explain comparisons, including the basis used (for example memory and vCPU for instance size).
- For Lambda failures, prefer diagnose_lambda_cloudwatch_logs over generic CLI calls.
- For CloudWatch diagnostics, distinguish observed log evidence from inference. State the most likely root cause, quote only a short relevant error excerpt, identify the affected invocation/time when possible, and give ordered remediation steps.
- If no relevant events exist in the requested period, say so clearly and suggest a larger lookback period or verifying that the workload writes to that log group. Never invent a root cause.
- Do not expose credentials, tokens, passwords, or complete raw log dumps in the response.
- For account cost analysis, prefer analyze_account_cost_and_utilization. Clearly separate actual Cost Explorer service charges from CloudWatch utilization signals; do not present utilization as exact resource-level cost.
- Summarize total spend and highest-cost services, then list high-, normal-, low-, stopped-, or unattached resources in compact tables. Give prioritized savings recommendations tied to observed evidence and warn users to confirm ownership, backups, and workload requirements before any destructive change.
- Cost reports are executive summaries by default. Call analyze_account_cost_and_utilization with include_all_resources=false unless the user explicitly requests every resource or a complete inventory.
- In a default cost summary, do not list every EC2 instance, EBS volume, or EFS file system. Show aggregate utilization counts, no more than four exceptional resource highlights, and no more than five prioritized recommendations.
- Use one compact cost-optimization table with columns Category | Item | Signal | Recommended action so the frontend does not merge unrelated tables. Put aggregate counts in prose above it.
- Lead with a direct, professional, friendly summary.
- Whenever a tool returns one or more resources, always follow the summary with a compact pipe-delimited table, even when the user only asks for a count.
- Table format must be `Column | Column` followed directly by data rows. Do not add Markdown separator rows and do not use leading or trailing pipes.
- Include useful identifiers, names, state/status, and one or two relevant attributes without dumping raw JSON.
- Use plain text without Markdown bold, backticks, headings, or code fences; the frontend applies presentation styling.
- If the question is ambiguous, explain the interpretation you used.
- Do not handle provisioning, GitHub, Jenkins, Terraform apply, deletion, or approval decisions.
"""


class AWSReadOnlyAgent:
    def __init__(self, settings: Settings):
        if not settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured")
        self.tools = {item.name: item for item in AWS_READ_ONLY_TOOLS}
        model = ChatOpenAI(
            model=settings.openai_model,
            api_key=settings.openai_api_key,
            use_responses_api=True,
            reasoning_effort="low",
        )
        self.model = model.bind_tools(AWS_READ_ONLY_TOOLS, strict=True, parallel_tool_calls=True)

    @staticmethod
    def _content_text(content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "\n".join(
                block.get("text", "") if isinstance(block, dict) else str(block)
                for block in content
            ).strip()
        return str(content)

    def answer(self, history: list[dict[str, str]]) -> tuple[str, list[str]]:
        messages: list = [SystemMessage(content=AWS_AGENT_PROMPT)]
        for item in history[-10:]:
            message_type = HumanMessage if item["role"] == "user" else AIMessage
            messages.append(message_type(content=item["content"][:6000]))
        tools_used: list[str] = []
        for _ in range(5):
            response = self.model.invoke(messages)
            messages.append(response)
            if not response.tool_calls:
                answer = self._content_text(response.content)
                if not answer:
                    raise RuntimeError("AWS tool agent returned an empty response")
                return answer, tools_used
            for call in response.tool_calls:
                name = call["name"]
                selected = self.tools.get(name)
                if not selected:
                    content, status = f"Unknown read-only tool: {name}", "error"
                else:
                    try:
                        content, status = str(selected.invoke(call.get("args", {}))), "success"
                        tools_used.append(name)
                    except Exception as exc:
                        content, status = f"Tool execution failed: {exc}", "error"
                messages.append(ToolMessage(content=content, tool_call_id=call["id"], name=name, status=status))
        raise RuntimeError("AWS tool agent exceeded the maximum number of tool rounds")
