#!/usr/bin/env python3
"""Load the shared coordinator at the exact commit pinned in .botmaster.json."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import uuid


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True, timeout=90).strip()


def main():
    root = Path(git(Path(__file__).resolve().parent, "rev-parse", "--show-toplevel"))
    config = json.loads((root / ".botmaster.json").read_text())
    commit, digest = config["tool_commit"], config["tool_sha256"]
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise RuntimeError("Invalid pinned tool identity")
    common = Path(git(root, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = root / common
    cache = common.resolve() / "botmaster" / "tool-cache"
    cache.mkdir(parents=True, exist_ok=True)
    script = cache / (commit + ".py")
    if not script.exists():
        store = cache / "source.git"
        if not store.exists():
            subprocess.run(["git", "init", "--bare", "--quiet", str(store)], check=True)
        # Private credentials use this host's configured Git transport; never copied to config.
        git(store, "fetch", "--quiet", "--depth=1", config["tool_url"], commit)
        data = subprocess.check_output(["git", "-C", str(store), "show",
                                        commit + ":coordination/botmaster.py"], timeout=45)
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError("Downloaded coordinator hash mismatch")
        temp = script.with_suffix("." + uuid.uuid4().hex + ".tmp")
        temp.write_bytes(data)
        os.replace(temp, script)
    if hashlib.sha256(script.read_bytes()).hexdigest() != digest:
        raise RuntimeError("Cached coordinator hash mismatch; remove only this cached file and retry")
    sys.argv = [str(script), "--repo", str(root), *sys.argv[1:]]
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print("botmaster bootstrap: " + str(exc), file=sys.stderr)
        sys.exit(1)
