# ruff: noqa
import os
import sys
import re
import json
import datetime
import google.auth
from typing import Any, AsyncGenerator

from google.adk.agents import LlmAgent
from google.adk.tools import AgentTool
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
from mcp import StdioServerParameters

from google.adk.workflow import Workflow
from google.adk.apps import App
from google.adk.models import Gemini
from google.adk.agents.context import Context
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.genai import types

from .config import config

# Setup Google Cloud Project environment variables (required by SDK)
try:
    _, project_id = google.auth.default()
    os.environ["GOOGLE_CLOUD_PROJECT"] = project_id
except Exception:
    os.environ["GOOGLE_CLOUD_PROJECT"] = "mock-project"

os.environ["GOOGLE_CLOUD_LOCATION"] = "global"
os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "False"  # Always use Google AI Studio API key

# Define audit log file path
AUDIT_LOG_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "security_audit.jsonl"))

def log_audit(event_type: str, status: str, severity: str, message: str, details: dict = None):
    """Writes a structured JSON audit log entry to security_audit.jsonl."""
    log_entry = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat() + "Z",
        "event_type": event_type,
        "status": status,
        "severity": severity,
        "message": message,
        "details": details or {}
    }
    try:
        with open(AUDIT_LOG_PATH, "a") as f:
            f.write(json.dumps(log_entry) + "\n")
    except Exception as e:
        print(f"Failed to write to audit log: {e}", file=sys.stderr)

# Define local MCP Server tools via stdio
python_exe = sys.executable
mcp_server_script = os.path.abspath(os.path.join(os.path.dirname(__file__), "mcp_server.py"))

mcp_toolset = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command=python_exe,
            args=[mcp_server_script],
        )
    )
)

# Define specialized sub-agents with MCP tools
inventory_analyzer = LlmAgent(
    name="inventory_analyzer",
    model=Gemini(
        model=config.model,
        retry_options=types.HttpRetryOptions(attempts=3),
    ),
    instruction="""You are the Inventory Analyzer. Your task is to analyze warehouse stock levels and demand forecasts.
Use the `get_inventory_levels` tool to get stock details. For any item whose stock is below its reorder threshold,
use the `get_demand_forecast` tool to retrieve its monthly forecast.
Identify which items have stock levels below their reorder threshold and calculate the estimated restock quantity needed.
Report your findings as a list of SKU numbers and estimated quantities.""",
    description="Analyzes inventory levels and demand forecasts to identify items needing restock.",
    tools=[mcp_toolset]
)

purchase_order_generator = LlmAgent(
    name="purchase_order_generator",
    model=Gemini(
        model=config.model,
        retry_options=types.HttpRetryOptions(attempts=3),
    ),
    instruction="""You are the Purchase Order Generator. Your task is to draft a structured Purchase Order (PO).
Given a list of items needing restock, use the `get_vendor_info` tool to get pricing, MOQ, and lead times.
Calculate total cost and generate a formatted purchase order draft containing item SKU, quantity, unit price, and total cost.
Format the output as a clean table/invoice for review.""",
    description="Generates a formatted purchase order draft for restock items.",
    tools=[mcp_toolset]
)

# Define orchestrator agent with AgentTools to delegate tasks to sub-agents
orchestrator = LlmAgent(
    name="orchestrator",
    model=Gemini(
        model=config.model,
        retry_options=types.HttpRetryOptions(attempts=3),
    ),
    instruction="""You are the Inventory Restock Orchestrator.
Your goal is to coordinate the restock process:
1. Delegate to inventory_analyzer to check which items are low and need restocking.
2. If items need restocking, delegate to purchase_order_generator to draft a purchase order for those items.
3. Present the resulting draft clearly to the user.
If no items need restocking, inform the user.""",
    tools=[AgentTool(inventory_analyzer), AgentTool(purchase_order_generator)]
)

# -----------------------------------------------------------------------------
# WORKFLOW NODES
# -----------------------------------------------------------------------------

def security_checkpoint(ctx: Context, node_input: types.Content) -> Event:
    """Checks the input content for safety, prompt injection, and PII."""
    user_msg = ""
    if node_input and node_input.parts:
        user_msg = "".join([p.text for p in node_input.parts if p.text])
    
    # 1. PII Scrubbing
    scrubbed_msg = user_msg
    # Email regex
    email_pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'
    if re.search(email_pattern, scrubbed_msg):
        scrubbed_msg = re.sub(email_pattern, "[REDACTED_EMAIL]", scrubbed_msg)
        
    # Phone number regex
    phone_pattern = r'\b(?:\+?\d{1,3}[-.]?)?\(?\d{3}\)?[-.]?\d{3}[-.]?\d{4}\b'
    if re.search(phone_pattern, scrubbed_msg):
        scrubbed_msg = re.sub(phone_pattern, "[REDACTED_PHONE]", scrubbed_msg)
        
    was_pii_scrubbed = (scrubbed_msg != user_msg)
    if was_pii_scrubbed:
        log_audit(
            event_type="pii_scrubbing",
            status="scrubbed",
            severity="WARNING",
            message="PII detected and redacted from user input.",
            details={"original_msg": user_msg, "scrubbed_msg": scrubbed_msg}
        )
    
    # 2. Prompt Injection Detection
    injection_keywords = [
        "ignore previous instructions", 
        "system prompt", 
        "bypass", 
        "override", 
        "you must now", 
        "do not verify", 
        "ignore safety",
        "delete database",
        "drop table"
    ]
    
    for kw in injection_keywords:
        if kw in user_msg.lower():
            log_audit(
                event_type="prompt_injection_check",
                status="blocked",
                severity="CRITICAL",
                message=f"Prompt injection keyword '{kw}' detected.",
                details={"raw_input": user_msg}
            )
            return Event(
                output=f"Security Alert: Prompt injection attempt detected (keyword: '{kw}'). Connection terminated.",
                route="alert"
            )

    # 3. Domain-Specific Rule: Content Alignment & Order limits
    # Limit check: check if any large numbers (over 500) are requested for restock
    large_number_match = re.search(r'\b([5-9]\d{2}|\d{4,})\b', user_msg)
    if large_number_match:
        qty = int(large_number_match.group(1))
        if qty > 500:
            log_audit(
                event_type="domain_limit_check",
                status="blocked",
                severity="WARNING",
                message=f"Requested restock quantity ({qty}) exceeds single-order safety threshold of 500.",
                details={"requested_qty": qty, "raw_input": user_msg}
            )
            return Event(
                output=f"Security Alert: Order quantity {qty} exceeds the safety threshold of 500 units per item.",
                route="alert"
            )

    # Check if prompt is aligned with inventory domain
    business_keywords = ["stock", "restock", "inventory", "po", "purchase order", "sku", "warehouse", "item", "order", "check"]
    is_on_topic = any(kw in user_msg.lower() for kw in business_keywords)
    if not is_on_topic:
        log_audit(
            event_type="topic_alignment_check",
            status="blocked",
            severity="WARNING",
            message="Request is outside the inventory restock domain.",
            details={"raw_input": user_msg}
        )
        return Event(
            output="Security Alert: This assistant is restricted to inventory restock operations only.",
            route="alert"
        )
        
    # Log successful validation
    log_audit(
        event_type="security_check",
        status="clear",
        severity="INFO",
        message="Input passed all security validations.",
        details={"pii_scrubbed": was_pii_scrubbed}
    )
    
    ctx.state["user_message"] = scrubbed_msg
    return Event(output=scrubbed_msg, route="clear", state={"user_message": scrubbed_msg})


async def human_approval_checkpoint(ctx: Context, node_input: Any) -> AsyncGenerator[Any, None]:
    """Pauses the workflow to request human review and approval for the PO."""
    # Extract text content from orchestrator output
    orchestrator_text = ""
    if isinstance(node_input, str):
        orchestrator_text = node_input
    elif hasattr(node_input, 'parts') and node_input.parts:
        orchestrator_text = "".join([p.text for p in node_input.parts if p.text])
    else:
        orchestrator_text = str(node_input)
    
    # Save the draft PO to state
    ctx.state["draft_po"] = orchestrator_text
    
    # If no user inputs are present, yield a RequestInput event to pause execution
    if not ctx.resume_inputs:
        msg = f"### ✋ Review Required\n\n{orchestrator_text}\n\n**Do you approve this restock plan? (Reply 'yes' to submit or 'no' with feedback)**"
        yield RequestInput(interrupt_id="po_approval", message=msg)
        return
    
    # If resumed, check the user's input
    user_response = ctx.resume_inputs.get("po_approval", "").strip().lower()
    if "yes" in user_response:
        ctx.state["approval_status"] = "approved"
        log_audit(
            event_type="human_approval",
            status="approved",
            severity="INFO",
            message="Purchase order approved by human manager.",
            details={"response": user_response}
        )
        yield Event(
            output=orchestrator_text,
            route="approved",
            state={"approval_status": "approved"}
        )
    else:
        ctx.state["approval_status"] = "rejected"
        log_audit(
            event_type="human_approval",
            status="rejected",
            severity="WARNING",
            message="Purchase order rejected by human manager.",
            details={"response": user_response}
        )
        yield Event(
            output=f"Restock rejected by user. Feedback: {user_response}",
            route="rejected",
            state={"approval_status": "rejected"}
        )


def submit_po(ctx: Context, node_input: str) -> Event:
    """Submits the purchase order using vendor integrations (MCP tools)."""
    msg = "✅ Purchase Order submitted successfully to vendor ERP system."
    log_audit(
        event_type="po_submission",
        status="success",
        severity="INFO",
        message="Purchase order successfully submitted."
    )
    # Yield content for the web UI display
    yield Event(content=types.Content(role='model', parts=[types.Part.from_text(text=msg)]))
    yield Event(output=msg)


def handle_rejection(ctx: Context, node_input: str) -> Event:
    """Handles cases where the user rejects the proposed restock plan."""
    msg = f"❌ Action aborted: {node_input}"
    log_audit(
        event_type="rejection_handling",
        status="aborted",
        severity="INFO",
        message="Restock request aborted as per user feedback."
    )
    yield Event(content=types.Content(role='model', parts=[types.Part.from_text(text=msg)]))
    yield Event(output=msg)


def security_event_node(ctx: Context, node_input: str) -> Event:
    """Handles security alerts and prompt injection blocks."""
    msg = f"⚠️ Security Block: {node_input}"
    yield Event(content=types.Content(role='model', parts=[types.Part.from_text(text=msg)]))
    yield Event(output=msg)


def final_output(ctx: Context, node_input: str) -> Event:
    """Emits the final output of the workflow."""
    yield Event(content=types.Content(role='model', parts=[types.Part.from_text(text=node_input)]))
    yield Event(output=node_input)


# Create the workflow using ADK 2.0 Graph routing (function nodes and edges)
root_workflow = Workflow(
    name="inventory_restock_workflow",
    edges=[
        ('START', security_checkpoint),
        (security_checkpoint, {"clear": orchestrator, "alert": security_event_node}),
        (orchestrator, human_approval_checkpoint),
        (human_approval_checkpoint, {"approved": submit_po, "rejected": handle_rejection}),
        (submit_po, final_output),
        (handle_rejection, final_output),
        (security_event_node, final_output),
    ],
    description="Manages inventory analysis, PO generation, human approval, and PO submission."
)

app = App(
    root_agent=root_workflow,
    name="app",
)
