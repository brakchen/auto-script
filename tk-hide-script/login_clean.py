#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
login_clean.py — 登录前环境清理（路线 B 最后一步）

做的事：
  1. 停止并删除 frida-server（进程 + /data/local/tmp 文件），验证端口无监听
  2. 关闭开发者选项；可选关闭 USB 调试（--disable-adb，会断开 adb）
  3. 检查 VPN tun 接口，未连接则提醒
  4. 验证 TikTok 进程视角（magisk 挂载 / 注入痕迹 = 0）
  5. 可选冷启动 TikTok（--restart-tiktok）

每一步先读现状，已完成则跳过。--strict 时任一 FAIL 退出 1。
注意：清理 frida 后如需继续分析，需重新 adb push frida-server。
"""

import argparse
import sys

from env_common import (TIKTOK_PKGS, clean, connect, find_tiktok, parse_int,
                        require_root, vpn_interfaces)


def frida_clean(d, dry):
    print("[1/5] frida 清理")
    s = d.sections(r"""
echo
echo @@procs@@
ps -A 2>/dev/null | grep -i frida | grep -v grep
echo
echo @@files@@
ls /data/local/tmp/ 2>/dev/null | grep -i frida
""")
    procs = clean(s.get("procs", []))
    files = clean(s.get("files", []))
    if not procs and not files:
        print("  已清理，跳过")
        return True
    if dry:
        print("  (dry-run) 进程: %s" % ("；".join(procs) or "无"))
        print("  (dry-run) 文件: %s" % (", ".join(files) or "无"))
        return True
    if procs:
        d.sh("killall frida-server 2>/dev/null; pkill -f frida-server 2>/dev/null; sleep 1")
        print("  已停止 frida-server 进程")
    if files:
        d.sh("rm -f /data/local/tmp/frida-server /data/local/tmp/frida-server.xz /data/local/tmp/frida-server-*")
        print("  已删除: %s" % ", ".join(files))
    left = clean(d.sh("ps -A 2>/dev/null | grep -i frida | grep -v grep"))
    if left:
        print("  验证: 仍有残留进程: %s" % "；".join(left))
        return False
    left_files = clean(d.sh("ls /data/local/tmp/ 2>/dev/null | grep -i frida"))
    if left_files:
        print("  验证: 仍有残留文件: %s" % ", ".join(left_files))
        return False
    print("  验证: 无 frida 进程与文件")
    return True


def dev_options(d, dry):
    print("[2/5] 开发者选项")
    dev_on = d.sh("settings get global development_settings_enabled").strip()
    if dev_on == "0":
        print("  开发者选项已关闭，跳过")
        return True
    if dry:
        print("  (dry-run) 将关闭 development_settings_enabled")
        return True
    d.sh("settings put global development_settings_enabled 0")
    now = d.sh("settings get global development_settings_enabled").strip()
    if now == "0":
        print("  已关闭开发者选项")
        return True
    print("  FAIL: 开发者选项仍为 %s" % (now or "?"))
    return False


def disable_adb(d, dry):
    """放在所有 adb 检查之后执行，避免提前断连。"""
    print("[adb] 关闭 USB 调试")
    adb_on = d.sh("settings get global adb_enabled").strip()
    if adb_on == "0":
        print("  USB 调试已关闭，跳过")
        return True
    if dry:
        print("  (dry-run) 将关闭 adb_enabled（adb 连接将断开）")
        return True
    # 关闭后 adbd 可能立即退出，回读可能拿不到输出；放在同一条 shell 里尽量确认
    out = d.sh("settings put global adb_enabled 0; settings get global adb_enabled")
    now = out.strip().splitlines()[-1].strip() if out else ""
    if now == "0":
        print("  已关闭 USB 调试（adb 连接将断开）")
        return True
    if now == "1":
        print("  FAIL: USB 调试仍为 1")
        return False
    print("  已执行关闭 USB 调试（adb 已断开，无法回读确认）")
    return True


def vpn_check(d):
    print("[3/5] 代理链路")
    up = vpn_interfaces(d.sh("ip link 2>/dev/null"))
    if up:
        print("  PASS: %s 已连接" % ", ".join(up))
        return True
    print("  WARN: 未检测到 UP 的 tun/ppp/wg 接口，出口 IP 不是目标地区。请先打开代理并连接节点！")
    return False


def tiktok_view(d):
    print("[4/5] TikTok 进程视角")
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
    pid = clean(s.get("pid", []))
    if not pid:
        print("  WARN: TikTok 未运行，无法验证（可 --restart-tiktok）")
        return None
    mounts = parse_int((clean(s.get("mounts", [])) or [""])[0], -1)
    maps = parse_int((clean(s.get("maps", [])) or [""])[0], -1)
    if mounts < 0 or maps < 0:
        print("  WARN: 进程视角读取失败（mounts=%s, maps=%s）" % (mounts, maps))
        return None
    print("  magisk 挂载可见: %d（应为 0）" % mounts)
    print("  注入痕迹(maps): %d（应为 0）" % maps)
    if mounts == 0 and maps == 0:
        print("  PASS")
        return True
    print("  FAIL: 仍有暴露")
    return False


def restart_tiktok(d, dry):
    print("[5/5] 冷启动 TikTok")
    pkg = find_tiktok(d)
    if not pkg:
        print("  WARN: 未找到已安装的 TikTok 包")
        return False
    if dry:
        print("  (dry-run) 将 force-stop 并重新启动 %s" % pkg)
        return True
    for p in TIKTOK_PKGS:
        d.sh("am force-stop %s" % p)
    d.sh("monkey -p %s -c android.intent.category.LAUNCHER 1" % pkg)
    print("  已冷启动 %s" % pkg)
    return True


def main():
    ap = argparse.ArgumentParser(description="登录前环境清理（路线 B）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--disable-adb", action="store_true", help="同时关闭 USB 调试（会断开 adb）")
    ap.add_argument("--restart-tiktok", action="store_true", help="清理后冷启动 TikTok")
    ap.add_argument("--skip-dev-options", action="store_true",
                    help="不关闭开发者选项（该步会连带影响 adbd，需要保留 adb 时使用）")
    ap.add_argument("--serial", default=None)
    ap.add_argument("--strict", action="store_true", help="存在 FAIL 时退出码 1")
    args = ap.parse_args()

    d = connect(args.serial)
    require_root(d)

    ok = True
    ok = frida_clean(d, args.dry_run) and ok
    if args.skip_dev_options:
        print("[2/5] 开发者选项: 已按 --skip-dev-options 跳过（保持现状）")
    else:
        ok = dev_options(d, args.dry_run) and ok
    vpn_check(d)
    view = tiktok_view(d)
    if view is False:
        ok = False
    if args.restart_tiktok:
        ok = restart_tiktok(d, args.dry_run) and ok
    else:
        print("[5/5] 冷启动 TikTok: 未指定 --restart-tiktok，跳过")
    if args.disable_adb:
        ok = disable_adb(d, args.dry_run) and ok
    print()
    print("完成。若刚关闭 USB 调试，adb 将不可用，需要时在手机上重新开启。")
    if args.strict and not ok:
        sys.exit(1)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    main()
