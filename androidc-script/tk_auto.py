#!/usr/bin/env python3
"""用 uiautomator2 自动浏览 TikTok 视频流（越南市场定向互动）。

默认行为：
  - 按越南时间活跃时段运行（默认 11:30-13:30、19:00-23:00，UTC+7）
  - 每轮刷 20-40 分钟，然后随机休息 15-45 分钟，循环往复
  - 随机停留：部分视频尽量看完，部分只看一段
  - 越南语视频选择性点赞，并按评论区氛围发表相近的越南语评论
  - 直播用快速上滑划过，不点进去；广告快速划走

示例：
    python tk_auto.py                       # 按作息定时运行，Ctrl+C 退出
    python tk_auto.py --ignore-schedule     # 忽略时段，立即运行
    python tk_auto.py --sessions 2          # 只跑 2 轮
    python tk_auto.py --minutes 5 --ignore-schedule   # 固定每轮 5 分钟（测试用）
    python tk_auto.py --dry-run             # 演练：不点赞、不发评论
    python tk_auto.py --dump-ui
"""

from __future__ import annotations

import argparse
import random
import re
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

# uiautomator2 为运行期依赖（pip install -r requirements.txt）；当前解释器未安装时仅影响检查器
import uiautomator2 as u2  # type: ignore[import-not-found]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

TIKTOK_PACKAGE = "com.zhiliaoapp.musically"
DEFAULT_SERIAL = "bbd7e21"

VN_TZ = timezone(timedelta(hours=7))
DEFAULT_WINDOWS = "11:30-13:30,19:00-23:00"

POPUP_TEXTS = (
    "Not now",
    "Later",
    "Got it",
    "Allow",
    "Skip",
    "以后再说",
    "暂不",
    "知道了",
    "允许",
    "跳过",
)

VI_CHARS = set(
    "ăâđêôơưĂÂĐÊÔƠƯ"
    "áàảãạắằẳẵặấầẩẫậéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ"
    "ÁÀẢÃẠẮẰẲẴẶẤẦẨẪẬÉÈẺẼẸẾỀỂỄỆÍÌỈĨỊÓÒỎÕỌỐỒỔỖỘỚỜỞỠỢÚÙỦŨỤỨỪỬỮỰÝỲỶỸỴ"
)

VI_WORDS = {
    "và", "của", "là", "có", "không", "được", "người", "mình", "bạn", "tôi",
    "em", "anh", "chị", "này", "đó", "những", "cái", "con", "một", "cho",
    "với", "để", "khi", "rồi", "nha", "nhé", "quá", "lắm", "luôn", "đẹp",
    "xinh", "yêu", "thích", "vui", "buồn", "cười", "hài", "nhạc", "bài",
    "hát", "ăn", "uống", "món", "nấu", "lịch", "cảnh", "trời", "mưa",
    "nắng", "sáng", "tối", "hôm", "nay", "mai", "chúc", "mừng", "cảm",
    "ơn", "xem", "video", "hay", "dễ", "thương", "ngon", "mặc", "đồ",
    "tóc", "mèo", "chó", "thì", "mà", "đã", "đang", "sẽ", "rất", "hơn",
    "cũng", "như", "tại", "vì", "nếu", "sau", "trước", "lên", "xuống",
}

VI_STRONG_SURNAMES = {
    "nguyen", "tran", "pham", "huynh", "phan", "vuong", "dang", "dinh",
    "doan", "quach", "trinh", "luu", "truong", "hoang", "ton", "thai",
    "mai", "ngo", "duong", "bui", "cao", "chu", "lam", "ly", "ta", "vu",
}

VI_NAME_TOKENS = {
    "le", "thi", "van", "anh", "linh", "trang", "huong", "thao", "ngoc",
    "lan", "huyen", "thu", "ha", "vy", "nhi", "tram", "yen", "quynh",
    "nhung", "hanh", "phuong", "thuy", "hang", "diep", "dao", "tien",
    "kim", "phuc", "duc", "minh", "quan", "khanh", "long", "nam", "son",
    "tuan", "hung", "hieu", "thanh", "bao", "khoa", "phat", "loc", "tai",
    "dat", "duy", "huy", "viet", "tung", "cuong", "nga", "hoa", "hong",
    "loan", "xuan", "bao", "ngan", "tu", "my", "tuyet", "bich", "chau",
}

VI_HASHTAGS = (
    "#xuhuong", "#xuhuongtiktok", "#vietnam", "#vietnamtravel", "#dalat",
    "#hanoi", "#saigon", "#monngon", "#anuong", "#lamdep", "#thoitrang",
    "#nhacviet", "#tiktokvietnam", "#nguoiviet", "#reviewdalat", "#bientau",
    "#cangio", "#phuquoc", "#danang", "#hoian", "#sapa", "#mientay",
)

VI_PLACES = (
    "việt nam", "viet nam", "vietnam", "sài gòn", "sai gon", "hà nội",
    "ha noi", "đà lạt", "da lat", "đà nẵng", "da nang", "hải phòng",
    "hai phong", "cần thơ", "can tho", "nha trang", "phú quốc", "phu quoc",
    "vũng tàu", "vung tau", "hạ long", "ha long", "huế", "hue",
)

TOPICS = {
    "beauty": ("makeup", "trang điểm", "mỹ phẩm", "son môi", "skincare",
               "dưỡng da", "tóc", "outfit", "thời trang", "mix đồ"),
    "food": ("ăn", "món", "nấu", "bếp", "phở", "bánh", "cà phê", "trà sữa",
             "ngon", "quán ăn", "thực đơn", "nước chấm"),
    "funny": ("hài", "cười", "troll", "giật mình", "vui nhộn", "hài hước"),
    "music": ("nhạc", "hát", "bài hát", "cover", "vũ đạo", "dance", "nhảy",
              "remix"),
    "travel": ("du lịch", "cảnh đẹp", "biển", "núi", "phố cổ", "thiên nhiên",
               "đà lạt", "hà nội", "sài gòn"),
    "pet": ("mèo", "chó", "cute", "dễ thương", "em bé", "baby", "thú cưng"),
    "tips": ("mẹo", "hướng dẫn", "cách", "dạy", "học", "tiếng anh",
             "kinh nghiệm"),
    "sport": ("gym", "tập luyện", "thể thao", "bóng đá", "cầu lông", "chạy bộ"),
}

COMMENT_TEMPLATES = {
    "question": ("Ai biết đây ở đâu không ạ?", "Cho mình xin địa chỉ với ạ",
                 "Ai chỉ mình cách làm với ạ?"),
    "request": ("Cho mình xin với ạ", "Ai có bản gốc cho mình xin với"),
    "tech": ("Mình cũng bị vậy", "Fix sao vậy ạ?"),
    "praise": ("Đẹp quá", "Quá xinh luôn", "Cưng thật sự"),
    "funny": ("Cười xỉu luôn", "Hài thật sự", "Vui quá trời"),
    "agree": ("Chuẩn luôn", "Đúng thật", "Hay quá"),
    "sad": ("Thương quá", "Đừng buồn nha"),
    "surprise": ("Không thể tin luôn", "Bất ngờ thật"),
    "desire": ("Muốn thử quá", "Thèm ghê"),
}

TOPIC_COMMENTS = {
    "beauty": ("Đẹp quá chị ơi", "Xinh quá trời"),
    "food": ("Nhìn ngon quá trời", "Thèm quá"),
    "funny": ("Cười xỉu luôn", "Hài thật sự"),
    "music": ("Hay quá", "Nghe cuốn thật"),
    "travel": ("Cảnh đẹp quá, muốn đi liền", "Đẹp quá trời"),
    "pet": ("Cưng xỉu", "Dễ thương quá"),
    "tips": ("Hữu ích quá, cảm ơn bạn", "Mẹo hay quá"),
    "sport": ("Đỉnh thật sự", "Quá khỏe"),
}

BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


class CaptchaDetected(Exception):
    pass


CAPTCHA_PATTERNS = (
    "请完成下列验证", "完成下列验证", "验证后继续", "拖动完成上方拼图",
    "滑动验证", "安全验证", "人机验证", "输入验证码", "验证码",
    "captcha", "slide to verify", "complete the verification",
    "verify you are human", "verification code",
)


def captcha_present(xml: str) -> bool:
    low = (xml or "").lower()
    return any(p.lower() in low for p in CAPTCHA_PATTERNS)


def parse_bounds(s):
    m = BOUNDS_RE.match(s or "")
    if not m:
        return None
    return tuple(int(x) for x in m.groups())


def parse_count(text: str) -> int:
    """解析 5,273 / 102.6K / 11.9万 这类计数。"""
    s = (text or "").replace(",", "").replace(" ", "").strip()
    m = re.match(r"([\d.]+)\s*([KkMm万wW千]?)", s)
    if not m:
        return 0
    try:
        num = float(m.group(1))
    except ValueError:
        return 0
    suffix = m.group(2).lower()
    mult = {"k": 1000, "m": 1000000, "万": 10000, "w": 10000, "千": 1000}.get(suffix, 1)
    return int(num * mult)


def is_vietnamese(text: str) -> bool:
    if not text:
        return False
    diacritics = sum(1 for ch in text if ch in VI_CHARS)
    words = WORD_RE.findall(text.lower())
    word_hits = sum(1 for w in words if w in VI_WORDS)
    return diacritics >= 2 or word_hits >= 2


def is_vietnamese_author(text: str) -> bool:
    """越南名字的博主：强姓氏，或两个以上常见越南名字词。"""
    low = (text or "").lower()
    if "vietnam" in low or "viet nam" in low or "việt nam" in low:
        return True
    tokens = WORD_RE.findall(low)
    if any(t in VI_STRONG_SURNAMES for t in tokens):
        return True
    return sum(1 for t in tokens if t in VI_NAME_TOKENS) >= 2


def topics_of(text: str) -> set:
    low = (text or "").lower()
    return {name for name, kws in TOPICS.items() if any(k in low for k in kws)}


@dataclass
class FeedItem:
    caption: str = ""
    title: str = ""
    comment_count: int = 0
    like_count: int = 0
    liked: bool = False
    is_live: bool = False
    is_ad: bool = False
    is_photo: bool = False


LIKE_TOPIC_BOOST = {
    "funny": 0.20,
    "food": 0.18,
    "beauty": 0.18,
    "pet": 0.18,
    "music": 0.15,
    "travel": 0.10,
    "sport": 0.10,
    "tips": 0.08,
}


def like_probability(item: FeedItem, args) -> float:
    p = max(0.0, min(1.0, args.like_rate))
    for topic in topics_of(item.caption + " " + item.title):
        p += LIKE_TOPIC_BOOST.get(topic, 0.0)
    likes = item.like_count
    if likes >= 1000000:
        p += 0.03
    elif likes >= 100000:
        p += 0.06
    elif likes >= 10000:
        p += 0.10
    elif likes >= 1000:
        p += 0.12
    elif likes >= 100:
        p += 0.05
    else:
        p -= 0.10
    return max(0.05, min(args.like_cap, p))


def is_vietnamese_item(item: FeedItem) -> bool:
    text = (item.caption or "") + " " + (item.title or "")
    if is_vietnamese(text):
        return True
    low = text.lower()
    if any(h in low for h in VI_HASHTAGS):
        return True
    if any(p in low for p in VI_PLACES):
        return True
    return is_vietnamese_author(item.title)


@dataclass
class Stats:
    videos: int = 0
    vietnamese: int = 0
    ads: int = 0
    lives: int = 0
    likes: int = 0
    comments: int = 0
    photos: int = 0
    details: int = 0
    shares: int = 0
    watch_seconds: float = 0.0
    used_comments: set = field(default_factory=set)


def merge_stats(total: Stats, part: Stats) -> None:
    total.videos += part.videos
    total.vietnamese += part.vietnamese
    total.ads += part.ads
    total.lives += part.lives
    total.likes += part.likes
    total.comments += part.comments
    total.photos += part.photos
    total.details += part.details
    total.shares += part.shares
    total.watch_seconds += part.watch_seconds
    total.used_comments |= part.used_comments


def parse_feed(xml: str) -> FeedItem:
    item = FeedItem()
    root = ET.fromstring(xml)
    plain_titles = []
    for n in root.iter("node"):
        t = (n.get("text") or "").strip()
        desc = (n.get("content-desc") or "").strip()
        rid = (n.get("resource-id") or "").split("/")[-1]

        if rid == "desc" and t and not item.caption:
            item.caption = t
        if rid == "title" and t:
            if t.startswith("@") and not item.title:
                item.title = t
            else:
                plain_titles.append(t)
        if rid == "tv_label" and t in ("照片", "Photo", "Photos"):
            item.is_photo = True
        if rid == "long_press_layout" and desc == "直播":
            item.is_live = True
        if t in ("直播中", "直播商店", "点击进入直播间") or desc == "点击进入直播间":
            item.is_live = True
        if t == "赞助" or "广告音乐" in t or "广告音乐" in desc:
            item.is_ad = True
        if rid == "g8m" and "点赞" in desc:
            item.liked = "取消" in desc
        if rid == "g8b":
            count = parse_count(t)
            if count:
                item.like_count = count
        if rid == "eq2" and desc:
            m = re.search(r"([\d,\.]+)\s*条评论", desc)
            if m:
                item.comment_count = int(re.sub(r"[^\d]", "", m.group(1)) or 0)
        if t.lower().startswith("sponsored"):
            item.is_ad = True

    if not item.caption and plain_titles:
        item.caption = max(plain_titles, key=len)
    if item.caption.lower().startswith("sponsored"):
        item.is_ad = True
    return item


@dataclass
class CommentItem:
    text: str
    bounds: tuple
    reply_bounds: tuple | None = None


def extract_comments(xml: str):
    root = ET.fromstring(xml)
    comments = []
    reply_buttons = []
    for n in root.iter("node"):
        rid = (n.get("resource-id") or "").split("/")[-1]
        t = (n.get("text") or "").strip()
        b = parse_bounds(n.get("bounds"))
        if not b:
            continue
        if rid == "f62" and t:
            comments.append((t, b))
        elif rid == "eny":
            reply_buttons.append(b)

    out = []
    for t, b in comments:
        cy = (b[1] + b[3]) // 2
        best, best_dist = None, 10 ** 9
        for rb in reply_buttons:
            ry = (rb[1] + rb[3]) // 2
            dist = abs(ry - cy)
            if dist < best_dist:
                best, best_dist = rb, dist
        out.append(CommentItem(t, b, best if best_dist < 200 else None))
    return out


def comment_category(text: str) -> str:
    low = text.lower()
    if "?" in text or any(w in low for w in ("sao", "ở đâu", "bao nhiêu", "thế nào", "là gì")):
        return "question"
    if any(w in low for w in ("xin bản gốc", "cho xin", "xin link", "xin ảnh", "bản gốc")):
        return "request"
    if any(w in low for w in ("bị lỗi", "không được", "ko được", "ko để", "không đăng", "bị như này")):
        return "tech"
    if any(w in low for w in ("huhu", "buồn", "khóc", "tiếc", "tội")):
        return "sad"
    if any(w in low for w in ("trời ơi", "wow", "không thể tin", "bất ngờ")):
        return "surprise"
    if any(w in low for w in ("muốn thử", "muốn ăn", "thèm", "ước gì")):
        return "desire"
    if any(w in low for w in ("đẹp", "xinh", "dễ thương", "cute", "yêu", "giỏi", "đỉnh",
                              "tuyệt vời", "nghệ", "cưng", "mê")):
        return "praise"
    if any(w in low for w in ("cười", "hài", "vui", "hehe", "haha", "buồn cười",
                              "hihi", "kaka", "kk", "=))", "😂", "🤣", "😆")):
        return "funny"
    if any(w in low for w in ("đúng", "chuẩn", "đồng ý", "thích", "hay quá", "quá hay")):
        return "agree"
    return "default"


def looks_like_spam(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in ("http", "www.", "zalo", "telegram", "inbox", "ib ", "follow", "sub ", "@"))


def connect(serial: str):
    d = u2.connect(serial)
    d.implicitly_wait(5.0)
    return d


def set_screen_timeout(d, enabled: bool):
    if not enabled:
        return None
    try:
        old = d.shell("settings get system screen_off_timeout").output.strip()
        d.shell("settings put system screen_off_timeout 1800000")
        return old
    except Exception:
        return None


def restore_screen_timeout(d, old) -> None:
    if old and old.isdigit():
        try:
            d.shell(f"settings put system screen_off_timeout {old}")
        except Exception:
            pass


def wake(d) -> None:
    try:
        if not d.info.get("screenOn", True):
            d.screen_on()
            d.unlock()
    except Exception:
        pass


def launch_tiktok(d, rng) -> None:
    if d.app_current().get("package") == TIKTOK_PACKAGE:
        return
    log("启动 TikTok ...")
    d.app_start(TIKTOK_PACKAGE)
    deadline = time.time() + 25
    while time.time() < deadline:
        if d.app_current().get("package") == TIKTOK_PACKAGE:
            break
        time.sleep(0.5)
    time.sleep(rng.uniform(8, 15))


def stop_tiktok(d) -> None:
    try:
        d.app_stop(TIKTOK_PACKAGE)
        log("已关闭 TikTok 进程")
    except Exception:
        pass


def dismiss_popups(d) -> None:
    expr = "//*[" + " or ".join(f'@text="{t}"' for t in POPUP_TEXTS) + "]"
    try:
        el = d.xpath(expr).wait(timeout=0.5)
        if el:
            el.click()
            time.sleep(0.5)
    except Exception:
        pass


def open_caption_detail(d, rng) -> bool:
    """点击文案“展开”查看详情，阅读后收起。"""
    try:
        root = ET.fromstring(d.dump_hierarchy())
    except Exception:
        return False
    target = None
    for n in root.iter("node"):
        rid = (n.get("resource-id") or "").split("/")[-1]
        t = (n.get("text") or "").strip()
        if rid == "desc" and t and "展开" in t:
            target = parse_bounds(n.get("bounds"))
            break
    if not target:
        return False
    l, t, r, b = target
    try:
        time.sleep(rng.uniform(0.8, 2.5))
        d.click((l + r) // 2, (t + b) // 2)
        time.sleep(rng.uniform(2.0, 3.5))
        collapse = d(text="收起")
        if collapse.exists:
            collapse.click()
            time.sleep(rng.uniform(0.4, 0.8))
        return True
    except Exception:
        return False


def share_copy_link(d, rng) -> bool:
    """打开分享面板并点击“复制链接”。"""
    btn = d(descriptionContains="分享视频")
    if not btn.exists:
        btn = d(descriptionContains="分享")
    if not btn.exists:
        return False
    try:
        time.sleep(rng.uniform(0.8, 2.0))
        btn.click()
    except Exception:
        return False
    deadline = time.time() + 6
    while time.time() < deadline:
        link = d(text="复制链接")
        if link.exists:
            try:
                time.sleep(rng.uniform(0.5, 1.5))
                link.click()
                time.sleep(rng.uniform(1.2, 2.0))
                if d(description="底部工作表").exists:
                    d.press("back")
                    time.sleep(0.8)
                return True
            except Exception:
                return False
        time.sleep(0.4)
    try:
        d.press("back")
    except Exception:
        pass
    return False


def handle_interest_prompt(d, rng) -> bool:
    """遇到“感兴趣 / 不感兴趣”选择时随机点一个。"""
    options = []
    for txt in ("不感兴趣", "Not interested"):
        el = d(text=txt)
        if el.exists:
            options.append((el, txt))
            break
    for txt in ("感兴趣", "Interested"):
        el = d(text=txt)
        if el.exists:
            options.append((el, txt))
            break
    if not options:
        return False
    el, label = rng.choice(options)
    try:
        time.sleep(rng.uniform(1.5, 4.0))
        el.click()
        time.sleep(rng.uniform(1.0, 2.0))
        log(f"遇到兴趣选择，随机点击：{label}")
        return True
    except Exception:
        return False


def swipe_feed(d, rng) -> None:
    """快速上滑（带轻微随机抖动），统一所有视频切换手势。"""
    info = d.info
    w, h = int(info["displayWidth"]), int(info["displayHeight"])
    x1 = int(w * rng.uniform(0.42, 0.58))
    x2 = x1 + rng.randint(-18, 18)
    y1 = int(h * rng.uniform(0.72, 0.80))
    y2 = int(h * rng.uniform(0.16, 0.24))
    duration = rng.uniform(0.05, 0.12)
    try:
        d.swipe(x1, y1, x2, y2, duration=duration)
    except Exception as exc:
        if "INJECT_EVENTS" not in str(exc):
            raise
        log("输入注入被系统拦截，尝试重新开启 MIUI 安全设置")
        try:
            d.shell("su -c 'setprop persist.security.adbinput 1'")
        except Exception:
            pass
        time.sleep(0.8)
        d.swipe(x1, y1, x2, y2, duration=duration)


def swipe_photo(d, rng) -> None:
    """照片帖快速横滑（约 300px、80-150ms；adb 注入比 u2 手势更稳）。"""
    info = d.info
    w, h = int(info["displayWidth"]), int(info["displayHeight"])
    y = int(h * rng.uniform(0.45, 0.55))
    x1 = int(w * rng.uniform(0.63, 0.67))
    x2 = int(w * rng.uniform(0.35, 0.39))
    dur_ms = rng.randint(80, 150)
    try:
        d.shell(f"input swipe {x1} {y} {x2} {y} {dur_ms}")
    except Exception:
        d.swipe(x1, y, x2, y, duration=dur_ms / 1000)


def _photo_signature(d):
    try:
        img = d.screenshot(format="pillow").convert("L")
        w, h = img.size
        crop = img.crop((int(w * 0.05), int(h * 0.15), int(w * 0.78), int(h * 0.72)))
        return crop.tobytes()
    except Exception:
        return None


def _photo_changed(a, b) -> bool:
    if a is None or b is None or len(a) != len(b):
        return True
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a) > 5


def _on_feed(d) -> bool:
    try:
        xml = d.dump_hierarchy()
    except Exception:
        return True
    if "限时动态" in xml:
        return False
    return any(k in xml for k in ("首页", "推荐", "Home", "For You"))


def swipe_photo_verified(d, rng) -> bool:
    """快速横滑一张（150-220ms），截图对比确认翻页；没翻或误入其他页面则恢复。"""
    before = _photo_signature(d)
    swipe_photo(d, rng)
    time.sleep(rng.uniform(0.8, 1.3))
    if not _on_feed(d):
        log("横滑误入其他页面，返回")
        d.press("back")
        time.sleep(1.2)
        return False
    after = _photo_signature(d)
    if _photo_changed(before, after):
        return True

    info = d.info
    w, h = int(info["displayWidth"]), int(info["displayHeight"])
    y = int(h * rng.uniform(0.42, 0.58))
    x1 = int(w * rng.uniform(0.63, 0.67))
    x2 = int(w * rng.uniform(0.34, 0.38))
    try:
        d.shell(f"input swipe {x1} {y} {x2} {y} {rng.randint(80, 140)}")
    except Exception:
        d.swipe(x1, y, x2, y, duration=0.12)
    time.sleep(rng.uniform(0.8, 1.3))
    if not _on_feed(d):
        d.press("back")
        time.sleep(1.2)
        return False
    return _photo_changed(before, _photo_signature(d))


def refresh_feed(d, rng) -> None:
    """点击顶部“推荐”标签，刷新推荐流（用于疑似卡住时）。"""
    try:
        tab = d(text="推荐")
        if tab.exists:
            tab.click()
        else:
            info = d.info
            d.click(int(info["displayWidth"] * 0.57), int(info["displayHeight"] * 0.086))
    except Exception:
        pass
    time.sleep(rng.uniform(2.0, 3.0))


def in_live_room(xml: str) -> bool:
    return any(k in (xml or "") for k in ("立即加入", "说点什么", "更多直播"))


def like_video(d) -> None:
    info = d.info
    d.double_click(int(info["displayWidth"] * 0.5), int(info["displayHeight"] * 0.45))
    time.sleep(0.6)


def open_comments(d, rng) -> bool:
    btn = d(resourceId=f"{TIKTOK_PACKAGE}:id/eq2")
    if not btn.exists:
        btn = d(descriptionContains="条评论")
    if not btn.exists:
        return False
    try:
        btn.click()
    except Exception:
        return False
    deadline = time.time() + 6
    while time.time() < deadline:
        if d(className="android.widget.EditText").exists:
            time.sleep(rng.uniform(1.2, 2.0))
            return True
        try:
            xml = d.dump_hierarchy()
        except Exception:
            xml = ""
        if "限制评论" in xml or "评论功能已关闭" in xml:
            log("  该视频评论不可用（作者限制）")
            d.press("back")
            time.sleep(1.0)
            return False
        time.sleep(0.4)
    try:
        if d(resourceId=f"{TIKTOK_PACKAGE}:id/f62").exists:
            d.press("back")
            time.sleep(1.0)
    except Exception:
        pass
    return False


def close_comments(d) -> None:
    for _ in range(4):
        try:
            if not d(className="android.widget.EditText").exists:
                return
            d.press("back")
        except Exception:
            return
        time.sleep(0.8)


def collect_comment_texts(d, rng, max_rounds: int = 3):
    seen = []
    info = d.info
    w, h = int(info["displayWidth"]), int(info["displayHeight"])
    for _ in range(max_rounds):
        for c in extract_comments(d.dump_hierarchy()):
            if c.text not in seen:
                seen.append(c.text)
        if len(seen) >= 8:
            break
        d.swipe(int(w * 0.5), int(h * 0.65), int(w * 0.5), int(h * 0.39), duration=0.4)
        time.sleep(1.0)
    return seen


def summarize_comments(texts):
    buckets = {}
    for t in texts:
        cat = comment_category(t)
        if cat != "default":
            buckets[cat] = buckets.get(cat, 0) + 1
    return buckets


def pick_comment_text(rng, texts, item, used):
    buckets = summarize_comments(texts)
    candidates = []
    total_cat = sum(buckets.values())
    if buckets:
        top_cat, cnt = max(buckets.items(), key=lambda kv: kv[1])
        if cnt >= 1 and (total_cat == 1 or cnt / total_cat >= 0.34):
            candidates.extend(COMMENT_TEMPLATES.get(top_cat, ()))
    for tp in topics_of(item.caption + " " + item.title):
        candidates.extend(TOPIC_COMMENTS.get(tp, ()))
    candidates = [c for c in dict.fromkeys(candidates) if c not in used]
    return rng.choice(candidates) if candidates else None


def comment_on_video(d, rng, item, args, stats) -> bool:
    if not open_comments(d, rng):
        return False
    try:
        texts = [t for t in collect_comment_texts(d, rng) if is_vietnamese(t)]
        if len(texts) < 3:
            log("  越南语评论样本太少，跳过")
            return False
        text = pick_comment_text(rng, texts, item, stats.used_comments)
        if not text:
            log(f"  评论区没有可总结的方向（样本 {len(texts)} 条），跳过")
            return False

        el = d(className="android.widget.EditText")
        if not el.exists:
            log("  评论输入框未出现，跳过")
            return False
        el.set_text(text)
        time.sleep(0.5)
        if text not in (el.get_text() or ""):
            log("  越南语输入失败，跳过")
            el.clear_text()
            return False

        if args.dry_run:
            log(f"  [dry-run] 评论区总结：{summarize_comments(texts)}，将发表：{text!r}")
            el.clear_text()
            return True

        send = d(resourceId=f"{TIKTOK_PACKAGE}:id/d1q")
        if not send.exists:
            log("  未找到发送按钮，取消本次评论")
            el.clear_text()
            return False
        send.click()
        time.sleep(rng.uniform(2.0, 2.8))
        left = el.get_text() or ""
        if text in left:
            log("  发送后输入框未清空，判定失败")
            return False
        log(f"  已发表评论：{text!r}（样本 {len(texts)} 条，{summarize_comments(texts)}）")
        stats.used_comments.add(text)
        return True
    finally:
        close_comments(d)


def pick_watch_seconds(rng, item, args) -> float:
    vi = is_vietnamese_item(item)
    if vi and (topics_of(item.caption + " " + item.title) or rng.random() < 0.35):
        return rng.uniform(args.full_watch_min, args.full_watch_max)
    if rng.random() < 0.06:
        return rng.uniform(args.quick_watch_min, args.quick_watch_max)
    return rng.uniform(args.normal_watch_min, args.normal_watch_max)


# ---------- 越南时间作息 ----------

def parse_windows(spec: str):
    windows = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        a, b = part.split("-")
        h1, m1 = (int(x) for x in a.split(":"))
        h2, m2 = (int(x) for x in b.split(":"))
        windows.append((h1 * 60 + m1, h2 * 60 + m2))
    return windows


def now_vn() -> datetime:
    return datetime.now(VN_TZ)


def in_active_window(dt: datetime, windows) -> bool:
    minute = dt.hour * 60 + dt.minute
    return any(start <= minute < end for start, end in windows)


def next_window_start(dt: datetime, windows) -> datetime:
    minute = dt.hour * 60 + dt.minute
    todays = []
    for start, _ in windows:
        if minute < start:
            todays.append(dt.replace(hour=start // 60, minute=start % 60, second=0, microsecond=0))
    if todays:
        return min(todays)
    first = min(start for start, _ in windows)
    tomorrow = dt + timedelta(days=1)
    return tomorrow.replace(hour=first // 60, minute=first % 60, second=0, microsecond=0)


def window_end(dt: datetime, windows):
    minute = dt.hour * 60 + dt.minute
    for start, end in windows:
        if start <= minute < end:
            return dt.replace(hour=end // 60, minute=end % 60, second=0, microsecond=0)
    return None


def sleep_for(seconds: float, rng) -> None:
    end = time.time() + max(0.0, seconds)
    while True:
        left = end - time.time()
        if left <= 0:
            return
        time.sleep(min(30.0, left))


def wait_for_active(args, rng) -> None:
    while not args.ignore_schedule and not in_active_window(now_vn(), args.windows):
        nxt = next_window_start(now_vn(), args.windows)
        wait = (nxt - now_vn()).total_seconds()
        log(f"越南时间 {now_vn():%H:%M} 非活跃时段，等待到 {nxt:%H:%M}（约 {wait / 60:.0f} 分钟）")
        sleep_for(wait, rng)


# ---------- 单轮浏览 ----------

def run_session(d, rng, args, duration_sec: float, session_no: int, used_comments: set) -> Stats:
    stats = Stats()
    stats.used_comments = used_comments
    deadline = time.time() + duration_sec
    last_sig = None
    stuck_retries = 0
    consecutive_lives = 0
    i = 0

    log(f"=== 第 {session_no} 轮开始，计划 {duration_sec / 60:.1f} 分钟 ===")
    wake(d)
    launch_tiktok(d, rng)
    dismiss_popups(d)

    while time.time() < deadline and (args.videos == 0 or i < args.videos):
        i += 1
        wake(d)
        if d.app_current().get("package") != TIKTOK_PACKAGE:
            log("TikTok 不在前台，重新拉起")
            launch_tiktok(d, rng)
        dismiss_popups(d)

        try:
            xml = d.dump_hierarchy()
            if captcha_present(xml):
                log("检测到验证码/人机验证，停止操作")
                raise CaptchaDetected()
            if handle_interest_prompt(d, rng):
                continue
            if not any(k in xml for k in ("首页", "推荐", "Home", "For You")) or "限时动态" in xml:
                log("已离开视频流，返回")
                d.press("back")
                time.sleep(1.5)
                last_sig = None
                continue
            if in_live_room(xml):
                log("意外进入直播间，自动返回")
                d.press("back")
                time.sleep(2.0)
                last_sig = None
                continue
            item = parse_feed(xml)
        except CaptchaDetected:
            raise
        except Exception as exc:
            log(f"第 {i} 条界面读取失败：{exc}")
            swipe_feed(d, rng)
            time.sleep(1.0)
            continue
        stats.videos += 1

        sig = (item.title, item.caption)
        if sig != ("", "") and sig == last_sig:
            stuck_retries += 1
            if stuck_retries == 1:
                log("疑似卡住，再快速上滑一次")
                swipe_feed(d, rng)
                time.sleep(1.2)
            else:
                log("仍然卡住，刷新推荐页")
                refresh_feed(d, rng)
                stuck_retries = 0
                last_sig = None
            continue
        last_sig = sig
        stuck_retries = 0

        if item.is_live:
            stats.lives += 1
            consecutive_lives += 1
            log(f"第 {i} 条：直播（{item.title}），快速上滑跳过")
            if consecutive_lives >= 3:
                log("连续遇到直播，刷新推荐页")
                refresh_feed(d, rng)
                consecutive_lives = 0
            else:
                swipe_feed(d, rng)
            continue
        consecutive_lives = 0

        if item.is_ad:
            stats.ads += 1
            log(f"第 {i} 条：广告（{item.title}），快速划走")
            time.sleep(rng.uniform(0.4, 0.9))
            swipe_feed(d, rng)
            continue

        if item.is_photo:
            stats.photos += 1
            vi = is_vietnamese_item(item)
            n = rng.randint(2, 4)
            log(f"第 {i} 条：照片帖，横滑浏览最多 {n} 张（{item.caption[:24]!r}）")
            t0 = time.time()
            viewed = 0
            for _ in range(n):
                time.sleep(rng.uniform(2.0, 3.5))
                if swipe_photo_verified(d, rng):
                    viewed += 1
                else:
                    break
            log(f"  实际横滑翻页 {viewed} 次")
            if vi and args.like_rate > 0 and not item.liked:
                prob = like_probability(item, args)
                if rng.random() < prob:
                    if args.dry_run:
                        log(f"  [dry-run] 将点赞（赞 {item.like_count}，概率 {prob:.2f}）")
                    else:
                        like_video(d)
                        stats.likes += 1
                        log(f"  已点赞（赞 {item.like_count}，概率 {prob:.2f}）")
            stats.watch_seconds += time.time() - t0
            time.sleep(rng.uniform(1.0, 2.0))
            swipe_feed(d, rng)
            time.sleep(rng.uniform(1.0, 2.0))
            continue

        vi = is_vietnamese_item(item)
        if not vi:
            watch = pick_watch_seconds(rng, item, args)
            stats.watch_seconds += watch
            log(f"第 {i} 条：非越南内容，观看 {watch:.1f}s（{item.title} {item.caption[:20]!r}）")
            time.sleep(watch)
            if args.detail_rate > 0 and rng.random() < args.detail_rate:
                if open_caption_detail(d, rng):
                    stats.details += 1
                    log("  展开文案查看详情")
            if args.share_rate > 0 and rng.random() < args.share_rate:
                if share_copy_link(d, rng):
                    stats.shares += 1
                    log("  分享面板 → 复制链接")
            swipe_feed(d, rng)
            time.sleep(rng.uniform(1.0, 2.0))
            continue

        stats.vietnamese += 1
        watch = pick_watch_seconds(rng, item, args)
        topics = topics_of(item.caption + " " + item.title)
        if watch >= args.full_watch_min:
            mode = "完播"
        elif watch >= args.normal_watch_min:
            mode = "部分观看"
        else:
            mode = "快刷"
        log(f"第 {i} 条：越南语{'·' + '/'.join(topics) if topics else ''}，{mode} {watch:.1f}s（{item.caption[:30]!r}）")
        time.sleep(watch)
        stats.watch_seconds += watch

        if args.detail_rate > 0 and rng.random() < args.detail_rate:
            if open_caption_detail(d, rng):
                stats.details += 1
                log("  展开文案查看详情")
        if args.share_rate > 0 and rng.random() < args.share_rate:
            if share_copy_link(d, rng):
                stats.shares += 1
                log("  分享面板 → 复制链接")

        if args.like_rate > 0 and not item.liked:
            prob = like_probability(item, args)
            if rng.random() < prob:
                if args.dry_run:
                    log(f"  [dry-run] 将点赞（赞 {item.like_count}，概率 {prob:.2f}）")
                else:
                    like_video(d)
                    stats.likes += 1
                    log(f"  已点赞（赞 {item.like_count}，概率 {prob:.2f}）")

        if (
            args.comment_rate > 0
            and stats.comments < args.max_comments
            and item.comment_count >= 5
            and rng.random() < args.comment_rate
        ):
            if comment_on_video(d, rng, item, args, stats):
                stats.comments += 1
            time.sleep(rng.uniform(0.5, 1.2))

        swipe_feed(d, rng)
        time.sleep(rng.uniform(1.0, 2.5))

    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="uiautomator2 自动刷 TikTok（越南市场定向互动）")
    parser.add_argument("--serial", default=DEFAULT_SERIAL, help="设备序列号（adb devices 可见）")
    parser.add_argument("--ignore-schedule", action="store_true", help="忽略越南时段限制，立即运行")
    parser.add_argument("--active-windows", default=DEFAULT_WINDOWS, help="越南活跃时段，如 11:30-13:30,19:00-23:00")
    parser.add_argument("--sessions", type=int, default=0, help="运行几轮后停止，0 表示一直循环")
    parser.add_argument("--min-session", type=float, default=20.0, help="每轮最短分钟数")
    parser.add_argument("--max-session", type=float, default=40.0, help="每轮最长分钟数")
    parser.add_argument("--min-rest", type=float, default=15.0, help="轮间最短休息分钟数")
    parser.add_argument("--max-rest", type=float, default=45.0, help="轮间最长休息分钟数")
    parser.add_argument("--minutes", type=float, default=None, help="固定每轮分钟数（覆盖随机 20-40）")
    parser.add_argument("--videos", type=int, default=0, help="每轮最多刷多少条，0 表示不限")
    parser.add_argument("--like-rate", type=float, default=0.45, help="越南语视频点赞基础概率")
    parser.add_argument("--like-cap", type=float, default=0.9, help="点赞概率上限")
    parser.add_argument("--comment-rate", "--reply-rate", dest="comment_rate", type=float,
                        default=0.008, help="每条视频的评论概率（默认 0.8%，约 0.5%-1%）")
    parser.add_argument("--max-comments", "--max-replies", dest="max_comments", type=int,
                        default=3, help="每轮最多发表几条评论")
    parser.add_argument("--detail-rate", type=float, default=0.10, help="随机展开文案详情的概率")
    parser.add_argument("--share-rate", type=float, default=0.08, help="随机分享并复制链接的概率")
    parser.add_argument("--full-watch-min", type=float, default=30.0, help="完播型最短停留秒数")
    parser.add_argument("--full-watch-max", type=float, default=70.0, help="完播型最长停留秒数")
    parser.add_argument("--normal-watch-min", type=float, default=10.0, help="部分观看最短停留秒数")
    parser.add_argument("--normal-watch-max", type=float, default=25.0, help="部分观看最长停留秒数")
    parser.add_argument("--quick-watch-min", type=float, default=4.0, help="快刷最短停留秒数")
    parser.add_argument("--quick-watch-max", type=float, default=8.0, help="快刷最长停留秒数")
    parser.add_argument("--no-keep-awake", action="store_true", help="不修改屏幕常亮超时")
    parser.add_argument("--dry-run", action="store_true", help="不点赞、不发评论，只演练")
    parser.add_argument("--seed", type=int, default=None, help="随机种子，便于复现")
    parser.add_argument("--dump-ui", action="store_true", help="只导出当前界面层级后退出")
    parser.add_argument("--screenshot", metavar="PATH", help="只保存当前屏幕截图后退出")
    args = parser.parse_args()

    args.windows = parse_windows(args.active_windows)
    rng = random.Random(args.seed)

    log(f"连接设备 {args.serial} ...")
    try:
        d = connect(args.serial)
    except Exception as exc:
        log(f"连接失败：{exc}")
        log("请确认手机 USB 已连接、已开 USB 调试，且 adb devices 能看到设备")
        return 1

    info = d.info
    log(
        f"已连接：{info.get('productName')} "
        f"{info.get('displayWidth')}x{info.get('displayHeight')} "
        f"Android {info.get('sdkInt')}"
    )

    if args.dump_ui:
        xml = d.dump_hierarchy(pretty=True)
        out = Path(tempfile.gettempdir()) / "tk_ui_dump.xml"
        out.write_text(xml, encoding="utf-8")
        log(f"界面层级已保存到 {out}")
        return 0

    if args.screenshot:
        d.screenshot(args.screenshot)
        log(f"截图已保存到 {args.screenshot}")
        return 0

    wake(d)
    old_timeout = set_screen_timeout(d, not args.no_keep_awake)
    total = Stats()
    started = time.time()
    sessions_done = 0

    try:
        while args.sessions == 0 or sessions_done < args.sessions:
            if not args.ignore_schedule:
                if not in_active_window(now_vn(), args.windows):
                    stop_tiktok(d)
                wait_for_active(args, rng)
                end = window_end(now_vn(), args.windows)
                if end is not None and (end - now_vn()).total_seconds() < 120:
                    log("临近活跃时段结束，先进入休息")
                    sleep_for(rng.uniform(args.min_rest, args.max_rest) * 60, rng)
                    continue

            if args.minutes:
                session_secs = args.minutes * 60
            else:
                session_secs = rng.uniform(args.min_session, args.max_session) * 60
            if not args.ignore_schedule:
                end = window_end(now_vn(), args.windows)
                if end is not None:
                    session_secs = min(session_secs, (end - now_vn()).total_seconds())

            sessions_done += 1
            part = run_session(d, rng, args, session_secs, sessions_done, total.used_comments)
            merge_stats(total, part)
            log(
                f"第 {sessions_done} 轮结束：{part.videos} 条（越南语 {part.vietnamese}、"
                f"广告 {part.ads}、直播 {part.lives}、照片 {part.photos}），点赞 {part.likes}，"
                f"评论 {part.comments}，详情 {part.details}，分享 {part.shares}，"
                f"停留 {part.watch_seconds / 60:.1f} 分钟"
            )
            if args.sessions and sessions_done >= args.sessions:
                break

            stop_tiktok(d)
            rest_secs = rng.uniform(args.min_rest, args.max_rest) * 60
            log(f"休息中，约 {rest_secs / 60:.1f} 分钟")
            sleep_for(rest_secs, rng)
    except CaptchaDetected:
        log("已暂停自动化：请在手机上完成验证码后再重新运行")
    except KeyboardInterrupt:
        log("收到中断，退出")

    restore_screen_timeout(d, old_timeout)
    elapsed = time.time() - started
    suffix = "（dry-run，未实际点赞/评论）" if args.dry_run else ""
    log(
        f"累计：{sessions_done} 轮，{total.videos} 条视频（越南语 {total.vietnamese}、"
        f"广告 {total.ads}、直播 {total.lives}、照片 {total.photos}），点赞 {total.likes}，"
        f"评论 {total.comments}，详情 {total.details}，分享 {total.shares}，"
        f"视频内停留 {total.watch_seconds / 60:.1f} 分钟，总耗时 {elapsed / 60:.1f} 分钟{suffix}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
