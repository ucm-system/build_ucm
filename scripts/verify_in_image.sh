#!/usr/bin/env bash
# Install the freshly built wheel in a clean target-runtime container and
# verify that the Python package and its native extensions are present.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=container_common.sh
source "${SCRIPT_DIR}/container_common.sh"

WHEEL_DIR="${WHEEL_DIR:-/wheels}"
PLATFORM="${PLATFORM:?PLATFORM is required}"
ARCH="$(normalize_arch "${ARCH:-$(uname -m)}")" || fail "不支持的架构"
DIST_NAME="${DIST_NAME:-uc-manager}"
PYTHON_VERSION="${PYTHON_VERSION:-auto}"

log() {
  printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

log "Verifying wheel for platform=${PLATFORM} arch=${ARCH}"
source_accelerator_env "${PLATFORM}"
assert_platform_toolchain "${PLATFORM}" "${ARCH}"

PY="$(python_bin)"
log "python: ${PY} ($(detect_python_version "${PY}"))"
ensure_pip "${PY}"

mapfile -t wheels < <(find "${WHEEL_DIR}" -maxdepth 1 -type f -name '*.whl' | sort)
if [[ ${#wheels[@]} -ne 1 ]]; then
  fail "验证目录里应恰好有 1 个 wheel，实际 ${#wheels[@]} 个: ${wheels[*]:-<none>}"
fi
WHEEL="${wheels[0]}"
log "installing ${WHEEL}"

export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_NO_CACHE_DIR=1
if ! "${PY}" -m pip install --quiet --force-reinstall "${WHEEL}"; then
  log "pip install failed; retrying with --break-system-packages"
  "${PY}" -m pip install --quiet --force-reinstall --break-system-packages "${WHEEL}"
fi

"${PY}" - "${PLATFORM}" "${DIST_NAME}" <<'PY'
import importlib
import pathlib
import sys
from importlib import metadata

platform = sys.argv[1]
dist_name = sys.argv[2]

module = importlib.import_module("ucm")
package_dir = pathlib.Path(module.__file__).resolve().parent
native = sorted(package_dir.rglob("*.so"))
print(f"ucm module: {module.__file__}")
print(f"ucm package: {package_dir}")
print(f"native extensions: {len(native)}")
for path in native:
    print(f"  {path.relative_to(package_dir)}")

try:
    print(f"distribution {dist_name}: {metadata.version(dist_name)}")
except metadata.PackageNotFoundError:
    raise SystemExit(f"distribution {dist_name} 未安装，wheel 元数据不匹配")

if platform != "simu" and not native:
    raise SystemExit(
        f"platform={platform} 的 wheel 没有任何 native .so；拒绝发布"
    )
PY

log "Verification passed"
