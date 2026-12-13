# 上游更新后的移植指南（UID 权限补丁 + 构建修复）

本仓库 `future` 分支相对上游基线带有一组本地定制：**让 `local.properties` 变为可选**，以及**把 `checkUidPermission` 的隐藏 Hook 迁移到多候选类**。上游一旦推进，需要按本指南把这些定制重新落到新代码上。

## 基线与归属

- 当前同步的上游基线：`5ccb9a7d72e8c9b92eab2fdb107d9b5ef4b1d736`（2026-12-11，合并 `master` 到 `future`）。
- 原始定制前基线：`16548b68061f33f766e60ff0db58ef2e889362d8`（`Write ProcessParams wrapper for Android 18`）。
- 原始定制提交：`9e6c3f2 fix(future): make local.properties optional and migrate checkUidPermission hook`；同步前 fork 顶点为 `d0d59f34fb6cdc97c59f69dcf95560c6898e842f`。
- 上游父仓库：`frknkrc44/HMA-OSS`；本仓库是 `goodbanner/HMA-OSS` fork。
- 2026-12-13 同步采用 `git merge --no-commit --no-ff upstream/future`，完成审查后用户已确认提交、推送到 `future`，并构建 release 新包；本次变更及构建结果持续记录在 [`history/2026-12-13-future-sync.md`](history/2026-12-13-future-sync.md)。
- 定制代码仍只涉及 **4 个文件**，外加本指南。下面的 `git diff <基线> -- <文件>` 同时适用于待提交工作树和后续已提交状态；若要只看已提交版本，在路径分隔符 `--` 前补上 `HEAD`。

```bash
git fetch upstream future            # 若已配置 upstream 远端
git diff 5ccb9a7d72e8c9b92eab2fdb107d9b5ef4b1d736 -- \
  build.gradle.kts \
  zygote/src/main/java/org/frknkrc44/hma_oss/zygote/util/ZygoteConstants.kt \
  zygote/src/main/java/org/frknkrc44/hma_oss/zygote/hook/PermissionManagerHook.kt \
  zygote/src/main/java/org/frknkrc44/hma_oss/zygote/service/BulkHooker.kt
```

本轮上游仍未实现可选 `local.properties`、`IPackageManagerBase` 候选类和数组 Hook 禁用兼容，因此全部保留。上游把 UID 包名查询从 `ServiceUtils.getPackagesForUidLocal(pms, uid)` 迁到 `IFrameworkHook.getPackagesForUidLocal(uid)` 并增加缓存；权限 Hook 的两个目标 UID 查询已采用新接口。`BulkHooker` 的 `skipAfter` 支持和 Android 12 及更早版本构造器 Hook 的新行为也保持上游版本。

## 四处改动，为什么要保留

### 1. `build.gradle.kts:24`：可选加载 `local.properties`

```kotlin
val localProperties = Properties()
file("local.properties").takeIf { it.isFile }?.inputStream()?.use(localProperties::load)
```

上游 CI 的 `.github/workflows/main.yml` 只在 `refs/heads/master` 的 `workflow_dispatch`/push 步骤里写 `local.properties`；`future` 手动触发时该文件不存在，而原代码无条件 `localProperties.load(...inputStream())`，在配置阶段就 `FileNotFoundException`，导致 `prebuild` 失败、后续 Build APK/Build Module 全部 skipped。改成可选加载后，缺失时各 `getProperty(key, default)` 走默认值。上游 `pull_request.yml` 的 `touch local.properties` 证明空配置是受支持状态。**不要改成在 `build.gradle.kts` 里创建文件**。

### 2. `ZygoteConstants.kt:7`：新增候选类常量

```kotlin
const val IPACKAGE_MANAGER_BASE_CLASS = "com.android.server.pm.IPackageManagerBase"
```

上游 `COMPUTER_ENGINE_CLASS`、`PERMISSION_MANAGER_SERVICE_CLASS` 已存在，只缺 `IPackageManagerBase`。若上游新增了同名常量，跳过本步。

### 3. `PermissionManagerHook.kt`：`checkUidPermission` 数组 Hook + 禁用兼容

- `import`：追加 `COMPUTER_ENGINE_CLASS`、`IPACKAGE_MANAGER_BASE_CLASS`。
- companion object：

```kotlin
private const val METHOD_CHECK_UID_PERMISSION = "checkUidPermission"

/** 与 findAltMethod 相同的查找顺序：只 Hook 第一个声明该方法的类，其余是其他版本的兜底。 */
private val CHECK_UID_PERMISSION_CLASSES = arrayOf(
    IPACKAGE_MANAGER_BASE_CLASS,
    COMPUTER_ENGINE_CLASS,
    PERMISSION_MANAGER_SERVICE_CLASS,
)
```

- `load()` 中的候选类版本门与调用（**AMS 那段 `checkPermissionForDevice`/`checkPermission` Hook 是上游的独立逻辑，保留新接口和回调语义，不要合并、不要移动**）：

```kotlin
// older builds moved `checkUidPermission` out of PermissionManagerService
val checkUidPermissionClasses = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
    CHECK_UID_PERMISSION_CLASSES
} else {
    arrayOf(PERMISSION_MANAGER_SERVICE_CLASS)
}

hookAfter(
    checkUidPermissionClasses,
    arrayOf(METHOD_CHECK_UID_PERMISSION),
    isDisabled = ::isCheckUidPermissionDisabled,
) { methodName, frame, hookData ->
    // 保留上游回调语义：DENIED 早退 → firstOrNullWithType<String> 取权限名 →
    // firstWithType<Int> 取 uid → Q 用 args[4] as? Int，否则 Binder.getCallingUid() →
    // getPackagesForUidLocal(uid).firstOrNull() 采用上游新缓存接口 →
    // applyPackageHidingLambda(..., returnSystemUidGrantedPermission(uid, permissionName))
}
```

- 禁用兼容函数：

```kotlin
/**
 * 数组重载会把 Hook 记录在真正声明方法的类上；因此针对任一候选类存下的禁用项都要能命中。
 */
private fun isCheckUidPermissionDisabled(clazz: String): Boolean =
    config.disabledHooks.any {
        it.className == clazz && it.methodName == METHOD_CHECK_UID_PERMISSION
    }
```

版本门沿用上游 `HMAService.kt` 的 `SDK_INT < CINNAMON_BUN || SDK_INT_FULL < CINNAMON_BUN_2`，**不要放宽**。上游文件头 KDoc 说明 Android 17 QPR2 Beta6 已用 `withFilteredSnapshot` 修复此问题，但 QPR1- 仍受影响，故 Hook 保留。

### 4. `BulkHooker.kt`：数组版 `hookAfter` 增加 `isDisabled` 谓词

```kotlin
inline fun hookAfter(
    clazzNames: Array<String>,
    methodNames: Array<String>,
    argumentCount: Int = PARAMETER_COUNT_UNKNOWN,
    handleAfterThrows: Boolean = false,
    isDisabled: (clazz: String) -> Boolean = { false },
    crossinline hook: (methodName: String, frame: EmulatedStackFrame, hookData: HookData) -> Unit,
) = if (clazzNames.any(isDisabled)) {
    logI(ZygoteEntry.TAG) { "Disabled hook: ${clazzNames.contentToString()} -> ${methodNames.contentToString()}" }
    null
} else findAltMethod(clazzNames, methodNames, argumentCount)?.let { executable ->
    addHookOnMethod(executable) { original, frame ->
        val methodName = executable.name

        hookAfterCommon(methodName, handleAfterThrows, original, frame, hook)
    }
}
```

单类版 `hookAfter`、`hookBefore` 均不动，其它调用点因默认参数不受影响。

## 移植时必须避开的三个坑

1. **`disabledHooks` 的 `argumentCount` 不是通配**：`preAddHook` 按 `className + methodName + argumentCount` 三字段**严格相等**判定；`-1`（`PARAMETER_COUNT_UNKNOWN`）只是"按方法名不校验参数个数"的查找语义，不会匹配 `argumentCount=3` 的已存禁用项。旧配置里若曾以 `PERMISSION_MANAGER_SERVICE_CLASS / checkUidPermission / -1` 禁用，旧的单类 Hook 会命中；数组版记录的是**实际声明类 + 实际参数数**，故必须用 `isCheckUidPermissionDisabled` 显式按 `className + methodName` 匹配，且**只在 `load()` 内局部跳过**（不能整体早退，否则丢掉上游 AMS Hook）。
2. **`findAltMethod` 按顺序找第一个可用方法就返回**：数组顺序即优先级 `IPackageManagerBase → ComputerEngine → PermissionManagerService`；每个候选类也会沿父类查找。它**不会同时 Hook 三个类**，不要误以为多类数组等于多重 Hook。若上游改变了 `checkUidPermission` 的声明位置，更新数组顺序，但保持回调语义不变。
3. **别把补丁扩大成"查空 UID 一律 DENIED"或全局授权**：本补丁只修"隐藏应用列表时，`checkUidPermission` 返回的包名泄露"，回调其余逻辑（`DENIED` 早退、`returnSystemUidGrantedPermission` 的 `systemPermissions` + `FULLER_PERMISSIONS` 映射）必须原样保留。

## 迁移步骤

1. `git fetch` 新上游；`git diff <old-upstream>..<new-upstream> -- <上述 4 文件>` 看上游是否重写了这些区域。
2. 若这 4 文件未被上游触碰：直接 `git rebase <new-upstream>`，跳过下面步骤。
3. 若被触碰：按上面四处逐项对照新代码迁移，保留上游最新回调和 AMS Hook；优先采用上游新结构，只叠加定制差异。本轮三方合并无文本冲突，但仍需核对新缓存接口。
4. 用户确认后再提交、推送和构建（见下节），然后核对签名与 Magic 一致性。
5. 更新本文件顶部的上游基线和同步记录；保留原始定制提交，便于下一次检查归属。

## 构建与核验（本机 ARM64 / x86 工具链）

历史本机构建记录使用 aarch64 宿主和 qemu 包装的 x86-64 `aapt2`/`aidl`，工具链路径为仓库外的 `/root/projects/hma-future-uid-fix/toolchain/`。2026-12-13 当前工作区未发现这套历史工具链，以下命令仅保留作历史参考。本轮用户已确认使用 GitHub Actions 的 JDK 21 环境构建 release；构建提交、任务链接和证书信息以本次更新记录为准。

```bash
cd <repo>
PATH=/root/projects/hma-future-uid-fix/toolchain/bin:$PATH \
./gradlew :app:assembleDebug :zygote:assembleDebug --no-daemon --console=plain \
  -Pandroid.aapt2FromMavenOverride=/root/projects/hma-future-uid-fix/toolchain/aapt2-override/aapt2
```

构建成功标志：`app/build/outputs/apk/debug/*.apk` 与 `zygote/build/outputs/magisk/debug/*-debug.zip` 均生成；`zygote/build/generated/java/generateDebugSignInfo/.../Magic.java` 的 `magicNumbers`（有符号 Java byte，解析时按 `& 0xFF`）须与 manager APK 实际签名 DER 逐字节一致（用 `apksigner verify --print-certs` + `keytool -exportcert` 核对）。

## 未覆盖/待验

- 本轮源码合并、原定制完整性检查和独立语义复核均已通过，合并已推送。release 构建、产物签名与 Magic 校验结果统一见本次更新记录，不能把历史构建结果视为本次验证。
- 本补丁**未经真机安装验证**；历史验收（API37.0 单 scope 0/5259 discrepancy、Warning 0）属于更早的基线，不能当作本次新上游的因果证明。
- 历史构建记录使用 **debug 签名**（当时记录正式私钥已不可恢复）。本轮 CI 实际也使用 `debug-key-fallback`；release 变体名不等于正式签名证书，实际证书指纹以最终构建材料为准，并须保证 manager APK 与模块内 Magic 一致。
- 本轮核验脚本已适配 Build Tools 37.0.0 的 `V2 Signer:` / `V3.0 Signer:` 标签，同时兼容旧 `Signer #1`。后续工具升级若输出变化，应保留实际工具路径及输出，添加真实回归样本后再修改解析，继续拒绝未实现的多签、轮换或混合证书情况。
