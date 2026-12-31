#!/usr/bin/env python3
"""Set up a registered runner from its installation directory, outside the job checkout."""

import argparse
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import subprocess
import tempfile

POOLS = ("tart-public", "tart-private")


# Installed as a standalone hook. The trust policy must be independent of
# files and environment variables supplied by the caller's checkout.
GUARD = r'''
deny() {
  echo "This Mac mini only accepts trusted branch runs of $repo/$workflow." >&2
  exit 1
}

[[ "$(/usr/bin/id -un)" == runner-ci && "$GITHUB_ACTOR" == "$actor" &&
   "$GITHUB_REPOSITORY" == "$repo" &&
   "$GITHUB_WORKFLOW_REF" == "$repo/.github/workflows/$workflow@$GITHUB_REF" ]] || deny

case "$GITHUB_EVENT_NAME" in
  push) [[ "$GITHUB_REF" == "refs/heads/$branch" ]] || deny ;;
  workflow_dispatch) [[ "$GITHUB_REF" == refs/heads/* ]] || deny ;;
  pull_request)
    [[ "$(/usr/bin/plutil -extract pull_request.user.login raw "$GITHUB_EVENT_PATH")" == "$actor" &&
       "$(/usr/bin/plutil -extract pull_request.head.repo.full_name raw "$GITHUB_EVENT_PATH")" == "$repo" ]] || deny ;;
  *) deny ;;
esac
'''


def policy_arguments(parser):
    parser.add_argument("--actor", help="Trusted GitHub login, defaults to the repository owner")
    parser.add_argument("--workflow", default="ci.yml", help="Caller workflow filename")
    parser.add_argument("--branch", default="main", help="Default branch")


def validate(repo, actor, workflow, branch):
    if repo is not None and not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_][A-Za-z0-9_.-]*", repo):
        raise SystemExit("Supply OWNER/REPOSITORY.")
    if ((actor is not None and not re.fullmatch(r"[A-Za-z0-9-]+", actor))
            or not re.fullmatch(r"\w[\w.-]*\.ya?ml", workflow, re.ASCII)):
        raise SystemExit("Supply a trusted login and a workflow filename.")
    if (not re.fullmatch(r"[\w./-]+", branch, re.ASCII) or ".." in branch or branch.startswith("-")
            or branch.endswith(".") or any(not p or p.startswith(".") or p.endswith(".lock") for p in branch.split("/"))):
        raise SystemExit("Supply the default branch name.")


def guard(repo, actor, workflow, branch):
    validate(repo, actor, workflow, branch)
    settings = dict(repo=repo, actor=actor, workflow=workflow, branch=branch)
    header = "".join(f"{key}={shlex.quote(value)}\n" for key, value in settings.items())
    return ("#!/bin/bash\nset -euo pipefail\n" + header + GUARD).encode()


def write(path, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(data)
        os.fchmod(file.fileno(), mode)
    os.replace(file.name, path)


def configure(directory, home, repo, hook, *, keep_storage=False, cache_root=None, capacity=None):
    # The official runner writes a UTF-8 BOM on macOS.
    registration = json.loads((directory / ".runner").read_bytes())
    if registration.get("gitHubUrl", "").rstrip("/") != f"https://github.com/{repo}":
        raise SystemExit("This runner is registered to a different repository.")
    service = directory / ".service"
    if not service.is_file():
        subprocess.run(["./svc.sh", "install"], cwd=directory, check=True)
    plist = Path(service.read_text().strip()).resolve()
    if plist.parent != home / "Library/LaunchAgents":
        raise SystemExit("Expected a per-user LaunchAgent.")
    agent = plistlib.loads(plist.read_bytes())
    if agent["WorkingDirectory"] != str(directory) or agent["UserName"] != "runner-ci":
        raise SystemExit("This LaunchAgent does not belong to the selected runner-ci installation.")

    guard_path = directory / "runner-ci-guard.sh"
    settings = {"ACTIONS_RUNNER_HOOK_JOB_STARTED": str(guard_path)}
    if cache_root:
        settings["PROJECT_KIT_CACHE_ROOT"] = str(cache_root)
    if not keep_storage:
        cache = home / "Library/Caches" / (repo.split("/")[1].lower() + "-ci")
        settings.update(BUILDS_ROOT=str(cache / "Builds"), MISE_DATA_DIR=str(cache / "mise"),
                        MISE_CACHE_DIR=str(cache / "cache"))
    env = agent.setdefault("EnvironmentVariables", {})
    if env.get("ACTIONS_RUNNER_HOOK_JOB_STARTED", str(guard_path)) != str(guard_path):
        raise SystemExit("The runner already uses a different job-start hook.")
    domain = f"gui/{os.getuid()}"
    target = f"{domain}/{agent['Label']}"
    active = subprocess.run(["/bin/launchctl", "print", target], capture_output=True).returncode == 0
    if active and (agent.get("SessionCreate") is not False or not settings.items() <= env.items()):
        raise SystemExit(f"Stop the idle agent with launchctl bootout {target} before changing its settings.")

    if not keep_storage:
        for subdir in ("Builds", "mise", "cache"):
            (cache / subdir).mkdir(parents=True, mode=0o700, exist_ok=True)
    if capacity is not None:
        write(directory / "runner_capacity.py", capacity, 0o500)
    write(guard_path, hook, 0o700)
    if not active:
        env.update(settings)
        agent["SessionCreate"] = False
        write(plist, plistlib.dumps(agent), 0o600)
        subprocess.run(["/bin/launchctl", "bootstrap", domain, plist], check=True)
    print(f"Configured {target} for {repo}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", help="OWNER/REPOSITORY")
    policy_arguments(parser)
    parser.add_argument("--keep-storage", action="store_true",
                        help="Preserve the runner's existing build and mise storage settings")
    args = parser.parse_args()
    if subprocess.check_output(["/usr/bin/id", "-un"], text=True).strip() != "runner-ci":
        raise SystemExit("Run this as the standard runner-ci user on the Mac mini.")
    hook = guard(args.repo, args.actor or args.repo.split("/")[0], args.workflow, args.branch)
    configure(Path.cwd(), Path.home(), args.repo, hook, keep_storage=args.keep_storage)


if __name__ == "__main__":
    main()
