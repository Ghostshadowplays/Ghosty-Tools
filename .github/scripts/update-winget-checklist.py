"""Update a WinGet PR checklist from verified runner results and Microsoft's CLA check."""

import argparse
import base64
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


PACKAGE = "Ghostshadowplays.GhostyTools"
REPO = "repos/microsoft/winget-pkgs"
MANIFESTS = [f"{PACKAGE}.installer.yaml", f"{PACKAGE}.locale.en-US.yaml", f"{PACKAGE}.yaml"]
START = "<!-- ghosty-winget-verification:start -->"
END = "<!-- ghosty-winget-verification:end -->"


class GitHub:
    def __init__(self, token: str | None):
        if not token or not token.strip():
            raise ValueError("A WinGet submission token is required to update the PR checklist")
        self.token = token

    def request(self, path, body=None):
        request = Request("https://api.github.com/" + path,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json",
                     "User-Agent": "GhostyTools-WinGet-Release"}, method="PATCH" if body is not None else "GET")
        try:
            with urlopen(request, timeout=60) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code == 404 and body is None:
                return None
            raise RuntimeError(f"GitHub API returned HTTP {error.code}; checklist update stopped") from None
        except (URLError, ValueError):
            raise RuntimeError("GitHub API response was unavailable or invalid; checklist update stopped") from None


def open_pulls(client, version):
    query = urlencode({"q": f'repo:microsoft/winget-pkgs is:pr is:open in:title "{PACKAGE}" "{version}"', "per_page": 100})
    result = client.request("search/issues?" + query)
    if not isinstance(result, dict) or result.get("incomplete_results") or result.get("total_count", 0) > 100:
        raise RuntimeError("Could not completely check for other open WinGet submissions")
    package_pattern = rf"(?<![A-Za-z0-9_.]){re.escape(PACKAGE)}(?![A-Za-z0-9_.])"
    version_pattern = rf"(?<![\d.]){re.escape(version)}(?![\d.])"
    return [item for item in result["items"] if re.search(package_pattern, item["title"], re.I)
            and re.search(version_pattern, item["title"])]


def scalar(document, field):
    values = re.findall(rf"(?m)^{re.escape(field)}:[ \t]*([^\r\n]+)$", document)
    if len(values) != 1:
        raise ValueError(f"Expected exactly one {field} in each manifest")
    return values[0].strip()


def normalized(document: str) -> str:
    return document.lstrip("\ufeff").replace("\r\n", "\n").rstrip("\n") + "\n"


def set_item(body: str, prefix: str, label: str, checked: bool) -> str:
    pattern = rf"(?m)^- \[[ xX]\] {re.escape(prefix)}[^\r\n]*\r?$"
    found = list(re.finditer(pattern, body))
    if len(found) != 1:
        raise RuntimeError(f"WinGet PR template changed around '{prefix}'; checklist was not overwritten")
    match = found[0]
    return body[:match.start()] + f"- [{'x' if checked else ' '}] {label}" + body[match.end():]


def cla_result(client, sha):
    query = urlencode({"check_name": "license/cla", "filter": "latest", "per_page": 100})
    result = client.request(f"{REPO}/commits/{sha}/check-runs?{query}")
    if not isinstance(result, dict) or result.get("total_count", 0) > len(result.get("check_runs", [])):
        return False, "Microsoft CLA result is unavailable"
    checks = [check for check in result.get("check_runs", []) if check.get("name") == "license/cla"
              and check.get("app", {}).get("slug") == "microsoft-github-policy-service" and check.get("head_sha") == sha]
    if not checks:
        return False, "Waiting for Microsoft's license/cla check"
    check = max(checks, key=lambda value: value["id"])
    if check.get("status") == "completed" and check.get("conclusion") == "success":
        return True, "Confirmed by Microsoft's license/cla check"
    if check.get("status") == "completed":
        return False, "Microsoft has not confirmed the CLA; follow https://cla.opensource.microsoft.com"
    return False, "Waiting for Microsoft's license/cla check"


def update_checklist(client, directory, version, run_url, *, number=None, validated=False, installed=False,
                     cla_wait_seconds=120, sleep=time.sleep):
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version) or directory.name != version:
        raise ValueError("Manifest folder and release version must agree")
    if not re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/actions/runs/\d+(?:/attempts/\d+)?", run_url):
        raise ValueError("A GitHub Actions run URL is required as verification evidence")
    if number is not None and number <= 0:
        raise ValueError("Invalid WinGet pull request number")
    if number is None:
        # Search indexing can lag immediately after wingetcreate opens the PR.
        for attempt in range(6):
            candidates = open_pulls(client, version)
            if len(candidates) > 1:
                raise RuntimeError("More than one open submission matches this version; review duplicates")
            if candidates:
                number = candidates[0]["number"]
                break
            if client.request(f"{REPO}/contents/manifests/g/Ghostshadowplays/GhostyTools/{version}?ref=master") is not None:
                return {"published": True, "message": "This version has already merged; no open checklist needs updating"}
            if attempt < 5:
                sleep(5)
        if number is None:
            raise RuntimeError("The submitted WinGet PR could not yet be located; retry this workflow")
    pull_path = f"{REPO}/pulls/{number}"
    pull = client.request(pull_path)
    actor = client.request("user")
    if not pull or not actor or pull["user"]["login"].casefold() != actor["login"].casefold():
        raise RuntimeError("The submission token must belong to the author of this WinGet PR")
    if pull.get("merged") and pull.get("base", {}).get("repo", {}).get("full_name") == "microsoft/winget-pkgs":
        return {"published": True, "url": f"https://github.com/microsoft/winget-pkgs/pull/{number}",
                "message": "This PR has already merged; its checklist no longer needs updating"}
    if pull.get("state") != "open" or pull.get("base", {}).get("repo", {}).get("full_name") != "microsoft/winget-pkgs":
        raise RuntimeError("Only an open submission to microsoft/winget-pkgs can be updated")
    sha = pull["head"]["sha"]
    head_repo = pull["head"]["repo"]["full_name"]
    if not re.fullmatch(r"[a-fA-F0-9]{40}", sha) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", head_repo):
        raise RuntimeError("Unexpected WinGet submission head")
    files = client.request(pull_path + "/files?per_page=100")
    folder = f"manifests/g/Ghostshadowplays/GhostyTools/{version}"
    expected_names = {folder + "/" + name for name in MANIFESTS}
    if pull.get("changed_files") != 3 or not isinstance(files, list) or len(files) != 3 or {
            row["filename"] for row in files} != expected_names or any(
            row.get("status") not in {"added", "modified"} or row.get("previous_filename") for row in files):
        raise RuntimeError("The PR must contain exactly the three tested manifest files for one package/version")
    schemas = set()
    for name in MANIFESTS:
        local = normalized((directory / name).read_text(encoding="utf-8-sig"))
        if scalar(local, "PackageIdentifier") != PACKAGE or scalar(local, "PackageVersion") != version:
            raise ValueError("Local manifest package/version does not match the submission")
        schemas.add(scalar(local, "ManifestVersion"))
        remote = client.request(f"repos/{head_repo}/contents/{folder}/{name}?ref={sha}")
        if not remote or remote.get("encoding") != "base64":
            raise RuntimeError("Could not verify the submitted manifests against the tested files")
        if normalized(base64.b64decode(remote["content"], validate=False).decode("utf-8-sig")) != local:
            raise RuntimeError("Submitted manifest contents differ from the tested files; checklist was not updated")
    if len(schemas) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+", next(iter(schemas))):
        raise ValueError("Manifest schemas are missing or inconsistent")
    schema = next(iter(schemas))
    cla, cla_message = cla_result(client, sha)
    deadline = time.monotonic() + min(max(cla_wait_seconds, 0), 300)
    while not cla and cla_message.startswith("Waiting") and time.monotonic() < deadline:
        sleep(min(10, max(0, deadline - time.monotonic())))
        cla, cla_message = cla_result(client, sha)
    duplicates = [item for item in open_pulls(client, version) if item["number"] != number]
    # Refresh the description to preserve edits made while Microsoft's check ran.
    current = client.request(pull_path)
    if not isinstance(current, dict) or current.get("state") != "open" or current["head"]["sha"] != sha:
        raise RuntimeError("The submission changed during verification; rerun validation before updating its checklist")
    body = normalized(current.get("body") or "")
    previous = body
    tasks = [
        ("Signed the [Contributor License Agreement]", "Signed the [Contributor License Agreement](https://cla.opensource.microsoft.com)", cla),
        ("Checked that there aren't other open", "Checked that there aren't other open [pull requests](https://github.com/microsoft/winget-pkgs/pulls) for the same manifest update/change", not duplicates),
        ("This PR only modifies one (1) manifest", "This PR only modifies one (1) manifest", True),
        ("Validated manifest locally with", "Validated manifest locally with `winget validate --manifest <path>` ([validation guide](https://github.com/microsoft/winget-pkgs/blob/master/doc/ValidationFailureGuide.md))", validated),
        ("Tested manifest locally with", "Tested manifest locally with `winget install --manifest <path>`", installed),
        ("Manifest conforms to the", f"Manifest conforms to the [{schema} schema](https://github.com/microsoft/winget-pkgs/tree/master/doc/manifest/schema/{schema})", validated),
    ]
    for prefix, label, checked in tasks:
        body = set_item(body, prefix, label, checked)
    note = (f"{START}\n### Automated verification\n\n"
            f"Evidence: [GitHub Actions validation run]({run_url}).\n\n"
            f"Package: `{PACKAGE}` version `{version}`, one package/version across three manifest files.\n\n"
            f"Runner results: manifest validation {'passed' if validated else 'unconfirmed'}; "
            f"portable installation {'passed' if installed else 'unconfirmed'}. Tests execute locally on a disposable Windows runner.\n\n"
            f"CLA: {cla_message}.\n{END}")
    if START in body or END in body:
        if body.count(START) != 1 or body.count(END) != 1 or body.index(START) > body.index(END):
            raise RuntimeError("Malformed automated verification markers; description was not overwritten")
        body = body[:body.index(START)] + note + body[body.index(END) + len(END):]
    else:
        body = body.rstrip() + "\n\n" + note + "\n"
    if body != previous:
        client.request(f"{REPO}/issues/{number}", {"body": body})
    return {"url": f"https://github.com/microsoft/winget-pkgs/pull/{number}", "cla_confirmed": cla,
            "no_duplicates": not duplicates, "validated": validated, "installed": installed, "schema": schema}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest-directory", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--pull-number", type=int)
    parser.add_argument("--validated", action="store_true")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--cla-wait-seconds", type=int, default=120)
    args = parser.parse_args()
    try:
        result = update_checklist(GitHub(os.environ.get("WINGET_CREATE_GITHUB_TOKEN")), args.manifest_directory,
            args.version, args.run_url, number=args.pull_number, validated=args.validated, installed=args.installed,
            cla_wait_seconds=args.cla_wait_seconds)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        parser.exit(1, f"WinGet checklist update stopped: {error}\n")
    report = json.dumps(result, indent=2)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write("\n### WinGet submission checklist\n\n```json\n" + report + "\n```\n")
    if result.get("cla_confirmed") is False:
        print("::warning::Microsoft has not confirmed the CLA. The checkbox remains unchecked; follow the CLA link or retry after its check completes.")
    if result.get("no_duplicates") is False:
        print("::warning::Another open submission matches this package/version. Its duplicate-check checkbox remains unchecked.")


if __name__ == "__main__":
    main()
