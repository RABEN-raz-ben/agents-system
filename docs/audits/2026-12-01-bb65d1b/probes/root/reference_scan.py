"""Find top-level helpers whose name only appears once in tracked Python, JS or documentation."""
import ast
from collections import Counter
import json
from pathlib import Path
import re
import subprocess

paths = [Path(p) for p in subprocess.check_output(["git","ls-files","*.py","*.js","*.md"],text=True).splitlines()]
references = Counter(word for p in paths for word in re.findall(r"\b[A-Za-z_]\w*\b",p.read_text()))
roots = set("agents automation backend execution integrations lab memory models monitoring orchestration security tools".split())
print(json.dumps([f"{p}:{n.lineno} {n.name}" for p in paths if p.parts[0] in roots and p.suffix == ".py"
                  for n in ast.parse(p.read_text()).body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))
                  and not n.decorator_list and references[n.name] == 1]))
