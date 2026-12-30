#!/usr/bin/env python3
"""Lab stand-in for Docker Hub: a local registry for the images, a curl wrapper for the Hub API, a clock 400 days ahead."""

import json
import os
import sys
import tempfile
from pathlib import Path

import scratch_deletion_test as scratch
import verify_releases

BASE = os.environ.get("LAB_REGISTRY", "http://127.0.0.1:5000")
REPO = "lab/scratch"
FOLDER = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir(), "lab-hub")
STATE = FOLDER / "state.json"

CURL = """#!%(python)s
import json, subprocess, sys, urllib.request
args = sys.argv[1:]
url, output = args[-1], args[args.index("-o") + 1]
def get(path):
    return urllib.request.urlopen(urllib.request.Request("%(base)s/v2/%(repo)s" + path, headers={"Accept": %(types)r}))
if "/tags?" in url:
    tags = []
    for name in json.load(get("/tags/list"))["tags"]:
        answer = get("/manifests/" + name)
        images = [{"digest": c["digest"], "size": c["size"]} for c in json.load(answer)["manifests"]]
        tags.append({"name": name, "digest": answer.headers["Docker-Content-Digest"], "images": images,
                     "tag_last_pushed": "%(pushed)s"})
    open(output, "w").write(json.dumps({"count": len(tags), "next": None, "results": tags}))
    print(200, end="")
elif "hub.docker.com" in url or "auth.docker.io" in url:
    open(output, "w").write('{"token": "lab"}')
    print(200, end="")
elif url.startswith("https://registry-1.docker.io/v2/%(repo)s/"):
    args[-1] = url.replace("https://registry-1.docker.io", "%(base)s")
    sys.exit(subprocess.call(["/usr/bin/curl"] + args))
else:
    sys.exit("lab: refused " + url)
"""
CLOCK = "#!/bin/sh\necho $(($(/bin/date +%%s) + %d))\n" % (scratch.DAYS_AHEAD * 86400)


def registry():
    verify_releases.REGISTRY = BASE
    verify_releases.Registry.bearer = lambda self: "lab"
    return scratch.ScratchRegistry(REPO)


def seed():
    keep, gone = scratch.push_images(registry())
    (FOLDER / "bin").mkdir(parents=True, exist_ok=True)
    pushed = scratch.time.strftime("%Y-%m-%dT%H:%M:%S.0Z", scratch.time.gmtime())
    values = {"python": sys.executable, "base": BASE, "repo": REPO, "types": verify_releases.MANIFEST_TYPES, "pushed": pushed}
    for name, source in (("curl", CURL % values), ("date", CLOCK)):
        (FOLDER / "bin" / name).write_text(source)
        (FOLDER / "bin" / name).chmod(0o755)
    STATE.write_text(json.dumps({"keep": keep, "gone": gone}))
    if os.environ.get("GITHUB_PATH"):
        with open(os.environ["GITHUB_PATH"], "a") as file:
            file.write("%s\n" % (FOLDER / "bin"))
    print("LAB_SEED %d references to keep, %d to delete" % (len(keep), len(gone)))


def check():
    state = json.loads(STATE.read_text())
    dry_run = os.environ["DRY_RUN"] == "true"
    text = os.environ.get("FILTER", "")
    # The PR-3 image also has a branch tag, so a filter that misses one of its tags must keep it.
    deleted_images = [] if dry_run else ["PR-2", "PR-3"] if not text else [name for name in ("PR-2",) if text == name + "-"]
    expected_gone = {k: v for k, v in state["gone"].items() if any(name in k for name in deleted_images)}
    expected_kept = {k: v for k, v in state["gone"].items() if k not in expected_gone}
    client = registry()
    problems = scratch.failures(client, state["keep"], expected_gone)
    problems += ["LOST: %s" % k for k, reference in expected_kept.items() if client.manifest("HEAD", reference) is None]
    kept = list(state["keep"]) + list(expected_kept)
    for label in kept + list(expected_gone):
        bad = any(problem.endswith(": " + label) for problem in problems)
        print("LAB_%s %s: %s" % ("FAIL" if bad else "OK", "kept" if label in kept else "deleted", label))
    print("LAB_VERDICT %s kept=%d deleted=%d" % ("FAIL" if problems else "OK", len(kept), len(expected_gone)))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    {"seed": seed, "check": check}[sys.argv[1]]()
