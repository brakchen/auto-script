#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
region_setup.py — TikTok 地区一致性快速设置工具

功能：
  1. 自动识别机型 / ROM / Android 版本 / root / 模拟器特征 / SIM / VPN / TikTok 包名
  2. 按时区表设置系统时区（关闭自动时区，兼容 MIUI / EMUI / ColorOS / OriginOS / AOSP）
  3. 可选设置系统语言（需重启生效），默认保持原语言
  4. 同步 TikTok 应用内地区缓存（key_current_region）与可选应用语言
  5. 全部改动先备份，支持 --restore 回滚；备份默认不覆盖（--force-backup 可重建）
  6. --dry-run 只体检不修改；--strict 写入失败时退出 1

用法示例：
  python region_setup.py                       # 默认目标地区 VN（越南），只改时区+app 地区
  python region_setup.py --dry-run             # 只体检
  python region_setup.py --region TH           # 泰国
  python region_setup.py --region VN --locale en-US   # 同时把系统语言改成英文（需重启）
  python region_setup.py --region VN --reboot  # 改完自动重启并等待
  python region_setup.py --restore             # 回滚上一次的修改
"""

import argparse
import base64
import json
import os
import re
import sys
import time

from env_common import (LOCALE_RE, REGION_RE, TZ_RE, clean, connect,
                        require_root, validate, vpn_interfaces)

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUP_KEY = os.path.join(BASE, "region_setup_backup.json")

REGION_TZ = {
    "VN": "Asia/Ho_Chi_Minh",
    "TH": "Asia/Bangkok",
    "ID": "Asia/Jakarta",
    "MY": "Asia/Kuala_Lumpur",
    "PH": "Asia/Manila",
    "SG": "Asia/Singapore",
    "JP": "Asia/Tokyo",
    "KR": "Asia/Seoul",
    "TW": "Asia/Taipei",
    "HK": "Asia/Hong_Kong",
    "US": "America/Los_Angeles",
    "GB": "Europe/London",
    "BR": "America/Sao_Paulo",
    "MX": "America/Mexico_City",
    "IN": "Asia/Kolkata",
    "AE": "Asia/Dubai",
}


def read_profile(dev):
    """一次 shell 调用采集设备画像。"""
    s = dev.sections(r"""
echo
echo @@props@@
for k in ro.product.brand ro.product.manufacturer ro.product.model ro.product.device ro.build.version.release ro.build.version.sdk ro.product.cpu.abi ro.build.id ro.miui.ui.version.name ro.mi.os.version.name ro.build.version.emui ro.build.version.opporom ro.vivo.os.version ro.build.version.oplusrom ro.build.fingerprint persist.sys.timezone persist.sys.locale gsm.sim.state gsm.sim.operator.iso-country gsm.operator.iso-country; do echo "$k=$(getprop "$k")"; done
echo
echo @@frida@@
pgrep -f '[f]rida-server'
echo
echo @@links@@
ip link 2>/dev/null
echo
echo @@pkg@@
for p in com.zhiliaoapp.musically com.ss.android.ugc.trill; do [ -n "$(pm path "$p" 2>/dev/null)" ] && echo "$p"; done
""")
    props = {}
    for line in s.get("props", []):
        if "=" in line:
            k, v = line.split("=", 1)
            props[k] = v.strip()
    info = {
        "brand": props.get("ro.product.brand", ""),
        "manufacturer": props.get("ro.product.manufacturer", ""),
        "model": props.get("ro.product.model", ""),
        "device": props.get("ro.product.device", ""),
        "android": props.get("ro.build.version.release", ""),
        "sdk": props.get("ro.build.version.sdk", ""),
        "abi": props.get("ro.product.cpu.abi", ""),
        "build_id": props.get("ro.build.id", ""),
        "miui": props.get("ro.miui.ui.version.name", ""),
        "hyperos": props.get("ro.mi.os.version.name", ""),
        "emui": props.get("ro.build.version.emui", ""),
        "coloros": props.get("ro.build.version.opporom", ""),
        "originos": props.get("ro.vivo.os.version", ""),
        "oneplus": props.get("ro.build.version.oplusrom", ""),
        "fingerprint": props.get("ro.build.fingerprint", ""),
        "timezone": props.get("persist.sys.timezone", ""),
        "locale": props.get("persist.sys.locale", ""),
        "sim_state": props.get("gsm.sim.state", ""),
        "sim_iso": props.get("gsm.sim.operator.iso-country", ""),
        "net_iso": props.get("gsm.operator.iso-country", ""),
        "frida": bool(clean(s.get("frida", []))),
        "tun": bool(vpn_interfaces("\n".join(s.get("links", [])))),
        "pkg": (clean(s.get("pkg", [])) or [None])[0],
    }
    info["rom"] = classify_rom(info)
    info["emulator"] = is_emulator(info)
    return info


def classify_rom(i):
    if i["hyperos"]:
        return "HyperOS"
    if i["miui"]:
        return "MIUI"
    if i["emui"]:
        return "EMUI/HarmonyOS"
    if i["coloros"]:
        return "ColorOS"
    if i["oneplus"]:
        return "ColorOS/OnePlus"
    if i["originos"]:
        return "OriginOS"
    return "AOSP/其它"


def is_emulator(i):
    fp = (i["fingerprint"] + " " + i["model"] + " " + i["device"]).lower()
    marks = ["generic", "emulator", "vbox", "qemu", "sdk_gphone", "goldfish", "ranchu", "vmos", "yunceng"]
    return any(m in fp for m in marks)


def print_profile(info):
    print("=" * 56)
    print("设备画像")
    print("=" * 56)
    print("  品牌/厂商 : %s / %s" % (info["brand"], info["manufacturer"]))
    print("  型号      : %s (device=%s)" % (info["model"], info["device"]))
    print("  系统      : Android %s (API %s), %s" % (info["android"], info["sdk"], info["rom"]))
    print("  架构      : %s" % info["abi"])
    print("  指纹      : %s" % info["fingerprint"][:90])
    print("  时区/语言 : %s / %s" % (info["timezone"], info["locale"]))
    sim = info["sim_state"] or "?"
    sim_iso = info["sim_iso"] or "(空)"
    net_iso = info["net_iso"] or "(空)"
    print("  SIM 状态  : %s, sim_iso=%s, net_iso=%s" % (sim, sim_iso, net_iso))
    print("  VPN       : %s" % ("tun/ppp/wg 接口存在" if info["tun"] else "未检测到 VPN 接口"))
    print("  frida     : %s" % ("运行中" if info["frida"] else "未运行"))
    print("  TikTok    : %s" % (info["pkg"] or "未安装"))
    if info["emulator"]:
        print("  [!] 命中模拟器特征，风控风险极高，不建议作为真机环境")
    if not (info["sim_state"] or "").startswith("READY"):
        print("  [!] SIM 未就绪/未插卡：sys_region 可能回退到系统 locale 的区域码")
    if not info["tun"]:
        print("  [!!] 未检测到 UP 的 VPN 接口（tun/ppp/wg）：出口 IP 不是目标地区，")
        print("       地区一致性已破坏！请先启动代理软件（如 Clash）并连接目标节点。")
    print()


def rom_notes(info):
    """按机型给出适配提示。"""
    notes = []
    if info["rom"] == "MIUI" or info["rom"] == "HyperOS":
        notes.append("MIUI/HyperOS：自动时区开关位于 设置→更多设置→日期和时间；"
                     "语言修改需重启系统，MIUI 可能重排 system_locales，脚本已同时写 persist 属性。")
    elif info["rom"] == "EMUI/HarmonyOS":
        notes.append("EMUI/HarmonyOS：时区由 设置→系统和更新→日期和时间 管理；"
                     "部分版本需在开发者选项关闭“自动设置时间”后再改。")
    elif info["rom"] in ("ColorOS", "ColorOS/OnePlus"):
        notes.append("ColorOS：设置→系统设置→日期和时间；语言修改后建议整机重启。")
    elif info["rom"] == "OriginOS":
        notes.append("OriginOS：设置→系统管理→日期和时间；语言属性以 persist.sys.locale 为准。")
    else:
        notes.append("AOSP 类系统：标准 settings/getprop 方式。")
    notes.append("所有机型统一动作：关闭 auto_time_zone → 写 persist.sys.timezone → 同步 global time_zone。")
    return notes


def snapshot(dev, info, force=False):
    """备份当前状态到本地 JSON（用于 --restore）。默认不覆盖已有备份。"""
    if os.path.exists(BACKUP_KEY) and not force:
        old = None
        try:
            old = json.load(open(BACKUP_KEY, encoding="utf-8"))
        except Exception:
            print("[备份] 备份文件损坏，将重新写入")
        if old is not None:
            print("[备份] 已存在备份（%s，设备 %s），不覆盖：%s"
                  % (old.get("time", "?"), (old.get("device") or {}).get("model", "?"), BACKUP_KEY))
            if old.get("serial") and dev.serial and old["serial"] != dev.serial:
                raise SystemExit("备份来自另一台设备（serial=%s），当前 serial=%s；"
                                 "请使用 --force-backup 或手动删除 %s"
                                 % (old["serial"], dev.serial, BACKUP_KEY))
            print("  如需重新备份，请使用 --force-backup 或手动删除该文件")
            return old
    elif force and os.path.exists(BACKUP_KEY):
        print("[备份] --force-backup：覆盖已有备份")

    tt_xml = None
    if info["pkg"]:
        path = "/data/user/0/%s/shared_prefs/key_language_sp_key.xml" % info["pkg"]
        tt_xml = dev.shell("cat %s 2>/dev/null" % path)
    data = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "serial": dev.serial,
        "device": {"model": info["model"], "rom": info["rom"]},
        "timezone": info["timezone"],
        "locale": info["locale"],
        "system_locales": dev.shell("settings get system system_locales"),
        "auto_time_zone": dev.shell("settings get global auto_time_zone"),
        "pkg": info["pkg"],
        "tt_prefs_path": ("/data/user/0/%s/shared_prefs/key_language_sp_key.xml" % info["pkg"]) if info["pkg"] else None,
        "tt_prefs_content": tt_xml,
    }
    with open(BACKUP_KEY, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print("[备份] 当前状态已写入 %s" % BACKUP_KEY)
    return data


def set_timezone(dev, tz, dry):
    print("[时区] 目标 %s" % tz)
    auto = dev.shell("settings get global auto_time_zone").strip()
    persist = dev.shell("getprop persist.sys.timezone").strip()
    global_tz = dev.shell("settings get global time_zone").strip()
    steps = []
    if auto != "0":
        steps.append("settings put global auto_time_zone 0")
    if persist != tz:
        steps.append("setprop persist.sys.timezone %s" % tz)
    if global_tz != tz:
        steps.append("settings put global time_zone %s" % tz)
    if not steps:
        print("  已符合（auto_time_zone=0, timezone=%s），跳过" % tz)
        return True
    if dry:
        for cmd in steps:
            print("  (dry-run) 将执行: %s" % cmd)
        return True
    for cmd in steps:
        dev.shell(cmd)
    now_tz = dev.shell("getprop persist.sys.timezone").strip()
    now_auto = dev.shell("settings get global auto_time_zone").strip()
    now_global = dev.shell("settings get global time_zone").strip()
    print("  验证: persist.sys.timezone = %s, auto_time_zone = %s, global = %s"
          % (now_tz, now_auto, now_global))
    if now_tz != tz or now_auto != "0" or now_global != tz:
        print("  [!] 时区未完全生效，部分 ROM 需要重启或手动在设置中关闭自动时区")
        return False
    return True


def set_locale(dev, locale, dry):
    print("[语言] 目标 %s（需重启生效）" % locale)
    persist = dev.shell("getprop persist.sys.locale").strip()
    system = dev.shell("settings get system system_locales").strip()
    sys_list = [x for x in re.split(r"[,\s]+", system) if x]
    if persist == locale and locale in sys_list:
        print("  已是 %s，跳过" % locale)
        return True
    steps = []
    if locale not in sys_list:
        steps.append("settings put system system_locales %s" % locale)
    if persist != locale:
        steps.append("setprop persist.sys.locale %s" % locale)
    if dry:
        for cmd in steps:
            print("  (dry-run) 将执行: %s" % cmd)
        return True
    for cmd in steps:
        dev.shell(cmd)
    now = dev.shell("getprop persist.sys.locale").strip()
    sys_now = dev.shell("settings get system system_locales").strip()
    print("  验证: persist.sys.locale = %s, system_locales = %s（重启后生效）" % (now, sys_now))
    if now != locale:
        print("  FAIL: persist.sys.locale 未生效")
        return False
    if locale not in [x for x in re.split(r"[,\s]+", sys_now) if x]:
        print("  [!] system_locales 暂未包含 %s，以 persist 为准，重启后确认" % locale)
    return True


def write_remote_file(dev, path, content):
    """通过 base64 写入设备文件，保留原 owner。"""
    b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")
    tmp = path + ".rs_tmp"
    dev.shell("echo %s | base64 -d > %s" % (b64, tmp))
    dev.shell("chown $(stat -c %%u:%%g %s) %s" % (path, tmp))
    dev.shell("chmod 600 %s" % tmp)
    dev.shell("mv %s %s" % (tmp, path))


def wait_pid_gone(dev, pkg, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if not dev.shell("pidof %s" % pkg).strip():
            return True
        time.sleep(0.2)
    return False


def _xml_value(text, key):
    m = re.search(r'<string name="%s">([^<]*)</string>' % re.escape(key), text or "")
    return m.group(1) if m else None


def _set_xml_key(text, key, value):
    pat = r'<string name="%s">[^<]*</string>' % re.escape(key)
    if re.search(pat, text):
        return re.sub(pat, '<string name="%s">%s</string>' % (key, value), text)
    line = '<string name="%s">%s</string>' % (key, value)
    if re.search(r"<map[^>]*>", text):
        return re.sub(r"(<map[^>]*>)", r"\1\n    " + line.replace("\\", "\\\\"), text, count=1)
    return text


def update_tiktok(dev, pkg, region, app_language, dry):
    path = "/data/user/0/%s/shared_prefs/key_language_sp_key.xml" % pkg
    cur = dev.shell("cat %s 2>/dev/null" % path)
    print("[TikTok] 缓存文件: %s" % path)
    if not cur:
        print("  未找到缓存（TikTok 可能从未启动），跳过")
        return "missing"
    lang_key = re.split(r"[-_]", app_language)[0] if app_language else None
    new = _set_xml_key(cur, "key_current_region", region)
    if app_language:
        new = _set_xml_key(new, "key_current_locale", app_language)
        new = _set_xml_key(new, "pref_language_key", lang_key)
    if _xml_value(new, "key_current_region") != region:
        print("  FAIL: 缓存结构异常，无法写入 key_current_region")
        return "fail"
    if app_language and (_xml_value(new, "key_current_locale") != app_language
                        or _xml_value(new, "pref_language_key") != lang_key):
        print("  FAIL: 缓存结构异常，无法写入语言键")
        return "fail"
    if new == cur:
        print("  缓存已是目标值（region=%s%s），跳过" % (region, (", locale=" + app_language) if app_language else ""))
        return "skip"
    if dry:
        print("  (dry-run) 将写入: key_current_region=%s%s"
              % (region, (", app_language=" + app_language) if app_language else ""))
        return "dry"
    dev.shell("am force-stop %s" % pkg)
    if not wait_pid_gone(dev, pkg):
        print("  [!] 进程仍未退出，写入可能被 App 回写覆盖")
    write_remote_file(dev, path, new)
    check = dev.shell("cat %s 2>/dev/null" % path)
    ok = _xml_value(check, "key_current_region") == region
    if app_language:
        ok = (ok and _xml_value(check, "key_current_locale") == app_language
              and _xml_value(check, "pref_language_key") == lang_key)
    print("  已写入: key_current_region=%s%s" % (region, (", app_language=" + app_language) if app_language else ""))
    print("  说明: 地区最终以服务端（IP + device_id）判定为准，本项为辅助信号")
    if not ok:
        print("  FAIL: 写入后校验不一致")
        return "fail"
    return "ok"


def read_tt_region(dev, pkg):
    """读 TikTok 内部当前地区判定缓存。"""
    app = "/data/user/0/%s/shared_prefs/aweme-app.xml" % pkg
    txt = dev.shell("cat %s 2>/dev/null" % app)
    vals = {}
    for k in ("user_residence", "user_current_region"):
        m = re.search(r'name="%s">([^<]*)<' % k, txt)
        if m:
            vals[k] = m.group(1)
    store = dev.shell("cat /data/user/0/%s/shared_prefs/ttnet_store_region.xml 2>/dev/null" % pkg)
    m = re.search(r'name="store_region">([^<]*)<', store)
    if m:
        vals["store_region"] = m.group(1)
    return vals


def do_restore(dev, dry=False):
    if not os.path.exists(BACKUP_KEY):
        raise SystemExit("未找到备份文件 %s" % BACKUP_KEY)
    data = json.load(open(BACKUP_KEY, encoding="utf-8"))
    print("[回滚] 备份时间 %s，设备 %s%s"
          % (data["time"], data["device"]["model"], " [DRY-RUN]" if dry else ""))
    steps = []
    locale_changed = False

    if data.get("auto_time_zone") is not None:
        cur = dev.shell("settings get global auto_time_zone").strip()
        if cur != str(data["auto_time_zone"]):
            steps.append(("自动时区恢复为 %s" % data["auto_time_zone"],
                          "settings put global auto_time_zone %s" % data["auto_time_zone"]))
    if data.get("timezone"):
        tz = data["timezone"]
        if dev.shell("getprop persist.sys.timezone").strip() != tz:
            steps.append(("时区恢复为 %s" % tz, "setprop persist.sys.timezone %s" % tz))
        if dev.shell("settings get global time_zone").strip() != tz:
            steps.append(("全局时区恢复为 %s" % tz, "settings put global time_zone %s" % tz))
    if data.get("locale"):
        loc = data["locale"]
        if dev.shell("getprop persist.sys.locale").strip() != loc:
            steps.append(("语言恢复为 %s（重启生效）" % loc, "setprop persist.sys.locale %s" % loc))
            locale_changed = True
    if data.get("system_locales") and data["system_locales"] not in ("null", ""):
        sl = data["system_locales"]
        if dev.shell("settings get system system_locales").strip() != sl:
            steps.append(("system_locales 恢复为 %s" % sl, "settings put system system_locales %s" % sl))

    prefs = None
    if data.get("pkg") and data.get("tt_prefs_content"):
        cur = dev.shell("cat %s 2>/dev/null" % data["tt_prefs_path"]).strip()
        if cur != data["tt_prefs_content"].strip():
            prefs = data

    if not steps and not prefs:
        print("  当前状态与备份一致，跳过")
        return True
    ok = True
    for label, cmd in steps:
        if dry:
            print("  (dry-run) 将执行: %s" % cmd)
        else:
            dev.shell(cmd)
            print("  " + label)
    if prefs:
        if dry:
            print("  (dry-run) 将恢复 TikTok 语言缓存 %s" % prefs["tt_prefs_path"])
        else:
            dev.shell("am force-stop %s" % prefs["pkg"])
            wait_pid_gone(dev, prefs["pkg"])
            write_remote_file(dev, prefs["tt_prefs_path"], prefs["tt_prefs_content"])
            restored = dev.shell("cat %s 2>/dev/null" % prefs["tt_prefs_path"]).strip()
            if restored == prefs["tt_prefs_content"].strip():
                print("  TikTok 语言缓存已恢复")
            else:
                print("  FAIL: TikTok 语言缓存写入后校验不一致")
                ok = False
    if dry:
        print("  (dry-run) 未修改设备")
        return True
    if data.get("timezone"):
        if dev.shell("getprop persist.sys.timezone").strip() != data["timezone"]:
            ok = False
    print("  回滚完成" + ("，建议重启系统" if locale_changed else ""))
    return ok


def reboot_and_wait(dev, timeout=180):
    print("[重启] 等待设备重启完成 ...")
    dev.adb("reboot")
    time.sleep(10)
    t0 = time.time()
    while time.time() - t0 < timeout:
        out = dev.adb("shell", "getprop sys.boot_completed", timeout=20)
        if out.strip() == "1":
            print("  设备已启动（%.0fs）" % (time.time() - t0))
            return True
        time.sleep(5)
    print("  [!] 等待超时，请手动检查设备")
    return False


def main():
    ap = argparse.ArgumentParser(description="TikTok 地区一致性快速设置")
    ap.add_argument("--region", default="VN", help="目标地区 ISO 码，默认 VN（越南）")
    ap.add_argument("--timezone", default=None, help="直接指定 IANA 时区（覆盖地区表）")
    ap.add_argument("--locale", default=None, help="系统语言（如 en-US / vi-VN），默认不改")
    ap.add_argument("--app-language", default=None, help="TikTok 应用语言（如 en / zh-Hans），默认不改")
    ap.add_argument("--app-region", default=None, help="TikTok 应用地区，默认与 --region 相同")
    ap.add_argument("--reboot", action="store_true", help="修改后自动重启并等待")
    ap.add_argument("--restore", action="store_true", help="回滚上一次修改")
    ap.add_argument("--force-backup", action="store_true", help="覆盖已有备份文件")
    ap.add_argument("--dry-run", action="store_true", help="只体检不修改")
    ap.add_argument("--strict", action="store_true", help="写入失败时退出码 1")
    ap.add_argument("--serial", default=None, help="多设备时指定 adb serial")
    args = ap.parse_args()

    if args.locale:
        args.locale = args.locale.replace("_", "-")
    if args.app_language:
        args.app_language = args.app_language.replace("_", "-")
    validate(args.region.upper(), REGION_RE, "地区")
    if args.timezone:
        validate(args.timezone, TZ_RE, "时区")
    if args.locale:
        validate(args.locale, LOCALE_RE, "系统语言")
    if args.app_language:
        validate(args.app_language, LOCALE_RE, "应用语言")
    if args.app_region:
        validate(args.app_region.upper(), REGION_RE, "应用地区")

    dev = connect(args.serial)
    require_root(dev)

    if args.restore:
        ok = do_restore(dev, args.dry_run)
        if args.strict and not ok:
            sys.exit(1)
        return

    info = read_profile(dev)
    print_profile(info)
    print("机型适配提示：")
    for n in rom_notes(info):
        print("  - " + n)
    print()

    tz = args.timezone or REGION_TZ.get(args.region.upper())
    if not tz:
        raise SystemExit("未知地区 %s，请用 --timezone 指定 IANA 时区（可选：%s）"
                         % (args.region, ", ".join(sorted(REGION_TZ))))
    validate(tz, TZ_RE, "时区")
    app_region = (args.app_region or args.region).upper()

    if not args.dry_run:
        snapshot(dev, info, force=args.force_backup)
    ok_tz = set_timezone(dev, tz, args.dry_run)
    ok_loc = set_locale(dev, args.locale, args.dry_run) if args.locale else True
    status = "missing"
    if info["pkg"]:
        status = update_tiktok(dev, info["pkg"], app_region, args.app_language, args.dry_run)
        vals = read_tt_region(dev, info["pkg"])
        if vals:
            print("[TikTok] 当前内部判定: " + ", ".join("%s=%s" % (k, v) for k, v in vals.items()))
    else:
        print("[TikTok] 未安装，跳过地区缓存")
    print()
    print("完成。语言修改需重启生效；TikTok 需冷启动后重新读取缓存。")
    if args.reboot and not args.dry_run:
        reboot_and_wait(dev)
    elif args.locale and not args.dry_run:
        print("提示：已修改系统语言，执行 --reboot 可自动重启生效。")

    if args.strict and (not ok_tz or not ok_loc or status == "fail"):
        sys.exit(1)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    main()
