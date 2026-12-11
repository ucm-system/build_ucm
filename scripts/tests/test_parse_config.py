"""Local unit tests for scripts/parse_config.py.

Run from the repository root:

    python -m unittest scripts.tests.test_parse_config
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

from scripts import parse_config


ASCEND_BODY = """## Build Configuration

```yaml
build_config:
  base_image: quay.io/ascend/vllm-ascend:v0.34.0rc1  # CANN 9.3.0 image
  platform: ascend
  ucm_ref: develop
  upload_to_release: false
```

## Notes

Private branch: `feature/ucm-fix`.
"""

FORM_LABELS = {
    "base_image": "Base image",
    "platform": "Platform",
    "arch": "Architecture",
    "ucm_repo": "UCM repository",
    "ucm_ref": "UCM ref",
    "python_version": "Python version",
    "upload_to_release": "Upload to Release",
    "dist_name": "Distribution name",
}


def form_body(**values: str) -> str:
    lines: list[str] = []
    for key, label in FORM_LABELS.items():
        lines += [f"### {label}", "", values.get(key, "_No response_"), ""]
    return "\n".join(lines)


FORM_ASCEND_BODY = form_body(
    base_image="quay.io/ascend/vllm-ascend:v0.34.0rc1",
    platform="ascend",
    arch="auto",
    ucm_repo="ModelEngine-Group/unified-cache-management",
    ucm_ref="develop",
    python_version="auto",
    upload_to_release="false",
    dist_name="uc-manager",
)


class ExtractBuildConfigTest(unittest.TestCase):
    def test_extracts_fenced_yaml_with_comments(self) -> None:
        raw = parse_config.extract_build_config(ASCEND_BODY)
        self.assertEqual(raw["platform"], "ascend")
        self.assertEqual(raw["base_image"], "quay.io/ascend/vllm-ascend:v0.34.0rc1")
        self.assertEqual(raw["upload_to_release"], "false")

    def test_unquoted_python_version_keeps_trailing_zero(self) -> None:
        body = "```yaml\nbuild_config:\n  platform: simu\n  python_version: 3.10\n```\n"
        raw = parse_config.extract_build_config(body)
        self.assertEqual(raw["python_version"], "3.10")

    def test_extracts_issue_form(self) -> None:
        raw = parse_config.extract_build_config(FORM_ASCEND_BODY)
        self.assertEqual(raw["platform"], "ascend")
        self.assertEqual(raw["base_image"], "quay.io/ascend/vllm-ascend:v0.34.0rc1")
        self.assertEqual(raw["upload_to_release"], "false")
        config = parse_config.normalize_config(raw, "CONTRIBUTOR")
        self.assertEqual(config["targets"][0]["arch"], "arm64")

    def test_form_allows_empty_base_image_for_simu(self) -> None:
        body = form_body(platform="simu", arch="auto", ucm_ref="develop")
        raw = parse_config.extract_build_config(body)
        self.assertEqual(raw.get("base_image", ""), "")
        config = parse_config.normalize_config(raw, "CONTRIBUTOR")
        self.assertEqual(
            [target["arch"] for target in config["targets"]], ["amd64", "arm64"]
        )

    def test_form_without_platform_raises(self) -> None:
        with self.assertRaises(parse_config.ConfigError):
            parse_config.extract_build_config("### Base image\n\npython:3.12\n")

    def test_extracts_block_without_language_tag(self) -> None:
        body = "```\nbuild_config:\n  platform: simu\n```\n"
        self.assertEqual(parse_config.extract_build_config(body), {"platform": "simu"})

    def test_missing_block_raises(self) -> None:
        with self.assertRaises(parse_config.ConfigError):
            parse_config.extract_build_config("no config here")

    def test_multiple_blocks_use_first(self) -> None:
        body = (
            "```yaml\nbuild_config:\n  platform: simu\n```\n"
            "```yaml\nbuild_config:\n  platform: cuda\n```\n"
        )
        self.assertEqual(
            parse_config.extract_build_config(body)["platform"], "simu"
        )

    def test_invalid_yaml_raises(self) -> None:
        body = "```yaml\nbuild_config:\n  platform: [simu\n```\n"
        with self.assertRaises(parse_config.ConfigError):
            parse_config.extract_build_config(body)


class NormalizeConfigTest(unittest.TestCase):
    def test_ascend_defaults_to_arm64_and_auto_python(self) -> None:
        config = parse_config.normalize_config(
            {
                "base_image": "quay.io/ascend/vllm-ascend:v0.34.0rc1",
                "platform": "ascend",
            }
        )
        self.assertEqual(config["platform"], "ascend")
        self.assertEqual(config["ucm_repo"], parse_config.DEFAULT_REPO)
        self.assertEqual(config["ucm_ref"], parse_config.DEFAULT_REF)
        self.assertEqual(config["python_version"], "auto")
        self.assertTrue(config["upload_to_release"])
        self.assertEqual(len(config["targets"]), 1)
        target = config["targets"][0]
        self.assertEqual(target["arch"], "arm64")
        self.assertEqual(target["runner"], "ubuntu-24.04-arm")
        self.assertEqual(target["python_version"], "auto")

    def test_private_repo_and_commit_sha(self) -> None:
        sha = "0123456789abcdef0123456789abcdef01234567"
        config = parse_config.normalize_config(
            {
                "base_image": "quay.io/ascend/vllm-ascend@sha256:" + "a" * 64,
                "platform": "ascend",
                "arch": "x86_64",
                "ucm_repo": "acme/private-ucm.git",
                "ucm_ref": sha,
                "dist_name": "uc-manager-cann-a2",
            }
        )
        self.assertEqual(config["ucm_repo"], "acme/private-ucm")
        self.assertEqual(config["ucm_ref"], sha)
        self.assertEqual(config["targets"][0]["arch"], "amd64")
        self.assertEqual(config["targets"][0]["runner"], "ubuntu-latest")
        self.assertEqual(config["targets"][0]["dist_name"], "uc-manager-cann-a2")

    def test_simu_without_image_builds_both_arches(self) -> None:
        config = parse_config.normalize_config({"platform": "simu"})
        self.assertEqual(
            [target["arch"] for target in config["targets"]], ["amd64", "arm64"]
        )
        self.assertEqual(
            [target["python_version"] for target in config["targets"]], ["3.12", "3.12"]
        )
        self.assertTrue(all(not target["base_image"] for target in config["targets"]))

    def test_simu_with_explicit_arch_single_target(self) -> None:
        config = parse_config.normalize_config(
            {"platform": "simu", "arch": "arm64", "python_version": "3.11"}
        )
        self.assertEqual(len(config["targets"]), 1)
        self.assertEqual(config["targets"][0]["arch"], "arm64")
        self.assertEqual(config["targets"][0]["python_version"], "3.11")

    def test_simu_with_base_image_uses_image_arch(self) -> None:
        config = parse_config.normalize_config(
            {"platform": "simu", "base_image": "python:3.12"}
        )
        self.assertEqual(len(config["targets"]), 1)
        self.assertEqual(config["targets"][0]["arch"], "amd64")
        self.assertEqual(config["targets"][0]["python_version"], "auto")

    def test_non_simu_requires_base_image(self) -> None:
        for platform in ("cuda", "ascend", "ascend-a3", "ascend-a5"):
            with self.subTest(platform=platform):
                with self.assertRaises(parse_config.ConfigError):
                    parse_config.normalize_config({"platform": platform})

    def test_invalid_platform_raises(self) -> None:
        with self.assertRaises(parse_config.ConfigError):
            parse_config.normalize_config({"platform": "rocm", "base_image": "x/y:z"})

    def test_unknown_field_raises(self) -> None:
        with self.assertRaises(parse_config.ConfigError):
            parse_config.normalize_config({"platform": "simu", "python": "3.12"})

    def test_image_url_is_rejected(self) -> None:
        with self.assertRaises(parse_config.ConfigError):
            parse_config.normalize_config(
                {
                    "platform": "ascend",
                    "base_image": "https://quay.io/ascend/vllm-ascend:v1",
                }
            )

    def test_invalid_ref_is_rejected(self) -> None:
        for ref in ("-develop", "feature//x", "a..b", "a b", "a:b"):
            with self.subTest(ref=ref):
                with self.assertRaises(parse_config.ConfigError):
                    parse_config.normalize_config(
                        {
                            "platform": "ascend",
                            "base_image": "quay.io/ascend/vllm-ascend:v1",
                            "ucm_ref": ref,
                        }
                    )

    def test_repo_url_is_rejected(self) -> None:
        with self.assertRaises(parse_config.ConfigError):
            parse_config.normalize_config(
                {
                    "platform": "simu",
                    "ucm_repo": "https://github.com/a/b.git",
                }
            )

    def test_repo_path_traversal_is_rejected(self) -> None:
        with self.assertRaises(parse_config.ConfigError):
            parse_config.normalize_config(
                {"platform": "simu", "ucm_repo": "owner/.."}
            )

    def test_bool_strings_are_accepted(self) -> None:
        config = parse_config.normalize_config(
            {"platform": "simu", "upload_to_release": "false"}
        )
        self.assertFalse(config["upload_to_release"])
        self.assertFalse(config["sparse"])

    def test_sparse_build_is_rejected(self) -> None:
        with self.assertRaises(parse_config.ConfigError):
            parse_config.normalize_config({"platform": "simu", "sparse": "true"})

    def test_non_maintainer_can_trigger_default_repo(self) -> None:
        config = parse_config.normalize_config({"platform": "simu"}, "CONTRIBUTOR")
        self.assertEqual(config["ucm_repo"], parse_config.DEFAULT_REPO)

    def test_non_maintainer_cannot_override_repo(self) -> None:
        with self.assertRaises(parse_config.ConfigError):
            parse_config.normalize_config(
                {"platform": "simu", "ucm_repo": "acme/private"}, "CONTRIBUTOR"
            )


class LoadRequestTest(unittest.TestCase):
    def test_workflow_dispatch_inputs(self) -> None:
        environ = {
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "INPUT_BASE_IMAGE": "quay.io/ascend/vllm-ascend:v0.34.0rc1",
            "INPUT_PLATFORM": "ascend",
            "INPUT_ARCH": "auto",
            "INPUT_UCM_REPO": "",
            "INPUT_UCM_REF": "",
            "INPUT_PYTHON_VERSION": "auto",
            "INPUT_UPLOAD_TO_RELEASE": "false",
            "INPUT_SPARSE": "false",
            "INPUT_DIST_NAME": "uc-manager",
        }
        with mock.patch.dict(os.environ, environ, clear=True):
            config, issue_number, event_name = parse_config.load_request()
        self.assertEqual(event_name, "workflow_dispatch")
        self.assertEqual(issue_number, 0)
        self.assertEqual(config["platform"], "ascend")
        self.assertFalse(config["upload_to_release"])

    def test_issue_event(self) -> None:
        event = {
            "issue": {
                "number": 42,
                "body": ASCEND_BODY,
                "author_association": "MEMBER",
            }
        }
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        ) as handle:
            json.dump(event, handle)
            event_path = handle.name
        try:
            environ = {
                "GITHUB_EVENT_NAME": "issues",
                "GITHUB_EVENT_PATH": event_path,
            }
            with mock.patch.dict(os.environ, environ, clear=True):
                config, issue_number, event_name = parse_config.load_request()
        finally:
            os.unlink(event_path)
        self.assertEqual(event_name, "issues")
        self.assertEqual(issue_number, 42)
        self.assertEqual(config["targets"][0]["base_image"], "quay.io/ascend/vllm-ascend:v0.34.0rc1")

    def test_issue_form_event_from_contributor(self) -> None:
        event = {
            "issue": {
                "number": 43,
                "body": FORM_ASCEND_BODY,
                "author_association": "CONTRIBUTOR",
            }
        }
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        ) as handle:
            json.dump(event, handle)
            event_path = handle.name
        try:
            environ = {
                "GITHUB_EVENT_NAME": "issues",
                "GITHUB_EVENT_PATH": event_path,
            }
            with mock.patch.dict(os.environ, environ, clear=True):
                config, issue_number, event_name = parse_config.load_request()
        finally:
            os.unlink(event_path)
        self.assertEqual(event_name, "issues")
        self.assertEqual(issue_number, 43)
        self.assertEqual(config["platform"], "ascend")
        self.assertEqual(config["targets"][0]["arch"], "arm64")


if __name__ == "__main__":
    unittest.main()
