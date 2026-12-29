"""Worked example: the PRNJ-20551 promote lab, expressed for lab-gen.py.
Run from the PRNJ-20551 worktree root. Reproduces localfiles/prnj-20551/prnj-20551-lab-gen.py byte for byte."""
# stub() and fault() are injected by lab-gen.py.

SRC = ".github/workflows/promote_prod.yaml"
OUT = "/Users/jh/projects/ProReNataJournal/localfiles/prnj-20551/prnj-20551-lab/.github/workflows/lab-promote.yml"

# The real notify job posts to Slack: drop it and append a stub job instead.
CUT_FROM = "\n  notify:\n"

SUBS = [
    ("name: 🚀 Promote Workflow [Production]", "name: Lab promote"),
    ("# After a release PR", "# LAB COPY of ProReNataJournal promote_prod.yaml (PRNJ-20551 Phase 2b): ghcr.io, no Slack, Klinta stubbed.\n# After a release PR"),
    ("${{ vars.DEFAULT_RUNNER }}", "ubuntu-latest"),
    ("${{ fromJSON(vars.DEFAULT_TIMEOUT) }}", "15"),
    ("${{ vars.STAGING_BRANCH }}", "staging"),
    ("${{ vars.PROD_BRANCH }}", "production"),
    ("${{ vars.DOCKER_REPO }}", "ghcr.io/lia-jh-ds/gha-testing/eketorp"),
    ("${{ secrets.DOCKERHUB_USERNAME }}", "${{ github.actor }}"),
    ("          DOCKERHUB_TOKEN: ${{ secrets.DOCKERHUB_TOKEN }}", "          DOCKERHUB_TOKEN: ${{ github.token }}\n          REGISTRY: ghcr.io"),
    ("permissions:\n  contents: read\n", "permissions:\n  contents: read\n  packages: read\n"),
    ("    permissions:\n      contents: write\n", "    permissions:\n      contents: write\n      packages: write\n"),
]

STEPS_BEFORE = [
    ("Git tag the release",
     fault("fail before the git tag on attempt 1 (PR title contains LAB-FAIL-TAG)",
           "github.run_attempt == 1 && contains(github.event.head_commit.message, 'LAB-FAIL-TAG')",
           r"LAB_FAULT images moved, failing before the git tag")),
    ("Invoke deployment hook",
     stub("Klinta hook", "LAB_KLINTA_STUB imageTagName=${{ needs.resolve.outputs.VERSION }}")),
]

# The real Klinta step stays (skipped by its own if: the secret does not exist in the lab).
ALLOW = ["${{ secrets.KLINTA_WEBHOOK_URL }}"]

APPEND = """
  notify:
    needs:
      - resolve
      - promote
    if: ${{ always() && needs.resolve.result != 'skipped' }}
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - name: Lab stub - Slack message
        run: |
          echo "LAB_SLACK resolve=${{ needs.resolve.result }} promote=${{ needs.promote.result }}"
          echo "LAB_SLACK version=${{ needs.resolve.outputs.VERSION || 'N/A' }} digest=${{ needs.resolve.outputs.DIGEST || 'N/A' }}"
          echo "LAB_SLACK ${{ needs.promote.result == 'success' && format('Ready to deploy: set eketorpImageTag={0}', needs.resolve.outputs.VERSION) || 'Do not deploy' }}"
"""
