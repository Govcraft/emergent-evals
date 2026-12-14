import argparse
from pathlib import Path
from .core import run

p = argparse.ArgumentParser()
commands = p.add_subparsers(dest="command", required=True)
r = commands.add_parser("run")
r.add_argument("directory", type=Path)
r.add_argument("--spec", type=Path, default=Path("experiments/authorization.toml"))
r.add_argument("--subject")
r.add_argument("--adaptive", action="store_true")
a = p.parse_args()
if a.command == "run":
    run(a.spec, a.directory.resolve(), "adaptive" if a.adaptive else "scripted", a.subject)
