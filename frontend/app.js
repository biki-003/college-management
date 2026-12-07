const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const PAGES = {
  overview: { title: "Overview", subtitle: "A quick look at your college." },
  students: { title: "Students", subtitle: "Everyone enrolled, in one list." },
  departments: { title: "Departments", subtitle: "Your college's departments and their students." },
  documents: { title: "Documents", subtitle: "Upload files and the assistant will answer questions from them. Only you can see your documents." },
};

const COLORS = [
  ["#4f46e5", "#eef2ff"],
  ["#059669", "#ecfdf5"],
  ["#d97706", "#fffbeb"],
  ["#db2777", "#fdf2f8"],
  ["#0284c7", "#f0f9ff"],
  ["#7c3aed", "#f5f3ff"],
  ["#dc2626", "#fef2f2"],
  ["#0d9488", "#f0fdfa"],
];

const state = { user: null, departments: [], students: [], documents: [] };

// ---------- Helpers ----------

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {
      ...options,
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
    });
  } catch {
    throw Object.assign(new Error("Can't reach the server. Make sure it's running and try again."), { status: 0 });
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data && data.detail;
    const message = typeof detail === "string" ? detail : "Please check the details and try again.";
    throw Object.assign(new Error(message), { status: response.status, detail });
  }
  return data;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function initials(name) {
  const parts = String(name).trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] || "?") + (parts.length > 1 ? parts.at(-1)[0] : "")).toUpperCase();
}

function colorFor(key) {
  let hash = 0;
  for (const ch of String(key)) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return COLORS[hash % COLORS.length];
}

function avatar(name) {
  const [fg] = colorFor(name);
  return `<span class="avatar" style="background:${fg}">${escapeHtml(initials(name))}</span>`;
}

function pill(departmentId, name) {
  const [fg, bg] = colorFor(departmentId);
  return `<span class="pill" style="color:${fg};background:${bg}">${escapeHtml(name)}</span>`;
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function toast(message) {
  const el = document.createElement("div");
  el.className = "toast";
  el.innerHTML = `<svg><use href="#i-check"/></svg>${escapeHtml(message)}`;
  $("#toasts").append(el);
  setTimeout(() => {
    el.classList.add("leaving");
    setTimeout(() => el.remove(), 200);
  }, 2600);
}

// ---------- Form helpers ----------

function setFieldError(form, name, message) {
  const field = form.elements[name].closest(".field");
  field.classList.toggle("invalid", Boolean(message));
  $(".field-error", field).textContent = message || "";
}

function setFormAlert(form, message) {
  const alert = $(".form-alert", form);
  alert.textContent = message || "";
  alert.hidden = !message;
}

function clearForm(form) {
  form.reset();
  $$(".field", form).forEach((f) => {
    f.classList.remove("invalid");
    $(".field-error", f).textContent = "";
  });
  setFormAlert(form, "");
  $$(".strength span", form).forEach((s) => (s.style.width = "0"));
}

function serverFieldErrors(form, error, messages) {
  if (!Array.isArray(error.detail)) return false;
  let shown = false;
  for (const item of error.detail) {
    const name = item.loc?.at(-1);
    if (form.elements[name]) {
      setFieldError(form, name, messages[name] || item.msg);
      shown = true;
    }
  }
  return shown;
}

async function submit(form, validate, task) {
  setFormAlert(form, "");
  const errors = validate(Object.fromEntries(new FormData(form)));
  for (const el of form.elements) if (el.name) setFieldError(form, el.name, errors[el.name]);
  const firstInvalid = Object.keys(errors).find((k) => errors[k]);
  if (firstInvalid) {
    form.elements[firstInvalid].focus();
    return;
  }

  const button = $("button[type=submit]", form);
  button.disabled = true;
  try {
    await task();
  } catch (error) {
    if (error.status === 401 && state.user) return sessionExpired();
    setFormAlert(form, error.message);
  } finally {
    button.disabled = false;
  }
}

$$("form").forEach((form) =>
  form.addEventListener("input", (event) => {
    const field = event.target.closest(".field");
    if (field?.classList.contains("invalid")) setFieldError(form, event.target.name, "");
  })
);

$$(".reveal").forEach((btn) =>
  btn.addEventListener("click", () => {
    const input = btn.previousElementSibling;
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    btn.classList.toggle("on", show);
    btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
  })
);

$("#signup-password").addEventListener("input", (event) => {
  const value = event.target.value;
  const score =
    (value.length >= 8) + (value.length >= 12) + /[A-Z]/.test(value) + /[0-9]/.test(value) + /[^A-Za-z0-9]/.test(value);
  const bar = $("#view-signup .strength span");
  bar.style.width = value ? `${Math.max(score, 1) * 20}%` : "0";
  bar.style.background = score <= 1 ? "#ef4444" : score <= 3 ? "#f59e0b" : "#10b981";
});

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

// ---------- Routing ----------

async function route() {
  const page = location.hash.replace(/^#\/?/, "") || "overview";
  const isAuthPage = page === "signin" || page === "signup";

  if (!state.user) state.user = await api("/api/auth/me").catch(() => null);

  if (!state.user && !isAuthPage) return go("signin");
  if (state.user && (isAuthPage || !PAGES[page])) return go("overview");

  closeModals();
  $("#auth").hidden = Boolean(state.user);
  $("#app").hidden = !state.user;

  if (isAuthPage) {
    $("#view-signin").hidden = page !== "signin";
    $("#view-signup").hidden = page !== "signup";
    document.title = (page === "signin" ? "Sign in" : "Create account") + " · College Management";
    const form = $(`#${page}-form`);
    clearForm(form);
    form.elements[0].focus();
    return;
  }

  $("#app").classList.remove("menu-open");
  $$(".nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === page));
  $$(".page").forEach((p) => (p.hidden = p.id !== `page-${page}`));
  $("#page-title").textContent = PAGES[page].title;
  $("#page-subtitle").textContent = PAGES[page].subtitle;
  $("#page-actions").innerHTML = {
    overview: "",
    students: `<button class="btn btn-primary" data-action="add-student"><svg><use href="#i-plus"/></svg>Add student</button>`,
    departments: `<button class="btn btn-primary" data-action="add-department"><svg><use href="#i-plus"/></svg>Add department</button>`,
    documents: `<button class="btn btn-primary" data-action="upload"><svg><use href="#i-upload"/></svg>Upload files</button>`,
  }[page];
  document.title = `${PAGES[page].title} · College Management`;

  $("#user-name").textContent = state.user.full_name;
  $("#user-email").textContent = state.user.email;
  $("#user-avatar").textContent = initials(state.user.full_name);
  $("#user-avatar").style.background = colorFor(state.user.full_name)[0];

  if (page === "documents") await loadDocuments();
  else await loadData();
}

function go(page) {
  if (location.hash === `#/${page}`) route();
  else location.hash = `#/${page}`;
}

function sessionExpired() {
  state.user = null;
  state.documents = [];
  clearTimeout(pollTimer);
  resetChatUi();
  closeChat();
  go("signin");
}

window.addEventListener("hashchange", route);

// ---------- Auth ----------

$("#signin-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  submit(
    form,
    ({ email, password }) => ({
      email: !email.trim() ? "Enter your email address." : !EMAIL.test(email.trim()) ? "That doesn't look like a valid email." : "",
      password: !password ? "Enter your password." : "",
    }),
    async () => {
      const { email, password } = Object.fromEntries(new FormData(form));
      state.user = await api("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
      go("overview");
      toast(`Welcome back, ${state.user.full_name.split(" ")[0]}!`);
    }
  );
});

$("#signup-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  submit(
    form,
    ({ full_name, email, password, confirm }) => ({
      full_name: !full_name.trim() ? "Enter your full name." : "",
      email: !email.trim() ? "Enter your email address." : !EMAIL.test(email.trim()) ? "That doesn't look like a valid email." : "",
      password: password.length < 8 ? "Use at least 8 characters." : "",
      confirm: !confirm ? "Type your password again." : confirm !== password ? "Passwords don't match." : "",
    }),
    async () => {
      const { full_name, email, password } = Object.fromEntries(new FormData(form));
      try {
        state.user = await api("/api/auth/signup", { method: "POST", body: JSON.stringify({ full_name, email, password }) });
      } catch (error) {
        if (error.status === 409) return setFieldError(form, "email", "An account with this email already exists. Try signing in.");
        if (serverFieldErrors(form, error, { email: "That doesn't look like a valid email.", password: "Use at least 8 characters." })) return;
        throw error;
      }
      go("overview");
      toast(`Account created. Welcome, ${state.user.full_name.split(" ")[0]}!`);
    }
  );
});

$("#logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" }).catch(() => {});
  sessionExpired();
});

// ---------- Data ----------

async function loadData() {
  try {
    [state.departments, state.students] = await Promise.all([api("/api/departments/"), api("/api/students/")]);
  } catch (error) {
    if (error.status === 401) return sessionExpired();
    toast(error.message);
    return;
  }
  render();
}

function studentCounts() {
  const counts = new Map(state.departments.map((d) => [d.department_id, 0]));
  for (const s of state.students) counts.set(s.department_id, (counts.get(s.department_id) || 0) + 1);
  return counts;
}

function emptyState(icon, color, title, text, action, label) {
  return `<div class="empty">
    <span class="stat-icon ${color}"><svg><use href="#i-${icon}"/></svg></span>
    <strong>${title}</strong>${text}
    ${action ? `<div><button class="btn btn-primary" data-action="${action}"><svg><use href="#i-plus"/></svg>${label}</button></div>` : ""}
  </div>`;
}

function render() {
  const counts = studentCounts();

  // Overview
  $("#stat-students").textContent = state.students.length;
  $("#stat-departments").textContent = state.departments.length;
  const largest = [...state.departments].sort((a, b) => counts.get(b.department_id) - counts.get(a.department_id))[0];
  $("#stat-largest").textContent = largest && counts.get(largest.department_id) ? largest.department_name : "—";

  const recent = [...state.students].sort((a, b) => b.student_id - a.student_id).slice(0, 5);
  $("#recent-students").innerHTML = recent.length
    ? recent
        .map(
          (s) => `<li>${avatar(s.student_name)}
            <div class="grow"><div class="name">${escapeHtml(s.student_name)}</div><div class="sub">Student #${s.student_id}</div></div>
            ${pill(s.department_id, s.department_name)}</li>`
        )
        .join("")
    : `<li>${emptyState("users", "indigo", "No students yet", "Add your first student to see them here.")}</li>`;

  // Department dropdowns
  const filter = $("#student-filter");
  const current = filter.value;
  filter.innerHTML =
    `<option value="">All departments</option>` +
    state.departments.map((d) => `<option value="${d.department_id}">${escapeHtml(d.department_name)}</option>`).join("");
  filter.value = state.departments.some((d) => String(d.department_id) === current) ? current : "";

  renderStudents();

  // Departments
  $("#department-grid").innerHTML = state.departments.length
    ? state.departments
        .map((d) => {
          const [fg, bg] = colorFor(d.department_id);
          const n = counts.get(d.department_id);
          return `<div class="dept-card">
            <div class="top">
              <span class="stat-icon" style="color:${fg};background:${bg}"><svg><use href="#i-building"/></svg></span>
              <div><h3>${escapeHtml(d.department_name)}</h3><div class="count">${plural(n, "student")}</div></div>
            </div>
            <div class="actions">
              <button class="text-btn" data-action="view-department" data-id="${d.department_id}">View students</button>
              <span class="action-group">
                <button class="text-btn" data-action="add-student" data-id="${d.department_id}">+ Add student</button>
                <button class="icon-btn danger small" data-action="delete-department" data-id="${d.department_id}" title="Delete department" aria-label="Delete ${escapeHtml(d.department_name)}"><svg><use href="#i-trash"/></svg></button>
              </span>
            </div>
          </div>`;
        })
        .join("")
    : emptyState("building", "emerald", "No departments yet", "Departments group your students. Create one to get started.", "add-department", "Add department");
}

function renderStudents() {
  const query = $("#student-search").value.trim().toLowerCase();
  const departmentId = $("#student-filter").value;
  const rows = state.students.filter(
    (s) =>
      (!query || s.student_name.toLowerCase().includes(query)) &&
      (!departmentId || String(s.department_id) === departmentId)
  );

  $("#student-rows").innerHTML = rows.length
    ? rows
        .map(
          (s) => `<tr>
            <td><div class="person">${avatar(s.student_name)}${escapeHtml(s.student_name)}</div></td>
            <td>${pill(s.department_id, s.department_name)}</td>
            <td class="right id">#${s.student_id}</td>
          </tr>`
        )
        .join("")
    : `<tr><td colspan="3">${
        state.students.length
          ? emptyState("search", "indigo", "No matching students", "Try a different name or department.")
          : emptyState("users", "indigo", "No students yet", "Add your first student to get started.", "add-student", "Add student")
      }</td></tr>`;
}

$("#student-search").addEventListener("input", renderStudents);
$("#student-filter").addEventListener("change", renderStudents);

// ---------- Modals ----------

function openModal(id) {
  closeModals();
  const modal = $(`#${id}`);
  clearForm($("form", modal));
  modal.hidden = false;
  return modal;
}

function closeModals() {
  $$(".modal").forEach((m) => (m.hidden = true));
  settleConfirm(false);
}

let confirmResolver = null;

// Resolves the open confirmation exactly once; any later clicks or closes are ignored.
function settleConfirm(value) {
  const resolve = confirmResolver;
  confirmResolver = null;
  if (resolve) resolve(value);
}

$("#confirm-ok").addEventListener("click", () => settleConfirm(true));

function confirmDialog({ title, text, action }) {
  closeModals();
  $("#confirm-title").textContent = title;
  $("#confirm-text").textContent = text;
  const ok = $("#confirm-ok");
  ok.textContent = action;
  ok.disabled = false;
  $("#modal-confirm").hidden = false;
  ok.focus();
  return new Promise((resolve) => (confirmResolver = resolve));
}

async function deleteDepartment(id) {
  const department = state.departments.find((d) => String(d.department_id) === String(id));
  if (!department) return;
  const count = studentCounts().get(department.department_id) || 0;
  const confirmed = await confirmDialog({
    title: `Delete ${department.department_name}?`,
    text: count
      ? `This will also permanently delete ${plural(count, "student")} in this department. This can't be undone.`
      : "This department has no students. This can't be undone.",
    action: count ? `Delete department and ${plural(count, "student")}` : "Delete department",
  });
  if (!confirmed) return;
  $("#confirm-ok").disabled = true;
  try {
    const result = await api(`/api/departments/${id}`, { method: "DELETE" });
    closeModals();
    toast(
      result.students_deleted
        ? `${result.department_name} and ${plural(result.students_deleted, "student")} deleted`
        : `${result.department_name} deleted`
    );
  } catch (error) {
    closeModals();
    if (error.status === 401) return sessionExpired();
    toast(error.message);
  }
  await loadData();
}

function openStudentModal(departmentId) {
  if (!state.departments.length) {
    toast("Add a department first, then add students to it.");
    return openDepartmentModal();
  }
  const modal = openModal("modal-student");
  const select = $("#student-department");
  select.innerHTML =
    `<option value="">Choose a department</option>` +
    state.departments.map((d) => `<option value="${d.department_id}">${escapeHtml(d.department_name)}</option>`).join("");
  if (departmentId) select.value = departmentId;
  $("#student-name", modal).focus();
}

function openDepartmentModal() {
  const modal = openModal("modal-department");
  $("#department-name", modal).focus();
}

document.addEventListener("click", (event) => {
  const actionEl = event.target.closest("[data-action]");
  if (actionEl) {
    const { action, id } = actionEl.dataset;
    if (action === "add-student") openStudentModal(id);
    if (action === "add-department") openDepartmentModal();
    if (action === "view-department") {
      $("#student-filter").value = id;
      $("#student-search").value = "";
      go("students");
    }
    if (action === "upload") $("#file-input").click();
    if (action === "delete-department") deleteDepartment(id);
    if (action === "retry-doc") retryDocument(id);
    if (action === "delete-doc") deleteDocument(id);
    return;
  }
  if (event.target.closest("[data-close]") || event.target.classList.contains("modal")) closeModals();
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    closeModals();
    $("#app").classList.remove("menu-open");
  }
});

$("#menu-btn").addEventListener("click", () => $("#app").classList.add("menu-open"));
$("#scrim").addEventListener("click", () => $("#app").classList.remove("menu-open"));

$("#student-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  submit(
    form,
    ({ student_name, department_id }) => ({
      student_name: !student_name.trim() ? "Enter the student's name." : "",
      department_id: !department_id ? "Choose a department." : "",
    }),
    async () => {
      const student = await api("/api/students/", {
        method: "POST",
        body: JSON.stringify({
          student_name: form.student_name.value.trim(),
          department_id: Number(form.department_id.value),
        }),
      });
      closeModals();
      toast(`${student.student_name} added to ${student.department_name}`);
      await loadData();
    }
  );
});

$("#department-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  submit(
    form,
    ({ department_name }) => ({
      department_name: !department_name.trim() ? "Enter a department name." : "",
    }),
    async () => {
      try {
        const department = await api("/api/departments/", {
          method: "POST",
          body: JSON.stringify({ department_name: form.department_name.value.trim() }),
        });
        closeModals();
        toast(`${department.department_name} department created`);
        await loadData();
      } catch (error) {
        if (error.status === 409) return setFieldError(form, "department_name", "A department with this name already exists.");
        throw error;
      }
    }
  );
});

// ---------- Documents ----------

const DOC_KINDS = {
  pdf: ["file", "rose", "PDF"],
  docx: ["file", "sky", "Word document"],
  text: ["file", "indigo", "Text file"],
  image: ["image", "emerald", "Image"],
  video: ["video", "amber", "Video"],
  audio: ["audio", "indigo", "Audio"],
};

let pollTimer = null;

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(value) {
  const date = new Date(value.endsWith("Z") ? value : `${value}Z`);
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

async function loadDocuments() {
  try {
    state.documents = await api("/api/documents/");
  } catch (error) {
    if (error.status === 401) return sessionExpired();
    return toast(error.message);
  }
  renderDocuments();
  schedulePoll();
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (state.user && state.documents.some((d) => d.status === "processing")) {
    pollTimer = setTimeout(async () => {
      const before = new Map(state.documents.map((d) => [d.document_id, d.status]));
      await loadDocuments();
      for (const d of state.documents) {
        if (before.get(d.document_id) !== "processing" || d.status === "processing") continue;
        if (d.status === "ready") {
          toast(`${d.filename} is ready to ask about`);
          chatNote(`<strong>${escapeHtml(d.filename)}</strong> is ready. Ask me anything about it.`);
        } else {
          chatNote(`Couldn't process <strong>${escapeHtml(d.filename)}</strong>: ${escapeHtml(d.error || "unknown error")}`);
        }
      }
    }, 2500);
  }
}

function renderDocuments() {
  const rows = $("#document-rows");
  if (!state.documents.length) {
    rows.innerHTML = `<tr><td colspan="4">${emptyState("file", "indigo", "No documents yet", "Upload a PDF, Word file, image, video or audio file, then ask the assistant about it.")}</td></tr>`;
    return;
  }
  rows.innerHTML = state.documents
    .map((d) => {
      const [icon, color, label] = DOC_KINDS[d.kind] || DOC_KINDS.text;
      const status = {
        processing: `<span class="badge processing">Processing</span>`,
        ready: `<span class="badge ready">Ready</span>`,
        failed: `<span class="badge failed">Failed</span><div class="doc-error">${escapeHtml(d.error || "")}</div>`,
      }[d.status];
      return `<tr>
        <td><div class="doc">
          <span class="stat-icon ${color}"><svg><use href="#i-${icon}"/></svg></span>
          <div class="meta"><div class="name" title="${escapeHtml(d.filename)}">${escapeHtml(d.filename)}</div>
          <div class="sub">${label} · ${formatSize(d.size_bytes)}${d.status === "ready" ? ` · ${plural(d.chunk_count, "section")}` : ""}</div></div>
        </div></td>
        <td>${status}</td>
        <td class="right id">${formatDate(d.created_at)}</td>
        <td><div class="row-actions">
          ${d.status === "failed" ? `<button class="icon-btn" data-action="retry-doc" data-id="${d.document_id}" title="Try again" aria-label="Try again"><svg><use href="#i-refresh"/></svg></button>` : ""}
          <button class="icon-btn danger" data-action="delete-doc" data-id="${d.document_id}" title="Delete" aria-label="Delete ${escapeHtml(d.filename)}"><svg><use href="#i-trash"/></svg></button>
        </div></td>
      </tr>`;
    })
    .join("");
}

async function uploadFiles(files) {
  const list = [...files];
  if (!list.length) return;
  let uploaded = 0;
  for (const file of list) {
    const body = new FormData();
    body.append("file", file);
    chatNote(`Uploading <strong>${escapeHtml(file.name)}</strong>…`);
    try {
      const response = await fetch("/api/documents/", { method: "POST", body, credentials: "same-origin" });
      const data = await response.json().catch(() => null);
      if (response.status === 401) return sessionExpired();
      if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Upload failed.");
      uploaded++;
      chatNote(`Reading <strong>${escapeHtml(file.name)}</strong>. I'll let you know when it's ready.`);
    } catch (error) {
      const message = error instanceof TypeError ? "Can't reach the server." : error.message;
      toast(`${file.name}: ${message}`);
      chatNote(`Couldn't upload <strong>${escapeHtml(file.name)}</strong>: ${escapeHtml(message)}`);
    }
  }
  if (uploaded) toast(`${plural(uploaded, "file")} uploaded. Processing…`);
  await loadDocuments();
}

async function retryDocument(id) {
  try {
    await api(`/api/documents/${id}/retry`, { method: "POST" });
  } catch (error) {
    if (error.status === 401) return sessionExpired();
    toast(error.message);
  }
  await loadDocuments();
}

async function deleteDocument(id) {
  const doc = state.documents.find((d) => String(d.document_id) === String(id));
  if (!doc) return;
  const confirmed = await confirmDialog({
    title: `Delete ${doc.filename}?`,
    text: "The assistant will no longer use this document. This can't be undone.",
    action: "Delete document",
  });
  closeModals();
  if (!confirmed) return;
  try {
    await api(`/api/documents/${id}`, { method: "DELETE" });
    toast(`${doc.filename} deleted`);
  } catch (error) {
    if (error.status === 401) return sessionExpired();
    toast(error.message);
  }
  await loadDocuments();
}

$("#file-input").addEventListener("change", (event) => {
  uploadFiles(event.target.files);
  event.target.value = "";
});

const dropzone = $("#dropzone");
["dragenter", "dragover"].forEach((type) =>
  dropzone.addEventListener(type, (event) => {
    event.preventDefault();
    dropzone.classList.add("over");
  })
);
["dragleave", "drop"].forEach((type) =>
  dropzone.addEventListener(type, () => dropzone.classList.remove("over"))
);
dropzone.addEventListener("drop", (event) => {
  event.preventDefault();
  uploadFiles(event.dataTransfer.files);
});

// ---------- Assistant ----------

const chat = {
  panel: $("#chat"),
  body: $("#chat-body"),
  form: $("#chat-form"),
  text: $("#chat-text"),
  busy: false,
};

function renderMarkdown(text) {
  const inline = (s) =>
    escapeHtml(s)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
  const html = [];
  let list = null;
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    const item = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (item) {
      list ??= [];
      list.push(`<li>${inline(item[1])}</li>`);
      continue;
    }
    if (list) {
      html.push(`<ul>${list.join("")}</ul>`);
      list = null;
    }
    if (line) html.push(`<p>${inline(line)}</p>`);
  }
  if (list) html.push(`<ul>${list.join("")}</ul>`);
  return html.join("");
}

function addMessage(role, html) {
  $("#chat-welcome").hidden = true;
  const el = document.createElement("div");
  el.className = `msg ${role}`;
  el.innerHTML =
    (role === "bot" ? `<span class="chat-avatar"><svg><use href="#i-sparkle"/></svg></span>` : "") +
    `<div class="bubble">${html}</div>`;
  chat.body.append(el);
  chat.body.scrollTop = chat.body.scrollHeight;
  return el;
}

function resetChatUi() {
  $$(".msg", chat.body).forEach((m) => m.remove());
  $("#chat-welcome").hidden = false;
  chat.text.value = "";
  autosize();
}

function autosize() {
  chat.text.style.height = "auto";
  chat.text.style.height = `${Math.min(chat.text.scrollHeight, 120)}px`;
}

function openChat() {
  chat.panel.hidden = false;
  $("#chat-fab").hidden = true;
  chat.text.focus();
}

function closeChat() {
  chat.panel.hidden = true;
  $("#chat-fab").hidden = false;
}

function chatNote(html) {
  addMessage("note", html);
}

function renderSources(sources) {
  if (!sources.length) return "";
  const icon = (name) => {
    const ext = name.split(".").pop().toLowerCase();
    if (["png", "jpg", "jpeg", "webp"].includes(ext)) return "image";
    if (["mp4", "mov", "webm"].includes(ext)) return "video";
    if (["mp3", "wav", "m4a"].includes(ext)) return "audio";
    return "file";
  };
  return `<div class="sources">${sources
    .map(
      (s) =>
        `<span class="source" title="${escapeHtml(s.document)}"><svg><use href="#i-${icon(s.document)}"/></svg>${escapeHtml(s.document)} · ${escapeHtml(s.location)}</span>`
    )
    .join("")}</div>`;
}

async function sendChat(message) {
  message = message.trim();
  if (!message || chat.busy) return;
  chat.busy = true;
  $(".send", chat.form).disabled = true;
  chat.text.value = "";
  autosize();

  addMessage("user", escapeHtml(message).replace(/\n/g, "<br>"));
  const pending = addMessage("bot", `<span class="typing"><span></span><span></span><span></span></span>`);

  try {
    const { reply, data_changed, sources = [] } = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message }),
    });
    $(".bubble", pending).innerHTML = renderMarkdown(reply) + renderSources(sources);
    if (data_changed) await loadData();
  } catch (error) {
    if (error.status === 401) return sessionExpired();
    pending.classList.add("error");
    $(".bubble", pending).textContent = error.message;
  } finally {
    chat.busy = false;
    $(".send", chat.form).disabled = false;
    chat.body.scrollTop = chat.body.scrollHeight;
    if (!chat.panel.hidden) chat.text.focus();
  }
}

$("#chat-fab").addEventListener("click", openChat);
$("#chat-close").addEventListener("click", closeChat);
$("#chat-attach").addEventListener("click", () => $("#file-input").click());
$("#chat-reset").addEventListener("click", async () => {
  await api("/api/chat", { method: "DELETE" }).catch(() => {});
  resetChatUi();
  chat.text.focus();
});
$$(".chip").forEach((chip) => chip.addEventListener("click", () => sendChat(chip.textContent)));
chat.form.addEventListener("submit", (event) => {
  event.preventDefault();
  sendChat(chat.text.value);
});
chat.text.addEventListener("input", autosize);
chat.text.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    sendChat(chat.text.value);
  }
});

route();
