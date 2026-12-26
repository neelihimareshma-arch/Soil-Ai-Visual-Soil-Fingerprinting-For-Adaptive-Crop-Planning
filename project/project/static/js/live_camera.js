/**
 * Reusable Live Soil Camera controller for SoilPrint.
 * Supports Option A: Laptop Webcam (getUserMedia)
 * and Option B: Android Mobile Camera (IP Webcam via Django OpenCV backend).
 */
(function (window) {
  "use strict";

  const EXAMPLE_URL = "http://192.168.1.105:8080/video";

  function getCookie(name) {
    const match = document.cookie.match(new RegExp("(?:^|;\\s*)" + name + "=([^;]*)"));
    return match ? decodeURIComponent(match[1]) : "";
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function clientPrevalidateIpUrl(raw) {
    const val = (raw || "").trim();
    if (!val) {
      return {
        ok: false,
        error: "Enter your phone's IP address and port.",
        hint: "Example: " + EXAMPLE_URL,
      };
    }
    if (/[\s,;]+/.test(val)) {
      return {
        ok: false,
        error: "Invalid camera input: multiple addresses or spaces detected (IPv4 and IPv6 cannot be combined).",
        hint: "Enter only one single local Wi-Fi IPv4 address with port, e.g. " + EXAMPLE_URL,
      };
    }
    if (val.includes("://")) {
      const scheme = val.split("://", 1)[0].toLowerCase();
      if (scheme !== "http" && scheme !== "https") {
        return {
          ok: false,
          error: "Unsupported protocol '" + scheme + "://'. Use http:// or https://.",
          hint: "Example: " + EXAMPLE_URL,
        };
      }
    }
    return { ok: true };
  }

  class SoilLiveCamera {
    constructor(options) {
      this.root = options.root;
      if (!this.root) return;

      this.urls = options.urls || {};
      this.onCaptured = options.onCaptured || null;
      this.onCleared = options.onCleared || null;
      this.onPredictionSuccess = options.onPredictionSuccess || null;
      this.getExtraFormData = options.getExtraFormData || null;
      this.autoSubmitOnPredict = options.autoSubmitOnPredict !== false;

      // DOM elements inside root (by data-cam-role attributes)
      this.sourceRadios = this.root.querySelectorAll('[data-cam-role="source-radio"]');
      this.ipConfigBox = this.root.querySelector('[data-cam-role="ip-config"]');
      this.ipUrlInput = this.root.querySelector('[data-cam-role="ip-url"]');
      this.statusBadge = this.root.querySelector('[data-cam-role="status-badge"]');
      this.statusDot = this.root.querySelector('[data-cam-role="status-dot"]');
      this.statusText = this.root.querySelector('[data-cam-role="status-text"]');
      this.errorBox = this.root.querySelector('[data-cam-role="error-box"]');
      this.errorText = this.root.querySelector('[data-cam-role="error-text"]');
      this.errorHint = this.root.querySelector('[data-cam-role="error-hint"]');
      this.warningBox = this.root.querySelector('[data-cam-role="warning-box"]');
      this.warningText = this.root.querySelector('[data-cam-role="warning-text"]');

      this.startBtn = this.root.querySelector('[data-cam-role="start-btn"]');
      this.stopBtn = this.root.querySelector('[data-cam-role="stop-btn"]');
      this.captureBtn = this.root.querySelector('[data-cam-role="capture-btn"]');
      this.retakeBtn = this.root.querySelector('[data-cam-role="retake-btn"]');
      this.predictBtn = this.root.querySelector('[data-cam-role="predict-btn"]');

      this.livePlaceholder = this.root.querySelector('[data-cam-role="live-placeholder"]');
      this.laptopVideo = this.root.querySelector('[data-cam-role="laptop-video"]');
      this.ipLiveImg = this.root.querySelector('[data-cam-role="ip-live-img"]');
      this.captureCanvas = this.root.querySelector('[data-cam-role="capture-canvas"]');

      this.capturedPlaceholder = this.root.querySelector('[data-cam-role="captured-placeholder"]');
      this.capturedImg = this.root.querySelector('[data-cam-role="captured-img"]');
      this.capturedMeta = this.root.querySelector('[data-cam-role="captured-meta"]');
      this.loadingBox = this.root.querySelector('[data-cam-role="loading-box"]');

      this.source = "laptop";
      this.isLive = false;
      this.laptopStream = null;
      this.ipPollTimer = null;
      this.ipPollingActive = false;
      this.ipFrameObjUrl = null;
      this.capturedBlob = null;
      this.capturedObjUrl = null;
      this.capturedMethod = "";
      this.isPredicting = false;

      this._bindEvents();
      this._syncSourceUI();
      this._setStatus("disconnected", "Disconnected");
    }

    getCsrfToken() {
      const inp = this.root.querySelector('input[name="csrfmiddlewaretoken"]') || document.querySelector('input[name="csrfmiddlewaretoken"]');
      return (inp && inp.value) || getCookie("csrftoken") || "";
    }

    _bindEvents() {
      this.sourceRadios.forEach((radio) => {
        radio.addEventListener("change", async () => {
          if (!radio.checked) return;
          const next = radio.value === "ip" ? "ip" : "laptop";
          if (next === this.source) return;
          await this.stopCamera({ silent: true });
          this.source = next;
          this._clearError();
          this._clearWarning();
          this._syncSourceUI();
        });
      });

      if (this.ipUrlInput) {
        this.ipUrlInput.addEventListener("input", () => {
          this._clearError();
          this._clearWarning();
        });
      }

      this.startBtn?.addEventListener("click", () => this.startCamera());
      this.stopBtn?.addEventListener("click", () => this.stopCamera());
      this.captureBtn?.addEventListener("click", () => this.captureImage());
      this.retakeBtn?.addEventListener("click", () => this.retakeImage());
      if (this.predictBtn && this.autoSubmitOnPredict) {
        this.predictBtn.addEventListener("click", () => this.predictCapturedImage());
      }

      window.addEventListener("beforeunload", () => {
        if (this.source === "ip" && this.isLive && this.urls.ipStop) {
          try {
            const form = new FormData();
            form.append("csrfmiddlewaretoken", this.getCsrfToken());
            navigator.sendBeacon(this.urls.ipStop, form);
          } catch (_) {}
        }
        if (this.laptopStream) {
          this.laptopStream.getTracks().forEach((t) => t.stop());
        }
      });
    }

    _syncSourceUI() {
      if (this.ipConfigBox) {
        this.ipConfigBox.classList.toggle("d-none", this.source !== "ip");
      }
      if (this.livePlaceholder) {
        const msgEl = this.livePlaceholder.querySelector('[data-cam-role="placeholder-hint"]');
        if (msgEl) {
          msgEl.textContent =
            this.source === "ip"
              ? "Enter your phone IP Webcam URL and click Start Camera."
              : "Click Start Camera and allow webcam permission to preview soil.";
        }
      }
    }

    _setStatus(state, label) {
      if (this.statusText) this.statusText.textContent = label;
      if (this.statusBadge) {
        this.statusBadge.classList.remove(
          "bg-secondary-subtle", "text-secondary-emphasis",
          "bg-warning-subtle", "text-warning-emphasis",
          "bg-success-subtle", "text-success-emphasis",
          "bg-danger-subtle", "text-danger-emphasis",
          "bg-info-subtle", "text-info-emphasis"
        );
        if (state === "connected") {
          this.statusBadge.classList.add("bg-success-subtle", "text-success-emphasis");
        } else if (state === "connecting") {
          this.statusBadge.classList.add("bg-warning-subtle", "text-warning-emphasis");
        } else if (state === "captured") {
          this.statusBadge.classList.add("bg-info-subtle", "text-info-emphasis");
        } else if (state === "error") {
          this.statusBadge.classList.add("bg-danger-subtle", "text-danger-emphasis");
        } else {
          this.statusBadge.classList.add("bg-secondary-subtle", "text-secondary-emphasis");
        }
      }
      if (this.statusDot) {
        this.statusDot.className = "cam-status-dot " + state;
      }
    }

    _showError(message, hint = "") {
      if (this.errorBox && this.errorText) {
        this.errorText.textContent = message;
        if (this.errorHint) {
          this.errorHint.textContent = hint || "";
          this.errorHint.classList.toggle("d-none", !hint);
        }
        this.errorBox.classList.remove("d-none");
      } else if (window.showToast) {
        window.showToast(message, "error");
      }
    }

    _clearError() {
      if (this.errorBox) this.errorBox.classList.add("d-none");
    }

    _showWarning(message) {
      if (this.warningBox && this.warningText && message) {
        this.warningText.textContent = message;
        this.warningBox.classList.remove("d-none");
      }
    }

    _clearWarning() {
      if (this.warningBox) this.warningBox.classList.add("d-none");
    }

    _updateButtons() {
      const hasCapture = !!(this.capturedBlob && this.capturedBlob.size > 0);
      if (this.startBtn) this.startBtn.disabled = this.isLive || this.isPredicting;
      if (this.stopBtn) this.stopBtn.disabled = !this.isLive || this.isPredicting;
      if (this.captureBtn) this.captureBtn.disabled = !this.isLive || this.isPredicting;
      if (this.retakeBtn) this.retakeBtn.classList.toggle("d-none", !hasCapture);
      if (this.retakeBtn) this.retakeBtn.disabled = this.isPredicting;
      if (this.predictBtn) this.predictBtn.disabled = !hasCapture || this.isPredicting;
    }

    _clearCaptured() {
      this.capturedBlob = null;
      this.capturedMethod = "";
      if (this.capturedObjUrl) {
        URL.revokeObjectURL(this.capturedObjUrl);
        this.capturedObjUrl = null;
      }
      if (this.capturedImg) {
        this.capturedImg.src = "";
        this.capturedImg.classList.add("d-none");
      }
      if (this.capturedPlaceholder) {
        this.capturedPlaceholder.classList.remove("d-none");
      } else if (!this.isLive) {
        this.livePlaceholder?.classList.remove("d-none");
      }
      if (this.capturedMeta) {
        this.capturedMeta.textContent = "";
      }
      if (this.onCleared) this.onCleared();
      this._updateButtons();
    }

    setCapturedFilePreview(url, labelText) {
      if (this.capturedImg) {
        this.capturedImg.src = url;
        this.capturedImg.classList.remove("d-none");
      }
      if (this.capturedPlaceholder) {
        this.capturedPlaceholder.classList.add("d-none");
      } else {
        this.livePlaceholder?.classList.add("d-none");
      }
      if (this.capturedMeta) {
        this.capturedMeta.textContent = labelText || "";
      }
    }

    async startCamera() {
      this._clearError();
      this._clearWarning();
      if (this.isLive) return;

      if (this.source === "laptop") {
        await this._startLaptopCamera();
      } else {
        await this._startIpCamera();
      }
    }

    async _startLaptopCamera() {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        this._setStatus("error", "Webcam unavailable");
        this._showError(
          "Laptop webcam API is unavailable in this browser.",
          "Open SoilPrint over http://127.0.0.1:8000, http://localhost:8000, or HTTPS, or switch to Mobile IP Webcam."
        );
        return;
      }

      this._setStatus("connecting", "Requesting camera permission...");
      try {
        let stream;
        try {
          stream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 720 } },
            audio: false,
          });
        } catch (constraintErr) {
          if (constraintErr && (constraintErr.name === "OverconstrainedError" || constraintErr.name === "ConstraintNotSatisfiedError")) {
            stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
          } else {
            throw constraintErr;
          }
        }

        this.laptopStream = stream;
        const [videoTrack] = stream.getVideoTracks();
        if (videoTrack) {
          videoTrack.addEventListener("ended", () => {
            if (this.isLive && this.source === "laptop") {
              this.stopCamera({ silent: true });
              this._setStatus("error", "Camera disconnected");
              this._showError("Laptop webcam disconnected unexpectedly. Reconnect your camera and click Start Camera.");
            }
          });
        }

        if (!this.capturedPlaceholder && this.capturedImg) {
          this.capturedImg.classList.add("d-none");
        }
        if (this.laptopVideo) {
          this.laptopVideo.srcObject = stream;
          await this.laptopVideo.play().catch(() => {});
          this.laptopVideo.classList.remove("d-none");
        }
        this.ipLiveImg?.classList.add("d-none");
        this.livePlaceholder?.classList.add("d-none");

        this.isLive = true;
        this._setStatus("connected", "Connected (Laptop Webcam)");
        this._updateButtons();
      } catch (err) {
        this.isLive = false;
        const name = (err && err.name) || "";
        let msg = "Could not start laptop webcam.";
        let hint = "Verify browser permissions and try again, or use Mobile IP Webcam.";
        if (name === "NotAllowedError" || name === "PermissionDeniedError") {
          msg = "Webcam permission was denied.";
          hint = "Allow camera access in your browser's address bar lock/camera icon and click Start Camera again.";
        } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
          msg = "No webcam detected on this laptop.";
          hint = "Connect a camera or switch Camera Source to Mobile IP Webcam.";
        } else if (name === "NotReadableError" || name === "TrackStartError") {
          msg = "Laptop webcam is already in use by another application.";
          hint = "Close other video apps or browser tabs using the camera and retry.";
        } else if (name === "SecurityError") {
          msg = "Browser blocked camera access on an insecure origin.";
          hint = "Access the app via http://127.0.0.1:8000 or HTTPS.";
        } else if (err && err.message) {
          msg = "Could not access laptop webcam: " + err.message;
        }
        this._setStatus("error", "Camera Error");
        this._showError(msg, hint);
        this._updateButtons();
      }
    }

    async _startIpCamera() {
      const rawUrl = this.ipUrlInput ? this.ipUrlInput.value : "";
      const precheck = clientPrevalidateIpUrl(rawUrl);
      if (!precheck.ok) {
        this._setStatus("error", "Invalid Camera URL");
        this._showError(precheck.error, precheck.hint);
        return;
      }

      this._setStatus("connecting", "Connecting to IP Webcam...");
      if (this.startBtn) this.startBtn.disabled = true;

      try {
        const resp = await fetch(this.urls.ipConnect, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": this.getCsrfToken(),
            "X-Requested-With": "XMLHttpRequest",
          },
          body: JSON.stringify({ camera_url: rawUrl.trim() }),
        });
        const data = await this._readJsonSafe(resp);
        if (!resp.ok || !data.ok) {
          this._setStatus("error", "Connection Failed");
          this._showError(
            data.error || "Unable to connect to IP Webcam server.",
            data.hint || "Verify IP Webcam is running on the same Wi-Fi network."
          );
          this._updateButtons();
          return;
        }

        if (data.network_warning) {
          this._showWarning(data.network_warning);
        }

        this.isLive = true;
        this.ipPollingActive = true;
        if (!this.capturedPlaceholder && this.capturedImg) {
          this.capturedImg.classList.add("d-none");
        }
        this.laptopVideo?.classList.add("d-none");
        this.livePlaceholder?.classList.add("d-none");
        this.ipLiveImg?.classList.remove("d-none");

        const resText = data.width && data.height ? ` (${data.width}x${data.height})` : "";
        this._setStatus("connected", "Connected (Mobile IP Webcam)" + resText);
        this._updateButtons();
        this._pollIpFrame();
      } catch (err) {
        this.isLive = false;
        this._setStatus("error", "Connection Error");
        this._showError(
          err.message || "Network error while contacting Django camera service.",
          "Verify the Django server is running and try again."
        );
        this._updateButtons();
      }
    }

    async _pollIpFrame() {
      if (!this.ipPollingActive || !this.isLive || this.source !== "ip") return;

      try {
        const resp = await fetch(`${this.urls.ipFrame}?t=${Date.now()}`, {
          cache: "no-store",
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (!this.ipPollingActive) return;

        if (resp.ok) {
          const blob = await resp.blob();
          if (blob && blob.size > 0 && this.ipLiveImg) {
            const nextUrl = URL.createObjectURL(blob);
            if (this.ipFrameObjUrl) URL.revokeObjectURL(this.ipFrameObjUrl);
            this.ipFrameObjUrl = nextUrl;
            this.ipLiveImg.src = nextUrl;
          }
          this.ipPollTimer = setTimeout(() => this._pollIpFrame(), 95);
          return;
        }

        const errData = await this._readJsonSafe(resp);
        if (errData.code === "buffering") {
          this.ipPollTimer = setTimeout(() => this._pollIpFrame(), 240);
          return;
        }

        await this.stopCamera({ silent: true });
        this._setStatus("error", "Mobile Camera Disconnected");
        this._showError(
          errData.error || "Mobile IP Webcam stream disconnected.",
          errData.hint || "Check IP Webcam on your phone and Wi-Fi connection."
        );
      } catch (_) {
        if (!this.ipPollingActive) return;
        await this.stopCamera({ silent: true });
        this._setStatus("error", "Stream Interrupted");
        this._showError("Lost connection to live mobile camera stream.", "Check your Wi-Fi connection and restart the camera.");
      }
    }

    async stopCamera(opts = {}) {
      this.ipPollingActive = false;
      if (this.ipPollTimer) {
        clearTimeout(this.ipPollTimer);
        this.ipPollTimer = null;
      }
      if (this.ipFrameObjUrl) {
        URL.revokeObjectURL(this.ipFrameObjUrl);
        this.ipFrameObjUrl = null;
      }

      if (this.laptopStream) {
        this.laptopStream.getTracks().forEach((t) => t.stop());
        this.laptopStream = null;
      }
      if (this.laptopVideo) {
        this.laptopVideo.srcObject = null;
        this.laptopVideo.classList.add("d-none");
      }
      if (this.ipLiveImg) {
        this.ipLiveImg.src = "";
        this.ipLiveImg.classList.add("d-none");
      }
      const hasSharedPreview =
        !this.capturedPlaceholder && this.capturedImg && !this.capturedImg.classList.contains("d-none");
      if (!hasSharedPreview) {
        this.livePlaceholder?.classList.remove("d-none");
      }

      const wasIpLive = this.isLive && this.source === "ip";
      this.isLive = false;

      if (wasIpLive && this.urls.ipStop) {
        try {
          await fetch(this.urls.ipStop, {
            method: "POST",
            headers: {
              "X-CSRFToken": this.getCsrfToken(),
              "X-Requested-With": "XMLHttpRequest",
            },
          });
        } catch (_) {}
      }

      if (!opts.silent) {
        if (this.capturedBlob) {
          this._setStatus("captured", "Captured (Ready to Predict)");
        } else {
          this._setStatus("disconnected", "Disconnected");
        }
      }
      this._updateButtons();
    }

    async captureImage() {
      this._clearError();
      if (!this.isLive) {
        this._showError("Start the camera before capturing a soil image.");
        return;
      }

      if (this.source === "laptop") {
        await this._captureFromLaptop();
      } else {
        await this._captureFromIp();
      }
    }

    async _captureFromLaptop() {
      const video = this.laptopVideo;
      const canvas = this.captureCanvas;
      if (!video || !canvas || !this.laptopStream || video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
        this._showError("Laptop camera frame is not ready yet. Wait a second and click Capture again.");
        return;
      }

      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);

      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
      if (!blob || blob.size <= 0) {
        this._showError("Captured image was empty. Please retake the photo.");
        return;
      }

      this._setCapturedBlob(blob, "Laptop Webcam", `${canvas.width}x${canvas.height} · Laptop Webcam`);
      await this.stopCamera({ silent: true });
      this._setStatus("captured", "Captured (Laptop Webcam)");
      if (window.showToast) window.showToast("Soil image captured from laptop webcam.", "info");
    }

    async _captureFromIp() {
      const rawUrl = this.ipUrlInput ? this.ipUrlInput.value.trim() : "";
      if (this.captureBtn) this.captureBtn.disabled = true;

      try {
        const resp = await fetch(this.urls.ipCapture, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": this.getCsrfToken(),
            "X-Requested-With": "XMLHttpRequest",
          },
          body: JSON.stringify({ camera_url: rawUrl }),
        });

        if (!resp.ok) {
          const err = await this._readJsonSafe(resp);
          this._showError(err.error || "Could not capture image from mobile IP Webcam.", err.hint || "");
          return;
        }

        const blob = await resp.blob();
        if (!blob || blob.size <= 0) {
          this._showError("Captured mobile camera image is empty. Please try again.");
          return;
        }

        const w = resp.headers.get("X-Image-Width") || "";
        const h = resp.headers.get("X-Image-Height") || "";
        const dims = w && h ? `${w}x${h} · ` : "";
        this._setCapturedBlob(blob, "Mobile IP Webcam", `${dims}Mobile IP Webcam`);
        await this.stopCamera({ silent: true });
        this._setStatus("captured", "Captured (Mobile IP Webcam)");
        if (window.showToast) window.showToast("Soil image captured from mobile IP Webcam.", "info");
      } catch (err) {
        this._showError(err.message || "Failed to capture image from mobile camera.");
      } finally {
        this._updateButtons();
      }
    }

    _setCapturedBlob(blob, methodLabel, metaLabel) {
      this._clearCaptured();
      this.capturedBlob = blob;
      this.capturedMethod = methodLabel;
      this.capturedObjUrl = URL.createObjectURL(blob);
      this.setCapturedFilePreview(this.capturedObjUrl, metaLabel);
      this._updateButtons();
      if (this.onCaptured) {
        this.onCaptured(blob, methodLabel, this.capturedObjUrl);
      }
    }

    async retakeImage() {
      this._clearError();
      this._clearCaptured();
      await this.startCamera();
    }

    async predictCapturedImage() {
      this._clearError();
      if (!this.capturedBlob || this.capturedBlob.size <= 0) {
        this._showError("Capture a valid soil image before running prediction.");
        return;
      }

      this.isPredicting = true;
      this._updateButtons();
      if (this.loadingBox) this.loadingBox.classList.remove("d-none");

      try {
        const formData = new FormData();
        const filename = this.capturedMethod === "Mobile IP Webcam" ? "ip_webcam_soil.jpg" : "laptop_webcam_soil.jpg";
        formData.set("image", this.capturedBlob, filename);
        formData.set("collection_method", this.capturedMethod || "Laptop Webcam");

        if (this.getExtraFormData) {
          const extras = this.getExtraFormData() || {};
          Object.entries(extras).forEach(([k, v]) => {
            if (v !== null && v !== undefined && String(v).trim() !== "") {
              formData.set(k, v);
            }
          });
        }

        const resp = await fetch(this.urls.detect, {
          method: "POST",
          body: formData,
          headers: {
            "X-CSRFToken": this.getCsrfToken(),
            "X-Requested-With": "XMLHttpRequest",
            Accept: "application/json",
          },
        });
        const data = await this._readJsonSafe(resp);
        if (!resp.ok) {
          throw new Error(data.error || "Prediction failed. Please verify the captured image and retry.");
        }

        if (window.showToast) {
          window.showToast(`Soil classified as ${data.soil_type} (${data.confidence}%)!`, "success");
        }
        if (this.onPredictionSuccess) {
          this.onPredictionSuccess(data);
        }
      } catch (err) {
        this._showError(err.message || "Prediction request failed.");
        if (window.showToast) window.showToast(err.message || "Prediction failed.", "error");
      } finally {
        this.isPredicting = false;
        if (this.loadingBox) this.loadingBox.classList.add("d-none");
        this._updateButtons();
      }
    }

    async _readJsonSafe(resp) {
      if (resp.redirected) {
        return { ok: false, error: "Your session expired. Please refresh and sign in again." };
      }
      const ctype = (resp.headers.get("Content-Type") || "").toLowerCase();
      if (!ctype.includes("application/json")) {
        return {
          ok: false,
          error: resp.status === 403 ? "Security validation failed (CSRF). Refresh the page and retry." : `Unexpected server response (${resp.status}).`,
        };
      }
      try {
        return await resp.json();
      } catch (_) {
        return { ok: false, error: "Invalid JSON response from server." };
      }
    }
  }

  window.SoilLiveCamera = SoilLiveCamera;
  window.SoilCameraUtils = { escapeHtml, clientPrevalidateIpUrl, EXAMPLE_URL };
})(window);
