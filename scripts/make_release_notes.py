#!/usr/bin/env python3
"""Validate built wheels and render the GitHub Release body.

Inputs are the artifacts uploaded by the build jobs:

    meta-<platform>-<arch>/build-info.json
    wheel-<platform>-<arch>/*.whl

The script is intentionally strict: a release must never contain a wheel whose
distribution name, Python ABI or architecture does not match its build info.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

from packaging.tags import Tag
from packaging.utils import canonicalize_name, parse_wheel_filename


def load_build_info(meta_dir: Path) -> list[dict]:
    infos: list[dict] = []
    for path in sorted(meta_dir.rglob("build-info.json")):
        with open(path, encoding="utf-8") as handle:
            info = json.load(handle)
        info["_meta_path"] = str(path)
        infos.append(info)
    return infos


def wheel_matches(info: dict, tags: frozenset[Tag], name: str) -> bool:
    if canonicalize_name(name) != canonicalize_name(info.get("dist_name", "uc-manager")):
        return False
    expected_python = info.get("python_abi", "")
    if expected_python and not any(tag.interpreter == expected_python for tag in tags):
        return False

    arch = info.get("arch", "")
    expected_platform = {"amd64": "x86_64", "arm64": "aarch64"}.get(arch)
    if expected_platform and not any(
        expected_platform in tag.platform for tag in tags
    ):
        return False
    return True


def validate_wheels(wheel_dir: Path, infos: list[dict]) -> list[Path]:
    wheels = sorted(wheel_dir.glob("*.whl"))
    if not wheels:
        raise SystemExit(f"没有找到 wheel: {wheel_dir}")

    by_filename = {info["wheel"]: info for info in infos if info.get("wheel")}
    for wheel in wheels:
        if wheel.name not in by_filename:
            raise SystemExit(f"{wheel.name} 没有对应的 build-info.json")
        name, _version, _build, tags = parse_wheel_filename(wheel.name)
        if not wheel_matches(by_filename[wheel.name], tags, name):
            raise SystemExit(
                f"{wheel.name} 与 build-info.json 不匹配: "
                f"python={by_filename[wheel.name].get('python_abi')} "
                f"arch={by_filename[wheel.name].get('arch')}"
            )

    if len(wheels) != len(infos):
        raise SystemExit(
            f"wheel 数量 ({len(wheels)}) 与 build-info 数量 ({len(infos)}) 不一致"
        )
    return wheels


def build_tag(infos: list[dict], platform: str) -> str:
    ref = str(infos[0].get("ucm_ref", "unknown")) if infos else "unknown"
    clean_ref = re.sub(r"[^A-Za-z0-9._-]+", "-", ref).strip("-") or "unknown"
    clean_ref = clean_ref[:40]
    arches = "-".join(sorted({str(info.get("arch", "unknown")) for info in infos}))
    pythons = "-".join(
        sorted(
            {
                str(info.get("python_abi", "unknown")).removeprefix("cp")
                for info in infos
            }
        )
    )
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"ucm-{clean_ref}-{platform}-{arches}-py{pythons}-{timestamp}"


def render_body(infos: list[dict], wheels: list[Path], repo: str, run_url: str) -> str:
    lines = [
        "## UCM Wheel Build",
        "",
        "Wheel 在目标运行时镜像（base image）内编译，并在同一镜像的全新容器里完成安装验证。",
        "",
        "| Target | Base image | Image digest | Python | CANN / SoC | Wheel |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for info in sorted(infos, key=lambda item: (item.get("platform", ""), item.get("arch", ""))):
        image = info.get("base_image") or "(host simu)"
        digest = info.get("image_digest") or "-"
        if len(digest) > 32:
            digest = digest[:32] + "…"
        runtime = (
            info.get("cann_version")
            or info.get("cuda_version")
            or info.get("torch_version")
            or "-"
        )
        soc = info.get("soc_version") or ""
        runtime_text = f"{runtime} / {soc}".strip(" /")
        lines.append(
            f"| `{info.get('platform')}/{info.get('arch')}` | `{image}` | "
            f"`{digest}` | `{info.get('python_full_version')}` | "
            f"`{runtime_text or '-'}` | `{info.get('wheel')}` |"
        )

    lines += ["", "### Build metadata", ""]
    for info in infos:
        lines += [
            f"- **{info.get('platform')}/{info.get('arch')}**",
            f"  - UCM: `{info.get('ucm_repo')}` @ `{info.get('ucm_ref')}` "
            f"({str(info.get('ucm_commit'))[:12]})",
            f"  - Wheel SHA256: `{info.get('wheel_sha256')}`",
            f"  - Built at: `{info.get('built_at')}`",
        ]

    lines += ["", "### Installation", "", "```bash"]
    for wheel in wheels:
        lines.append(f"pip install {wheel.name}")
    lines += ["```", ""]

    lines += [
        "### Notes",
        "",
        "- `simu` wheel 为纯 CPU 构建，用于开发/测试。",
        "- `cuda` / `ascend` wheel 必须在与 base image 相同运行时（CUDA/CANN 版本一致）的环境中使用。",
        "- wheel 标签为 `linux_x86_64` / `linux_aarch64`；可在同一 base image 或 glibc 不旧于构建镜像的环境中安装。",
        "",
        "### Links",
        "",
        f"- [Workflow run]({run_url})",
        f"- [UCM repository](https://github.com/{repo})",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--meta-dir", default="meta")
    parser.add_argument("--wheel-dir", default="wheels")
    parser.add_argument("--output", default="release-notes.md")
    parser.add_argument("--tag-output", default="release-tag.txt")
    parser.add_argument("--platform", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-url", required=True)
    args = parser.parse_args()

    infos = load_build_info(Path(args.meta_dir))
    if not infos:
        raise SystemExit(f"没有找到 build-info.json: {args.meta_dir}")
    wheels = validate_wheels(Path(args.wheel_dir), infos)

    tag = build_tag(infos, args.platform)
    body = render_body(infos, wheels, args.repo, args.run_url)

    Path(args.output).write_text(body, encoding="utf-8")
    Path(args.tag_output).write_text(tag, encoding="utf-8")
    print(f"release tag: {tag}")
    print(f"wheels: {', '.join(wheel.name for wheel in wheels)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
