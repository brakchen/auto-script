#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""device-env 公共工具：adb/root shell、输入校验、批量采集、哈希与下载。"""

import hashlib
import os
import re
import shlex
import subprocess
import tempfile
import urllib.request

ADB = os.environ.get("ADB", "adb")
TIKTOK_PKGS = ["com.zhiliaoapp.musically", "com.ss.android.ugc.trill"]

PKG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
TZ_RE = re.compile(r"^[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*$")
LOCALE_RE = re.compile(r"^[A-Za-z]{2,3}([_-][A-Za-z0-9]{2,8})*$")
REGION_RE = re.compile(r"^[A-Za-z]{2}$")


class Dev:
    def __init__(self, serial=None):
        self.serial = serial

    def adb(self, *args, timeout=120):
        cmd = [ADB] + (["-s", self.serial] if self.serial else []) + list(args)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return (r.stdout or "").strip()

    def sh(self, cmd, root=True, timeout=120):
        full = "su -c " + shlex.quote(cmd) if root else cmd
        return self.adb("shell", full, timeout=timeout)

    def shell(self, cmd, root=True, timeout=120):
        return self.sh(cmd, root=root, timeout=timeout)

    def sections(self, script, timeout=120):
        """执行一个带 @@key@@ 标记的 shell 脚本，按段返回 {key: [lines]}。"""
        out = self.sh(script, timeout=timeout)
        data = {}
        cur = None
        for line in out.splitlines():
            if (line.startswith("@@") and line.endswith("@@")
                    and len(line) > 4 and line.count("@@") == 2):
                cur = line[2:-2]
                data.setdefault(cur, [])
            elif cur is not None:
                data[cur].append(line)
        return data


def connect(serial=None):
    dev = Dev(serial)
    if dev.adb("get-state") != "device":
        raise SystemExit("未找到设备（adb devices 无可用设备）")
    return dev


def require_root(dev):
    if "uid=0" not in dev.sh("id"):
        raise SystemExit("设备未授权 root（su -c 不可用）")


def find_tiktok(dev):
    for pkg in TIKTOK_PKGS:
        if dev.sh("pm path %s" % shlex.quote(pkg)):
            return pkg
    return None


def validate(value, regex, label):
    if not regex.match(value or ""):
        raise SystemExit("非法的 %s: %r" % (label, value))
    return value


def parse_int(text, default=0):
    m = re.search(r"\d+", text or "")
    return int(m.group(0)) if m else default


def clean(lines):
    return [x.strip() for x in (lines or []) if x.strip()]


def vpn_interfaces(links_text):
    """从 `ip link` 输出提取处于 UP 的 tun/ppp/wg 接口名。"""
    up = []
    for m in re.finditer(r"^\d+:\s+(tun\d*|ppp\d*|wg\d*):[^<]*<([^>]*)>",
                         links_text or "", re.M):
        if "UP" in m.group(2):
            up.append(m.group(1))
    return up


def host_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def device_sha256(dev, path):
    """设备端计算 sha256；缺少 sha256sum 时返回 None。"""
    out = dev.sh("sha256sum %s 2>/dev/null" % shlex.quote(path))
    if not out:
        return None
    return out.split()[0].strip().lower() or None


def host_download(url, dst, timeout=180):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dst, "wb") as f:
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            f.write(chunk)


def pull_to_temp(dev, remote):
    fd, tmp = tempfile.mkstemp()
    os.close(fd)
    dev.adb("pull", remote, tmp, timeout=180)
    try:
        if os.path.getsize(tmp) > 0:
            return tmp
    except OSError:
        pass
    try:
        os.remove(tmp)
    except OSError:
        pass
    return None
