"""Generate release-specific WinGet manifests from the maintained package metadata."""

import argparse
import hashlib
from pathlib import Path
import re


PACKAGE = "Ghostshadowplays.GhostyTools"
RELATIVE = Path("manifests/g/Ghostshadowplays/GhostyTools")
ASSET = "GhostyTools-Windows-x64.exe"
VERSION = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
FILES = {f"{PACKAGE}.installer.yaml": "installer", f"{PACKAGE}.locale.en-US.yaml": "defaultLocale",
         f"{PACKAGE}.yaml": "version"}


def scalar(document: str, name: str, value: str | None = None) -> str:
    pattern = rf"(?m)^({re.escape(name)}:[ \t]*)([^\r\n]+)$"
    fields = list(re.finditer(pattern, document))
    if len(fields) != 1:
        raise ValueError(f"Expected exactly one {name} field")
    if value is None:
        return fields[0].group(2).strip()
    match = fields[0]
    return document[:match.start(2)] + value + document[match.end(2):]


def generate_manifests(root: Path, tag: str, installer: Path, checksum: Path, output: Path,
                       repository="Ghostshadowplays/Ghosty-Tools") -> Path:
    if not re.fullmatch("v" + VERSION, tag):
        raise ValueError("Release tag must be a version such as v8.0.12")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Invalid release repository")
    version = tag[1:]
    expected = re.fullmatch(rf"([a-fA-F0-9]{{64}})[ \t]+\*?{re.escape(ASSET)}\s*", checksum.read_text(encoding="ascii"))
    if expected is None:
        raise ValueError("Published checksum must identify the exact Windows release asset")
    with installer.open("rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest().upper()
    if digest != expected.group(1).upper():
        raise ValueError("Windows release asset does not match its published SHA256 checksum")
    templates = root / "GhostyToolWinget" / RELATIVE
    key = lambda name: tuple(map(int, name.split(".")))
    candidates = [folder for folder in templates.iterdir() if folder.is_dir() and re.fullmatch(VERSION, folder.name)
                  and key(folder.name) <= key(version)]
    if not candidates:
        raise ValueError("No package metadata template exists for this release version")
    template = max(candidates, key=lambda folder: key(folder.name))
    destination = output / RELATIVE / version
    writes = {}
    url = f"https://github.com/{repository}/releases/download/{tag}/{ASSET}"
    for filename, manifest_type in FILES.items():
        document = (template / filename).read_text(encoding="utf-8-sig")
        if scalar(document, "PackageIdentifier") != PACKAGE or scalar(document, "ManifestType") != manifest_type:
            raise ValueError(f"Unexpected package identity/type in {filename}")
        if scalar(document, "PackageVersion") != template.name:
            raise ValueError(f"Template version differs from its folder in {filename}")
        document = scalar(document, "PackageVersion", version)
        if manifest_type == "installer":
            # Retain exactly one reviewed portable x64 release asset.
            architectures = re.findall(r"(?m)^- Architecture: (.+)$", document)
            if scalar(document, "InstallerType") != "portable" or architectures != ["x64"]:
                raise ValueError("Unsupported installer layout")
            document = scalar(document, "  InstallerUrl", url)
            document = scalar(document, "  InstallerSha256", digest)
        elif manifest_type == "defaultLocale":
            notes = f"https://github.com/{repository}/releases/tag/{tag}"
            if re.search(r"(?m)^ReleaseNotesUrl:", document):
                document = scalar(document, "ReleaseNotesUrl", notes)
            else:
                document = document.replace("ManifestType: defaultLocale", f"ReleaseNotesUrl: {notes}\nManifestType: defaultLocale")
        writes[destination / filename] = document
    # Validate all inputs before creating or replacing any generated files.
    for path, document in writes.items():
        if path.exists() and path.read_text(encoding="utf-8") != document:
            raise ValueError("Generated manifests already exist with different contents; use a fresh output directory")
    destination.mkdir(parents=True, exist_ok=True)
    for path, document in writes.items():
        path.write_text(document, encoding="utf-8", newline="\n")
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--version", required=True)
    parser.add_argument("--installer", type=Path, required=True)
    parser.add_argument("--checksum", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repository", default="Ghostshadowplays/Ghosty-Tools")
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    try:
        destination = generate_manifests(args.root, args.version, args.installer, args.checksum, args.output, args.repository)
    except (OSError, ValueError) as error:
        parser.exit(1, f"WinGet manifest generation failed: {error}\n")
    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as target:
            target.write(f"manifest_dir={destination.resolve()}\n")
    print(f"WinGet manifests ready: {destination}")


if __name__ == "__main__":
    main()
