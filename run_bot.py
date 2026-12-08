#!/usr/bin/env python3
"""Run the Telefy bot with a token supplied on stdin.

The token is read once, kept only in memory for this process, and
never written to a file or printed. Usage:
    python3 run_bot.py < token.txt
or pipe the token in via stdin.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

token = sys.stdin.read().strip()
if not token:
    print("No token supplied on stdin.", file=sys.stderr)
    raise SystemExit(2)

os.environ["TELEGRAM_BOT_TOKEN"] = token

import bot  # noqa: E402

if __name__ == "__main__":
    bot.main()
