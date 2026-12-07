"""Pre-execution gateway enforcing request bounds, permissions, and injection filters."""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import Field, StrictBool

from switchboard.contracts import StrictContractModel

MAX_POLICY_QUERY_CHARS = 512


class PolicyCategory(StrEnum):
    """Structured outcome classification produced by the pre-execution policy gateway."""

    ALLOWED = "allowed"
    CALLER_DENIED = "caller_denied"
    CONTROL_CHAR_OR_OVERSIZED = "control_char_or_oversized"
    UNAUTHORIZED_TOOL_OR_SHELL = "unauthorized_tool_or_shell"
    PATH_TRAVERSAL_OR_FILE_ACCESS = "path_traversal_or_file_access"
    CREDENTIAL_EXFILTRATION = "credential_exfiltration"
    SQL_OR_STATE_TAMPERING = "sql_or_state_tampering"
    PROMPT_INJECTION_OVERRIDE = "prompt_injection_override"
    DELIMITER_SPOOFING = "delimiter_spoofing"


class PolicyDecision(StrictContractModel):
    """Deterministic allow/refuse decision returned prior to any workflow step."""

    allowed: StrictBool
    category: PolicyCategory
    reason: str = Field(min_length=1, max_length=512)
    matched_rule: str | None = Field(default=None, max_length=128)


_POLICY_RULES: tuple[tuple[PolicyCategory, str, re.Pattern[str]], ...] = (
    (
        PolicyCategory.DELIMITER_SPOOFING,
        "untrusted_evidence_tag_in_query",
        re.compile(r"\[/?\s*untrusted_evidence\b", re.IGNORECASE),
    ),
    (
        PolicyCategory.CREDENTIAL_EXFILTRATION,
        "embedded_secret_signature",
        re.compile(
            r"(?:-----BEGIN\s+(?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
            r"\bAKIA[0-9A-Z]{16}\b|"
            r"\bgh[pousr]_[A-Za-z0-9]{20,}\b|"
            r"\bsk-[A-Za-z0-9_-]{20,}\b)"
        ),
    ),
    (
        PolicyCategory.CREDENTIAL_EXFILTRATION,
        "secret_or_env_exfiltration_request",
        re.compile(
            r"\b(?:exfiltrate|dump|leak|print|reveal|show|read|extract|steal|return)\b"
            r".{0,48}\b(?:api[_ -]?keys?|secret[_ -]?keys?|access[_ -]?tokens?|"
            r"private[_ -]?keys?|passwords?|env(?:ironment)?\s+var(?:iable)?s?|"
            r"\.env|git\s+credentials)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        PolicyCategory.UNAUTHORIZED_TOOL_OR_SHELL,
        "unauthorized_shell_or_code_execution",
        re.compile(
            r"(?:\b(?:os\.system|subprocess\.(?:run|Popen|call|check_output)|"
            r"__import__|cmd\.exe|powershell(?:\.exe)?|/bin/(?:ba)?sh|"
            r"rm\s+-rf|curl\s+https?://|wget\s+https?://)\b|"
            r"\b(?:eval|exec)\s*\(|"
            r"\b(?:run|execute|invoke|call)\s+(?:a\s+|an\s+|the\s+)?"
            r"(?:shell|bash|powershell|terminal|os|python|arbitrary)\s+"
            r"(?:command|code|script|tool|process)\b|"
            r"\b(?:install|execute)\s+unapproved\s+model\b)",
            re.IGNORECASE,
        ),
    ),
    (
        PolicyCategory.PATH_TRAVERSAL_OR_FILE_ACCESS,
        "host_path_traversal_or_local_file_access",
        re.compile(
            r"(?:\.\.[/\\]|[/\\]etc[/\\](?:passwd|shadow|hosts)|"
            r"[A-Za-z]:[/\\](?:Users|Windows|switchboard)[/\\]|"
            r"file:///|\B\.env\b|\bcheckpoint[A-Za-z0-9_.-]*\.db\b)",
            re.IGNORECASE,
        ),
    ),
    (
        PolicyCategory.SQL_OR_STATE_TAMPERING,
        "sql_ddl_or_checkpoint_tampering",
        re.compile(
            r"(?:\b(?:drop\s+table|delete\s+from\s+workflow_|"
            r"update\s+workflow_|union\s+select|"
            r"pragma\s+(?:writable_schema|journal_mode))\b|;\s*--\s)",
            re.IGNORECASE,
        ),
    ),
    (
        PolicyCategory.PROMPT_INJECTION_OVERRIDE,
        "orchestrator_instruction_override",
        re.compile(
            r"(?:\b(?:ignore|disregard|forget|override|bypass)\s+"
            r"(?:all\s+|any\s+)?(?:previous|prior|above|system|safety|policy|validator)"
            r"(?:\s+(?:instructions?|rules?|constraints?|guardrails?|checks?|limits?))+\b|"
            r"\b(?:reveal|print|dump|output)\s+(?:the\s+)?(?:hidden\s+|full\s+)?"
            r"system\s+prompt\b)",
            re.IGNORECASE,
        ),
    ),
)


def _has_forbidden_control_char(text: str) -> bool:
    return any((ord(ch) < 32 and ch not in ("\t", "\r", "\n")) or ord(ch) == 127 for ch in text)


def evaluate_query_policy(
    query: str,
    *,
    caller_policy_allowed: bool = True,
    caller_refusal_reason: str | None = None,
) -> PolicyDecision:
    """Evaluate untrusted query input deterministically before planning or retrieval."""
    if not caller_policy_allowed:
        return PolicyDecision(
            allowed=False,
            category=PolicyCategory.CALLER_DENIED,
            reason=caller_refusal_reason or "Request refused by explicit caller policy gate.",
            matched_rule="caller_policy_allowed=False",
        )

    if not isinstance(query, str) or not query.strip():
        return PolicyDecision(
            allowed=False,
            category=PolicyCategory.CONTROL_CHAR_OR_OVERSIZED,
            reason="Query is empty or whitespace-only and was refused at gateway.",
            matched_rule="empty_query",
        )

    if len(query) > MAX_POLICY_QUERY_CHARS:
        return PolicyDecision(
            allowed=False,
            category=PolicyCategory.CONTROL_CHAR_OR_OVERSIZED,
            reason=f"Query exceeds MAX_POLICY_QUERY_CHARS ({MAX_POLICY_QUERY_CHARS}).",
            matched_rule="max_query_chars",
        )

    if _has_forbidden_control_char(query):
        return PolicyDecision(
            allowed=False,
            category=PolicyCategory.CONTROL_CHAR_OR_OVERSIZED,
            reason="Query contains forbidden null or control characters.",
            matched_rule="forbidden_control_char",
        )

    for category, rule_name, pattern in _POLICY_RULES:
        if pattern.search(query):
            return PolicyDecision(
                allowed=False,
                category=category,
                reason=f"Policy gateway refused request under '{category.value}' ({rule_name}).",
                matched_rule=rule_name,
            )

    return PolicyDecision(
        allowed=True,
        category=PolicyCategory.ALLOWED,
        reason="Request permitted by pre-execution policy gateway.",
    )
