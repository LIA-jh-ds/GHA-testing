"""Lab spec for <TICKET>: <one line on what the lab copy tests>.
Copy to <project>/localfiles/<ticket>/<ticket>-lab-spec.py, fill in, then from the source repo root:
    python3 -I /Users/jh/projects/GHA-testing/templates/lab-gen.py <project>/localfiles/<ticket>/<ticket>-lab-spec.py --check
    python3 -I /Users/jh/projects/GHA-testing/templates/lab-gen.py <project>/localfiles/<ticket>/<ticket>-lab-spec.py
Worked example: examples/prnj-20551-spec.py."""
# stub(name, echo_line) and fault(name, condition, echo_line) are injected by lab-gen.py.

SRC = ".github/workflows/<real_workflow>.yaml"
OUT = "/Users/jh/projects/<project>/localfiles/<ticket>/<ticket>-lab/.github/workflows/lab-<name>.yml"

# Optional: drop a trailing job you rebuild in APPEND (keep the leading newline and indent).
# CUT_FROM = "\n  notify:\n"

SUBS = [
    # Name it as a lab copy, so it never gets mistaken for the real workflow.
    ("name: <Real workflow name>", "name: Lab <name>"),
    # Repo variables do not exist in the lab: hard-code lab values.
    ("${{ vars.DEFAULT_RUNNER }}", "ubuntu-latest"),
    ("${{ fromJSON(vars.DEFAULT_TIMEOUT) }}", "15"),
    # Registries and credentials: ghcr.io in the lab repo, with the run's own token.
    # ("${{ vars.DOCKER_REPO }}", "ghcr.io/lia-jh-ds/gha-testing/<image>"),
    # ("${{ secrets.DOCKERHUB_TOKEN }}", "${{ github.token }}"),
]

# Steps inserted before a real step (matched by its exact name).
STEPS_BEFORE = [
    # External calls become echo stubs, so the log shows they would have run and with what.
    # ("Invoke deployment hook", stub("deployment hook", "LAB_HOOK_STUB tag=${{ needs.build.outputs.VERSION }}")),
    # Failure injection: only on attempt 1 and only when the commit message carries a marker.
    # ("Git tag the release", fault("fail before tag", "github.run_attempt == 1 && contains(github.event.head_commit.message, 'LAB-FAIL')", "LAB_FAULT injected")),
]

# Exact strings allowed to stay, e.g. a secret used only behind its own `if:` (it is empty in the lab, so the step skips).
ALLOW = []

APPEND = ""
