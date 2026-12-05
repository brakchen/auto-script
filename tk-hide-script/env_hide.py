#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
env_hide.py — 环境隐藏一键配置（路线 B：root + frida 能力保留，对 TikTok 隐藏）

隐藏栈：
  Magisk Zygisk + Zygisk Assistant  → TikTok 进程内看不到 root 挂载与注入痕迹
  LSPosed + Hide My Applist         → TikTok 的应用列表里看不到 Magisk/代理/HMA 等
  Magisk DenyList                   → 保留目标应用列表但关闭 enforce（Zygisk Assistant 要求）
  TikTok 定位权限                   → 撤销 FINE/COARSE 并设置 COARSE_LOCATION AppOps=ignore（Android 9）
  TikTok 联系人/账号权限             → 撤销 READ/WRITE_CONTACTS、GET_ACCOUNTS 并设置 AppOps=ignore

设计为幂等：重复执行会跳过已完成的步骤；需要重启才能继续时会提示（--reboot 可自动重启等待）。

用法：
  python env_hide.py --dry-run          # 体检当前隐藏栈状态
  python env_hide.py                    # 安装 + 配置（按需重启后重跑）
  python env_hide.py --reboot           # 全自动：需要时自动重启并继续
  python env_hide.py --hide-pkg xxx     # 追加隐藏的应用（可多次）
  python env_hide.py --target com.xxx   # 指定目标应用（默认 TikTok 国际版）
  python env_hide.py --restart-target   # 配置完成后重新启动目标应用
"""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

from env_common import (ADB, PKG_RE, connect, device_sha256, find_tiktok,
                        host_download, host_sha256, parse_int, pull_to_temp,
                        require_root, validate)

HMA_PKG = "com.tsng.hidemyapplist"
ZA_MODULE = "zygisk-assistant"
LSPD_MODULE = "zygisk_lsposed"

# 已验证的组件版本与 SHA256；优先使用 vendor/ 本地文件，缺失时才回退下载。
# Android 9 固定使用 LSPosed 1.8.6；HMA 3.6.1 支持 API 28。
URL_ZA = "https://github.com/snake-4/Zygisk-Assistant/releases/download/v2.1.4/Zygisk-Assistant-v2.1.4-1013f8a-release.zip"
SHA_ZA = "9eca30a269dc676a66f67a9339185dee55cccd47dc1fc8eeea5416124626d67a"
URL_LSPD_186 = "https://github.com/LSPosed/LSPosed/releases/download/v1.8.6/LSPosed-v1.8.6-6712-zygisk-release.zip"
SHA_LSPD_186 = "5506ebd906d3f0ecd1c26a139593340f82d2977ae2234cbb34cc50d22228d4d8"
URL_HMA_361 = "https://github.com/Dr-TSNG/Hide-My-Applist/releases/download/V3.6.1/HMA-V3.6.1.r462.4524dde-release.apk"
SHA_HMA_361 = "afc2a7938434a9414bcedcc0d2c7c14e87ba79254e4a6b786389363e6708ac2e"

# 仓库内固定的离线组件，优先使用；缺失时才回退到 URL 下载。
VENDOR_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
LOCAL_ZA = os.path.join(VENDOR_DIR, "Zygisk-Assistant-v2.1.4-1013f8a-release.zip")
LOCAL_LSPD = os.path.join(VENDOR_DIR, "LSPosed-v1.8.6-6712-zygisk-release.zip")
LOCAL_HMA = os.path.join(VENDOR_DIR, "HMA-V3.6.1.r462.4524dde-release.apk")

DEFAULT_HIDE = [
    "com.topjohnwu.magisk",
    "com.ziyoumao",
    "com.tsng.hidemyapplist",
    "org.lsposed.manager",
]

LOCATION_PERMS = [
    "android.permission.ACCESS_FINE_LOCATION",
    "android.permission.ACCESS_COARSE_LOCATION",
]
# Android 9 只有 COARSE_LOCATION 一个定位 AppOps；FINE_LOCATION 会映射到它。
LOCATION_OPS = ["COARSE_LOCATION"]

CONTACT_PERMS = [
    ("android.permission.READ_CONTACTS", "READ_CONTACTS"),
    ("android.permission.WRITE_CONTACTS", "WRITE_CONTACTS"),
    ("android.permission.GET_ACCOUNTS", "GET_ACCOUNTS"),
]


def log(msg):
    print(msg, flush=True)


def _verify_file(dev, dst, min_size, sha256):
    size = parse_int(dev.sh("stat -c %%s %s 2>/dev/null || echo 0" % shlex.quote(dst)), -1)
    h = device_sha256(dev, dst)
    if h is None:
        tmp = pull_to_temp(dev, dst)
        if tmp:
            try:
                h = host_sha256(tmp)
            finally:
                os.remove(tmp)
    ok = size >= min_size and h == sha256
    log("  文件: %s bytes, sha256=%s %s"
        % (size, (h or "?")[:12], "OK" if ok else "FAIL"))
    return ok


def download(dev, url, dst, min_size, sha256, dry=False, local=None):
    """优先 push 仓库内本地文件；缺失时才走设备 curl / 主机下载。"""
    if dry:
        log("  (dry-run) 使用本地文件或下载: %s" % url.split("/")[-1])
        return True
    if local and os.path.exists(local):
        log("  使用本地文件: %s" % os.path.basename(local))
        dev.adb("push", local, dst, timeout=180)
        if _verify_file(dev, dst, min_size, sha256):
            return True
        log("  本地文件校验失败，回退下载")
    log("  下载: %s" % url.split("/")[-1])
    dev.sh("curl -sL --connect-timeout 5 --max-time 150 -o %s %s"
           % (shlex.quote(dst), shlex.quote(url)))
    if _verify_file(dev, dst, min_size, sha256):
        return True
    log("  设备端下载失败，改用主机下载 + push ...")
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp()
        os.close(fd)
        host_download(url, tmp)
        if host_sha256(tmp) != sha256:
            log("  FAIL: 主机下载哈希不匹配")
            return False
        dev.adb("push", tmp, dst, timeout=180)
        return _verify_file(dev, dst, min_size, sha256)
    except Exception as e:
        log("  FAIL: 主机下载失败: %s" % e)
        return False
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


def android_sdk(dev):
    return parse_int(dev.sh("getprop ro.build.version.sdk"), 0)


def check_env(dev, R):
    log("\n[0] 环境预检")
    sdk = android_sdk(dev)
    require_root(dev)
    log("  Android SDK: %s, root: OK" % sdk)
    pkg = find_tiktok(dev)
    if pkg:
        R["target"] = pkg
    log("  目标应用: %s" % (R["target"] or "未找到 TikTok"))
    return sdk


def magisk_value(dev, key):
    """读 magisk.db settings 的 value（输出形如 value=1）。"""
    raw = dev.sh("magisk --sqlite \"SELECT value FROM settings WHERE key='%s'\"" % key).strip()
    m = re.match(r"value=(\d+)", raw)
    return m.group(1) if m else None


def _desired_denylist(dev, target):
    pkgs = [target] if target else []
    if dev.sh("pm path com.ss.android.ugc.aweme"):
        pkgs.append("com.ss.android.ugc.aweme")
    pairs = set()
    for pkg in pkgs:
        pairs.add((pkg, pkg))
        pairs.add((pkg, "com.ss.android.ugc.aweme"))
    return pairs


def _read_denylist(dev):
    pairs = set()
    for line in dev.sh("magisk --denylist ls").splitlines():
        if "|" in line:
            p, _, proc = line.strip().partition("|")
            pairs.add((p, proc))
    return pairs


def magisk_setup(dev, target, dry):
    log("\n[1] Magisk Zygisk + DenyList")
    ver = dev.sh("magisk -v")
    log("  Magisk: %s" % ver)
    zyg = magisk_value(dev, "zygisk")
    if zyg != "1":
        log("  开启 Zygisk ...")
        if not dry:
            dev.sh("magisk --sqlite \"INSERT OR REPLACE INTO settings (key,value) VALUES('zygisk',1)\"")
    else:
        log("  Zygisk 已开启")
    # Zygisk Assistant 官方要求：关闭 enforce，保留列表
    enforced = magisk_value(dev, "denylist")
    if enforced != "0":
        log("  关闭 DenyList enforce（保留列表，隐藏交给 Zygisk Assistant）...")
        if not dry:
            dev.sh("magisk --denylist disable")
    else:
        log("  DenyList enforce 已关闭")
    desired = _desired_denylist(dev, target)
    cur = _read_denylist(dev)
    missing = sorted(desired - cur)
    if not missing:
        log("  DenyList 已包含目标，跳过")
    elif dry:
        for pkg, proc in missing:
            log("  (dry-run) 将加入 DenyList: %s|%s" % (pkg, proc))
    else:
        for pkg, proc in missing:
            dev.sh("magisk --denylist add %s %s" % (pkg, proc))
        left = sorted(desired - _read_denylist(dev))
        if left:
            log("  FAIL: DenyList 未生效: %s"
                % ", ".join("%s|%s" % p for p in left))
            return False
        log("  已加入 %d 项 DenyList" % len(missing))
    log("  DenyList 列表: %s" % dev.sh("magisk --denylist ls").replace("\n", ", "))
    return True


def install_zygisk_assistant(dev, dry):
    log("\n[2] Zygisk Assistant")
    if dev.sh("test -d /data/adb/modules/%s && echo yes" % ZA_MODULE) == "yes":
        log("  已安装（/data/adb/modules/%s）" % ZA_MODULE)
        return False
    if dry:
        log("  (dry-run) 将下载并安装 Zygisk Assistant")
        return False
    if not download(dev, URL_ZA, "/data/local/tmp/za.zip", 50000, SHA_ZA, local=LOCAL_ZA):
        log("  FAIL: 下载失败")
        dev.sh("rm -f /data/local/tmp/za.zip")
        return False
    out = dev.sh("magisk --install-module /data/local/tmp/za.zip")
    dev.sh("rm -f /data/local/tmp/za.zip")
    log("  安装: %s" % ("OK" if "Done" in out else out[-120:]))
    return "Done" in out


def install_lsposed(dev, dry):
    log("\n[3] LSPosed 1.8.6（Android 9）")
    moddir = "/data/adb/modules/%s" % LSPD_MODULE
    if dev.sh("test -d %s && echo yes" % moddir) == "yes":
        ver = dev.sh("cat %s/module.prop 2>/dev/null | grep version" % moddir)
        log("  已安装: %s" % (ver.replace("\n", " ") or "未知版本"))
        return False
    if dry:
        log("  (dry-run) 将安装 LSPosed 1.8.6")
        return False
    if not download(dev, URL_LSPD_186, "/data/local/tmp/lspd.zip", 500000, SHA_LSPD_186,
                    local=LOCAL_LSPD):
        log("  FAIL: 下载失败")
        dev.sh("rm -f /data/local/tmp/lspd.zip")
        return False
    out = dev.sh("magisk --install-module /data/local/tmp/lspd.zip")
    dev.sh("rm -f /data/local/tmp/lspd.zip")
    log("  安装: %s" % ("OK" if "Done" in out else out[-120:]))
    return "Done" in out


def install_hma(dev, dry):
    log("\n[4] Hide My Applist")
    if dev.sh("pm path %s" % HMA_PKG):
        log("  已安装")
        return False
    if dry:
        log("  (dry-run) 将安装 HMA 3.6.1")
        return False
    if not download(dev, URL_HMA_361, "/data/local/tmp/hma.apk", 1000000, SHA_HMA_361,
                    local=LOCAL_HMA):
        log("  FAIL: 下载失败")
        dev.sh("rm -f /data/local/tmp/hma.apk")
        return False
    out = dev.sh("pm install -r /data/local/tmp/hma.apk")
    dev.sh("rm -f /data/local/tmp/hma.apk")
    log("  安装: %s" % out.splitlines()[-1] if out else "NO OUTPUT")
    return "Success" in out


def lspd_db_path():
    return "/data/adb/lspd/config/modules_config.db"


def configure_lsposed(dev, target, dry):
    log("\n[5] LSPosed 作用域（HMA → system_server + 目标应用）")
    db = lspd_db_path()
    if not dev.sh("test -f %s && echo yes" % db) == "yes":
        log("  LSPosed 配置库不存在：需重启一次让 LSPosed 初始化，然后重跑本脚本")
        return "need_reboot"
    if dry:
        log("  (dry-run) 将检查 LSPosed 配置，必要时写入 modules(HMA enabled) + scope(android, %s)" % target)
        return "ok"

    def pull_db():
        dev.sh("rm -rf /data/local/tmp/lspddb; mkdir -p /data/local/tmp/lspddb; cp %s* /data/local/tmp/lspddb/ 2>/dev/null; chmod -R 777 /data/local/tmp/lspddb" % db)
        local = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lspddb_work")
        shutil.rmtree(local, ignore_errors=True)
        subprocess.run([ADB] + (["-s", dev.serial] if dev.serial else []) + ["pull", "/data/local/tmp/lspddb", local],
                       capture_output=True, timeout=120)
        p = os.path.join(local, "modules_config.db")
        if not os.path.exists(p):
            for root, _dirs, files in os.walk(local):
                if "modules_config.db" in files:
                    p = os.path.join(root, "modules_config.db")
                    break
        return p

    import sqlite3
    # 先只读检查：已配置则跳过（避免 kill lspd 破坏运行中的注入）
    dbfile = pull_db()
    if os.path.exists(dbfile):
        c0 = sqlite3.connect(dbfile)
        row = c0.execute("SELECT enabled FROM modules WHERE module_pkg_name=?", (HMA_PKG,)).fetchone()
        scopes = set(r[0] for r in c0.execute(
            "SELECT app_pkg_name FROM scope WHERE mid=(SELECT mid FROM modules WHERE module_pkg_name=?)", (HMA_PKG,)))
        c0.close()
        need = (not row or row[0] != 1) or ("android" not in scopes) or (target and target not in scopes)
        if not need:
            log("  LSPosed 作用域已配置（HMA enabled, scope: %s），跳过" % ", ".join(sorted(scopes)))
            return "ok"

    dev.sh("killall lspd 2>/dev/null; sleep 1")
    dbfile = pull_db()
    if not os.path.exists(dbfile):
        log("  FAIL: 拉取配置库失败")
        return "fail"
    c = None
    try:
        c = sqlite3.connect(dbfile)
        apk = dev.sh("pm path %s" % HMA_PKG).replace("package:", "").strip()
        if not apk:
            log("  FAIL: 未找到 HMA apk 路径")
            return "fail"
        # UPSERT：保留 mid 与已有作用域，避免 REPLACE 触发外键级联删除
        c.execute("INSERT INTO modules (module_pkg_name, apk_path, enabled) VALUES (?,?,1) "
                  "ON CONFLICT(module_pkg_name) DO UPDATE SET apk_path=excluded.apk_path, enabled=1",
                  (HMA_PKG, apk))
        mid = c.execute("SELECT mid FROM modules WHERE module_pkg_name=?", (HMA_PKG,)).fetchone()[0]
        scope_list = ["android"] + ([target] if target else [])
        for pkg in scope_list:
            c.execute("INSERT OR REPLACE INTO scope (mid, app_pkg_name, user_id) VALUES (?,?,0)", (mid, pkg))
        c.commit()
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error as e:
        log("  FAIL: 写 LSPosed 配置库失败: %s" % e)
        return "fail"
    finally:
        if c is not None:
            c.close()
    pushed = subprocess.run(
        [ADB] + (["-s", dev.serial] if dev.serial else []) + ["push", dbfile, "/data/local/tmp/modules_config_new.db"],
        capture_output=True, timeout=120)
    if pushed.returncode != 0:
        log("  FAIL: push LSPosed 配置库失败")
        return "fail"
    dev.sh("cp /data/local/tmp/modules_config_new.db %s; chmod 600 %s; rm -f %s-wal %s-shm; "
           "rm -rf /data/local/tmp/lspddb /data/local/tmp/modules_config_new.db"
           % (db, db, db, db))
    log("  已写入: HMA mid=%d, 作用域 %d 条（%s）" % (mid, len(scope_list), ", ".join(scope_list)))
    return "ok"


def _read_json(dev, path):
    try:
        return json.loads(dev.sh("cat %s 2>/dev/null" % shlex.quote(path)) or "")
    except Exception:
        return None


def hma_config(dev, target, hide_list, dry):
    log("\n[6] HMA 隐藏规则（隐藏 %d 个应用）" % len(hide_list))
    cfg = {
        "configVersion": 92,
        "detailLog": True,
        "maxLogSize": 512,
        "forceMountData": True,
        "templates": {"hide-risk": {"isWhitelist": False, "appList": hide_list}},
        "scope": {target: {"useWhitelist": False, "excludeSystemApps": True,
                           "applyTemplates": ["hide-risk"], "extraAppList": []}} if target else {},
    }
    text = json.dumps(cfg, ensure_ascii=False)
    app_cfg = "/data/user/0/%s/files/config.json" % HMA_PKG
    if dry:
        log("  (dry-run) 将写入 app 侧 + /data/misc/hide_my_applist_*/config.json")
        log("  隐藏列表: %s" % ", ".join(hide_list))
        return "ok"

    dirs = sorted(dev.sh("ls -d /data/misc/hide_my_applist_* 2>/dev/null").split())
    sysdir = dirs[0] if dirs else None
    same_app = _read_json(dev, app_cfg) == cfg
    same_sys = bool(sysdir) and _read_json(dev, sysdir + "/config.json") == cfg
    if same_app and same_sys:
        log("  HMA 配置未变化，跳过")
        return "ok"

    # 启动一次 HMA，确保 /data/misc 数据目录存在
    dev.sh("monkey -p %s -c android.intent.category.LAUNCHER 1" % HMA_PKG)
    for _ in range(10):
        dirs = sorted(dev.sh("ls -d /data/misc/hide_my_applist_* 2>/dev/null").split())
        if dirs:
            break
        time.sleep(1)
    if not dirs:
        log("  FAIL: 未找到 /data/misc/hide_my_applist_* 目录（HMA 需先启动一次）")
        return "need_reboot"
    sysdir = dirs[0]

    owner = dev.sh("stat -c %%u:%%g /data/user/0/%s/files 2>/dev/null" % HMA_PKG).strip()
    if not owner:
        log("  FAIL: 无法读取 HMA files 目录 owner")
        return "fail"

    b64 = __import__("base64").b64encode(text.encode()).decode()
    dev.sh("am force-stop %s" % HMA_PKG)
    # app 侧
    dev.sh("echo %s | base64 -d > %s" % (b64, app_cfg))
    dev.sh("chown %s %s" % (owner, app_cfg))
    # system_server 侧
    dev.sh("echo %s | base64 -d > %s/config.json" % (b64, sysdir))
    dev.sh("chown system:system %s/config.json; chmod 600 %s/config.json" % (sysdir, sysdir))
    # 修正 SELinux 上下文（部分 ROM 上 root 创建的文件会被 HMA 拒绝读取）
    dev.sh("command -v restorecon >/dev/null 2>&1 && restorecon -R /data/user/0/%s/files %s 2>/dev/null; true"
           % (HMA_PKG, sysdir))
    log("  已写入: app 侧 + %s/config.json" % sysdir)

    ok = _read_json(dev, app_cfg) == cfg and _read_json(dev, sysdir + "/config.json") == cfg
    if not ok:
        log("  FAIL: 写入后校验不一致")
        return "fail"
    return "ok"


def _location_granted_names(dev, target):
    out = dev.sh(
        'dumpsys package %s 2>/dev/null | grep -E "ACCESS_(FINE|COARSE)_LOCATION: granted=true"'
        % shlex.quote(target))
    return [n for n in ("ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION") if n in out]


def _appops_ignored(dev, target, op):
    out = dev.sh("cmd appops get %s %s 2>/dev/null" % (shlex.quote(target), op))
    return "ignore" in out.lower()


def disable_location(dev, target, dry):
    log("\n[7] 关闭 TikTok 定位权限")
    perms = list(LOCATION_PERMS)
    ops = list(LOCATION_OPS)
    granted = _location_granted_names(dev, target)
    ignored = {op: _appops_ignored(dev, target, op) for op in ops}
    if not granted and all(ignored.values()):
        log("  定位权限未授予且 AppOps 已 ignore，跳过")
        return "skip"
    if dry:
        if granted:
            log("  (dry-run) 将撤销: %s" % ", ".join(granted))
        for op in ops:
            if not ignored[op]:
                log("  (dry-run) 将设置 AppOps %s=ignore" % op)
        return "ok"
    for perm in perms:
        dev.sh("pm revoke %s %s 2>/dev/null" % (target, perm))
    for op in ops:
        dev.sh("cmd appops set %s %s ignore 2>/dev/null" % (target, op))
    left = _location_granted_names(dev, target)
    not_ignored = [op for op in ops if not _appops_ignored(dev, target, op)]
    log("  验证: 仍授予=%s；未 ignore AppOps=%s"
        % (", ".join(left) or "无", ", ".join(not_ignored) or "无"))
    if left or not_ignored:
        log("  FAIL: 定位权限/AppOps 未完全关闭")
        return "fail"
    log("  已关闭定位权限并设置 AppOps=ignore")
    return "ok"


def _contact_perms_requested(dev, target):
    out = dev.sh(
        'dumpsys package %s 2>/dev/null | grep -E "android.permission.(READ_CONTACTS|WRITE_CONTACTS|GET_ACCOUNTS)"'
        % shlex.quote(target))
    return {perm for perm, _op in CONTACT_PERMS if perm in out}


def _contact_granted_names(dev, target):
    out = dev.sh(
        'dumpsys package %s 2>/dev/null | grep -E "(READ_CONTACTS|WRITE_CONTACTS|GET_ACCOUNTS): granted=true"'
        % shlex.quote(target))
    return [perm for perm, _op in CONTACT_PERMS if perm in out]


def disable_contacts(dev, target, dry):
    log("\n[8] 关闭 TikTok 联系人/账号权限")
    requested = _contact_perms_requested(dev, target)
    pairs = [(perm, op) for perm, op in CONTACT_PERMS if perm in requested]
    if not pairs:
        log("  未请求联系人/账号权限，跳过")
        return "skip"
    granted = _contact_granted_names(dev, target)
    ignored = {op: _appops_ignored(dev, target, op) for _perm, op in pairs}
    if not granted and all(ignored.values()):
        log("  联系人/账号权限未授予且 AppOps 已 ignore，跳过")
        return "skip"
    if dry:
        if granted:
            log("  (dry-run) 将撤销: %s" % ", ".join(granted))
        for _perm, op in pairs:
            if not ignored[op]:
                log("  (dry-run) 将设置 AppOps %s=ignore" % op)
        return "ok"
    for perm, op in pairs:
        dev.sh("pm revoke %s %s 2>/dev/null" % (target, perm))
        dev.sh("cmd appops set %s %s ignore 2>/dev/null" % (target, op))
    left = _contact_granted_names(dev, target)
    not_ignored = [op for _perm, op in pairs if not _appops_ignored(dev, target, op)]
    log("  验证: 仍授予=%s；未 ignore AppOps=%s"
        % (", ".join(left) or "无", ", ".join(not_ignored) or "无"))
    if left or not_ignored:
        log("  FAIL: 联系人/账号权限未完全关闭")
        return "fail"
    log("  已关闭联系人/账号权限并设置 AppOps=ignore")
    return "ok"


def restart_target(dev, target):
    log("\n[启动] 重新启动 %s" % target)
    dev.sh("monkey -p %s -c android.intent.category.LAUNCHER 1" % target)
    for _ in range(10):
        pid = dev.sh("pidof %s" % target).strip()
        if pid:
            log("  已启动 pid=%s" % pid.split()[0])
            return True
        time.sleep(0.5)
    log("  WARN: 未确认进程启动，请手动检查")
    return False


def verify(dev, target):
    log("\n[9] 验证")
    problems = []
    denylist = magisk_value(dev, "denylist")
    log("  DenyList enforce: %s（0=关闭，列表保留）" % denylist)
    if denylist != "0":
        problems.append("DenyList enforce 未关闭")
    missing = sorted(_desired_denylist(dev, target) - _read_denylist(dev))
    if missing:
        log("  DenyList 目标项: 缺少 %s" % ", ".join("%s|%s" % p for p in missing))
        problems.append("DenyList 目标项缺少")
    else:
        log("  DenyList 目标项: 完整")
    zyg = magisk_value(dev, "zygisk")
    log("  Zygisk: %s" % zyg)
    if zyg != "1":
        problems.append("Zygisk 未开启")
    za = dev.sh("test -d /data/adb/modules/%s && echo yes" % ZA_MODULE)
    lsp = dev.sh("test -d /data/adb/modules/%s && echo yes" % LSPD_MODULE)
    log("  Zygisk Assistant: %s | LSPosed: %s" % (za or "no", lsp or "no"))
    if za != "yes":
        problems.append("Zygisk Assistant 未安装")
    if lsp != "yes":
        problems.append("LSPosed 未安装")
    dirs = sorted(dev.sh("ls -d /data/misc/hide_my_applist_* 2>/dev/null").split())
    log("  HMA 数据目录: %s" % (dirs[0] if dirs else "none"))
    if not dirs:
        problems.append("HMA 数据目录缺失")
    elif dev.sh("test -f %s/config.json && echo yes" % dirs[0]) != "yes":
        problems.append("HMA system_server 配置缺失")
    granted = _location_granted_names(dev, target)
    ops = list(LOCATION_OPS)
    not_ignored = [op for op in ops if not _appops_ignored(dev, target, op)]
    log("  定位权限: %s | AppOps: %s"
        % (", ".join(granted) or "未授予",
           ", ".join("%s=ignore" % op for op in ops if op not in not_ignored) or "无"))
    if granted:
        problems.append("TikTok 仍持有定位权限")
    if not_ignored:
        problems.append("定位 AppOps 未 ignore: " + ", ".join(not_ignored))

    requested = _contact_perms_requested(dev, target)
    cpairs = [(perm, op) for perm, op in CONTACT_PERMS if perm in requested]
    if cpairs:
        cgranted = _contact_granted_names(dev, target)
        cnot = [op for _perm, op in cpairs if not _appops_ignored(dev, target, op)]
        log("  联系人/账号权限: %s | AppOps: %s"
            % (", ".join(cgranted) or "未授予",
               ", ".join("%s=ignore" % op for _perm, op in cpairs if op not in cnot) or "无"))
        if cgranted:
            problems.append("TikTok 仍持有联系人/账号权限")
        if cnot:
            problems.append("联系人 AppOps 未 ignore: " + ", ".join(cnot))
    else:
        log("  联系人/账号权限: 未请求")
    log("  提示: 用 env_check.py / verify_hma.py 做进程视角与 PackageManager 实测验证")
    return problems


def reboot_wait(dev, timeout=180):
    log("\n[重启] 等待设备重启 ...")
    dev.adb("reboot")
    time.sleep(10)
    t0 = time.time()
    while time.time() - t0 < timeout:
        out = dev.adb("shell", "getprop sys.boot_completed", timeout=20)
        if out.strip() == "1":
            log("  已启动（%.0fs）" % (time.time() - t0))
            return True
        time.sleep(5)
    return False


def main():
    ap = argparse.ArgumentParser(description="环境隐藏一键配置（路线 B）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reboot", action="store_true", help="需要时自动重启并继续")
    ap.add_argument("--hide-pkg", action="append", default=[], help="追加隐藏的应用包名")
    ap.add_argument("--target", default=None, help="目标应用包名（默认自动检测 TikTok）")
    ap.add_argument("--restart-target", action="store_true",
                    help="配置完成后启动目标应用（撤销定位/联系人权限会停止它）")
    ap.add_argument("--serial", default=None)
    args = ap.parse_args()

    if args.target:
        validate(args.target, PKG_RE, "目标包名")
    for pkg in args.hide_pkg:
        validate(pkg, PKG_RE, "隐藏包名")

    R = {"target": args.target}
    dev = connect(args.serial)
    rc = 0
    log("=" * 62)
    log("环境隐藏配置（路线 B）" + (" [DRY-RUN]" if args.dry_run else ""))
    log("=" * 62)

    check_env(dev, R)
    target = R["target"]
    if not target:
        raise SystemExit("未找到 TikTok 包，可用 --target 指定")

    if not magisk_setup(dev, target, args.dry_run):
        rc = 1
    news = [install_zygisk_assistant(dev, args.dry_run),
            install_lsposed(dev, args.dry_run),
            install_hma(dev, args.dry_run)]
    installed = any(news)

    # LSPosed 首次安装需要重启初始化 db
    r = configure_lsposed(dev, target, args.dry_run)
    if r == "fail":
        rc = 1
    need_reboot = (r == "need_reboot") or (installed and not args.dry_run)
    if r == "need_reboot" and args.reboot:
        reboot_wait(dev)
        r = configure_lsposed(dev, target, False)
        if r == "fail":
            rc = 1
    hide_list = sorted(set(DEFAULT_HIDE + args.hide_pkg))
    if r == "ok":
        hv = hma_config(dev, target, hide_list, args.dry_run)
        if hv == "fail":
            rc = 1
        elif hv == "need_reboot":
            need_reboot = True
    else:
        log("\n[6] HMA 配置跳过：先重启设备，再重跑本脚本")
        need_reboot = True

    lv = disable_location(dev, target, args.dry_run)
    if lv == "fail":
        rc = 1
    cv = disable_contacts(dev, target, args.dry_run)
    if cv == "fail":
        rc = 1
    if (lv == "ok" or cv == "ok") and not args.restart_target and not args.dry_run:
        log("  提示: 撤销定位/联系人权限可能已停止 TikTok，可加 --restart-target 或手动启动")

    if need_reboot and not args.dry_run:
        if args.reboot:
            reboot_wait(dev)
            log("  重启完成。建议重跑本脚本确认 [5]/[6] 均为 ok")
        else:
            log("\n提示: 安装了新组件，需重启生效。请重启后重跑本脚本（或加 --reboot 自动完成）。")
    problems = verify(dev, target)
    if problems:
        for p in problems:
            log("  FAIL: %s" % p)
        if not args.dry_run:
            rc = 1
    if args.restart_target and not args.dry_run:
        restart_target(dev, target)
    log("\n完成。")
    sys.exit(rc)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    main()
