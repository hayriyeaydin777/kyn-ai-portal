# Deny-by-default: an AgentVersion may only declare tools from this catalog.
# Each runtime must also restrict this catalog to its implemented tools.
ALLOWED_TOOLS = frozenset(
    {
        "read_evidence",
        "run_deterministic_assessment",
        "run_modernization_risk_model",
        "run_code_review_checks",
        "generate_test_skeleton",
        "generate_documentation_draft",
        "generate_fake_brief",
    }
)


def validate_tools(tools: list[str]) -> list[str]:
    """Returns the unknown tool names (empty list means all tools are allowlisted)."""
    return [t for t in tools if t not in ALLOWED_TOOLS]
