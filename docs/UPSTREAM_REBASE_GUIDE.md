# 上游更新后的移植指南（UID 权限补丁 + 构建修复）

本仓库 `future` 分支相对上游基线带有一组本地定制：**让 `local.properties` 变为可选**，以及**把 `checkUidPermission` 的隐藏 Hook 迁移到多候选类**。上游一旦推进，需要按本指南把这些定制重新落到新代码上。

## 基线与归属

- 上游基线（定制前）：`16548b68061f33f766e60ff0db58ef2e889362d8`（`Write ProcessParams wrapper for Android 18`）
- 本仓库定制提交：`9e6c3f2 fix(future): make local.properties optional and migrate checkUidPermission hook`
- 上游父仓库：`frknkrc44/HMA-OSS`；本仓库是 `goodbanner/HMA-OSS` fork。
- 定制只动了 **4 个文件**。先 `git diff 16548b68..HEAD` 看现成差异；若上游未碰这 4 处，直接 cherry-pick / rebase 即可，不需要手工移植。

```bash
git fetch upstream future            # 若已配置 upstream 远端
git diff 16548b68061f33f766e60ff0db58ef2e889362d8..HEAD -- \
  build.gradle.kts \
  zygote/src/main/java/org/frknkrc44/hma_oss/zygote/util/ZygoteConstants.kt \
  zygote/src/main/java/org/frknkrc44/hma_oss/zygote/hook/PermissionManagerHook.kt \
  zygote/src/main/java/org/frknkrc44/hma_oss/zygote/service/BulkHooker.kt
```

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

- `load()` 中的版本门与调用（**AMS 那段 `checkPermissionForDevice`/`checkPermission` Hook 是上游新增的独立逻辑，原样保留，不要合并、不要移动**）：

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
    // 回调体逐字保留：DENIED 早退 → firstOrNullWithType<String> 取权限名 →
    // firstWithType<Int> 取 uid → Q 用 args[4] as? Int，否则 Binder.getCallingUid() →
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

### 4. `BulkHooker.kt:142`：数组版 `hookAfter` 增加 `isDisabled` 谓词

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

1. **`disabledHooks` 的 `argumentCount` 不是通配**：`preAddHook`（`BulkHooker.kt:59-83`）按 `className + methodName + argumentCount` 三字段**严格相等**判定；`-1`（`PARAMETER_COUNT_UNKNOWN`）只是"按方法名不校验参数个数"的查找语义，不会匹配 `argumentCount=3` 的已存禁用项。旧配置里若曾以 `PERMISSION_MANAGER_SERVICE_CLASS / checkUidPermission / -1` 禁用，旧的单类 Hook 会命中；数组版记录的是**实际声明类 + 实际参数数**，故必须用 `isCheckUidPermissionDisabled` 显式按 `className + methodName` 匹配，且**只在 `load()` 内局部跳过**（不能整体早退，否则丢掉上游 AMS Hook）。
2. **`findAltMethod`（`BulkHooker.kt:306-337`）按顺序找第一个声明该方法的类就返回**：数组顺序即优先级 `IPackageManagerBase → ComputerEngine → PermissionManagerService`；它**不会同时 Hook 三个类**，不要误以为多类数组等于多重 Hook。若上游改变了 `checkUidPermission` 的声明位置，更新数组顺序，但保持回调不变。
3. **别把补丁扩大成"查空 UID 一律 DENIED"或全局授权**：本补丁只修"隐藏应用列表时，`checkUidPermission` 返回的包名泄露"，回调其余逻辑（`DENIED` 早退、`returnSystemUidGrantedPermission` 的 `systemPermissions` + `FULLER_PERMISSIONS` 映射）必须原样保留。

## 迁移步骤

1. `git fetch` 新上游；`git diff <old-upstream>..<new-upstream> -- <上述 4 文件>` 看上游是否重写了这些区域。
2. 若这 4 文件未被上游触碰：直接 `git rebase <new-upstream>`，跳过下面步骤。
3. 若被触碰：按上面四处逐项对照新代码手工迁移，**回调体和 AMS Hook 保持逐字一致**；优先保留上游的新结构，只叠加差异部分。
4. 重新构建（见下节），然后核对签名与 Magic 一致性。
5. 更新本文件顶部的"基线/定制提交"两套 SHA，提交推送，让下一位接手者从新基线开始。

## 构建与核验（本机 ARM64 / x86 工具链）

本机是 aarch64，AGP 调用的 `aapt2`/`aidl` 等是 x86-64 ELF，需 qemu 包装；本机工具链放在仓库外的 `/root/projects/hma-future-uid-fix/toolchain/`，详细环境坑见记忆库技能页 `hma-oss-upgrade-uid-repair.md`（不在本仓库内）。核心命令：

```bash
cd <repo>
PATH=/root/projects/hma-future-uid-fix/toolchain/bin:$PATH \
./gradlew :app:assembleDebug :zygote:assembleDebug --no-daemon --console=plain \
  -Pandroid.aapt2FromMavenOverride=/root/projects/hma-future-uid-fix/toolchain/aapt2-override/aapt2
```

构建成功标志：`app/build/outputs/apk/debug/*.apk` 与 `zygote/build/outputs/magisk/debug/*-debug.zip` 均生成；`zygote/build/generated/java/generateDebugSignInfo/.../Magic.java` 的 `magicNumbers`（有符号 Java byte，解析时按 `& 0xFF`）须与 manager APK 实际签名 DER 逐字节一致（用 `apksigner verify --print-certs` + `keytool -exportcert` 核对）。

## 未覆盖/待验

- 本补丁**未经真机安装验证**；历史验收（API37.0 单 scope 0/5259 discrepancy、Warning 0）属于更早的基线，不能当作本次新上游的因果证明。
- 本次构建用的是 **debug 签名**（历史正式私钥已不可恢复）。release 变体名不等于正式签名证书；如需正式签名，先补齐 keystore 再重新生成 Magic。
