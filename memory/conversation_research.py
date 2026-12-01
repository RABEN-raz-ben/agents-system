"""Bind an integration receipt and its answer to the originating conversation turn."""

from .store import decoded, now, packed

_FAILURES = {
    "denied": "The administrator declined the web check.",
    "expired": "The web check approval expired. Send the question again to request a new review.",
    "invalidated": "The web integration or approval changed. Send the question again to request a new review.",
    "interrupted": "The web check was interrupted. Send the question again to request a new review.",
}


def review_changed(conversations, receipt, *, answer=None):
    """Called in the receipt writer's transaction, including for the first pending review."""
    if receipt["capability"] != "research.run":
        return
    db = conversations._db
    assert db.in_transaction
    run_id = receipt["id"]
    row = db.execute("""SELECT r.plan FROM conversation_runs r JOIN conversations c ON c.id=r.conversation
        WHERE r.id=? AND c.project=? AND r.status='running' AND json_extract(r.plan,'$.strategy')='research'""",
        (run_id, receipt["project"])).fetchone()
    if row is None:
        return
    plan = decoded(row, "plan")["plan"]
    plan["approval"] = {key: value for key, value in receipt.items() if key not in {"result", "error"}}
    db.execute("UPDATE conversation_runs SET plan=?,updated_at=? WHERE id=?", (packed(plan), now(), run_id))
    status = receipt["status"]
    conversations._event(run_id, "research.review", {"status": status, "approval": run_id})
    if status in {"pending", "executing"}:
        return
    if status == "completed":
        report = receipt["result"]
        result = {"answer": answer, "sources": report["sources"], "simulated": False,
                  "research": {"method": report["method"], "note_id": report["note_id"], "approval": run_id}}
        result["research"].update({key: report[key] for key in ("trace", "assessment") if key in report})
        if plan.get("public_subquestion"):
            result["research"]["scope"] = "public_subquestion"
            result["research"]["request_coverage"] = "partial"
            notice = ("נבדקה השאלה הציבורית שאושרה. התאמת הממצאים לנסיבות האישיות נותרה פתוחה."
                      if any("\u0590" <= ch <= "\u05ff" for ch in plan["public_subquestion"]) else
                      "This check covers the approved public question. Its application to your circumstances remains open.")
            result["answer"] = notice + "\n\n" + answer
        conversations._finish(run_id, "completed", result, None, None, None)
    else:
        message = (receipt.get("error") or {}).get("message") or _FAILURES.get(status, "The web check failed.")
        error = {"code": "research_" + status, "message": message, "retryable": False}
        provider_error = (receipt.get("error") or {}).get("code")
        if "trace" in (receipt.get("error") or {}):
            error["trace"] = receipt["error"]["trace"]
        if status == "failed" and provider_error in {"search_unavailable", "weather_unavailable", "no_sources",
                                                      "provider_unavailable", "provider_http_error", "timeout"}:
            error["code"] = "research_" + provider_error
        conversations._finish(run_id, "failed", None, error, None, None)


def expire_review(conversations, project, conversation):
    """Resolve an elapsed review before reading progress or accepting the next turn."""
    store, db = conversations._store, conversations._db
    with store._lock:
        expired = db.execute("""SELECT a.id FROM conversation_runs r
            JOIN integration_approvals a ON a.id=r.id
            WHERE r.conversation=? AND a.project=? AND r.status='running' AND a.status='pending'
            AND a.expires_at<=?""", (conversation, project, now())).fetchone()
        if expired:
            with store._write():
                row = db.execute("""UPDATE integration_approvals SET status='expired'
                    WHERE id=? AND status='pending' AND expires_at<=? RETURNING *""",
                    (expired["id"], now())).fetchone()
                if row is not None:
                    review_changed(conversations, _receipt(row))


def _receipt(row):
    receipt = decoded(row, "arguments", "destinations", "result", "error")
    receipt.pop("epoch")
    return receipt


def cancel_review(conversations, project, conversation, run_id, actor):
    with conversations._store._write():
        row = conversations._run_row(project, conversation, run_id, "r.plan,r.status")
        plan = decoded(row, "plan")["plan"]
        if not plan or plan.get("strategy") != "research" or row["status"] != "running":
            return False
        invalidated = conversations._db.execute("""UPDATE integration_approvals SET status='invalidated'
            WHERE project=? AND id=? AND status='pending'""", (project, run_id))
        if invalidated.rowcount:
            plan["approval"]["status"] = "invalidated"
            conversations._db.execute("UPDATE conversation_runs SET plan=? WHERE id=?", (packed(plan), run_id))
        conversations._finish(run_id, "cancelled", None, None, None, actor)
        return True
