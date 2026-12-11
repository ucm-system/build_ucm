---
name: UCM Wheel Build Request
about: Request a wheel build for unified-cache-management
title: '[Build] UCM wheels for '
labels: build
assignees: ''
---

## Build Configuration

<!--
只解析下面第一个 build_config 代码块（示例仅供参考，不会被执行）。
只有仓库维护者（OWNER/MEMBER/COLLABORATOR）的 Issue 才会触发构建。
-->

```yaml
build_config:
  # 目标运行时镜像，wheel 会在这个镜像里编译并验证。
  # ascend / cuda 必填；simu 留空时在 GitHub Runner 上构建 x86_64 + aarch64。
  base_image: "quay.io/ascend/vllm-ascend:v0.34.0rc1"

  # simu | cuda | ascend | ascend-a3 | ascend-a5
  platform: ascend

  # auto | amd64 | arm64；ascend 默认 arm64，cuda 默认 amd64
  arch: arm64

  # UCM 仓库（owner/name）。私有仓库请填写，并配置 UCM_REPO_TOKEN。
  ucm_repo: ModelEngine-Group/unified-cache-management

  # 分支、tag 或 commit SHA，例如 develop / v0.5.0 / 0123abcd...
  ucm_ref: develop

  # auto（推荐，探测镜像里的 Python）或 X.Y（必须与镜像一致）
  python_version: auto

  # true 才会创建 GitHub Release；false 只保留 30 天 artifact
  upload_to_release: false

  # 仅支持 false；true（自定义算子）暂未纳入本 workflow
  sparse: false

  # wheel 分发包名，默认 uc-manager
  dist_name: uc-manager
```

## Notes

<!-- 特殊需求写在这里，例如要验证的 NPU 型号、安装方式等 -->

---

## 参数说明

| 参数 | 必填 | 说明 |
|------|------|------|
| `base_image` | ascend/cuda 必填 | 目标运行时镜像。wheel 在该镜像内编译，并在同一镜像的新容器里安装验证。 |
| `platform` | 是 | `simu`、`cuda`、`ascend`、`ascend-a3`、`ascend-a5`。不再有“缺少 CANN 就降级 simu”的行为。 |
| `arch` | 否 | `auto`（默认）、`amd64`、`arm64`。同一个 multi-arch 镜像用该字段选择架构。 |
| `ucm_repo` | 否 | `owner/name`，默认官方仓库。私有 fork 填写后需配置 `UCM_REPO_TOKEN`。 |
| `ucm_ref` | 否 | 分支、tag 或 commit SHA，默认 `develop`。支持 `feature/xxx`。 |
| `python_version` | 否 | `auto` 或 `X.Y`。wheel 的 `cpXX` 由镜像解释器决定；指定值不一致会直接失败。 |
| `upload_to_release` | 否 | 默认 `false`（artifact 保留 30 天）；`true` 创建 Release。 |
| `sparse` | 否 | 仅支持 `false`；`true`（Ascend 自定义算子）暂未纳入，请用上游 `build_ascend.sh`。 |
| `dist_name` | 否 | 默认 `uc-manager`；需要平台特定包名时可改，如 `uc-manager-cann-a2`。 |

## 平台与镜像要求

| platform | 镜像要求 | 默认架构 |
|----------|----------|----------|
| `simu` | 无；`base_image` 留空时用 Runner 原生构建双架构 | x86_64 + aarch64 |
| `cuda` | 镜像内必须有 `nvcc` 和 `python3`（devel toolkit）；建议直接用目标 CUDA/PyTorch 运行时镜像 | amd64 |
| `ascend` / `ascend-a3` / `ascend-a5` | 镜像内必须有 CANN（`acl/acl.h`），建议直接用 `quay.io/ascend/vllm-ascend:<tag>` | arm64 |

**注意**：镜像通常有 8 GB 以上（vllm-ascend 约 8.4 GB 压缩），首次拉取和 C++ 构建可能需要 30–60 分钟。Runner 会先清理磁盘再拉取。

## 私有仓库 / 私有分支

1. `ucm_repo` 填 `你的组织/你的仓库`，不要填 URL。
2. 在本仓库 **Settings → Secrets and variables → Actions** 添加 `UCM_REPO_TOKEN`：
   - fine-grained PAT，只授权目标仓库；
   - 权限：`Contents: Read`。
3. `ucm_ref` 填私有分支名（支持 `feature/xxx`）、tag 或 commit SHA。
4. Token 只用于 checkout，不会传入构建容器；构建容器只挂载源码目录。
5. 私有仓库构建同样只允许维护者触发。

## 示例

### A. Ascend（直接用 vllm-ascend 源镜像）

```yaml
build_config:
  base_image: quay.io/ascend/vllm-ascend:v0.34.0rc1
  platform: ascend
  arch: arm64
  ucm_ref: develop
  python_version: auto
  upload_to_release: true
```

### B. CUDA（镜像必须同时包含 python3 和 nvcc）

```yaml
build_config:
  base_image: pytorch/pytorch:2.5.1-cuda12.4-cudnn9-devel
  platform: cuda
  arch: amd64
  ucm_ref: develop
  upload_to_release: false
```

> `nvidia/cuda:*-devel` 只有 CUDA toolkit，没有 Python；请使用目标 PyTorch/vLLM 运行时镜像。

### C. simu（不填 base_image，双架构宿主机构建）

```yaml
build_config:
  platform: simu
  arch: auto
  ucm_ref: develop
  python_version: "3.12"
  upload_to_release: false
```

### D. 私有仓库分支

```yaml
build_config:
  base_image: quay.io/ascend/vllm-ascend:v0.34.0rc1
  platform: ascend
  arch: arm64
  ucm_repo: my-org/unified-cache-management-private
  ucm_ref: feature/kv-cache-fix
  upload_to_release: false
```

---

**提交后会发生什么：**

1. 解析并校验 `build_config`（不合法会直接评论错误，不启动构建）；
2. 在 `base_image` 内拉源码、编译 wheel，并在同一镜像的新容器里安装验证；
3. 非 `simu` 平台会检查 wheel 是否真的包含 native `.so`，没有则失败；
4. `upload_to_release: true` 时创建 Release，否则保留 artifact；
5. 成功评论并关闭 Issue；失败保留 Issue 并附构建日志末尾，修正后可编辑重试。
