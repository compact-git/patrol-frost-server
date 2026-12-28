#!/usr/bin/env python3
"""Patrol Frost Server — 起動。見回りの予定と画面(既定 0.0.0.0:8585)を動かす。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import aitools  # noqa: E402
import engine  # noqa: E402
import store  # noqa: E402
import updates  # noqa: E402
import web  # noqa: E402


def main():
    store.init()
    engine.start()
    aitools.start()
    updates.start()
    host = os.environ.get("PFS_LISTEN", "0.0.0.0")
    port = int(os.environ.get("PFS_LISTEN_PORT", "8585"))
    print(f"[patrol-frost] v{web.VERSION} を {host}:{port} で開始しました", flush=True)
    web.serve(host, port)


if __name__ == "__main__":
    main()
