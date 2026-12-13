# 2026-12-13：同步上游 future 并保留 UID 权限定制

## 提交归属与同步基线

- fork：`goodbanner/HMA-OSS`，目标分支 `future`。
- 上游：`frknkrc44/HMA-OSS`，来源分支 `future`。
- 同步前 fork：`d0d59f34fb6cdc97c59f69dcf95560c6898e842f`。
- 原始共同基线：`16548b68061f33f766e60ff0db58ef2e889362d8`。
- 本次上游基线：`5ccb9a7d72e8c9b92eab2fdb107d9b5ef4b1d736`。
- 原始定制实现：`9e6c3f2f`，原始定制说明：`d0d59f34`。
- 本次同步合并提交：[d63ab81b](https://github.com/goodbanner/HMA-OSS/commit/d63ab81b6c92cc84aa718634e87f6a31650b1d18)，父提交分别为同步前 fork 和本次上游基线。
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

工作流优先使用仓库已有 `KEY_STORE` / `KEY_STORE_PASSWORD` / `ALIAS` / `ALIAS_KEY_PASSWORD` 签名配置；没有配置时沿用上游默认的 debug-key fallback，整体任务成功后缓存该密钥。本次实际为 `debug-key-fallback`，成功任务已保存缓存 `hma-future-signing-v1-Linux`。即使输出为 release 变体，也必须在结果中标明实际签名方式。缓存被清理后 fallback 证书可能改变，不能承诺旧安装包可直接覆盖升级。

[发行核验脚本](../../scripts/verify_release.py) 自动检查 APK v2 及以上签名、实际证书与 Magic 字节、ZIP 内 manager APK 与独立 APK、管理器和模块版本及 SHA-256。工作流上传独立 APK、模块 ZIP 和自包含验证材料，材料只含公开证书、摘要、元数据及映射，不含私钥。

注意上游版本码算法仍以 `origin/master` 的提交数量为基数。本次 fork 的该引用为 `9094d7db1682b680947e468c72d760e3334304ce`，计数为 609；工作流将引用和计数写入构建信息，便于重现。`future` 的提交推进本身不会增加该版本码，版本名包含本次构建提交。

最终构建任务 [49051912834](https://github.com/goodbanner/HMA-OSS/actions/runs/49051912834) 已成功，构建提交为 `85a00defef0646a853550968c6b318cb5491efbb`。两个 release 目标编译耗时 3 分 13 秒，39 项 Python 回归、签名一致性核验及三份产物上传全部通过。

版本名为 `-85a00def`，版本码为 `7304660`，应用 ID 为 `org.frknkrc44.hma_oss`，AGP 输出元数据确认变体为 `release`。文件名中的双连字符来自该实际版本名，交付时保留原名。

| 产物 | 字节数 | SHA-256 |
|---|---:|---|
| `HMA-OSS--85a00def-release.apk` | 3,458,645 | `3f765eb19f562b19569bd6034906210452941d8dd180229f5d7ef27a9d3a7299` |
| `HMA-OSS-ZYGISK--85a00def-release.zip` | 2,632,013 | `ce5e5558e007be1f4d1f8069c781569e7a7c135420a7d8b851a33bed399c135d` |

实际签名证书 SHA-256：`c0f88879c7ed25bb8778623d54985a46b2797ff66aef3dc4ea18c1cb4113b54a`，DN 为 `CN=Android Debug, O=Android, C=US`，APK Signature Scheme v2 验证通过。

- CI 和本地真实 Build Tools 37.0.0 均完成独立 APK 签名验证；APK 签名证书、公开 DER 证书与生成的 Magic 逐字节一致。
- 模块内 `manager.apk` 与独立 APK 逐字节相同；模块与管理器版本名、版本码一致。模块 ZIP 与 APK 的 CRC 检查通过。
- 本地 `sha256sum -c SHA256SUMS` 五项全部通过；独立 manager / module artifact 与核验 artifact 中的对应文件逐字节相同，三个下载 ZIP 的 SHA-256 均与 GitHub artifact API 摘要一致。
- 对最终模块 `classes.dex` 追加检查：偏移 `371816` 处存在唯一一个与完整公开 DER 相同的 791 字节 `fill-array-data` 载荷，元素宽度为 1；R8 映射将 `Magic.magicNumbers` 映射到 `ie.f`。此检查补充生成源码核验，不替代真机服务运行测试。
- GitHub 下载： [管理器 artifact](https://github.com/goodbanner/HMA-OSS/actions/runs/49051912834/artifacts/16650205644)、[模块 artifact](https://github.com/goodbanner/HMA-OSS/actions/runs/49051912834/artifacts/16650285354)、[核验材料与映射 artifact](https://github.com/goodbanner/HMA-OSS/actions/runs/49051912834/artifacts/16650041481)。artifact 保留期配置为 90 天，下载通常需要登录 GitHub。
- 核验材料包含 APK、模块 ZIP、公开证书、Magic 源码、AGP 元数据、构建信息、核验报告、校验和与 R8 映射，不含私钥。本次未创建或移动 Release 标签，未执行真机安装。

### 构建环境修正

- 首次任务 [49049406489](https://github.com/goodbanner/HMA-OSS/actions/runs/49049406489) 对应 `94d8eef0`，在 Android SDK 初始化失败，未进入 Gradle 编译。`setup-android@v3` 的默认安装列表包含仓库已下架的 `tools`，日志为 `Failed to find package 'tools'`。
- 已显式设置安装 `platform-tools`；其余项目 SDK 由 Gradle 按构建配置安装，并关闭无关许可证正文输出。
- 第二次任务 [49049704138](https://github.com/goodbanner/HMA-OSS/actions/runs/49049704138) 对应 `6dd9a038`，两个 release 目标均编译成功，但旧核验脚本仅识别 `Signer #1`，在解析签名器输出时报错，未上传产物。
- 提交 `3ac436b7` 为签名解析失败保留实际工具路径和公开输出。诊断任务 [49051147405](https://github.com/goodbanner/HMA-OSS/actions/runs/49051147405) 首次运行遇到 AGP 9.5.3 下载解析失败；重跑后编译成功，确认实际使用 Build Tools 37.0.0，输出为 `Number of signers: 1` 和 `V2 Signer: certificate SHA-256 digest`。该失败由工具输出标签变化导致。
- 提交 `85a00def` 兼容新版普通 V2 / V3.0 单签名标签与旧版标签，同时要求签名人数恰好一行且为 1、证书行恰好一条；未知、多签、轮换、混合证书仍拒绝。保留 v2 及以上签名校验和 signer / DER / Magic 的一致性检查。
- 39 项 Python 回归测试通过，覆盖真实 CI manager 输出、本地真实 37.0.0 V3 输出、旧输出、异常签名人数、多证书、错摘要及模块篡改。真实工具测试使用 Google 官方 Build Tools 37.0.0 ZIP，经官方仓库 SHA-1 校验后提取 Java 签名器。

### 尚未覆盖的运行验证

- 未执行本轮 APK / 模块的真机安装测试，不能将此前旧基线的设备验收视为本轮结果。
- 编译日志包含上游 `SunUnsafeWrapper-v1.0.2` 的 R8 构造器 stack-map 警告，当前编译仍成功；后续 R8 版本可能将该方法判为不可达。本轮未扩改上游依赖。

## 下次同步时的注意点

1. 以本次上游基线 `5ccb9a7d` 比较后续上游，逐项检查四个定制文件，不要因为能自动合并就省略语义复核。
2. 若上游实现同等候选类或禁用兼容，应评估去重；保留独立 AMS Hook、原权限回调和 Android 版本门。
3. 沿用上游的新 UID 查询缓存接口，不要恢复旧双参数函数。
4. 上游新缓存对共享 UID 新成员或分用户卸载可能存在失效缺口，尚未做真机因果验证；本轮未扩改上游行为。后续设备测试应覆盖这两种包事件和旧 PMS / `argumentCount=-1` 禁用配置。
5. 确认实际证书，保证 manager APK、模块内 manager APK 和生成的 Magic 逐字节一致。release 构建类型不等同于上游官方签名。
6. 维护本轮新增的专用 workflow、核验脚本及更新记录；这些是 fork 构建辅助内容，后续合并上游时也需要检查。验证材料中的 `SHA256SUMS` 可在同目录执行 `sha256sum -c SHA256SUMS` 复核。
