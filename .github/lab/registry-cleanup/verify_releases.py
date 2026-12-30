#!/usr/bin/env python3
"""Record all release and rc images on Docker Hub, and check later that every one is still complete. Only reads."""

import argparse
import base64
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

REGISTRY = "https://registry-1.docker.io"
RELEASES = r"^(cypress_)?(rc-)?[0-9]+\.[0-9]+\.[0-9]+(-.*)?$"
MANIFEST_TYPES = ", ".join(
    "application/vnd." + name
    for name in (
        "oci.image.index.v1+json",
        "docker.distribution.manifest.list.v2+json",
        "oci.image.manifest.v1+json",
        "docker.distribution.manifest.v2+json",
    )
)
TOKEN_SECONDS = 200
WORKERS = 8
MAX_ATTEMPTS = 5


class Registry:
    scope = "pull"

    def __init__(self, repo):
        self.repo, self.token, self.issued, self.lock = repo, None, 0, threading.Lock()

    def bearer(self):
        with self.lock:
            if time.time() - self.issued > TOKEN_SECONDS:
                url = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:%s:%s" % (self.repo, self.scope)
                request = urllib.request.Request(url)
                username, password = os.environ.get("DH_USERNAME"), os.environ.get("DH_PASSWORD")
                if username and password:
                    basic = base64.b64encode(("%s:%s" % (username.strip(), password.strip())).encode()).decode()
                    request.add_header("Authorization", "Basic " + basic)
                with urllib.request.urlopen(request, timeout=60) as response:
                    self.token = json.load(response)["token"]
                self.issued = time.time()
            return self.token

    def call(self, method, path):
        """Return (headers, body), or None if it does not exist."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            request = urllib.request.Request(REGISTRY + path, method=method)
            request.add_header("Accept", MANIFEST_TYPES)
            request.add_header("Authorization", "Bearer " + self.bearer())
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    return response.headers, response.read()
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    return None
                if attempt == MAX_ATTEMPTS or not (error.code == 429 or error.code >= 500):
                    raise SystemExit("HTTP %s for %s %s" % (error.code, method, path))
            except (urllib.error.URLError, TimeoutError) as error:
                if attempt == MAX_ATTEMPTS:
                    raise SystemExit("No answer for %s %s: %s" % (method, path, error))
            time.sleep(2**attempt)

    def manifest(self, method, reference):
        return self.call(method, "/v2/%s/manifests/%s" % (self.repo, reference))

    def tags(self, pattern):
        path, names = "/v2/%s/tags/list?n=1000" % self.repo, []
        while path:
            answer = self.call("GET", path)
            if answer is None:
                raise SystemExit("%s not found" % self.repo)
            headers, body = answer
            names += json.loads(body)["tags"] or []
            link = re.search(r"<([^>]+)>;\s*rel=\"?next", headers.get("Link") or "")
            path = None
            if link:
                target = urllib.parse.urlsplit(link[1])
                path = "%s?%s" % (target.path, target.query)
        return [name for name in names if re.search(pattern, name)]

    def describe(self, tag):
        answer = self.manifest("GET", tag)
        if answer is None:
            return None
        headers, body = answer
        return {
            "digest": headers["Docker-Content-Digest"],
            "children": [child["digest"] for child in json.loads(body).get("manifests", [])],
        }


def in_parallel(function, items):
    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(function, items))


def save(registry, pattern, path):
    tags = registry.tags(pattern)
    images = dict(zip(tags, in_parallel(registry.describe, tags)))
    broken = [tag for tag, image in images.items() if image is None]
    images = {tag: image for tag, image in images.items() if image}
    if not images:
        raise SystemExit("No matching tags, nothing saved")
    with open(path, "w") as file:
        json.dump(images, file, indent=1)
    print("saved %d tags, %d child images" % (len(images), sum(len(i["children"]) for i in images.values())))
    if broken:
        print("already broken before (listed, no image): %s" % ", ".join(broken))


def check(registry, path):
    with open(path) as file:
        images = json.load(file)

    def problem(item):
        reference, expected, label = item
        answer = registry.manifest("HEAD", reference)
        if answer is None:
            return "MISSING %s" % label
        if answer[0]["Docker-Content-Digest"] != expected:
            return "CHANGED %s" % label

    items = [(tag, image["digest"], tag) for tag, image in images.items()]
    items += [(child, child, "%s child %s" % (tag, child)) for tag, image in images.items() for child in image["children"]]
    problems = [text for text in in_parallel(problem, items) if text]
    print("\n".join(problems) if problems else "OK: all %d tags and their child images are intact" % len(images))
    return 1 if problems else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("save", "check"))
    parser.add_argument("file")
    parser.add_argument("--repo", default="prorenata/eketorp")
    parser.add_argument("--pattern", default=RELEASES, help="only for save")
    args = parser.parse_args()
    registry = Registry(args.repo)
    if args.action == "check":
        sys.exit(check(registry, args.file))
    save(registry, args.pattern, args.file)


if __name__ == "__main__":
    main()
