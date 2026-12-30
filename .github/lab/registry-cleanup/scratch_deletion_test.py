#!/usr/bin/env python3
"""Test real deletions of delete-tagged-images.sh in a throwaway repository of your own.

Pushes small made-up images, runs the script with --delete as if 400 days had passed, and checks what is left.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import urljoin
from pathlib import Path

import verify_releases
from verify_releases import Registry

INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
CONFIG = "application/vnd.oci.image.config.v1+json"
LAYER = "application/vnd.oci.image.layer.v1.tar"
DAYS_AHEAD = 400
WAIT_SECONDS = 180


def digest_of(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def require_own_namespace(repo):
    username = os.environ.get("DH_USERNAME", "").strip().lower()
    if not username or repo.split("/")[0] != username or repo.count("/") != 1 or username.startswith("prorenata"):
        sys.exit("STOP: --repo must be in your own namespace (%s/...), got %s" % (username or "DH_USERNAME", repo))


class ScratchRegistry(Registry):
    scope = "pull,push"

    def send(self, method, url, data=b"", content_type="application/octet-stream"):
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Authorization", "Bearer " + self.bearer())
        request.add_header("Content-Type", content_type)
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.headers

    def push_blob(self, data):
        start = self.send("POST", "%s/v2/%s/blobs/uploads/" % (verify_releases.REGISTRY, self.repo))
        location = urljoin(verify_releases.REGISTRY, start["Location"])
        self.send("PUT", "%s%sdigest=%s" % (location, "&" if "?" in location else "?", digest_of(data)), data)
        return {"digest": digest_of(data), "size": len(data)}

    def push_manifest(self, manifest, tag=None):
        data = json.dumps(manifest).encode()
        url = "%s/v2/%s/manifests/%s" % (verify_releases.REGISTRY, self.repo, tag or digest_of(data))
        self.send("PUT", url, data, manifest["mediaType"])
        return {"mediaType": manifest["mediaType"], "digest": digest_of(data), "size": len(data)}

    def push_child(self, name, architecture):
        layer = self.push_blob(("%s %s " % (name, time.time())).encode().ljust(1024, b"\0"))
        config = {"os": "linux", "architecture": architecture, "rootfs": {"type": "layers", "diff_ids": [layer["digest"]]}, "config": {}}
        manifest = {
            "schemaVersion": 2,
            "mediaType": MANIFEST,
            "config": dict(self.push_blob(json.dumps(config).encode()), mediaType=CONFIG),
            "layers": [dict(layer, mediaType=LAYER)],
        }
        return dict(self.push_manifest(manifest), platform={"os": "linux", "architecture": architecture})

    def push_index(self, children, *tags):
        manifest = {"schemaVersion": 2, "mediaType": INDEX, "manifests": children}
        return [self.push_manifest(manifest, tag) for tag in tags][0]["digest"]


def push_images(registry):
    """Return {what: (reference, digest)} of what must be kept and what must be gone."""
    release_amd64, release_arm64 = registry.push_child("release", "amd64"), registry.push_child("release", "arm64")
    release = registry.push_index([release_amd64, release_arm64], "1.0.0", "PR-1-20260101-10.00")
    main_child = registry.push_child("main", "amd64")
    main = registry.push_index([main_child], "main")
    candidate = registry.push_index([registry.push_child("rc", "amd64")], "rc-1.0.0")
    own_child = registry.push_child("pr2", "arm64")
    sharing = registry.push_index([release_amd64, own_child], "PR-2-20260101-10.00")
    plain_child = registry.push_child("pr3", "amd64")
    plain = registry.push_index([plain_child], "PR-3-20260101-10.00", "PRNJ-3-some-branch")
    keep = {
        "release 1.0.0": ("1.0.0", release),
        "PR tag on the release image": ("PR-1-20260101-10.00", release),
        "release child amd64 (also used by PR-2)": (release_amd64["digest"],) * 2,
        "release child arm64": (release_arm64["digest"],) * 2,
        "main": ("main", main),
        "main child": (main_child["digest"],) * 2,
        "rc of a recent minor": ("rc-1.0.0", candidate),
    }
    gone = {
        "PR-2 tag": "PR-2-20260101-10.00",
        "PR-2 image": sharing,
        "PR-2 own child": own_child["digest"],
        "PR-3 tag": "PR-3-20260101-10.00",
        "branch tag on the PR-3 image": "PRNJ-3-some-branch",
        "PR-3 image": plain,
        "PR-3 child": plain_child["digest"],
    }
    return keep, gone


def run_cleanup(script, repo, mode):
    with tempfile.TemporaryDirectory() as folder:
        clock = Path(folder, "date")
        clock.write_text("#!/bin/sh\necho $(($(/bin/date +%%s) + %d))\n" % (DAYS_AHEAD * 86400))
        clock.chmod(0o755)
        environment = dict(os.environ, PATH="%s:%s" % (folder, os.environ["PATH"]))
        result = subprocess.run(
            [str(script), "--repo", repo, mode, "--max-minutes", "10"], env=environment, capture_output=True, text=True
        )
    print(result.stdout + result.stderr)
    return result


def wait_for_dry_run(script, repo, gone):
    """Docker Hub's tag list can lag behind a push, so repeat the dry run until it shows the expected images."""
    wanted = {gone["PR-2 image"], gone["PR-3 image"]}
    deadline = time.time() + WAIT_SECONDS
    while True:
        result = run_cleanup(script, repo, "--dry-run")
        planned = {line.split()[2] for line in result.stdout.splitlines() if line.startswith("would delete")}
        if result.returncode == 0 and planned == wanted:
            return
        if time.time() > deadline:
            sys.exit("STOP: the dry run should list exactly the PR-2 and PR-3 images. Nothing deleted.")
        time.sleep(10)


def failures(registry, keep, gone):
    found = []
    for label, (reference, digest) in keep.items():
        answer = registry.manifest("HEAD", reference)
        if answer is None or answer[0]["Docker-Content-Digest"] != digest:
            found.append("LOST: %s" % label)
    found += ["STILL THERE: %s" % label for label, reference in gone.items() if registry.manifest("HEAD", reference)]
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="throwaway repository in your own namespace")
    parser.add_argument("--script", required=True, type=Path, help="path to delete-tagged-images.sh")
    args = parser.parse_args()
    require_own_namespace(args.repo)

    registry = ScratchRegistry(args.repo)
    keep, gone = push_images(registry)
    print("pushed test images to %s" % args.repo)
    before = failures(registry, keep, {})
    if before:
        sys.exit("STOP: push incomplete: %s" % before)
    wait_for_dry_run(args.script.resolve(), args.repo, gone)
    result = run_cleanup(args.script.resolve(), args.repo, "--delete")

    deadline = time.time() + WAIT_SECONDS
    problems = failures(registry, keep, gone)
    while problems and not any(text.startswith("LOST") for text in problems) and time.time() < deadline:
        time.sleep(10)
        problems = failures(registry, keep, gone)
    for label in list(keep) + list(gone):
        bad = [text for text in problems if text.endswith(": " + label)]
        print("%s %s: %s" % ("❌" if bad else "✅", "kept" if label in keep else "deleted", label))
    if problems or result.returncode != 0:
        sys.exit("TEST FAILED: %s" % (problems or "the script exited with %d" % result.returncode))
    print("TEST OK: %d kept, %d deleted, as expected" % (len(keep), len(gone)))


if __name__ == "__main__":
    main()
