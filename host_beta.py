#!/usr/bin/env python3
"""Process GitHub Actions beta requests on the signing host."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys


def output(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, text=True, timeout=120).strip()


def api(repo, path):
    return json.loads(output("gh", "api", f"repos/{repo}/{path}"))


def head(repo):
    sha = api(repo, "git/ref/heads/main")["object"]["sha"]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("invalid main SHA")
    return sha


def gate(app, sha):
    repo = app["repo"]
    data = api(repo, f"actions/runs?branch=main&event=push&head_sha={sha}&per_page=100")
    runs = data["workflow_runs"]
    if not runs or len(runs) != data["total_count"]:
        return "missing or incomplete push checks"
    paths = set()
    for run in runs:
        if (run["event"] != "push" or run["head_branch"] != "main" or run["head_sha"] != sha
                or run["actor"]["login"] != app["actor"] or run["triggering_actor"]["login"] != app["actor"]
                or run["repository"]["full_name"] != repo or not run["head_repository"]
                or run["head_repository"]["full_name"] != repo):
            return "untrusted run"
        if run["status"] != "completed" or run["conclusion"] != "success":
            return f'{run["path"]} {run["conclusion"] or run["status"]}'
        paths.add(run["path"])
    # A path-filtered project can have different applicable workflows per push.
    if not paths.intersection(app["workflows"]):
        return "no qualifying workflow"
    return "passed"


def save(path, data):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def prepare(app, sha, previous):
    root = Path(app["checkout"])

    def git(*args):
        return output("git", *args, cwd=root)

    def clean():
        if (git("branch", "--show-current") != "main"
                or git("status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none")):
            raise ValueError("expected a clean dedicated main checkout")

    url = f'https://github.com/{app["repo"]}.git'
    if (Path(git("rev-parse", "--show-toplevel")) != root.resolve()
            or git("remote", "get-url", "origin") != url
            or git("remote", "get-url", "--push", "--all", "origin") != url):
        raise ValueError("unexpected checkout or remote")
    clean()
    git("fetch", "--quiet", "origin", "refs/heads/main:refs/remotes/origin/main")
    if git("rev-parse", "origin/main") != sha:
        return "superseded"
    git("merge-base", "--is-ancestor", previous, sha)
    git("merge", "--ff-only", "--quiet", sha)
    clean()
    if git("rev-parse", "HEAD") != sha:
        raise ValueError("wrong local revision")
    if app.get("release_subject"):
        subjects = git("log", "--first-parent", "--format=%s", f"{previous}..{sha}").splitlines()
        if subjects and all(re.fullmatch(app["release_subject"], s) for s in subjects):
            return "release metadata"
    return "ready"


# Keep publisher state private, but build like a normal interactive shell.
# Sparkle delta generation requires executables in the DMG to be 0755.
BUILD_UMASK = 0o022


def publish(app, sha, folder, state, run_id, confirm):
    root = Path(app["checkout"])
    env = dict(os.environ, **app.get("env", {}))
    for directory in app.get("build_dirs", []):
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or (path / ".active").is_symlink():
            raise ValueError("unexpected symlink in build storage")
        (path / ".active").touch()
    if app.get("mise"):
        subprocess.run(["mise", "install"], cwd=root, env=env, check=True, timeout=900,
                       umask=BUILD_UMASK)
    # Tool installation may take minutes. Re-check the exact revision and all
    # push runs immediately before handing credentials to the app.
    if gate(app, sha) != "passed" or head(app["repo"]) != sha:
        return "CI or main changed"
    if (output("git", "branch", "--show-current", cwd=root) != "main"
            or output("git", "rev-parse", "HEAD", cwd=root) != sha
            or output("git", "status", "--porcelain", "--untracked-files=all", cwd=root)):
        raise ValueError("checkout changed during setup")
    confirm()
    log = folder / f"{sha}-{run_id}.log"
    with log.open("x") as stream:
        # Publication can succeed even if a later verification fails. Never
        # retry an interrupted or failed publisher without operator review.
        save(state, {"sha": sha, "run_id": run_id, "result": "started"})
        print(f'{app["repo"]} {sha} make beta -> {log}', flush=True)
        result = subprocess.run(["make", "beta"], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                stdout=stream, stderr=subprocess.STDOUT, umask=BUILD_UMASK)
    outcome = "success" if result.returncode == 0 else f"failed ({result.returncode})"
    save(state, {"sha": sha, "run_id": run_id, "result": outcome})
    return outcome


def authorize(app, run_id, attempt):
    """Resolve the opaque ticket with the host's own GitHub credentials."""
    repo = app["repo"]
    path = f"actions/runs/{run_id}"
    run = api(repo, path)
    sha, event = run["head_sha"], run["event"]
    if not (str(run["id"]) == run_id and str(run["run_attempt"]) == attempt
            and run["status"] == "in_progress" and run["head_branch"] == "main"
            and run["repository"]["full_name"] == repo and run["head_repository"]["full_name"] == repo
            and run["path"] == ".github/workflows/beta.yml"
            and event in ("workflow_run", "workflow_dispatch")
            and run["actor"]["login"] == run["triggering_actor"]["login"] == app["actor"]
            and re.fullmatch("[0-9a-f]{40}", sha)):
        raise ValueError("not a trusted active Beta run")
    jobs = api(repo, f"{path}/attempts/{attempt}/jobs")["jobs"]
    if not any(job["name"] == "Host beta" and job["status"] == "in_progress"
               and job["runner_name"] == app["runner"] for job in jobs):
        raise ValueError("no live job on the expected runner")
    workflow = api(repo, f"contents/.github/workflows/beta.yml?ref={sha}")
    if workflow["sha"] != app["workflow_blob"]:
        raise ValueError("review the changed Beta workflow before updating its pin")
    title = run["display_title"]
    if event == "workflow_dispatch" and title == f"Beta {sha} (verify)":
        return sha, "verify"
    if title != f"Beta {sha} ({event})":
        raise ValueError("unexpected release title or source revision")
    return sha, event


def handle(app, folder, ticket, report):
    run_id, attempt = ticket.split("-")
    sha, mode = authorize(app, run_id, attempt)
    state = folder / "state.json"
    current = json.loads(state.read_text())
    if current["result"] not in ("baseline", "success", "release metadata"):
        raise ValueError("paused after an incomplete publication")
    if head(app["repo"]) != sha:
        return "Superseded by newer main"
    if mode == "verify":
        return f"Verified host, job and workflow for {sha}. Push CI: {gate(app, sha)}. No publication."
    if mode == "workflow_run" and current["sha"] == sha:
        return "Revision already handled"
    if current.get("run_id") == run_id or (folder / f"{sha}-{run_id}.log").exists():
        return "Run already handled"
    report("Checking all main push workflows for " + sha)
    reason = gate(app, sha)
    if reason != "passed":
        # Path-filtered workflows deliver separate events. The last successful
        # completion will trigger a new request with the complete set of results.
        if mode == "workflow_run":
            return "No publication. Main CI has not passed all checks."
        raise ValueError("main CI has not passed: " + reason)
    status = prepare(app, sha, current["sha"])
    if status == "release metadata" and mode == "workflow_run":
        save(state, {"sha": sha, "result": status})
        return "Skipped release metadata"
    if status == "superseded":
        return "Superseded during fetch"

    def confirm():
        if authorize(app, run_id, attempt) != (sha, mode):
            raise ValueError("run changed during release preparation")
        report("Running make beta on the signing host for " + sha)

    status = publish(app, sha, folder, state, run_id, confirm)
    if status != "success":
        raise ValueError(status)
    return f"make beta succeeded for {sha}"


def verify_volume(config):
    if not os.path.ismount(config["volume"]):
        raise ValueError("build volume unavailable")
    if config.get("volume_uuid"):
        info = subprocess.check_output(["diskutil", "info", "-plist", config["volume"]], timeout=30)
        if plistlib.loads(info)["VolumeUUID"] != config["volume_uuid"]:
            raise ValueError("wrong build volume")


def process(config, root, app):
    # Never read ticket contents, follow a link, or execute a runner command.
    base = Path(config["queue"])
    name = app["repo"].split("/")[1]
    for request in sorted((base / "inbox" / name).iterdir()):
        ticket = request.name
        if not re.fullmatch(r"[1-9][0-9]{0,19}-[1-9][0-9]{0,8}", ticket):
            print("Discarding invalid ticket for", name, file=sys.stderr)
            request.unlink()
            continue
        result = base / "results" / name / ticket

        def report(message):
            print(name, ticket, message, flush=True)
            tmp = result.with_suffix(".tmp")
            tmp.write_text(message + "\n")
            tmp.replace(result)

        try:
            verify_volume(config)
            message = handle(app, root / app["repo"], ticket, report)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            print(name, ticket, exc, file=sys.stderr, flush=True)
            report("ERROR: Host declined or failed this request. Check the private publisher log.")
        else:
            report("OK: " + message)
        request.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--check", action="store_true", help="inspect live checks without publishing")
    args = parser.parse_args()
    os.umask(0o077)
    root = args.config.resolve().parent
    config = json.loads(args.config.read_text())
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for app in config["apps"]:
            if args.check:
                verify_volume(config)
                sha = head(app["repo"])
                print(app["repo"], sha[:12], gate(app, sha), flush=True)
            else:
                process(config, root, app)


if __name__ == "__main__":
    main()
