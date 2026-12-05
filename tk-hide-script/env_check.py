#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
env_check.py — TikTok 环境完整性检测（只读体检，不修改设备）

检测维度：
  A. Root / Magisk / KernelSU
  B. 注入框架（frida / Xposed / LSPosed / Zygisk）
  C. VPN / 代理
  D. 模拟器特征
  E. 多开 / 分身容器
  F. 开发者选项 / USB 调试
  G. SELinux / 系统完整性标志
  H. 设备指纹与地区一致性
  I. TikTok 相关状态
  J. TikTok 进程视角
  K. 定位权限 / 定位监听
  L. 联系人 / 账号权限
输出：每项 PASS/WARN/FAIL + 证据；--json 输出机器可读结果；--strict 有 FAIL 时退出 1。
--app-view：只保留目标 App 可感知的项，剔除宿主观角的 root/Magisk/LSPosed 痕迹检查
            （root 存在本身不是问题，“App 看不见 root”才是，此项由 J 段体现）。
"""

import argparse
import json
import re
import sys

from env_common import clean, connect, parse_int, require_root, vpn_interfaces


class Result:
    def __init__(self):
        self.rows = []

    def add(self, section, item, status, detail):
        self.rows.append((section, item, status, detail))

    def summary(self):
        fail = sum(1 for r in self.rows if r[2] == "FAIL")
        warn = sum(1 for r in self.rows if r[2] == "WARN")
        return fail, warn

    def print_all(self):
        cur = None
        for section, item, status, detail in self.rows:
            if section != cur:
                cur = section
                print("\n[%s]" % section)
            print("  %-4s %-28s %s" % (status, item, detail))

    def as_json(self, fails, warns):
        return {
            "fail": fails,
            "warn": warns,
            "rows": [{"section": s, "item": i, "status": st, "detail": d}
                     for s, i, st, d in self.rows],
        }


def _first(section):
    vals = clean(section)
    return vals[0] if vals else ""


def _section_text(section):
    return "\n".join(section or [])


def check_root(d, R):
    s = d.sections(r"""
echo
echo @@files@@
for p in /sbin/magisk /sbin/su /system/xbin/su /system/bin/su /data/adb/magisk /data/adb/ksu /data/adb/ap /sbin/magisk64; do test -e "$p" && echo "$p"; done
echo
echo @@managers@@
for p in com.topjohnwu.magisk io.github.huskydg.magisk me.weishu.kernelsu com.rifsxd.ksunext io.github.vvb2060.magisk; do [ -n "$(pm path "$p" 2>/dev/null)" ] && echo "$p"; done
echo
echo @@magisk@@
magisk -v 2>/dev/null
echo
echo @@props@@
getprop ro.debuggable
getprop ro.secure
getprop ro.build.tags
echo
echo @@mount@@
mount 2>/dev/null | grep -iE 'magisk|kernelsu|apatch' | head -3
""")
    found = clean(s.get("files", []))
    R.add("A. Root / 超级权限", "su/Magisk 文件", "FAIL" if found else "PASS",
          ", ".join(found) if found else "未发现")
    mgr = clean(s.get("managers", []))
    R.add("A. Root / 超级权限", "Root 管理器应用", "FAIL" if mgr else "PASS",
          ", ".join(mgr) if mgr else "未安装")
    magisk_ver = _first(s.get("magisk", []))
    R.add("A. Root / 超级权限", "Magisk 版本", "WARN" if magisk_ver else "PASS",
          magisk_ver or "无")
    props = s.get("props", [])
    while len(props) < 3:
        props.append("")
    dbg, sec, tags = props[0].strip(), props[1].strip(), props[2].strip()
    bad = []
    if dbg == "1":
        bad.append("ro.debuggable=1")
    if sec == "0":
        bad.append("ro.secure=0")
    if "test-keys" in tags:
        bad.append("test-keys")
    R.add("A. Root / 超级权限", "系统完整性属性", "FAIL" if bad else "PASS",
          ", ".join(bad) if bad else "debuggable=0, secure=1, release-keys")
    mount_out = clean(s.get("mount", []))
    R.add("A. Root / 超级权限", "Magisk 挂载残留", "FAIL" if mount_out else "PASS",
          "；".join(mount_out) if mount_out else "无")


def check_injection(d, R):
    s = d.sections(r"""
echo
echo @@procs@@
ps -A 2>/dev/null | grep -iE 'frida|gum-js|gadget' | grep -v grep
echo
echo @@files@@
ls /data/local/tmp/ 2>/dev/null | grep -iE 'frida|gadget|linjector'
echo
echo @@ports@@
cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | awk 'NR>1{split($2,a,":"); print a[2]}' | sort -u
echo
echo @@xp@@
test -e /data/adb/lspd && echo "/data/adb/lspd(LSPosed)"
test -e /data/adb/modules/zygisksu && echo "zygisksu 模块"
test -e /data/adb/modules/shamiko && echo "shamiko 模块"
""")
    procs = clean(s.get("procs", []))
    R.add("B. 注入框架", "frida 进程", "FAIL" if procs else "PASS",
          "；".join(procs[:3]) if procs else "无")
    files = clean(s.get("files", []))
    R.add("B. 注入框架", "frida 文件残留", "FAIL" if files else "PASS",
          ", ".join(files) if files else "无")
    pset = set(x.upper() for x in clean(s.get("ports", [])))
    listening = [p for p in ["44F6", "69A2"] if p in pset]  # 17654 / 27042
    R.add("B. 注入框架", "frida 监听端口", "FAIL" if listening else "PASS",
          ", ".join(listening) if listening else "未监听")
    xp = clean(s.get("xp", []))
    R.add("B. 注入框架", "Xposed/Zygisk 组件", "WARN" if xp else "PASS",
          ", ".join(xp) if xp else "未发现 LSPosed/Shamiko")


def _vpn_declared_apps(third, lines):
    """从 VpnService 段找三方 VPN 客户端（类名含 vpn）。"""
    pkgs = set()
    in_section = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if not in_section:
            if stripped == "android.net.VpnService:":
                in_section = True
            continue
        m = re.search(r"([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)/([A-Za-z0-9_.$]+)", line)
        if not m:
            continue
        pkg, cls = m.group(1), m.group(2)
        if pkg in third and "vpn" in cls.lower():
            pkgs.add(pkg)
    return pkgs


def check_vpn(d, R):
    s = d.sections(r"""
echo
echo @@links@@
ip link 2>/dev/null
echo
echo @@proxy@@
settings get global http_proxy
echo
echo @@third@@
pm list packages -3 2>/dev/null
echo
echo @@vpnsvc@@
dumpsys package 2>/dev/null | awk '/android.net.VpnService:/{f=1; print; next} f{if ($0 ~ /^        /) print; else exit}'
echo
echo @@keywords@@
pm list packages -3 2>/dev/null | grep -iE 'clash|v2ray|shadowsocks|surfboard|wireguard|openvpn|sing-box|singbox|juicity|hysteria|tun2socks'
""")
    links = _section_text(s.get("links", []))
    active = vpn_interfaces(links)
    R.add("C. VPN / 代理", "VPN 接口", "WARN" if active else "PASS",
          ", ".join("%s(UP)" % n for n in active) if active else "无 tun/ppp/wg 接口")

    proxy = _first(s.get("proxy", [])) or "null"
    R.add("C. VPN / 代理", "系统 HTTP 代理", "WARN" if proxy not in ("null", ":0", "") else "PASS",
          proxy)

    third = set(x.replace("package:", "").strip() for x in clean(s.get("third", [])))
    names = set(x.replace("package:", "").strip() for x in clean(s.get("keywords", [])))
    names.update(_vpn_declared_apps(third, s.get("vpnsvc", [])))
    R.add("C. VPN / 代理", "VPN 类应用", "WARN" if names else "PASS",
          ", ".join(sorted(names)) if names else "无")


def check_emulator(d, R):
    s = d.sections(r"""
echo
echo @@fp@@
getprop ro.build.fingerprint
getprop ro.product.model
getprop ro.hardware
echo
echo @@battery@@
dumpsys battery 2>/dev/null | grep -E 'level|voltage|temperature' | tr -d ' ' | tr '\n' ' '
echo
echo @@sensors@@
OUT=$(dumpsys sensorservice 2>/dev/null)
echo "$OUT" | grep -c "android.sensor."
echo
echo @@sensors_head@@
echo "$OUT" | head -1
""")
    fp = " ".join(clean(s.get("fp", []))).lower()
    marks = [m for m in ["generic", "emulator", "vbox", "qemu", "goldfish", "ranchu", "vmos"] if m in fp]
    R.add("D. 模拟器特征", "指纹关键字", "FAIL" if marks else "PASS",
          ", ".join(marks) if marks else "无")
    battery = " ".join(clean(s.get("battery", [])))
    R.add("D. 模拟器特征", "电池状态", "PASS", battery or "读取失败")
    n = parse_int(_first(s.get("sensors", [])), -1)
    head = _first(s.get("sensors_head", []))
    if not head:
        R.add("D. 模拟器特征", "传感器数量", "WARN", "sensorservice 读取失败")
    elif n < 3:
        R.add("D. 模拟器特征", "传感器数量", "FAIL", "约 %d 个" % n)
    else:
        R.add("D. 模拟器特征", "传感器数量", "PASS", "约 %d 个" % n)


def check_container(d, R):
    s = d.sections(r"""
echo
echo @@apps@@
pm list packages 2>/dev/null | grep -iE 'vmos|parallel|dualapp|cloneapp|virtualapp|vmospro' | grep -vE 'com.miui|com.android'
echo
echo @@proc@@
ps -A 2>/dev/null | grep -iE 'virtualapp|parallel|vmos' | grep -v grep
""")
    apps = clean(s.get("apps", []))
    R.add("E. 多开 / 容器", "多开类应用", "WARN" if apps else "PASS",
          ", ".join(x.replace("package:", "") for x in apps) if apps else "无")
    proc = clean(s.get("proc", []))
    R.add("E. 多开 / 容器", "容器进程", "FAIL" if proc else "PASS",
          "；".join(proc[:2]) if proc else "无")


def check_debug(d, R):
    s = d.sections(r"""
echo
echo @@devopt@@
settings get global development_settings_enabled
echo
echo @@adb@@
settings get global adb_enabled
echo
echo @@selinux@@
getenforce
""")
    devopt = _first(s.get("devopt", []))
    adb_en = _first(s.get("adb", []))
    selinux = _first(s.get("selinux", []))
    R.add("F. 开发者选项", "开发者选项", "WARN" if devopt == "1" else "PASS",
          "开启" if devopt == "1" else "关闭")
    R.add("F. 开发者选项", "USB 调试", "WARN" if adb_en == "1" else "PASS",
          "开启" if adb_en == "1" else "关闭")
    R.add("G. SELinux / 系统完整性", "SELinux",
          "FAIL" if selinux.lower() == "permissive" else "PASS", selinux or "?")


def check_region(d, R):
    s = d.sections(r"""
echo
echo @@tz@@
getprop persist.sys.timezone
echo
echo @@locale@@
getprop persist.sys.locale
echo
echo @@links@@
ip link 2>/dev/null
echo
echo @@pkg@@
PKG=""
for p in com.zhiliaoapp.musically com.ss.android.ugc.trill; do if [ -n "$(pm path "$p" 2>/dev/null)" ]; then PKG=$p; break; fi; done
echo "$PKG"
echo
echo @@app@@
[ -n "$PKG" ] && cat /data/user/0/$PKG/shared_prefs/aweme-app.xml 2>/dev/null
echo
echo @@lang@@
[ -n "$PKG" ] && cat /data/user/0/$PKG/shared_prefs/key_language_sp_key.xml 2>/dev/null
echo
echo @@pid@@
[ -n "$PKG" ] && pidof "$PKG"
""")
    tz = _first(s.get("tz", []))
    loc = _first(s.get("locale", []))
    R.add("H. 地区一致性", "系统时区/语言", "PASS", "%s / %s" % (tz, loc))
    active = vpn_interfaces(_section_text(s.get("links", [])))
    # C 段已报告 VPN 接口状态；这里只在断开时提示，避免重复 WARN
    if not active:
        R.add("H. 地区一致性", "代理链路", "WARN",
              "未检测到 UP 的 tun/ppp/wg 接口（出口非目标地区）")

    pkg = _first(s.get("pkg", []))
    if not pkg:
        R.add("I. TikTok 状态", "安装", "PASS", "未安装")
        return
    txt = _section_text(s.get("app", []))
    vals = {}
    for k in ("user_residence", "user_current_region"):
        m = re.search(r'name="%s">([^<]*)<' % k, txt)
        if m:
            vals[k] = m.group(1)
    R.add("I. TikTok 状态", "服务端地区判定", "PASS",
          ", ".join("%s=%s" % kv for kv in vals.items()) or "无缓存")
    lang = _section_text(s.get("lang", []))
    m = re.search(r'key_current_locale">([^<]*)<', lang)
    R.add("I. TikTok 状态", "应用语言", "PASS", m.group(1) if m else "无缓存")
    pid = _first(s.get("pid", []))
    R.add("I. TikTok 状态", "进程", "PASS", "运行中 pid=%s" % pid if pid else "未运行")


def check_target_view(d, R):
    """从 TikTok 进程视角检查（DenyList/Zygisk Assistant 的实际风控效果）。"""
    s = d.sections(r"""
echo
echo @@pid@@
PID=""
for p in com.zhiliaoapp.musically com.ss.android.ugc.trill; do PID=$(pidof "$p" 2>/dev/null | awk '{print $1}'); [ -n "$PID" ] && break; done
echo "$PID"
echo
echo @@mounts@@
[ -n "$PID" ] && grep -ci magisk /proc/$PID/mounts 2>/dev/null
echo
echo @@maps@@
[ -n "$PID" ] && grep -ciE 'magisk|zygisk|frida' /proc/$PID/maps 2>/dev/null
""")
    pid = _first(s.get("pid", []))
    if not pid:
        R.add("J. TikTok 进程视角", "进程", "WARN", "未运行，无法检查（启动后重跑）")
        return
    mounts = parse_int(_first(s.get("mounts", [])), -1)
    maps = parse_int(_first(s.get("maps", [])), -1)
    if mounts < 0:
        R.add("J. TikTok 进程视角", "magisk 挂载可见数", "WARN", "读取失败")
    else:
        R.add("J. TikTok 进程视角", "magisk 挂载可见数",
              "PASS" if mounts == 0 else "FAIL",
              "%d 条（0 = DenyList 已隐藏）" % mounts)
    if maps < 0:
        R.add("J. TikTok 进程视角", "注入框架痕迹(maps)", "WARN", "读取失败")
    else:
        R.add("J. TikTok 进程视角", "注入框架痕迹(maps)",
              "PASS" if maps == 0 else "FAIL",
              "%d 条（0 = Zygisk Assistant 已隐藏）" % maps)


def check_location(d, R):
    """检查 TikTok 的定位权限、AppOps 与 LocationManager 活动请求。"""
    s = d.sections(r"""
echo
echo @@pkg@@
PKG=""
for p in com.zhiliaoapp.musically com.ss.android.ugc.trill; do if [ -n "$(pm path "$p" 2>/dev/null)" ]; then PKG=$p; break; fi; done
echo "$PKG"
echo
echo @@granted@@
[ -n "$PKG" ] && dumpsys package "$PKG" 2>/dev/null | grep -E "ACCESS_(FINE|COARSE)_LOCATION: granted=true"
echo
echo @@requested@@
[ -n "$PKG" ] && dumpsys package "$PKG" 2>/dev/null | grep -E "android.permission.ACCESS_(FINE|COARSE)_LOCATION" | head -4
echo
echo @@ops@@
[ -n "$PKG" ] && cmd appops get "$PKG" 2>/dev/null | grep -E "FINE_LOCATION|COARSE_LOCATION"
echo
echo @@listeners@@
dumpsys location 2>/dev/null | sed -n '/Location Listeners:/,/Historical Records by Provider:/p' | grep -i "$PKG"
echo
echo @@mode@@
settings get secure location_mode
echo
echo @@providers@@
settings get secure location_providers_allowed
""")
    pkg = _first(s.get("pkg", []))
    if not pkg:
        R.add("K. 定位权限 / 监听", "TikTok 安装", "PASS", "未安装")
        return
    granted_text = _section_text(s.get("granted", []))
    names = [n for n in ("ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION")
             if n in granted_text]
    requested = set()
    for line in clean(s.get("requested", [])):
        for n in ("ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION"):
            if n in line:
                requested.add(n)
    ops = "；".join(clean(s.get("ops", []))) or "无"
    if names:
        level = "精确定位" if "ACCESS_FINE_LOCATION" in names else "粗略定位"
        R.add("K. 定位权限 / 监听", "TikTok 定位权限", "WARN",
              "已授予 %s（%s）；AppOps: %s"
              % (level, ", ".join(n.replace("android.permission.", "") for n in names), ops))
    else:
        R.add("K. 定位权限 / 监听", "TikTok 定位权限", "PASS",
              "未授予；请求=%s；AppOps: %s"
              % (", ".join(sorted(n.replace("android.permission.", "") for n in requested)) or "无", ops))
    listeners = clean(s.get("listeners", []))
    R.add("K. 定位权限 / 监听", "TikTok 定位监听", "WARN" if listeners else "PASS",
          "；".join(listeners[:2]) if listeners else "无活动请求")
    mode = _first(s.get("mode", [])) or "null"
    providers = _first(s.get("providers", [])) or "(空)"
    R.add("K. 定位权限 / 监听", "系统定位开关", "PASS",
          "location_mode=%s, providers=%s" % (mode, providers))


def check_contacts(d, R):
    """检查 TikTok 的联系人/账号权限与 AppOps。"""
    s = d.sections(r"""
echo
echo @@pkg@@
PKG=""
for p in com.zhiliaoapp.musically com.ss.android.ugc.trill; do if [ -n "$(pm path "$p" 2>/dev/null)" ]; then PKG=$p; break; fi; done
echo "$PKG"
echo
echo @@requested@@
[ -n "$PKG" ] && dumpsys package "$PKG" 2>/dev/null | grep -E "android.permission.(READ_CONTACTS|WRITE_CONTACTS|GET_ACCOUNTS)"
echo
echo @@granted@@
[ -n "$PKG" ] && dumpsys package "$PKG" 2>/dev/null | grep -E "(READ_CONTACTS|WRITE_CONTACTS|GET_ACCOUNTS): granted=true"
echo
echo @@ops@@
[ -n "$PKG" ] && cmd appops get "$PKG" 2>/dev/null | grep -E "READ_CONTACTS|WRITE_CONTACTS|GET_ACCOUNTS"
""")
    pkg = _first(s.get("pkg", []))
    if not pkg:
        R.add("L. 联系人 / 账号权限", "TikTok 安装", "PASS", "未安装")
        return
    names = ("READ_CONTACTS", "WRITE_CONTACTS", "GET_ACCOUNTS")
    requested = set()
    for line in clean(s.get("requested", [])):
        for n in names:
            if n in line:
                requested.add(n)
    if not requested:
        R.add("L. 联系人 / 账号权限", "TikTok 联系人权限", "PASS", "未请求")
        return
    granted_text = _section_text(s.get("granted", []))
    granted = [n for n in names if n in granted_text]
    ops = "；".join(clean(s.get("ops", []))) or "无"
    if granted:
        R.add("L. 联系人 / 账号权限", "TikTok 联系人权限", "WARN",
              "已授予 %s；请求=%s；AppOps: %s"
              % (", ".join(granted), ", ".join(sorted(requested)), ops))
    else:
        R.add("L. 联系人 / 账号权限", "TikTok 联系人权限", "PASS",
              "未授予；请求=%s；AppOps: %s"
              % (", ".join(sorted(requested)), ops))


def main():
    ap = argparse.ArgumentParser(description="TikTok 环境完整性检测（只读）")
    ap.add_argument("--serial", default=None)
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--app-view", action="store_true",
                    help="只看 TikTok 能感知到的项：排除宿主视角的 root 文件/管理器/挂载"
                         "与 LSPosed、SELinux 目录等检查，汇总与退出码只基于剩余项")
    ap.add_argument("--strict", action="store_true", help="存在 FAIL 时退出码 1")
    args = ap.parse_args()

    d = connect(args.serial)
    require_root(d)

    R = Result()
    check_root(d, R)
    check_injection(d, R)
    check_vpn(d, R)
    check_emulator(d, R)
    check_container(d, R)
    check_debug(d, R)
    check_region(d, R)
    check_target_view(d, R)
    check_location(d, R)
    check_contacts(d, R)

    if args.app_view:
        # 这些项是把设备当“外面”看（root 本体、Magisk 管理器、/proc/mounts、
        # LSPosed 目录、SELinux 开关），目标 App 并不可见；App 视角模式下剔除，
        # 真正的“看不见 root”由 J 段（/proc/<pid>/mounts 与 maps）体现。
        host_view = {
            ("A. Root / 超级权限", "su/Magisk 文件"),
            ("A. Root / 超级权限", "Root 管理器应用"),
            ("A. Root / 超级权限", "Magisk 版本"),
            ("A. Root / 超级权限", "Magisk 挂载残留"),
            ("B. 注入框架", "Xposed/Zygisk 组件"),
            ("G. SELinux / 系统完整性", "SELinux"),
        }
        dropped = [r for r in R.rows if (r[0], r[1]) in host_view]
        R.rows = [r for r in R.rows if (r[0], r[1]) not in host_view]
    else:
        dropped = []

    fails, warns = R.summary()

    if args.json:
        out = R.as_json(fails, warns)
        out["app_view"] = bool(args.app_view)
        out["excluded_host_view"] = len(dropped)
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print("=" * 62)
        print("TikTok 环境完整性检测（只读，不会修改设备）"
              + ("  [APP-VIEW 模式]" if args.app_view else ""))
        print("=" * 62)
        if dropped:
            print(f"（已排除 {len(dropped)} 项宿主视角检查："
                  f"{'、'.join(r[1] for r in dropped)}）")
        R.print_all()
        print("\n" + "=" * 62)
        print("汇总：FAIL %d 项，WARN %d 项" % (fails, warns))
        if fails:
            print("存在 FAIL 项，当前环境不适合登录重要账号。")
        elif warns:
            print("存在 WARN 项，有被风控降权的可能，建议逐项处理。")
        else:
            print("未发现明显风险项。")

    if args.strict and fails:
        sys.exit(1)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    main()
