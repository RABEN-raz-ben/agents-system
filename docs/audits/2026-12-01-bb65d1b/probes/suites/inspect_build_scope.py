"""Examine the explicit build claim and the controller's normal entry point without executing project sources."""
import ast
import json
from hashlib import sha256
from pathlib import Path
root=Path("output/phase15-audit-bb65d1b/suites")
website=Path("scripts/accept_website.py")
old=Path("scripts/accept_engineering.py")
schema=Path("backend/engineering.py")
def assignment(tree,name):
    return next(n.value for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(i,ast.Name) and i.id==name for i in n.targets))
w=ast.parse(website.read_bytes());o=ast.parse(old.read_bytes())
fields=ast.literal_eval(assignment(w,"FILES"))
goal=ast.literal_eval(assignment(w,"GOAL"))
old_goal=ast.literal_eval(assignment(o,"STATIC"))
src=old.read_text()
out={"new_gate_files":sorted(fields),"new_goal_explicitly_excludes_build_script":"no packages, build script" in goal.lower(),
     "old_goal_requires_npm_build":"npm build command" in old_goal,
     "old_gate_checks_successful_build_and_output":'["npm", "run", "build"]' in src and '"dist/index.html" in item["outputs"]' in src,
     "framework_route":"application.rollback" in schema.read_text(),
     "checked_files":{str(p):sha256(p.read_bytes()).hexdigest() for p in (website,old,schema)}}
assert out["new_goal_explicitly_excludes_build_script"] and out["old_gate_checks_successful_build_and_output"]
with (root/"build-scope.json").open("x") as target: json.dump(out,target,indent=2); target.write("\n")
