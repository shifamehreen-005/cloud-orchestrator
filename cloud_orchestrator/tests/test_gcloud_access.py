"""Offline replacement for the old live gcloud access check.

The previous test called real `gcloud auth print-access-token` and
`gcloud projects list`. Tests must not touch Google Cloud, so this file
drives the same command lists through fake_runner().
"""

import json

from orchestrator_core import runner
from orchestrator_core.testing import fake_runner


DUMMY_TOKEN = "x" * 120


def test_gcloud_access_uses_fake_runner_not_real_cloud():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "auth", "print-access-token", stdout=DUMMY_TOKEN + "\n")
        fr.on("gcloud", "projects", "list", stdout="[]")

        token = runner.run_gcloud(["auth", "print-access-token", "--quiet"])
        listed = runner.run_gcloud(["projects", "list", "--format=json", "--quiet"])

    assert token.ok
    assert token.stdout.strip() == DUMMY_TOKEN
    assert len(token.stdout.strip()) > 100
    assert listed.ok
    assert json.loads(listed.stdout) == []
    assert fr.commands == [
        ["gcloud", "auth", "print-access-token", "--quiet"],
        ["gcloud", "projects", "list", "--format=json", "--quiet"],
    ]


def test_gcloud_access_failure_is_visible_on_fake_runner():
    with fake_runner(strict=True) as fr:
        fr.on(
            "gcloud",
            "auth",
            "print-access-token",
            returncode=1,
            stderr="ERROR: (gcloud.auth.print-access-token) There was a problem refreshing your current auth tokens.",
        )
        token = runner.run_gcloud(["auth", "print-access-token", "--quiet"])

    assert not token.ok
    assert "auth tokens" in token.stderr
