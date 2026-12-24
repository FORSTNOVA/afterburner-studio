import argparse
import ctypes
import json
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

from studio import (Config, Conflict, EXES, ROOT, processes, reload_afterburner, restart_apps,
                    running_gui_candidates, telemetry)


EXCLUSIONS_API = "/api/rtss/exclusions"


def apply_profile(number):
    path = EXES["afterburner"]
    subprocess.Popen([str(path), f"-Profile{number}"], cwd=path.parent)


class StudioServer(ThreadingHTTPServer):
    def __init__(self, address, config, admin, status=processes, sensors=telemetry, apply=apply_profile,
                 reload_ab=reload_afterburner):
        super().__init__(address, Handler)
        self.config, self.admin, self.status, self.sensors = config, admin, status, sensors
        self.lock = Lock()
        self.apply = apply
        self.reload_ab = reload_ab


class Handler(BaseHTTPRequestHandler):
    def send(self, status, data, mime="application/json; charset=utf-8"):
        if isinstance(data, dict):
            data = json.dumps(data, ensure_ascii=True).encode("ascii")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self, method):
        srv = self.server
        host = f"127.0.0.1:{srv.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host:
            return self.send(403, {"error": "只允许本机控制台访问"})
        config = srv.config
        if method == "GET":
            static = {"/": ("index.html", "text/html; charset=utf-8"),
                      "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                      "/app.css": ("app.css", "text/css; charset=utf-8")}
            if self.path in static:
                name, mime = static[self.path]
                return self.send(200, (ROOT / "static" / name).read_bytes(), mime)
            if self.path == "/api/telemetry":
                return self.send(200, dict(srv.sensors(), processes=srv.status()))
            if self.path == EXCLUSIONS_API:
                candidates = running_gui_candidates(config.template_exclusions())
                with srv.lock:
                    exclusions = config.exclusions()
                return self.send(200, dict(exclusions=exclusions, candidates=candidates))
            if self.path == "/api/state":
                with srv.lock:
                    state = config.load()[3]
                    state.update(config.profiles(), isAdmin=srv.admin(), processes=srv.status(),
                                 exclusions=config.exclusions())
                return self.send(200, state)
        elif self.path in ("/api/save", "/api/profile/save", "/api/profile/apply", EXCLUSIONS_API):
            if self.path == EXCLUSIONS_API and self.headers.get_all("Origin") != ["http://" + host]:
                return self.send(403, {"error": "排除名单写入需要本机控制台的同源 Origin"})
            if self.path != "/api/profile/apply" and not srv.admin():
                return self.send(403, {"error": "保存需要管理员写权限，请使用 start_admin.bat 启动控制台"})
            if self.headers.get_content_type() != "application/json":
                return self.send(415, {"error": "请求必须为 application/json"})
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 262144:
                return self.send(413, {"error": "请求正文长度无效"})
            payload = json.loads(self.rfile.read(size))
            with srv.lock:
                if self.path == EXCLUSIONS_API:
                    backup = config.change_exclusions(payload)
                    if payload["restartRtss"]:
                        try:
                            restart_apps(["rtss"])
                        except (OSError, subprocess.SubprocessError) as exc:
                            raise RuntimeError(f"排除名单已保存，RTSS 重启失败：{exc}") from exc
                    return self.send(200, dict(exclusions=config.exclusions(), backup=str(backup) if backup else None))
                if self.path == "/api/profile/save":
                    backup = config.save_profile(payload)
                    if payload["applyAfterSave"]:
                        try:
                            if srv.status()["afterburner"]:
                                srv.reload_ab()
                            srv.apply(payload["number"])
                        except (OSError, subprocess.SubprocessError) as exc:
                            raise RuntimeError(f"Profile 已保存，备份在 {backup}，应用失败：{exc}") from exc
                    return self.send(200, dict(config.profiles(), backup=str(backup)))
                if self.path == "/api/save":
                    backup = config.save(payload)
                    try:
                        restart_apps(payload["restart"])
                    except (OSError, subprocess.SubprocessError) as exc:
                        raise RuntimeError(f"配置已保存，备份在 {backup}，重启失败：{exc}") from exc
                    return self.send(200, {"backup": str(backup)})
                if type(payload) is not dict or set(payload) != {"number"}:
                    raise ValueError("请求须包含 Profile 编号")
                n = payload["number"]
                if type(n) is not int or n not in range(1, 6) or not config.profiles()["profiles"][n-1]["available"]:
                    raise ValueError("无效或未配置的 Profile")
                srv.apply(n)
                return self.send(200, {"number": n})
        self.send(404, {"error": "未找到资源"})

    def handle_method(self, method):
        try:
            self.dispatch(method)
        except Conflict as exc:
            self.send(409, {"error": str(exc)})
        except PermissionError as exc:
            self.send(403, {"error": f"权限不足，请使用 start_admin.bat 启动并检查文件权限：{exc}"})
        except ValueError as exc:
            self.send(400, {"error": str(exc)})
        except (OSError, RuntimeError, subprocess.SubprocessError, KeyError) as exc:
            detail = exc.stderr if isinstance(exc, subprocess.CalledProcessError) else ""
            self.send(500, {"error": f"操作失败：{exc} {detail}".strip()})

    def do_GET(self):
        self.handle_method("GET")

    def do_POST(self):
        self.handle_method("POST")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--ab-color-order", choices=("rgb", "bgr"), default="bgr")
    args = parser.parse_args()
    with StudioServer(("127.0.0.1", 0), Config(color_order=args.ab_color_order),
                      lambda: bool(ctypes.windll.shell32.IsUserAnAdmin())) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print("Afterburner Studio", url, flush=True)
        if args.open:
            import os
            os.startfile(url)
        server.serve_forever()
