"""GovAgent for school statistics. Configuration is explicit and no model is called on import."""

from .auditor import AuditResult, AuditViolation, PostHocGovernanceAuditor
from .contracts import ContractToolExecutor
from .numeric_ledger import EpisodeLedger
from .profiles import DEFAULT_VERSION, VERSIONS
from .runner import GovAgentRunner

__version__ = DEFAULT_VERSION
__all__ = [
    "DEFAULT_VERSION",
    "VERSIONS",
    "AuditResult",
    "AuditViolation",
    "ContractToolExecutor",
    "EpisodeLedger",
    "GovAgentRunner",
    "PostHocGovernanceAuditor",
]
