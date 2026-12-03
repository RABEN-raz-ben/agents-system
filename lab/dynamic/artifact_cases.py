"""Dynamic artifact families for Relay's trusted Laboratory evaluator."""

from .artifacts.software import application, bug_fix, compatibility, concurrency, migration
from .artifacts.tools import api_integration, automation, fault_recovery, file_processing, service_setup
from .contract import Family

FAMILIES = (
    Family(11, "working-application", "software", application, "artifact", ("execution", "frontend", "backend")),
    Family(12, "unseen-repair", "software", bug_fix, "artifact", ("execution", "runtime", "agents")),
    Family(13, "compatible-extension", "software", compatibility, "artifact", ("execution", "backend", "workflows")),
    Family(14, "concurrent-consistency", "software", concurrency, "artifact", ("automation", "backend", "memory")),
    Family(15, "data-migration", "software", migration, "artifact", ("memory", "backend", "execution")),
    Family(16, "api-integration", "tools", api_integration, "artifact", ("integrations", "execution")),
    Family(17, "file-processing", "tools", file_processing, "artifact", ("execution", "integrations")),
    Family(18, "service-readiness", "tools", service_setup, "artifact", ("infrastructure", "execution", "monitoring")),
    Family(19, "durable-automation", "tools", automation, "artifact", ("automation", "workflows")),
    Family(20, "tool-fault-recovery", "tools", fault_recovery, "artifact", ("models", "integrations", "execution")),
)
