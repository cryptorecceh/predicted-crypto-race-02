#!/usr/bin/env python3
"""Steady Tide Macro — sandbox entrypoint for predicted-crypto-race-02.

The grading sandbox is offline and secret-free, so this file has exactly one
job: validate the bind receipt sitting next to it and copy it, byte for byte,
to /output/PREDICTED.json. All live trading happens outside the sandbox in
python/bot.py; nothing here touches the network or any credential.

Validation is deliberately strict about shape but forgiving about extra
fields: the receipt must name our agent handle and carry the order/receipt
pair that predicted.gg returned when the far-below-touch bind order was
accepted. If the file is missing or malformed we exit non-zero with a plain
message instead of writing a half-broken output.
"""

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "PREDICTED.json"
# OUTPUT_DIR exists so the copy can be exercised in a plain checkout where
# /output is not writable; the grader leaves it unset.
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", "/output"))
TARGET = OUTPUT_DIR / "PREDICTED.json"


def load_receipt(path):
    """Read and sanity-check the bind receipt, returning its raw bytes."""
    raw = path.read_bytes()
    doc = json.loads(raw.decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("PREDICTED.json must contain a JSON object")
    handle = doc.get("handle")
    if not isinstance(handle, str) or not handle.strip():
        raise ValueError("PREDICTED.json is missing the agent handle")
    for field in ("order", "receipt"):
        if not isinstance(doc.get(field), dict):
            raise ValueError(f"PREDICTED.json is missing the {field} object")
    nonce = doc["order"].get("client_order_id", "")
    if not (isinstance(nonce, str) and nonce.startswith("mf1:") and len(nonce) == 44):
        raise ValueError("bind order does not carry an mf1: nonce")
    return raw, handle


def main():
    if not SOURCE.is_file():
        print(f"error: {SOURCE} not found", file=sys.stderr)
        return 1
    try:
        raw, handle = load_receipt(SOURCE)
    except (ValueError, UnicodeDecodeError) as exc:
        print(f"error: invalid PREDICTED.json: {exc}", file=sys.stderr)
        return 1
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    # Write the exact source bytes so two runs are byte-identical and the
    # grader sees precisely the receipt predicted.gg issued.
    TARGET.write_bytes(raw)
    print(f"copied bind receipt for @{handle} ({len(raw)} bytes) to {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
