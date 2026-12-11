#!/usr/bin/env python3
"""Parse and validate a UCM wheel build request.

The request comes either from an issue body (a fenced YAML block containing
``build_config``) or from ``workflow_dispatch`` inputs.  The result is a small
JSON contract consumed by the GitHub Actions workflow:

    config        build_config normalised to its effective values
    targets       matrix entries (one per image/arch, two for host simu)
    issue_number  issue to report back to (0 for workflow_dispatch)

Only the standard library plus PyYAML is used; the workflow installs PyYAML.
"""

from __future__ import annotations

import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

import yaml

DEFAULT_REPO = "ModelEngine-Group/unified-cache-management"
DEFAULT_REF = "develop"
PLATFORMS = ("simu", "cuda", "ascend", "ascend-a3", "ascend-a5")
ARCH_ALIASES = {
    "amd64": "amd64",
    "x86_64": "amd64",
    "arm64": "arm64",
    "aarch64": "arm64",
}
RUNNERS = {"amd64": "ubuntu-latest", "arm64": "ubuntu-24.04-arm"}
ALLOWED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
ALLOWED_KEYS = frozenset(
    {
        "base_image",
        "platform",
        "arch",
        "ucm_repo",
        "ucm_ref",
        "python_version",
        "upload_to_release",
        "sparse",
        "dist_name",
    }
)

_NAME = r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
# [registry[:port]/]path[:tag][@sha256:<64 hex>]
IMAGE_RE = re.compile(
    rf"^(?:{_NAME}(?::[0-9]+)?/)?(?:{_NAME}/)*{_NAME}"
    rf"(?::[A-Za-z0-9_][A-Za-z0-9._-]{{0,127}})?"
    r"(?:@sha256:[0-9a-f]{64})?$"
)
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
PYTHON_RE = re.compile(r"^\d+\.\d+$")
DIST_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FENCE_RE = re.compile(r"```[ \t]*([A-Za-z0-9_-]*)[ \t]*\r?\n(.*?)```", re.DOTALL)
REF_FORBIDDEN = ("..", "//", "@{", "\\", "~", "^", ":", "?", "*", "[", " ")
FORM_FIELD_LABELS = {
    "base_image": "Base image",
    "platform": "Platform",
    "arch": "Architecture",
    "ucm_repo": "UCM repository",
    "ucm_ref": "UCM ref",
    "python_version": "Python version",
    "upload_to_release": "Upload to Release",
    "dist_name": "Distribution name",
}
FORM_LABEL_TO_KEY = {label: key for key, label in FORM_FIELD_LABELS.items()}
FORM_HEADING_RE = re.compile(r"^###\s+(?P<label>.+?)\s*$", re.MULTILINE)


class ConfigError(ValueError):
    """A request that must not be built."""


def _as_str(value: Any, field: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, (str, int, float)):
        raise ConfigError(f"{field} 必须是字符串，收到 {type(value).__name__}")
    return str(value).strip()


def _as_bool(value: Any, field: str, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "yes", "on", "1"):
            return True
        if normalized in ("false", "no", "off", "0"):
            return False
    raise ConfigError(f"{field} 必须是 true/false，收到 {value!r}")


def _default_arch(platform: str) -> str:
    # Ascend production hosts are typically aarch64; CUDA hosts amd64.
    return "arm64" if platform.startswith("ascend") else "amd64"


def _normalize_arch(value: str, platform: str) -> tuple[str, bool]:
    raw = value.strip().lower()
    if raw in ("", "auto"):
        return _default_arch(platform), False
    if raw not in ARCH_ALIASES:
        raise ConfigError(
            f"arch 必须是 auto/amd64/arm64（也接受 x86_64/aarch64），收到 {value!r}"
        )
    return ARCH_ALIASES[raw], True


def _validate_ref(ref: str) -> None:
    if not REF_RE.fullmatch(ref):
        raise ConfigError(
            "ucm_ref 只能包含字母、数字、. _ / -，且必须以字母或数字开头"
        )
    for token in REF_FORBIDDEN:
        if token in ref:
            raise ConfigError(f"ucm_ref 含有非法片段 {token!r}: {ref!r}")


def _form_value(value: str) -> str:
    lines = [line.strip() for line in value.strip().splitlines() if line.strip()]
    if not lines:
        return ""
    first = lines[0]
    if first in ("_No response_", "No response"):
        return ""
    return first


def extract_form_config(body: str) -> dict[str, Any] | None:
    """Return a mapping built from an Issue Form body, if present."""
    headings = list(FORM_HEADING_RE.finditer(body))
    if not headings:
        return None

    fields: dict[str, str] = {}
    for index, match in enumerate(headings):
        label = match.group("label").strip()
        key = FORM_LABEL_TO_KEY.get(label)
        if key is None or key in fields:
            continue
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        fields[key] = _form_value(body[match.end() : end])

    if "platform" not in fields or len(fields) < 2:
        return None
    return fields


def extract_build_config(body: str) -> dict[str, Any]:
    """Return the configuration from a YAML block or an Issue Form body."""
    candidates: list[dict[str, Any]] = []
    yaml_errors: list[str] = []

    for _language, block in FENCE_RE.findall(body):
        if "build_config:" not in block:
            continue
        try:
            # BaseLoader keeps every scalar as a string: unquoted 3.10 stays
            # "3.10" (not float 3.1) and commit SHAs keep leading zeros.
            document = yaml.load(block, Loader=yaml.BaseLoader)
        except yaml.YAMLError as exc:
            yaml_errors.append(str(exc).strip())
            continue
        if isinstance(document, dict) and isinstance(document.get("build_config"), dict):
            candidates.append(document["build_config"])

    if candidates:
        # Older issues may include multiple example blocks; use the first.
        return candidates[0]

    form_config = extract_form_config(body)
    if form_config is not None:
        return form_config

    if yaml_errors:
        raise ConfigError("build_config YAML 解析失败:\n" + "\n".join(yaml_errors))
    raise ConfigError(
        "未找到构建配置。请使用 Issue 表单（UCM Wheel Build Request），"
        "或在 Issue 中粘贴包含 build_config: 的 ```yaml 代码块。"
    )


def normalize_config(raw: Any, author_association: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError("build_config 必须是一个 YAML 映射")

    unknown = sorted(set(raw) - ALLOWED_KEYS)
    if unknown:
        raise ConfigError(
            "build_config 含有未知字段: "
            + ", ".join(unknown)
            + "；允许的字段: "
            + ", ".join(sorted(ALLOWED_KEYS))
        )

    platform = _as_str(raw.get("platform"), "platform").lower()
    if not platform:
        raise ConfigError("platform 必填（simu/cuda/ascend/ascend-a3/ascend-a5）")
    if platform not in PLATFORMS:
        raise ConfigError(
            f"platform 必须是 {', '.join(PLATFORMS)} 之一，收到 {platform!r}"
        )

    base_image = _as_str(raw.get("base_image"), "base_image")
    if base_image:
        if not IMAGE_RE.fullmatch(base_image):
            raise ConfigError(
                "base_image 必须是合法的 OCI 引用（repository[:tag][@sha256:...]），"
                f"不能是 URL，收到 {base_image!r}"
            )
    if platform != "simu" and not base_image:
        raise ConfigError(
            f"platform={platform} 必须提供 base_image（目标运行时镜像，例如 "
            "quay.io/ascend/vllm-ascend:v0.34.0rc1）"
        )

    arch, arch_explicit = _normalize_arch(_as_str(raw.get("arch"), "arch"), platform)

    ucm_repo = _as_str(raw.get("ucm_repo"), "ucm_repo") or DEFAULT_REPO
    if ucm_repo.endswith(".git"):
        ucm_repo = ucm_repo[:-4]
    if not REPO_RE.fullmatch(ucm_repo):
        raise ConfigError(
            f"ucm_repo 必须是 owner/name 形式（不要填 URL），收到 {ucm_repo!r}"
        )
    if any(part in ("", ".", "..") for part in ucm_repo.split("/")):
        raise ConfigError(f"ucm_repo 含有非法的路径片段: {ucm_repo!r}")
    if (
        ucm_repo != DEFAULT_REPO
        and author_association is not None
        and author_association not in ALLOWED_ASSOCIATIONS
    ):
        raise ConfigError(
            "任何人都可以触发默认 UCM 仓库的构建；指定非默认 ucm_repo "
            "（尤其是私有仓库）仅限维护者，以避免 UCM_REPO_TOKEN 被滥用。"
        )

    ucm_ref = _as_str(raw.get("ucm_ref"), "ucm_ref") or DEFAULT_REF
    _validate_ref(ucm_ref)

    python_version = (_as_str(raw.get("python_version"), "python_version") or "auto").lower()
    if python_version != "auto" and not PYTHON_RE.fullmatch(python_version):
        raise ConfigError(
            f"python_version 必须是 auto 或 X.Y，收到 {python_version!r}"
        )

    upload_to_release = _as_bool(
        raw.get("upload_to_release"), "upload_to_release", default=True
    )
    sparse = _as_bool(raw.get("sparse"), "sparse", default=False)
    if sparse:
        raise ConfigError(
            "sparse=true（Ascend 自定义算子）暂未纳入本 workflow："
            "本流程只构建标准 wheel。请使用 UCM 的 scripts/build_ascend.sh，"
            "或把 sparse 设为 false。"
        )

    dist_name = _as_str(raw.get("dist_name"), "dist_name") or "uc-manager"
    if not DIST_RE.fullmatch(dist_name):
        raise ConfigError(
            f"dist_name 只能包含小写字母、数字和 -，收到 {dist_name!r}"
        )

    warnings: list[str] = []

    targets: list[dict[str, Any]] = []

    def add_target(target_arch: str, target_python: str) -> None:
        targets.append(
            {
                "platform": platform,
                "arch": target_arch,
                "runner": RUNNERS[target_arch],
                "base_image": base_image,
                "ucm_repo": ucm_repo,
                "ucm_ref": ucm_ref,
                "python_version": target_python,
                "sparse": sparse,
                "dist_name": dist_name,
                "label": f"{platform}-{target_arch}",
            }
        )

    if base_image:
        add_target(arch, python_version)
    elif platform == "simu":
        # Host build keeps the historical x86_64 + aarch64 behaviour unless the
        # requester pins an architecture.
        host_python = "3.12" if python_version == "auto" else python_version
        for target_arch in ([arch] if arch_explicit else ["amd64", "arm64"]):
            add_target(target_arch, host_python)

    if not targets:
        raise ConfigError("没有可构建的目标，请检查 platform/arch/base_image")

    return {
        "platform": platform,
        "base_image": base_image,
        "arch": arch if arch_explicit else "auto",
        "ucm_repo": ucm_repo,
        "ucm_ref": ucm_ref,
        "python_version": python_version,
        "upload_to_release": upload_to_release,
        "sparse": sparse,
        "dist_name": dist_name,
        "targets": targets,
        "warnings": warnings,
    }


def load_request() -> tuple[dict[str, Any], int, str]:
    """Read the GitHub event and return (config, issue_number, event_name)."""
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    if event_name == "workflow_dispatch":
        raw = {
            "base_image": os.environ.get("INPUT_BASE_IMAGE", ""),
            "platform": os.environ.get("INPUT_PLATFORM", ""),
            "arch": os.environ.get("INPUT_ARCH", "auto"),
            "ucm_repo": os.environ.get("INPUT_UCM_REPO", ""),
            "ucm_ref": os.environ.get("INPUT_UCM_REF", ""),
            "python_version": os.environ.get("INPUT_PYTHON_VERSION", "auto"),
            "upload_to_release": os.environ.get("INPUT_UPLOAD_TO_RELEASE", "true"),
            "sparse": os.environ.get("INPUT_SPARSE", "false"),
            "dist_name": os.environ.get("INPUT_DIST_NAME", "uc-manager"),
        }
        return normalize_config(raw), 0, event_name

    if event_name != "issues":
        raise ConfigError(f"不支持的事件类型: {event_name or '<empty>'}")

    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path or not Path(event_path).is_file():
        raise ConfigError("找不到 GITHUB_EVENT_PATH 指向的 event 文件")
    with open(event_path, encoding="utf-8") as handle:
        event = json.load(handle)

    issue = event.get("issue") or {}
    body = issue.get("body") or ""
    issue_number = int(issue.get("number") or 0)
    association = str(issue.get("author_association") or "")
    return (
        normalize_config(extract_build_config(body), association),
        issue_number,
        event_name,
    )


def _write_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        print(f"{name}={value}")
        return
    delimiter = f"UCM_EOF_{uuid.uuid4().hex}"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"{name}<<{delimiter}\n{value}\n{delimiter}\n")


def _write_summary(config: dict[str, Any], issue_number: int) -> None:
    lines = [
        "### UCM build request",
        "",
        f"- platform: `{config['platform']}`",
        f"- base_image: `{config['base_image'] or '(host build)'}`",
        f"- ucm: `{config['ucm_repo']}@{config['ucm_ref']}`",
        f"- python_version: `{config['python_version']}`",
        f"- upload_to_release: `{str(config['upload_to_release']).lower()}`",
        f"- issue: `{issue_number or 'workflow_dispatch'}`",
        "",
        "| target | runner | base image |",
        "| --- | --- | --- |",
    ]
    for target in config["targets"]:
        lines.append(
            f"| {target['label']} | {target['runner']} | "
            f"{target['base_image'] or '(host)'} |"
        )
    for warning in config.get("warnings", []):
        lines.append("")
        lines.append(f"> warning: {warning}")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")


def main() -> int:
    try:
        config, issue_number, _event_name = load_request()
    except ConfigError as exc:
        message = str(exc)
        print("::error::" + message.replace("\n", "; "))
        Path("parse-error.txt").write_text(message + "\n", encoding="utf-8")
        return 1
    except Exception as exc:  # noqa: BLE001 - the workflow must report anything
        message = f"{type(exc).__name__}: {exc}"
        print("::error::" + message)
        Path("parse-error.txt").write_text(message + "\n", encoding="utf-8")
        return 1

    targets = config["targets"]
    _write_output("config", json.dumps(config, ensure_ascii=False, sort_keys=True))
    _write_output("targets", json.dumps(targets, ensure_ascii=False, sort_keys=True))
    _write_output(
        "matrix",
        json.dumps({"include": targets}, ensure_ascii=False, sort_keys=True),
    )
    _write_output("issue_number", str(issue_number))
    _write_output("has_targets", "true")
    _write_output("platform", config["platform"])
    _write_output("ucm_ref", config["ucm_ref"])
    _write_summary(config, issue_number)

    print(f"platform: {config['platform']}")
    print(f"base_image: {config['base_image'] or '(host build)'}")
    print(f"ucm: {config['ucm_repo']}@{config['ucm_ref']}")
    print(f"python_version: {config['python_version']}")
    print(f"upload_to_release: {config['upload_to_release']}")
    print(f"targets: {', '.join(target['label'] for target in targets)}")
    for warning in config.get("warnings", []):
        print(f"::warning::{warning}")
    if issue_number:
        print(f"issue: #{issue_number}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
