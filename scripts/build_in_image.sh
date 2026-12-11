#!/usr/bin/env bash
# Build the UCM wheel inside the target runtime image.
#
# Required environment:
#   PLATFORM      simu | cuda | ascend | ascend-a3 | ascend-a5
#   ARCH          amd64 | arm64 (defaults to uname -m)
# Optional environment:
#   SRC_DIR       source checkout (default /src)
#   OUT_DIR       artifact directory (default /out)
#   PYTHON_VERSION auto | X.Y (validated against the image interpreter)
#   SPARSE        true/false
#   DIST_NAME     wheel distribution name (default uc-manager)
#   BASE_IMAGE, IMAGE_DIGEST, UCM_REPO, UCM_REF, UCM_COMMIT, SOURCE_DATE_EPOCH
#
# The script never falls back to another platform. A missing toolchain is a
# hard failure: a wheel labelled ascend/cuda must not silently be a simu wheel.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=container_common.sh
source "${SCRIPT_DIR}/container_common.sh"

SRC_DIR="${SRC_DIR:-/src}"
OUT_DIR="${OUT_DIR:-/out}"
PLATFORM="${PLATFORM:?PLATFORM is required}"
ARCH="$(normalize_arch "${ARCH:-$(uname -m)}")" || fail "不支持的架构: ${ARCH:-$(uname -m)}"
PYTHON_VERSION="${PYTHON_VERSION:-auto}"
SPARSE="${SPARSE:-false}"
DIST_NAME="${DIST_NAME:-uc-manager}"
BASE_IMAGE="${BASE_IMAGE:-host}"
IMAGE_DIGEST="${IMAGE_DIGEST:-none}"
UCM_REPO="${UCM_REPO:-unknown}"
UCM_REF="${UCM_REF:-unknown}"
UCM_COMMIT="${UCM_COMMIT:-unknown}"

log() {
  printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

mkdir -p "${OUT_DIR}"
rm -f "${OUT_DIR}"/*.whl

log "UCM wheel build"
log "  platform=${PLATFORM} arch=${ARCH} python=${PYTHON_VERSION}"
log "  base_image=${BASE_IMAGE}"
log "  image_digest=${IMAGE_DIGEST}"
log "  source=${UCM_REPO}@${UCM_REF} (${UCM_COMMIT})"
log "  source_dir=${SRC_DIR} out_dir=${OUT_DIR}"

if [[ ! -d "${SRC_DIR}" ]]; then
  fail "找不到源码目录 ${SRC_DIR}"
fi

source_accelerator_env "${PLATFORM}"
assert_platform_toolchain "${PLATFORM}" "${ARCH}"

PY="$(python_bin)"
DETECTED_PYTHON="$(detect_python_version "${PY}")"
log "python: ${PY} (${DETECTED_PYTHON})"
"${PY}" -c 'import platform; print("python_full:", platform.python_version())'
ensure_pip "${PY}"

if [[ "${PYTHON_VERSION}" != "auto" && "${PYTHON_VERSION}" != "${DETECTED_PYTHON}" ]]; then
  fail "请求的 python_version=${PYTHON_VERSION} 与镜像解释器 ${DETECTED_PYTHON} 不一致。" \
    "wheel 的 cpXX tag 由镜像里的 Python 决定，请改用包含 Python ${PYTHON_VERSION} 的 base_image，" \
    "或把 python_version 改成 ${DETECTED_PYTHON}/auto。"
fi

log "Installing build tooling"
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_NO_CACHE_DIR=1
BUILD_TOOLS=(
  "build==1.3.0"
  "setuptools==75.8.2"
  "wheel==0.45.1"
  "packaging==24.2"
)
if ! command -v cmake >/dev/null 2>&1; then
  BUILD_TOOLS+=("cmake==3.31.6")
fi
if ! "${PY}" -m pip install --quiet "${BUILD_TOOLS[@]}"; then
  log "pip install failed; retrying with --break-system-packages"
  "${PY}" -m pip install --quiet --break-system-packages "${BUILD_TOOLS[@]}"
fi

for tool in gcc g++ make git; do
  command -v "${tool}" >/dev/null 2>&1 || fail \
    "base_image 缺少编译工具 ${tool}；请使用带 build-essential/gcc/g++/make/git 的镜像。"
done
command -v cmake >/dev/null 2>&1 || fail "base_image 缺少 cmake（pip 安装也失败）"

BUILD_SRC=/tmp/ucm-build-src
log "Copying source to ${BUILD_SRC}"
rm -rf "${BUILD_SRC}"
cp -a "${SRC_DIR}" "${BUILD_SRC}"
# The mounted checkout may be owned by the runner UID while the container runs
# as root; normalise ownership so git/CMake do not hit safe.directory errors.
chown -R "$(id -u):$(id -g)" "${BUILD_SRC}" 2>/dev/null || true
cd "${BUILD_SRC}"

if [[ "${DIST_NAME}" != "uc-manager" ]]; then
  log "Setting distribution name to ${DIST_NAME}"
  "${PY}" - "${DIST_NAME}" <<'PY'
import pathlib
import re
import sys

dist_name = sys.argv[1]
path = pathlib.Path("pyproject.toml")
text = path.read_text(encoding="utf-8")
updated, count = re.subn(
    r'^name = "uc-manager"$', f'name = "{dist_name}"', text, count=1, flags=re.M
)
if count != 1:
    raise SystemExit("pyproject.toml 中找不到唯一的 project.name = \"uc-manager\"")
path.write_text(updated, encoding="utf-8")
PY
fi

export PLATFORM
export UCM_BUILD_CPU_ARCH="${ARCH}"
if [[ "${SPARSE}" == "true" ]]; then
  export ENABLE_SPARSE=TRUE
else
  export ENABLE_SPARSE=FALSE
fi
if [[ -n "${SOURCE_DATE_EPOCH}" && "${SOURCE_DATE_EPOCH}" =~ ^[0-9]+$ ]]; then
  export SOURCE_DATE_EPOCH
  log "SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}"
fi

log "python -m build --wheel --no-isolation (PLATFORM=${PLATFORM}, UCM_BUILD_CPU_ARCH=${ARCH})"
"${PY}" -m build --wheel --no-isolation --skip-dependency-check \
  --outdir "${OUT_DIR}"

mapfile -t wheels < <(find "${OUT_DIR}" -maxdepth 1 -type f -name '*.whl' | sort)
if [[ ${#wheels[@]} -ne 1 ]]; then
  fail "预期恰好生成 1 个 wheel，实际 ${#wheels[@]} 个: ${wheels[*]:-<none>}"
fi
WHEEL="${wheels[0]}"
log "wheel: ${WHEEL}"

log "Inspecting wheel contents"
"${PY}" - "${WHEEL}" "${PLATFORM}" <<'PY' | tee "${OUT_DIR}/wheel-contents.txt"
import sys
import zipfile

wheel, platform = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(wheel) as archive:
    names = archive.namelist()

for name in names:
    print(name)
native = [name for name in names if name.endswith(".so") or ".so." in name]
print()
print(f"# native libraries: {len(native)}")
if platform != "simu" and not native:
    raise SystemExit(
        f"wheel 里没有 native .so，platform={platform} 的产物不可用；"
        "检查 base_image 是否包含正确的工具链/CANN/CUDA"
    )
PY

SO_DIR=/tmp/ucm-wheel-so
rm -rf "${SO_DIR}"
mkdir -p "${SO_DIR}"
"${PY}" - "${WHEEL}" "${SO_DIR}" <<'PY'
import pathlib
import sys
import zipfile

wheel, target = sys.argv[1], pathlib.Path(sys.argv[2])
with zipfile.ZipFile(wheel) as archive:
    for name in archive.namelist():
        if name.endswith(".so") or ".so." in name:
            destination = target / pathlib.Path(name).name
            destination.write_bytes(archive.read(name))
PY

log "Recording native library dependencies"
{
  echo "# native libraries"
  find "${SO_DIR}" -type f -name '*.so*' | sort
  while IFS= read -r so; do
    echo
    echo "## $(basename "${so}")"
    if command -v readelf >/dev/null 2>&1; then
      readelf -d "${so}" || true
    fi
    if command -v ldd >/dev/null 2>&1; then
      ldd "${so}" 2>&1 || true
    fi
  done < <(find "${SO_DIR}" -type f -name '*.so*' | sort)
} > "${OUT_DIR}/native-libs.txt" 2>&1 || true

log "Writing build-info.json"
"${PY}" - "${WHEEL}" "${OUT_DIR}" <<'PY'
import datetime
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from importlib import metadata

wheel, out_dir = sys.argv[1], sys.argv[2]


def command_version(*command: str) -> str | None:
    try:
        output = subprocess.run(
            command, check=False, capture_output=True, text=True, timeout=15
        )
    except OSError:
        return None
    if output.returncode != 0:
        return None
    text = (output.stdout or output.stderr).strip()
    return text.splitlines()[0] if text else None


def nvcc_cuda_version() -> str | None:
    try:
        output = subprocess.run(
            ["nvcc", "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except OSError:
        return None
    if output.returncode != 0:
        return None
    match = re.search(r"release\s+([0-9]+\.[0-9]+)", output.stdout or output.stderr)
    return match.group(1) if match else None


def package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


with open(wheel, "rb") as handle:
    digest = hashlib.sha256(handle.read()).hexdigest()

python_version = platform.python_version()
parts = python_version.split(".")
info = {
    "platform": os.environ.get("PLATFORM", ""),
    "arch": os.environ.get("ARCH", ""),
    "base_image": os.environ.get("BASE_IMAGE", ""),
    "image_digest": os.environ.get("IMAGE_DIGEST", ""),
    "dist_name": os.environ.get("DIST_NAME", "uc-manager"),
    "ucm_repo": os.environ.get("UCM_REPO", ""),
    "ucm_ref": os.environ.get("UCM_REF", ""),
    "ucm_commit": os.environ.get("UCM_COMMIT", ""),
    "source_date_epoch": os.environ.get("SOURCE_DATE_EPOCH", ""),
    "python_version": f"{parts[0]}.{parts[1]}",
    "python_full_version": python_version,
    "python_abi": f"cp{parts[0]}{parts[1]}",
    "os": platform.platform(),
    "gcc": command_version("gcc", "--version"),
    "cmake": command_version("cmake", "--version"),
    "nvcc": command_version("nvcc", "--version"),
    "cuda_version": nvcc_cuda_version(),
    "cann_version": os.environ.get("CANN_VERSION", ""),
    "ascend_home": os.environ.get("ASCEND_HOME_PATH")
    or os.environ.get("ASCEND_TOOLKIT_HOME", ""),
    "soc_version": os.environ.get("SOC_VERSION", ""),
    "torch_version": package_version("torch"),
    "torch_npu_version": package_version("torch_npu"),
    "vllm_version": package_version("vllm"),
    "wheel": os.path.basename(wheel),
    "wheel_sha256": digest,
    "built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
}
path = os.path.join(out_dir, "build-info.json")
with open(path, "w", encoding="utf-8") as handle:
    json.dump(info, handle, indent=2, sort_keys=True)
    handle.write("\n")
print(json.dumps(info, indent=2, sort_keys=True))
PY

chmod -R a+rX "${OUT_DIR}"
log "Build completed: $(basename "${WHEEL}")"
