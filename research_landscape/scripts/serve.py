#!/usr/bin/env python3
"""Serve the generated static site over HTTP."""

from __future__ import annotations

import argparse
import functools
import socket
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

from common import PROJECT_ROOT, load_site_config


def resolve_site_dir(site_cfg: Dict[str, Any], project_root: Path = PROJECT_ROOT) -> Path:
    output = str((site_cfg.get("site") or {}).get("output_dir") or "site")
    path = Path(output).expanduser()
    return path if path.is_absolute() else project_root / path


def lan_address() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return str(sock.getsockname()[0])
    except OSError:
        try:
            return str(socket.gethostbyname(socket.gethostname()))
        except OSError:
            return ""


class StaticHandler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


class StaticServer(ThreadingHTTPServer):
    allow_reuse_address = True


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the generated research landscape site.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port (default: 8000)")
    parser.add_argument("--dir", help="Serve this directory instead of site.output_dir")
    args = parser.parse_args()

    site_dir = Path(args.dir).expanduser().resolve() if args.dir else resolve_site_dir(load_site_config())
    if not site_dir.exists():
        print(f"Site directory not found: {site_dir}", file=sys.stderr)
        print("Run `make build` first.", file=sys.stderr)
        return 1
    if not (site_dir / "index.html").exists():
        print(f"Site directory has no index.html: {site_dir}", file=sys.stderr)
        print("Run `make build` first.", file=sys.stderr)
        return 1

    handler = functools.partial(StaticHandler, directory=str(site_dir))
    try:
        server = StaticServer((args.host, args.port), handler)
    except OSError as exc:
        print(f"Could not bind {args.host}:{args.port}: {exc}", file=sys.stderr)
        print("Try a different --port or stop the process using this port.", file=sys.stderr)
        return 1

    address = lan_address()
    print(f"Serving {site_dir}", flush=True)
    print(f"Local: http://127.0.0.1:{args.port}/", flush=True)
    if args.host in {"0.0.0.0", ""}:
        print(f"LAN:   http://{address or '<this-machine-ip>'}:{args.port}/", flush=True)
    else:
        print(f"Bound: http://{args.host}:{args.port}/", flush=True)
    print("Press Ctrl+C to stop.", flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
