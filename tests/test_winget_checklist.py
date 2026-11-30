"""Checklist automation uses fake GitHub responses and disposable manifests."""

import base64
from copy import deepcopy
import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("winget_checklist", ROOT / ".github/scripts/update-winget-checklist.py")
assert SPEC is not None and SPEC.loader is not None
checklist = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checklist)

BODY = """## Description
Keep my release description.

- [ ] Signed the [Contributor License Agreement](https://cla.opensource.microsoft.com)
- [ ] Linked to an issue (if applicable)
  - Resolves #[Issue Number]

## Manifest Checklist
- [ ] Checked that there aren't other open [pull requests](https://github.com/microsoft/winget-pkgs/pulls) for the same manifest update/change
- [ ] This PR only modifies one (1) manifest
- [ ] Validated manifest locally with `winget validate --manifest <path>`
- [ ] Tested manifest locally with `winget install --manifest <path>`
- [ ] Manifest conforms to the [1.28 schema](https://example.test/1.28)
"""


class GitHubFixture:
    def __init__(self, directory):
        self.folder = directory
        self.sha = "a" * 40
        self.pull = {"number": 123, "state": "open", "body": BODY, "changed_files": 3, "user": {"login": "Publisher"},
            "head": {"sha": self.sha, "repo": {"full_name": "Publisher/winget-pkgs"}},
            "base": {"repo": {"full_name": "microsoft/winget-pkgs"}}}
        self.actor = {"login": "Publisher"}
        self.files = [{"filename": f"manifests/g/Ghostshadowplays/GhostyTools/8.0.11/{name}", "status": "added"}
                      for name in checklist.MANIFESTS]
        self.checks: list[dict] = [{"id": 12, "name": "license/cla", "app": {"slug": "microsoft-github-policy-service"},
                       "head_sha": self.sha, "status": "completed", "conclusion": "success"}]
        self.issues = [{"number": 123, "title": "New version: Ghostshadowplays.GhostyTools version 8.0.11"}]
        self.patches = []
        self.remote_changed = False
        self.remote_transform = None
        self.head_changed = False
        self.published = False
        self.fail_search = False
        self.reads = 0

    def request(self, path, body=None):
        if body is not None:
            if path != checklist.REPO + "/issues/123":
                raise AssertionError("Unexpected mutation")
            self.patches.append(deepcopy(body))
            self.pull["body"] = body["body"]
            return deepcopy(self.pull)
        if path == "user":
            return deepcopy(self.actor)
        if path.endswith("/pulls/123"):
            self.reads += 1
            result = deepcopy(self.pull)
            if self.head_changed and self.reads > 1:
                result["head"]["sha"] = "b" * 40
            return result
        if "/pulls/123/files?" in path:
            return deepcopy(self.files)
        if path.startswith("repos/Publisher/winget-pkgs/contents/"):
            name = path.split("?", 1)[0].rsplit("/", 1)[1]
            text = (self.folder / name).read_text(encoding="utf-8-sig")
            if self.remote_changed:
                text = text.replace("PackageVersion: 8.0.11", "PackageVersion: 8.0.99")
            if self.remote_transform:
                text = self.remote_transform(name, text)
            return {"encoding": "base64", "content": base64.b64encode(text.encode("utf-8")).decode("ascii")}
        if "/check-runs?" in path:
            return {"total_count": len(self.checks), "check_runs": deepcopy(self.checks)}
        if path.startswith("search/issues?"):
            if self.fail_search:
                raise RuntimeError("Fixture GitHub rate limit")
            return {"incomplete_results": False, "total_count": len(self.issues), "items": deepcopy(self.issues)}
        if path.startswith(checklist.REPO + "/contents/"):
            return [] if self.published else None
        raise AssertionError("Unexpected API request: " + path)


class ChecklistTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / "8.0.11"
        shutil.copytree(ROOT / "GhostyToolWinget/manifests/g/Ghostshadowplays/GhostyTools/8.0.11", self.folder)
        self.github = GitHubFixture(self.folder)
        self.run_url = "https://github.com/Publisher/Ghosty-Tools/actions/runs/1234/attempts/1"

    def update(self, **kwargs):
        options = {"number": 123, "validated": True, "installed": True, "cla_wait_seconds": 0}
        options.update(kwargs)
        return checklist.update_checklist(self.github, self.folder, "8.0.11", self.run_url, **options)

    def test_verified_manifest_tasks_and_microsoft_cla_are_checked(self):
        result = self.update()
        body = self.github.patches[0]["body"]
        self.assertEqual(body.count("- [x]"), 6)
        self.assertIn("- [ ] Linked to an issue (if applicable)", body)
        self.assertIn("Keep my release description.", body)
        self.assertIn("[1.6.0 schema]", body)
        self.assertNotIn("[1.28 schema]", body)
        self.assertIn(self.run_url, body)
        self.assertTrue(result["cla_confirmed"])

    def test_pending_failed_skipped_or_untrusted_cla_is_never_attested(self):
        for state, conclusion, app, sha in (("in_progress", None, "microsoft-github-policy-service", self.github.sha),
                ("completed", "failure", "microsoft-github-policy-service", self.github.sha),
                ("completed", "skipped", "microsoft-github-policy-service", self.github.sha),
                ("completed", "success", "untrusted-app", self.github.sha),
                ("completed", "success", "microsoft-github-policy-service", "b" * 40)):
            with self.subTest(state=state, conclusion=conclusion, app=app, sha=sha):
                self.github.pull["body"] = BODY
                self.github.checks[0].update(status=state, conclusion=conclusion, app={"slug": app}, head_sha=sha)
                result = self.update()
                self.assertFalse(result["cla_confirmed"])
                self.assertIn("- [ ] Signed the", self.github.patches[-1]["body"])

    def test_newest_microsoft_cla_result_takes_precedence(self):
        failed = {**self.github.checks[0], "id": 13, "conclusion": "failure"}
        self.github.checks.append(failed)
        self.assertFalse(self.update()["cla_confirmed"])

    def test_retries_preserve_text_and_do_not_create_duplicate_evidence_or_updates(self):
        self.update()
        self.update()
        self.assertEqual(len(self.github.patches), 1)
        self.assertEqual(self.github.pull["body"].count(checklist.START), 1)

    def test_unverified_steps_remain_unchecked(self):
        self.update(validated=False, installed=False)
        body = self.github.patches[-1]["body"]
        self.assertIn("- [ ] Validated manifest", body)
        self.assertIn("- [ ] Tested manifest", body)
        self.assertIn("- [ ] Manifest conforms", body)
        self.assertIn("manifest validation unconfirmed", body)

    def test_other_open_submission_leaves_duplicate_box_unchecked(self):
        self.github.issues.append({"number": 456, "title": self.github.issues[0]["title"]})
        result = self.update()
        self.assertFalse(result["no_duplicates"])
        self.assertIn("- [ ] Checked that there aren't other open", self.github.patches[-1]["body"])

    def test_changed_files_wrong_author_or_new_head_block_description_writes(self):
        for failure in ("files", "remote", "author", "head"):
            self.github = GitHubFixture(self.folder)
            if failure == "files":
                self.github.files[0]["filename"] = "unrelated/file.yaml"
            elif failure == "remote":
                self.github.remote_changed = True
            elif failure == "author":
                self.github.actor["login"] = "SomebodyElse"
            else:
                self.github.head_changed = True
            with self.subTest(failure=failure), self.assertRaises(RuntimeError):
                self.update()
            self.assertEqual(self.github.patches, [])

    def test_api_failure_does_not_tick_a_duplicate_check(self):
        self.github.fail_search = True
        with self.assertRaises(RuntimeError):
            self.update()
        self.assertEqual(self.github.patches, [])

    def test_unknown_template_or_malformed_markers_preserve_description(self):
        for body in (BODY.replace("Signed the [Contributor License Agreement]", "New legal agreement"), BODY + checklist.START):
            self.github.pull["body"] = body
            with self.assertRaises(RuntimeError):
                self.update()
            self.assertEqual(self.github.patches, [])

    def test_existing_pr_can_be_found_when_creator_did_not_return_a_url(self):
        result = self.update(number=None)
        self.assertIn("/pull/123", result["url"])

    def test_merged_version_is_not_edited_or_reopened(self):
        self.github.issues.clear()
        self.github.published = True
        self.assertTrue(self.update(number=None)["published"])
        self.assertEqual(self.github.patches, [])

    def test_pr_merged_between_submission_and_checklist_update_needs_no_edit(self):
        self.github.pull.update(state="closed", merged=True)
        self.assertTrue(self.update()["published"])
        self.assertEqual(self.github.patches, [])

    def test_wingetcreate_field_order_indentation_comments_and_quotes_do_not_change_manifest_data(self):
        def reformatted(_, document):
            data = yaml.safe_load(document)
            if "Moniker" in data:
                data["Moniker"] = data.pop("Moniker")
            return "# Re-serialized by wingetcreate\n" + yaml.safe_dump(data, sort_keys=True, allow_unicode=True)

        self.github.remote_transform = reformatted
        result = self.update()
        self.assertTrue(result["validated"])
        self.assertEqual(len(self.github.patches), 1)

    def test_installer_hash_casing_is_accepted_without_accepting_a_different_hash(self):
        self.assertEqual(checklist.manifest_differences({"InstallerSha256": "a" * 64}, {"InstallerSha256": "A" * 64}), [])
        self.assertTrue(checklist.manifest_differences({"InstallerSha256": "a" * 64}, {"InstallerSha256": "b" * 64}))

    def test_real_installer_changes_still_block_all_checklist_updates_and_name_the_field(self):
        changes = {"InstallerUrl": "https://example.test/other.exe", "InstallerSha256": "0" * 64, "Architecture": "arm64"}
        for field, value in changes.items():
            self.github = GitHubFixture(self.folder)

            def changed(name, document):
                if not name.endswith(".installer.yaml"):
                    return document
                data = yaml.safe_load(document)
                data["Installers"][0][field] = value
                return yaml.safe_dump(data)

            self.github.remote_transform = changed
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, field):
                self.update()
            self.assertEqual(self.github.patches, [])

    def test_changes_to_optional_fields_or_sequence_order_are_not_ignored(self):
        for mode in ("add", "remove", "change", "sequence"):
            self.github = GitHubFixture(self.folder)

            def changed(name, document):
                if ".locale." not in name:
                    return document
                data = yaml.safe_load(document)
                if mode == "add":
                    data["LicenseUrl"] = "https://example.test/license"
                elif mode == "remove":
                    del data["Moniker"]
                elif mode == "change":
                    data["Description"] += "Changed meaning."
                else:
                    data["Tags"].reverse()
                return yaml.safe_dump(data)

            self.github.remote_transform = changed
            with self.subTest(mode=mode), self.assertRaises(RuntimeError):
                self.update()
            self.assertEqual(self.github.patches, [])

    def test_scalar_types_are_compared_without_bool_integer_coercion(self):
        for left, right in ((True, 1), (False, 0), (1, 1.0), (True, "true")):
            with self.subTest(left=left, right=right):
                self.assertTrue(checklist.manifest_differences({"Field": left}, {"Field": right}))

    def test_duplicate_keys_unsafe_tags_aliases_and_multiple_documents_are_rejected(self):
        invalid = ["PackageIdentifier: A\nPackageIdentifier: A\n", "Tags: &tags [one]\nOther: *tags\n",
                   "PackageIdentifier: A\n---\nPackageIdentifier: A\n", "- list\n- root\n",
                   "Field: !!python/object/apply:os.system ['fixture-command']\n", "1: invalid key type\n"]
        with patch("os.system") as execute:
            for document in invalid:
                with self.subTest(document=document), self.assertRaises(ValueError):
                    checklist.manifest_data(document)
            execute.assert_not_called()

    def test_excessive_nesting_and_size_are_rejected(self):
        for document in ("Field: " + "[" * 60 + "0" + "]" * 60, "Field: " + "a" * (512 * 1024)):
            with self.assertRaises(ValueError):
                checklist.manifest_data(document)
