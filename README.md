# UCM Wheel Builder

[![Build UCM Wheels](https://github.com/ucm-system/build_ucm/actions/workflows/build_ucm_wheels.yml/badge.svg)](https://github.com/ucm-system/build_ucm/actions/workflows/build_ucm_wheels.yml)
[![UCM](https://img.shields.io/badge/UCM-unified--cache--management-blue)](https://github.com/ModelEngine-Group/unified-cache-management)

在**目标运行时镜像**里构建 [unified-cache-management](https://github.com/ModelEngine-Group/unified-cache-management) 的 Python wheel，并在同一个镜像的全新容器里安装验证。

> 设计来源：UCM 官方流水线用 `Dockerfile.builder-mirror`（`FROM ${BASE_IMAGE}`）把 CANN/CUDA builder 镜像固定下来，再在 `Dockerfile.wheel` 里编译。本工作流沿用同一模式，默认允许直接使用**目标运行时镜像**（如 vllm-ascend）作为 builder；它同时包含 CANN、Python 和编译工具。若运行时镜像缺少工具链，也可以换成官方 manylinux builder 镜像。

## 界面预览

### Issue 表单提交 → 自动构建、验证、评论并关闭

![Issue form result](docs/images/issue-form.png)

### Actions 运行概览（Issue 触发 / simu）

![Workflow run](docs/images/workflow-run.png)

### Ascend：直接在 vllm-ascend 运行时镜像内编译

![Ascend run](docs/images/ascend-run.png)

### Dev Release（预发布）

![Dev release](docs/images/dev-release.png)

## 已验证与 Dev 下载

以下为 2026-12-11 的实际运行记录。Release tag 格式为 `dev-<镜像简写>-<分支简写>`；这些是**预发布（pre-release）**，不是正式版。

| 目标 | 运行时 / Python | 结果 | Dev 下载 |
|------|----------------|------|----------|
| [ascend / arm64](https://github.com/ucm-system/build_ucm/actions/runs/48702260147) | vllm-ascend `v0.34.0rc1`，CANN 9.3.0，Python 3.12.13 | ✅ 12 个 native `.so`，verify import 通过 | [![wheel-NPU-aarch64](https://img.shields.io/badge/wheel-NPU-aarch64-2ea44f?logo=python&logoColor=white)](https://github.com/ucm-system/build_ucm/releases/download/dev-vllm-ascend-v0.34.0rc1-develop/uc_manager-0.11.0-cp312-cp312-linux_aarch64.whl) |
| [simu / amd64](https://github.com/ucm-system/build_ucm/actions/runs/48702183691) | GitHub Runner，Python 3.12.16 | ✅ verify import 通过 | [![wheel-x86_64](https://img.shields.io/badge/wheel-x86__64-0969da?logo=python&logoColor=white)](https://github.com/ucm-system/build_ucm/releases/download/dev-simu-develop/uc_manager-0.11.0-cp312-cp312-linux_x86_64.whl) |
| [simu / arm64](https://github.com/ucm-system/build_ucm/actions/runs/48702183691) | GitHub ARM Runner，Python 3.12.16 | ✅ verify import 通过 | [![wheel-aarch64](https://img.shields.io/badge/wheel-aarch64-0969da?logo=python&logoColor=white)](https://github.com/ucm-system/build_ucm/releases/download/dev-simu-develop/uc_manager-0.11.0-cp312-cp312-linux_aarch64.whl) |
| [Issue 表单触发 / simu](https://github.com/ucm-system/build_ucm/actions/runs/48708079773) | 表单字段 + 自动评论/关闭 | ✅ 端到端流程 | [Issue #11](https://github.com/ucm-system/build_ucm/issues/11) |

**Dev Releases**

- [dev-vllm-ascend-v0.34.0rc1-develop](https://github.com/ucm-system/build_ucm/releases/tag/dev-vllm-ascend-v0.34.0rc1-develop)
- [dev-simu-develop](https://github.com/ucm-system/build_ucm/releases/tag/dev-simu-develop)

安装示例：

```bash
pip install https://github.com/ucm-system/build_ucm/releases/download/dev-vllm-ascend-v0.34.0rc1-develop/uc_manager-0.11.0-cp312-cp312-linux_aarch64.whl
pip install https://github.com/ucm-system/build_ucm/releases/download/dev-simu-develop/uc_manager-0.11.0-cp312-cp312-linux_x86_64.whl
```

## 版本与 Tag

- 开发构建 Release tag：`dev-<镜像简写>-<分支简写>`
  - 例：`dev-vllm-ascend-v0.34.0rc1-develop`
  - 例：`dev-simu-develop`（host simu 的镜像简写为 `simu`）
- 所有 dev Release 都标记为 **pre-release**，不会占用 `latest`。
- wheel 内部版本仍来自 UCM `version.ini`（当前 `0.11.0`），避免影响 UCM 运行时兼容性；用 Release tag / image digest 区分不同开发构建。

## 核心行为

- ✅ **用 `base_image` 编译**：ascend/cuda 直接使用目标运行时镜像（如 `quay.io/ascend/vllm-ascend:v0.34.0rc1`），不再寻找单独的 CANN 镜像。
- ✅ **禁止静默降级**：镜像缺少 CANN（`acl/acl.h`）或 CUDA（`nvcc`）时直接失败，不会把 simu wheel 冒充成 ascend/cuda wheel。
- ✅ **Python 由镜像决定**：自动探测镜像解释器；`python_version` 只做校验，wheel 的 `cpXX` 与镜像一致。
- ✅ **原生 `.so` 检查**：非 simu 产物必须包含 native 扩展，否则拒绝发布。
- ✅ **私有仓库/分支**：`ucm_repo` + `UCM_REPO_TOKEN`，支持 branch/tag/commit SHA。
- ✅ **Issue 触发**：任何人都可以创建/编辑 Issue 触发构建（非默认 `ucm_repo` 仅限维护者）；失败也会评论并保留日志。
- ✅ **Dev Release 归档**：可选创建 pre-release Release，记录镜像 digest、UCM commit、CANN/Python/SoC，并提供 wheel 直接下载链接。

## 触发方式

### Issue 触发（推荐）

创建 Issue 时选择 **UCM Wheel Build Request** 表单，按字段填写即可，不需要手写 YAML。**任何人都可以提交**；只有指定非默认 `ucm_repo`（尤其是私有仓库）仍限维护者，以保护 `UCM_REPO_TOKEN`。

| 表单字段 | 说明 | 默认 |
|----------|------|------|
| Base image | 目标运行时镜像；`ascend` / `cuda` 必填，`simu` 可留空 | 空 |
| Platform | `simu` / `cuda` / `ascend` / `ascend-a3` / `ascend-a5` | `simu` |
| Architecture | `auto` / `amd64` / `arm64` | `auto` |
| UCM repository | `owner/name`；非默认仓库仅维护者 | 官方仓库 |
| UCM ref | branch / tag / commit SHA | `develop` |
| Python version | `auto` 或必须与镜像一致的 `X.Y` | `auto` |
| Upload to Release | `true` 创建 dev pre-release | `false` |
| Distribution name | wheel 分发包名 | `uc-manager` |
| Notes | 可选说明 | 空 |

> ⚠️ 公开构建会消耗 CI 资源；`base_image` 和源码由提交者指定。如需收紧，可恢复 `author_association` 限制或加 label 审批。

表单定义见 [build_request.yml](https://github.com/ucm-system/build_ucm/blob/main/.github/ISSUE_TEMPLATE/build_request.yml)。

### 手动触发

Actions → **Build UCM Wheels** → **Run workflow**，参数与 `build_config` 字段相同。

## 配置格式

```yaml
build_config:
  base_image: quay.io/ascend/vllm-ascend:v0.34.0rc1  # ascend/cuda 必填; simu 可留空
  platform: ascend          # simu | cuda | ascend | ascend-a3 | ascend-a5
  arch: arm64               # auto | amd64 | arm64
  ucm_repo: ModelEngine-Group/unified-cache-management
  ucm_ref: develop          # branch / tag / commit SHA
  python_version: auto      # auto, 或必须与镜像一致的 X.Y
  upload_to_release: false  # true = 创建 Release
  sparse: false             # 仅支持 false；true 会明确报错
  dist_name: uc-manager     # wheel 分发包名
```

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `base_image` | 目标运行时镜像；wheel 在此镜像内编译和验证 | 无（ascend/cuda 必填） |
| `platform` | `simu` / `cuda` / `ascend` / `ascend-a3` / `ascend-a5` | 必填 |
| `arch` | 目标架构；`auto` 时 ascend→arm64、cuda→amd64 | `auto` |
| `ucm_repo` | UCM 仓库 `owner/name` | 官方仓库 |
| `ucm_ref` | 分支、tag 或 commit SHA | `develop` |
| `python_version` | `auto` 或 `X.Y`；与镜像解释器不一致会失败 | `auto` |
| `upload_to_release` | 是否创建 GitHub Release | `true`（Issue 模板默认 `false`） |
| `sparse` | 仅支持 `false`；`true`（自定义算子）暂未纳入本 workflow，请用上游 `build_ascend.sh` | `false` |
| `dist_name` | wheel 分发包名 | `uc-manager` |

## 示例

### Ascend：直接用 vllm-ascend 源镜像

```yaml
build_config:
  base_image: quay.io/ascend/vllm-ascend:v0.34.0rc1
  platform: ascend
  arch: arm64
  ucm_ref: develop
  python_version: auto
  upload_to_release: true
```

已验证该镜像（`v0.34.0rc1`）：

| 属性 | 值 |
|------|-----|
| 架构 | linux/amd64 + linux/arm64 |
| Python | 3.12.13 |
| CANN | 9.3.0 |
| SoC | ascend910b1 |
| 镜像内工具链 | gcc / g++ / make / cmake / git / clang-15 |
| 压缩大小 | 约 8.4 GB（arm64） |

### CUDA：镜像必须同时包含 `python3` 和 `nvcc`

```yaml
build_config:
  base_image: pytorch/pytorch:2.5.1-cuda12.4-cudnn9-devel
  platform: cuda
  arch: amd64
  ucm_ref: develop
  upload_to_release: false
```

> `nvidia/cuda:*-devel` 只有 CUDA toolkit，没有 Python；请使用目标 PyTorch/vLLM 运行时镜像，或自行准备同时含 Python + nvcc 的镜像。

### 备用：UCM 官方 manylinux builder

ascend 也可以用 UCM CI 使用的 builder 镜像（体积更小、工具链更新）：

```yaml
build_config:
  base_image: quay.io/ascend/manylinux:9.3.0-beta.2-910b-manylinux_2_34-py3.12
  platform: ascend
  arch: arm64
  python_version: "3.12"   # manylinux 镜像里有多个 /opt/python，建议明确指定
  ucm_ref: develop
```

> 脚本会自动识别 `/opt/python/cpXX-cpXX/bin/python`；`python_version: auto` 时会选其中最高的版本并打印提示。

### simu：不填 `base_image`，宿主机构建双架构

```yaml
build_config:
  platform: simu
  arch: auto
  ucm_ref: develop
  python_version: "3.12"
  upload_to_release: false
```

## 私有仓库 / 私有分支

1. `ucm_repo` 填 `owner/name`（不要填 URL）。
2. 仓库 **Settings → Secrets and variables → Actions** 添加 `UCM_REPO_TOKEN`：
   - fine-grained PAT，只授权目标私有仓库；
   - 权限：`Contents: Read`。
3. `ucm_ref` 可以填分支（含 `feature/xxx`）、tag 或 commit SHA。
4. Token 只用于 host 上的 `actions/checkout`，**不会**传入构建容器；容器只挂载源码目录。
5. 私有仓库构建只允许维护者触发（`workflow_dispatch` 本身要求写权限）。

## 工作流程

```
Issue / workflow_dispatch
  → parse-config     安全解析 YAML + 校验 + 生成矩阵
  → build            在 base_image 内编译；simu 无镜像时走 host
                     （并行：simu 为 x86_64 + aarch64）
  → verify           同一镜像的新容器里安装 + import + .so 检查
  → release          upload_to_release=true 时创建 Release
  → report           always；评论 Issue，成功才关闭
```

构建/验证都在 `docker run --rm` 的一次性容器里完成，不污染 Runner；构建源码会先复制到容器内 `/tmp`，宿主 checkout 保持干净。

## 产物

### Release（`upload_to_release: true`）

- tag：`ucm-{ref}-{platform}-{arch}-py{312}-{timestamp}`（例如 `ucm-develop-ascend-arm64-py312-20261211-023908`）
- wheel：`uc_manager-*.whl`
- 元数据：`{platform}-{arch}.json`（包含 base_image digest、UCM commit、CANN/SOC/Python、wheel SHA256）

### Artifacts（30 天）

- `wheel-{platform}-{arch}`：wheel
- `meta-{platform}-{arch}`：`build-info.json`、`build.log`、`verify.log`、`native-libs.txt`、`wheel-contents.txt`

## 常见问题

### 为什么不直接用 `nvidia/cuda` / 通用镜像？

wheel 里的 native 扩展链接到镜像内的 CUDA/CANN 运行时。用不含对应 toolkit 的通用镜像编译，要么失败，要么产出 ABI 不匹配的 wheel。UCM 官方也是用目标运行时镜像作为 builder。

### 为什么 `python_version` 必须和镜像一致？

wheel 文件名里的 `cp312` 由执行构建的解释器决定。镜像里是 Python 3.12，就不可能产出可用的 3.11 wheel；指定不一致会直接报错，避免下游 `pip install` 时才发现。

### 为什么 Ascend 构建默认 arm64？

`platform: ascend` 的默认架构是 arm64（昇腾服务器常见形态）。如果使用 x86 昇腾服务器，把 `arch` 改成 `amd64`。

### 镜像拉取很慢 / 被限流

vllm-ascend 镜像约 8.4 GB。workflow 会先清理 Runner 磁盘，只拉取目标架构。若 Quay 限流，可在仓库 Secrets 配置 `QUAY_USERNAME` / `QUAY_TOKEN`；也可以把 `base_image` 换成 GHCR 上的镜像副本。

### wheel 的 `linux_aarch64` / `linux_x86_64` 标签

当前默认不执行 auditwheel，产物适用于同一 `base_image` 或 glibc 不旧于构建镜像的环境。如果需要跨镜像分发，可以后续增加 `auditwheel repair` 选项。

### `sparse: true` 会失败

本 workflow 只构建标准 `uc-manager` wheel（`ENABLE_SPARSE=false`），与 UCM 官方 release wheel 一致。Ascend 自定义算子/`ucm_custom_ops` 需要上游 `scripts/build_ascend.sh` 的额外产物收集逻辑，暂未纳入；设置 `sparse: true` 会在解析阶段直接报错。

## 相关链接

- [UCM 仓库](https://github.com/ModelEngine-Group/unified-cache-management)
- [构建历史](https://github.com/ucm-system/build_ucm/actions)
- [Releases](https://github.com/ucm-system/build_ucm/releases)
- [Issue 表单](https://github.com/ucm-system/build_ucm/issues/new?template=build_request.yml)
