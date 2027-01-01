def restore_packages(command, scratch, target):
    # Use one restore for both the build and the CI summary. Never put the
    # checkout path or the contents of a private receipt into a public log.
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        command = [command[0], "--json-stats", *command[1:]]
    output = subprocess.check_output(command, text=True)
    if summary:
        report = json.loads(output)
        if report.get("schema_version") != 1:
            raise ValueError("Unsupported SwiftDepot report.")
        stats = report["stats"]
        output = report["packages_path"]
    path = Path(output.rstrip("\n"))
    if not path.is_absolute() or path.resolve().parent != scratch.resolve() or not path.is_dir():
        raise ValueError("SwiftDepot returned an invalid package directory.")
    if summary:
        with open(summary, "a") as file:
            print(f"- SwiftDepot ({target}) `{stats['cache_status']}` in {stats['elapsed_ms']} ms, "
                  f"fetched {stats['fetched_pins']}/{report['pin_count']} pins, "
                  f"native resolution {'yes' if stats['native_resolution'] else 'no'}", file=file)
    return path


def compiler_cache(project, packages):
    cache = os.getenv("PROJECT_KIT_XCODE_CACHE")
    if not cache:
        return []
    if not Path(cache).is_absolute():
        raise ValueError("PROJECT_KIT_XCODE_CACHE must be absolute.")
    flags = ["COMPILATION_CACHE_ENABLE_CACHING=YES", f"COMPILATION_CACHE_CAS_PATH={cache}"]
    # Swift includes both the source and Xcode's working directory in its
    # compile inputs. Normalize these prefixes without sharing writable files.
    # Xcode spells /private/var as /var even when SwiftPM uses the real path.
    mappings = []
    for root, name in ((packages, "packages"), (Path(project), "project")):
        path = str(root.resolve())
        if any(char in path for char in '"\\=$\r\n'):
            return flags  # Not representable as an Xcode prefix mapping.
        mappings.append(f'"{path}=/^{name}"')
        if path.startswith("/private/var/"):
            mappings.append(f'"{path.removeprefix("/private")}=/^{name}"')
    return [*flags, "SWIFT_ENABLE_PREFIX_MAPPING=YES", "SWIFT_ENABLE_PROJECT_PREFIX_MAPPING=YES",
            "SWIFT_OTHER_PREFIX_MAPPINGS=$(inherited) " + " ".join(mappings)]
