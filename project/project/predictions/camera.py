"""
IP Webcam URL validation, diagnostics, and OpenCV VideoCapture stream manager.

Kept strictly separate from ML prediction logic. Enforces single active
OpenCV VideoCapture per user session, non-blocking request handlers, fast
HTTP/TCP preflight diagnostics, and automatic resource cleanup.
"""

from __future__ import annotations

import atexit
import ipaddress
import re
import threading
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

import cv2
import numpy as np
import requests


EXAMPLE_CAMERA_URL = "http://192.168.1.105:8080/video"
CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$"
)
_SUPPORTED_SCHEMES = {"http", "https"}
_IDLE_TIMEOUT_SECONDS = 8.0
_CONNECT_FRAME_TIMEOUT_SECONDS = 4.0


class CameraValidationError(ValueError):
    """Raised when a user-supplied IP address or camera URL fails validation."""

    def __init__(self, message: str, *, code: str = "invalid_url", hint: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.hint = hint or f"Example valid URL: {EXAMPLE_CAMERA_URL}"


class CameraConnectionError(RuntimeError):
    """Raised when reaching or decoding frames from an IP Webcam server fails."""

    def __init__(self, message: str, *, code: str = "connection_failed", hint: str = "", status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.code = code
        self.hint = hint
        self.status_code = status_code


@dataclass(frozen=True)
class ParsedCameraURL:
    raw_input: str
    scheme: str
    host: str
    port: int
    path: str
    stream_url: str
    safe_url: str
    ip_version: Optional[int]
    is_local_network: bool
    network_warning: str = ""


def _try_parse_ip(token: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Return IPv4Address/IPv6Address if token (stripped of optional port/brackets) is an IP."""
    candidate = (token or "").strip()
    if not candidate:
        return None
    if candidate.startswith("http://") or candidate.startswith("https://"):
        try:
            candidate = urlsplit(candidate).hostname or ""
        except ValueError:
            return None
    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1:candidate.index("]")]
    elif candidate.count(":") == 1 and "." in candidate:
        # Strip trailing :port from IPv4:port token
        candidate = candidate.split(":", 1)[0]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _is_local_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> tuple[bool, str]:
    """Check whether an IP belongs to a local Wi-Fi / loopback / link-local range."""
    if ip_obj.version == 4 and ip_obj in CGNAT_NETWORK:
        return (
            False,
            f"{ip_obj} is a carrier-grade NAT address (100.64.0.0/10), typically from mobile data rather than local Wi-Fi. "
            "Use the local Wi-Fi IPv4 shown by IP Webcam (usually 192.168.x.x or 10.x.x.x).",
        )
    if ip_obj.is_loopback or ip_obj.is_link_local:
        return True, ""
    if ip_obj.is_private:
        return True, ""
    return (
        False,
        f"{ip_obj} appears to be a public/internet IP address rather than a local Wi-Fi LAN IP. "
        "Make sure your phone and laptop are connected to the same Wi-Fi network.",
    )


def validate_camera_url(raw_input: str) -> ParsedCameraURL:
    """
    Validate and normalize a user-entered mobile IP Webcam address or full HTTP URL.

    Explicitly rejects space-separated multiple addresses (such as combined IPv4 + IPv6),
    missing or out-of-range ports, invalid IP octets, and unsupported protocols.
    Automatically appends '/video' only when no stream path is provided.
    Never modifies or replaces the user's entered IP address.
    """
    if not isinstance(raw_input, str):
        raise CameraValidationError(
            "Enter a valid phone IP address and port.",
            code="empty_input",
        )

    cleaned = raw_input.strip()
    if not cleaned:
        raise CameraValidationError(
            "Enter your phone's IP address and port.",
            code="empty_input",
            hint=f"Example: {EXAMPLE_CAMERA_URL}",
        )

    # Reject spaces, commas, or semicolons (e.g. combined IPv4 + IPv6 copied from IP Webcam)
    if re.search(r"[\s,;]+", cleaned):
        tokens = [t for t in re.split(r"[\s,;]+", cleaned) if t]
        parsed_ips = [_try_parse_ip(tok) for tok in tokens]
        versions = {ip.version for ip in parsed_ips if ip is not None}
        if len(versions) > 1 or len(tokens) > 1:
            raise CameraValidationError(
                "Invalid camera input: multiple addresses detected (IPv4 and IPv6 cannot be combined).",
                code="multiple_addresses",
                hint=(
                    f"Enter only one single local Wi-Fi IPv4 address with port, for example {EXAMPLE_CAMERA_URL}. "
                    "Do not paste space-separated IPv4 and IPv6 addresses together."
                ),
            )
        raise CameraValidationError(
            "Camera address cannot contain spaces or separators.",
            code="whitespace_in_url",
            hint=f"Example: {EXAMPLE_CAMERA_URL}",
        )

    # Validate scheme or bare IP before prepending http://
    if "://" in cleaned:
        scheme = cleaned.split("://", 1)[0].lower()
        if scheme not in _SUPPORTED_SCHEMES:
            raise CameraValidationError(
                f"Unsupported protocol '{scheme}://'. IP Webcam requires an HTTP or HTTPS URL.",
                code="unsupported_scheme",
                hint=f"Example: {EXAMPLE_CAMERA_URL}",
            )
        url_for_parse = cleaned
    else:
        # Catch bare IPv4 or bare IPv6 (without port) before urlsplit
        try:
            bare_ip = ipaddress.ip_address(cleaned)
        except ValueError:
            bare_ip = None
        if bare_ip is not None:
            if bare_ip.version == 6:
                raise CameraValidationError(
                    "Missing port number for IPv6 address.",
                    code="missing_port",
                    hint="Wrap the IPv6 address in brackets and include the port, e.g. http://[fe80::1]:8080/video.",
                )
            raise CameraValidationError(
                "Missing port number. Include the IP Webcam port (usually :8080).",
                code="missing_port",
                hint=f"Example: http://{cleaned}:8080/video",
            )
        url_for_parse = f"http://{cleaned}"

    try:
        parts = urlsplit(url_for_parse)
    except ValueError as exc:
        raise CameraValidationError(
            "Enter a valid phone IP address and port.",
            code="malformed_url",
            hint=f"Example: {EXAMPLE_CAMERA_URL}",
        ) from exc

    scheme = (parts.scheme or "http").lower()
    hostname = parts.hostname
    if not hostname:
        raise CameraValidationError(
            "Enter a valid phone IP address and port.",
            code="missing_host",
            hint=f"Example: {EXAMPLE_CAMERA_URL}",
        )

    try:
        port = parts.port
    except ValueError:
        raise CameraValidationError(
            "Invalid port number. Port must be a number between 1 and 65535 (IP Webcam default is 8080).",
            code="invalid_port",
            hint=f"Example: {EXAMPLE_CAMERA_URL}",
        )

    if port is None or port < 1 or port > 65535:
        raise CameraValidationError(
            "Missing or invalid port number. Add the IP Webcam port (usually :8080).",
            code="missing_port",
            hint=f"Example: {EXAMPLE_CAMERA_URL}",
        )

    ip_version: Optional[int] = None
    is_local_network = True
    network_warning = ""

    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if ip_obj.is_unspecified or ip_obj.is_multicast:
            raise CameraValidationError(
                f"'{hostname}' is not a valid phone camera IP address.",
                code="invalid_ip",
                hint=f"Enter your phone's local Wi-Fi IPv4 address and port, e.g. {EXAMPLE_CAMERA_URL}.",
            )
        ip_version = ip_obj.version
        is_local_network, network_warning = _is_local_ip(ip_obj)
    else:
        # Reject malformed dotted-numeric IPv4 like 192.168.1.999, 192.168.1, or 192.168.1.abc
        labels = hostname.split(".")
        non_empty_labels = [lbl for lbl in labels if lbl]
        if non_empty_labels and (
            all(lbl.isdigit() for lbl in non_empty_labels)
            or (len(non_empty_labels) == 4 and sum(lbl.isdigit() for lbl in non_empty_labels) >= 3)
        ):
            raise CameraValidationError(
                f"Invalid IPv4 address '{hostname}'. Enter 4 octets between 0 and 255.",
                code="invalid_ip",
                hint=f"Example: {EXAMPLE_CAMERA_URL}",
            )
        if ":" in hostname:
            raise CameraValidationError(
                f"Invalid IPv6 address '{hostname}'.",
                code="invalid_ip",
                hint="For IPv6, wrap the address in brackets and include a port, e.g. http://[fe80::1]:8080/video.",
            )
        if hostname.lower() != "localhost" and not _HOSTNAME_RE.match(hostname):
            raise CameraValidationError(
                f"Invalid phone IP address or hostname '{hostname}'.",
                code="invalid_ip",
                hint=f"Example: {EXAMPLE_CAMERA_URL}",
            )

    path = parts.path or ""
    if path in ("", "/"):
        path = "/video"

    host_formatted = f"[{hostname}]" if ip_version == 6 else hostname
    query_suffix = f"?{parts.query}" if parts.query else ""

    safe_url = f"{scheme}://{host_formatted}:{port}{path}{query_suffix}"
    if parts.username or parts.password:
        auth = parts.username or ""
        if parts.password:
            auth = f"{auth}:{parts.password}"
        stream_url = f"{scheme}://{auth}@{host_formatted}:{port}{path}{query_suffix}"
    else:
        stream_url = safe_url

    return ParsedCameraURL(
        raw_input=cleaned,
        scheme=scheme,
        host=hostname,
        port=port,
        path=path,
        stream_url=stream_url,
        safe_url=safe_url,
        ip_version=ip_version,
        is_local_network=is_local_network,
        network_warning=network_warning,
    )


def probe_camera_endpoint(parsed: ParsedCameraURL, timeout: tuple[float, float] = (2.5, 3.5)) -> str:
    """
    Verify the IP Webcam endpoint is reachable and serves video/image media.
    Returns normalized Content-Type string. Always closes the probe socket immediately.
    """
    try:
        with requests.get(
            parsed.stream_url,
            stream=True,
            timeout=timeout,
            allow_redirects=False,
        ) as resp:
            status = resp.status_code
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()

            if status in (401, 403):
                raise CameraConnectionError(
                    f"Camera server at {parsed.host}:{parsed.port} rejected access (HTTP {status}).",
                    code="auth_required",
                    hint="Disable username/password authentication in IP Webcam settings or verify credentials.",
                    status_code=403,
                )
            if status == 404 or status >= 400:
                raise CameraConnectionError(
                    f"Connected to {parsed.host}:{parsed.port}, but stream endpoint '{parsed.path}' returned HTTP {status}.",
                    code="wrong_endpoint",
                    hint=f"IP Webcam streams video on '/video'. Try http://{parsed.host}:{parsed.port}/video.",
                    status_code=400,
                )
            if "text/html" in ctype:
                raise CameraConnectionError(
                    f"Connected to {parsed.host}:{parsed.port}, but '{parsed.path}' returned a webpage instead of a video stream.",
                    code="wrong_endpoint",
                    hint=f"Append '/video' to the URL (for example: http://{parsed.host}:{parsed.port}/video).",
                    status_code=400,
                )
            return ctype
    except CameraConnectionError:
        raise
    except requests.exceptions.ConnectTimeout as exc:
        hint = (
            "Ensure your phone and laptop are connected to the same Wi-Fi network, mobile data/VPN is off, "
            f"and IP Webcam's server is running on port {parsed.port}."
        )
        if parsed.network_warning:
            hint = f"{parsed.network_warning} {hint}"
        raise CameraConnectionError(
            f"Connection timed out reaching {parsed.host}:{parsed.port}.",
            code="timeout",
            hint=hint,
            status_code=504,
        ) from exc
    except requests.exceptions.ReadTimeout as exc:
        raise CameraConnectionError(
            f"Camera at {parsed.host}:{parsed.port} connected, but timed out before sending stream headers.",
            code="timeout",
            hint="Check that IP Webcam is actively streaming ('Start server') and retry.",
            status_code=504,
        ) from exc
    except requests.exceptions.ConnectionError as exc:
        msg_lower = str(exc).lower()
        if "refused" in msg_lower or "10061" in msg_lower:
            raise CameraConnectionError(
                f"Connection refused by {parsed.host}:{parsed.port}. IP Webcam server is not running on that port.",
                code="server_not_started",
                hint=f"Open IP Webcam on your phone, tap 'Start server', and verify port {parsed.port}.",
                status_code=502,
            ) from exc
        hint = (
            "Check that both phone and laptop are on the same Wi-Fi network, the IP address matches IP Webcam, "
            "and your firewall/router allows local device communication."
        )
        if parsed.network_warning:
            hint = f"{parsed.network_warning} {hint}"
        raise CameraConnectionError(
            f"Camera server at {parsed.host}:{parsed.port} is unreachable.",
            code="unreachable_server",
            hint=hint,
            status_code=502,
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise CameraConnectionError(
            f"Could not connect to camera at {parsed.safe_url}.",
            code="connection_failed",
            hint="Verify the camera URL, port, and Wi-Fi connection.",
            status_code=502,
        ) from exc


def _open_video_capture(stream_url: str) -> cv2.VideoCapture:
    """Open OpenCV VideoCapture with explicit FFMPEG open/read timeouts."""
    cap = cv2.VideoCapture(
        stream_url,
        cv2.CAP_FFMPEG,
        [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
            3500,
            cv2.CAP_PROP_READ_TIMEOUT_MSEC,
            3500,
        ],
    )
    if cap.isOpened():
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap
    cap.release()
    cap = cv2.VideoCapture(stream_url)
    if cap.isOpened():
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


def _encode_bgr_to_jpeg(frame: np.ndarray, quality: int = 90) -> bytes:
    """Validate frame non-emptiness and encode BGR numpy frame as JPEG bytes."""
    if frame is None or frame.size == 0 or len(frame.shape) < 2:
        raise CameraConnectionError(
            "OpenCV received an empty camera frame.",
            code="empty_frame",
            status_code=502,
        )
    h, w = frame.shape[:2]
    if h < 16 or w < 16:
        raise CameraConnectionError(
            f"Camera frame dimensions ({w}x{h}) are too small for soil analysis.",
            code="invalid_frame_dimensions",
            status_code=502,
        )
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok or buf is None or len(buf) == 0:
        raise CameraConnectionError(
            "Failed to encode camera frame as JPEG.",
            code="encode_failed",
            status_code=502,
        )
    return buf.tobytes()


class CameraStreamSession:
    """
    Single background reader session for one user's active IP Webcam connection.
    Automatically stops and releases OpenCV VideoCapture when stopped, idle, or disconnected.
    """

    def __init__(self, parsed: ParsedCameraURL, content_type: str):
        self.parsed = parsed
        self.content_type = content_type
        self.stop_event = threading.Event()
        self.first_frame_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

        self.status = "connecting"
        self.error_message = ""
        self.error_code = ""
        self.latest_frame_jpeg: Optional[bytes] = None
        self.latest_frame_ts: float = 0.0
        self.resolution: tuple[int, int] = (0, 0)
        self.frame_count: int = 0
        self.last_access_ts: float = time.monotonic()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"ipcam-{self.parsed.host}", daemon=True)
        self._thread.start()

    def touch(self) -> None:
        self.last_access_ts = time.monotonic()

    def stop(self) -> None:
        self.stop_event.set()
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.0)
        with self._lock:
            if self.status not in ("disconnected", "error"):
                self.status = "stopped"

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "status": self.status,
                "safe_url": self.parsed.safe_url,
                "width": self.resolution[0],
                "height": self.resolution[1],
                "frame_count": self.frame_count,
                "error": self.error_message,
                "code": self.error_code,
                "network_warning": self.parsed.network_warning,
            }

    def get_frame(self) -> tuple[Optional[bytes], dict]:
        self.touch()
        with self._lock:
            return self.latest_frame_jpeg, {
                "status": self.status,
                "safe_url": self.parsed.safe_url,
                "width": self.resolution[0],
                "height": self.resolution[1],
                "frame_count": self.frame_count,
                "error": self.error_message,
                "code": self.error_code,
            }

    def _run(self) -> None:
        if self.content_type.startswith("image/"):
            self._run_snapshot_loop()
        else:
            self._run_videocapture_loop()

    def _run_snapshot_loop(self) -> None:
        sess = requests.Session()
        failures = 0
        try:
            while not self.stop_event.is_set():
                if time.monotonic() - self.last_access_ts > _IDLE_TIMEOUT_SECONDS:
                    with self._lock:
                        self.status = "stopped"
                    break
                try:
                    resp = sess.get(self.parsed.stream_url, timeout=(2.5, 3.0), allow_redirects=False)
                    if resp.status_code != 200 or not resp.content:
                        raise RuntimeError(f"HTTP {resp.status_code}")
                    arr = np.frombuffer(resp.content, dtype=np.uint8)
                    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                    if frame is None or frame.size == 0:
                        raise RuntimeError("Invalid JPEG frame")
                    jpeg = _encode_bgr_to_jpeg(frame, quality=90)
                    h, w = frame.shape[:2]
                    with self._lock:
                        self.latest_frame_jpeg = jpeg
                        self.latest_frame_ts = time.monotonic()
                        self.resolution = (w, h)
                        self.frame_count += 1
                        self.status = "connected"
                        self.error_message = ""
                        self.error_code = ""
                    self.first_frame_event.set()
                    failures = 0
                except Exception:
                    failures += 1
                    if failures >= 5:
                        with self._lock:
                            self.status = "disconnected"
                            self.error_code = "stream_disconnected"
                            self.error_message = (
                                f"Lost connection to IP Webcam at {self.parsed.host}:{self.parsed.port}. "
                                "Verify the phone server is still running."
                            )
                        self.first_frame_event.set()
                        break
                self.stop_event.wait(0.08)
        finally:
            sess.close()

    def _run_videocapture_loop(self) -> None:
        cap: Optional[cv2.VideoCapture] = None
        failures = 0
        try:
            cap = _open_video_capture(self.parsed.stream_url)
            if not cap or not cap.isOpened():
                with self._lock:
                    self.status = "error"
                    self.error_code = "opencv_open_failed"
                    self.error_message = (
                        f"OpenCV could not open video stream at {self.parsed.safe_url}. "
                        "Ensure IP Webcam is running and streaming on '/video'."
                    )
                self.first_frame_event.set()
                return

            while not self.stop_event.is_set():
                if time.monotonic() - self.last_access_ts > _IDLE_TIMEOUT_SECONDS:
                    with self._lock:
                        self.status = "stopped"
                    break

                ret, frame = cap.read()
                if not ret or frame is None or frame.size == 0:
                    failures += 1
                    if failures >= 6 or not cap.isOpened():
                        with self._lock:
                            self.status = "disconnected"
                            self.error_code = "frame_read_failed"
                            self.error_message = (
                                "Mobile camera disconnected or OpenCV could not read frames from the stream."
                            )
                        self.first_frame_event.set()
                        break
                    self.stop_event.wait(0.08)
                    continue

                jpeg = _encode_bgr_to_jpeg(frame, quality=90)
                h, w = frame.shape[:2]
                with self._lock:
                    self.latest_frame_jpeg = jpeg
                    self.latest_frame_ts = time.monotonic()
                    self.resolution = (w, h)
                    self.frame_count += 1
                    self.status = "connected"
                    self.error_message = ""
                    self.error_code = ""
                self.first_frame_event.set()
                failures = 0
                self.stop_event.wait(0.03)
        except Exception as exc:
            with self._lock:
                self.status = "error"
                self.error_code = "stream_error"
                self.error_message = f"Camera stream error: {exc}"
            self.first_frame_event.set()
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass


class CameraStreamManager:
    """Registry managing at most one active IP Webcam session per user key."""

    def __init__(self):
        self._lock = threading.RLock()
        self._sessions: dict[str, CameraStreamSession] = {}

    def start_session(self, key: str, raw_url: str) -> dict:
        parsed = validate_camera_url(raw_url)
        content_type = probe_camera_endpoint(parsed)

        with self._lock:
            existing = self._sessions.pop(key, None)
        if existing is not None:
            existing.stop()

        session = CameraStreamSession(parsed, content_type)
        with self._lock:
            self._sessions[key] = session
        session.start()

        session.first_frame_event.wait(timeout=_CONNECT_FRAME_TIMEOUT_SECONDS)
        snap = session.snapshot()
        if snap["status"] != "connected" or session.latest_frame_jpeg is None:
            self.stop_session(key)
            raise CameraConnectionError(
                snap["error"] or f"OpenCV could not read frames from {parsed.safe_url} within timeout.",
                code=snap["code"] or "frame_read_failed",
                hint=f"Verify IP Webcam is streaming at {parsed.safe_url} and try again.",
                status_code=502,
            )
        return snap

    def get_frame(self, key: str) -> tuple[bytes, dict]:
        with self._lock:
            session = self._sessions.get(key)
        if session is None:
            raise CameraConnectionError(
                "No active mobile camera session. Click Start Camera first.",
                code="no_active_session",
                status_code=404,
            )
        jpeg, meta = session.get_frame()
        if meta["status"] in ("disconnected", "error"):
            self.stop_session(key)
            raise CameraConnectionError(
                meta["error"] or "Mobile camera stream disconnected.",
                code=meta["code"] or "stream_disconnected",
                status_code=503,
            )
        if meta["status"] == "stopped":
            self.stop_session(key)
            raise CameraConnectionError(
                "Mobile camera session stopped due to inactivity.",
                code="session_stopped",
                status_code=409,
            )
        if jpeg is None:
            raise CameraConnectionError(
                "Waiting for camera frame...",
                code="buffering",
                status_code=503,
            )
        return jpeg, meta

    def get_status(self, key: str) -> dict:
        with self._lock:
            session = self._sessions.get(key)
        if session is None:
            return {"status": "stopped", "connected": False}
        snap = session.snapshot()
        snap["connected"] = snap["status"] == "connected"
        return snap

    def capture_frame_jpeg(self, key: str, raw_url: str | None = None) -> tuple[bytes, tuple[int, int], ParsedCameraURL | None]:
        """
        Capture a single valid JPEG frame from the active session (reusing the open
        VideoCapture without opening a duplicate connection), or perform a one-shot
        validated VideoCapture open-read-release if no active session is running.
        """
        parsed_req = validate_camera_url(raw_url) if raw_url else None

        with self._lock:
            session = self._sessions.get(key)

        if session is not None and (parsed_req is None or session.parsed.safe_url == parsed_req.safe_url):
            jpeg, meta = session.get_frame()
            is_fresh = (time.monotonic() - session.latest_frame_ts) < 2.5
            if meta["status"] == "connected" and jpeg is not None and is_fresh:
                return jpeg, session.resolution, session.parsed

        if not raw_url:
            raise CameraConnectionError(
                "Mobile camera is not connected. Start the camera before capturing an image.",
                code="no_active_session",
                status_code=400,
            )

        parsed = validate_camera_url(raw_url)
        content_type = probe_camera_endpoint(parsed)

        if content_type.startswith("image/"):
            resp = requests.get(parsed.stream_url, timeout=(2.5, 4.0), allow_redirects=False)
            if resp.status_code != 200 or not resp.content:
                raise CameraConnectionError(
                    "Camera returned an empty snapshot image.",
                    code="empty_frame",
                    status_code=502,
                )
            arr = np.frombuffer(resp.content, dtype=np.uint8)
            frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if frame is None:
                raise CameraConnectionError("Could not decode snapshot image.", code="decode_failed", status_code=502)
            jpeg = _encode_bgr_to_jpeg(frame, quality=92)
            h, w = frame.shape[:2]
            return jpeg, (w, h), parsed

        cap: Optional[cv2.VideoCapture] = None
        try:
            cap = _open_video_capture(parsed.stream_url)
            if not cap or not cap.isOpened():
                raise CameraConnectionError(
                    f"OpenCV could not open camera stream at {parsed.safe_url}.",
                    code="opencv_open_failed",
                    status_code=502,
                )
            ret, frame = cap.read()
            if not ret or frame is None or frame.size == 0:
                raise CameraConnectionError(
                    "OpenCV connected but could not capture a frame from the mobile camera.",
                    code="frame_read_failed",
                    status_code=502,
                )
            jpeg = _encode_bgr_to_jpeg(frame, quality=92)
            h, w = frame.shape[:2]
            return jpeg, (w, h), parsed
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass

    def stop_session(self, key: str) -> bool:
        with self._lock:
            session = self._sessions.pop(key, None)
        if session is not None:
            session.stop()
            return True
        return False

    def stop_all(self) -> None:
        with self._lock:
            keys = list(self._sessions.keys())
        for key in keys:
            self.stop_session(key)


camera_manager = CameraStreamManager()
atexit.register(camera_manager.stop_all)
