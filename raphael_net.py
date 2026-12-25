"""Proxy rotation helper for the Raphael bot: xray-core + dynamic subscription."""
import base64, json, os, random, socket, ssl, subprocess, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
XRAY = os.path.join(HERE, "xray")
CFG = os.path.join(HERE, "xray.json")
PORT = 10808
PROXY = "socks5://127.0.0.1:%d" % PORT
SUBS = [
    "https://lantern-sub.moohm33ab-mhbi.workers.dev/sub",
    "https://lantern.darkpx.workers.dev/sub",
    "https://raw.githubusercontent.com/patterniha/Free-Configs/main/configs.txt",
    "https://raw.githubusercontent.com/mahdibland/V2RayAggregator/master/Eternity.txt",
    "https://raw.githubusercontent.com/Pawdroid/Free-servers/main/sub",
    "https://raw.githubusercontent.com/freefq/free/master/v2",
    "https://raw.githubusercontent.com/ermaozi/get_subscribe/main/subscribe/v2ray.txt",
    "https://raw.githubusercontent.com/ripaojiedian/freenode/main/sub",
    "https://raw.githubusercontent.com/ts-sf/fly/main/v2",
    "https://raw.githubusercontent.com/peasoft/NoMoreWalls/master/list.txt",
]
PROTOS = ("ss://", "vless://", "trojan://", "vmess://")
_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE


def log(*a):
    print(time.strftime("%H:%M:%S"), "[net]", *a, flush=True)


def _lines_to_links(txt):
    out = []
    for l in txt.splitlines():
        l = l.strip()
        if l.startswith(PROTOS):
            out.append(l)
    return out


def fetch_links():
    out = []
    for u in SUBS:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "v2rayNG/1.9.5"})
            with urllib.request.urlopen(req, timeout=25, context=_ctx) as r:
                txt = r.read().decode("utf-8", "ignore")
            links = _lines_to_links(txt)
            if not links and "://" not in txt:
                try:
                    dec = base64.b64decode(txt.strip() + "=" * (-len(txt.strip()) % 4)).decode("utf-8", "ignore")
                    links = _lines_to_links(dec)
                except Exception:
                    pass
            if links:
                log("source", u.split("/")[2][:28], "->", len(links))
            out.extend(links)
        except Exception as e:
            log("fetch err", u.split("/")[2][:24], repr(e)[:60])
    random.shuffle(out)
    return out


def _b64(s):
    s = s.strip().replace("\n", "")
    s += "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s).decode("utf-8", "ignore")
    except Exception:
        return base64.b64decode(s).decode("utf-8", "ignore")


def build(link):
    try:
        if link.startswith("vless://"):
            u = urllib.parse.urlparse(link)
            q = dict(urllib.parse.parse_qsl(u.query))
            net = q.get("type", "tcp")
            if net not in ("tcp", "ws", "grpc", "httpupgrade"):
                return None
            st = {"network": net, "security": q.get("security", "none")}
            if q.get("security") == "reality":
                st["realitySettings"] = {"serverName": q.get("sni", ""), "fingerprint": q.get("fp", "chrome"),
                                         "publicKey": q.get("pbk", ""), "shortId": q.get("sid", "")}
            elif q.get("security") == "tls":
                st["tlsSettings"] = {"serverName": q.get("sni", ""), "fingerprint": q.get("fp", "chrome")}
            if net == "grpc":
                st["grpcSettings"] = {"serviceName": q.get("serviceName", "")}
            if net == "ws":
                st["wsSettings"] = {"path": q.get("path", "/")}
            return {"protocol": "vless",
                    "settings": {"address": u.hostname, "port": u.port or 443, "id": u.username,
                                 "encryption": q.get("encryption", "none"), "flow": q.get("flow", "")},
                    "streamSettings": st}
        if link.startswith("ss://"):
            body = link[5:].split("#")[0]
            if "@" in body:
                user, hostport = body.split("@", 1)
                cred = _b64(user) if ":" not in user else urllib.parse.unquote(user)
                method, pwd = cred.split(":", 1)
            else:
                raw = _b64(body)
                cred, hostport = raw.rsplit("@", 1)
                method, pwd = cred.split(":", 1)
            host, port = urllib.parse.unquote(hostport).rsplit(":", 1)
            return {"protocol": "shadowsocks",
                    "settings": {"address": host, "port": int(port), "method": method, "password": pwd}}
        if link.startswith("trojan://"):
            u = urllib.parse.urlparse(link)
            q = dict(urllib.parse.parse_qsl(u.query))
            st = {"network": q.get("type", "tcp"), "security": "tls",
                  "tlsSettings": {"serverName": q.get("sni", u.hostname), "fingerprint": q.get("fp", "chrome")}}
            return {"protocol": "trojan",
                    "settings": {"address": u.hostname, "port": u.port or 443, "password": urllib.parse.unquote(u.username or "")},
                    "streamSettings": st}
        if link.startswith("vmess://"):
            d = json.loads(_b64(link[8:]))
            st = {"network": d.get("net", "tcp"), "security": "tls" if str(d.get("tls", "")).lower() in ("tls", "true", "1") else "none"}
            if st["security"] == "tls":
                st["tlsSettings"] = {"serverName": d.get("sni") or d.get("host") or "", "fingerprint": "chrome"}
            return {"protocol": "vmess",
                    "settings": {"address": d["add"], "port": int(d["port"]), "id": d["id"]},
                    "streamSettings": st}
    except Exception as e:
        log("build err", repr(e)[:80])
    return None


def _port_open(timeout=3):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            s = socket.create_connection(("127.0.0.1", PORT), timeout=0.5)
            s.close()
            return True
        except Exception:
            time.sleep(0.15)
    return False


def _curl(url, timeout=12):
    try:
        r = subprocess.run(["curl", "-s", "-m", str(timeout), "-x", "socks5h://127.0.0.1:%d" % PORT,
                            "-o", "/dev/null", "-w", "%{http_code}", url], capture_output=True, text=True)
        return r.stdout.strip()
    except Exception:
        return ""


class Proxy:
    def __init__(self):
        self.p = None
        self.link = None
        self.bad = set()

    def stop(self):
        if self.p:
            try:
                self.p.kill()
                self.p.wait(timeout=3)
            except Exception:
                pass
        self.p = None

    def start(self, link):
        if link in self.bad:
            return False
        cfg = build(link)
        if not cfg:
            return False
        doc = {"log": {"loglevel": "error"},
               "inbounds": [{"listen": "127.0.0.1", "port": PORT, "protocol": "socks",
                             "settings": {"udp": True, "auth": "noauth"}}],
               "outbounds": [cfg, {"protocol": "freedom", "tag": "direct"}]}
        self.stop()
        try:
            subprocess.run(["pkill", "-f", XRAY + " -c " + CFG], timeout=5)
            time.sleep(1)
        except Exception:
            pass
        open(CFG, "w").write(json.dumps(doc))
        self.p = subprocess.Popen([XRAY, "-c", CFG], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not _port_open(3):
            self.stop()
            return False
        code = _curl("https://raphael.app/", 10)
        log("candidate", link[:36], "-> http", code)
        if code in ("200", "301", "302", "307"):
            self.link = link
            return True
        self.stop()
        return False

    def rotate(self, tries=30):
        """Pick a fresh working config from the dynamic subscription."""
        self.stop()
        links = fetch_links()
        log("fetched", len(links), "links")
        for l in links[:tries]:
            if self.start(l):
                log("proxy up:", l[:40])
                return True
        log("no working config found")
        return False

    @property
    def on(self):
        return self.p is not None and self.p.poll() is None


if __name__ == "__main__":
    px = Proxy()
    print("OK" if px.rotate() else "FAIL")
    print("link:", px.link[:60] if px.link else None)
    print("alive:", px.on)
    px.stop()
