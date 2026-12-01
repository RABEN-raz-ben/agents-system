"""Generate one pure text-normalization change using Relay's repository engineering controller."""

import ast
import asyncio
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import threading

import httpx

from agents import AgentRegistry
from execution.broker import Broker
from execution.protocol import ExecutionError, fingerprint, source_revision
from execution.repository_edits import prepare_repository_edits
from execution.sandbox import ContainerSandbox
from models import Gateway, RunBudget
from orchestration.repository_agent import RepositoryAgent

from .local_inventory import installed_identities
from .workspace import TARGET


MODULE = "normalization.py"
TEST = "test_normalization.py"
PROJECT = "lab-normalization"
HELPER_NAME = "normalize_search_text"
SOURCE = b"def normalize_search_text(text):\n    return text.casefold()\n"
TOKENIZER = b"\ndef tokens(text):\n"
CALL = b"    for match in WORDS.finditer(text.casefold()):"
REPLACEMENT = b"    for match in WORDS.finditer(normalize_search_text(text)):"
CHECKS = '''import unittest
from normalization import normalize_search_text


class TextTests(unittest.TestCase):
    def test_casefold(self):
        self.assertEqual(normalize_search_text("AbC"), "abc")

    def test_unpointed(self):
        self.assertEqual(normalize_search_text("יום 72"), "יום 72")

    def test_empty(self):
        self.assertEqual(normalize_search_text(""), "")
'''
HEBREW_CHECK = '''
    def test_optional_marks(self):
        self.assertEqual(normalize_search_text("יוֹם"), normalize_search_text("יום"))
'''
GOALS = {
    "hebrew_niqqud": "Pointed and unpointed Hebrew words should have the same searchable spelling.",
    "retrieval_recall": "Review normalization of queries and document text to improve matches across conventional spelling variants.",
}
_OPERATIONS = frozenset({"repository.inspect", "repository.explore", "repository.verify"})


@dataclass(frozen=True)
class GeneratedCandidate:
    source: bytes
    evidence: dict


def engineering_runtime(gateway, sandbox):
    if type(gateway) is not Gateway:
        raise ValueError("Use the configured local Relay gateway")
    cfg = gateway.settings
    if (cfg.provider != "local" or cfg.fallback or cfg.routes or cfg.external_key or cfg.external_url
            or cfg.local_catalog or cfg.local_models or not cfg.require_local_response_model
            or re.fullmatch(r"http://(?:127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?/v1", cfg.local_url) is None
            or re.search(r"(?:^|[-._:/])cloud(?:$|[-._:/])", cfg.local_model, re.I)):
        raise ValueError("Use a single identified, local loopback model with no external routing")
    fixture = isinstance(gateway._transport, httpx.MockTransport)
    if gateway._transport is not None and not fixture:
        raise ValueError("Use a literal loopback endpoint or deterministic offline fixture")
    if type(sandbox) is ContainerSandbox:
        return "immutable_oci"
    if fixture and getattr(sandbox, "simulated", False) is True:
        return "simulated_fixture"
    raise ValueError("Software verification requires the enforcing immutable OCI sandbox")


def _literal(node, maximum):
    return isinstance(node, ast.Constant) and type(node.value) is str and len(node.value) <= maximum


def _predicate(node, char):
    """One character compared with bounded literal Unicode values."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _predicate(node.operand, char)
    if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
        return all(_predicate(test, char) for test in node.values)
    if isinstance(node, ast.Compare):
        values = [node.left, *node.comparators]
        return (all(isinstance(op, (ast.In, ast.NotIn, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for op in node.ops)
                and any(isinstance(value, ast.Name) and value.id == char for value in values)
                and all(_literal(value, 256) or isinstance(value, ast.Name) and value.id == char for value in values))
    return False


def _text_expression(node, names):
    if isinstance(node, ast.Name):
        return node.id in names
    if not isinstance(node, ast.Call) or node.keywords or not isinstance(node.func, ast.Attribute):
        return False
    base, method = node.func.value, node.func.attr
    args = node.args
    if method == "join":
        if (not _literal(base, 0) or len(args) != 1 or not isinstance(args[0], (ast.GeneratorExp, ast.ListComp))
                or len(args[0].generators) != 1):
            return False
        sequence = args[0]
        loop = sequence.generators[0]
        return (not loop.is_async and isinstance(loop.target, ast.Name) and isinstance(sequence.elt, ast.Name)
                and loop.target.id == sequence.elt.id and loop.target.id not in names and bool(loop.ifs)
                and all(_predicate(check, loop.target.id) for check in loop.ifs) and _text_expression(loop.iter, names))
    if not _text_expression(base, names):
        return False
    if method in {"casefold", "lower", "strip", "lstrip", "rstrip"}:
        return not args
    if method == "replace":
        return (len(args) == 2 and all(_literal(arg, 64) for arg in args)
                and 0 < len(args[0].value) and len(args[1].value) <= len(args[0].value))
    return False


def _normalizer(module):
    if len(module) > 4096:
        raise ValueError("Generated normalization function is too large")
    module_text = module.decode("utf-8")
    tree = ast.parse(module_text)
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        raise ValueError("Expected one pure normalization function")
    fn = tree.body[0]
    signature = ast.parse(SOURCE).body[0]
    if (fn.name != HELPER_NAME or ast.dump(fn.args) != ast.dump(signature.args) or fn.returns or fn.decorator_list
            or fn.type_params or len(list(ast.walk(fn))) > 160 or not 1 <= len(fn.body) <= 7):
        raise ValueError("The normalization function must preserve its reviewed interface")
    names = {"text"}
    for statement in fn.body[:-1]:
        if (not isinstance(statement, ast.Assign) or len(statement.targets) != 1
                or not isinstance(statement.targets[0], ast.Name) or not _text_expression(statement.value, names)):
            raise ValueError("Only pure local text transformations are permitted")
        names.add(statement.targets[0].id)
    result = fn.body[-1]
    if not isinstance(result, ast.Return) or not _text_expression(result.value, names):
        raise ValueError("The candidate must return a bounded transformation of its input")
    return fn, ast.get_source_segment(module_text, fn).encode()


def _attach(source, module):
    # The checkout is accessible only to trusted lab code. The engineer receives the
    # projected pure function and public contract. It never receives a worktree path.
    if source.count(TOKENIZER) != 1 or source.count(CALL) != 1 or HELPER_NAME.encode() in source:
        raise ValueError("The reviewed tokenizer no longer matches the supported normalization boundary")
    tokens = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == "tokens"]
    line = source.count(b"\n", 0, source.index(CALL)) + 1
    iterator = ast.parse("WORDS.finditer(text.casefold())", mode="eval").body
    if (len(tokens) != 1 or not any(isinstance(node, ast.For) and node.lineno == line and
                                    ast.dump(node.iter) == ast.dump(iterator) for node in tokens[0].body)):
        raise ValueError("The reviewed normalization call must belong to the tokenizer")
    fn, function = _normalizer(module)
    # Rewire the original call before attaching any generated text; a string or comment
    # in the engineer's function must never become another replacement target.
    rewired = source.replace(CALL, REPLACEMENT)
    result = rewired.replace(TOKENIZER, b"\n" + function + b"\n\n" + TOKENIZER)
    output = ast.parse(result)
    helpers = [node for node in output.body if isinstance(node, ast.FunctionDef) and node.name == HELPER_NAME]
    if len(helpers) != 1 or ast.dump(helpers[0]) != ast.dump(fn):
        raise ValueError("Projected function changed during patch assembly")
    output.body.remove(helpers[0])
    if ast.dump(output) != ast.dump(ast.parse(rewired)):
        raise ValueError("Candidate changes exceed the reviewed normalization boundary")
    return result


class _ReviewBroker:
    def __init__(self, broker, files):
        self.broker = broker
        self.files = files

    async def call(self, project, operation, args):
        if project != PROJECT or operation not in _OPERATIONS or args.get("editable_paths") != [MODULE]:
            raise ExecutionError("capability_denied", "Operation outside the laboratory engineering scope")
        if args.get("edits"):
            proposed = prepare_repository_edits(self.files, args["edits"], {MODULE})
            try:
                _normalizer(proposed[MODULE])
            except ValueError:
                raise ExecutionError("invalid_source", "Edit exceeds the permitted pure text transformations") from None
        stopped = threading.Event()
        worker = asyncio.create_task(asyncio.to_thread(self.broker.dispatch, project, operation, args, cancel=stopped))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            stopped.set()
            await asyncio.gather(worker, return_exceptions=True)
            raise


async def generate_candidate(workspace, sandbox, gateway, *, category="hebrew_niqqud", max_tokens=12000, timeout=90):
    """Return reviewable source and provenance. Candidate code runs only in the sandbox."""
    if (category not in GOALS or type(max_tokens) is not int or not 3000 <= max_tokens <= 18000
            or type(timeout) is not int or not 1 <= timeout <= 125):
        raise ValueError("Invalid laboratory engineering scope or budget")
    runtime = engineering_runtime(gateway, sandbox)
    model = gateway.settings.local_model
    model_digest = None
    if gateway._transport is None:
        pins = await asyncio.to_thread(installed_identities, gateway.settings.local_url, [model])
        model_digest = pins.get(model)
        if not model_digest:
            raise ExecutionError("model_unavailable", "The approved local generation model is unavailable")
    if runtime == "immutable_oci":
        await asyncio.to_thread(sandbox.check_available)
    baseline = workspace.baseline()
    _attach(baseline, SOURCE)
    checks = CHECKS + (HEBREW_CHECK if category == "hebrew_niqqud" else "")
    files = {MODULE: SOURCE, TEST: checks.encode()}
    budget = RunBudget(max_tokens=max_tokens, max_cost_usd=0, timeout_seconds=timeout)
    # The broker's source, Git metadata and proof journal disappear after this run.
    checkpoint = None

    def persist(cursor):
        nonlocal checkpoint
        checkpoint = cursor

    with TemporaryDirectory(prefix="engineering-", dir=workspace.root) as directory:
        broker = Broker(Path(directory), sandbox, None)
        broker.dispatch(PROJECT, "files.import", {"files": {k: v.decode() for k, v in files.items()}})
        engineer = RepositoryAgent(_ReviewBroker(broker, files), gateway, AgentRegistry.load())
        result = await engineer.run(project=PROJECT,
            goal=(f"{GOALS[category]} Edit only the body of normalize_search_text(text) in normalization.py. "
                  "Preserve case folding and unpointed text. Use local assignments and a returned input-derived string. "
                  "Permitted transforms are casefold, lower, whitespace stripping, nonexpanding literal replace, "
                  "and empty-string join of characters filtered by comparison to literal Unicode characters or ranges. "
                  "The input is shared by document and query tokenization."),
            scope={"editable_paths": [MODULE]}, budget=budget, emit=lambda *_: None, persist=persist)
        candidate = prepare_repository_edits(files, checkpoint["edits"], {MODULE})
        proof = result["repository"]["adoption"]
        if (checkpoint["stage"] != "complete" or proof["base_revision"] != source_revision(files, {})
                or proof["candidate_revision"] != source_revision(candidate, {})
                or checkpoint["candidate"] != fingerprint(candidate) or candidate[MODULE] == SOURCE):
            raise ValueError("The engineer's candidate does not match its verified revision")
        joined = _attach(baseline, candidate[MODULE])
        if model_digest is not None:
            pins = await asyncio.to_thread(installed_identities, gateway.settings.local_url, [model])
            if pins.get(model) != model_digest:
                raise ExecutionError("model_identity_changed", "The local model identity changed during generation")
        evidence = {
            "method": "relay_repository_agent", "category": category,
            "model_source": "deterministic_fixture" if result["simulated"] else "local_inference",
            "model": model, "model_digest": model_digest, "runtime": runtime, "calls": checkpoint["model_calls"],
            "actions": result["repository"]["actions"], "repairs": result["repository"]["repairs"],
            "budget": budget.snapshot(), "limits": checkpoint["limits"], "tests": result["verification"]["tests"],
            "base_commit": workspace.commit, "target": TARGET, "project_sha256": proof["candidate_revision"],
            "public_tests_sha256": sha256(files[TEST]).hexdigest(), "module_sha256": sha256(candidate[MODULE]).hexdigest(),
            "candidate_sha256": sha256(joined).hexdigest(), "publication": "review_only",
        }
        return GeneratedCandidate(joined, evidence)
