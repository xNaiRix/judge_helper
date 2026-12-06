"use strict";

let accessToken = localStorage.getItem("accessToken") || "";
let refreshToken = localStorage.getItem("refreshToken") || "";
let user = JSON.parse(localStorage.getItem("user") || "null");
let currentComp = null;   // детали открытого соревнования
let participants = [];
let editingParticipant = null;
let refreshPromise = null;
const requestKeys = new Map();
const categories = ["Дети", "Юниоры", "Взрослые", "Ветераны"];
let previousView = "view-list";

const $ = (id) => document.getElementById(id);

const STATUS_LABEL = { planned: "Не начато", started: "Начато", finished: "Завершено" };

// ---------- API (JWT + авто-refresh) ----------

async function api(path, options = {}, retry = true) {
  const { anonymous, idempotent, binary, ...opts } = options;
  opts.headers = { "Content-Type": "application/json", ...opts.headers };
  if (accessToken && !anonymous) opts.headers.Authorization = "Bearer " + accessToken;
  if (opts.body && typeof opts.body !== "string") opts.body = JSON.stringify(opts.body);
  const fingerprint = [opts.method, path, opts.body].join("|");
  if (idempotent) {
    if (!requestKeys.has(fingerprint)) {
      requestKeys.set(fingerprint, Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-"));
    }
    opts.headers["Idempotency-Key"] = requestKeys.get(fingerprint);
  }
  const resp = await fetch(path, opts);
  if (resp.status === 401 && !anonymous && accessToken) {
    if (retry && refreshToken && await tryRefresh()) return api(path, options, false);
    clearAuth();
  }
  if (idempotent && resp.status < 500) {
    setTimeout(() => requestKeys.delete(fingerprint), 1000);
  }
  if (resp.status === 204) return null;
  if (resp.ok && binary) return resp.blob();
  const data = await resp.json().catch(() => null);
  if (!resp.ok) {
    const detail = data?.detail;
    const message = typeof detail === "string" ? detail :
      Array.isArray(detail) ? detail.map(item => item.msg.replace(/^Value error, /, "")).join(". ") :
      detail?.message ? detail.message + (detail.participants ? ": " + detail.participants.join(", ") : "") :
      "Ошибка " + resp.status;
    if (path === "/auth/login" && resp.status === 403) $("link-resend").focus();
    throw new Error(message);
  }
  return data;
}

async function tryRefresh() {
  if (refreshPromise) return refreshPromise;
  const token = refreshToken;
  refreshPromise = (async () => {
    try {
      const body = await api("/auth/refresh", {
        method: "POST", anonymous: true, body: { refresh_token: token }
      });
      if (token !== refreshToken) return Boolean(accessToken);
      setAuthState({ ...body, user });
      return true;
    } catch (err) { return token !== refreshToken && Boolean(accessToken); }
  })();
  try { return await refreshPromise; }
  finally { refreshPromise = null; }
}

// ---------- Утилиты UI ----------

function showError(text) {
  $("global-error").innerHTML = text ? '<div class="error">' + escapeHtml(text) + "</div>" : "";
}

function toast(text) {
  const t = $("toast");
  t.textContent = text;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 2500);
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&" + "amp;")
    .replace(/</g, "&" + "lt;")
    .replace(/>/g, "&" + "gt;")
    .replace(/"/g, "&" + "quot;")
    .replace(/'/g, "&" + "#39;");
}

function show(view) {
  for (const id of ["view-auth", "view-list", "view-comp", "view-notifications", "view-settings"]) {
    $(id).hidden = id !== view;
  }
}

function setAuthState(body) {
  accessToken = body.access_token;
  refreshToken = body.refresh_token;
  user = body.user;
  localStorage.setItem("accessToken", accessToken);
  localStorage.setItem("refreshToken", refreshToken);
  localStorage.setItem("user", JSON.stringify(user));
  $("btn-logout").hidden = false;
  $("btn-settings").hidden = false;
  $("btn-notifications").hidden = false;
  $("current-user").textContent = user.full_name + " (" + user.email + ")";
}

// ---------- Авторизация ----------

async function logout() {
  if (accessToken) {
    await configurePush(false).catch(() => {});
    await api("/auth/logout", { method: "POST", body: { refresh_token: refreshToken } }, false)
      .catch(() => {});
  }
  clearAuth();
}

function clearAuth() {
  requestKeys.clear();
  if ($("share-dialog").open) $("share-dialog").close();
  currentComp = null;
  accessToken = ""; refreshToken = ""; user = null;
  localStorage.removeItem("accessToken");
  localStorage.removeItem("refreshToken");
  localStorage.removeItem("user");
  $("btn-logout").hidden = true;
  $("btn-settings").hidden = true;
  $("btn-notifications").hidden = true;
  $("current-user").textContent = "";
  show("view-auth");
}

$("tab-login").onclick = () => {
  $("tab-login").classList.remove("secondary");
  $("tab-register").classList.add("secondary");
  $("form-login").hidden = false; $("form-register").hidden = true;
};
$("tab-register").onclick = () => {
  $("tab-register").classList.remove("secondary");
  $("tab-login").classList.add("secondary");
  $("form-register").hidden = false; $("form-login").hidden = true;
};

$("form-login").onsubmit = async (e) => {
  e.preventDefault(); showError("");
  try {
    const body = await api("/auth/login", {
      method: "POST", anonymous: true,
      body: { email: $("login-email").value.trim(), password: $("login-password").value }
    });
    setAuthState(body);
    await loadCompetitions();
  } catch (err) { showError(err.message); }
};

$("form-register").onsubmit = async (e) => {
  e.preventDefault(); showError("");
  const email = $("reg-email").value.trim();
  const password = $("reg-password").value;
  try {
    const reg = await api("/auth/register", {
      method: "POST", anonymous: true,
      body: {
        email: email,
        full_name: $("reg-name").value.trim(),
        password: password,
        adult: $("reg-adult").checked
      }
    });
    if (reg.confirmation_token) {
      // Демо-режим: подтверждение email токеном из «письма»
      await api("/auth/confirm-email", { method: "POST", body: { token: reg.confirmation_token } });
      toast("Email подтверждён (демо-режим)");
    }
    if (!reg.confirmation_token) {
      $("login-email").value = email;
      $("tab-login").click();
      toast("Подтвердите адрес по ссылке из письма и войдите.");
      return;
    }
    const body = await api("/auth/login", { method: "POST", anonymous: true, body: { email, password } });
    setAuthState(body);
    await loadCompetitions();
  } catch (err) { showError(err.message); }
};

$("link-forgot").onclick = async (e) => {
  e.preventDefault(); showError("");
  const email = prompt("Введите email для восстановления пароля:");
  if (!email) return;
  try {
    const resp = await api("/auth/forgot-password", { method: "POST", anonymous: true, body: { email: email.trim() } });
    const resetToken = resp.reset_token;
    if (!resetToken) {
      toast("Если аккаунт существует, письмо отправлено");
      return;
    }
    const newPassword = prompt("Демо-режим: введите новый пароль (мин. 6 символов):");
    if (!newPassword) return;
    await api("/auth/reset-password", {
      method: "POST",
      body: { token: resetToken, new_password: newPassword }
    });
    toast("Пароль изменён, все сессии завершены. Войдите заново.");
  } catch (err) { showError(err.message); }
};

$("btn-logout").onclick = logout;


$("link-resend").onclick = async (event) => {
  event.preventDefault();
  const email = $("login-email").value.trim();
  const password = $("login-password").value;
  if (!email || !password) { showError("Введите адрес и пароль для повторной отправки."); return; }
  try {
    const result = await api("/auth/resend-confirmation", {
      method: "POST", anonymous: true, body: { email, password }
    });
    toast(result.message);
  } catch (err) { showError(err.message); }
};

async function followMailLink() {
  const link = new URLSearchParams(location.hash.slice(1));
  if (!link.size) return;
  history.replaceState(null, "", location.pathname);
  if (link.has("notifications") && user) {
    await renderNotifications();
  } else if (link.has("confirm")) {
    await api("/auth/confirm-email", { method: "POST", anonymous: true, body: { token: link.get("confirm") } });
    toast("Адрес подтверждён. Теперь можно войти.");
  } else if (link.has("reset")) {
    const password = prompt("Введите новый пароль (не менее 6 символов).");
    if (!password) return;
    await api("/auth/reset-password", {
      method: "POST", anonymous: true, body: { token: link.get("reset"), new_password: password }
    });
    clearAuth();
    toast("Пароль изменён. Войдите с новым паролем.");
  } else if (link.has("invitation") || link.has("decline_invitation")) {
    const decline = link.has("decline_invitation");
    const token = link.get(decline ? "decline_invitation" : "invitation");
    const result = await api("/competitions/invitation-links/check?decline=" + decline, {
      method: "POST", anonymous: true, body: { token }
    });
    if (decline) {
      if (confirm("Отклонить приглашение в соревнование?")) {
        await api("/competitions/invitation-links/decline", {
          method: "POST", anonymous: true, body: { token }
        });
        toast("Приглашение отклонено.");
      }
    } else if (!user) {
      $("login-email").value = result.email;
      if (!result.registered) {
        $("reg-email").value = result.email;
        $("tab-register").click();
      }
    }
  }
}

function element(tag, content = "") {
  const item = document.createElement(tag);
  item.textContent = content;
  return item;
}

function setOptions(id, options) {
  const select = $(id);
  const previous = select.value;
  select.replaceChildren(...options.map(([value, name]) => new Option(name, value)));
  if (options.some(([value]) => value === previous)) select.value = previous;
}

function setHeaders(id, labels) {
  $(id).replaceChildren(...labels.map(text => element("th", text)));
}

function writeRow(target, cells) {
  const row = target.insertRow();
  for (const cell of cells) {
    const td = row.insertCell();
    if (cell instanceof Node) td.appendChild(cell);
    else td.textContent = cell;
  }
  return row;
}



async function loadCompetitions() {
  show("view-list");
  showError("");
  try {
    const comps = await api("/competitions");
    const tbody = $("competitions-tbody");
    tbody.innerHTML = "";
    $("competitions-empty").hidden = comps.length > 0;
    for (const c of comps) {
      const tr = document.createElement("tr");
      tr.className = "clickable";
      tr.innerHTML =
        "<td><b>" + escapeHtml(c.name) + "</b></td>" +
        "<td>" + escapeHtml(c.dates) + "</td>" +
        "<td>" + escapeHtml(c.place) + "</td>" +
        '<td><span class="badge ' + c.status + '">' + STATUS_LABEL[c.status] + "</span></td>" +
        "<td>" + (c.is_admin ? "Администратор" : "Судья") + "</td>";
      tr.cells[0].replaceChildren(button(c.name, () => openCompetition(c.id), "secondary small"));
      tbody.appendChild(tr);
    }
    await loadInvitations();
    refreshNotificationBadge();
  } catch (err) {
    if (String(err.message).includes("токен")) logout();
    showError(err.message);
  }
}

// ---------- Приглашения ----------

async function loadInvitations() {
  const items = await api("/invitations").catch(() => []);
  const card = $("card-invitations");
  const tbody = $("invitations-tbody");
  card.hidden = items.length === 0;
  tbody.innerHTML = "";
  for (const inv of items) {
    const tr = document.createElement("tr");
    tr.innerHTML =
      "<td><b>" + escapeHtml(inv.competition_name) + "</b>" +
      "<br><span class='hint'>Даты: " + escapeHtml(inv.dates) +
      " · Место: " + escapeHtml(inv.place) +
      "<br>Администратор: " + escapeHtml(inv.admin_name) +
      " (" + escapeHtml(inv.admin_email) + ")" +
      " · ID соревнования: " + inv.competition_id +
      "<br>Действует до: " + new Date(inv.expires_at + "Z").toLocaleString("ru-RU") +
      "</span></td>" +
      "<td><button class='small'>Принять</button> " +
      "<button class='small secondary'>Отклонить</button></td>";
    const buttons = tr.querySelectorAll("button");
    buttons[0].onclick = () => respondInvitation(inv, "accept");
    buttons[1].onclick = () => respondInvitation(inv, "decline");
    tbody.appendChild(tr);
  }
}

async function respondInvitation(inv, action) {
  try {
    await api("/competitions/" + inv.competition_id +
              "/invites/" + inv.invite_id + "/" + action, { method: "POST" });
    toast(action === "accept" ? "Приглашение принято" : "Приглашение отклонено");
    await loadCompetitions();
  } catch (err) { showError(err.message); }
}


function addDatePeriod(removable) {
  const row = document.createElement("div");
  const start = document.createElement("input");
  start.type = "date";
  start.required = true;
  start.setAttribute("aria-label", "Дата или начало периода");
  const end = document.createElement("input");
  end.type = "date";
  end.setAttribute("aria-label", "Конец периода, необязательно");
  start.onchange = () => { end.min = start.value; };
  row.append(start, end);
  if (removable) row.append(button("Убрать", () => row.remove(), "secondary small"));
  $("comp-dates").appendChild(row);
}

function button(label, action, kind = "") {
  const control = element("button", label);
  control.type = "button";
  control.className = kind;
  control.onclick = async () => {
    control.disabled = true;
    try { await action(); }
    catch (err) { showError(err.message); }
    finally { control.disabled = false; }
  };
  return control;
}

addDatePeriod(false);
$("btn-add-date").onclick = () => addDatePeriod(true);

$("form-create-competition").onsubmit = async (event) => {
  event.preventDefault();
  const submit = event.submitter;
  if (submit?.disabled) return;
  if (submit) submit.disabled = true;
  showError("");
  try {
    const periods = Array.from($("comp-dates").children, row => {
      const [start, end] = row.querySelectorAll("input");
      return { start: start.value, end: end.value || null };
    });
    const comp = await api("/competitions", {
      method: "POST", idempotent: true,
      body: { name: $("comp-name").value, date_periods: periods, place: $("comp-place").value }
    });
    event.target.reset();
    $("comp-dates").replaceChildren();
    addDatePeriod(false);
    await openCompetition(comp.id);
  } catch (err) { showError(err.message); }
  finally { if (submit) submit.disabled = false; }
};

const compPath = () => "/competitions/" + currentComp.id;

async function openCompetition(id) {
  show("view-comp");
  showError("");
  try {
    currentComp = await api("/competitions/" + id);
    resetParticipantForm();
    await renderCompetition();
  } catch (err) { showError(err.message); }
}

async function renderCompetition() {
  const c = currentComp;
  const editable = c.is_admin && c.status === "planned";
  const completed = c.status === "finished";
  const scoring = c.status === "started";
  $("comp-title").textContent = c.name + " · " + STATUS_LABEL[c.status];
  $("comp-meta").textContent = "№" + c.id + " · " + c.dates + " · " + c.place +
    " · " + (c.is_admin ? "Администратор" : "Судья");
  const actions = $("comp-actions");
  actions.replaceChildren();
  $("comp-finish-warn").textContent = "";

  if (editable) actions.append(button("Начать соревнование", async () => {
    if (!confirm("Начать соревнование? Состав и критерии будут зафиксированы.")) return;
    await api(compPath() + "/start", { method: "POST", idempotent: true });
    await openCompetition(c.id);
  }));
  if (scoring && c.is_admin) actions.append(button("Завершить соревнование", async () => {
    const preview = await api(compPath() + "/finish-preview");
    if (preview.unmarked_participants.length) {
      showError("Нет оценок у участников: " + preview.unmarked_participants.join(", "));
      return;
    }
    if (!confirm([...preview.warnings, "Завершить соревнование?"].join("\n"))) return;
    await api(compPath() + "/finish", { method: "POST", idempotent: true });
    await openCompetition(c.id);
  }));
  if ((editable || completed) && c.is_admin) actions.append(button("Удалить", async () => {
    if (!confirm("Удалить соревнование?")) return;
    await api(compPath(), { method: "DELETE", idempotent: true });
    await loadCompetitions();
  }, "danger"));

  const judges = $("judges-tbody");
  judges.replaceChildren();
  for (const judge of c.judges) {
    const fullName = judge.full_name + (judge.id === c.admin_id ? " (администратор)" : "");
    const cells = [fullName, judge.email];
    if (editable && judge.id !== c.admin_id) cells.push(button("Удалить судью", async () => {
      if (!confirm("Исключить судью из соревнования?")) return;
      await api(compPath() + "/judges/" + judge.id, { method: "DELETE" });
      await openCompetition(c.id);
    }, "danger small"));
    writeRow(judges, cells);
  }

  $("form-invite").hidden = !editable;
  $("invite-pending").replaceChildren();
  $("judge-choices").replaceChildren();
  if (editable) await renderPendingInvites();
  renderCriteria(editable);
  await renderParticipants();
  $("card-scoring").hidden = !scoring;
  $("card-my-scores").hidden = !scoring && !completed;
  $("card-results").hidden = !completed;
  $("card-judges-stats").hidden = !completed || !c.is_admin;
  if (scoring) await renderScoring();
  if (scoring || completed) {
    setOptions("mine-sort", [["total", "Сумма баллов"], ...c.criteria.map(x => [x.id, x.name])]);
    setOptions("mine-category", [["", "Все"], ...categories.map(name => [name, name])]);
    await renderMine();
  }
  if (completed) {
    setOptions("res-sort", [["competition_score", "Соревновательный балл"], ...c.criteria.map(x => [x.id, x.name])]);
    setOptions("chart-criterion", c.criteria.map(x => [x.id, x.name]));
    setOptions("chart-category", categories.map(name => [name, name]));
    await Promise.all([renderResults(), renderChart(), renderSentRecipients(),
      ...(c.is_admin ? [renderJudgesStats()] : [])]);
  }
}

$("btn-back").onclick = loadCompetitions;

async function renderPendingInvites() {
  const invites = await api(compPath() + "/invites");
  const list = $("invite-pending");
  list.replaceChildren();
  for (const invite of invites) {
    const row = element("p", invite.email + " ");
    row.append(button("Отозвать приглашение", async () => {
      await api(compPath() + "/invites/" + invite.id, { method: "DELETE" });
      await renderPendingInvites();
    }, "secondary small"));
    list.append(row);
  }
}

$("btn-find-judge").onclick = async () => {
  try {
    const query = $("invite-search").value.trim();
    if (query.length < 2) { showError("Введите не менее двух символов имени."); return; }
    const matches = await api(compPath() + "/judge-search?q=" + encodeURIComponent(query));
    $("judge-choices").replaceChildren(...matches.map(judge => button(
      judge.full_name + " (" + judge.email + ")", () => {
        $("invite-email").value = judge.email;
        $("judge-choices").replaceChildren();
      }, "secondary small"
    )));
    if (!matches.length) $("judge-choices").textContent = "Судьи не найдены.";
  } catch (err) { showError(err.message); }
};

$("form-invite").onsubmit = async (event) => {
  event.preventDefault(); showError("");
  if (event.submitter.disabled) return;
  event.submitter.disabled = true;
  try {
    await api(compPath() + "/invites", {
      method: "POST", idempotent: true, body: { email: $("invite-email").value }
    });
    event.target.reset();
    await renderPendingInvites();
    toast("Приглашение создано.");
  } catch (err) { showError(err.message); }
  finally { event.submitter.disabled = false; }
};

let criterionDraft = [];
function renderCriteria(editable, fromServer = true) {
  if (fromServer) criterionDraft = currentComp.criteria.map(c => ({ ...c }));
  const list = $("criteria-list");
  list.replaceChildren();
  $("criteria-actions").hidden = !editable;
  for (const [index, item] of criterionDraft.entries()) {
    const row = element("p");
    if (editable) {
      const input = document.createElement("input");
      input.setAttribute("aria-label", "Название критерия " + (index + 1));
      input.value = item.name;
      input.maxLength = 50;
      input.oninput = () => { item.name = input.value; };
      row.append(input);
      for (const [offset, label] of [[-1, "Поднять"], [1, "Опустить"]]) {
        if (!criterionDraft[index + offset]) continue;
        row.append(button(label, () => {
          [criterionDraft[index], criterionDraft[index + offset]] =
            [criterionDraft[index + offset], criterionDraft[index]];
          renderCriteria(true, false);
        }, "secondary small"));
      }
      row.append(button("Удалить", () => {
        criterionDraft.splice(index, 1);
        renderCriteria(true, false);
      }, "secondary small"));
    } else row.textContent = item.name;
    list.append(row);
  }
  if (criterionDraft.length === 0) list.textContent = "Критерии отсутствуют.";
  $("btn-add-criterion").disabled = criterionDraft.length >= 10;
}

$("btn-add-criterion").onclick = () => {
  if (criterionDraft.length >= 10) return;
  criterionDraft.push({ name: "" });
  renderCriteria(true, false);
  $("criteria-list").lastElementChild.querySelector("input").focus();
};
$("btn-save-criteria").onclick = async () => {
  try {
    currentComp.criteria = await api(compPath() + "/criteria", {
      method: "PUT", body: { criteria: criterionDraft }
    });
    renderCriteria(true);
    toast("Критерии сохранены.");
  } catch (err) { showError(err.message); }
};

const participantInputs = { last_name: "p-last", first_name: "p-first",
  patronymic: "p-patronymic", category: "p-category", comment: "p-comment" };
function resetParticipantForm() {
  editingParticipant = null;
  $("form-add-participant").reset();
  $("btn-save-participant").textContent = "Добавить";
  $("btn-cancel-participant").hidden = true;
}
$("btn-cancel-participant").onclick = resetParticipantForm;

function fullName(p) { return [p.last_name, p.first_name, p.patronymic].filter(Boolean).join(" "); }

async function renderParticipants() {
  const editable = currentComp.is_admin && currentComp.status === "planned";
  participants = await api(compPath() + "/participants");
  const rows = $("participants-tbody");
  rows.replaceChildren();
  $("participants-actions-th").textContent = editable ? "Действия" : "";
  $("form-add-participant").hidden = !editable;
  for (const p of participants) {
    const cells = [fullName(p), p.category, p.comment];
    if (editable) {
      const controls = element("div");
      controls.append(button("Редактировать", () => {
        editingParticipant = p.id;
        for (const [key, id] of Object.entries(participantInputs)) $(id).value = p[key] ?? "";
        $("btn-save-participant").textContent = "Сохранить";
        $("btn-cancel-participant").hidden = false;
        $("p-last").focus();
      }, "secondary small"));
      controls.append(button("Удалить", async () => {
        if (!confirm("Удалить участника?")) return;
        await api(compPath() + "/participants/" + p.id, { method: "DELETE" });
        if (editingParticipant === p.id) resetParticipantForm();
        await renderParticipants();
      }, "danger small"));
      cells.push(controls);
    }
    writeRow(rows, cells);
  }
}

$("form-add-participant").onsubmit = async (event) => {
  event.preventDefault(); showError("");
  if (event.submitter.disabled) return;
  event.submitter.disabled = true;
  try {
    const data = Object.fromEntries(Object.entries(participantInputs).map(([key, id]) => [key, $(id).value]));
    await api(compPath() + "/participants" + (editingParticipant ? "/" + editingParticipant : ""), {
      method: editingParticipant ? "PATCH" : "POST", idempotent: !editingParticipant, body: data
    });
    resetParticipantForm();
    await renderParticipants();
  } catch (err) { showError(err.message); }
  finally { event.submitter.disabled = false; }
};


function formatted(value) { return value == null ? "—" : Number(value).toFixed(2).replace(".", ","); }
function markCells(items, values) { return items.map(c => formatted(values[c.id])); }

async function renderScoring() {
  const criteria = currentComp.criteria;
  const scores = await api(compPath() + "/scores/my");
  const previous = new Map(scores.map(s => [s.participant.id, s]));
  const target = $("scoring-tbody");
  target.replaceChildren();
  setHeaders("scoring-head", ["Участник", ...criteria.map(c => c.name), "Комментарий", ""]);
  for (const participant of participants) {
    const saved = previous.get(participant.id);
    const inputs = criteria.map(c => {
      const input = document.createElement("input");
      input.type = "number";
      input.min = 0; input.max = 10; input.step = 1; input.required = true;
      input.style.width = "4.2rem";
      input.value = saved?.values[c.id] ?? "";
      input.setAttribute("aria-label", c.name + ": " + fullName(participant));
      return input;
    });
    const comment = document.createElement("input");
    comment.maxLength = 2000;
    comment.value = saved?.comment ?? "";
    comment.setAttribute("aria-label", "Комментарий: " + fullName(participant));
    let row;
    const save = button("Сохранить", async () => {
      for (const input of inputs) {
        if (!input.reportValidity() || !Number.isInteger(input.valueAsNumber)) return;
      }
      await api(compPath() + "/scores/participants/" + participant.id, {
        method: "PUT", body: { comment: comment.value, values: criteria.map((c, index) => ({
          criterion_id: c.id, value: inputs[index].valueAsNumber
        })) }
      });
      showError("");
      toast("Оценка сохранена.");
      row.nextElementSibling?.querySelector("input")?.focus();
      await renderMine();
    }, "small");
    for (const input of [...inputs, comment]) {
      input.onkeydown = event => { if (event.key === "Enter") save.click(); };
    }
    row = writeRow(target, [fullName(participant), ...inputs, comment, save]);
  }
}

function paramsFor(kind) {
  const p = new URLSearchParams({
    sort_by: $(kind + "-sort").value, order: $(kind + "-order").value
  });
  const category = $(kind + "-category").value;
  if (category) p.set("category", category);
  return p;
}

async function renderMine() {
  const criteria = currentComp.criteria;
  setHeaders("mine-head", ["Участник", "Категория", ...criteria.map(c => c.name), "Сумма", "Комментарий"]);
  const scores = await api(compPath() + "/scores/my?" + paramsFor("mine"));
  const target = $("mine-body");
  target.replaceChildren();
  for (const s of scores) {
    writeRow(target, [fullName(s.participant), s.participant.category,
      ...criteria.map(c => s.values[c.id]), s.total, s.comment]);
  }
}

function detailTable(caption, heading, rows) {
  const detail = element("details");
  detail.append(element("summary", caption));
  const table = document.createElement("table");
  const head = table.createTHead().insertRow();
  head.append(...heading.map(value => element("th", value)));
  const body = table.createTBody();
  for (const row of rows) writeRow(body, row);
  detail.append(table);
  return detail;
}

async function renderResults() {
  const criteria = currentComp.criteria;
  const labels = criteria.map(c => c.name);
  const rows = await api(compPath() + "/results?" + paramsFor("res"));
  setHeaders("results-head", ["Участник", "Категория", ...labels, "Соревновательный балл"]);
  const target = $("results-tbody");
  target.replaceChildren();
  for (const result of rows) {
    writeRow(target, [fullName(result.participant), result.participant.category,
      ...markCells(criteria, result.criteria_scores), formatted(result.competition_score)]);
    if (result.judges?.length) {
      const detail = detailTable("Оценки судей", ["Судья", ...labels, "Сумма", "Комментарий"],
        result.judges.map(j => [j.judge, ...criteria.map(c => j.values[c.id]), j.total, j.comment]));
      writeRow(target, [detail]).cells[0].colSpan = labels.length + 3;
    }
  }
}

async function renderJudgesStats() {
  const criteria = currentComp.criteria;
  const rows = await api(compPath() + "/judges/stats");
  const target = $("judges-stats-tbody");
  setHeaders("judges-stats-head", ["Судья", ...criteria.map(c => c.name), "Средняя сумма", "Подробности"]);
  target.replaceChildren();
  for (const judge of rows) {
    const entries = judge.entries.map(entry => [
      entry.participant, entry.category,
      ...criteria.map(c => entry.values[c.id] + " / " + formatted(entry.criteria_scores[c.id])),
      entry.total, formatted(entry.competition_score)
    ]);
    writeRow(target, [judge.full_name + " (" + judge.email + ")", ...markCells(criteria, judge.averages),
      formatted(judge.avg_total), detailTable("Оценки", ["Участник", "Категория",
        ...criteria.map(c => c.name + " (личный / итоговый)"), "Сумма", "Соревновательный балл"], entries)]);
  }
}

for (const name of ["sort", "order", "category"]) {
  $("res-" + name).onchange = () => renderResults().catch(err => showError(err.message));
  $("mine-" + name).onchange = () => renderMine().catch(err => showError(err.message));
}

function chartParams() {
  const mode = $("chart-mode").value;
  return new URLSearchParams(mode === "categories" ?
    { mode, criterion_id: $("chart-criterion").value } :
    { mode, category: $("chart-category").value });
}

let chartVersion = 0;
let chartURL = "";
async function renderChart() {
  const version = ++chartVersion;
  const categoriesMode = $("chart-mode").value === "categories";
  $("chart-criterion-label").hidden = !categoriesMode;
  $("chart-category-label").hidden = categoriesMode;
  const blob = await api(compPath() + "/reports/chart.png?" + chartParams(), { binary: true });
  if (version !== chartVersion) return;
  if (chartURL) URL.revokeObjectURL(chartURL);
  chartURL = URL.createObjectURL(blob);
  $("chart-image").src = chartURL;
}
for (const id of ["chart-mode", "chart-criterion", "chart-category"]) {
  $(id).onchange = () => renderChart().catch(err => showError(err.message));
}

async function downloadReport(path, filename) {
  try {
    const blob = await api(compPath() + path, { binary: true });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 500);
  } catch (err) { showError(err.message); }
}
$("btn-csv").onclick = () => downloadReport("/reports/chart.csv?" + chartParams(), "chart.csv");
$("btn-png").onclick = () => downloadReport("/reports/chart.png?" + chartParams(), "chart.png");
$("btn-finals").onclick = () => downloadReport("/results.csv", "results.csv");
$("btn-pdf").onclick = () => downloadReport("/protocol.pdf", "protocol.pdf");

let protocolAddresses = [];
let sharePolling = null;
function renderShareAddresses() {
  $("share-addresses").replaceChildren(...protocolAddresses.map((address, index) => {
    const row = element("li", address + " ");
    const remove = button("×", () => {
      protocolAddresses.splice(index, 1);
      renderShareAddresses();
    }, "secondary small");
    remove.setAttribute("aria-label", "Убрать " + address);
    row.append(remove);
    return row;
  }));
}

async function renderSentRecipients() {
  const recipients = await api(compPath() + "/protocol/recipients");
  $("sent-recipients").textContent = recipients.length ?
    "Почтовый сервер принял протокол для: " + recipients.join(", ") : "Протокол ещё не отправлялся.";
}

$("btn-share").onclick = () => {
  protocolAddresses = currentComp.judges.map(j => j.email);
  $("share-form").reset();
  $("share-status").textContent = "";
  renderShareAddresses();
  $("share-dialog").showModal();
};
$("share-close").onclick = () => $("share-dialog").close();
$("share-dialog").onclose = () => {
  clearInterval(sharePolling);
  sharePolling = null;
};
function addShareEmail() {
  const field = $("share-add-email");
  if (!field.value.trim()) return true;
  if (!field.reportValidity()) return false;
  if (protocolAddresses.length >= 20) {
    $("share-status").textContent = "В заявке допускается до 20 адресов.";
    return false;
  }
  protocolAddresses.push(field.value.trim());
  field.value = "";
  renderShareAddresses();
  return true;
}
$("share-add").onclick = addShareEmail;
$("share-add-email").onkeydown = event => {
  if (event.key === "Enter") { event.preventDefault(); addShareEmail(); }
};

function displayShareStatus(data) {
  const labels = {
    pending: "Ожидает отправки", sending: "Отправляется", sent: "Принято почтовым сервером",
    failed: "Отклонено", unknown: "Подтверждение от сервера не получено"
  };
  const messages = data.recipients.map(item => item.address + " — " + (labels[item.status] || item.status));
  $("share-status").replaceChildren(...messages.map(text => element("p", text)));
  return data.recipients.some(item => ["pending", "sending"].includes(item.status));
}

$("share-form").onsubmit = async event => {
  event.preventDefault();
  if (event.submitter.disabled || !addShareEmail()) return;
  if (!protocolAddresses.length) { $("share-status").textContent = "Добавьте хотя бы один адрес."; return; }
  event.submitter.disabled = true;
  try {
    const path = compPath() + "/protocol/requests";
    const data = await api(path, { method: "POST", idempotent: true,
      body: { addresses: protocolAddresses, comment: $("share-comment").value } });
    clearInterval(sharePolling);
    if (displayShareStatus(data)) sharePolling = setInterval(async () => {
      try {
        if (!displayShareStatus(await api(path + "/" + data.id))) {
          clearInterval(sharePolling);
          await renderSentRecipients();
        }
      } catch (err) {
        clearInterval(sharePolling);
        $("share-status").textContent = err.message;
      }
    }, 3000);
  } catch (err) { $("share-status").textContent = err.message; }
  finally { event.submitter.disabled = false; }
};



async function refreshNotificationBadge() {
  if (!accessToken) return;
  try {
    const notes = await api("/notifications?unread_only=true");
    const badge = $("notif-count");
    badge.hidden = notes.length === 0;
    badge.textContent = notes.length;
  } catch (e) { /* не критично */ }
}

async function renderNotifications() {
  previousView = "view-list";
  show("view-notifications");
  const notes = await api("/notifications");
  const tbody = $("notifications-tbody");
  tbody.innerHTML = "";
  $("notifications-empty").hidden = notes.length > 0;
  for (const n of notes) {
    const tr = document.createElement("tr");
    tr.innerHTML =
      "<td>" + (n.read ? "" : "🔵 ") + escapeHtml(n.text) + "</td>" +
      "<td class='hint'>" + new Date(n.created_at + "Z").toLocaleString("ru-RU") + "</td>";
    tbody.appendChild(tr);
  }
}

$("btn-notifications").onclick = renderNotifications;
$("btn-notif-back").onclick = () => loadCompetitions();
$("btn-read-all").onclick = async () => {
  await api("/notifications/read-all", { method: "POST" });
  renderNotifications();
  refreshNotificationBadge();
};

// ---------- Настройки ----------

async function renderSettings() {
  previousView = "view-list";
  show("view-settings");
  $("profile-name").value = user.full_name;
  const s = await api("/settings");
  $("set-notifications").checked = s.notifications_enabled;
  $("set-email").checked = s.email_notifications_enabled;
}

async function configurePush(enabled) {
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    if (enabled) throw new Error("Браузер не поддерживает уведомления на этом устройстве.");
    return;
  }
  if (enabled && await Notification.requestPermission() !== "granted") {
    throw new Error("Уведомления запрещены настройками браузера.");
  }
  const registration = enabled ?
    await navigator.serviceWorker.register("/service-worker.js") :
    await navigator.serviceWorker.getRegistration("/");
  if (!registration) return;
  const ready = enabled ? await navigator.serviceWorker.ready : registration;
  let subscription = await ready.pushManager.getSubscription();
  if (!enabled) {
    if (subscription) {
      await api("/notifications/push/subscription", {
        method: "DELETE", body: { endpoint: subscription.endpoint }
      });
      await subscription.unsubscribe();
    }
    return;
  }
  const data = await api("/notifications/push/key");
  const encoded = data.public_key.replace(/-/g, "+").replace(/_/g, "/");
  const key = Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
  if (!subscription) {
    subscription = await ready.pushManager.subscribe({
      userVisibleOnly: true, applicationServerKey: key
    });
  }
  await api("/notifications/push/subscription", { method: "PUT", body: subscription.toJSON() });
}

$("btn-settings").onclick = renderSettings;
$("btn-settings-back").onclick = () => loadCompetitions();
$("btn-save-settings").onclick = async () => {
  try {
    const enabled = $("set-notifications").checked;
    let pushError = null;
    try { await configurePush(enabled); }
    catch (err) { pushError = err.message; }
    await api("/settings", {
      method: "PATCH",
      body: {
        notifications_enabled: enabled && !pushError,
        email_notifications_enabled: $("set-email").checked
      }
    });
    if (pushError) { $("set-notifications").checked = false; showError(pushError); return; }
    toast("Настройки сохранены");
    loadCompetitions();
  } catch (err) { showError(err.message); }
};


$("form-profile").onsubmit = async event => {
  event.preventDefault();
  try {
    const profile = await api("/auth/me", { method: "PATCH", body: { full_name: $("profile-name").value } });
    setAuthState({ access_token: accessToken, refresh_token: refreshToken, user: profile });
    toast("Имя сохранено.");
  } catch (err) { showError(err.message); }
};
$("form-change-password").onsubmit = async event => {
  event.preventDefault();
  try {
    const result = await api("/auth/change-password", { method: "POST",
      body: { current_password: $("profile-password").value, new_password: $("profile-new-password").value } });
    setAuthState(result);
    event.target.reset();
    toast("Пароль изменён. Другие сеансы завершены.");
  } catch (err) { showError(err.message); }
};
$("btn-remove-profile").onclick = async () => {
  if (!confirm("Удалить персональные данные и закрыть доступ к учётной записи?")) return;
  const password = prompt("Введите текущий пароль.");
  if (!password) return;
  try {
    await api("/auth/me", { method: "DELETE", body: { email: user.email, password } });
    clearAuth();
  } catch (err) { showError(err.message); }
};

async function initialize() {
  for (const label of document.querySelectorAll("label:not([for])")) {
    const input = label.nextElementSibling;
    if (input?.matches("input[id], select[id], textarea[id]")) label.htmlFor = input.id;
  }
  for (const table of document.querySelectorAll("main table")) {
    const wrapper = document.createElement("div");
    wrapper.className = "table-scroll";
    table.before(wrapper);
    wrapper.append(table);
  }
  if (accessToken && user) {
    setAuthState({ access_token: accessToken, refresh_token: refreshToken, user });
    await loadCompetitions();
  } else show("view-auth");
  await followMailLink();
}
initialize().catch(err => showError(err.message));
