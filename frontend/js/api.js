/* COGNIQ - shared API client.
   Token persisted in localStorage so a real user can navigate between pages
   and refresh without losing their session (this is a standalone app running
   in the user's own browser, not a sandboxed artifact, so localStorage is
   the correct, normal choice here). */

const API_BASE = window.location.origin;

const Api = {
  getToken() { return localStorage.getItem("cogniq_token"); },
  getUser() {
    const raw = localStorage.getItem("cogniq_user");
    return raw ? JSON.parse(raw) : null;
  },
  setSession(token, user) {
    localStorage.setItem("cogniq_token", token);
    localStorage.setItem("cogniq_user", JSON.stringify(user));
  },
  clearSession() {
    localStorage.removeItem("cogniq_token");
    localStorage.removeItem("cogniq_user");
  },
  requireRole(role) {
    const user = this.getUser();
    if (!user || !this.getToken()) {
      window.location.href = "/index.html";
      return null;
    }
    if (role && user.role !== role) {
      window.location.href = user.role === "admin" ? "/admin/dashboard.html"
        : user.role === "teacher" ? "/teacher/dashboard.html" : "/student/dashboard.html";
      return null;
    }
    return user;
  },
  async request(path, { method = "GET", body = null, auth = true, isForm = false } = {}) {
    const headers = {};
    if (!isForm) headers["Content-Type"] = "application/json";
    if (auth) {
      const token = this.getToken();
      if (token) headers["Authorization"] = "Bearer " + token;
    }
    const res = await fetch(API_BASE + path, {
      method,
      headers,
      body: body ? (isForm ? body : JSON.stringify(body)) : undefined,
    });
    if (res.status === 401) {
      this.clearSession();
      window.location.href = "/index.html";
      throw new Error("Session expired");
    }
    const contentType = res.headers.get("content-type") || "";
    const data = contentType.includes("application/json") ? await res.json() : await res.text();
    if (!res.ok) {
      const detail = (data && data.detail) ? data.detail : "Request failed";
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  },

  async login(email, password) {
    const form = new URLSearchParams();
    form.append("username", email);
    form.append("password", password);
    return this.request("/auth/login", { method: "POST", body: form, auth: false, isForm: true });
  },
  async register(name, email, password, role) {
    return this.request("/auth/register", { method: "POST", body: { name, email, password, role }, auth: false });
  },

  listExams() { return this.request("/exams"); },
  createExam(payload) { return this.request("/exams", { method: "POST", body: payload }); },
  bankTopics() { return this.request("/bank/topics"); },
  bankBrowse(params) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(params || {})) if (v) q.set(k, v);
    const qs = q.toString();
    return this.request("/bank" + (qs ? `?${qs}` : ""));
  },
  bankImportTemplateUrl() { return `${API_BASE}/bank/import/template`; },
  async bankImport(file) {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(API_BASE + "/bank/import", {
      method: "POST",
      headers: { Authorization: "Bearer " + this.getToken() },
      body: form,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Import failed");
    return data;
  },
  getExam(id) { return this.request(`/exams/${id}`); },

  startExam(examId) { return this.request(`/submissions/start/${examId}`, { method: "POST" }); },
  submitAnswer(payload) { return this.request("/submissions/answer", { method: "POST", body: payload }); },
  postTelemetry(payload) { return this.request("/submissions/telemetry", { method: "POST", body: payload }); },
  runCode(payload) { return this.request("/submissions/run-code", { method: "POST", body: payload }); },
  finalizeSubmission(submissionId) { return this.request("/submissions/finalize", { method: "POST", body: { submission_id: submissionId } }); },
  mySubmissions() { return this.request("/submissions/mine"); },
  getSubmission(id) { return this.request(`/submissions/${id}`); },

  // Courses
  createCourse(payload) { return this.request("/courses", { method: "POST", body: payload }); },
  listCourses() { return this.request("/courses"); },
  courseRoster(courseId) { return this.request(`/courses/${courseId}/roster`); },
  enrollStudents(courseId, emails) { return this.request(`/courses/${courseId}/enroll`, { method: "POST", body: { emails } }); },
  unenroll(courseId, studentId) { return this.request(`/courses/${courseId}/enroll/${studentId}`, { method: "DELETE" }); },
  myCourses() { return this.request("/courses/mine"); },
  publishResults(examId, released) { return this.request(`/exams/${examId}/publish?released=${released}`, { method: "POST" }); },

  reviewQueue(examId, band) { return this.request(`/review/queue/${examId}` + (band ? `?band=${band}` : "")); },
  submitVerdict(submissionId, payload) { return this.request(`/review/${submissionId}/verdict`, { method: "POST", body: payload }); },

  examAnalytics(examId) { return this.request(`/analytics/exam/${examId}`); },
  examRoster(examId) { return this.request(`/analytics/exam/${examId}/roster`); },
  listLanguages() { return this.request("/submissions/languages"); },
  heartbeat(submissionId, questionId) { return this.request("/submissions/heartbeat", { method: "POST", body: { submission_id: submissionId, question_id: questionId || null } }); },
  liveView(examId) { return this.request(`/live/${examId}`); },
  me() { return this.request("/auth/me"); },
  changePassword(current_password, new_password) { return this.request("/auth/change-password", { method: "POST", body: { current_password, new_password } }); },
  _qs(params) { const q = new URLSearchParams(); for (const [k, v] of Object.entries(params || {})) if (v !== undefined && v !== null && v !== "") q.set(k, v); const s = q.toString(); return s ? `?${s}` : ""; },
  adminCreateUser(body) { return this.request("/admin/users", { method: "POST", body }); },
  adminResetPassword(id, new_password) { return this.request(`/admin/users/${id}/reset-password`, { method: "POST", body: new_password ? { new_password } : {} }); },
  adminSetRole(id, role) { return this.request(`/admin/users/${id}/role`, { method: "POST", body: { role } }); },
  adminSetActive(id, active) { return this.request(`/admin/users/${id}/active?active=${active}`, { method: "POST" }); },
  adminAudit(params) { return this.request("/admin/audit" + this._qs(params)); },
  adminExams(params) { return this.request("/admin/exams" + this._qs(params)); },
  adminSystem() { return this.request("/admin/system"); },
  async adminImportUsers(file) {
    const form = new FormData(); form.append("file", file);
    const res = await fetch(API_BASE + "/admin/users/import", { method: "POST", headers: { Authorization: "Bearer " + this.getToken() }, body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Import failed");
    return data;
  },
  listLanguagesStatus() { return this.request("/submissions/languages/status"); },
  collusionReport(examId) { return this.request(`/review/collusion/${examId}`); },
  regrade(subId, qId, marks, comment) { return this.request(`/review/regrade/${subId}/${qId}`, { method: "POST", body: { marks, comment } }); },
  exportCsvUrl(examId) { return `${API_BASE}/review/export/${examId}.csv`; },
  adminStats() { return this.request("/admin/stats"); },
  adminUsers(params) { return this.request("/admin/users" + this._qs(typeof params === "string" ? { role: params } : params)); },
  setAccommodation(userId, body) { return this.request(`/admin/users/${userId}/accommodation`, { method: "POST", body }); },
  retentionPreview() { return this.request("/admin/retention/preview"); },
  retentionPurge() { return this.request("/admin/retention/purge", { method: "POST" }); },
  studentTrend() { return this.request("/analytics/student/me"); },
  questionDifficulty(examId) { return this.request(`/analytics/exam/${examId}/question-difficulty`); },
  cloneExam(examId) { return this.request(`/exams/${examId}/clone`, { method: "POST" }); },
};

async function downloadCsv(url, filename) {
  const res = await fetch(url, { headers: { Authorization: "Bearer " + Api.getToken() } });
  if (!res.ok) { alert("Export failed"); return; }
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

function bandPillHtml(band) {
  if (!band) return `<span class="pill pill-neutral">n/a</span>`;
  return `<span class="pill pill-${band}">${band}</span>`;
}

function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString();
}


/* ---------- shared UI helpers ---------- */
function renderAdminSidebar(active) {
  const items = [
    ["overview", "shield", "Overview", "/admin/dashboard.html"],
    ["users", "users", "Users", "/admin/users.html"],
    ["exams", "fileText", "Exams", "/admin/exams.html"],
    ["audit", "clock", "Audit log", "/admin/audit.html"],
    ["system", "gauge", "System", "/admin/system.html"],
  ];
  const el = document.getElementById("sidebar");
  if (!el) return;
  el.innerHTML = `
    <div class="wordmark"><div class="wordmark-mark" data-icon="brain"></div>COGN<span>IQ</span></div>
    <div class="tagline">Administration</div>
    ${items.map(([k, ic, label, href]) => `<a class="nav-link${k === active ? " active" : ""}" href="${href}" data-icon="${ic}">${label}</a>`).join("")}
    <div class="nav-spacer"></div>
    <div class="user-chip" id="userChip"></div>
    <button class="logout-btn" onclick="Api.clearSession(); window.location.href='/index.html';" data-icon="logout">Log out</button>`;
  if (typeof applyIcons === "function") applyIcons(el);
}

function renderPager(containerId, page, pages, total, onPage) {
  const el = document.getElementById(containerId);
  if (!el) return;
  window["__pager_" + containerId] = onPage;
  el.innerHTML = `
    <div class="flex-between" style="margin-top:14px;">
      <span class="hint">${total} result${total === 1 ? "" : "s"} · page ${page} of ${pages}</span>
      <div class="flex-row">
        <button class="btn-small" ${page <= 1 ? "disabled" : ""} onclick="window.__pager_${containerId}(${page - 1})">Previous</button>
        <button class="btn-small" ${page >= pages ? "disabled" : ""} onclick="window.__pager_${containerId}(${page + 1})">Next</button>
      </div>
    </div>`;
}

function escapeText(t) {
  return String(t ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

// ── Global toast notification helper ───────────────────────────────────────
function showToast(message, { kind = "info", duration = 4000 } = {}) {
  const existing = document.getElementById("__cogniq_toast");
  if (existing) existing.remove();
  const icon = kind === "success" ? "✅" : kind === "error" ? "❌" : kind === "warn" ? "⚠️" : "ℹ️";
  const el = document.createElement("div");
  el.id = "__cogniq_toast";
  el.className = "toast";
  el.innerHTML = `<span>${icon}</span><span>${escapeText(message)}</span><button onclick="this.parentElement.remove()" style="background:none;border:none;color:var(--text-faint);cursor:pointer;font-size:1rem;margin-left:auto;padding:0;">✕</button>`;
  document.body.appendChild(el);
  setTimeout(() => { if (el.parentElement) el.style.animation = "slideUp 0.3s var(--ease) reverse"; setTimeout(() => el.remove(), 300); }, duration);
}

// Make the "name · role" chip in every sidebar a link to the account page.
document.addEventListener("DOMContentLoaded", () => {
  setTimeout(() => {
    const chip = document.getElementById("userChip");
    if (chip && !chip.dataset.linked) {
      chip.dataset.linked = "1";
      chip.style.cursor = "pointer";
      chip.title = "Account & password";
      chip.addEventListener("click", () => { window.location.href = "/account.html"; });
    }
  }, 0);
});

// ── Dark / Light mode toggle (compact top pill) ───────────────────────────────
(function() {
  const STORAGE_KEY = "cogniq_theme";
  const saved = localStorage.getItem(STORAGE_KEY) || "dark";
  document.documentElement.setAttribute("data-theme", saved);

  document.addEventListener("DOMContentLoaded", function() {
    if (document.getElementById("themeToggleBtn")) return;
    const btn = document.createElement("button");
    btn.className = "theme-toggle-top";
    btn.id = "themeToggleBtn";
    btn.title = "Toggle light / dark mode";

    // Position check for proctor strip in exam.html
    if (document.querySelector(".proctor-strip")) {
      btn.style.right = "220px";
    }

    const updateLabel = function() {
      const isDark = document.documentElement.getAttribute("data-theme") !== "light";
      btn.innerHTML = isDark ? "<span>☀</span><span>Light</span>" : "<span>🌙</span><span>Dark</span>";
    };
    updateLabel();
    btn.addEventListener("click", function() {
      const current = document.documentElement.getAttribute("data-theme");
      const next = current === "light" ? "dark" : "light";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem(STORAGE_KEY, next);
      updateLabel();
    });
    document.body.appendChild(btn);
  });
})();
