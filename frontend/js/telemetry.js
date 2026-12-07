/* COGNIQ - Enhanced client-side telemetry capture (v2)
 *
 * Records behavioural signals WITHOUT capturing content:
 *   - Keystrokes counted (not content)
 *   - Paste events with size
 *   - Delete bursts (revision proxy)
 *   - Focus / tab-switch / visibility loss
 *   - Right-click attempts (context menu probing)
 *   - DevTools open detection (window size change heuristic)
 *   - Copy without paste (copied from exam to somewhere else)
 *   - Rapid large-paste (whole-answer paste in one go)
 *   - Keyboard shortcut usage (Ctrl+A, Ctrl+C, Ctrl+V)
 *
 * Events are batched locally and flushed every FLUSH_MS.
 */

class ExamTelemetry {
  constructor(submissionId) {
    this.submissionId = submissionId;
    this.buffer = [];
    this.deleteStreak = {};     // questionId -> consecutive delete count
    this.copyStreak   = {};     // questionId -> chars copied without paste
    this.FLUSH_MS = 3000;       // slightly faster flush for more real-time monitoring
    this._startFlushLoop();
    this._bindFocusEvents();
    this._bindDevToolsDetection();
    this._bindContextMenuDetection();
    this._startActivityHeartbeat();
    this._lastActivity = Date.now();
  }

  _push(questionId, eventType, payload = {}) {
    this.buffer.push({
      question_id: questionId,
      event_type: eventType,
      payload,
      client_timestamp: new Date().toISOString(),
    });
  }

  onKeydown(questionId, key, ctrlKey, metaKey) {
    this._lastActivity = Date.now();
    this._push(questionId, "keystroke", {});

    // Track delete bursts (revision signal)
    if (key === "Backspace" || key === "Delete") {
      this.deleteStreak[questionId] = (this.deleteStreak[questionId] || 0) + 1;
      if (this.deleteStreak[questionId] === 5) {
        this._push(questionId, "delete_burst", {});
      }
    } else {
      this.deleteStreak[questionId] = 0;
    }

    // Track keyboard shortcuts
    const mod = ctrlKey || metaKey;
    if (mod) {
      if (key === "a" || key === "A") this._push(questionId, "shortcut_select_all", {});
      if (key === "c" || key === "C") {
        this._push(questionId, "shortcut_copy", {});
        // Start tracking copy-without-paste window
        this.copyStreak[questionId] = (this.copyStreak[questionId] || 0) + 1;
      }
      if (key === "v" || key === "V") {
        // Reset copy streak on paste (copy → paste is normal)
        this.copyStreak[questionId] = 0;
      }
      if (key === "x" || key === "X") this._push(questionId, "shortcut_cut", {});
    }
  }

  onPaste(questionId, charCount) {
    this._lastActivity = Date.now();
    this._push(questionId, "paste", { char_count: charCount });
    // Reset copy streak (copy → paste is normal)
    this.copyStreak[questionId] = 0;

    // Flag suspiciously large single paste (>200 chars pasted at once = likely full answer)
    if (charCount > 200) {
      this._push(questionId, "large_paste", { char_count: charCount });
    }
  }

  onRunCode(questionId) {
    this._lastActivity = Date.now();
    this._push(questionId, "run_code", {});
  }

  _bindFocusEvents() {
    window.addEventListener("blur", () => {
      this._push(null, "focus_loss", { timestamp: Date.now() });
    });
    window.addEventListener("focus", () => {
      this._push(null, "focus_return", { timestamp: Date.now() });
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        this._push(null, "tab_hidden", {});
      } else {
        this._push(null, "tab_visible", {});
      }
    });
  }

  _bindContextMenuDetection() {
    // Right-click / context-menu: potential attempt to use browser spell-check
    // or search highlighted text. Logged but NOT blocked.
    document.addEventListener("contextmenu", () => {
      this._push(null, "context_menu", {});
    });
  }

  _bindDevToolsDetection() {
    // DevTools open heuristic: when devtools opens in docked mode it shrinks
    // the inner window. Not definitive, but a useful signal cluster.
    let _prevW = window.outerWidth, _prevH = window.outerHeight;
    setInterval(() => {
      const dW = Math.abs(window.outerWidth  - window.innerWidth);
      const dH = Math.abs(window.outerHeight - window.innerHeight);
      if (dW > 200 || dH > 200) {
        this._push(null, "devtools_open_heuristic", { dW, dH });
      }
    }, 5000);
  }

  _startActivityHeartbeat() {
    // Emit an idle event when the student hasn't typed/clicked for >60s
    setInterval(() => {
      const idleSec = (Date.now() - this._lastActivity) / 1000;
      if (idleSec > 60) {
        this._push(null, "long_idle", { idle_seconds: Math.floor(idleSec) });
      }
    }, 30000);
  }

  _startFlushLoop() {
    this._interval = setInterval(() => this.flush(), this.FLUSH_MS);
    window.addEventListener("beforeunload", () => this.flush(true));
  }

  async flush(sync = false) {
    if (this.buffer.length === 0) return;
    const events = this.buffer;
    this.buffer = [];
    try {
      if (sync) {
        const payload = JSON.stringify({ submission_id: this.submissionId, events });
        const token = Api.getToken();
        fetch(window.location.origin + "/submissions/telemetry", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { "Authorization": "Bearer " + token } : {}),
          },
          body: payload,
          keepalive: true,
        }).catch(() => {});
      } else {
        await Api.postTelemetry({ submission_id: this.submissionId, events });
      }
    } catch (e) {
      // On failure, put events back so we retry on next flush
      this.buffer = events.concat(this.buffer);
      console.warn("Telemetry flush failed, will retry:", e.message);
    }
  }

  stop() {
    clearInterval(this._interval);
    this.flush(true);
  }
}

/* Wires keystroke/paste tracking onto a textarea or input for a given question id. */
function attachTelemetryToField(el, telemetry, questionId) {
  el.addEventListener("keydown", (e) =>
    telemetry.onKeydown(questionId, e.key, e.ctrlKey, e.metaKey)
  );
  el.addEventListener("paste", (e) => {
    const text = (e.clipboardData || window.clipboardData).getData("text");
    telemetry.onPaste(questionId, text.length);
  });
}
