"""
古着 shii の商品を毎晩1つずつフィードに自動投稿するプログラム

- products/ フォルダの写真(.jpg)を使う
- 名前の番号で商品を分ける:00a.jpg・00b.jpg → 商品「00」(写真2枚のスワイプ投稿)
- 番号の小さい商品から、まだ投稿していないものを1日1つ投稿
- 休み:第2・第4火曜 / 12月31日〜1月5日 / holidays.txt に書いた日付(ストーリーと同じ)
- 写真は投稿前に自動で4:5(上下カット)に整える(feed_ready/ に保存)
- 投稿済みの商品は feed_state.json に記録
"""

import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent
PRODUCTS_DIR = ROOT / "products"
STATE_FILE = ROOT / "feed_state.json"
READY_DIR = ROOT / "feed_ready"
HOLIDAYS_FILE = ROOT / "holidays.txt"

API = "https://graph.facebook.com/v23.0"
IG_USER_ID = "17841471087160653"   # @shii_usedclothing_yokkaichi
JST = datetime.timezone(datetime.timedelta(hours=9))

CAPTION = """size : 
着丈 cm / 身幅 cm
¥

【shii】〒510-0884　四日市市泊町4-4
*DMでのお問い合わせも可能です

#古着 #古着屋 #四日市古着 #三重古着 #shii #vintage #usedclothing"""

NAME_PATTERN = re.compile(r"(\d+)([a-zA-Z]*)$")


# ---------- 休みの判定(ストーリーと同じ) ----------

def load_extra_holidays():
    days = set()
    if HOLIDAYS_FILE.exists():
        for line in HOLIDAYS_FILE.read_text(encoding="utf-8").splitlines():
            line = line.split("#")[0].strip()
            if not line:
                continue
            try:
                days.add(datetime.date.fromisoformat(line))
            except ValueError:
                pass
    return days


def holiday_reason(d, extra):
    if d.weekday() == 1 and (d.day - 1) // 7 + 1 in (2, 4):
        return "定休日(第2・第4火曜)"
    if (d.month == 12 and d.day == 31) or (d.month == 1 and d.day <= 5):
        return "年末年始のお休み"
    if d in extra:
        return "臨時休業(holidays.txt)"
    return None


# ---------- 商品の分け方 ----------

def find_products():
    """{"00": [00a.jpg, 00b.jpg], "01": [...]} の形で返す"""
    groups = {}
    if not PRODUCTS_DIR.exists():
        return groups
    for p in PRODUCTS_DIR.iterdir():
        if p.suffix.lower() not in (".jpg", ".jpeg"):
            continue
        m = NAME_PATTERN.search(p.stem.strip())
        if not m:
            print(f"番号のないファイルはスキップ: {p.name}")
            continue
        groups.setdefault(m.group(1), []).append((m.group(2).lower(), p))
    return {k: [p for _, p in sorted(v, key=lambda x: (x[0], x[1].name))]
            for k, v in sorted(groups.items(), key=lambda kv: (int(kv[0]), kv[0]))}


# ---------- 写真を4:5に整える ----------

def prepare_photos(key, photos):
    """縦長すぎる写真は上下を、横長すぎる写真は左右をカットして、幅1080pxのJPEGにする"""
    if READY_DIR.exists():
        for old in READY_DIR.iterdir():
            old.unlink()
    READY_DIR.mkdir(exist_ok=True)
    out = []
    for i, p in enumerate(photos, 1):
        im = ImageOps.exif_transpose(Image.open(p)).convert("RGB")
        w, h = im.size
        if w / h < 0.8:            # 縦長すぎる → 上下をカットして 4:5
            nh = round(w * 5 / 4)
            top = (h - nh) // 2
            im = im.crop((0, top, w, top + nh))
        elif w / h > 1.91:         # 横長すぎる → 左右をカット
            nw = round(h * 1.91)
            left = (w - nw) // 2
            im = im.crop((left, 0, left + nw, h))
        if im.width > 1080:
            im = im.resize((1080, round(im.height * 1080 / im.width)), Image.LANCZOS)
        dest = READY_DIR / f"{key}_{i}.jpg"
        im.save(dest, "JPEG", quality=90)
        out.append(dest)
    return out


def push_ready_photos():
    """整えた写真をGitHubに上げて、そのコミットのIDを返す"""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    git("config", "user.name", "story-bot")
    git("config", "user.email", "story-bot@users.noreply.github.com")
    git("add", "-A", "feed_ready")
    if git("status", "--porcelain", "feed_ready"):
        git("commit", "-m", "feed photos ready")
        git("pull", "--rebase")
        git("push")
    return git("rev-parse", "HEAD")


# ---------- 状態 ----------

def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"posted": [], "last_posted": None}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------- Instagram API ----------

def api(method, path, params):
    url = f"{API}/{path}"
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"Instagram APIエラー ({e.code}): {body}") from None


def wait_ready(token, cid):
    for _ in range(24):
        status = api("GET", cid, {"fields": "status_code", "access_token": token}).get("status_code")
        if status == "FINISHED":
            return
        if status == "ERROR":
            raise RuntimeError("Instagram側で処理に失敗しました")
        time.sleep(5)
    raise RuntimeError("Instagram側の処理が時間内に終わりませんでした")


def _post_once(token, urls):
    if len(urls) == 1:
        cid = api("POST", f"{IG_USER_ID}/media",
                  {"image_url": urls[0], "caption": CAPTION, "access_token": token})["id"]
    else:
        children = []
        for u in urls:
            c = api("POST", f"{IG_USER_ID}/media",
                    {"image_url": u, "is_carousel_item": "true", "access_token": token})["id"]
            wait_ready(token, c)
            children.append(c)
        cid = api("POST", f"{IG_USER_ID}/media",
                  {"media_type": "CAROUSEL", "children": ",".join(children),
                   "caption": CAPTION, "access_token": token})["id"]
    wait_ready(token, cid)
    result = api("POST", f"{IG_USER_ID}/media_publish", {"creation_id": cid, "access_token": token})
    print(f"投稿しました(media id: {result.get('id')})")


def post_feed(token, urls):
    for attempt in range(1, 4):
        try:
            return _post_once(token, urls)
        except RuntimeError as e:
            print(f"{attempt}回目の投稿に失敗: {e}")
            if attempt == 3:
                raise
            print("2分待ってやり直します")
            time.sleep(120)


# ---------- メイン ----------

def main():
    token = (os.environ.get("IG_TOKEN") or "").strip()
    if not token:
        sys.exit("IG_TOKEN が設定されていません")

    force = os.environ.get("FORCE") == "true"
    today = datetime.datetime.now(JST).date()
    state = load_state()

    if not force:
        reason = holiday_reason(today, load_extra_holidays())
        if reason:
            print(f"{today} は{reason}なので投稿しません")
            return
        if state.get("last_posted") == str(today):
            print(f"{today} はもう投稿済みなのでスキップします")
            return

    products = find_products()
    waiting = [k for k in products if k not in state.get("posted", [])]
    if not waiting:
        print("投稿できる商品がありません(products に新しい写真を入れてください)")
        return

    key = waiting[0]
    photos = products[key][:10]
    print(f"今日の商品: {key}({len(photos)}枚: {', '.join(p.name for p in photos)})/ 残り{len(waiting) - 1}商品")

    ready = prepare_photos(key, photos)
    sha = push_ready_photos()
    repo = os.environ["GITHUB_REPOSITORY"]
    urls = [f"https://raw.githubusercontent.com/{repo}/{sha}/feed_ready/{p.name}" for p in ready]
    post_feed(token, urls)

    state.setdefault("posted", []).append(key)
    state["last_posted"] = str(today)
    save_state(state)


if __name__ == "__main__":
    main()
