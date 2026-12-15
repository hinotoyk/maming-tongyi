#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""serve.py —— 本地预览：服务 dist/ 并按站点子路径映射（端口单点 = serve.config.json）

    python serve.py             # 起服务并打开首页
    python serve.py --no-open   # 只起服务，不弹浏览器（自动化/无头验证用）

为什么不用 `vite preview`：
  1. **不带 no-cache**：`npm run build` 之后 preview 不重新拾取新产物，新 JSON 直接 404，
     每次构建都得手动重启（2026-12 连踩两次）；
  2. **不带 CORS**：兄弟站（yunji / racing-calendar）跨站 fetch 本站产物会被浏览器拦；
  3. **不认子路径**：线上部署在 /maming-tongyi/ 下，preview 的根路径与线上不一致，
     漏拼 BASE_URL 的链接在本地看不出来。

端口是约定不是偏好（yunji 9090 / kzn 9091 / jbis 9092 / racing-calendar 9093 / 本站 9094），
占用即报错退出，**不自动顺延**——顺延会让跨站引用静默失配。

子路径（base）的唯一出处 = config/site.json 的 base，与 front/vite.config.js 的 base / 前端 BASE_URL 同源。
"""
import argparse
import json
import os
import socket
import sys
import threading
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONF_PATH = os.path.join(BASE_DIR, "serve.config.json")
SITE_PATH = os.path.join(BASE_DIR, "config", "site.json")

IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".woff2", ".woff", ".ttf"}


def die(msg):
    sys.stderr.write("[serve] " + msg + "\n")
    sys.exit(1)


def load_json(path, what):
    if not os.path.isfile(path):
        die("缺少 %s（%s）" % (path, what))
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def site_base():
    """站点子路径：config/site.json 的 base，规范成 /x/ 形式（根站返回 '/'）。"""
    try:
        raw = (load_json(SITE_PATH, "站点身份，与前端 vite.config.js 同源").get("base") or "/")
    except SystemExit:
        raise
    raw = str(raw).strip()
    if not raw.startswith("/"):
        raw = "/" + raw
    if not raw.endswith("/"):
        raw += "/"
    return raw


class Handler(SimpleHTTPRequestHandler):
    """静态文件 + no-cache（非图片）/ 小时缓存（图片字体）+ CORS *。

    base 前缀映射：/maming-tongyi/xxx → dist/xxx。前缀外一律 404
    （根路径 / 除外，302 跳到前缀）——本地要和线上一致，漏拼 BASE_URL 的链接必须当场暴露。
    """

    base_prefix = "/"
    protocol_version = "HTTP/1.1"

    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".webmanifest": "application/manifest+json; charset=utf-8",
        ".woff2": "font/woff2",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }

    def end_headers(self):
        # 与线上对齐：GitHub Pages 全站 ACAO *，兄弟站 embed 组件才能跨站取产物
        self.send_header("Access-Control-Allow-Origin", "*")
        ext = os.path.splitext(urlsplit(self.path).path)[1].lower()
        if ext in IMG_EXT:
            self.send_header("Cache-Control", "public, max-age=3600")
        else:
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def translate_path(self, path):
        p = urlsplit(path).path
        base = self.base_prefix
        if base != "/":
            if p == base.rstrip("/"):
                p = "/"
            elif p.startswith(base):
                p = "/" + p[len(base):]
            else:
                # 前缀外：指向一个不存在的路径，交给 send_head 走 404
                return os.path.join(self.directory, ".prefix-miss")
        return super().translate_path(p)

    def _root_redirect(self):
        self.send_response(302)
        self.send_header("Location", self.base_prefix)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.base_prefix != "/" and urlsplit(self.path).path in ("/", "/index.html"):
            return self._root_redirect()
        super().do_GET()

    def do_HEAD(self):
        if self.base_prefix != "/" and urlsplit(self.path).path in ("/", "/index.html"):
            return self._root_redirect()
        super().do_HEAD()


def port_busy(host, port):
    """真·占用检测：SO_REUSEADDR 让 TIME_WAIT 也能 bind，故先 connect 探一下"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def main():
    ap = argparse.ArgumentParser(description="本地预览（端口来自 serve.config.json，占用即失败）")
    ap.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = ap.parse_args()

    conf = load_json(CONF_PATH, "端口/根目录的唯一配置出处")
    for k in ("port", "root"):
        if k not in conf:
            die("serve.config.json 缺字段：%s" % k)

    host = conf.get("host", "127.0.0.1")
    name = conf.get("name", os.path.basename(BASE_DIR))
    root = os.path.join(BASE_DIR, conf["root"])
    base = site_base()

    try:
        port = int(str(conf["port"]).strip())
    except ValueError:
        die("serve.config.json 的 port 必须是数字（约定端口，不做 auto 探测）：%r" % conf["port"])

    if not os.path.isdir(root):
        die("目录不存在：%s\n        产物没建出来，先执行：npm run build" % root)
    if not os.path.isfile(os.path.join(root, "index.html")):
        die("入口不存在：%s\n        产物不完整，先执行：npm run build" % os.path.join(root, "index.html"))

    if port_busy(host, port):
        die("端口 %d 已被占用（本站约定端口）。\n"
            "        先停掉占用进程：netstat -ano | findstr :%d → taskkill /PID <pid> /F\n"
            "        端口是约定不是偏好（yunji 9090 / kzn 9091 / jbis 9092 / rc 9093 / 本站 9094），"
            "不要改端口绕过。" % (port, port))

    Handler.base_prefix = base
    try:
        httpd = ThreadingHTTPServer((host, port), partial(Handler, directory=root))
    except OSError as e:
        die("无法监听 %s:%d —— %s" % (host, port, e))

    url = "http://%s:%d%s" % (host, port, base)
    print("[serve] %s" % name)
    print("[serve] root = %s" % root)
    print("[serve] base = %s（与线上子路径一致；前缀外 404，便于暴露漏拼 BASE_URL）" % base)
    print("[serve] open = %s" % url)
    print("[serve] no-cache + CORS *；Ctrl+C 停止（端口固定，占用即报错不换号）")

    if not args.no_open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[serve] stopped")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
