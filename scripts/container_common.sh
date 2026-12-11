#!/usr/bin/env bash
# Shared helpers for build_in_image.sh and verify_in_image.sh.
# This file is sourced, not executed.

fail() {
  local message="$*"
  echo "ERROR: ${message}" >&2
  if [[ -n "${GITHUB_ACTIONS:-}" ]]; then
    echo "::error::${message}"
  fi
  exit 1
}

normalize_arch() {
  case "${1:-$(uname -m)}" in
    amd64 | x86_64) echo "amd64" ;;
    arm64 | aarch64) echo "arm64" ;;
    *) return 1 ;;
  esac
}

source_if_exists() {
  local file="$1"
  shift || true
  if [[ -f "${file}" ]]; then
    echo "source ${file}${*:+ $*}"
    # CANN set_env.sh scripts are not `set -u` safe.
    set +u
    # shellcheck disable=SC1090
    source "${file}" "$@" || true
    set -u
  fi
}

source_accelerator_env() {
  local platform="$1"
  if [[ "${platform}" == ascend* ]]; then
    source_if_exists /usr/local/Ascend/ascend-toolkit/set_env.sh
    local ir_env
    for ir_env in /usr/local/Ascend/cann-*/share/info/ascendnpu-ir/bin/set_env.sh; do
      if [[ -f "${ir_env}" ]]; then
        source_if_exists "${ir_env}"
      fi
    done
    source_if_exists /usr/local/Ascend/nnal/atb/set_env.sh \
      "--cxx_abi=${ATB_CXX_ABI:-1}"
  fi
}

assert_platform_toolchain() {
  local platform="$1"
  local arch="$2"

  case "${platform}" in
    ascend | ascend-a3 | ascend-a5)
      local ascend_home="${ASCEND_HOME_PATH:-${ASCEND_TOOLKIT_HOME:-/usr/local/Ascend/ascend-toolkit/latest}}"
      [[ -d "${ascend_home}" ]] || fail \
        "platform=${platform} 需要 CANN，但 base_image 里没有 ${ascend_home}。" \
        "请使用目标运行时镜像（例如 quay.io/ascend/vllm-ascend:<tag>）。"
      if [[ -z "$(find "${ascend_home}" /usr/local/Ascend -maxdepth 6 \
          -type f -name acl.h -print -quit 2>/dev/null)" ]]; then
        fail "base_image 找不到 acl/acl.h，说明镜像没有安装 CANN 开发头文件；" \
          "不能在这个镜像里构建 ${platform} wheel。"
      fi
      export ASCEND_ROOT="${ASCEND_ROOT:-${ascend_home}}"
      echo "ASCEND_ROOT=${ASCEND_ROOT}"
      if [[ "${platform}" == "ascend-a3" || "${platform}" == "ascend-a5" ]]; then
        if [[ -z "$(find /usr/local/Ascend -type f -name libruntime.so \
            -print -quit 2>/dev/null)" ]]; then
          fail "platform=${platform} 需要 ${platform} 版本的 CANN（找不到 libruntime.so）。" \
            "请使用对应的 -a3/-a5 运行时镜像。"
        fi
      fi
      ;;
    cuda)
      command -v nvcc >/dev/null 2>&1 || fail \
        "platform=cuda 需要 nvcc，但 base_image 里没有。" \
        "请使用同时包含 python3 和 nvcc 的 devel 运行时镜像（例如 pytorch/pytorch:*-devel）。"
      nvcc --version | tail -n 2 || true
      ;;
    simu)
      ;;
    *)
      fail "不支持的 platform: ${platform}"
      ;;
  esac

  echo "arch=${arch} os=$(uname -srm)"
}

python_bin() {
  if [[ -n "${PYTHON_BIN:-}" ]]; then
    command -v "${PYTHON_BIN}" >/dev/null 2>&1 &&
      "${PYTHON_BIN}" -c 'import sys' >/dev/null 2>&1 ||
      fail "PYTHON_BIN=${PYTHON_BIN} 不可用"
    command -v "${PYTHON_BIN}"
    return 0
  fi

  local version="${PYTHON_VERSION:-auto}"
  local candidate

  # manylinux builder images keep interpreters under /opt/python.
  if [[ "${version}" != "auto" ]]; then
    local abi="cp${version//./}"
    candidate="/opt/python/${abi}-${abi}/bin/python"
    if [[ -x "${candidate}" ]]; then
      echo "${candidate}"
      return 0
    fi
    candidate="python${version}"
    if command -v "${candidate}" >/dev/null 2>&1 &&
      "${candidate}" -c 'import sys' >/dev/null 2>&1; then
      command -v "${candidate}"
      return 0
    fi
  else
    local candidates=()
    for candidate in /opt/python/cp*-cp*/bin/python; do
      if [[ -x "${candidate}" ]]; then
        candidates+=("${candidate}")
      fi
    done
    if [[ ${#candidates[@]} -gt 0 ]]; then
      local best
      best="$(printf '%s\n' "${candidates[@]}" | sort -V | tail -n 1)"
      echo "warning: using ${best} from /opt/python; set python_version to pin it" >&2
      echo "${best}"
      return 0
    fi
  fi

  for candidate in python3 python; do
    if command -v "${candidate}" >/dev/null 2>&1 &&
      "${candidate}" -c 'import sys' >/dev/null 2>&1; then
      command -v "${candidate}"
      return 0
    fi
  done
  fail "base_image 里没有可用的 Python（python3/python 或 /opt/python/cp*-cp*）"
}

detect_python_version() {
  "$1" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")'
}

ensure_pip() {
  local python="$1"
  if "${python}" -m pip --version >/dev/null 2>&1; then
    return 0
  fi
  "${python}" -m ensurepip --upgrade >/dev/null 2>&1 ||
    fail "Python 没有 pip，且 ensurepip 失败: ${python}"
}
