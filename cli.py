"""CLI entrypoint for AI Autonomous Revenue Engine PRO."""
import argparse
import json

import uvicorn

from agents import generate_opportunity_draft, seed_core_commercial_drafts
from db import init_db
from engine import run_live_discovery


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Autonomous Revenue Engine PRO")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="Initialize SQLite DB, platforms, priors, and core drafts")
    sub.add_parser("scan", help="Run live discovery + compliance + EV scoring across all public APIs")
    d = sub.add_parser("draft", help="Generate draft-only pitch/submission packet for an opportunity ID")
    d.add_argument("opportunity_id")
    s = sub.add_parser("serve", help="Launch FastAPI command dashboard + x402 agent commerce server")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()

    init_db()
    if args.cmd == "init":
        drafts = seed_core_commercial_drafts()
        print(json.dumps({"ok": True, "drafts_seeded": len(drafts)}, indent=2))
    elif args.cmd == "scan":
        seed_core_commercial_drafts()
        res = run_live_discovery()
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.cmd == "draft":
        res = generate_opportunity_draft(args.opportunity_id)
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.cmd == "serve":
        uvicorn.run("app:app", host=args.host, port=args.port, workers=1, log_level="info")


if __name__ == "__main__":
    main()
