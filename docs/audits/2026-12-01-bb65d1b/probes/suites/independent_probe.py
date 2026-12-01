"""Independent audit. Execute only evaluator-owned fixed synthetic snapshots, never model-provided source."""
import asyncio
import copy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from time import monotonic

sys.path.insert(0,str(Path.cwd()))
from execution.app_runtime import AppRuntime
from execution.protocol import ExecutionError, fingerprint
from execution.sandbox import SandboxResult
from scripts.accept_repository_model import FILES, REPAIR, FEATURE, action, seed, snapshot
from tests.test_app_runtime import SPEC
from tests.test_repository_workflow import RepositoryWorkflowTests


class TrustedCommand:
    def __init__(self):
        # The permitted source snapshots and owner tests are fixed before any model or broker runs.
        original = {k:v.encode() for k,v in FILES.items() if k.endswith(".py")}
        partial = {**original, "pricing.py": original["pricing.py"].replace(b"unit_cents + quantity",b"unit_cents * quantity")}
        repaired = {**partial, "invoice.py": partial["invoice.py"].replace(b") + quantity",b")")}
        feature = {**repaired,
              "pricing.py": repaired["pricing.py"].replace(b"return subtotal",b"return subtotal * (100 - percent) // 100"),
              "invoice.py": repaired["invoice.py"].replace(b"return line_cents(unit_cents, quantity)",
                                                         b"return discounted_cents(line_cents(unit_cents, quantity), percent)")}
        self.allowed = [original,partial,repaired,feature]
        self.rows = []

    def run(self, files, argv, **kwargs):
        if argv != ("python","-m","unittest","discover") or files not in self.allowed or kwargs.get("wheels"):
            raise ValueError("Unrecognized trial: refuse to execute source")
        stage = self.allowed.index(files)
        # Write the auditor's sealed copies, not values obtained from the broker.
        start = monotonic()
        with tempfile.TemporaryDirectory(prefix="relay-audit-trusted-") as temp:
            for k,v in self.allowed[stage].items():
                (Path(temp)/k).write_bytes(v)
            p = subprocess.run([sys.executable,"-I","-S","-B","-m","unittest","discover"],
                               cwd=temp,env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"},timeout=8,
                               capture_output=True,text=True,check=False)
        assert re.search(r"Ran 2 tests in [\d.]+s",p.stderr)
        failed = p.stderr.count("FAIL: test_")
        assert (p.returncode,failed) == [(1,2),(1,1),(0,0),(0,0)][stage]
        self.rows.append({"stage":stage,"exit":p.returncode,"tests":2,"failures":failed})
        return SandboxResult(p.returncode,p.stdout,p.stderr,{},max(1,int(1000*(monotonic()-start))))


async def trial():
    case = RepositoryWorkflowTests()
    case.setUp()
    case.sandbox = TrustedCommand()
    try:
        async with case.app() as api:
            chat = await seed(api)
            before = await snapshot(api)
            first = await case.run_turn(api,chat,REPAIR)
            proof1 = first["result"]["repository"]["adoption"]
            assert await snapshot(api) == before
            await action(api,"repository.adopt",proof1,approved=True)
            repaired = await snapshot(api)
            assert repaired != before and repaired["test_invoice.py"] == before["test_invoice.py"]
            second = await case.run_turn(api,chat,FEATURE)
            proof2 = second["result"]["repository"]["adoption"]
            assert proof2["base_revision"] == proof1["candidate_revision"]
            await action(api,"repository.adopt",proof2,approved=True)
            assert await snapshot(api) != repaired
            await action(api,"repository.rollback",proof2,approved=True)
            assert await snapshot(api) == repaired
            await action(api,"repository.rollback",proof1,approved=True)
            assert await snapshot(api) == before
            assert first["result"]["simulated"] and second["result"]["simulated"]
            return {"actual_unittest":case.sandbox.rows,"second_based_on_first":True,"exact_source_restored":True,
                    "model":"scripted","isolated_oci":False,"allowlist":"four exact trusted synthetic snapshots"}
    finally:
        case.doCleanups()


def app_surface():
    with tempfile.TemporaryDirectory(prefix="relay-audit-app-") as temp:
        runtime = AppRuntime(Path(temp))
        try:
            def adopt(spec,base):
                candidate=runtime.dispatch("sample","application.propose",{"spec":spec,"base_revision":base})
                proof={k:candidate[k] for k in ("base_revision","candidate_revision")}
                return runtime.dispatch("sample","application.adopt",proof)["revision"]
            first=adopt(SPEC,None)
            follow=copy.deepcopy(SPEC)
            follow["fields"].append({"key":"new_note","label":"New note","type":"text","required":False})
            second=adopt(follow,first)
            checks={}
            for op,args in (("application.rollback",{"revision":first}),
                            ("application.propose",{"base_revision":second,"spec":SPEC})):
                try:
                    runtime.dispatch("sample",op,args)
                    raise AssertionError("Unexpectedly allowed destructive downgrade")
                except ExecutionError as exc:
                    checks[op] = exc.code
            assert runtime.dispatch("sample","application.inspect",{})["revision"]==second
            return {"installed_two_revisions":True,"current_unchanged":True,"results":checks}
        finally:
            runtime.close()

result={"trusted_repository_probe":asyncio.run(trial()),"app_rollback_surface":app_surface()}
out=Path("output/phase15-audit-bb65d1b/suites/independent-detail.json")
with out.open("x") as f:
    json.dump(result,f,indent=2); f.write("\n")
print("Independent probe passed")
