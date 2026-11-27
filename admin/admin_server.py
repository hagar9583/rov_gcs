import json
import logging
import platform
import socketserver
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any


class _ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class BottomsideAdminServer:
    """Bottomside companion-computer admin server over a dedicated TCP port (R33)."""

    VALID_ACTIONS = {"status", "restart_service", "reboot", "power_off"}

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 14600,
        allowed_services: list[str] | None = None,
        dry_run: bool = False,
        command_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    ):
        self.host = host
        self.port = port
        self.allowed_services: set[str] = set(allowed_services or [])
        self.dry_run = dry_run
        self._run_cmd = command_runner or self._default_command_runner
        self.logger = logging.getLogger("ROV_GCS.AdminServer")


        self._start_time = time.monotonic()
        self._server: _ThreadedTCPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def bound_port(self) -> int:
        if self._server is not None:
            return self._server.server_address[1]
        return self.port

    @staticmethod
    def _default_command_runner(cmd: list[str]) -> tuple[int, str, str]:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
        except FileNotFoundError:
            return 127, "", f"Command not found: {cmd[0]}"
        except subprocess.TimeoutExpired:
            return 124, "", f"Command timed out: {' '.join(cmd)}"
        except Exception as err:
            return 1, "", str(err)

    def start(self) -> None:
        if self._server is not None:
            return

        admin_ref = self

        class RequestHandler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                raw_line = self.rfile.readline(65536)
                if not raw_line:
                    return
                response = admin_ref.process_raw_request(raw_line.decode("utf-8", errors="replace"))
                payload = (json.dumps(response) + "\n").encode("utf-8")
                self.wfile.write(payload)
                self.wfile.flush()

        self._server = _ThreadedTCPServer((self.host, self.port), RequestHandler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="BottomsideAdminServerThread",
            daemon=True,
        )
        self._thread.start()
        self.logger.info(
            "Bottomside Admin Server listening on %s:%s (dry_run=%s)",
            self.host,
            self.bound_port,
            self.dry_run,
        )

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
            self._thread = None
        self.logger.info("Bottomside Admin Server stopped.")

    def process_raw_request(self, raw_text: str) -> dict[str, Any]:
        try:
            request = json.loads(raw_text.strip())
        except json.JSONDecodeError as err:
            return {"ok": False, "error": f"Invalid JSON request: {err}"}

        if not isinstance(request, dict):
            return {"ok": False, "error": "Request must be a JSON object"}

        return self.handle_request(request)

    def handle_request(self, request: dict[str, Any]) -> dict[str, Any]:
        action = str(request.get("action", "")).strip().lower()
        if action not in self.VALID_ACTIONS:
            return {
                "ok": False,
                "action": action,
                "error": f"Unsupported action '{action}'. Allowed: {sorted(self.VALID_ACTIONS)}",
            }

        if action == "status":
            return self._handle_status()
        if action == "restart_service":
            service = str(request.get("service", "")).strip()
            return self._handle_restart_service(service)
        if action == "reboot":
            return self._handle_power_action("reboot", ["sudo", "reboot"])
        return self._handle_power_action("power_off", ["sudo", "shutdown", "-h", "now"])

    def _handle_status(self) -> dict[str, Any]:
        services_status: dict[str, str] = {}
        for svc in sorted(self.allowed_services):
            if self.dry_run:
                services_status[svc] = "active (dry_run)"
            else:
                code, out, _ = self._run_cmd(["systemctl", "is-active", svc])
                services_status[svc] = out if code == 0 and out else "inactive"

        return {
            "ok": True,
            "action": "status",
            "uptime_sec": round(time.monotonic() - self._start_time, 1),
            "platform": platform.system(),
            "dry_run": self.dry_run,
            "services": services_status,
        }

    def _handle_restart_service(self, service: str) -> dict[str, Any]:
        if not service:
            return {"ok": False, "action": "restart_service", "error": "Missing 'service' name"}

        if service not in self.allowed_services:
            self.logger.warning("Rejected non-whitelisted service restart: '%s'", service)
            return {
                "ok": False,
                "action": "restart_service",
                "service": service,
                "error": f"Service '{service}' is not in the allowed whitelist",
            }

        if self.dry_run:
            self.logger.info("[DRY-RUN] Restarting whitelisted service '%s'", service)
            return {
                "ok": True,
                "action": "restart_service",
                "service": service,
                "message": f"[dry_run] Service '{service}' restart simulated",
            }

        code, out, err = self._run_cmd(["sudo", "systemctl", "restart", service])
        if code == 0:
            self.logger.info("Restarted service '%s'", service)
            return {
                "ok": True,
                "action": "restart_service",
                "service": service,
                "message": out or f"Service '{service}' restarted successfully",
            }

        return {
            "ok": False,
            "action": "restart_service",
            "service": service,
            "error": err or f"systemctl exited with code {code}",
        }

    def _handle_power_action(self, action: str, cmd: list[str]) -> dict[str, Any]:
        if self.dry_run:
            self.logger.warning("[DRY-RUN] System %s requested", action)
            return {
                "ok": True,
                "action": action,
                "message": f"[dry_run] System {action} simulated",
            }

        self.logger.warning("Executing system %s command: %s", action, " ".join(cmd))
        code, out, err = self._run_cmd(cmd)
        if code == 0:
            return {
                "ok": True,
                "action": action,
                "message": out or f"System {action} initiated",
            }
        return {
            "ok": False,
            "action": action,
            "error": err or f"Command exited with code {code}",
        }
