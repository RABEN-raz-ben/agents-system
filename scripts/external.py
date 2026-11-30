"""Review and submit one external inference request from a local owner terminal."""

import argparse
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import unicodedata
from urllib.parse import urlsplit

from memory.store import Store
from models import Gateway, ModelError, RunBudget
from models.budget import usd
from models.providers import chat_payload
from scripts.config import load_env


SYSTEM = "Answer the user message."
MAX_PROMPT_BYTES = 16_000


def display(value):
    """Keep arbitrary model/operator text from controlling the terminal."""
    text = json.dumps(value, ensure_ascii=False, indent=2)
    return "".join(
        json.dumps(c, ensure_ascii=True)[1:-1]
        if unicodedata.category(c) in {"Cf", "Cs"} or 0x7f <= ord(c) <= 0x9f
        or c in {"\u2028", "\u2029"} else c
        for c in text
    )


async def review(env, store, terminal_in, terminal_out, *, cap, max_output, transport=None):
    if not terminal_in.isatty() or not terminal_out.isatty():
        raise ValueError("External transfer requires an interactive local terminal")
    cap = usd(cap)
    if cap <= 0 or type(max_output) is not int or not 1 <= max_output <= 8192:
        raise ValueError("Supply a positive USD ceiling and an output limit between 1 and 8192")
    gateway = Gateway.from_env(
        {**env, "MODEL_PROVIDER": "external", "MODEL_ROUTES": "{}", "MODEL_FALLBACK": ""},
        transport=transport,
    )
    cfg = gateway.settings
    print("Enter the message to send (one line):", file=terminal_out, flush=True)
    raw = terminal_in.readline(MAX_PROMPT_BYTES + 2)
    prompt = raw.removesuffix("\n")
    if not prompt.strip() or len(prompt.encode()) > MAX_PROMPT_BYTES:
        raise ValueError("Message must contain 1–16000 UTF-8 bytes")
    payload = chat_payload(cfg.external_model, SYSTEM, prompt, max_output, external=True)
    receipt = secrets.token_hex(8)
    details = {
        "receipt": receipt, "host": urlsplit(cfg.external_url).netloc, "model": cfg.external_model,
        "max_usd": str(cap), "max_output_tokens": max_output,
        "input_usd_per_million": str(cfg.input_price), "output_usd_per_million": str(cfg.output_price),
    }
    print("HTTPS destination", cfg.external_url + "/chat/completions", file=terminal_out)
    print("Exact JSON request", display(payload), file=terminal_out)
    print(f"USD ceiling {cap} at configured prices per million tokens "
          f"(input {cfg.input_price}, output {cfg.output_price}).", file=terminal_out)
    print("Prices are operator supplied. A lost receipt is charged against the local allowance.",
          file=terminal_out)
    confirmation = "SEND " + receipt
    print(f"To approve this transfer and spend, type {confirmation}", file=terminal_out, flush=True)
    if terminal_in.readline(64).rstrip("\r\n") != confirmation:
        store.audit("owner", "external.declined", details)
        print("Transfer declined.", file=terminal_out)
        return 1

    # Audit before dispatch. A crash after approval leaves an unmatched receipt, never an automatic retry.
    store.audit("owner", "external.approved", details)
    budget = RunBudget(max_tokens=MAX_PROMPT_BYTES + len(SYSTEM) + 64 + max_output,
                       max_cost_usd=cap, timeout_seconds=cfg.timeout)
    try:
        result = await gateway.generate(agent="owner", system=SYSTEM, prompt=prompt, budget=budget,
                                        max_output_tokens=max_output, allow_external=True)
    except BaseException:
        store.audit("owner", "external.failed", {"receipt": receipt, "usage": budget.snapshot()})
        raise
    store.audit("owner", "external.completed", {"receipt": receipt, "usage": budget.snapshot(),
                                                 "estimated": result.estimated})
    print(display(result.text), file=terminal_out)
    print(f"Local charge USD {result.cost_usd:.8f}. Receipt {receipt}.", file=terminal_out)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-usd", required=True, help="USD ceiling for this single dispatch")
    parser.add_argument("--max-output-tokens", type=int, default=256)
    args = parser.parse_args(argv)
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ValueError("Use the owner CLI interactively in a terminal")
        load_env()
        path = Path(os.environ.get("DATA_DIR", ".data")).resolve() / "workbench.sqlite3"
        with closing(Store(path)) as store:
            return asyncio.run(review(os.environ, store, sys.stdin, sys.stdout,
                                      cap=args.max_usd, max_output=args.max_output_tokens))
    except (ValueError, ModelError, OSError, sqlite3.Error) as exc:
        print(f"External request stopped. {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
