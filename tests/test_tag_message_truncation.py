"""Regression tests for oversized submission tag messages (issue #70)."""

import logging
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace


def _load_modules():
    if sys.platform == "win32":
        # The lab system targets POSIX; util.general imports fcntl at module level.
        # Provide a placeholder so these tests can also run on Windows.
        sys.modules.setdefault("fcntl", types.ModuleType("fcntl"))
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    import git

    import group_project
    import util.git

    return git, group_project, util


git, group_project, util = _load_modules()

TRUNCATION_SUFFIX = " [truncated]"
MAX_TAG_MESSAGE_SIZE = 16 * 1024
HUGE_MESSAGE_LENGTH = 2_455_491  # Size reported in issue #70.


class TagMessageTruncationTest(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="lab-system-tag-test-"))
        self.addCleanup(shutil.rmtree, self.tmp_dir, True)
        self.repo_dir = self.tmp_dir / "collection"
        self.repo = git.Repo.init(self.repo_dir, initial_branch="main")
        self.addCleanup(self.repo.close)
        with self.repo.config_writer() as config:
            config.set_value("user", "name", "Lab System Test")
            config.set_value("user", "email", "lab-system-test@example.com")
        (self.repo_dir / "file.txt").write_text("content\n", encoding="utf-8")
        self.repo.index.add(["file.txt"])
        self.commit = self.repo.index.commit("initial")

    def run_git(self, *args):
        subprocess.run(
            ["git", "-C", str(self.repo_dir), *args],
            check=True,
            capture_output=True,
        )

    def make_request(self, request_name, message):
        """Create a remote request tag with the given message and a RequestAndResponses for it."""
        message_file = self.tmp_dir / f"{request_name}.txt"
        message_file.write_text(message, encoding="utf-8")
        self.run_git(
            "tag", "-a", "-F", str(message_file), "tmp-tag", self.commit.hexsha
        )
        remote_tag_ref = f"refs/remote_tags/student/{request_name}"
        self.run_git("update-ref", remote_tag_ref, "refs/tags/tmp-tag")
        self.run_git("update-ref", "-d", "refs/tags/tmp-tag")

        remote_tag = git.Reference(self.repo, remote_tag_ref)
        group = SimpleNamespace(
            name="student-group",
            remote="student",
            repo=self.repo,
            lab=SimpleNamespace(repo_updated=False),
            repo_tag_mark_repo_updated=lambda: None,
        )
        handler_data = SimpleNamespace(
            logger=logging.getLogger("test_tag_message"),
            group=group,
            handler=SimpleNamespace(variant_failure_key="variant_failure"),
            responses={},
        )
        request = object.__new__(group_project.RequestAndResponses)
        request.lab = SimpleNamespace(repo=self.repo)
        request.handler_data = handler_data
        request.request_name = request_name
        request.responses = {"variant_failure": object()}
        request.__dict__["repo_remote_tag"] = remote_tag
        request.__dict__["repo_remote_commit"] = self.commit
        return request, remote_tag

    def local_tag_message(self):
        local_tag = util.git.normalize_tag(self.repo, "student/submission/tag")
        return util.git.tag_message(local_tag)

    def test_oversized_message_is_truncated(self):
        original = "BEGIN-" + "x" * (HUGE_MESSAGE_LENGTH - 11) + "-END"
        request, remote_tag = self.make_request("submission", original)

        with self.assertLogs("test_tag_message", level="WARNING") as logs:
            result = request.process_request_inner()

        self.assertEqual(result, {"accepted": False})
        self.assertTrue(any("truncated" in line for line in logs.output))
        local_message = self.local_tag_message()
        self.assertEqual(
            len(local_message), MAX_TAG_MESSAGE_SIZE + len(TRUNCATION_SUFFIX)
        )
        self.assertEqual(
            local_message, original[:MAX_TAG_MESSAGE_SIZE] + TRUNCATION_SUFFIX
        )
        # The student's original tag is left untouched.
        self.assertEqual(util.git.tag_message(remote_tag), original)

    def test_message_at_limit_is_copied_unchanged(self):
        original = "y" * MAX_TAG_MESSAGE_SIZE
        request, _ = self.make_request("submission", original)

        result = request.process_request_inner()

        self.assertEqual(result, {"accepted": False})
        self.assertEqual(self.local_tag_message(), original)

    def test_message_over_limit_is_truncated_with_suffix(self):
        original = "z" * (MAX_TAG_MESSAGE_SIZE + 1)
        request, _ = self.make_request("submission", original)

        with self.assertLogs("test_tag_message", level="WARNING"):
            result = request.process_request_inner()

        self.assertEqual(result, {"accepted": False})
        self.assertEqual(
            self.local_tag_message(),
            "z" * MAX_TAG_MESSAGE_SIZE + TRUNCATION_SUFFIX,
        )


if __name__ == "__main__":
    unittest.main()
