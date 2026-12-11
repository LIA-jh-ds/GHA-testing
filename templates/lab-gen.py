"""Generate a lab copy of a real workflow from a spec file.

Usage (run from the source repo or worktree root, so SRC can be relative):
    python3 -I /Users/jh/projects/GHA-testing/templates/lab-gen.py SPEC.py           # write OUT
    python3 -I /Users/jh/projects/GHA-testing/templates/lab-gen.py SPEC.py --check   # diff only, exit 1 on change

A spec is a small Python file (see lab-spec.example.py) that defines:
    SRC           path of the real workflow
    OUT           path of the lab copy to write
    CUT_FROM      optional: drop everything from this text on (e.g. a job you rebuild in APPEND)
    SUBS          list of (old, new); every old must occur at least once; replaced everywhere
    STEPS_BEFORE  optional list of (step_name, yaml_block): block inserted before "      - name: <step_name>"
    APPEND        optional text added at the end
    FORBID        optional list of regexes that must not remain (default: vars.* and secrets.*)
    ALLOW         optional list of exact strings exempt from FORBID (e.g. a secret only used behind an if)

Helpers available in the spec: stub(name, echo_line) and fault(name, condition, echo_line) build step blocks.
"""
import difflib
import pathlib
import re
import runpy
import sys

STEP_INDENT = "      "
DEFAULT_FORBID = [r"\$\{\{\s*vars\.", r"\$\{\{\s*secrets\.(?!GITHUB_TOKEN\b)"]


def stub(name, echo_line):
    """A step that only echoes, standing in for an external call (Slack, webhooks, deploys)."""
    return f'{STEP_INDENT}- name: Lab stub - {name}\n{STEP_INDENT}  run: echo "{echo_line}"\n'


def fault(name, condition, echo_line):
    """A step that fails on purpose when condition is true (e.g. only on run_attempt 1)."""
    return (
        f"{STEP_INDENT}- name: Lab fault - {name}\n"
        f"{STEP_INDENT}  if: ${{{{ {condition} }}}}\n"
        f'{STEP_INDENT}  run: echo "{echo_line}" && exit 1\n'
    )


def load_spec(path):
    spec = runpy.run_path(path, init_globals={"stub": stub, "fault": fault})
    for key in ("SRC", "OUT", "SUBS"):
        if key not in spec:
            sys.exit(f"spec {path}: missing {key}")
    return spec


def apply_spec(text, spec):
    cut = spec.get("CUT_FROM")
    if cut:
        if cut not in text:
            sys.exit(f"CUT_FROM not found: {cut!r}")
        text = text.split(cut)[0] + "\n"
    subs = list(spec["SUBS"])
    for step_name, block in spec.get("STEPS_BEFORE", []):
        anchor = f"{STEP_INDENT}- name: {step_name}\n"
        subs.append((anchor, block + "\n" + anchor))
    for old, new in subs:
        if old not in text:
            sys.exit(f"pattern not found: {old!r}")
        text = text.replace(old, new)
    text += spec.get("APPEND", "")
    return text


def check_forbidden(text, spec):
    allowed = spec.get("ALLOW", [])
    scrubbed = text
    for exact in allowed:
        scrubbed = scrubbed.replace(exact, "")
    left = [m.group(0) for rx in spec.get("FORBID", DEFAULT_FORBID) for m in re.finditer(rx + r"[^}]*", scrubbed)]
    if left:
        sys.exit("unreplaced production references left in lab copy:\n  " + "\n  ".join(sorted(set(left))))


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    spec = load_spec(sys.argv[1])
    check_only = "--check" in sys.argv[2:]
    text = apply_spec(pathlib.Path(spec["SRC"]).read_text(), spec)
    check_forbidden(text, spec)
    out = pathlib.Path(spec["OUT"])
    if check_only:
        old = out.read_text() if out.exists() else ""
        diff = list(difflib.unified_diff(old.splitlines(True), text.splitlines(True), str(out), "generated"))
        sys.stdout.writelines(diff)
        sys.exit(1 if diff else 0)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print("wrote", out)


if __name__ == "__main__":
    main()
