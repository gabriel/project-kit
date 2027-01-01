"""Upload the installer first. Verify its bytes before advertising the update."""

from pathlib import Path
import time

from project import output, require, run, sha256


def download(url, path):
    return output("curl", "--silent", "--show-error", "--location", "--proto", "=https",
                  "--retry", "3", "--max-time", "60", "--output", path, "--write-out", "%{http_code}", url)


def fetch_feed(project, destination):
    status = download(project.feed, destination)
    if status == "404":
        destination.unlink(missing_ok=True)
    else:
        require(status == "200", f"Cannot read published appcast (HTTP {status}).")


def wrangler(*args):
    run("npx", "--no-install", "wrangler", *args, cwd="website")


def check_website(project, *, check_bucket=False):
    stamp = Path("website/node_modules/.package-lock.json")
    if (project.workflow == "signed" or not stamp.is_file()
            or Path("website/package-lock.json").stat().st_mtime > stamp.stat().st_mtime):
        run("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", cwd="website")
    if check_bucket:
        wrangler("r2", "bucket", "info", project.bucket)
    if project.workflow == "signed":
        run("npm", "run", "build", cwd="website")


def publish_update(project, image, feed, work, *, guard, redirect=None, reuse=False):
    current = work / "current.xml"
    received = work / "received.dmg"
    guard(current)
    if project.workflow == "rolling":
        wrangler("deploy")
    if not reuse:
        key = f"{project.bucket}/updates/{image.name}"
        wrangler("r2", "object", "put", key, "--remote", f"--file={image.resolve()}",
                 "--content-type=application/x-apple-diskimage",
                 f'--content-disposition=attachment; filename="{image.name}"',
                 "--cache-control=public, max-age=31536000, immutable")
        wrangler("r2", "object", "get", key, "--remote", f"--file={received.resolve()}")
        require(sha256(received) == sha256(image), "R2 download differs from the notarized disk image.")
        guard(current)
    wrangler("r2", "object", "put", f"{project.bucket}/appcast.xml", "--remote",
             f"--file={feed.resolve()}", "--content-type=application/xml", "--cache-control=no-store")
    deploy_site = project.workflow == "signed" and project.env("DEPLOY_SITE") == "1"
    if deploy_site:
        run("npm", "run", "deploy", cwd="website")
    verify_update(project, image, feed, work, redirect=redirect,
                  deployed=deploy_site or project.workflow == "rolling")


def verify_update(project, image, feed, work, *, redirect=None, deployed=False):
    """Compare public responses with prepared files without writing to the service."""
    current = work / "current.xml"
    received = work / "received.dmg"
    status = download(project.feed, current)
    # A newly deployed workers.dev route can still return 404 at the edge.
    # Retry only the public read. Never repeat writes or relax the feed guards.
    if deployed:
        for delay in (1, 2, 4, 8, 16):
            if status != "404":
                break
            print(f"Waiting {delay}s for the new Worker to serve {project.feed}")
            time.sleep(delay)
            status = download(project.feed, current)
    require(status == "200", f"Cannot verify the published appcast (HTTP {status}).")
    require(sha256(current) == sha256(feed), "Public feed does not match the local feed.")
    expected = f"{project.updates}/{image.name}"
    url = output("curl", "-fsSL", "--proto", "=https", "--retry", "5", "-o", received,
                 "-w", "%{url_effective}", redirect or expected)
    require(url == expected and sha256(received) == sha256(image),
            "The public download does not match the notarized installer.")
    print(f"Verified {url}\nSHA-256  {sha256(received)}")
