"""
Query classification module for Zenith RAG Platform.
Categorizes queries into:
- DIRECT_QUESTION: specific factual inquiries seeking concise answers.
- ARCHITECTURE_REVIEW: structural, decoupling, boundary, or design reviews.
- SECURITY_REVIEW: authentication, authorization, encryption, or security reviews.
- COMPLIANCE_REVIEW: standard adherence, policy checks, or gap analyses.
"""

from enum import Enum
import re


class QueryType(str, Enum):
    DIRECT_QUESTION = "direct_question"
    ARCHITECTURE_REVIEW = "architecture_review"
    SECURITY_REVIEW = "security_review"
    COMPLIANCE_REVIEW = "compliance_review"


class QueryClassifier:
    """Classifies user queries into distinct technical review and inquiry types."""

    SECURITY_TERMS = {
        "security", "auth", "authentication", "authorization", "token", "jwt",
        "secret", "secrets", "tls", "https", "ssl", "encryption", "encrypted",
        "password", "credentials", "vulnerability", "attack", "injection",
        "access control", "rbac", "tamper", "audit", "sanitization", "firewall",
    }

    COMPLIANCE_TERMS = {
        "compliance", "compliant", "comply", "standard", "standards", "policy", "policies",
        "adhere", "adherence", "violation", "gap analysis", "conformance", "non-compliant",
    }

    ARCHITECTURE_REVIEW_TERMS = {
        "review", "architecture", "trade-off", "trade-offs", "boundary", "boundaries",
        "decoupling", "monolith", "microservice", "microservices", "scalable",
        "scalability", "pattern", "patterns", "pipeline", "infrastructure",
        "system design", "service mesh", "high level design", "overview",
    }

    DIRECT_QUESTION_PATTERNS = [
        r"^what\s+(?:database|message\s+broker|framework|language|model|embedding|chunk|status|port|version|license|tool)",
        r"^what\s+is\s+the\s+(?:default|proposed|current|supported|target|document\s+id|retry\s+policy|backoff|rate\s+limit)",
        r"^how\s+(?:many|much|does\s+the\s+[a-z0-9_-]+\s+communicate|does\s+the\s+[a-z0-9_-]+\s+call)",
        r"^where\s+is\s+(?:conversation|memory|data|stock|state)\s+stored",
        r"^which\s+(?:event|service|database|component|queue)",
        r"^who\s+is\s+the\s+owner",
        r"^is\s+(?:the\s+[\d\.]+%|this|it)\s+(?:a\s+target|measured|supported|enabled)",
    ]

    @classmethod
    def classify(cls, query: str) -> QueryType:
        if not query or not query.strip():
            return QueryType.DIRECT_QUESTION

        q_lower = query.strip().lower()

        # 1. Compliance review check
        if any(term in q_lower for term in ("comply", "compliance", "compliant", "conformance", "non-compliant", "gap analysis")) or (
            any(term in q_lower for term in cls.COMPLIANCE_TERMS)
            and any(v in q_lower for v in ("review", "check", "verify", "adhere", "gap", "status", "assess", "proposed", "internal", "does"))
        ):
            return QueryType.COMPLIANCE_REVIEW

        # 2. Security review check
        if any(term in q_lower for term in cls.SECURITY_TERMS):
            # If it's a deep review request or asks about overall security posture
            if any(v in q_lower for v in ("review", "posture", "controls", "policies", "safeguard", "assessment", "threat")):
                return QueryType.SECURITY_REVIEW
            # Specific security fact questions can fall to direct question if strongly matching direct patterns
            if not any(re.search(pat, q_lower) for pat in cls.DIRECT_QUESTION_PATTERNS):
                return QueryType.SECURITY_REVIEW

        # 3. Direct question patterns (factual inquiries like "What database...", "Which event...", "How many...")
        if any(re.search(pat, q_lower) for pat in cls.DIRECT_QUESTION_PATTERNS):
            return QueryType.DIRECT_QUESTION

        # 4. Architecture review check
        if any(term in q_lower for term in cls.ARCHITECTURE_REVIEW_TERMS):
            return QueryType.ARCHITECTURE_REVIEW

        # 5. Default heuristic: short questions starting with what/which/where/who/how are direct questions
        first_word = q_lower.split()[0].rstrip("?:.,")
        if first_word in {"what", "which", "where", "who", "how", "is", "are", "does", "can"}:
            return QueryType.DIRECT_QUESTION

        return QueryType.ARCHITECTURE_REVIEW
