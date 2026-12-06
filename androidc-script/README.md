# TikTok 自动养号脚本（Android / uiautomator2）

基于 [uiautomator2](https://github.com/openatx/uiautomator2) 的 Android 端 TikTok 自动化脚本，面向越南市场账号的日常浏览与轻量互动：

- 按越南时间活跃时段自动运行，刷 20–40 分钟随机休息
- 随机观看时长，区分“完播 / 部分观看 / 快刷”
- 识别越南语内容，选择性点赞、总结评论区后发表评论
- 直播、广告快速划过；照片帖自动横滑浏览
- 轮间休息自动关闭 TikTok 进程，下一轮再拉起
- 卡住、误触页面等异常自动恢复

> 仅供个人学习与自动化技术研究使用，使用风险见文末“使用规则与风险”。

---

## 1. 功能特性

| 功能 | 说明 |
|---|---|
| 越南时段作息 | 默认按 UTC+7 的 `11:30–13:30`、`19:00–23:00` 运行，时段外等待 |
| 分轮浏览 | 每轮随机 20–40 分钟，轮间随机休息 15–45 分钟，循环执行 |
| 拟人停留 | 完播型 30–70s、普通 10–25s、少量快刷 4–8s |
| 越南内容识别 | 文案/作者名越南语特征 + 越南姓名 + 越南标签/地名 |
| 选择性点赞 | 仅越南内容，按概率点赞，已点赞不会重复 |
| 评论区总结 | 抓取评论样本、归类情绪、发表一条相近的越南语评论 |
| 直播处理 | 快速上滑跳过，不进入直播间；误入会自动返回 |
| 广告处理 | 识别“赞助 / 广告音乐 / Sponsored”，快速划走 |
| 照片帖 | 横滑逐张浏览，截图校验翻页，最后一张自动停止 |
| 兴趣选择 | 遇到“感兴趣 / 不感兴趣”弹窗时随机点一个 |
| 详情与分享 | 随机展开文案详情；随机打开分享面板并复制链接 |
| 验证码检测 | 遇到验证码/人机验证时立即停止所有操作 |
| 异常恢复 | 同一条视频卡住会重试滑动，仍失败则刷新推荐页 |
| 休息关进程 | 休息前 `force-stop` TikTok，下一轮自动重新启动 |

---

## 2. 环境要求

- Windows（当前在 Windows 10/11 验证），macOS / Linux 理论可用
- Python 3.8+（开发环境 Python 3.12，uiautomator2 3.9.0）
- Android 设备已开启开发者选项与 USB 调试，`adb devices` 能看到设备
- 手机已安装 **TikTok 国际版** `com.zhiliaoapp.musically`（当前适配 47.4.3）
- 手机保持解锁、亮屏、USB 连接；建议关闭锁屏密码或保持常亮
- 设备时间无需设置，脚本按 UTC+7 自行计算越南时间

---

## 3. 安装与设备准备

```bash
cd androidc-script
pip install -r requirements.txt
adb devices -l
```

`adb devices` 中显示的序列号用于 `--serial` 参数。

首次运行时，uiautomator2 会自动把服务端推到手机并启动，无需手动 `init`。

### 3.1 小米 / MIUI 必看：模拟点击权限

MIUI 默认拦截 UiAutomator / adb 的点击注入，报错：

```
SecurityException: Injecting to another application requires INJECT_EVENTS permission
```

两种处理方式：

1. **手机设置里开启**：设置 → 更多设置 → 开发者选项 → “USB 调试（安全设置）”（允许通过 USB 调试修改权限或模拟点击）
2. **已 root（Magisk）设备可直接开启**：

```bash
adb -s <序列号> shell "su -c 'setprop persist.security.adbinput 1'"
```

脚本在滑动遇到 `INJECT_EVENTS` 时也会自动尝试执行上面的命令并重试。恢复默认：

```bash
adb -s <序列号> shell "su -c 'setprop persist.security.adbinput 0'"
```

---

## 4. 快速开始

```bash
# 按越南作息运行（当前不在时段内会自动等待）
python tk_auto.py --serial <序列号>

# 忽略时段，立即开始
python tk_auto.py --serial <序列号> --ignore-schedule

# 只跑 2 轮
python tk_auto.py --serial <序列号> --ignore-schedule --sessions 2

# 演练：不点赞、不发评论
python tk_auto.py --serial <序列号> --ignore-schedule --dry-run

# 固定每轮 10 分钟（调试用）
python tk_auto.py --serial <序列号> --ignore-schedule --minutes 10
```

Windows 下建议用 Git Bash 或 PowerShell 运行；脚本已处理 UTF-8 输出。

---

## 5. 命令行参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--serial` | `bbd7e21` | 设备序列号，多设备时必须指定 |
| `--ignore-schedule` | 关 | 忽略越南活跃时段，立即运行 |
| `--active-windows` | `11:30-13:30,19:00-23:00` | 越南时间活跃时段，可自定义 |
| `--sessions` | `0` | 运行几轮后停止，`0` 表示一直循环 |
| `--min-session` / `--max-session` | `20` / `40` | 每轮分钟数范围 |
| `--min-rest` / `--max-rest` | `15` / `45` | 轮间休息分钟数范围 |
| `--minutes` | 无 | 固定每轮分钟数，覆盖随机 20–40 |
| `--videos` | `0` | 每轮最多刷多少条，`0` 表示不限 |
| `--like-rate` | `0.45` | 越南内容点赞基础概率 |
| `--like-cap` | `0.9` | 点赞概率上限 |
| `--comment-rate`（别名 `--reply-rate`） | `0.008` | 每条视频发表评论的概率（约 0.5%–1%） |
| `--detail-rate` | `0.10` | 随机展开文案详情的概率 |
| `--share-rate` | `0.08` | 随机打开分享面板并复制链接的概率 |
| `--max-comments`（别名 `--max-replies`） | `3` | 每轮最多发几条评论 |
| `--full-watch-min` / `--full-watch-max` | `30` / `70` | 完播型停留秒数 |
| `--normal-watch-min` / `--normal-watch-max` | `10` / `25` | 普通观看秒数 |
| `--quick-watch-min` / `--quick-watch-max` | `4` / `8` | 快刷秒数 |
| `--no-keep-awake` | 关 | 不修改屏幕超时（默认改为 30 分钟，退出恢复） |
| `--dry-run` | 关 | 演练模式：不点赞、不发评论 |
| `--seed` | 无 | 随机种子，便于复现行为 |
| `--dump-ui` | 关 | 导出当前界面层级到系统临时目录后退出 |
| `--screenshot PATH` | 无 | 保存当前屏幕截图后退出 |

---

## 6. 运行规则详解

### 6.1 每条视频的处理顺序

1. 读取界面层级并识别当前内容
2. 遇到“感兴趣 / 不感兴趣”选择弹窗 → 先随机等待 1.5–4 秒，再随机点击一个
3. 直播 → 快速上滑跳过（不点击）
4. 广告（`赞助` / `广告音乐` / `Sponsored`）→ 停留 0.4–0.9 秒后划走
5. 照片帖（`tv_label` 为“照片”）→ 横滑浏览 2–4 张
6. 普通视频 → 按停留策略观看，按概率点赞/评论/看详情/分享
7. 快速上滑进入下一条，停顿 1–2.5 秒

### 6.2 越南内容判断

满足任一条件即视为越南内容：

- 文案/作者名包含越南语特殊字符（ă â đ ê ô ơ ư 及声调）≥2 次
- 命中越南常用词 ≥2 个（và、của、đẹp、quá 等）
- 作者名是越南姓名：常见姓氏（Nguyen、Tran、Pham、Hoang、Huynh…）或 ≥2 个常见名字词（Thi、Mai、Linh、Trang、Ngoc…）
- 命中越南标签（`#xuhuong`、`#vietnam`、`#dalat`、`#monngon`、`#tiktokvietnam`…）
- 命中越南地名（Việt Nam、Sài Gòn、Hà Nội、Đà Lạt、Đà Nẵng…）

相关词表在脚本顶部的 `VI_*` 常量中，可按需扩充。

### 6.3 停留策略

| 情况 | 停留 |
|---|---|
| 越南内容且命中主题，或随机 35% | 30–70 秒（近似完播） |
| 其余视频随机 6% | 4–8 秒（快刷） |
| 大部分视频 | 10–25 秒 |
| 广告 | 0.4–0.9 秒 |
| 直播 | 立即划过 |
| 照片帖 | 每张 2–3.5 秒 |

> 说明：TikTok 不暴露视频真实时长，“完播”用较长停留近似。

### 6.4 点赞与评论

- 点赞：仅越南内容，概率由三部分计算：
  1. 基础概率 `--like-rate`（默认 0.45）
  2. 内容类型加成：搞笑/美食/美妆/宠物 +0.18~0.20，音乐 +0.15，旅行/运动 +0.10，技巧 +0.08
  3. 当前点赞数加成：1千–1万 +0.12，1万–10万 +0.10，10万–100万 +0.06，100万以上 +0.03，100以下 -0.10
  最终概率限制在 0.05 ~ `--like-cap`（默认 0.9）；界面显示已点赞（`取消`）会跳过；日志会打印点赞数和本次概率
- 评论触发条件：越南内容、视频评论数 ≥5、`--comment-rate`（默认 0.008，约 0.5%–1%）命中、未超过 `--max-comments`
- 评论流程：
  1. 打开评论区，向上翻 2–3 屏，收集最多约 8 条评论
  2. 只保留越南语评论，少于 3 条则跳过
  3. 按关键词归类：提问、求资源、技术问题、夸奖、搞笑、认同、难过、惊讶、想试
  4. 选占比最高的一类，从对应越南语模板中选一条发表；没有明确方向时按视频主题补一条；仍无则跳过
  5. 同一轮内避免重复文本
- 评论模板位于 `COMMENT_TEMPLATES`、`TOPIC_COMMENTS`，可自行增删

### 6.5 详情与分享

- 详情：文案包含“…展开”时，按 `--detail-rate` 概率点击展开全文，点击前随机等待 0.8–2.5 秒，阅读 2–3.5 秒后点“收起”
- 没有“展开”的文案（例如多数广告、赞助内容）会自动跳过，不会硬点
- 分享：按 `--share-rate` 概率点击分享按钮，打开面板前等待 0.8–2 秒，面板出现后等待 0.5–1.5 秒再点“复制链接”
- 两个动作都会计入统计（详情/分享次数）

### 6.6 照片帖横滑
- 通过 `tv_label` 文本 `照片` / `Photo` 识别
- 使用 `adb shell input swipe` 注入，约 300px、80–150ms，屏幕中部起手
- 每滑一张对比照片区域截图，确认翻页；失败换参数重试一次
- 单图或最后一张自动停止，然后快速上滑离开
- 误入主页 / “限时动态”会自动按返回恢复

### 6.7 作息与轮次

- 使用固定 UTC+7（越南无夏令时），不依赖设备时区
- 每轮结束：`force-stop` TikTok → 随机休息 → 下一轮自动 `app_start`
- 时段外等待活跃时段时也会关闭 TikTok 进程
- `Ctrl+C` 可随时中断，恢复屏幕超时设置后退出

### 6.8 异常恢复

- 同一条视频连续出现两次：先快速上滑重试，仍卡住则点击“推荐”刷新
- 连续遇到 3 条直播：刷新推荐页
- 不在视频流（个人主页、限时动态等）：自动返回
- 检测到验证码/人机验证（“请完成下列验证”“拖动完成上方拼图”“verify captcha”“安全验证”等）：立即停止所有操作并退出，等待人工处理
- 滑动遇到 `INJECT_EVENTS`：自动重开 MIUI 安全设置并重试

---

## 7. 开发说明

### 7.1 目录结构

```
androidc-script/
├── tk_auto.py        # 主脚本（单文件）
├── requirements.txt  # Python 依赖
└── README.md
```

### 7.2 代码结构（按功能）

| 区块 | 主要函数 |
|---|---|
| 常量与词表 | `VI_CHARS`、`VI_WORDS`、`VI_STRONG_SURNAMES`、`VI_NAME_TOKENS`、`VI_HASHTAGS`、`VI_PLACES`、`TOPICS`、`COMMENT_TEMPLATES`、`TOPIC_COMMENTS` |
| 识别 | `is_vietnamese`、`is_vietnamese_author`、`is_vietnamese_item`、`parse_feed`、`parse_count`、`comment_category`、`topics_of`、`like_probability` |
| 设备操作 | `connect`、`wake`、`launch_tiktok`、`stop_tiktok`、`swipe_feed`、`swipe_photo`、`like_video`、`handle_interest_prompt`、`open_caption_detail`、`share_copy_link` |
| 照片 | `_photo_signature`、`_photo_changed`、`swipe_photo_verified` |
| 评论区 | `open_comments`、`close_comments`、`collect_comment_texts`、`summarize_comments`、`pick_comment_text`、`comment_on_video` |
| 时间与轮次 | `parse_windows`、`now_vn`、`in_active_window`、`next_window_start`、`window_end`、`sleep_for`、`wait_for_active` |
| 主流程 | `run_session`、`main` |

### 7.3 关键 UI 元素（TikTok 47.4.3）

资源 ID 经过混淆，随版本可能变化；脚本中尽量保留文本/描述兜底。

| 元素 | 定位方式 |
|---|---|
| 评论按钮 | `resource-id` 结尾 `eq2`，描述含“条评论” |
| 评论正文 | `resource-id` 结尾 `f62` |
| “回复”按钮 | `resource-id` 结尾 `eny` |
| 评论输入框 | `className = android.widget.EditText` |
| 发送按钮 | `resource-id` 结尾 `d1q` |
| 照片标签 | `tv_label` 文本“照片” |
| 直播标识 | `long_press_layout` 描述“直播”、文本“直播中/点击进入直播间” |
| 广告标识 | 文本“赞助”、音乐描述含“广告音乐” |
| 点赞状态 | 点赞按钮描述含“点赞/取消” |

### 7.4 调试方法

```bash
# 导出当前界面层级（保存到系统临时目录 tk_ui_dump.xml）
python tk_auto.py --serial <序列号> --dump-ui

# 保存当前屏幕截图
python tk_auto.py --serial <序列号> --screenshot ./screen.png
```

界面结构变化时，优先用 `--dump-ui` 确认元素，再修改 `parse_feed` / `open_comments` 等定位逻辑。

### 7.5 扩展建议

- 增加/调整越南语判断词：修改 `VI_*` 常量
- 增加兴趣主题：修改 `TOPICS`，并在 `TOPIC_COMMENTS` 补充对应评论模板
- 调整评论语气：修改 `COMMENT_TEMPLATES`
- 调整滑动/照片参数：`swipe_feed`、`swipe_photo_verified`
- 适配 TikTok 新版：更新资源 ID 与文本兜底

---

## 8. 使用规则与风险

1. **平台条款**：自动化浏览、点赞、评论可能违反 TikTok 使用条款，存在账号被限流、封禁的风险
2. **新号养号建议**：
   - 前 1–2 天只浏览，降低互动频率，例如 `--like-rate 0.1 --comment-rate 0`
   - 稳定后再逐步开启点赞与评论
3. **频率控制**：不要 24 小时连续运行；脚本默认每轮 20–40 分钟、休息 15–45 分钟，保持这个节奏即可
4. **评论质量**：评论为规则模板拼接，不是大模型生成，复杂语境可能不贴合；建议定期人工检查
5. **设备安全**：开启 `persist.security.adbinput=1` 会降低设备安全性，公共设备/演示机不要使用；不用时改回 `0`
6. **合规使用**：请遵守当地法律法规与平台规则，仅用于个人学习与研究

---

## 9. 常见问题

| 现象 | 处理 |
|---|---|
| `INJECT_EVENTS` 报错 | 开启 MIUI“USB 调试（安全设置）”，或 root 执行 `setprop persist.security.adbinput 1` |
| `adb devices` 看不到设备 | 检查 USB 线、USB 调试授权弹窗、驱动 |
| 评论区打不开 / 无输入框 | 作者可能限制了评论，脚本会记录并跳过 |
| 弹出验证码/人机验证 | 脚本会识别并停止；在手机上手动完成验证后再运行 |
| 照片帖横滑不翻页 | 恢复参数 300px / 80–150ms；脚本自带截图校验与重试 |
| 视频卡住不动 | 脚本会重试滑动，仍失败刷新推荐页 |
| 日志中文乱码 | 使用 Git Bash / PowerShell；脚本已设置 UTF-8 输出 |
| u2 服务异常 | 重新运行即可；首次连接会自动推送服务端 |

---

## 10. 免责声明

本项目仅用于 Android 自动化技术学习与研究。使用者需自行承担因运行本脚本产生的一切后果，包括但不限于账号处罚、设备安全风险与平台条款风险。作者不对任何直接或间接损失负责。
