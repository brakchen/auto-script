# tk-hide-script — TikTok 真机环境隐藏、体检与清理

面向 **已 root 的 Android 9 真机** 的 TikTok 环境工具集，覆盖：

- 隐藏 root / Zygisk / LSPosed / HMA 痕迹
- 撤销 TikTok 的定位、联系人/账号权限
- 校验系统时区、语言和 TikTok 地区缓存
- 登录前清理 frida、开发者选项和进程暴露
- 只读体检、JSON 输出和严格退出码

> 本目录脚本会修改设备安全状态、安装 Magisk/LSPosed 模块、撤销应用权限。请在自有测试设备上使用，并自行评估平台条款、账号风控和合规风险。

---

## 1. 脚本一览

| 脚本 | 类型 | 作用 |
|---|---|---|
| `env_check.py` | 只读 | 体检 root、注入、VPN、模拟器、多开、开发者选项、SELinux、地区、TikTok 状态、进程视角、定位/联系人权限 |
| `env_hide.py` | 破坏性 | 安装/配置 Zygisk Assistant、LSPosed、HMA，改 Magisk DenyList，撤销 TikTok 定位和联系人权限 |
| `region_setup.py` | 破坏性 | 设置系统时区/语言，写入 TikTok 地区缓存，支持备份和回滚 |
| `login_clean.py` | 破坏性 | 删除 frida-server、关闭开发者选项、检查 VPN 和 TikTok 进程视角、冷启动 TikTok |
| `env_common.py` | 公共模块 | adb/root shell、参数校验、批量采集、SHA256、下载等公共函数，不是独立命令 |

---

## 2. 目录结构

```text
auto-script/
├── .gitignore
├── androidc-script/
│   ├── README.md
│   ├── requirements.txt
│   └── tk_auto.py
└── tk-hide-script/
    ├── README.md
    ├── env_check.py
    ├── env_hide.py
    ├── login_clean.py
    ├── region_setup.py
    ├── env_common.py
    └── vendor/
        ├── Zygisk-Assistant-v2.1.4-1013f8a-release.zip
        ├── LSPosed-v1.8.6-6712-zygisk-release.zip
        └── HMA-V3.6.1.r462.4524dde-release.apk
```

运行时会在仓库根目录生成：

```text
auto-script/
├── region_setup_backup.json   # region_setup 的备份（首次运行创建）
└── lspddb_work/               # env_hide 拉取 LSPosed 数据库的临时目录
```

仓库根目录的 `.gitignore` 已忽略这两项和 `__pycache__/`。

---

## 3. 环境要求

- Windows / macOS / Linux，能运行 `adb`
- Python 3.8+（开发验证环境为 Python 3.12）
- 仅使用 Python 标准库，无需 `pip install`
- Android 设备已开启开发者选项和 USB 调试
- 设备已 root，`su -c id` 返回 `uid=0`
- 目标系统：**Android 9 / API 28**
- 仓库已内置 `vendor/` 三个安装包（约 6MB），离线也可完成隐藏栈安装
- 已安装 TikTok：
  - `com.zhiliaoapp.musically`（国际版，主要目标）
  - `com.ss.android.ugc.trill`（部分地区的变体，脚本也会识别）

验证设备：

```bash
adb devices -l
adb -s <serial> shell "su -c 'id'"
```

如果只有一台设备，可以省略 `--serial`；多设备时所有脚本都支持 `--serial <serial>`。

---

## 4. 快速开始

### 4.1 全新设备

```bash
cd auto-script/tk-hide-script

# 1. 只读体检
python env_check.py --serial <serial>

# 2. 安装/配置隐藏栈（首次安装通常需要重启）
python env_hide.py --serial <serial>

# 3. 重启后重跑一次，让 LSPosed/HMA 完成初始化
adb -s <serial> reboot
python env_hide.py --serial <serial>

# 4. 设置时区和 TikTok 地区
python region_setup.py --region VN --serial <serial>

# 5. 登录前清理
python login_clean.py --serial <serial>

# 6. 最终复核
python env_check.py --serial <serial>
```

如果希望 `env_hide` 自动处理重启，可以加 `--reboot`。首次安装 LSPosed/HMA 时可能需要两次重启，建议先不加 `--reboot`，按输出提示手动重启并重跑。

### 4.2 已有隐藏环境的设备

```bash
python env_check.py --serial <serial>
python env_hide.py --serial <serial>          # 幂等，已完成的步骤会跳过
python region_setup.py --region VN --serial <serial>
python login_clean.py --serial <serial>
```

### 4.3 登录前准备（VPN 已连接）

```bash
python login_clean.py --restart-tiktok --strict --serial <serial>
python env_check.py --serial <serial>
```

`login_clean` 会检查 `tun/ppp/wg` 是否 UP。没有 VPN 时只给 WARN，不阻止执行，但此时出口 IP 不是目标地区。

### 4.4 只读检查 / 自动化

```bash
python env_check.py --serial <serial> --json
python env_check.py --serial <serial> --strict
```

`--json` 输出机器可读结果；`--strict` 在存在 FAIL 时退出码为 1。

---

## 5. env_check.py — 只读体检

### 5.1 用法

```bash
python env_check.py [--serial <serial>] [--json] [--strict] [--app-view]
```

| 参数 | 说明 |
|---|---|
| `--serial` | 指定设备；多设备时必填 |
| `--json` | 输出 JSON：`rows`、`fail`、`warn`（外加 `app_view`、`excluded_host_view`） |
| `--strict` | 有 FAIL 时退出码 1 |
| `--app-view` | 只看目标 App 能感知到的项：剔除宿主视角的 `su/Magisk 文件`、`Root 管理器应用`、`Magisk 版本`、`Magisk 挂载残留`、`Xposed/Zygisk 组件`、`SELinux` 六项；汇总与退出码只算剩余项 |

`--app-view` 的用处：root 存在本身不是问题，“App 看不见 root”才是。
完整审计会把 root 本体判定为 FAIL，导致 `--strict` 在有 root 的机器上永远返回 1；
`--app-view` 下真正的判据是 J 段（`/proc/<pid>/mounts` 与 `/proc/<pid>/maps` 里的 magisk/zygisk/frida 痕迹数必须为 0）。

### 5.2 检查项

| 段 | 内容 |
|---|---|
| A. Root / 超级权限 | `su`/Magisk/KernelSU 文件、Root 管理器、Magisk 版本、`ro.debuggable`/`ro.secure`/`test-keys`、Magisk 挂载残留 |
| B. 注入框架 | frida 进程/文件/监听端口 17654、27042，LSPosed/Zygisk 组件 |
| C. VPN / 代理 | tun/ppp/wg 接口、系统 HTTP 代理、VPN 类应用 |
| D. 模拟器特征 | 指纹关键字、电池、传感器数量（读取失败为 WARN） |
| E. 多开 / 容器 | VMOS、Parallel、VirtualApp、双开等 |
| F. 开发者选项 | 开发者选项、USB 调试 |
| G. SELinux | Enforcing / Permissive |
| H. 地区一致性 | 时区、语言；VPN 断开时额外提示 |
| I. TikTok 状态 | 服务端地区缓存、应用语言、进程 |
| J. 进程视角 | `/proc/<pid>/mounts` 的 magisk 挂载数、`/proc/<pid>/maps` 的 magisk/zygisk/frida 痕迹数 |
| K. 定位权限 / 监听 | FINE/COARSE 权限、AppOps、`dumpsys location` 活动监听、系统定位开关 |
| L. 联系人 / 账号权限 | READ/WRITE_CONTACTS、GET_ACCOUNTS 权限与 AppOps |

### 5.3 状态约定

- `PASS`：未发现该风险
- `WARN`：存在风险信号，但不一定是硬失败
- `FAIL`：明确暴露或高风险

J 段只有在 TikTok 运行时才有意义；未运行时为 WARN。root 存在项、Magisk 挂载残留属于宿主机视角，通常为 FAIL，但只要 J 段为 0/0，说明 TikTok 进程内已隐藏。

### 5.4 退出码

- `0`：正常
- `1`：`--strict` 且存在 FAIL
- 非 0：未找到设备或没有 root

---

## 6. env_hide.py — 环境隐藏与权限撤销

### 6.1 用法

```bash
python env_hide.py [--dry-run] [--reboot] [--hide-pkg <pkg>]... \
                   [--target <pkg>] [--restart-target] [--serial <serial>]
```

| 参数 | 说明 |
|---|---|
| `--dry-run` | 只读检查，打印将执行的动作；不修改设备，退出码 0 |
| `--reboot` | 需要重启时自动重启并继续 |
| `--hide-pkg` | 追加要隐藏的应用包名，可重复 |
| `--target` | 目标应用，默认自动检测 TikTok |
| `--restart-target` | 配置完成后启动目标应用（撤销权限会停止它） |
| `--serial` | 指定设备 |

### 6.2 执行的步骤

0. **环境预检**：Android SDK、root、目标包
1. **Magisk Zygisk + DenyList**
   - 开启 Zygisk
   - 关闭 DenyList enforce（保留列表，隐藏交给 Zygisk Assistant）
   - 加入 `目标包|目标包`、`目标包|com.ss.android.ugc.aweme`
   - 如果安装了 `com.ss.android.ugc.aweme`，也加入它自己的项
2. **Zygisk Assistant 2.1.4**
   - 优先使用 `vendor/` 本地 zip，SHA256 校验后 `magisk --install-module`
3. **LSPosed**
   - Android 9 固定使用 1.8.6，优先使用 `vendor/` 本地 zip
   - 不再使用 LSPosed 1.9.2
4. **Hide My Applist 3.6.1**
   - 优先使用 `vendor/` 本地 APK，SHA256 校验后 `pm install`
5. **LSPosed 作用域**
   - 将 HMA 作用域设为 `android` + 目标包
   - 使用 UPSERT 写 `modules_config.db`，保留已有 mid 和作用域
6. **HMA 隐藏规则**
   - 写入 app 侧 `files/config.json` 和 `/data/misc/hide_my_applist_*/config.json`
   - 默认隐藏：Magisk、`com.ziyoumao`（Clash）、HMA 自身、LSPosed 管理器
   - 写后 `restorecon`
7. **关闭定位权限**
   - 撤销 `ACCESS_FINE_LOCATION`、`ACCESS_COARSE_LOCATION`
   - Android 9 设置 `COARSE_LOCATION` AppOps 为 `ignore`
   - 回读校验
8. **关闭联系人/账号权限**
   - 只处理目标实际申请的权限：
     - `READ_CONTACTS`
     - `WRITE_CONTACTS`
     - `GET_ACCOUNTS`
   - 执行 `pm revoke` + `cmd appops set ... ignore`
   - 回读校验
9. **验证**
    - DenyList enforce / 目标项
    - Zygisk
    - Zygisk Assistant / LSPosed 目录
    - HMA 数据目录和 system_server 配置
    - 定位权限/AppOps
    - 联系人权限/AppOps

### 6.3 幂等性

- 模块已安装、配置已存在、权限已关闭时，重复执行会打印「跳过」
- `--dry-run` 会打印验证阶段的 FAIL，但退出码始终为 0

### 6.4 首次安装与重启

首次安装 LSPosed/HMA 时：

- LSPosed 配置库可能还不存在 → 需要重启一次
- LSPosed 作用域写入后，HMA 在 system_server 侧生效可能还需要再重启一次
- 典型流程是「安装 → 重启 → 重跑 → 再重启 → 再重跑」，直到 `rc=0`

### 6.5 组件来源与离线文件

仓库内已固定版本，位于 `tk-hide-script/vendor/`，总计约 6MB：

| 组件 | 版本 | 文件 | 大小 | SHA256 | 来源 |
|---|---|---|---|---|---|
| Zygisk Assistant | v2.1.4 | `Zygisk-Assistant-v2.1.4-1013f8a-release.zip` | 392,961 B | `9eca30a269dc676a66f67a9339185dee55cccd47dc1fc8eeea5416124626d67a` | [GitHub Release](https://github.com/snake-4/Zygisk-Assistant/releases/tag/v2.1.4) |
| LSPosed | v1.8.6 | `LSPosed-v1.8.6-6712-zygisk-release.zip` | 2,362,560 B | `5506ebd906d3f0ecd1c26a139593340f82d2977ae2234cbb34cc50d22228d4d8` | [GitHub Release](https://github.com/LSPosed/LSPosed/releases/tag/v1.8.6) |
| Hide My Applist | v3.6.1 | `HMA-V3.6.1.r462.4524dde-release.apk` | 3,626,015 B | `afc2a7938434a9414bcedcc0d2c7c14e87ba79254e4a6b786389363e6708ac2e` | [GitHub Release](https://github.com/Dr-TSNG/Hide-My-Applist/releases/tag/V3.6.1) |

> 这些二进制来自各自开源项目，版权归原作者所有，使用时请遵循对应仓库的许可证。

安装顺序：

1. 优先把 `vendor/` 中的本地文件 `adb push` 到 `/data/local/tmp`
2. 在设备端校验大小和 SHA256
3. 校验通过后安装
4. 本地文件缺失或校验失败时，才回退到：
   - 设备端 `curl`（连接超时 5 秒）
   - 主机下载 + `adb push`
5. 安装结束后删除 `/data/local/tmp` 中的 zip/apk

这样做可以保证不同时间、不同网络环境下安装到设备的组件版本完全一致。LSPosed 固定为 Android 9 可用的 1.8.6，不再下载 1.9.2。

### 6.6 退出码

- `0`：成功或 dry-run
- `1`：安装、写库、HMA 配置或最终验证失败

---

## 7. region_setup.py — 地区一致性

### 7.1 用法

```bash
python region_setup.py [--region VN] [--timezone <IANA>] [--locale <locale>] \
                       [--app-language <lang>] [--app-region <code>] \
                       [--reboot] [--restore] [--force-backup] \
                       [--dry-run] [--strict] [--serial <serial>]
```

| 参数 | 说明 |
|---|---|
| `--region` | 目标地区 ISO 码，默认 `VN` |
| `--timezone` | 直接指定 IANA 时区，覆盖地区表 |
| `--locale` | 系统语言，如 `en-US`、`vi-VN`；下划线会自动转连字符 |
| `--app-language` | TikTok 应用语言，如 `en`、`zh-Hans` |
| `--app-region` | TikTok 应用地区，默认与 `--region` 相同 |
| `--reboot` | 修改后自动重启并等待 |
| `--restore` | 回滚到备份 |
| `--force-backup` | 覆盖已有备份 |
| `--dry-run` | 只读，不修改 |
| `--strict` | 写入失败时退出 1 |
| `--serial` | 指定设备 |

### 7.2 内置地区时区表

`VN / TH / ID / MY / PH / SG / JP / KR / TW / HK / US / GB / BR / MX / IN / AE`

其他地区用 `--timezone` 指定 IANA 时区。

### 7.3 时区设置

只执行缺失的步骤：

1. `settings put global auto_time_zone 0`
2. `setprop persist.sys.timezone <tz>`
3. `settings put global time_zone <tz>`

完成后回读三项；不一致时 `--strict` 会返回 1。

### 7.4 系统语言

- `persist.sys.locale` 和 `system_locales` 都匹配时跳过
- `system_locales` 可能被 MIUI 重排，脚本按列表判断
- 语言变更通常需要重启才能完全生效

### 7.5 TikTok 地区缓存

目标文件：

```text
/data/user/0/<pkg>/shared_prefs/key_language_sp_key.xml
```

写入的键：

- `key_current_region`
- `key_current_locale`（可选）
- `pref_language_key`（可选，取语言前缀）

处理流程：

1. 读取现有 XML
2. 缺失的键自动插入
3. 内容未变化则跳过
4. 变化时先 `am force-stop`，等待进程退出，再 base64 写入并保留 owner
5. 回读校验

如果 TikTok 从未启动、文件不存在，会提示「未找到缓存」并跳过。先启动一次 TikTok 生成 `shared_prefs`，再重跑本脚本。

### 7.6 备份与回滚

备份文件（相对仓库根目录）：

```text
auto-script/region_setup_backup.json
```

包含：

- 时间、serial、设备型号/ROM
- 时区、locale、system_locales、auto_time_zone
- TikTok 包名、prefs 路径和完整内容

规则：

- 首次运行写入备份
- 后续运行不覆盖，除非加 `--force-backup`
- 备份损坏时自动重建
- 备份 serial 与当前设备不一致时直接 abort，要求 `--force-backup`
- `--restore` 只回滚与备份不一致的字段，并回读 TikTok 缓存

### 7.7 注意事项

- 地区最终由服务端根据 IP、`device_id`、SIM、时区等综合判断，写入缓存只是辅助信号
- 没有 VPN/tun 时会提示出口 IP 不是目标地区
- SIM 未就绪/未插卡时，`sys_region` 可能回退到系统 locale 的地区码

---

## 8. login_clean.py — 登录前清理

### 8.1 用法

```bash
python login_clean.py [--dry-run] [--disable-adb] [--restart-tiktok] \
                      [--skip-dev-options] [--strict] [--serial <serial>]
```

| 参数 | 说明 |
|---|---|
| `--dry-run` | 只打印将执行的动作，不修改设备 |
| `--disable-adb` | 最后关闭 USB 调试，会断开 adb |
| `--restart-tiktok` | 清理后冷启动 TikTok |
| `--skip-dev-options` | 跳过「关闭开发者选项」这一步，保留 adbd/调试能力；其余步骤照常执行 |
| `--strict` | 存在 FAIL 时退出 1 |
| `--serial` | 指定设备 |

### 8.2 执行顺序

1. **frida 清理**
   - 停止 `frida-server`
   - 删除 `/data/local/tmp/frida-server*`
   - 回读进程和文件，两者都为空才算通过
2. **开发者选项**
   - `settings put global development_settings_enabled 0`
   - 写入后回读，失败返回非 0
   - 加 `--skip-dev-options` 时整步跳过（MIUI 上关闭开发者选项可能连带停掉 adbd）
3. **代理链路**
   - 检查 `tun/ppp/wg` 是否 UP
   - 没有时只给 WARN
4. **TikTok 进程视角**
   - 未运行：WARN
   - 运行：检查 `/proc/<pid>/mounts` 的 magisk 数和 `/proc/<pid>/maps` 的注入痕迹
   - 都小于 1 为 PASS，否则 FAIL
5. **冷启动 TikTok**（可选）
   - `force-stop` 两个包
   - `monkey -p <pkg> -c android.intent.category.LAUNCHER 1`
6. **关闭 USB 调试**（可选，最后执行）
   - 关闭后 adbd 可能立即退出，脚本按「无法回读」处理，不会误报失败

### 8.3 注意

- 删除 frida-server 后，如果需要继续做运行时分析，必须重新 `adb push` 并启动
- `--disable-adb` 会断开 adb，需要在手机上手动重新开启
- 建议先连好 VPN，再执行 `--restart-tiktok` 和登录

---

## 9. env_common.py — 公共模块

不需要单独运行。提供：

- `Dev`：adb、root shell、`@@section@@` 批量采集
- `connect()` / `require_root()`
- `find_tiktok()`
- 参数校验：包名、IANA 时区、locale、地区码
- `parse_int()`、`clean()`
- `vpn_interfaces()`
- `host_sha256()` / `device_sha256()`
- `host_download()` / `pull_to_temp()`

所有脚本都依赖它，移动脚本时必须一起移动。

---

## 10. 推荐工作流

### 10.1 全新设备首次配置

```text
env_check
  → env_hide（安装）
  → 重启
  → env_hide（配置 LSPosed/HMA）
  → 可能再重启
  → env_hide（确认 rc=0）
  → 连接 VPN
  → 启动 TikTok（生成 shared_prefs）
  → region_setup --region VN
  → login_clean --restart-tiktok
  → env_check
```

### 10.2 每次登录前

```bash
python env_check.py --serial <serial>
python login_clean.py --restart-tiktok --strict --serial <serial>
python env_check.py --serial <serial> --strict
```

确认：

- H 段 VPN 正常（tun/ppp/wg UP）
- J 段 0/0
- K/L 段权限未授予
- TikTok 进程运行中

### 10.3 换地区

```bash
python region_setup.py --region TH --strict --serial <serial>
python region_setup.py --region TH --strict --serial <serial>   # 第二次验证幂等
```

需要回滚：

```bash
python region_setup.py --restore --serial <serial>
```

### 10.4 只做体检

```bash
python env_check.py --json --serial <serial>
```

---

## 11. 权限与隐藏实现细节

### 11.1 Android 9 的定位 AppOps

Android 9 只有 `COARSE_LOCATION` 一个定位 AppOps：

- `FINE_LOCATION` 会映射到 `COARSE_LOCATION`
- 因此脚本只设置/校验 `COARSE_LOCATION`
- 权限层仍然分别撤销 `ACCESS_FINE_LOCATION` 和 `ACCESS_COARSE_LOCATION`

### 11.2 联系人/账号权限

脚本只处理目标实际申请的权限，避免对未请求的权限报错：

- `READ_CONTACTS`
- `WRITE_CONTACTS`
- `GET_ACCOUNTS`

### 11.3 HMA

- HMA 通过 LSPosed 注入 `system_server` 和目标应用
- 作用域：`android` + 目标包
- 数据目录：`/data/misc/hide_my_applist_*`
- 默认隐藏 Magisk、Clash、HMA、LSPosed 管理器
- HMA 的 `configVersion: 92` 与 HMA 3.6.1 对齐

### 11.4 DenyList 与 Zygisk Assistant

- DenyList 保留目标列表但关闭 enforce
- 由 Zygisk Assistant 负责在目标进程内隐藏 root 挂载和注入痕迹
- `env_check` 的 J 段是实际效果验证

### 11.5 文件路径

- LSPosed 配置库：`/data/adb/lspd/config/modules_config.db`
- HMA app 配置：`/data/user/0/com.tsng.hidemyapplist/files/config.json`
- HMA system 配置：`/data/misc/hide_my_applist_*/config.json`
- TikTok 缓存：`/data/user/0/<pkg>/shared_prefs/key_language_sp_key.xml`

---

## 12. 常见问题

### 12.1 `未找到设备`

```bash
adb devices -l
```

确认状态是 `device` 而不是 `unauthorized`，多设备时加 `--serial`。

### 12.2 `设备未授权 root`

- 确认 Magisk 已安装并授权 shell
- 手动验证：`adb -s <serial> shell "su -c id"` 应返回 `uid=0`

### 12.3 `INSTALL_FAILED_USER_RESTRICTED`

这是 MIUI 对 APK 安装的限制，不是本目录脚本的正常路径。手动装 APK 时可以：

1. 开发者选项里开启「USB 安装」
2. 或 push 到设备后用 root 安装：

```bash
adb push app.apk /data/local/tmp/app.apk
adb shell "su -c 'pm install -r /data/local/tmp/app.apk'"
```

### 12.4 下载失败

- `env_hide` 会先走设备端 `curl`（5 秒连接超时）
- 失败后主机下载并 `adb push`
- 如果主机也无法访问 GitHub，需要自行准备网络代理或预先下载
- 所有资产都有固定 SHA256，校验失败不会安装

### 12.5 LSPosed 配置库不存在

首次安装 LSPosed 后需要重启一次，脚本会打印 `need_reboot`。重启后重跑 `env_hide`。

### 12.6 HMA 数据目录不存在

通常表示 LSPosed 作用域还没生效：

1. 确认已写入作用域
2. 重启设备
3. 启动一次 HMA
4. 重跑 `env_hide`

### 12.7 AppOps 显示 `mode=5` / `default`

不同 ROM 的 `cmd appops get` 输出格式不同。脚本在设置 `ignore` 后按输出中的 `ignore` 判断；如果 ROM 使用了不同的 op 名称，验证可能失败，需要在对应 ROM 上调整。

### 12.8 TikTok 缓存不存在

`region_setup` 只有在 `key_language_sp_key.xml` 存在时才能写地区。先启动一次 TikTok，让它生成 `shared_prefs`，再重跑。

### 12.9 没有 VPN / tun0

- 检查 `ip link` 是否有 `tun0`、`ppp0` 或 `wg0` 且状态 UP
- 没有时不要急着登录；出口 IP 会决定服务端地区

### 12.10 删除 frida 后无法分析

重新推送并启动：

```bash
adb push frida-server /data/local/tmp/
adb shell "su -c 'chmod 755 /data/local/tmp/frida-server'"
adb shell "su -c 'nohup /data/local/tmp/frida-server -l 127.0.0.1:17654 >/dev/null 2>&1 &'"
```

### 12.11 备份来自其他设备

`region_setup` 会直接 abort，要求：

```bash
python region_setup.py --force-backup ...
```

或者手动删除 `auto-script/region_setup_backup.json`。

### 12.12 `--disable-adb` 后连不上

USB 调试已被关闭，需要在手机上重新打开开发者选项和 USB 调试。

---

## 13. 回滚与卸载

### 13.1 回滚地区

```bash
python region_setup.py --restore --serial <serial>
```

只回滚备份中记录的字段。旧备份如果缺少某些键，不会补全。

### 13.2 恢复定位/联系人权限

脚本没有自动恢复入口。需要在系统设置中手动重新授权，或：

```bash
adb shell "su -c 'cmd appops set com.zhiliaoapp.musically COARSE_LOCATION default'"
```

联系人同理，把 op 名称换成 `READ_CONTACTS` / `WRITE_CONTACTS` / `GET_ACCOUNTS`。

### 13.3 卸载隐藏模块

`env_hide` 没有内置卸载。需要：

1. 在 Magisk 中卸载 `zygisk-assistant`
2. 在 Magisk 中卸载 `zygisk_lsposed`
3. 卸载 HMA（`com.tsng.hidemyapplist`）
4. 恢复 LSPosed `modules_config.db` 备份（如果之前有）
5. 重启

### 13.4 清理 TikTok 数据

本目录脚本不负责卸载或清空 TikTok。需要时手动：

```bash
adb shell "su -c 'pm clear com.zhiliaoapp.musically'"
adb shell "su -c 'rm -rf /sdcard/Android/data/com.zhiliaoapp.musically'"
```

`pm clear` 会删除登录状态、device_id、缓存和偏好设置，不可恢复。

---

## 14. 退出码汇总

| 脚本 | 0 | 1 |
|---|---|---|
| `env_check.py` | 正常 | `--strict` 且存在 FAIL |
| `env_hide.py` | 成功或 dry-run | 安装/写库/HMA/验证失败 |
| `region_setup.py` | 成功/跳过/dry-run | `--strict` 且时区/语言/缓存写入失败 |
| `login_clean.py` | 成功/跳过/dry-run | `--strict` 且 frida 残留、开发者选项失败或进程视角暴露 |

未找到设备、没有 root、参数非法时，脚本会以非 0 退出并打印原因。

---

## 15. 安全与合规

- 这些脚本需要 root，会修改系统设置、Magisk/LSPosed/HMA 配置和应用权限
- `env_hide` 没有内置回滚，卸载模块需要手动操作
- 隐藏环境、绕过风控可能违反平台条款；请仅在自有测试设备和测试账号上使用
- 不要在多台设备上复用同一套账号/设备指纹策略
- 任何“隐藏”都不是绝对安全；TikTok 仍可能通过 IP、行为、服务端风控识别环境
- 本仓库不提供账号、代理、设备指纹生成或自动化养号服务

---

## 16. 已验证环境

- 设备：Xiaomi MI 6（sagit）
- 系统：Android 9 / API 28
- Root：Magisk 31.1
- 隐藏栈：Zygisk Assistant 2.1.4 + LSPosed 1.8.6 + HMA 3.6.1（均已内置到 `vendor/`）
- TikTok：`com.zhiliaoapp.musically` 47.4.3
- 主机：Windows + Python 3.12

其他机型/ROM 的 `cmd appops`、`dumpsys location` 输出格式可能不同，需要按实际输出调整解析逻辑。
