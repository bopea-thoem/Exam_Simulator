#!/usr/bin/env python3
"""Local RHCSA practice page with a real Bash command endpoint.

Run on a disposable RHEL 9 practice VM. Loopback mode is intended for Nginx; direct network hosting requires TLS and password authentication.
"""
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import binascii
import hmac
import ipaddress
import json
import os
import ssl
import secrets
import socket
import subprocess
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HOST = "127.0.0.1"
PORT = int(os.environ.get("RHCSA_PORT", "8765"))
TOKEN = secrets.token_urlsafe(32)
AUTH_USER = None
AUTH_PASSWORD = None
MAX_COMMAND = 4096
MAX_OUTPUT = 120_000
SHELL_CWD = os.path.expanduser("~")


def run(argv, timeout=12):
    try:
        p = subprocess.run(argv, text=True, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=timeout, check=False)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def check_task(number):
    """Read-only checks against this VM. Commands entered by the user are separate."""
    def ok(argv):
        code, out, _ = run(argv)
        return code == 0, out

    if number == 0:
        host_ok, host = ok(["hostnamectl", "--static"])
        active_ok, active = ok(["nmcli", "-g", "NAME", "con", "show", "--active"])
        if not host_ok or not host or not active_ok or not active:
            return False
        _, values, _ = run(["nmcli", "-g", "ipv4.addresses,ipv4.gateway,ipv4.dns", "con", "show", active.splitlines()[0]])
        return host == "node1.lab.example.com" and all(v in values for v in ("172.25.250.10/24", "172.25.250.254", "172.25.254.254"))
    if number == 1:
        group_ok, _ = ok(["getent", "group", "project"])
        user_ok, groups = ok(["id", "-nG", "maya"])
        pass_ok, password_state = ok(["passwd", "-S", "maya"])
        expiry_ok, shadow = ok(["getent", "shadow", "maya"])
        try:
            expiry_date = date(1970, 1, 1) + timedelta(days=int(shadow.split(":")[7]))
        except (ValueError, OverflowError):
            return False
        return group_ok and user_ok and "project" in groups.split() and pass_ok and len(password_state.split()) > 1 and password_state.split()[1] == "P" and expiry_ok and expiry_date.isoformat() == "2027-12-31"
    if number == 2:
        _, group, _ = run(["stat", "-c", "%G", "/srv/project"])
        _, mode, _ = run(["stat", "-c", "%a", "/srv/project"])
        return group == "project" and mode == "2770"
    if number == 3:
        custom_ok, custom = ok(["semanage", "fcontext", "-l", "-C"])
        context_ok, context = ok(["ls", "-Zd", "/webdata"])
        return custom_ok and "/webdata" in custom and "httpd_sys_content_t" in custom and context_ok and "httpd_sys_content_t" in context
    if number == 4:
        enabled, _ = ok(["systemctl", "is-enabled", "httpd"])
        active, _ = ok(["systemctl", "is-active", "httpd"])
        return enabled and active
    if number == 5:
        code, cron, _ = run(["crontab", "-l"])
        return code == 0 and any("30 18 * * *" in line and "/var/log/daily-stamp" in line for line in cron.splitlines())
    if number == 6:
        code, fstab, _ = run(["cat", "/etc/fstab"])
        _, swaps, _ = run(["swapon", "--noheadings", "--show=NAME"])
        has_entry = code == 0 and any("swap" in line and ("/dev/vdb2" in line or "UUID=" in line) for line in fstab.splitlines())
        _, uuid, _ = run(["blkid", "-s", "UUID", "-o", "value", "/dev/vdb2"])
        active_swap = "/dev/vdb2" in swaps or bool(uuid and any(uuid in line for line in swaps.splitlines()))
        return has_entry and active_swap
    if number == 7:
        _, lv, _ = run(["lvs", "--noheadings", "-o", "lv_name,lv_size", "vgdata/lvarchive"])
        _, mounted, _ = run(["findmnt", "-n", "-o", "FSTYPE,TARGET", "/archive"])
        return "lvarchive" in lv and "2.00g" in lv.lower().replace(" ", "") and "xfs" in mounted.lower() and "/archive" in mounted
    if number == 8:
        _, profile, _ = run(["tuned-adm", "active"])
        enabled, _ = ok(["systemctl", "is-enabled", "tuned"])
        active, _ = ok(["systemctl", "is-active", "tuned"])
        return "throughput-performance" in profile and enabled and active
    if number == 9:
        exists, _ = ok(["test", "-f", "/root/config-backup.tar.gz"])
        listed, contents, _ = run(["tar", "-tzf", "/root/config-backup.tar.gz"])
        return exists and listed == 0 and any(line == "etc/" for line in contents.splitlines())
    return False


class Handler(BaseHTTPRequestHandler):
    server_version = "RHCSALab/1.0"

    def log_message(self, fmt, *args):
        print("[http] " + fmt % args)

    def send_bytes(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, value):
        self.send_bytes(status, json.dumps(value).encode(), "application/json; charset=utf-8")

    def authorized(self):
        if AUTH_USER is None:
            return True
        header = self.headers.get("Authorization", "")
        try:
            scheme, encoded = header.split(" ", 1)
            decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
            username, password = decoded.split(":", 1)
            valid = scheme.lower() == "basic" and hmac.compare_digest(username, AUTH_USER) and hmac.compare_digest(password, AUTH_PASSWORD)
        except (ValueError, UnicodeDecodeError, binascii.Error):
            valid = False
        if not valid:
            body = b"Authentication required"
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="RHCSA Practice Lab", charset="UTF-8"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        return valid

    def do_GET(self):
        if not self.authorized():
            return
        if urlparse(self.path).path not in ("/", "/index.html"):
            self.send_error(404)
            return
        path = os.path.join(BASE_DIR, "index.html")
        with open(path, "rb") as page:
            data = page.read().decode("utf-8-sig")
        data = data.replace("__SHELL_TOKEN__", TOKEN)
        data = data.replace("__SHELL_PROMPT__", f"[{os.getenv('USER', 'root')}@{socket.gethostname().split('.')[0]} ~]#")
        self.send_bytes(200, data.encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self):
        if not self.authorized():
            return
        if self.headers.get("X-Lab-Token") != TOKEN:
            self.send_json(403, {"error": "Invalid local session token. Reload the page."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size > MAX_COMMAND + 1000:
                self.send_json(413, {"error": "Request too large"})
                return
            payload = json.loads(self.rfile.read(size) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self.send_json(400, {"error": "Invalid request"})
            return
        route = urlparse(self.path).path
        if route == "/api/exec":
            global SHELL_CWD
            command = payload.get("command", "")
            if not isinstance(command, str) or not command.strip() or len(command) > MAX_COMMAND:
                self.send_json(400, {"error": "Enter a command up to 4096 characters."})
                return
            try:
                script = command + '\n__rhcsa_status=$?\nprintf "\\n__RHCSA_CWD__%s\\n" "$PWD"\nexit $__rhcsa_status'
                proc = subprocess.run(["/bin/bash", "-lc", script], cwd=SHELL_CWD,
                                      text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      timeout=45, check=False)
                stdout = proc.stdout
                marker = "\n__RHCSA_CWD__"
                if marker in stdout:
                    stdout, new_cwd = stdout.rsplit(marker, 1)
                    new_cwd = new_cwd.strip()
                    if os.path.isdir(new_cwd):
                        SHELL_CWD = new_cwd
                stdout, stderr = stdout[-MAX_OUTPUT:], proc.stderr[-MAX_OUTPUT:]
                self.send_json(200, {"stdout": stdout, "stderr": stderr, "exit_code": proc.returncode})
            except subprocess.TimeoutExpired as exc:
                stdout = (exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                self.send_json(200, {"stdout": stdout[-MAX_OUTPUT:], "stderr": "Command timed out after 45 seconds.", "exit_code": 124})
            return
        if route == "/api/check":
            try:
                number = int(payload.get("question", -1))
                self.send_json(200, {"complete": check_task(number)})
            except Exception as exc:
                self.send_json(200, {"complete": False, "detail": str(exc)})
            return
        self.send_error(404)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Host the RHCSA EX200 practice lab")
    parser.add_argument("--host", default=os.environ.get("RHCSA_HOST", HOST))
    parser.add_argument("--port", type=int, default=int(os.environ.get("RHCSA_PORT", str(PORT))))
    parser.add_argument("--tls-cert", default=os.environ.get("RHCSA_TLS_CERT"))
    parser.add_argument("--tls-key", default=os.environ.get("RHCSA_TLS_KEY"))
    parser.add_argument("--auth-user", default=os.environ.get("RHCSA_AUTH_USER"))
    parser.add_argument("--auth-password-file", default=os.environ.get("RHCSA_AUTH_PASSWORD_FILE"))
    args = parser.parse_args()

    try:
        is_loopback = ipaddress.ip_address(args.host).is_loopback
    except ValueError:
        is_loopback = args.host.lower() == "localhost"
    if not is_loopback and not all((args.tls_cert, args.tls_key, args.auth_user, args.auth_password_file)):
        parser.error("non-loopback hosting requires --tls-cert, --tls-key, --auth-user, and --auth-password-file")
    if bool(args.auth_user) != bool(args.auth_password_file):
        parser.error("--auth-user and --auth-password-file must be provided together")

    if args.auth_password_file:
        with open(args.auth_password_file, "r", encoding="utf-8") as secret_file:
            AUTH_PASSWORD = secret_file.read().rstrip("\r\n")
        if not AUTH_PASSWORD:
            parser.error("the authentication password file is empty")
        AUTH_USER = args.auth_user

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    scheme = "http"
    if args.tls_cert or args.tls_key:
        if not (args.tls_cert and args.tls_key):
            parser.error("--tls-cert and --tls-key must be provided together")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.tls_cert, args.tls_key)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
        scheme = "https"
    print(f"RHCSA practice lab: {scheme}://{args.host}:{args.port}")
    print("Keep this terminal open while using the lab. Press Ctrl+C to stop.")
    httpd.serve_forever()

