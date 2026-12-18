"""WinGet manifest generation and submission retries without publishing/installing."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("winget_manifests", ROOT / ".github/scripts/update-winget-manifests.py")
assert SPEC is not None and SPEC.loader is not None
manifests = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(manifests)


class WinGetManifestTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.template = self.root / "GhostyToolWinget" / manifests.RELATIVE / "8.0.11"
        shutil.copytree(ROOT / "GhostyToolWinget" / manifests.RELATIVE / "8.0.11", self.template)
        self.output = self.root / "generated"
        self.binary = self.root / manifests.ASSET
        self.binary.write_bytes(b"MZ disposable release fixture")
        self.checksum = self.root / (manifests.ASSET + ".sha256")
        self.update_checksum()

    def update_checksum(self):
        self.hash = hashlib.sha256(self.binary.read_bytes()).hexdigest().upper()
        self.checksum.write_text(f"{self.hash}  {manifests.ASSET}\n", encoding="ascii")

    def generate(self, version="v8.0.12"):
        return manifests.generate_manifests(self.root, version, self.binary, self.checksum, self.output)

    def test_release_version_updates_folder_three_files_url_and_actual_executable_hash(self):
        before = {path.name: path.read_bytes() for path in self.template.iterdir()}
        folder = self.generate()
        self.assertEqual(folder.name, "8.0.12")
        self.assertEqual({path.name for path in folder.iterdir()}, set(manifests.FILES))
        for path in folder.iterdir():
            self.assertIn("PackageVersion: 8.0.12\n", path.read_text())
        installer = (folder / f"{manifests.PACKAGE}.installer.yaml").read_text()
        self.assertIn(f"InstallerSha256: {self.hash}\n", installer)
        self.assertIn("/releases/download/v8.0.12/GhostyTools-Windows-x64.exe", installer)
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.template.iterdir()})

    def test_next_release_gets_its_own_new_hash_and_keeps_old_generated_version(self):
        old = self.generate()
        old_bytes = (old / f"{manifests.PACKAGE}.installer.yaml").read_bytes()
        self.binary.write_bytes(b"MZ new executable with a new signature")
        self.update_checksum()
        new = self.generate("v8.0.13")
        self.assertIn(f"InstallerSha256: {self.hash}", (new / f"{manifests.PACKAGE}.installer.yaml").read_text())
        self.assertEqual((old / f"{manifests.PACKAGE}.installer.yaml").read_bytes(), old_bytes)

    def test_wrong_checksum_wrong_asset_or_invalid_tags_write_nothing(self):
        for version in ("8.0.12", "v8.0.12-beta", "v08.0.12", "v8.0.12/../../outside", "v8.0.10"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                self.generate(version)
        for contents in (f"{'0' * 64}  {manifests.ASSET}", f"{self.hash}  Another.exe", "short"):
            self.checksum.write_text(contents, encoding="ascii")
            with self.subTest(contents=contents), self.assertRaises(ValueError):
                self.generate()
        self.assertFalse(self.output.exists())

    def test_duplicate_or_inconsistent_template_fields_stop_before_writing(self):
        path = self.template / f"{manifests.PACKAGE}.yaml"
        original = path.read_text()
        for changed in (original + "PackageVersion: 8.0.11\n", original.replace("PackageVersion: 8.0.11", "PackageVersion: 8.0.9")):
            path.write_text(changed)
            with self.assertRaises(ValueError):
                self.generate()
            self.assertFalse(self.output.exists())

    def test_retries_are_idempotent_and_changed_assets_cannot_silently_replace_a_version(self):
        folder = self.generate()
        before = {path.name: path.read_bytes() for path in folder.iterdir()}
        self.assertEqual(self.generate(), folder)
        self.binary.write_bytes(b"MZ changed same-version asset")
        self.update_checksum()
        with self.assertRaises(ValueError):
            self.generate()
        self.assertEqual(before, {path.name: path.read_bytes() for path in folder.iterdir()})

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_submission_handles_existing_versions_prs_auth_errors_and_retries_without_network(self):
        powershell = shutil.which("pwsh")
        assert powershell is not None
        folder = self.generate()
        harness = r'''
        . (Join-Path $env:WINGET_TEST_ROOT '.github/scripts/submit-winget.ps1')
        $script:submissions = 0
        $script:expected = Get-Content -LiteralPath (Join-Path $env:WINGET_TEST_FOLDER 'Ghostshadowplays.GhostyTools.installer.yaml') -Raw
        function Invoke-WebRequest {
            param($Uri, $Headers, [switch]$SkipHttpErrorCheck, $TimeoutSec, $Method, $ContentType, $Body)
            $scenario = $env:WINGET_TEST_SCENARIO
            if ($scenario -eq 'auth_error') { return @{StatusCode=403;Content='{}'} }
            if ($Uri -eq 'https://api.github.com/user') {
                return @{StatusCode=200;Content=(@{login='Ghostshadowplays'} | ConvertTo-Json)}
            }
            if ($Uri -like 'https://api.github.com/repos/*/winget-pkgs') {
                return @{StatusCode=200;Content=(@{
                    fork=$true
                    parent=@{full_name='microsoft/winget-pkgs'}
                    default_branch='master'
                } | ConvertTo-Json -Depth 5)}
            }
            if ($Uri -like '*merge-upstream') {
                return @{StatusCode=200;Content=(@{merge_type='fast-forward'} | ConvertTo-Json)}
            }
            if ($Uri -like '*contents/*installer.yaml*') {
                $text = $script:expected
                if ($scenario -eq 'changed_asset') { $text = $text -replace 'InstallerSha256: [A-F0-9]{64}', ('InstallerSha256: ' + ('0' * 64)) }
                return @{StatusCode=200;Content=(@{encoding='base64';content=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($text))} | ConvertTo-Json)}
            }
            if ($Uri -like '*contents/manifests/*') {
                $status = if ($scenario -in @('already_published','changed_asset')) {200} else {404}
                return @{StatusCode=$status;Content='[]'}
            }
            if ($Uri -like '*search/issues*') {
                $items = @()
                if ($scenario -eq 'existing_pr') { $items = @(@{title='New version: Ghostshadowplays.GhostyTools version 8.0.12';number=123;html_url='https://example.test/123'}) }
                return @{StatusCode=200;Content=(@{items=$items;incomplete_results=($scenario -eq 'incomplete_search')} | ConvertTo-Json -Depth 5)}
            }
            if ($Uri -like '*pulls/123') {
                return @{StatusCode=200;Content=(@{head=@{repo=@{full_name='fixture/winget-pkgs'};sha=('a' * 40)}} | ConvertTo-Json -Depth 5)}
            }
            throw 'Unexpected network request blocked by fixture'
        }
        function wingetcreate.exe {
            $script:submissions++
            $global:LASTEXITCODE = if ($env:WINGET_TEST_SCENARIO -eq 'submit_failure') {1} else {0}
        }
        try {
            Invoke-WinGetSubmission $env:WINGET_TEST_FOLDER '8.0.12'
            Write-Output "FIXTURE:ok:$script:submissions"
        } catch { Write-Output "FIXTURE:error:$script:submissions" }
        '''
        expected = {"new": "ok:1", "already_published": "ok:0", "existing_pr": "ok:0", "changed_asset": "error:0",
                    "auth_error": "error:0", "incomplete_search": "error:0", "submit_failure": "error:1"}
        for scenario, result in expected.items():
            environment = {**os.environ, "WINGET_TEST_ROOT": str(ROOT), "WINGET_TEST_FOLDER": str(folder),
                "WINGET_TEST_SCENARIO": scenario, "WINGET_CREATE_GITHUB_TOKEN": "fixture-token-never-transmitted", "GITHUB_OUTPUT": ""}
            process = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", harness],
                capture_output=True, text=True, timeout=30, env=environment)
            with self.subTest(scenario=scenario):
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertIn("FIXTURE:" + result, process.stdout)

    @unittest.skipUnless(os.name == "nt" and shutil.which("winget"), "Native WinGet validation")
    def test_generated_manifest_passes_native_validation_without_installing(self):
        winget = shutil.which("winget")
        assert winget is not None
        process = subprocess.run([winget, "validate", str(self.generate())], capture_output=True, timeout=45)
        self.assertEqual(process.returncode, 0, process.stdout.decode("utf-8", errors="replace") + process.stderr.decode("utf-8", errors="replace"))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_workflow_uses_setup_python_path_when_store_alias_is_first_on_path(self):
        workflow = (ROOT / ".github/workflows/winget-publish.yml").read_text()
        self.assertEqual(workflow.count("PYTHON_EXECUTABLE: ${{ steps.python.outputs.python-path }}"), 3)
        self.assertIn("& $env:PYTHON_EXECUTABLE .github/scripts/update-winget-manifests.py", workflow)
        self.assertIn("& $env:PYTHON_EXECUTABLE @arguments", workflow)
        powershell = shutil.which("pwsh")
        assert powershell is not None
        aliases = self.root / "WindowsApps"
        aliases.mkdir()
        (aliases / "python.cmd").write_text("@echo Python Store alias invoked\n@exit /b 99\n")
        (aliases / "python").write_text("#!/bin/sh\nexit 99\n")
        (aliases / "python").chmod(0o700)
        process = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command",
            "& $env:PYTHON_EXECUTABLE -c 'print(123456)'; exit $LASTEXITCODE"], capture_output=True, text=True, timeout=30,
            env={**os.environ, "PATH": str(aliases) + os.pathsep + os.environ.get("PATH", ""), "PYTHON_EXECUTABLE": sys.executable})
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("123456", process.stdout)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_credentials_prefer_winget_token_allow_release_pat_and_fail_when_empty(self):
        powershell = shutil.which("pwsh")
        assert powershell is not None
        workflow = (ROOT / ".github/workflows/winget-publish.yml").read_text()
        # All secret-bearing steps must use the same selection; credentials must
        # remain scoped to those steps, rather than exposed to installation tests.
        selection = "WINGET_CREATE_GITHUB_TOKEN: ${{ secrets.WINGET_TOKEN || secrets.GH_PAT }}"
        self.assertEqual(workflow.count(selection), 3)
        self.assertNotIn("github.token", selection)
        for filename in ("winget-publish.yml", "release.yml"):
            document = (ROOT / ".github/workflows" / filename).read_text()
            self.assertRegex(document, r"(?m)^      GH_PAT:\n        required: false$")
        step = workflow.split("      - name: Check submission credentials\n", 1)[1].split("      - name:", 1)[0]
        script = "\n".join(line[10:] for line in step.split("        run: |\n", 1)[1].splitlines())
        for token in ("", " ", "fixture-preferred-token", "fixture-release-pat"):
            process = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=30, env={**os.environ, "WINGET_CREATE_GITHUB_TOKEN": token})
            with self.subTest(token_available=bool(token.strip())):
                self.assertEqual(process.returncode == 0, bool(token.strip()), process.stderr)
                if token.strip():
                    self.assertNotIn(token, process.stdout + process.stderr)
                else:
                    self.assertIn("WINGET_TOKEN", process.stderr)
                    self.assertIn("GH_PAT", process.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_workflow_powershell_blocks_parse_without_executing_them(self):
        powershell = shutil.which("pwsh")
        assert powershell is not None
        workflow = (ROOT / ".github/workflows/winget-publish.yml").read_text()
        blocks = re.findall(r"(?m)^[ ]{8}run: \|\n((?:[ ]{10}.*\n|\n)+)", workflow)
        self.assertGreaterEqual(len(blocks), 10)
        fixture = self.root / "powershell-blocks.json"
        fixture.write_text(json.dumps(["\n".join(line[10:] for line in block.splitlines()) for block in blocks]), encoding="utf-8")
        parser = r'''
        $ErrorActionPreference = 'Stop'
        $blocks = Get-Content -LiteralPath $env:WINGET_SCRIPT_FIXTURE -Raw | ConvertFrom-Json
        foreach ($block in $blocks) {
            $tokens = $null; $parseErrors = $null
            [void][Management.Automation.Language.Parser]::ParseInput($block, [ref]$tokens, [ref]$parseErrors)
            if ($parseErrors.Count) { throw ($parseErrors | Out-String) }
        }
        '''
        result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", parser], capture_output=True,
            text=True, timeout=30, env={**os.environ, "WINGET_SCRIPT_FIXTURE": str(fixture)})
        self.assertEqual(result.returncode, 0, result.stderr)
