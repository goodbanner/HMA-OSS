# 2026-12-13：同步上游 future 并保留 UID 权限定制

## 提交归属与同步基线

- fork：`goodbanner/HMA-OSS`，目标分支 `future`。
- 上游：`frknkrc44/HMA-OSS`，来源分支 `future`。
- 同步前 fork：`d0d59f34fb6cdc97c59f69dcf95560c6898e842f`。
- 原始共同基线：`16548b68061f33f766e60ff0db58ef2e889362d8`。
- 本次上游基线：`5ccb9a7d72e8c9b92eab2fdb107d9b5ef4b1d736`。
- 原始定制实现：`9e6c3f2f`，原始定制说明：`d0d59f34`。
- 本次合入 24 个上游提交，保留 2 个 fork 独有提交；使用合并保留双方历史，没有重写远端提交。
- 用户已审查同步结果，并明确确认提交、推送和构建 release 新包。

## 定制覆盖检查

| 定制 | 上游本轮覆盖情况 | 处理 |
|---|---|---|
| 可选加载 `local.properties` | 尚未实现 | 保留 `isFile` 检查、关闭流和默认配置 |
| `IPackageManagerBase` 常量与多候选 UID 权限 Hook | 尚未实现，上游仍单类查找 | 保留 `IPackageManagerBase → ComputerEngine → PermissionManagerService` 顺序和 API 33 分支 |
| 旧禁用配置兼容 | 尚未实现 | 保留候选类与方法名匹配以及数组 Hook 的 `isDisabled` 谓词 |

上游将包名查询从 `ServiceUtils.getPackagesForUidLocal(pms, uid)` 迁为 `IFrameworkHook.getPackagesForUidLocal(uid)` 并新增缓存；本轮权限 Hook 已使用新单参数接口。AMS 权限回调、UID 权限回调、Android Q 特例、`DENIED` 早退与系统权限映射保留上游新实现。`HMAService` 的 Android 版本门未改变。

代码定制仍限于根构建脚本、`ZygoteConstants.kt`、`PermissionManagerHook.kt`、`BulkHooker.kt` 四个文件。详细移植步骤见 [定制迁移指南](../UPSTREAM_REBASE_GUIDE.md)。

## 上游变化

- ContentProvider 设置查询与调用逻辑调整及性能优化。
- UID 包名 IPC 查询缓存和管理器签名校验行为调整。
- 分离 Android 17 QPR3 / Android 18 的进程参数包装实现。
- UsageStats 增加 taskRootPackage 检查，并保留仍使用的字符串池项目。
- 翻译和依赖更新，包括 AGP 9.5.3、Kotlin 2.5.0、Coil 3.7.0。
- 上游 `127eb66c` 删除 USB 广播 ADB 字段改写，按上游行为同步；该项不是 fork 独有定制。

## 同步验证

- 三方合并无文本冲突，`git diff --check` 和暂存区检查通过。
- 最终运行代码相对新上游只保留四个原定制文件的差异。
- 原定制补丁逆向校验通过。
- 解析 25 个变更 XML 资源和依赖 TOML 通过。
- 独立复核确认权限回调与上游一致，Hook 执行器仅叠加原禁用扩展；服务文件完整保留上游实现。
- AndroidVMTools 保持固定提交 `3699476ebb65b0c7473fd3b8973ebb8242ed4e81`。

## Release 构建与产物

本地为 aarch64 宿主，历史 Android 工具链不在本次工作区，使用 GitHub Actions 的 Ubuntu / JDK 21 环境构建。release 变体保持上游 R8 与资源压缩设置。

新增独立的 [Future release 工作流](../../.github/workflows/future-release.yml)，对 `future` 的代码推送自动构建，也支持手动运行。只执行 `:app:assembleRelease :zygote:assembleRelease`，不复用上游 Main 的混合变体发布步骤，不创建或移动发布标签。仅 Markdown 的记录提交不重新编译。

工作流优先使用仓库已有 `KEY_STORE` / `KEY_STORE_PASSWORD` / `ALIAS` / `ALIAS_KEY_PASSWORD` 签名配置；没有配置时沿用上游默认的 debug-key fallback，并缓存该密钥。即使输出为 release 变体，也必须在结果中标明实际签名方式。缓存被清理后 fallback 证书可能改变，不能承诺旧安装包可直接覆盖升级。

[发行核验脚本](../../scripts/verify_release.py) 自动检查 APK v2 及以上签名、实际证书与 Magic 字节、ZIP 内 manager APK 与独立 APK、管理器和模块版本及 SHA-256。工作流上传独立 APK、模块 ZIP 和自包含验证材料，材料只含公开证书、摘要、元数据及映射，不含私钥。

构建任务、确切提交、产物 SHA-256、实际签名证书和 Magic 一致性将在构建完成后追加到本节。构建成功不代表已完成真机安装验证。

### 构建环境修正

- 首次任务 [49049406489](https://github.com/goodbanner/HMA-OSS/actions/runs/49049406489) 对应 `94d8eef0`，在 Android SDK 初始化失败，未进入 Gradle 编译。`setup-android@v3` 的默认安装列表包含仓库已下架的 `tools`，日志为 `Failed to find package 'tools'`。
- 已显式设置安装 `platform-tools`；其余项目 SDK 由 Gradle 按构建配置安装，并关闭无关许可证正文输出。

## 下次同步时的注意点

1. 以本次上游基线 `5ccb9a7d` 比较后续上游，逐项检查四个定制文件，不要因为能自动合并就省略语义复核。
2. 若上游实现同等候选类或禁用兼容，应评估去重；保留独立 AMS Hook、原权限回调和 Android 版本门。
3. 沿用上游的新 UID 查询缓存接口，不要恢复旧双参数函数。
4. 上游新缓存对共享 UID 新成员或分用户卸载可能存在失效缺口，尚未做真机因果验证；本轮未扩改上游行为。后续设备测试应覆盖这两种包事件和旧 PMS / `argumentCount=-1` 禁用配置。
5. 确认实际证书，保证 manager APK、模块内 manager APK 和生成的 Magic 逐字节一致。release 构建类型不等同于上游官方签名。
6. 维护本轮新增的专用 workflow、核验脚本及更新记录；这些是 fork 构建辅助内容，后续合并上游时也需要检查。验证材料中的 `SHA256SUMS` 可在同目录执行 `sha256sum -c SHA256SUMS` 复核。
