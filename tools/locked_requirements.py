"""Print UmbrielMod's runtime dependencies from uv.lock as pip requirements
with hashes (for ``pip install --require-hashes --no-deps``).

install.sh uses this when uv is not available, so the pip fallback installs
exactly the locked, hash-checked versions. Standard library only.

    python3 tools/locked_requirements.py uv.lock
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path


def requirements(lock_path: Path, project: str = "umbrielmod") -> list[str]:
    lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    by_name: dict[str, list[dict]] = {}
    for pkg in lock.get("package", []):
        by_name.setdefault(pkg["name"], []).append(pkg)
    (root,) = by_name[project]
    todo = [d["name"] for d in root.get("dependencies", [])]
    seen: set[str] = set()
    lines = []
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        if len(by_name.get(name, [])) != 1:  # several versions (resolution forks): leave it to uv
            raise SystemExit(f"uv.lock: no single locked version of {name} – install uv instead")
        (pkg,) = by_name[name]
        files = [pkg.get("sdist", {}), *pkg.get("wheels", [])]
        hashes = [f["hash"] for f in files if f.get("hash")]
        if not hashes:
            raise SystemExit(f"uv.lock: no hashes for {name}")
        lines.append(f"{name}=={pkg['version']} " + " ".join(f"--hash={h}" for h in hashes))
        todo.extend(d["name"] for d in pkg.get("dependencies", []))
    return sorted(lines)


if __name__ == "__main__":
    print("\n".join(requirements(Path(sys.argv[1] if len(sys.argv) > 1 else "uv.lock"))))
