"""splat-trails: start the app, or build a project from the command line."""
from __future__ import annotations

import argparse
import threading
import time
import webbrowser
from pathlib import Path

from . import __version__, sharp_model

DEFAULT_WORKSPACE = Path.home() / "SplatTrails"


def main() -> None:
    ap = argparse.ArgumentParser(prog="splat-trails", description="Turn a locked-off video into a 3D time trail of Gaussian splats.")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE, help="where projects live (default ~/SplatTrails)")
    sub = ap.add_subparsers(dest="cmd")

    app = sub.add_parser("app", help="start the app in your browser (the default)")
    app.add_argument("--port", type=int, default=8765)
    app.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to reach it from a tablet on the same network")
    app.add_argument("--no-browser", action="store_true")

    b = sub.add_parser("build", help="build a project without the app")
    b.add_argument("video", type=Path)
    b.add_argument("--name", required=True)
    b.add_argument("--start", type=float)
    b.add_argument("--end", type=float)
    b.add_argument("--fps", type=float)
    b.add_argument("--lens-mm", type=float, dest="lens_mm")
    b.add_argument("--step", type=int)
    b.add_argument("--splat-size", type=float, dest="splat_size")

    sub.add_parser("accept-license", help="read and accept Apple's SHARP model licence (research use only)")

    a = ap.parse_args()
    if a.cmd == "accept-license":
        return accept_license_cli()
    if a.cmd == "build":
        return build_cli(a)
    port, host = getattr(a, "port", 8765), getattr(a, "host", "127.0.0.1")
    from .server import serve
    srv = serve(a.workspace, host, port)
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}/"
    print(f"Splat Trails {__version__}: {url}  (projects in {a.workspace}; Ctrl-C to quit)")
    if not getattr(a, "no_browser", False):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print()


def accept_license_cli() -> None:
    print("SHARP's weights are Apple's 'Machine Learning Research Model', licensed for research purposes only:")
    print("non-commercial scientific research and academic development. Full terms:", sharp_model.LICENSE_URL)
    if input("Do you accept these terms? [y/N] ").strip().lower() == "y":
        sharp_model.accept_license()
        print("Accepted.")


def build_cli(a) -> None:
    from .pipeline import Project, Runner
    p = Project.create(a.workspace, a.name)
    if not p.video or p.video.resolve() != a.video.resolve():
        p.set_video(a.video.resolve())
    p.update_settings({k: getattr(a, k) for k in ("start", "end", "fps", "lens_mm", "step", "splat_size") if getattr(a, k) is not None})
    if not sharp_model.license_accepted():
        accept_license_cli()
    r = Runner()
    r.start(p)
    last = ""
    while r.thread and r.thread.is_alive():
        s = r.snapshot()
        line = f"{s.get('label') or ''} {s.get('done', 0)}/{s.get('total', 0)}" + (f"  ~{s['eta']} s left" if s.get("eta") else "")
        if line != last:
            print("\r" + line.ljust(60), end="", flush=True)
            last = line
        time.sleep(0.5)
    s = r.snapshot()
    print("\n" + "\n".join(s.get("log", [])[-6:]))
    if s.get("error"):
        raise SystemExit(1)
    print(f"Done: open {p.root / 'export' / 'index.html'} through a web server, or run `splat-trails` and pick '{p.name}'.")


if __name__ == "__main__":
    main()
