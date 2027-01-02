"""Connect a configured Mac publisher to the isolated GitHub Actions listener."""

import getpass
import json
from pathlib import Path
import re

from project import Project, output, require
import runner_setup

WORKFLOWS = Path(".github/workflows")
BETA = WORKFLOWS / "beta.yml"
MAKEFILE = ".PHONY: beta\nbeta:\n\t@mise run beta\n"


def add_arguments(parser):
    parser.add_argument("--actor", help="Trusted GitHub login (default: owner in release.toml)")
    parser.add_argument("--workflow", action="append", metavar="FILE",
                        help="Main push workflow filename in .github/workflows (repeatable, default: ci.yml)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--print", action="store_true", dest="preview",
                      help="Print the Beta workflow without changing the checkout")
    mode.add_argument("--host-config", type=Path, metavar="CLONE",
                      help="Print publisher JSON for a separate signing clone using the committed workflow pin")


def workflow_name(path):
    # Actions listens for display names. The host independently checks paths.
    # Accept simple, single-line names and reject ambiguous YAML or expressions.
    require(path.is_file() and not path.is_symlink(), f"Missing CI workflow at {path}. Run project-kit add ci first.")
    names = re.findall(r"^name:[ \t]*(.*)$", path.read_text(), re.MULTILINE)
    match = len(names) == 1 and re.fullmatch(
        r"""(["']?)([A-Za-z0-9][A-Za-z0-9_ ./()-]*?)\1(?:[ \t]+#.*)?""", names[0].rstrip())
    require(match and match[2].lower() != "beta", f"Use a simple top-level name other than Beta in {path}.")
    return match[2]


def install(root, args, tasks):
    config = root / "release.toml"
    require(config.is_file() and not config.is_symlink(), "Configure release.toml with project-kit add mac-release first.")
    require("beta" in tasks, "Configure a local mise beta publishing task first.")
    try:
        repo = Project.load(config).repo
    except TypeError as error:
        raise SystemExit(f"Invalid release.toml: {error}") from error
    folder = root / WORKFLOWS
    require(not folder.parent.is_symlink() and not folder.is_symlink(), "Refusing a linked workflow directory.")
    workflows = args.workflow or ["ci.yml"]
    names = []
    for filename in workflows:
        runner_setup.validate(repo, args.actor, filename, "main")
        require(filename.lower() != BETA.name, "Beta cannot trigger itself.")
        name = workflow_name(folder / filename)
        require(name not in names, f"Duplicate CI workflow name: {name}.")
        names.append(name)

    owner, repository = repo.split("/")
    actor = args.actor or owner
    slug = repository.lower()
    body = (Path(__file__).resolve().parent / "templates/beta.yml").read_text()
    body = (body.replace("@REPOSITORY@", repo).replace("@ACTOR@", actor)
            .replace("@SLUG@", slug).replace("@WORKFLOWS@", json.dumps(names)))

    # Never evaluate Makefiles during setup. Preserve the file make would use.
    makefile = next((root / name for name in ("GNUmakefile", "makefile", "Makefile")
                     if (root / name).exists() or (root / name).is_symlink()), None)
    if makefile:
        require(makefile.is_file() and not makefile.is_symlink() and
                re.search(r"^beta[ \t]*:", makefile.read_text(), re.MULTILINE),
                f"Add a beta: target that runs mise run beta to {makefile} first.")
    if args.preview:
        return print(body, end="")

    target = root / BETA
    if args.host_config:
        clone = args.host_config.expanduser()
        require(clone.is_absolute() and not clone.resolve().is_relative_to(root),
                "Use an absolute path to a separate signing clone.")
        require(makefile and target.is_file() and not target.is_symlink() and target.read_bytes() == body.encode(),
                f"Review {BETA} against --print and check the make beta target.")
        blob = output("git", "rev-parse", "--verify", f"HEAD:{BETA}", cwd=root)
        require(blob == output("git", "hash-object", "--stdin", input=body, cwd=root),
                f"Review and commit {BETA} before pinning it on the host.")
        # The publisher starts with a clean environment. XcodeGen needs USER.
        return print(json.dumps(dict(repo=repo, actor=actor, runner="host-beta-" + slug,
                                     workflow_blob=blob, workflows=[str(WORKFLOWS / f) for f in workflows],
                                     checkout=str(clone), mise=True, env={"USER": getpass.getuser()}), indent=2))

    require(not target.exists() and not target.is_symlink(), f"{target} already exists. Use --print to compare.")
    if not makefile:
        with (root / "Makefile").open("x") as file:
            file.write(MAKEFILE)
        print("Added Makefile to forward make beta to mise run beta.")
    with target.open("x") as file:
        file.write(body)
    print(f"Added {target}. Review and commit before using --host-config CLONE.")
    print(f"Verify the tart-beta-{slug} listener before setting PROJECT_KIT_AUTO_BETA=true in Actions.")
