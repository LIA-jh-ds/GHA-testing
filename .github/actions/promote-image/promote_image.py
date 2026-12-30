"""Retag a release image by digest, so production runs the exact image QA tested.

Subcommands:
  verify   check that SOURCE_TAG was built from EXPECTED_TREE (and EXPECTED_VERSION)
  promote  verify, then point every TARGET_TAG at the source digest without rebuilding
           (--dry-run: check and simulate only, no tag is moved)

Run tests with: pytest .github/actions/promote-image/tests/
"""

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

TREE_LABEL = "se.prorenata.source-tree"
VERSION_LABEL = "org.opencontainers.image.version"
REVISION_LABEL = "org.opencontainers.image.revision"
DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


class PromotionError(Exception):
    pass


def run_command(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, check=False)


def labels_from_image_config(image: dict) -> dict[str, str]:
    """`imagetools inspect` gives one image config, or one per platform."""
    if "config" in image or "architecture" in image:
        return dict(image.get("config", {}).get("Labels") or {})
    per_platform = [labels_from_image_config(config) for config in image.values()]
    if not per_platform:
        return {}
    if any(labels != per_platform[0] for labels in per_platform[1:]):
        raise PromotionError("platform variants carry different labels")
    return per_platform[0]


@dataclass
class Registry:
    run: Runner = run_command

    def _inspect(self, ref: str, template: str) -> dict | None:
        result = self.run(["docker", "buildx", "imagetools", "inspect", ref, "--format", template])
        if result.returncode != 0:
            if "not found" in result.stderr.lower():
                return None
            raise PromotionError(f"inspect {ref} failed: {result.stderr.strip()}")
        return json.loads(result.stdout)

    def digest(self, ref: str) -> str | None:
        manifest = self._inspect(ref, "{{json .Manifest}}")
        if manifest is None:
            return None
        digest = manifest.get("digest", "")
        if not DIGEST_PATTERN.match(digest):
            raise PromotionError(f"unexpected digest for {ref}: {digest!r}")
        return digest

    def labels(self, ref: str) -> dict[str, str]:
        image = self._inspect(ref, "{{json .Image}}")
        if image is None:
            raise PromotionError(f"{ref} not found")
        return labels_from_image_config(image)

    def tag(self, source: str, target: str, *, dry_run: bool = False) -> None:
        flags = ["--dry-run"] if dry_run else []
        result = self.run(
            ["docker", "buildx", "imagetools", "create", *flags, "--tag", target, source]
        )
        if result.returncode != 0:
            raise PromotionError(f"tagging {target} failed: {result.stderr.strip()}")


def verify_source(
    registry: Registry,
    repo: str,
    source_tag: str,
    expected_tree: str,
    expected_version: str | None,
) -> str:
    source_ref = f"{repo}:{source_tag}"
    digest = registry.digest(source_ref)
    if digest is None:
        raise PromotionError(f"{source_ref} not found")

    # Pin to the digest so a push to the tag between the two reads cannot slip through.
    labels = registry.labels(f"{repo}@{digest}")
    built_tree = labels.get(TREE_LABEL)
    if built_tree != expected_tree:
        raise PromotionError(
            f"{source_ref} was built from tree {built_tree!r}, expected {expected_tree!r}"
        )
    built_version = labels.get(VERSION_LABEL)
    if expected_version is not None and built_version != expected_version:
        raise PromotionError(
            f"{source_ref} reports version {built_version!r}, expected {expected_version!r}"
        )
    print(f"✅ {source_ref} = {digest} (tree {built_tree}, revision {labels.get(REVISION_LABEL)})")
    return digest


def check_rebuilt_from_same_tree(
    registry: Registry, repo: str, tag: str, digest: str, expected_tree: str
) -> None:
    """In a dry run the old flow still rebuilds the release tag, so its digest differs by design."""
    built_tree = registry.labels(f"{repo}@{digest}").get(TREE_LABEL)
    if built_tree != expected_tree:
        raise PromotionError(
            f"rebuilt {repo}:{tag} was built from tree {built_tree!r}, expected {expected_tree!r}"
        )
    print(f"= rebuilt {repo}:{tag} ({digest}) comes from the same tree")


def promote(
    registry: Registry,
    repo: str,
    source_tag: str,
    target_tags: Sequence[str],
    expected_tree: str,
    expected_version: str | None,
    movable_tags: Sequence[str] = (),
    *,
    dry_run: bool = False,
) -> str:
    digest = verify_source(registry, repo, source_tag, expected_tree, expected_version)

    # Check every target before writing any, so a refusal leaves the registry untouched.
    pending = []
    for target_tag in target_tags:
        current = registry.digest(f"{repo}:{target_tag}")
        if current == digest:
            print(f"= {repo}:{target_tag} already points at {digest}")
            continue
        if current is not None and target_tag not in movable_tags:
            if not dry_run:
                raise PromotionError(
                    f"{repo}:{target_tag} already exists with digest {current}; "
                    "refusing to overwrite"
                )
            check_rebuilt_from_same_tree(registry, repo, target_tag, current, expected_tree)
        pending.append(target_tag)

    for target_tag in pending:
        registry.tag(f"{repo}@{digest}", f"{repo}:{target_tag}", dry_run=dry_run)
        if dry_run:
            print(f"[dry run] {repo}:{target_tag} would point at {digest}")
            continue
        promoted = registry.digest(f"{repo}:{target_tag}")
        if promoted != digest:
            raise PromotionError(f"{repo}:{target_tag} resolves to {promoted}, expected {digest}")
        print(f"✅ {repo}:{target_tag} -> {digest}")
    return digest


def write_output(name: str, value: str) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as output:
            output.write(f"{name}={value}\n")


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["verify", "promote"])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--source-tag", required=True)
    parser.add_argument("--expected-tree", required=True)
    parser.add_argument("--expected-version")
    parser.add_argument("--target-tag", action="append", default=[])
    parser.add_argument("--movable-tag", action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "promote" and not args.target_tag:
        parser.error("promote needs at least one --target-tag")
    return args


def main(argv: Sequence[str], registry: Registry | None = None) -> int:
    args = parse_args(argv)
    registry = registry or Registry()
    try:
        if args.command == "verify":
            digest = verify_source(
                registry, args.repo, args.source_tag, args.expected_tree, args.expected_version
            )
        else:
            digest = promote(
                registry,
                args.repo,
                args.source_tag,
                args.target_tag,
                args.expected_tree,
                args.expected_version,
                args.movable_tag,
                dry_run=args.dry_run,
            )
    except PromotionError as error:
        print(f"::error::{error}")
        return 1
    write_output("DIGEST", digest)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
