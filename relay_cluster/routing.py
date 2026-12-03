"""Hard resource admission and cautiously weighted, version-specific model evidence."""

from .contracts import KINDS

ONLINE_SECONDS = 45
LEASE_SECONDS = 15
_MODEL_FIELDS = frozenset({"model_name", "model_digest", "context_tokens", "language"})


def model_context(pin, *, learning=False):
    return (pin.get("learning_context_tokens", pin.get("context_tokens")) if learning else pin.get("context_tokens")) or 0


def model_options(task, worker):
    req = task["requirements"]
    host = worker["hardware"]
    if (task["kind"] not in KINDS or task["kind"] not in worker["kinds"]
            or task["max_tokens"] > worker["max_tokens"]
            or req.get("revision", worker["revision"]) != worker["revision"]
            or req.get("worker_id", worker["id"]) != worker["id"]):
        return []
    for resource in ("ram_mib", "vram_mib"):
        floor = req.get("min_" + resource, 0)
        installed = host.get(resource) or 0
        free = host.get("available_" + resource)
        if floor > (min(installed, free) if free is not None else installed):
            return []
    if task["kind"] == "workflow" and task["payload"]["mode"] not in host.get("workflow_modes", ()):
        return []
    learning = task["kind"] == "learning"
    if learning:
        capability = host.get("learning", {})
        if (capability.get("ready") is not True or capability["max_tokens"] < task["max_tokens"]
                or capability["max_seconds"] < task["timeout_seconds"]):
            return []
    strategy_job = task["kind"] == "evaluation" and "strategy" in task["payload"]
    if strategy_job and host.get("strategy_evaluation") is not True:
        return []
    use_model = strategy_job or task["kind"] in {"prompt", "workflow"} or bool(req.keys() & _MODEL_FIELDS)
    if not use_model:
        return [None]
    if task["kind"] == "fixture":
        return []
    return [model for model in worker["models"]
            if (not req.get("model_name") or model["name"] == req["model_name"])
            and (not req.get("model_digest") or model["digest"] == req["model_digest"])
            and (not req.get("language") or req["language"] in model.get("languages", []))
            and model_context(model, learning=learning) >= req.get("context_tokens", 0)]


def select_model(conn, worker, task, options):
    if options == [None]:
        return None
    family = task["requirements"].get("benchmark_family")
    if not family:
        return sorted(options, key=lambda model: model["name"])[0]
    rows = conn.execute(
        """SELECT body FROM evaluations
           WHERE project=%s AND body->>'node'=%s AND body->>'revision'=%s
             AND body->>'evidence'='local_model' AND body->>'mode'='model'
             AND body->>'dirty'='false' AND NOT (body ? 'strategy')
           ORDER BY received_at DESC LIMIT 30""",
        (task["project"], worker["id"], worker["revision"]),
    ).fetchall()
    host = worker["hardware"]
    comparable = [row["body"] for row in rows if all(row["body"]["hardware"].get(key) == host.get(host_key)
                   for key, host_key in (("system", "os"), ("machine", "arch"), ("cpus", "cpu_cores"), ("ram_mib", "ram_mib")))]
    # Use a single matching measured report per model. Several reruns of the same
    # queue must not multiply confidence. An unmeasured model gets a neutral prior.
    def rank(model):
        for receipt in comparable:
            row = receipt["families"].get(str(family))
            if (receipt["model"] == model["name"] and receipt["model_digest"] == model["digest"]
                    and row and row["scored"] >= 6):
                return (-(row["passed"] + 3) / (row["scored"] + 6),
                        receipt["wall_ms"] / sum(receipt["outcomes"].values()), model["name"])
        return (-.5, float("inf"), model["name"])
    return min(options, key=rank)
