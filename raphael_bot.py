#!/usr/bin/env python3
"""Raphael AI Telegram bot.

- text prompt              -> AI image (raphael.app, anonymous)
- /video <prompt>          -> short AI video (MiniMax H3 Turbo)
- photo + caption          -> image-to-image (edits/transforms the photo)
- photo + "/video ..." cap -> image-to-video (first frame = the photo)
- inline (glass) buttons under /start and /help
"""
import json, os, queue, random, subprocess, sys, threading, time, urllib.request, urllib.error, uuid

import raphael_net

HERE = os.path.dirname(os.path.abspath(__file__))
def _load_token():
    t = os.environ.get("BOT_TOKEN")
    if t:
        return t.strip()
    return json.load(open(os.path.join(HERE, "bot.json")))["token"]


TOKEN = _load_token()
API = "https://api.telegram.org/bot" + TOKEN
OFFSET_FILE = os.path.join(HERE, "offset.txt")
TMP = os.path.join(HERE, "tmp")
os.makedirs(TMP, exist_ok=True)

WELCOME = ("سلام 👋\nمن می‌تونم با هوش مصنوعی برات عکس و ویدیوی کوتاه بسازم.\n\n"
           "🖼 عکس: کافیه توضیحش رو بنویسی (مثلاً «یک گربه با عینک آفتابی»)\n"
           "🎬 ویدیو: اول کلمهٔ /video رو بذار، بعد توضیح صحنه\n"
           "✏️ تبدیل عکس: عکس رو بفرست و توی کپشن بنویس چطور تغییرش بدم\n"
           "🎞 ویدیو از عکس: عکس رو بفرست و توی کپشن بنویس «/video ...»\n\n"
           "ساخته‌شده با Raphael AI (رایگان)")

HELP = WELCOME

MENU = [[{"text": "🖼 ساخت عکس", "callback_data": "h_img"},
         {"text": "🎬 ساخت ویدیو", "callback_data": "h_vid"}],
        [{"text": "✏️ تبدیل عکس", "callback_data": "h_edit"},
         {"text": "🎞 ویدیو از عکس", "callback_data": "h_ied"}]]

CB_TEXT = {
    "h_img": "🖼 پرامپتت رو بنویس تا عکس بسازم.\nمثال: یک قلعه شناور در آسمان در غروب",
    "h_vid": "🎬 بنویس:\n/video یک سگ روی چمن می‌دوه\n(بعد از /video توضیح صحنه رو بنویس)",
    "h_edit": "✏️ عکس رو بفرست و توی کپشن بنویس چطور تغییرش بدم.\nمثال کپشن: تبدیلش کن به نقاشی آبرنگ",
    "h_ied": "🎞 عکس رو بفرست و توی کپشن بنویس:\n/video عکس رو زنده کن\n(عکس می‌شه فریم اول ویدیو)",
}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def tg(method, timeout=60, **params):
    data = json.dumps(params).encode()
    req = urllib.request.Request(API + "/" + method, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def tg_upload(method, field, path, filename, ctype, **fields):
    boundary = "----RB" + uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode())
    with open(path, "rb") as f:
        blob = f.read()
    parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\n"
                  f"Content-Type: {ctype}\r\n\r\n").encode() + blob + b"\r\n")
    parts.append((f"--{boundary}--\r\n").encode())
    req = urllib.request.Request(API + "/" + method, data=b"".join(parts),
                                 headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode())


def download_telegram_file(file_id):
    r = tg("getFile", file_id=file_id)
    fp = r["result"]["file_path"]
    url = f"https://api.telegram.org/file/bot{TOKEN}/{fp}"
    blob = urllib.request.urlopen(url, timeout=120).read()
    ext = os.path.splitext(fp)[1] or ".jpg"
    p = os.path.join(TMP, uuid.uuid4().hex + ext)
    open(p, "wb").write(blob)
    return p


class UsedUp(Exception):
    pass


class Blocked(Exception):
    pass


def _find_chrome():
    p = os.environ.get("CHROME_PATH")
    if p and os.path.exists(p):
        return p
    import glob
    bases = []
    pb = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if pb and pb != "0":
        bases.append(pb)
    bases.append(os.path.expanduser("~/.cache/ms-playwright"))
    bases.append("/opt/render/project/src/.pw-browsers")
    pats = ["chromium-*/chrome-linux*/chrome",
            "chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"]
    for base in bases:
        for pat in pats:
            for f in sorted(glob.glob(os.path.join(base, pat))):
                if os.access(f, os.X_OK):
                    log("chrome found:", f)
                    return f
    log("chrome not found in:", bases)
    return None


PROXY_LISTS = [
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
    "https://raw.githubusercontent.com/clarketm/proxy-list/master/proxy-list-raw.txt",
]


def fetch_external_proxies(timeout=10):
    out = set()
    for u in PROXY_LISTS:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                for line in r.read().decode("utf-8", "ignore").splitlines():
                    line = line.strip()
                    if line and line.count(":") == 1 and ":" in line:
                        out.add(line)
        except Exception as e:
            log("proxy list err", u.split("/")[2][:20], repr(e)[:60])
    return list(out)


def test_external_proxy(hp, timeout=7):
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": "http://" + hp, "https": "http://" + hp}))
        r = op.open("https://raphael.app/", timeout=timeout)
        return r.status in (200, 301, 302, 307)
    except Exception:
        return False


class Raphael:
    def __init__(self, proxy=None):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self.proxy = proxy if proxy is not None else raphael_net.Proxy()
        self.browser = None
        self.ctx = None
        self.img = None
        self.vid = None
        self.proxy_url = None
        self._launch()
        self._open_img()

    def _launch(self, use_proxy=False):
        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass
        args = ["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled",
                "--disable-gpu"]
        if use_proxy and self.proxy_url:
            args.append("--proxy-server=" + self.proxy_url)
        self.browser = self._pw.chromium.launch(
            executable_path=_find_chrome(), headless=True, args=args)
        self.ctx = self.browser.new_context(viewport={"width": 1280, "height": 1000}, locale="en-US")
        self.img = self.ctx.new_page()
        self.vid = None

    def _rotate(self):
        log("used up -> rotating external proxy")
        for round_i in range(3):
            plist = fetch_external_proxies()
            random.shuffle(plist)
            log("proxies fetched:", len(plist))
            for hp in plist[:25]:
                if test_external_proxy(hp):
                    self.proxy_url = "http://" + hp
                    log("external proxy up:", hp)
                    self._launch(use_proxy=True)
                    return True
        log("no working external proxy found")
        return False

    def _wait_page(self, page, marker, timeout=90):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                t = page.title().lower()
                if "moment" not in t and "attention" not in t:
                    if page.locator(marker).count():
                        return True
            except Exception:
                pass
            time.sleep(1.5)
        return False

    def _open_img(self):
        self.img.goto("https://raphael.app/", wait_until="domcontentloaded", timeout=60000)
        ok = self._wait_page(self.img, "textarea:visible")
        if ok:
            self._dismiss(self.img)
        log("image page ready:", ok)
        return ok

    def _open_vid(self):
        if self.vid is None:
            self.vid = self.ctx.new_page()
        self.vid.goto("https://raphael.app/ai-video-generator", wait_until="domcontentloaded", timeout=60000)
        ok = self._wait_page(self.vid, "textarea:visible")
        log("video page ready:", ok)
        return ok

    def _dismiss(self, page):
        try:
            for label in ("Agree and continue", "Accept all", "Accept", "Got it", "Not now", "No thanks", "Close"):
                b = page.locator("button:visible", has_text=label)
                if b.count():
                    try:
                        b.first.click(timeout=2000)
                        time.sleep(1)
                        log("dismissed overlay:", label)
                        return True
                    except Exception:
                        pass
        except Exception:
            pass
        return False

    def _attach_ref(self, page, ref):
        try:
            page.locator("input[type=file]").first.set_input_files(ref, timeout=15000)
            # 1) terms dialog ("Generate content with uploaded files")
            for _ in range(25):
                time.sleep(1)
                dlg = page.locator("[role=dialog]")
                if dlg.count():
                    b = dlg.locator("button", has_text="Agree and continue")
                    if b.count():
                        b.first.click()
                        time.sleep(2)
                        log("terms agreed")
                        break
            # 2) "Start Frame" crop modal
            for _ in range(20):
                time.sleep(1)
                dlg = page.locator("[role=dialog]")
                if dlg.count():
                    try:
                        txt = dlg.first.inner_text()[:300]
                    except Exception:
                        txt = ""
                    if "Start Frame" in txt:
                        bc = dlg.first.locator("button", has_text="Crop")
                        if bc.count():
                            try:
                                bc.last.click(timeout=4000)
                                time.sleep(2)
                                log("start frame crop clicked")
                            except Exception:
                                pass
                        for _ in range(12):
                            time.sleep(1)
                            bu = dlg.first.locator("button", has_text="Use This")
                            if bu.count():
                                try:
                                    bu.first.click(timeout=4000)
                                    time.sleep(2)
                                    log("start frame used (Use This)")
                                except Exception:
                                    pass
                                break
                        break
            log("reference attached")
            return True
        except Exception as e:
            log("attach ref err", repr(e)[:120])
            return False

    def _submit(self, page, prompt, ref=None):
        if ref:
            self._attach_ref(page, ref)
        ta = page.locator("textarea:visible").first
        try:
            ta.click(timeout=5000)
        except Exception:
            log("textarea click blocked -> dismiss + retry")
            self._dismiss(page)
            try:
                ta.click(timeout=5000)
            except Exception:
                pass
        try:
            ta.fill(prompt)
        except Exception:
            page.evaluate(
                "(t)=>{const e=document.querySelector('textarea'); if(e){const s=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set; s.call(e,t); e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true}));}}",
                prompt)
        time.sleep(0.6)
        btn = page.locator("button:visible", has_text="Generate").first
        enabled = False
        try:
            for _ in range(16):
                if btn.is_enabled():
                    enabled = True
                    break
                time.sleep(0.5)
        except Exception:
            enabled = True
        if not enabled:
            try:
                ta.click()
                time.sleep(0.3)
                ta.fill(prompt)
                time.sleep(1)
                for _ in range(8):
                    if btn.is_enabled():
                        enabled = True
                        break
                    time.sleep(0.5)
            except Exception:
                pass
        if not enabled:
            low_txt = self._text(page).lower()
            if any(k in low_txt for k in ("violat", "policy", "not allowed", "inappropriate", "blocked")):
                log("prompt blocked (policy text):", prompt[:50])
                raise Blocked()
            log("generate button disabled:", prompt[:50])
            try:
                page.screenshot(path="/tmp/submit_fail.png")
            except Exception:
                pass
            raise RuntimeError("generate button disabled")
        btn.click()
        log("submitted prompt:", prompt[:50], "| ref:", bool(ref))

    def new_page(self):
        try:
            if self.img:
                self.img.close()
        except Exception:
            pass
        self.img = self.ctx.new_page()

    def new_video_page(self):
        try:
            if self.vid:
                self.vid.close()
        except Exception:
            pass
        self.vid = None

    def close_pages(self):
        for attr in ("img", "vid"):
            pg = getattr(self, attr, None)
            try:
                if pg:
                    pg.close()
            except Exception:
                pass
            setattr(self, attr, None)

    def _text(self, page):
        try:
            return page.inner_text("body")
        except Exception:
            return ""

    def gen_image(self, prompt, ref=None, timeout=900, attempts=8):
        for attempt in range(attempts):
            try:
                ok = self._open_img()
            except Exception as e:
                log("open_img err", repr(e)[:80])
                ok = False
            if not ok:
                if attempt == attempts - 1:
                    raise RuntimeError("raphael page did not load")
                try:
                    if self.proxy.link:
                        self.proxy.bad.add(self.proxy.link)
                except Exception:
                    pass
                log("page load failed -> rotate")
                self._rotate()
                continue
            self._submit(self.img, prompt, ref=ref)
            t0 = time.time()
            try:
                while time.time() - t0 < timeout:
                    time.sleep(4)
                    t = self._text(self.img)
                    if "used up" in t or "Sign in to get free credits" in t:
                        raise UsedUp()
                    busy = ("Generating" in t) or ("In queue" in t) or ("Queueing" in t)
                    urls = self.img.eval_on_selector_all(
                        "img", "els => els.filter(e => e.src.includes('/api/proxy-image/') && e.naturalWidth >= 200).map(e => e.src)")
                    if urls and not busy:
                        seen, out = set(), []
                        for u in urls:
                            if u not in seen:
                                seen.add(u)
                                out.append(u)
                        log("image done", len(out), "in", int(time.time() - t0), "s")
                        return out[:4]
                raise RuntimeError("image timeout")
            except Blocked:
                raise
            except UsedUp:
                if attempt == attempts - 1 or not self._rotate():
                    raise

    def gen_video(self, prompt, ref=None, timeout=420, attempts=8):
        for attempt in range(attempts):
            try:
                ok = self._open_vid()
            except Exception as e:
                log("open_vid err", repr(e)[:80])
                ok = False
            if not ok:
                if attempt == attempts - 1:
                    raise RuntimeError("raphael video page did not load")
                try:
                    if self.proxy.link:
                        self.proxy.bad.add(self.proxy.link)
                except Exception:
                    pass
                log("page load failed -> rotate")
                self._rotate()
                continue
            self._submit(self.vid, prompt, ref=ref)
            t0 = time.time()
            try:
                while time.time() - t0 < timeout:
                    time.sleep(5)
                    t = self._text(self.vid)
                    if "used up" in t or "Sign in to get free credits" in t:
                        raise UsedUp()
                    busy = any(k in t for k in ("Generating", "queue", "Queue", "busy", "Preparing", "Processing", "Uploading"))
                    urls = self.vid.eval_on_selector_all(
                        "video", "els => els.filter(e => e.videoWidth > 0).map(e => e.currentSrc || e.src || '').filter(s => s.startsWith('http'))")
                    urls = [u for u in urls if ("anon-video" in u) or u.endswith(".mp4")]
                    if urls and not busy:
                        log("video done", urls[0][:80], "in", int(time.time() - t0), "s")
                        return urls[0]
                raise RuntimeError("video timeout: " + self._text(self.vid)[-300:].replace("\n", " | "))
            except Blocked:
                raise
            except UsedUp:
                if attempt == attempts - 1 or not self._rotate():
                    raise

    def fetch(self, url):
        r = self.ctx.request.get(url, timeout=120000)
        if not r.ok:
            raise RuntimeError("download failed " + str(r.status))
        return r.body()


def to_jpg(path_webp):
    out = path_webp.rsplit(".", 1)[0] + ".jpg"
    subprocess.check_call(["ffmpeg", "-y", "-loglevel", "error", "-i", path_webp, out])
    return out


def send_images(rb, chat_id, urls, n=2):
    for u in urls[:n]:
        blob = rb.fetch(u)
        wp = os.path.join(TMP, uuid.uuid4().hex + ".webp")
        open(wp, "wb").write(blob)
        jp = to_jpg(wp)
        tg_upload("sendPhoto", "photo", jp, "image.jpg", "image/jpeg", chat_id=str(chat_id))
        os.remove(wp); os.remove(jp)


def send_video(rb, chat_id, url):
    blob = rb.fetch(url)
    p = os.path.join(TMP, uuid.uuid4().hex + ".mp4")
    open(p, "wb").write(blob)
    tg_upload("sendVideo", "video", p, "video.mp4", "video/mp4", chat_id=str(chat_id), supports_streaming="true")
    os.remove(p)


def image_fid(msg):
    if msg.get("photo"):
        return msg["photo"][-1]["file_id"]
    doc = msg.get("document") or {}
    if (doc.get("mime_type") or "").startswith("image/"):
        return doc.get("file_id")
    return None


WORKERS = 1
JOB_Q = queue.Queue()
JOB_ID = [0]
JOB_ID_LOCK = threading.Lock()
TURN = [1]
TURN_COND = threading.Condition()
ROT_LOCK = threading.Lock()


def enqueue_job(chat_id, kind, prompt, src=None):
    with JOB_ID_LOCK:
        JOB_ID[0] += 1
        jid = JOB_ID[0]
    JOB_Q.put({"id": jid, "chat_id": chat_id, "kind": kind, "prompt": prompt, "src": src})
    return jid


def wait_turn(jid):
    with TURN_COND:
        while TURN[0] != jid:
            TURN_COND.wait(0.5)


def advance_turn():
    with TURN_COND:
        TURN[0] += 1
        TURN_COND.notify_all()


READY_CNT = [0]


def worker_main(idx, shared_proxy):
    try:
        rb = Raphael(shared_proxy)
    except Exception as e:
        log("worker %d boot err" % idx, repr(e)[:120])
        return
    READY_CNT[0] += 1
    log("worker %d browser ready" % idx)
    worker_loop(idx, rb)


def worker_loop(idx, rb):
    while True:
        job = JOB_Q.get()
        jid = job["id"]; chat_id = job["chat_id"]; kind = job["kind"]
        prompt = job["prompt"]; src = job["src"]
        log("worker%d job#%d start" % (idx, jid), kind, prompt[:40])
        done = False
        try:
            if kind == "img":
                msg = ("✏️ در حال تغییر عکس... #%d" % jid) if src else ("🖼 در حال ساختن تصویر... #%d" % jid)
                tg("sendMessage", chat_id=chat_id, text=msg)
                rb.new_page()
                urls = rb.gen_image(prompt, ref=src)
                wait_turn(jid)
                done = True
                try:
                    send_images(rb, chat_id, urls)
                finally:
                    advance_turn()
            else:
                tg("sendMessage", chat_id=chat_id, text="🎬 در حال ساختن ویدیو... #%d" % jid)
                rb.new_video_page()
                url = rb.gen_video(prompt, ref=src)
                wait_turn(jid)
                done = True
                try:
                    send_video(rb, chat_id, url)
                finally:
                    advance_turn()
        except Blocked:
            if not done:
                wait_turn(jid)
                try:
                    tg("sendMessage", chat_id=chat_id, text="⚠️ این پرامپت رو سایت قبول نکرد (محدودیت محتوا). یه عبارت دیگه امتحان کن.")
                finally:
                    advance_turn()
        except UsedUp:
            if not done:
                wait_turn(jid)
                try:
                    tg("sendMessage", chat_id=chat_id, text="⚠️ سهمیهٔ رایگان این IP تموم شد و نتونستم IP رو عوض کنم؛ بعداً امتحان کن 🙏")
                finally:
                    advance_turn()
        except Exception as e:
            log("worker%d job#%d err" % (idx, jid), repr(e)[:150])
            if not done:
                wait_turn(jid)
                try:
                    txtv = "⚠️ ساختن ویدیو ناموفق بود. دوباره امتحان کن." if kind == "vid" else "⚠️ انجام نشد. دوباره امتحان کن."
                    tg("sendMessage", chat_id=chat_id, text=txtv)
                finally:
                    advance_turn()
        finally:
            try:
                rb.close_pages()
            except Exception:
                pass
            if src and os.path.exists(src):
                try:
                    os.remove(src)
                except Exception:
                    pass


def handle_update(upd, rb):
    if upd.get("callback_query"):
        cq = upd["callback_query"]
        data = cq.get("data") or ""
        chat_id = (cq.get("message") or {}).get("chat", {}).get("id") or (cq.get("from") or {}).get("id")
        try:
            tg("answerCallbackQuery", callback_query_id=cq["id"], text="")
        except Exception:
            pass
        t = CB_TEXT.get(data)
        if t and chat_id:
            tg("sendMessage", chat_id=chat_id, text=t)
        return

    msg = upd.get("message") or upd.get("edited_message")
    if not msg:
        return
    chat_id = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or "").strip()
    caption = (msg.get("caption") or "").strip()
    fid = image_fid(msg)

    if text.startswith("/start") or text.startswith("/help"):
        tg("sendMessage", chat_id=chat_id, text=WELCOME, reply_markup={"inline_keyboard": MENU})
        return

    # photo message: edit / image-to-video
    if fid:
        if not caption:
            tg("sendMessage", chat_id=chat_id, text="کپشن بفرست: می‌خوای عکس رو چطور تغییر بدم؟\nمثال: تبدیلش کن به نقاشی آبرنگ\nیا برای ویدیو: /video عکس رو زنده کن")
            return
        try:
            src = download_telegram_file(fid)
        except Exception as e:
            log("download err", repr(e)[:120])
            tg("sendMessage", chat_id=chat_id, text="⚠️ عکس رو نتونستم دریافت کنم.")
            return
        low = caption.lower()
        want_video = caption.startswith("/video") or any(
            k in low for k in ("ویدیو", "ویدئو", "زنده کن", "انیمیشن", "متحرک", "animate", "video"))
        if want_video:
            prompt = caption[len("/video"):].strip() if caption.startswith("/video") else caption
            for k in ("ویدیو", "ویدئو", "زنده کن", "انیمیشن", "متحرک"):
                prompt = prompt.replace(k, "")
            prompt = prompt.strip(" :,-–—") or "animate this photo"
            jid = enqueue_job(chat_id, "vid", prompt, src)
        else:
            jid = enqueue_job(chat_id, "img", caption, src)
        tg("sendMessage", chat_id=chat_id, text="🕐 توی صف ثبت شد (نوبت %d)" % jid)
        return

    if not text:
        return

    if text.startswith("/video"):
        prompt = text[len("/video"):].strip()
        if not prompt:
            tg("sendMessage", chat_id=chat_id, text="بعد از /video توضیح صحنه رو بنویس.\nمثال: /video یک سگ روی چمن می‌دوه")
            return
        jid = enqueue_job(chat_id, "vid", prompt, None)
        tg("sendMessage", chat_id=chat_id, text="🕐 توی صف ثبت شد (نوبت %d)" % jid)
        return

    # default: text -> image
    jid = enqueue_job(chat_id, "img", text, None)
    tg("sendMessage", chat_id=chat_id, text="🕐 توی صف ثبت شد (نوبت %d)" % jid)


def start_health_server():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    port = int(os.environ.get("PORT", "10000"))

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("0.0.0.0", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log("health server on", port)


def main():
    try:
        open(os.path.join(HERE, "bot.pid"), "w").write(str(os.getpid()))
    except Exception:
        pass
    try:
        offset = int(open(OFFSET_FILE).read().strip())
    except Exception:
        offset = 0
    start_health_server()
    log("booting browsers...")
    shared_proxy = raphael_net.Proxy()
    for i in range(WORKERS):
        threading.Thread(target=worker_main, args=(i + 1, shared_proxy), daemon=True).start()
    t0 = time.time()
    while READY_CNT[0] < WORKERS and time.time() - t0 < 120:
        time.sleep(1)
    rb = None
    uid = os.environ.get("OWNER_ID") or (json.load(open(os.path.join(HERE, "bot.json"))).get("owner") if os.path.exists(os.path.join(HERE, "bot.json")) else None)
    if uid:
        try:
            tg("sendMessage", chat_id=int(uid), text="✅ بات Raphael AI روشن شد.")
        except Exception as e:
            log("owner notify failed:", repr(e)[:80])
    log("bot ready")
    while True:
        try:
            res = tg("getUpdates", timeout=55, offset=offset, allowed_updates=["message", "callback_query"], limit=5)
            for upd in res.get("result", []):
                offset = upd["update_id"] + 1
                _m = upd.get("message") or upd.get("edited_message") or {}
                _dt = _m.get("date")
                if _dt and time.time() - _dt > 900:
                    log("skip old update", upd.get("update_id"))
                    continue
                try:
                    open(OFFSET_FILE, "w").write(str(offset))
                except Exception:
                    pass
                try:
                    handle_update(upd, rb)
                except Exception as e:
                    log("handle err", repr(e)[:200])
        except Exception as e:
            log("poll err", repr(e)[:120])
            time.sleep(3)


if __name__ == "__main__":
    main()
