/* COGNIQ - Proctoring module

   Three integrity checks that run during an exam, all of them
   privacy-conscious by design (read the notes - these are the parts an
   examiner or your guide is most likely to question):

   1. WEBCAM PRESENCE CHECK
      Uses the browser's own FaceDetector API where available, and falls
      back to a brightness-variance heuristic where it isn't. Critically,
      NO VIDEO OR IMAGE IS EVER UPLOADED - the analysis runs entirely in
      the student's browser and only a boolean-ish summary event
      ("face_absent", "multiple_faces") is sent to the server. This keeps
      the privacy story defensible: the institution never holds a video
      recording of the student's room.

   2. CLIPBOARD PRE-CHECK
      On exam start, with the student's explicit permission, we read the
      clipboard ONCE and record only its LENGTH and a SHA-256 hash - never
      the content itself. If a later paste matches that hash, it means the
      student arrived with content already copied (e.g. from an AI tool
      before the exam began), which is a meaningfully different signal from
      pasting something they wrote in another tab during the exam.
      Note for your viva: browsers only allow clipboard reads after a user
      gesture and with permission, so this check degrades gracefully to
      "not available" rather than failing the exam - that is intentional.

   3. FULLSCREEN ENFORCEMENT
      Requests fullscreen at exam start and logs every exit. Exiting is not
      blocked (you cannot reliably block it, and trying to creates a worse
      failure mode where a student gets locked out mid-exam) - it is logged
      as a signal for the teacher instead.
*/

class Proctoring {
  constructor(telemetry, options = {}) {
    this.telemetry = telemetry;
    this.videoEl = options.videoEl || null;
    this.statusEl = options.statusEl || null;
    this.clipboardHash = null;
    this.clipboardLength = 0;
    this.faceCheckInterval = null;
    this.consecutiveAbsent = 0;
    this.active = false;
  }

  // ---------- 1. WEBCAM ----------
  async startWebcam() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      this._setStatus("Camera not supported by this browser", "warn");
      this.telemetry._push(null, "proctor_camera_unavailable", { reason: "unsupported" });
      return false;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: 320, height: 240 }, audio: false,
      });
      this.stream = stream;
      if (this.videoEl) {
        this.videoEl.srcObject = stream;
        await this.videoEl.play().catch(() => {});
      }
      this.active = true;
      this._setStatus("Camera active", "ok");
      this.telemetry._push(null, "proctor_camera_started", {});
      this._startFaceLoop();
      return true;
    } catch (e) {
      this._setStatus("Camera blocked — this is logged for your teacher", "danger");
      this.telemetry._push(null, "proctor_camera_denied", { reason: e.name || "denied" });
      return false;
    }
  }

  _startFaceLoop() {
    // Check every 5s. Deliberately low-frequency: enough to catch someone
    // leaving their seat, cheap enough not to heat up a laptop mid-exam.
    this.faceCheckInterval = setInterval(() => this._checkFace(), 5000);
  }

  async _checkFace() {
    if (!this.videoEl || this.videoEl.readyState < 2) return;

    let faceCount = null;

    // Preferred path: native FaceDetector (Chrome/Edge behind a flag in some versions)
    if ("FaceDetector" in window) {
      try {
        if (!this._detector) this._detector = new window.FaceDetector({ fastMode: true });
        const faces = await this._detector.detect(this.videoEl);
        faceCount = faces.length;
      } catch (e) {
        faceCount = null;
      }
    }

    // Fallback heuristic: if we can't count faces, at least detect whether the
    // camera is seeing a static/blank frame (covered lens, student gone).
    if (faceCount === null) {
      const variance = this._frameVariance();
      if (variance !== null && variance < 60) {
        this._onAbsent("low_variance_frame");
      } else {
        this.consecutiveAbsent = 0;
      }
      return;
    }

    if (faceCount === 0) {
      this._onAbsent("no_face_detected");
    } else if (faceCount > 1) {
      this.consecutiveAbsent = 0;
      this._setStatus(`${faceCount} faces in frame — flagged`, "danger");
      this.telemetry._push(null, "proctor_multiple_faces", { count: faceCount });
    } else {
      this.consecutiveAbsent = 0;
      this._setStatus("Camera active", "ok");
    }
  }

  _onAbsent(reason) {
    this.consecutiveAbsent++;
    // Require 2 consecutive misses (~10s) before flagging, so a student
    // briefly looking down at scratch paper isn't punished for it.
    if (this.consecutiveAbsent === 2) {
      this._setStatus("Face not visible — flagged", "warn");
      this.telemetry._push(null, "proctor_face_absent", { reason });
    }
  }

  _frameVariance() {
    try {
      const c = document.createElement("canvas");
      c.width = 64; c.height = 48;
      const ctx = c.getContext("2d");
      ctx.drawImage(this.videoEl, 0, 0, 64, 48);
      const data = ctx.getImageData(0, 0, 64, 48).data;
      let sum = 0, sumSq = 0, n = 0;
      for (let i = 0; i < data.length; i += 4) {
        const lum = 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
        sum += lum; sumSq += lum * lum; n++;
      }
      const mean = sum / n;
      return (sumSq / n) - (mean * mean);
    } catch (e) {
      return null;
    }
  }

  // ---------- 2. CLIPBOARD PRE-CHECK ----------
  async clipboardPreCheck() {
    if (!navigator.clipboard || !navigator.clipboard.readText) {
      this.telemetry._push(null, "proctor_clipboard_unavailable", {});
      return { available: false };
    }
    try {
      const text = await navigator.clipboard.readText();
      this.clipboardLength = text.length;
      this.clipboardHash = await this._sha256(text);
      // Only length + hash leave the browser. Never the content.
      this.telemetry._push(null, "proctor_clipboard_precheck", {
        char_count: text.length,
        non_empty: text.trim().length > 0,
      });
      return { available: true, length: text.length };
    } catch (e) {
      this.telemetry._push(null, "proctor_clipboard_denied", {});
      return { available: false };
    }
  }

  /* Called by the exam page on every paste. Returns true if the pasted text
     matches what was already on the clipboard when the exam started. */
  async checkPasteAgainstPrecheck(questionId, pastedText) {
    if (!this.clipboardHash) return false;
    const hash = await this._sha256(pastedText);
    const preExisting = hash === this.clipboardHash;
    if (preExisting) {
      this.telemetry._push(questionId, "proctor_preexisting_paste", {
        char_count: pastedText.length,
      });
    }
    return preExisting;
  }

  async _sha256(text) {
    const buf = new TextEncoder().encode(text);
    const digest = await crypto.subtle.digest("SHA-256", buf);
    return Array.from(new Uint8Array(digest)).map(b => b.toString(16).padStart(2, "0")).join("");
  }

  // ---------- 3. FULLSCREEN ----------
  async requestFullscreen() {
    try {
      await document.documentElement.requestFullscreen();
      this.telemetry._push(null, "proctor_fullscreen_entered", {});
    } catch (e) {
      this.telemetry._push(null, "proctor_fullscreen_denied", {});
    }
    document.addEventListener("fullscreenchange", () => {
      if (!document.fullscreenElement) {
        this.telemetry._push(null, "fullscreen_exit", {});
        this._setStatus("Left fullscreen — logged", "warn");
      }
    });
  }

  _setStatus(text, level) {
    if (!this.statusEl) return;
    const colors = { ok: "var(--success)", warn: "var(--warn)", danger: "var(--danger)" };
    this.statusEl.textContent = text;
    this.statusEl.style.color = colors[level] || "var(--text-faint)";
  }

  stop() {
    if (this.faceCheckInterval) clearInterval(this.faceCheckInterval);
    if (this.stream) this.stream.getTracks().forEach(t => t.stop());
  }
}
