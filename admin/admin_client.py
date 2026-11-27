import json
import logging
import socket
import threading
from typing import Any

from core.interfaces import IEventBus


class AdminClient:
    """Topside GCS client for sending admin commands to the bottomside ROV server (R34)."""

    SUPPORTED_COMMANDS = {"power_off", "reboot", "status", "restart_service"}

    def __init__(
        self,
        event_bus: IEventBus,
        rov_ip: str = "192.168.2.2",
        admin_port: int = 14600,
        timeout_sec: float = 3.0,
        allowed_services: list[str] | None = None,
        key_bindings: dict[str, str] | None = None,
    ):
        self.bus = event_bus
        self.rov_ip = rov_ip
        self.admin_port = admin_port
        self.timeout_sec = timeout_sec
        self.allowed_services: set[str] = set(allowed_services or [])
        self.key_bindings = {k.lower(): v.lower() for k, v in (key_bindings or {}).items()}
        self.logger = logging.getLogger("ROV_GCS.AdminClient")

        self.bus.subscribe("KEY_DOWN", self._on_key_down)

    # --- Public R34 Command API (Non-blocking / Async via EventBus) ---

    def request_status(self) -> None:
        self._send_async({"action": "status"})

    def request_reboot(self) -> None:
        self._send_async({"action": "reboot"})

    def request_power_off(self) -> None:
        self._send_async({"action": "power_off"})

    def request_restart_service(self, service: str) -> None:
        svc = service.strip()
        if self.allowed_services and svc not in self.allowed_services:
            self.bus.publish(
                "ADMIN_ERROR",
                {
                    "action": "restart_service",
                    "service": svc,
                    "error": f"Service '{svc}' is not in client whitelist: {sorted(self.allowed_services)}",
                },
            )
            return
        self._send_async({"action": "restart_service", "service": svc})

    # --- Keyboard Shortcut Bridge ---

    def _on_key_down(self, data: dict[str, Any]) -> None:
        key = data.get("key", "").lower()
        binding = self.key_bindings.get(key)
        if not binding:
            return

        if binding == "status":
            self.request_status()
        elif binding == "reboot":
            self.request_reboot()
        elif binding == "power_off":
            self.request_power_off()
        elif binding.startswith("restart:"):
            service_name = binding.split(":", 1)[1].strip()
            self.request_restart_service(service_name)


    # --- Socket Transport ---

    def _send_async(self, payload: dict[str, Any]) -> None:
        thread = threading.Thread(
            target=self._execute_request,
            args=(payload,),
            name=f"AdminReq-{payload.get('action', 'cmd')}",
            daemon=True,
        )
        thread.start()

    def _execute_request(self, payload: dict[str, Any]) -> None:
        response = self.send_sync(payload)
        if response.get("ok"):
            self.bus.publish("ADMIN_RESPONSE", response)
        else:
            self.bus.publish("ADMIN_ERROR", response)

    def send_sync(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Send a single JSON-line command over TCP and return the parsed JSON response."""
        action = str(payload.get("action", "")).lower()
        if action not in self.SUPPORTED_COMMANDS:
            return {
                "ok": False,
                "action": action,
                "error": f"Unsupported admin command '{action}'",
            }

        raw_msg = (json.dumps(payload) + "\n").encode("utf-8")
        try:
            with socket.create_connection((self.rov_ip, self.admin_port), timeout=self.timeout_sec) as sock:
                sock.settimeout(self.timeout_sec)
                sock.sendall(raw_msg)

                chunks: list[bytes] = []
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if b"\n" in chunk:
                        break

                raw_reply = b"".join(chunks).decode("utf-8", errors="replace").strip()
                if not raw_reply:
                    return {"ok": False, "action": action, "error": "Empty response from bottomside admin server"}
                return json.loads(raw_reply)

        except (OSError, json.JSONDecodeError) as err:
            return {
                "ok": False,
                "action": action,
                "error": f"Admin connection failed ({self.rov_ip}:{self.admin_port}): {err}",
            }
