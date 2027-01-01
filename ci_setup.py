"""Plan and provision a clean Tart guest and its repository-scoped Actions runner."""

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

from project import output, require, run
import runner_setup


def add_commands(commands):
    ci = commands.add_parser("ci", help="Preview or apply Tart host and GitHub runner setup")
    setup = ci.add_subparsers(dest="kind", required=True)
    host = setup.add_parser("vm", help="Clone a stopped local macOS base on the Tart host")
    host.set_defaults(setup=vm)
    host.add_argument("name", help="New local VM name")
    host.add_argument("--base", required=True, help="Clean, stopped local macOS image with Xcode")
    host.add_argument("--cpu", type=int, default=8)
    host.add_argument("--memory", type=int, default=8192, help="Memory in MB")
    host.add_argument("--display", default="1600x1000pt")
    host.add_argument("--apply", action="store_true", help="Clone and configure the VM, leaving it stopped")

    guest = setup.add_parser("runner", help="Configure a registered runner inside the guest")
    guest.set_defaults(setup=runner)
    guest.add_argument("repo", help="OWNER/REPOSITORY")
    guest.add_argument("--runner", choices=runner_setup.POOLS, required=True)
    runner_setup.policy_arguments(guest)
    guest.add_argument("--cache-root", type=Path, help="Existing shared root for trusted Swift builds")
    guest.add_argument("--keep-storage", action="store_true", help="Preserve existing build and mise directories")
    guest.add_argument("--slots", type=int, help="Concurrent jobs across participating runners in this login")
    guest.add_argument("--apply", action="store_true",
                       help="Install the guard and load the runner's LaunchAgent from its installation directory")


def tart_path():
    if path := shutil.which("tart"):
        return path
    for root in (Path.home(), Path("/")):
        path = root / "Applications/tart.app/Contents/MacOS/tart"
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return "tart"


def vm(args):
    name, base = args.name, args.base
    for value in (name, base):
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value), "Choose a simple local Tart VM name.")
    require(name.lower() != base.lower(), "Choose a new name for the clone.")
    require(args.cpu > 0 and args.memory > 0 and re.fullmatch(r"[1-9]\d*x[1-9]\d*(pt|px)", args.display),
            "Supply positive CPU and memory sizes and a display such as 1600x1000pt.")
    tart = tart_path()
    clone = [tart, "clone", base, name]
    options = [tart, "set", name, "--cpu", str(args.cpu), "--memory", str(args.memory),
               "--display", args.display, "--no-display-refit"]
    if args.apply:
        require(not os.getenv("GITHUB_ACTIONS"), "Run VM setup on the host outside GitHub Actions.")
        # A remote clone could fetch a different image. Keep the original and
        # every other VM intact, including when there is too little disk space.
        images = json.loads(output(tart, "list", "--source", "local", "--format", "json"))
        names = {item["Name"] for item in images}
        require(name.lower() not in {item.lower() for item in names}, f"{name} already exists.")
        require(base in names, f"Missing local base VM {base}.")
        info = json.loads(output(tart, "get", base, "--format", "json"))
        require(info["OS"] == "darwin" and info["State"] == "stopped", "Use a stopped macOS base VM.")
        run(*clone, env=dict(os.environ, TART_NO_AUTO_PRUNE="1"))
        try:
            run(*options)
            result = json.loads(output(tart, "get", name, "--format", "json"))
            expected = dict(OS="darwin", State="stopped", CPU=args.cpu, Memory=args.memory, Display=args.display)
            require(expected.items() <= result.items(), f"Check the new VM with tart get {name}.")
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            raise SystemExit(f"Cloned {name} but could not verify its configuration. Check tart get {name}.") from error
        print(f"Created and verified the stopped VM {name}.")
    else:
        print("Preview only. Use --apply to clone a clean local base without starting a VM.")
        print("TART_NO_AUTO_PRUNE=1", shlex.join(clone))
        print(shlex.join(options))
    print("Start manually in the foreground, then sign in as runner-ci:")
    print(shlex.join([tart, "run", "--no-clipboard", "--no-audio", "--no-usb-accessories", name]))


def runner(args):
    actor = args.actor or args.repo.split("/")[0]
    hook = runner_setup.guard(args.repo, actor, args.workflow, args.branch)
    visibility = args.runner.removeprefix("tart-")
    hook += f'''
[[ "$GITHUB_TRIGGERING_ACTOR" == "$actor" &&
   "$(/usr/bin/plutil -extract repository.visibility raw "$GITHUB_EVENT_PATH")" == {visibility} ]] || deny
'''.encode()
    root = args.cache_root
    if root:
        require(root.is_absolute() and not any(c in str(root) for c in "\r\n"),
                "Supply an absolute --cache-root in the guest.")
        path = shlex.quote(str(root))
        hook += f'[[ -d {path} && -w {path} ]] || {{ echo "Missing Swift cache volume." >&2; exit 1; }}\n'.encode()
    capacity = None
    if args.slots is not None:
        require(args.slots > 0, "Supply at least one slot.")
        capacity = Path(__file__).with_name("runner_capacity.py").read_bytes()
        helper = shlex.quote(str(Path.cwd() / "runner_capacity.py"))
        hook += f"/usr/bin/python3 -I {helper} reserve --slots {args.slots}\n".encode()
    if not args.apply:
        label = args.repo.split("/")[1] + "-isolated-account"
        print("Preview only. Register once in a new runner directory as runner-ci.")
        print("Use GitHub's interactive token prompt and leave the runner stopped.")
        print(shlex.join(["./config.sh", "--url", "https://github.com/" + args.repo,
                          "--labels", f"runner-ci,{label},{args.runner}"]))
        print(f"Use --apply there to install the guard for {actor}, {args.workflow}, {args.branch} "
              "and load the GUI LaunchAgent.")
        print("Swift cache root:", root or "~/Library/Caches/project-kit")
        if capacity:
            print("Shared job slots:", args.slots)
        return

    require(not os.getenv("GITHUB_ACTIONS") and output("/usr/bin/id", "-un") == "runner-ci",
            "Run setup as runner-ci in the guest outside GitHub Actions.")
    directory = Path.cwd()
    require((directory / ".runner").is_file(), "Register the runner first and run inside its installation.")
    if root:
        require(root.is_dir() and os.access(root, os.W_OK) and not root.resolve().is_relative_to(directory),
                "Choose an existing writable cache root outside the runner installation.")
    # Dedicated installations can be verified again. Never overwrite a
    # site's custom volume checks or a different capacity policy.
    for filename, contents in (("runner-ci-guard.sh", hook), ("runner_capacity.py", capacity)):
        path = directory / filename
        require(not path.is_symlink() and (not path.exists() or path.read_bytes() == contents),
                f"Preserve the existing {filename}. Review its policy or use a new runner installation.")
    runner_setup.configure(directory, Path.home(), args.repo, hook, keep_storage=args.keep_storage,
                           cache_root=root, capacity=capacity)
