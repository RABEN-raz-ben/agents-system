"""Recognize bounded chat work from the current English or Hebrew request."""

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from agents import Agent, AgentRegistry


PlanMode = Literal["direct", "specialist", "multi_agent", "workflow"]
LIST_ITEM = re.compile(r"^[ \t]*(?:[-*•]|[0-9]{1,3}[.)])[ \t]+(.+)$", re.M)
_ORDER = re.compile(r"\b(?:and then|then|afterwards|after that|next(?=,)|finally|ולאחר מכן|לאחר מכן|ואחר כך|אחר כך|ולבסוף|לבסוף|ובהמשך|ואז)\b", re.I)
_PARALLEL = re.compile(r"\b(?:in parallel|independently|במקביל|בנפרד)\b", re.I)
_ACTIONS = (
    r"analy[sz]e|audit|build|check|compare|debug|design|draft|evaluate|implement|inspect|"
    r"investigate|optimi[sz]e|plan|prepare|propose|recommend|research|review|summari[sz]e|test|validate|verify|write|"
    r"ת?(?:נתח|בדוק|בחן|תקן|סקור|חקור|פתח|בנה|כתוב|תכנן|ממש|סכם|אמת|שפר|נתחי|בדקי|"
    r"בחני|תקני|סקרי|חקרי|פתחי|בני|כתבי|תכנני|ממשי|סכמי|אמתי|שפרי)|"
    r"השווה|השווי|תשווה|תשווי|הכן|הכיני|תכין|תכיני|הצע|הציעי|תציע|לנתח|לבדוק|לסקור|לתכנן|לכתוב|לסכם|להשוות|לתקן|לשפר|לחקור|לפרוס"
)
_ACTION = re.compile(rf"(?:{_ACTIONS})\b", re.I)
_COORDINATE = re.compile(rf"(?:[,;]\s*|\s+(?:and\s+|ו))(?=(?:{_ACTIONS})\b)", re.I)
_PREVIOUS_RESULT = re.compile(
    r"\b(?:it|them|(?:the|those|these) (?:results?|findings|draft|output)|אותו|אותה|אותם|אותן|"
    r"הממצאים|התוצאות|הטיוטה)\b", re.I,
)
_LEAD = re.compile(
    r"^(?:(?:please|can you|could you|i (?:want|need) you to|first|בבקשה|אנא|תחילה|ראשית|"
    r"קודם כל|קודם כול|קודם|האם תוכל|האם תוכלי|תוכל|תוכלי)"
    r"[,\s]+)+", re.I,
)
_TASK_LIST_HEADER = re.compile(
    r"(?:tasks?|to[- ]?do|work items|משימות|המשימות הבאות|בצע את המשימות הבאות)\s*[:：]?", re.I,
)


@dataclass(frozen=True)
class RoutingDecision:
    mode: PlanMode
    objectives: tuple[str, ...] = ()


@lru_cache(maxsize=1024)
def _keyword_pattern(keyword: str) -> re.Pattern:
    # Hebrew articles, conjunctions and prepositions attach to the following word.
    if re.match(r"[א-ת]", keyword):
        return re.compile(r"(?<!\w)[ובכלמהש]{0,3}" + re.escape(keyword) + r"[א-ת]*(?!\w)")
    return re.compile(r"(?<!\w)" + re.escape(keyword) + r"(?:s|es|ing|ed)?(?!\w)", re.I)


def task_affinity(agent: Agent, clause: str) -> int:
    return sum(bool(_keyword_pattern(keyword).search(clause)) for keyword in agent.keywords)


def _clause(text: str) -> str:
    cleaned = _LEAD.sub("", text.strip(" \t\r\n,;:."))
    return cleaned.removeprefix("אני רוצה ש").removeprefix("אשמח ש")


def route_goal(goal: str, registry: AgentRegistry, *, needs_memory: bool) -> RoutingDecision:
    text = _clause(goal)
    items = list(LIST_ITEM.finditer(text))
    if items:
        heading = text[:items[0].start()].strip()
        if not heading or _TASK_LIST_HEADER.fullmatch(heading):
            tasks = tuple(_clause(item[1]) for item in items)
            ordered = any(_ORDER.match(task) for task in tasks[1:])
            if ordered:
                tasks = tuple(_clause(_ORDER.sub("", task, count=1)) if _ORDER.match(task) else task
                              for task in tasks)
            if len(tasks) >= 2 and all(tasks) and (heading or all(_ACTION.match(task) for task in tasks)):
                dependent = ordered or any(_PREVIOUS_RESULT.search(task) for task in tasks[1:])
                return RoutingDecision("workflow" if dependent else "multi_agent", tasks)

    # Only task clauses in the opening instruction determine the shape of the work.
    # A quoted example or a list supplied as data can contain its own verbs.
    lines = text.splitlines()
    instruction = lines[0] if lines else ""
    for line in lines[1:]:
        if not _ORDER.match(line.strip()):
            break
        instruction += " " + line.strip()
    instruction = instruction.partition(":")[0]
    parts = tuple(_clause(part) for part in _ORDER.split(instruction))
    if len(parts) > 1 and all(_ACTION.match(part) for part in parts):
        return RoutingDecision("workflow", parts)
    if needs_memory:
        return RoutingDecision("workflow" if _ORDER.search(instruction) else "specialist")

    request = _clause(_PARALLEL.sub("", instruction))
    parts = tuple(_clause(part) for part in _COORDINATE.split(request))
    if len(parts) > 1 and all(_ACTION.match(part) for part in parts):
        if _PARALLEL.search(instruction):
            return RoutingDecision("multi_agent", parts)
        # Separate actions can span known domains or require roles outside the registry.
        domains = []
        for part in parts:
            best = max(registry.ranked(part), key=lambda agent: task_affinity(agent, part))
            if task_affinity(best, part):
                domains.append(best.id)
        if len(set(domains)) == len(parts) or len(domains) < len(parts):
            ordered = any(_PREVIOUS_RESULT.search(part) for part in parts[1:])
            return RoutingDecision("workflow" if ordered else "multi_agent", parts)

    if _ACTION.match(instruction) or len(instruction) > 600:
        if any(task_affinity(agent, instruction) for agent in registry.ranked(instruction)):
            if _ACTION.match(instruction):
                return RoutingDecision("specialist", (instruction,))
            # A long domain brief can benefit from a model proposal before choosing roles.
            return RoutingDecision("specialist")
    return RoutingDecision("direct")
