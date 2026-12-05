"""Start Folio on this computer and open it once its workspace API and health check respond."""
import ast
import json
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener


def expected_build(base=None):
    root = Path(base) if base else Path(__file__).resolve().parent
    app_file = root / "app.py"
    try:
        tree = ast.parse(app_file.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "BUILD":
                    try:
                        value = ast.literal_eval(node.value)
                    except (ValueError, SyntaxError):
                        return None
                    return str(value) if value is not None else None
    return None


def _same_path(left, right):
    if not left or not right:
        return False
    return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(str(Path(right).resolve()))


def _resolve_health_db(health):
    raw = health.get("db_resolved") or health.get("db")
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute() and health.get("root"):
        path = Path(health["root"]) / path
    return path.resolve()


def probe_server(url, expected_db=None, expected_build_id=None, expected_root=None):
    base_url = url.rstrip("/") + "/"
    base = Path(__file__).resolve().parent
    exp_db = Path(expected_db) if expected_db else Path(os.environ.get("ATLAS_DB", base / "data" / "workspace.sqlite"))
    exp_db = exp_db.resolve()
    exp_root = Path(expected_root).resolve() if expected_root else base.resolve()
    exp_build = expected_build_id if expected_build_id is not None else expected_build(base)
    client = build_opener(ProxyHandler({}))
    try:
        with client.open(base_url, timeout=1) as page:
            head = page.read(4096)
            if b"<title>Folio " not in head and b"<title>BuddyK-RAG " not in head:
                return "mismatch", f"Another service is already responding at {base_url}."
        with client.open(base_url + "api/workspaces", timeout=1) as response:
            rooms = json.load(response)
        if not (isinstance(rooms, list) and any("name" in w and "id" in w for w in rooms)):
            return "mismatch", f"The server at {base_url} did not return a valid Folio workspace list."
        with client.open(base_url + "api/health", timeout=1) as response:
            health = json.load(response)
    except HTTPError as exc:
        return "mismatch", f"An incompatible server at {base_url} returned HTTP {exc.code} for {exc.geturl()}."
    except (URLError, TimeoutError):
        return "down", ""
    except (OSError, ValueError, TypeError) as exc:
        return "mismatch", f"Unexpected response from {base_url}: {exc}"

    if not isinstance(health, dict) or health.get("ok") is not True:
        return "mismatch", f"The server at {base_url} failed the /api/health check."
    actual_db = _resolve_health_db(health)
    if not _same_path(actual_db, exp_db):
        return (
            "mismatch",
            f"Another Folio server (pid={health.get('pid')}) is already running at {base_url} "
            f"with database {actual_db}, expected {exp_db}. Stop it or set ATLAS_PORT.",
        )
    if health.get("root") and not _same_path(health.get("root"), exp_root):
        return (
            "mismatch",
            f"Another Folio server (pid={health.get('pid')}) is already running at {base_url} "
            f"from {health.get('root')}, expected {exp_root}. Stop it or set ATLAS_PORT.",
        )
    if exp_build is not None and health.get("build") != exp_build:
        return (
            "mismatch",
            f"A different Folio build ({health.get('build')}) is already running at {base_url}, "
            f"expected {exp_build}. Restart the running server or set ATLAS_PORT.",
        )
    return "ready", ""


def ready(url, expected_db=None, expected_build_id=None, expected_root=None):
    status, _ = probe_server(
        url,
        expected_db=expected_db,
        expected_build_id=expected_build_id,
        expected_root=expected_root,
    )
    return status == "ready"


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Start and open Folio workspace.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("ATLAS_PORT", "7864")), help="Port to bind/check")
    parser.add_argument("--host", default=os.environ.get("ATLAS_HOST", "127.0.0.1"), help="Host interface")
    parser.add_argument("--db", default="", help="Override ATLAS_DB SQLite file path")
    parser.add_argument("--no-browser", action="store_true", help="Start server without opening a browser tab")
    parser.add_argument("--settings", action="store_true", help="Open directly in Settings view")
    parser.add_argument("--diagnostics", action="store_true", help="Print environment and OCR engine diagnostics")
    args = parser.parse_args([] if argv is None else argv)

    base = Path(__file__).resolve().parent
    if args.diagnostics:
        import ingest

        print(json.dumps({"root": str(base), "python": sys.version, "ocr": ingest.ocr_diagnostics()}, indent=2))
        return 0

    if args.db:
        os.environ["ATLAS_DB"] = str(Path(args.db).resolve())
    os.environ["ATLAS_PORT"] = str(args.port)
    os.environ["ATLAS_HOST"] = args.host
    probe_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    url = f"http://{probe_host}:{args.port}/"
    start_settings = args.settings or os.getenv("FOLIO_START_VIEW") == "settings"
    target = url + "?view=settings" if start_settings else url
    child = None
    try:
        status, detail = probe_server(url, expected_db=os.environ.get("ATLAS_DB") or None)
        if status == "mismatch":
            raise SystemExit(detail)
        if status != "ready":
            print("Starting Folio on this computer...", flush=True)
            child = subprocess.Popen([sys.executable, str(base / "app.py")], cwd=base, env=os.environ.copy())
            deadline = time.monotonic() + 120
            while not ready(url, expected_db=os.environ.get("ATLAS_DB") or None):
                if child.poll() is not None:
                    raise SystemExit("Folio could not start. See the error above.")
                if time.monotonic() >= deadline:
                    raise SystemExit("Folio's workspace did not respond within two minutes.")
                time.sleep(0.4)
        print(f"Open {target} in your browser. Keep this window open while using Folio.", flush=True)
        if not args.no_browser:
            try:
                opened = webbrowser.open(target, new=2)
            except webbrowser.Error:
                opened = False
            if not opened:
                print(f"Browser launch did not succeed automatically. Open {target} manually.", flush=True)
        if child:
            child.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if child and child.poll() is None:
            child.terminate()
            child.wait()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]) or 0)
