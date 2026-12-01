"""Recognize explicit delivery requests at chat ingress, before any tool or model output."""
import re


# Only a leading imperative with a concrete deliverable selects an engineering workflow.
# The existing project broker still decides which strategies and operations are available.
_PREFIX = r"^(?:(?:please|אנא|בבקשה)\s+)?"
_CREATE = r"(?:build|create|make|implement)\s+(?:(?:me|us)\s+)?(?:(?:a|an|the)\s+)?"
_ADJECTIVES = r"(?:(?:new|complete|simple|responsive|offline|private|hebrew|rtl|full[- ]stack|database[- ]backed)\s+){0,5}"
_RULES = (
    ("application", (_CREATE + _ADJECTIVES + r"(?:application|app|crm)\b",
                     r"(?:add|implement)\b[^\n.!?]{1,120}\b(?:to|in|for) (?:the|my|our) (?:existing |managed )?(?:app|application|crm)\b",
                     r"(?:צור|צרי|בנה|בני|פתח|פתחי)\s+(?:לי\s+)?(?:אפליקציית|אפליקציה|יישום|מערכת crm)\b",
                     r"(?:הוסף|הוסיפי)\s+[^\n.!?]{1,120}\s+ל(?:אפליקציה|יישום|מערכת crm)\b")),
    ("engineering", (_CREATE + _ADJECTIVES + r"(?:web\s?site|landing page|web page)\b",
                     r"(?:צור|צרי|בנה|בני)\s+(?:לי\s+)?(?:אתר|דף נחיתה|עמוד אינטרנט)\b")),
    ("repository", (r"(?:fix|repair)\s+(?:(?:a|the)\s+)?(?:bug|defect|regression)\s+in\s+(?:(?:our|this|my|the|a)\s+)?(?:multi-file\s+)?(?:repository|repo|codebase)\b",
                    r"(?:תקן|תקני)\s+(?:את\s+)?(?:ה?באג|ה?תקלה)\s+ב(?:מאגר|ריפו|קוד)\b")),
)
_PATTERNS = [(mode, re.compile(_PREFIX + "(?:" + "|".join(rules) + ")", re.IGNORECASE))
             for mode, rules in _RULES]


def delivery_mode(mode, prompt):
    if mode == "auto":
        for strategy, pattern in _PATTERNS:
            if pattern.match(prompt.lstrip()):
                return strategy
    return mode
