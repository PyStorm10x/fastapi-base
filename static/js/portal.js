/* ==========================================================================
   Слово в дело — портал (SPA на ванильном JS поверх REST API + WebSocket)
   Вкладки: #overview, #tasks, #kanban, #finance, #settings
   ========================================================================== */
(function () {
  "use strict";

  var TOKEN_KEY = "access_token";
  if (!localStorage.getItem(TOKEN_KEY)) {
    window.location.href = "/login";
    return;
  }

  var TABS = ["overview", "tasks", "kanban", "finance", "settings"];
  var TAB_META = {
    overview: {
      title: "Обзор",
      subtitle: "Сводка по задачам и финансам",
    },
    tasks: {
      title: "Задачи",
      subtitle: "Всё, что вы наговорили, написали или добавили вручную",
    },
    kanban: {
      title: "Канбан",
      subtitle: "Гибкая доска планирования — не связана с задачами",
    },
    finance: {
      title: "Финансы",
      subtitle: "Доходы и расходы из голосовых сообщений",
    },
    settings: {
      title: "Настройки",
      subtitle: "Шаблон извлечения, бот и аккаунт",
    },
  };

  var ICONS = {
    overview:
      '<path d="M3 13h8V3H3zM13 21h8V11h-8zM13 3v6h8V3zM3 21h8v-6H3z"/>',
    tasks:
      '<path d="M9 11l3 3L22 4"></path><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"></path>',
    kanban:
      '<rect x="3" y="3" width="5" height="18" rx="1"></rect><rect x="10" y="3" width="5" height="12" rx="1"></rect><rect x="17" y="3" width="4" height="16" rx="1"></rect>',
    finance:
      '<path d="M21 12V7H5a2 2 0 0 1 0-4h14v4"></path><path d="M3 5v14a2 2 0 0 0 2 2h16v-5"></path><path d="M18 12a2 2 0 0 0 0 4h4v-4z"></path>',
    settings:
      '<circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"></path>',
    plus: '<path d="M12 5v14M5 12h14"></path>',
    check: '<path d="M20 6L9 17l-5-5"></path>',
    edit:
      '<path d="M12 20h9"></path><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4z"></path>',
    trash:
      '<path d="M3 6h18"></path><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path>',
    calendar:
      '<rect x="3" y="4" width="18" height="18" rx="2"></rect><path d="M16 2v4M8 2v4M3 10h18"></path>',
    user:
      '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path><circle cx="12" cy="7" r="4"></circle>',
    mic:
      '<path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z"></path><path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3"></path>',
    inbox:
      '<path d="M22 12h-6l-2 3h-4l-2-3H2"></path><path d="M5.45 5.11L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"></path>',
    logout:
      '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"></path><path d="M16 17l5-5-5-5M21 12H9"></path>',
    search: '<circle cx="11" cy="11" r="8"></circle><path d="M21 21l-4.35-4.35"></path>',
    clock:
      '<circle cx="12" cy="12" r="10"></circle><path d="M12 6v6l4 2"></path>',
    flag:
      '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"></path><path d="M4 22v-7"></path>',
    trendUp:
      '<path d="M23 6l-9.5 9.5-5-5L1 18"></path><path d="M17 6h6v6"></path>',
    trendDown:
      '<path d="M23 18l-9.5-9.5-5 5L1 6"></path><path d="M17 18h6v-6"></path>',
    alert:
      '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"></path><path d="M12 9v4M12 17h.01"></path>',
    spark:
      '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"></path>',
    bot:
      '<rect x="3" y="11" width="18" height="10" rx="2"></rect><circle cx="12" cy="5" r="2"></circle><path d="M12 7v4M8 16h.01M16 16h.01"></path>',
    file:
      '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path><path d="M14 2v6h6"></path>',
    chart: '<path d="M18 20V10M12 20V4M6 20v-6"></path>',
    briefcase:
      '<rect x="2" y="7" width="20" height="14" rx="2"></rect><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"></path>',
    layers:
      '<path d="M12 2L2 7l10 5 10-5-10-5z"></path><path d="M2 17l10 5 10-5M2 12l10 5 10-5"></path>',
    repeat:
      '<path d="M17 1l4 4-4 4"></path><path d="M3 11V9a4 4 0 0 1 4-4h14"></path><path d="M7 23l-4-4 4-4"></path><path d="M21 13v2a4 4 0 0 1-4 4H3"></path>',
    refresh:
      '<path d="M23 4v6h-6"></path><path d="M1 20v-6h6"></path><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"></path>',
    info:
      '<circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4M12 8h.01"></path>',
    arrowRight: '<path d="M5 12h14M12 5l7 7-7 7"></path>',
    arrowLeft: '<path d="M19 12H5M12 19l-7-7 7-7"></path>',
    bolt: '<path d="M13 2L3 14h7l-1 8 10-12h-7l1-8z"></path>',
    bulb:
      '<path d="M9 18h6"></path><path d="M10 22h4"></path><path d="M12 2a7 7 0 0 0-4 12.7V17h8v-2.3A7 7 0 0 0 12 2z"></path>',
  };

  var TEMPLATE_META = {
    task_finance: {
      icon: "layers",
      desc: "Задачи и финансы: бот сам поймёт, дело перед ним, чек или и то и другое.",
    },
    task: {
      icon: "check",
      desc: "Задача: название, описание, срок и ответственный.",
    },
    crm_activity: {
      icon: "briefcase",
      desc: "Звонок или встреча: компания, действие, сумма сделки.",
    },
    field_report: {
      icon: "file",
      desc: "Полевой отчёт: расходы, инциденты и заметки.",
    },
    shift_handover: {
      icon: "repeat",
      desc: "Передача смены: статус, оборудование, рекомендации.",
    },
    finance: {
      icon: "finance",
      desc: "Доходы и расходы: сумма, категория, контрагент, дата.",
    },
  };

  var STATUS_META = {
    open: { label: "Открыта", cls: "badge-accent" },
    done: { label: "Выполнена", cls: "badge-success" },
    cancelled: { label: "Отменена", cls: "badge-danger" },
  };

  var FIELD_LABELS = {
    title: "Название",
    description: "Описание",
    due_at: "Срок",
    assignee: "Ответственный",
    company_name: "Компания",
    contact_person: "Контакт",
    next_action: "Следующее действие",
    next_action_date: "Дата действия",
    deal_value: "Сумма сделки",
    sentiment: "Тон",
    raw_notes: "Заметки",
    report_type: "Тип отчёта",
    expenses: "Расходы",
    incidents: "Инциденты",
    shift_status: "Статус смены",
    equipment_issues: "Проблемы оборудования",
    inventory_notes: "Заметки по инвентарю",
    safety_incidents: "Инциденты безопасности",
    next_shift_recommendations: "Рекомендации",
    items: "Операции",
    entry_type: "Тип",
    amount: "Сумма",
    currency: "Валюта",
    category: "Категория",
    vendor: "Контрагент",
    payment_method: "Оплата",
    object: "Объект",
    occurred_at: "Дата",
    priority: "Приоритет",
  };

  var VALUE_LABELS = {
    income: "Доход",
    expense: "Расход",
    other: "Другое",
    incident: "Инцидент",
    positive: "Позитивный",
    neutral: "Нейтральный",
    negative: "Негативный",
    completed_ok: "Завершена успешно",
    completed_with_issues: "Завершена с замечаниями",
    failed: "Не завершена",
    unknown: "Неизвестно",
    cash: "Наличные",
    card: "Карта",
    transfer: "Перевод",
    low: "Низкий",
    medium: "Средний",
    high: "Высокий",
    voice: "Голос",
    text: "Текст",
  };

  var CURRENCY_SYMBOLS = { RUB: "₽", USD: "$", EUR: "€", KZT: "₸", BYN: "Br" };

  var state = {
    tab: "overview",
    tasks: [],
    total: 0,
    user: null,
    template: { current: "task_finance", available: [] },
    maxSettings: null,
    maxSettingsLoaded: false,
    prompts: null,
    promptsLoaded: false,
    kanban: { columns: [], cards: [] },
    loading: true,
    search: "",
    statusFilter: "all",
    financeFilter: "all",
    ws: null,
    wsRetry: 0,
    reloadTimer: null,
    pendingDelete: null,
    dragCardId: null,
  };

  var view = document.getElementById("view");
  var dialog = document.getElementById("task-dialog");
  var taskForm = document.getElementById("task-form");
  var financeDialog = document.getElementById("finance-dialog");
  var financeForm = document.getElementById("finance-form");
  var kanbanDialog = document.getElementById("kanban-dialog");
  var kanbanForm = document.getElementById("kanban-form");
  var kanbanColumnsDialog = document.getElementById("kanban-columns-dialog");
  var kanbanColumnsForm = document.getElementById("kanban-columns-form");
  var confirmDialog = document.getElementById("confirm-dialog");
  var stimulDialog = document.getElementById("stimul-dialog");
  var stimulText = document.getElementById("stimul-text");
  var adviceDialog = document.getElementById("advice-dialog");
  var adviceText = document.getElementById("advice-text");
  var toasts = document.getElementById("toasts");

  /* ---------- Утилиты ---------- */

  function ApiError(status, message) {
    this.status = status;
    this.message = message;
  }
  ApiError.prototype = Object.create(Error.prototype);

  function icon(name, cls) {
    var path = ICONS[name] || "";
    return (
      '<svg class="icon ' +
      (cls || "") +
      '" viewBox="0 0 24 24" aria-hidden="true">' +
      path +
      "</svg>"
    );
  }

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  async function api(path, options) {
    options = options || {};
    var headers = Object.assign({}, options.headers || {});
    if (options.body !== undefined && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    headers["Authorization"] = "Bearer " + localStorage.getItem(TOKEN_KEY);
    var resp;
    try {
      resp = await fetch(path, Object.assign({}, options, { headers: headers }));
    } catch (e) {
      throw new ApiError(0, "Нет связи с сервером");
    }
    if (resp.status === 401) {
      localStorage.removeItem(TOKEN_KEY);
      window.location.href = "/login";
      throw new ApiError(401, "Сессия истекла");
    }
    if (!resp.ok) {
      var detail = "";
      try {
        var data = await resp.json();
        detail = typeof data.detail === "string" ? data.detail : "";
      } catch (e) {
        /* ignore */
      }
      throw new ApiError(resp.status, detail || "Ошибка " + resp.status);
    }
    if (resp.status === 204) return null;
    return resp.json();
  }

  function toast(message, type) {
    if (!toasts) return;
    type = type || "info";
    var el = document.createElement("div");
    el.className = "toast toast-" + type;
    var iconName = type === "success" ? "check" : type === "error" ? "alert" : "spark";
    el.innerHTML = icon(iconName) + "<span>" + esc(message) + "</span>";
    toasts.appendChild(el);
    setTimeout(function () {
      el.classList.add("is-leaving");
      setTimeout(function () {
        if (el.parentNode) el.parentNode.removeChild(el);
      }, 260);
    }, 3400);
  }

  function handleError(err) {
    if (err && err.status === 401) return;
    var message = (err && err.message) || "Что-то пошло не так";
    toast(message, "error");
  }

  function parseDate(value) {
    if (!value) return null;
    var date = new Date(value);
    return isNaN(date.getTime()) ? null : date;
  }

  function formatDate(value, withTime) {
    var date = parseDate(value);
    if (!date) return "";
    var now = new Date();
    var options = { day: "numeric", month: "short" };
    if (date.getFullYear() !== now.getFullYear()) options.year = "numeric";
    if (withTime) {
      options.hour = "2-digit";
      options.minute = "2-digit";
    }
    return new Intl.DateTimeFormat("ru-RU", options).format(date);
  }

  function formatDateTime(value) {
    return formatDate(value, true);
  }

  function toLocalInputValue(value) {
    var date = parseDate(value);
    if (!date) return "";
    var local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return local.toISOString().slice(0, 16);
  }

  function formatNumber(value) {
    var num = Number(value);
    if (isNaN(num)) return esc(value);
    return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(num);
  }

  function formatMoney(amount, currency) {
    var num = Number(amount);
    var code = currency || "RUB";
    var symbol = CURRENCY_SYMBOLS[code] || code;
    if (isNaN(num)) return esc(amount);
    return formatNumber(num) + " " + symbol;
  }

  function formatFieldValue(key, value) {
    if (value === null || value === undefined || value === "") return "—";
    if (typeof value === "string" && (key.slice(-3) === "_at" || key.slice(-5) === "_date")) {
      var date = parseDate(value);
      if (date) return formatDateTime(date);
    }
    if (typeof value === "number" && (key === "amount" || key === "deal_value")) {
      return formatNumber(value);
    }
    if (typeof value === "string" && VALUE_LABELS[value]) {
      return VALUE_LABELS[value];
    }
    if (typeof value === "boolean") return value ? "Да" : "Нет";
    return String(value);
  }

  function templateTitle(name) {
    var available = (state.template && state.template.available) || [];
    for (var i = 0; i < available.length; i += 1) {
      if (available[i].name === name) return available[i].title_ru;
    }
    if (name === "task") return "Задача";
    if (name === "finance") return "Финансы";
    if (name === "task_finance") return "Задачи и финансы";
    return name || "Задача";
  }

  function isFinanceTask(task) {
    return task.template_type === "finance";
  }

  function taskItems() {
    return state.tasks.filter(function (task) {
      return !isFinanceTask(task);
    });
  }

  function userLogin() {
    if (!state.user) return "Аккаунт";
    return state.user.email || "Аккаунт";
  }

  function userDisplayName() {
    if (!state.user) return "Аккаунт";
    return state.user.display_name || state.user.email || "Аккаунт";
  }

  function isOverdue(task) {
    if (task.status !== "open" || !task.due_at) return false;
    var due = parseDate(task.due_at);
    return !!due && due.getTime() < Date.now();
  }

  function financeEntries() {
    var entries = [];
    state.tasks.forEach(function (task) {
      if (task.template_type !== "finance" && task.template_type !== "task_finance") {
        return;
      }
      var data = task.extracted_data || {};
      var items = Array.isArray(data.items) ? data.items : [];
      items.forEach(function (item, index) {
        entries.push({
          key: task.id + "-" + index,
          taskId: task.id,
          index: index,
          entry_type: item.entry_type === "income" ? "income" : "expense",
          amount: Number(item.amount) || 0,
          currency: item.currency || "RUB",
          category: item.category || "",
          vendor: item.vendor || "",
          description: item.description || "",
          payment_method: item.payment_method || "",
          object: item.object || "",
          occurred_at: item.occurred_at || task.created_at,
          taskTitle: task.title,
        });
      });
    });
    entries.sort(function (a, b) {
      var da = parseDate(a.occurred_at);
      var db = parseDate(b.occurred_at);
      return (db ? db.getTime() : 0) - (da ? da.getTime() : 0);
    });
    return entries;
  }

  function financeSummary(entries) {
    var income = 0;
    var expense = 0;
    entries.forEach(function (item) {
      if (item.entry_type === "income") income += item.amount;
      else expense += item.amount;
    });
    return { income: income, expense: expense, balance: income - expense };
  }

  /* ---------- Загрузка данных ---------- */

  async function loadAll(silent) {
    if (!silent) {
      state.loading = true;
      render();
    }
    try {
      var results = await Promise.all([
        api("/tasks?limit=200"),
        api("/auth/me"),
        api("/settings/template"),
        api("/kanban"),
      ]);
      state.tasks = results[0].items || [];
      state.total = results[0].total || state.tasks.length;
      state.user = results[1];
      state.template = results[2];
      state.kanban = results[3] || { columns: [], cards: [] };
      state.loading = false;
      renderUser();
      render();
    } catch (err) {
      state.loading = false;
      handleError(err);
      render();
    }
  }

  async function loadMaxSettings(force) {
    if (state.maxSettingsLoaded && !force) return;
    try {
      state.maxSettings = await api("/settings/max");
      state.maxSettingsLoaded = true;
    } catch (err) {
      handleError(err);
    }
  }

  async function loadPrompts(force) {
    if (state.promptsLoaded && !force) return;
    try {
      state.prompts = await api("/settings/prompts");
      state.promptsLoaded = true;
    } catch (err) {
      handleError(err);
    }
  }

  function scheduleReload() {
    if (state.reloadTimer) clearTimeout(state.reloadTimer);
    state.reloadTimer = setTimeout(function () {
      state.reloadTimer = null;
      loadAll(true);
    }, 450);
  }

  /* ---------- WebSocket ---------- */

  function setLive(online) {
    var pill = document.getElementById("live-pill");
    var text = document.getElementById("live-text");
    if (!pill) return;
    pill.classList.toggle("is-offline", !online);
    if (text) text.textContent = online ? "Онлайн" : "Переподключение";
  }

  function connectWs() {
    var token = localStorage.getItem(TOKEN_KEY);
    if (!token) return;
    var proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    var url =
      proto +
      "//" +
      window.location.host +
      "/ws/tasks?token=" +
      encodeURIComponent(token);
    var ws;
    try {
      ws = new WebSocket(url);
    } catch (e) {
      scheduleReconnect();
      return;
    }
    state.ws = ws;
    ws.onopen = function () {
      state.wsRetry = 0;
      setLive(true);
    };
    ws.onclose = function () {
      if (state.ws === ws) state.ws = null;
      setLive(false);
      scheduleReconnect();
    };
    ws.onerror = function () {
      try {
        ws.close();
      } catch (e) {
        /* ignore */
      }
    };
    ws.onmessage = function (event) {
      try {
        var payload = JSON.parse(event.data);
        if (payload && payload.event) scheduleReload();
      } catch (e) {
        /* ignore */
      }
    };
  }

  function scheduleReconnect() {
    state.wsRetry = Math.min(state.wsRetry + 1, 5);
    var delay = Math.min(1000 * Math.pow(2, state.wsRetry - 1), 15000);
    setTimeout(connectWs, delay);
  }

  /* ---------- Навигация и шапка ---------- */

  function tabFromLocation() {
    var hash = (window.location.hash || "").replace("#", "");
    if (TABS.indexOf(hash) !== -1) return hash;
    if (window.location.pathname.indexOf("/portal/tasks") === 0) return "tasks";
    return "overview";
  }

  function setTab(tab) {
    if (TABS.indexOf(tab) === -1) tab = "overview";
    state.tab = tab;
    if (window.location.hash !== "#" + tab) {
      window.location.hash = tab;
    } else {
      render();
    }
  }

  function renderUser() {
    var name = userDisplayName();
    var nameEl = document.getElementById("user-name");
    var avatar = document.getElementById("user-avatar");
    if (nameEl) nameEl.textContent = name;
    if (avatar) {
      var letter = name.replace(/^max/i, "").charAt(0) || name.charAt(0) || "?";
      avatar.textContent = letter.toUpperCase();
    }
  }

  function renderNav() {
    var items = document.querySelectorAll(".nav-item[data-tab]");
    for (var i = 0; i < items.length; i += 1) {
      items[i].classList.toggle(
        "is-active",
        items[i].getAttribute("data-tab") === state.tab
      );
    }
    var counter = document.getElementById("nav-tasks-count");
    if (counter) {
      var open = taskItems().filter(function (t) {
        return t.status === "open";
      }).length;
      counter.textContent = open;
    }
  }

  /* ---------- Общие фрагменты ---------- */

  function emptyState(iconName, title, text, actionHtml) {
    return (
      '<div class="empty-state">' +
      '<span class="empty-icon">' +
      icon(iconName, "icon-xl") +
      "</span>" +
      "<h3>" +
      esc(title) +
      "</h3>" +
      "<p>" +
      esc(text) +
      "</p>" +
      (actionHtml || "") +
      "</div>"
    );
  }

  function skeletonView() {
    return (
      '<div class="kpi-grid">' +
      '<div class="skeleton" style="height:112px"></div>'.repeat(4) +
      "</div>" +
      '<div class="skeleton" style="height:240px"></div>' +
      '<div class="skeleton" style="height:180px"></div>'
    );
  }

  function renderValue(key, value) {
    if (value === null || value === undefined || value === "") return "—";
    if (Array.isArray(value)) {
      if (!value.length) return "—";
      var hasObjects = value.some(function (v) {
        return v !== null && typeof v === "object";
      });
      if (hasObjects) {
        return '<code class="json-block">' + esc(JSON.stringify(value, null, 2)) + "</code>";
      }
      return (
        '<div class="chips">' +
        value
          .map(function (v) {
            return '<span class="badge">' + esc(formatFieldValue(key, v)) + "</span>";
          })
          .join("") +
        "</div>"
      );
    }
    if (typeof value === "object") {
      return '<code class="json-block">' + esc(JSON.stringify(value, null, 2)) + "</code>";
    }
    return esc(formatFieldValue(key, value));
  }

  var WIDE_FIELDS = {
    raw_notes: true,
    next_shift_recommendations: true,
    inventory_notes: true,
    equipment_issues: true,
    safety_incidents: true,
    incidents: true,
  };

  function renderDetails(task) {
    var baseRows = [
      '<div class="kv kv-wide"><dt>Описание</dt><dd>' +
        (task.description ? esc(task.description) : "—") +
        "</dd></div>",
      '<div class="kv"><dt>Исполнитель</dt><dd>' +
        (task.assignee ? esc(task.assignee) : "—") +
        "</dd></div>",
    ];
    if (task.due_at) {
      baseRows.push(
        '<div class="kv"><dt>Срок</dt><dd>' +
          esc(formatDateTime(task.due_at)) +
          "</dd></div>"
      );
    }
    baseRows.push(
      '<div class="kv"><dt>Создано</dt><dd>' +
        esc(formatDateTime(task.created_at)) +
        "</dd></div>",
      '<div class="kv"><dt>Источник</dt><dd>' +
        (task.source === "voice" ? "Голос" : "Текст") +
        "</dd></div>"
    );

    var parts = ['<div class="kv-grid">' + baseRows.join("") + "</div>"];
    var data = task.extracted_data;
    if (data && typeof data === "object") {
      // title/description/due_at/assignee уже показаны выше из полей задачи.
      // items (финансовые операции) во вкладке «Задачи» не дублируем:
      // для них есть отдельная вкладка «Финансы».
      var skip = {
        title: true,
        description: true,
        due_at: true,
        assignee: true,
        items: true,
      };
      var keys = Object.keys(data).filter(function (key) {
        if (skip[key]) return false;
        var value = data[key];
        if (value === null || value === undefined || value === "") return false;
        if (Array.isArray(value) && !value.length) return false;
        return true;
      });
      if (keys.length) {
        parts.push(
          '<div class="kv-grid">' +
            keys
              .map(function (key) {
                var value = data[key];
                var wide =
                  WIDE_FIELDS[key] ||
                  (typeof value === "string" && value.length > 90);
                return (
                  '<div class="kv' +
                  (wide ? " kv-wide" : "") +
                  '"><dt>' +
                  esc(FIELD_LABELS[key] || key) +
                  "</dt><dd>" +
                  renderValue(key, value) +
                  "</dd></div>"
                );
              })
              .join("") +
            "</div>"
        );
      }
    }
    return (
      '<details class="task-details"><summary>Подробности</summary>' +
      parts.join("") +
      "</details>"
    );
  }

  function renderTaskCard(task, compact) {
    var status = STATUS_META[task.status] || { label: task.status, cls: "" };
    var tplTitle = templateTitle(task.template_type);
    var due = task.due_at ? formatDate(task.due_at, true) : "";
    var overdue = isOverdue(task);
    var source = task.source === "voice" ? "Голос" : "Текст";
    var sourceIcon = task.source === "voice" ? "mic" : "edit";
    var checkIcon = task.status === "done" ? "check" : task.status === "cancelled" ? "x" : "";
    var metaParts = [];
    if (due) {
      metaParts.push(
        '<span class="due ' +
          (overdue ? "is-overdue" : "") +
          '">' +
          icon("calendar") +
          (overdue ? "Просрочено: " : "Срок: ") +
          esc(due) +
          "</span>"
      );
    }
    if (task.assignee) {
      metaParts.push("<span>" + icon("user") + esc(task.assignee) + "</span>");
    }
    metaParts.push(
      "<span>" + icon(sourceIcon) + esc(source) + "</span>"
    );
    if (!compact) {
      metaParts.push(
        "<span>" + icon("clock") + esc(formatDate(task.created_at, true)) + "</span>"
      );
    }

    if (compact) {
      return (
        '<div class="compact-row">' +
        '<span class="row-icon">' +
        icon(task.source === "voice" ? "mic" : "check") +
        "</span>" +
        '<div class="row-main">' +
        '<div class="row-title">' +
        esc(task.title) +
        "</div>" +
        '<div class="row-sub">' +
        esc(tplTitle) +
        (due ? " · " + esc(due) : "") +
        "</div>" +
        "</div>" +
        '<span class="badge ' +
        status.cls +
        '">' +
        esc(status.label) +
        "</span>" +
        "</div>"
      );
    }

    return (
      '<article class="card task-card is-' +
      esc(task.status) +
      '" data-task-id="' +
      task.id +
      '">' +
      '<button class="task-check" type="button" data-action="toggle" data-id="' +
      task.id +
      '" aria-label="Переключить статус" title="Переключить статус">' +
      (checkIcon ? icon(checkIcon) : "") +
      "</button>" +
      '<div class="task-main">' +
      '<div class="task-head">' +
      '<div class="task-title">' +
      esc(task.title) +
      "</div>" +
      '<span class="badge badge-accent">' +
      esc(tplTitle) +
      "</span>" +
      '<span class="badge ' +
      status.cls +
      '">' +
      esc(status.label) +
      "</span>" +
      "</div>" +
      '<div class="task-meta">' +
      metaParts.join("") +
      "</div>" +
      renderDetails(task) +
      "</div>" +
      '<div class="task-actions">' +
      '<button class="btn btn-icon" type="button" data-action="edit" data-id="' +
      task.id +
      '" aria-label="Редактировать" title="Редактировать">' +
      icon("edit") +
      "</button>" +
      '<button class="btn btn-icon" type="button" data-action="delete" data-id="' +
      task.id +
      '" aria-label="Удалить" title="Удалить">' +
      icon("trash") +
      "</button>" +
      "</div>" +
      "</article>"
    );
  }

  /* ---------- Вкладка «Обзор» ---------- */

  function renderOverview() {
    var tasks = taskItems();
    var open = tasks.filter(function (t) {
      return t.status === "open";
    });
    var done = tasks.filter(function (t) {
      return t.status === "done";
    });
    var overdue = tasks.filter(isOverdue);
    var entries = financeEntries();
    var summary = financeSummary(entries);
    var recent = tasks.slice(0, 5);
    var financeCount = state.tasks.length - tasks.length;
    var totalTasks = Math.max((state.total || state.tasks.length) - financeCount, 0);
    var currentTpl = state.template.current || "task_finance";
    var tplMeta = TEMPLATE_META[currentTpl] || { icon: "layers", desc: "" };
    var tplTitle = templateTitle(currentTpl);

    var recentHtml = recent.length
      ? '<div class="compact-list">' +
        recent
          .map(function (task) {
            return renderTaskCard(task, true);
          })
          .join("") +
        "</div>"
      : emptyState(
          "inbox",
          "Задач пока нет",
          "Отправьте голосовое или текст боту «Слово в дело» в MAX — задача появится здесь.",
          '<button class="btn btn-primary" type="button" data-action="add-task">' +
            icon("plus") +
            "Новая задача</button>"
        );

    var financeRecent = entries.slice(0, 4);
    var financeHtml = financeRecent.length
      ? '<div class="compact-list">' +
        financeRecent
          .map(function (item) {
            return (
              '<div class="compact-row">' +
              '<span class="row-icon">' +
              icon(item.entry_type === "income" ? "trendUp" : "trendDown") +
              "</span>" +
              '<div class="row-main">' +
              '<div class="row-title">' +
              esc(item.category || item.vendor || item.description || "Операция") +
              "</div>" +
              '<div class="row-sub">' +
              esc(item.vendor || item.taskTitle || "") +
              (item.occurred_at ? " · " + esc(formatDate(item.occurred_at)) : "") +
              "</div>" +
              "</div>" +
              '<span class="row-amount ' +
              item.entry_type +
              '">' +
              (item.entry_type === "income" ? "+" : "−") +
              esc(formatMoney(item.amount, item.currency)) +
              "</span>" +
              "</div>"
            );
          })
          .join("") +
        "</div>"
      : emptyState(
          "finance",
          "Операций пока нет",
          "Отправьте боту голосовое про доход или расход — операция появится в разделе «Финансы»."
        );

    return (
      '<section class="hero">' +
      "<div>" +
      "<h2>Здравствуйте, " +
      esc(userDisplayName()) +
      "!</h2>" +
      "<p>Голосовые сообщения из MAX-бота превращаются в задачи и финансовые операции. Сейчас в работе " +
      open.length +
      " " +
      plural(open.length, "задача", "задачи", "задач") +
      ".</p>" +
      "</div>" +
      '<div class="hero-actions">' +
      '<div class="hero-actions-row">' +
      '<button class="btn btn-secondary" type="button" data-action="stimul">' +
      icon("bolt") +
      "Дать пинка</button>" +
      '<button class="btn btn-secondary" type="button" data-action="advice">' +
      icon("bulb") +
      "Дать совет</button>" +
      "</div>" +
      '<div class="hero-actions-row">' +
      '<button class="btn btn-primary" type="button" data-action="add-task">' +
      icon("plus") +
      "Новая задача</button>" +
      '<button class="btn btn-secondary" type="button" data-action="go-tasks">' +
      "Все задачи" +
      icon("arrowRight") +
      "</button>" +
      "</div>" +
      "</div>" +
      "</section>" +

      '<div class="kpi-grid">' +
      kpi("inbox", "Всего задач", totalTasks, "", "Все источники") +
      kpi("clock", "В работе", open.length, "", "Открытые задачи") +
      kpi("check", "Выполнено", done.length, "success", "Закрытые задачи") +
      kpi(
        "alert",
        "Просрочено",
        overdue.length,
        overdue.length ? "danger" : "",
        "Срок уже прошёл"
      ) +
      "</div>" +

      '<div class="dash-grid">' +
      '<div class="stack">' +
      '<div class="card card-pad">' +
      '<div class="card-head"><div><div class="card-title">Последние задачи</div>' +
      '<div class="card-subtitle">Обновляются в реальном времени</div></div>' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="go-tasks">Все</button></div>' +
      recentHtml +
      "</div>" +
      "</div>" +

      '<div class="stack">' +
      '<div class="card card-pad">' +
      '<div class="card-head"><div><div class="card-title">Финансы</div>' +
      '<div class="card-subtitle">Баланс: ' +
      esc(formatMoney(summary.balance, "RUB")) +
      "</div></div>" +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="go-finance">Все</button></div>' +
      '<div class="kpi-grid" style="grid-template-columns:1fr 1fr;margin-bottom:.85rem">' +
      '<div class="kv"><dt>Доходы</dt><dd style="color:var(--success);font-weight:700">' +
      esc(formatMoney(summary.income, "RUB")) +
      "</dd></div>" +
      '<div class="kv"><dt>Расходы</dt><dd style="color:var(--danger);font-weight:700">' +
      esc(formatMoney(summary.expense, "RUB")) +
      "</dd></div>" +
      "</div>" +
      financeHtml +
      "</div>" +

      '<div class="card card-pad">' +
      '<div class="card-head"><div><div class="card-title">Шаблон извлечения</div>' +
      '<div class="card-subtitle">Что бот извлекает из сообщений</div></div></div>' +
      '<div class="compact-row" style="padding:0">' +
      '<span class="row-icon">' +
      icon(tplMeta.icon) +
      "</span>" +
      '<div class="row-main"><div class="row-title">' +
      esc(tplTitle) +
      "</div>" +
      '<div class="row-sub">' +
      esc(tplMeta.desc) +
      "</div></div>" +
      '<button class="btn btn-secondary btn-sm" type="button" data-action="go-settings">Изменить</button>' +
      "</div>" +
      "</div>" +
      "</div>" +
      "</div>"
    );
  }

  function kpi(iconName, label, value, tone, hint) {
    return (
      '<div class="card kpi">' +
      '<div class="kpi-top"><span class="kpi-label">' +
      esc(label) +
      '</span><span class="kpi-icon ' +
      (tone || "") +
      '">' +
      icon(iconName) +
      "</span></div>" +
      '<div class="kpi-value ' +
      (tone || "") +
      '">' +
      esc(value) +
      "</div>" +
      '<div class="kpi-hint">' +
      esc(hint || "") +
      "</div>" +
      "</div>"
    );
  }

  function plural(n, one, few, many) {
    var mod10 = n % 10;
    var mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return one;
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 10 || mod100 >= 20)) return few;
    return many;
  }

  /* ---------- Вкладка «Задачи» ---------- */

  function filteredTasks() {
    var query = state.search.trim().toLowerCase();
    return taskItems().filter(function (task) {
      if (state.statusFilter !== "all" && task.status !== state.statusFilter) {
        return false;
      }
      if (!query) return true;
      var haystack = [
        task.title,
        task.description || "",
        task.assignee || "",
        templateTitle(task.template_type),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.indexOf(query) !== -1;
    });
  }

  function statusCount(status) {
    var tasks = taskItems();
    if (status === "all") return tasks.length;
    return tasks.filter(function (t) {
      return t.status === status;
    }).length;
  }

  function renderTasks() {
    var allTasks = taskItems();
    var filtered = filteredTasks();
    var filters = [
      ["all", "Все"],
      ["open", "Открытые"],
      ["done", "Выполненные"],
    ];
    var segmented =
      '<div class="segmented" role="tablist">' +
      filters
        .map(function (pair) {
          var active = state.statusFilter === pair[0] ? " is-active" : "";
          return (
            '<button type="button" class="' +
            active.trim() +
            '" data-action="status-filter" data-status="' +
            pair[0] +
            '">' +
            pair[1] +
            ' <span class="count">' +
            statusCount(pair[0]) +
            "</span></button>"
          );
        })
        .join("") +
      "</div>";

    var listHtml = filtered.length
      ? '<div class="task-list">' +
        filtered
          .map(function (task) {
            return renderTaskCard(task, false);
          })
          .join("") +
        "</div>"
      : emptyState(
          allTasks.length ? "search" : "inbox",
          allTasks.length ? "Ничего не найдено" : "Задач пока нет",
          allTasks.length
            ? "Попробуйте изменить поиск или фильтр по статусу."
            : "Отправьте голосовое или текст боту «Слово в дело» в MAX — задача появится здесь.",
          '<button class="btn btn-primary" type="button" data-action="add-task">' +
            icon("plus") +
            "Новая задача</button>"
        );

    return (
      '<div class="card toolbar">' +
      '<div class="input-wrap search">' +
      icon("search") +
      '<input class="input" type="search" id="task-search" placeholder="Поиск по задачам..." value="' +
      esc(state.search) +
      '" aria-label="Поиск по задачам">' +
      "</div>" +
      segmented +
      '<div class="toolbar-spacer"></div>' +
      '<button class="btn btn-stimp" type="button" data-action="stimul" title="Дать пинка: разбор задач и финансов">' +
      icon("bolt") +
      "Дать пинка</button>" +
      '<button class="btn btn-secondary" type="button" data-action="advice" title="Дать совет: разбор планов и финансов от коуча">' +
      icon("bulb") +
      "Дать совет</button>" +
      '<button class="btn btn-icon" type="button" data-action="refresh" aria-label="Обновить" title="Обновить">' +
      icon("refresh") +
      "</button>" +
      "</div>" +
      listHtml
    );
  }

  /* ---------- Вкладка «Канбан» ---------- */

  function kanbanColumns() {
    var columns = (state.kanban && state.kanban.columns) || [];
    if (columns.length) return columns;
    return [
      { key: "backlog", title: "Бэклог" },
      { key: "in_progress", title: "В работе" },
      { key: "review", title: "На проверке" },
      { key: "done", title: "Готово" },
    ];
  }

  function kanbanCards() {
    return (state.kanban && state.kanban.cards) || [];
  }

  function findKanbanCard(id) {
    var cards = kanbanCards();
    for (var i = 0; i < cards.length; i += 1) {
      if (cards[i].id === id) return cards[i];
    }
    return null;
  }

  function kanbanCardsByColumn(key) {
    return kanbanCards()
      .filter(function (card) {
        return card.column === key;
      })
      .sort(function (a, b) {
        return a.position - b.position || a.id - b.id;
      });
  }

  function renderKanbanCard(card) {
    return (
      '<article class="kanban-card" draggable="true" data-card-id="' +
      card.id +
      '" data-column="' +
      esc(card.column) +
      '">' +
      '<div class="kanban-card-head">' +
      '<div class="kanban-card-title">' +
      esc(card.title) +
      "</div>" +
      '<div class="kanban-card-actions">' +
      '<button class="btn btn-icon btn-icon-sm" type="button" data-action="edit-kanban" data-id="' +
      card.id +
      '" aria-label="Редактировать карточку" title="Редактировать">' +
      icon("edit") +
      "</button>" +
      '<button class="btn btn-icon btn-icon-sm btn-icon-danger" type="button" data-action="delete-kanban" data-id="' +
      card.id +
      '" aria-label="Удалить карточку" title="Удалить">' +
      icon("trash") +
      "</button>" +
      "</div>" +
      "</div>" +
      (card.description
        ? '<p class="kanban-card-desc">' + esc(card.description) + "</p>"
        : "") +
      '<div class="kanban-card-foot">' +
      '<button class="btn btn-icon btn-icon-sm kanban-move" type="button" data-action="kanban-move" data-id="' +
      card.id +
      '" data-direction="-1" aria-label="В предыдущую колонку" title="В предыдущую колонку">' +
      icon("arrowLeft") +
      "</button>" +
      '<button class="btn btn-icon btn-icon-sm kanban-move" type="button" data-action="kanban-move" data-id="' +
      card.id +
      '" data-direction="1" aria-label="В следующую колонку" title="В следующую колонку">' +
      icon("arrowRight") +
      "</button>" +
      "</div>" +
      "</article>"
    );
  }

  function renderKanban() {
    var columns = kanbanColumns();
    var totalCards = kanbanCards().length;
    var columnsHtml = columns
      .map(function (column) {
        var cards = kanbanCardsByColumn(column.key);
        var cardsHtml = cards.length
          ? cards
              .map(function (card) {
                return renderKanbanCard(card);
              })
              .join("")
          : '<div class="kanban-empty">Перетащите карточку сюда или добавьте новую</div>';
        return (
          '<section class="kanban-column" data-column="' +
          esc(column.key) +
          '">' +
          '<header class="kanban-column-head">' +
          '<div class="kanban-column-title">' +
          esc(column.title) +
          ' <span class="kanban-count">' +
          cards.length +
          "</span></div>" +
          '<button class="btn btn-icon btn-icon-sm" type="button" data-action="add-kanban" data-column="' +
          esc(column.key) +
          '" aria-label="Добавить карточку в колонку" title="Добавить карточку">' +
          icon("plus") +
          "</button>" +
          "</header>" +
          '<div class="kanban-cards" data-column="' +
          esc(column.key) +
          '">' +
          cardsHtml +
          "</div>" +
          "</section>"
        );
      })
      .join("");

    return (
      '<div class="card toolbar kanban-toolbar">' +
      '<div class="kanban-toolbar-info">' +
      '<div class="card-title">Канбан-доска</div>' +
      '<div class="card-subtitle">' +
      totalCards +
      " " +
      plural(totalCards, "карточка", "карточки", "карточек") +
      " · перетаскивайте карточки между колонками или используйте стрелки</div>" +
      "</div>" +
      '<div class="toolbar-spacer"></div>' +
      '<button class="btn btn-secondary" type="button" data-action="kanban-columns">' +
      icon("settings") +
      "Колонки</button>" +
      '<button class="btn btn-primary" type="button" data-action="add-kanban" data-column="' +
      esc(columns[0].key) +
      '">' +
      icon("plus") +
      "Новая карточка</button>" +
      "</div>" +
      '<div class="kanban-board">' +
      columnsHtml +
      "</div>"
    );
  }

  /* ---------- Вкладка «Финансы» ---------- */

  function renderFinance() {
    var entries = financeEntries();
    var summary = financeSummary(entries);
    var filtered = entries.filter(function (item) {
      if (state.financeFilter === "all") return true;
      return item.entry_type === state.financeFilter;
    });

    var filters = [
      ["all", "Все"],
      ["income", "Доходы"],
      ["expense", "Расходы"],
    ];
    var segmented =
      '<div class="segmented" role="tablist">' +
      filters
        .map(function (pair) {
          var active = state.financeFilter === pair[0] ? " is-active" : "";
          var count = entries.filter(function (item) {
            return pair[0] === "all" || item.entry_type === pair[0];
          }).length;
          return (
            '<button type="button" class="' +
            active.trim() +
            '" data-action="finance-filter" data-filter="' +
            pair[0] +
            '">' +
            pair[1] +
            ' <span class="count">' +
            count +
            "</span></button>"
          );
        })
        .join("") +
      "</div>";

    var tableHtml = filtered.length
      ? '<div class="table-wrap"><table class="table"><thead><tr>' +
        "<th>Дата</th><th>Тип</th><th>Категория</th><th>Контрагент</th>" +
        "<th>Описание</th><th>Оплата</th><th>Сумма</th><th></th>" +
        "</tr></thead><tbody>" +
        filtered
          .map(function (item) {
            return (
              "<tr>" +
              '<td class="muted">' +
              (item.occurred_at ? esc(formatDate(item.occurred_at)) : "—") +
              "</td>" +
              "<td>" +
              (item.entry_type === "income"
                ? '<span class="badge badge-success">Доход</span>'
                : '<span class="badge badge-danger">Расход</span>') +
              "</td>" +
              "<td>" +
              esc(item.category || "—") +
              "</td>" +
              "<td>" +
              esc(item.vendor || "—") +
              "</td>" +
              '<td class="muted">' +
              esc(item.description || item.taskTitle || "—") +
              "</td>" +
              "<td>" +
              esc(item.payment_method ? formatFieldValue("payment_method", item.payment_method) : "—") +
              "</td>" +
              '<td class="num ' +
              item.entry_type +
              '">' +
              (item.entry_type === "income" ? "+" : "−") +
              esc(formatMoney(item.amount, item.currency)) +
              "</td>" +
              '<td class="table-actions">' +
              '<button class="btn btn-icon" type="button" data-action="edit-finance" data-task-id="' +
              item.taskId +
              '" data-index="' +
              item.index +
              '" aria-label="Редактировать операцию" title="Редактировать операцию">' +
              icon("edit") +
              "</button>" +
              '<button class="btn btn-icon btn-icon-danger" type="button" data-action="delete-finance" data-task-id="' +
              item.taskId +
              '" data-index="' +
              item.index +
              '" aria-label="Удалить операцию" title="Удалить операцию">' +
              icon("trash") +
              "</button>" +
              "</td>" +
              "</tr>"
            );
          })
          .join("") +
        "</tbody></table></div>" +
        '<div class="table-foot">' +
        "<span>Доходы: <span class=\"sum income\">" +
        esc(formatMoney(summary.income, "RUB")) +
        "</span></span>" +
        "<span>Расходы: <span class=\"sum expense\">" +
        esc(formatMoney(summary.expense, "RUB")) +
        "</span></span>" +
        "<span>Баланс: <span class=\"sum\">" +
        esc(formatMoney(summary.balance, "RUB")) +
        "</span></span>" +
        "</div>"
      : emptyState(
          "finance",
          "Операций пока нет",
          "Отправьте боту «Слово в дело» голосовое сообщение про доход или расход — например, «Потратил 3500 рублей на материалы»."
        );

    return (
      '<div class="kpi-grid">' +
      kpi("trendUp", "Доходы", formatMoney(summary.income, "RUB"), "success", "По всем операциям") +
      kpi("trendDown", "Расходы", formatMoney(summary.expense, "RUB"), "danger", "По всем операциям") +
      kpi(
        "finance",
        "Баланс",
        formatMoney(summary.balance, "RUB"),
        summary.balance < 0 ? "danger" : "",
        "Доходы минус расходы"
      ) +
      "</div>" +
      '<div class="card card-pad">' +
      '<div class="card-head"><div><div class="card-title">Операции</div>' +
      '<div class="card-subtitle">Из чеков, выписок и сообщений о доходах и расходах</div></div>' +
      segmented +
      "</div>" +
      tableHtml +
      "</div>"
    );
  }

  /* ---------- Вкладка «Настройки» ---------- */

  function renderPromptsForm() {
    var p = state.prompts;
    if (!p) {
      return '<div class="skeleton" style="height:220px"></div>';
    }
    return (
      '<form id="prompts-form" class="auth-form prompts-form" autocomplete="off">' +
      '<div class="prompt-block">' +
      '<div class="prompt-head"><label class="prompt-label" for="stimul-prompt">Промпт для «Дать пинка»</label>' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="reset-prompt" data-prompt="stimul">Сбросить</button></div>' +
      '<textarea class="input textarea prompt-textarea" id="stimul-prompt" name="stimul_prompt" rows="6">' +
      esc(p.stimul_prompt) +
      "</textarea>" +
      '<label class="field" for="stimul-max-chars"><span>Длина ответа, символов</span>' +
      '<input class="input" id="stimul-max-chars" type="number" name="stimul_max_chars" min="100" max="10000" step="50" value="' +
      esc(p.stimul_max_chars) +
      '"></label>' +
      "</div>" +
      '<div class="prompt-block">' +
      '<div class="prompt-head"><label class="prompt-label" for="advice-prompt">Промпт для «Дать совет»</label>' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="reset-prompt" data-prompt="advice">Сбросить</button></div>' +
      '<textarea class="input textarea prompt-textarea" id="advice-prompt" name="advice_prompt" rows="6">' +
      esc(p.advice_prompt) +
      "</textarea>" +
      '<label class="field" for="advice-max-chars"><span>Длина ответа, символов</span>' +
      '<input class="input" id="advice-max-chars" type="number" name="advice_max_chars" min="100" max="10000" step="50" value="' +
      esc(p.advice_max_chars) +
      '"></label>' +
      "</div>" +
      '<button class="btn btn-secondary btn-block" type="submit" id="prompts-submit">' +
      '<span class="spinner" aria-hidden="true"></span><span class="btn-label">Сохранить промпты</span></button>' +
      "</form>"
    );
  }

  function renderSettings() {
    var available = (state.template && state.template.available) || [];
    var current = state.template.current || "task_finance";
    var templateCards = available
      .map(function (tpl) {
        var meta = TEMPLATE_META[tpl.name] || { icon: "layers", desc: "" };
        var active = tpl.name === current;
        return (
          '<button type="button" class="template-card ' +
          (active ? "is-active" : "") +
          '" data-action="select-template" data-template="' +
          esc(tpl.name) +
          '">' +
          '<span class="tpl-check">' +
          icon("check") +
          "</span>" +
          '<span class="tpl-icon">' +
          icon(meta.icon) +
          "</span>" +
          '<span class="tpl-title">' +
          esc(tpl.title_ru) +
          "</span>" +
          '<span class="tpl-desc">' +
          esc(meta.desc) +
          "</span>" +
          "</button>"
        );
      })
      .join("");

    var maxSettings = state.maxSettings || {};
    var botStatus = maxSettings.is_active
      ? '<span class="badge badge-success">Подключён</span>'
      : '<span class="badge">Не подключён</span>';
    var hasToken = maxSettings.has_token
      ? '<span class="badge badge-success">Сохранён</span>'
      : '<span class="badge">Нет</span>';

    var user = state.user || {};
    var createdAt = user.created_at ? formatDateTime(user.created_at) : "—";

    return (
      '<div class="dash-grid">' +
      '<div class="stack">' +
      '<div class="card card-pad">' +
      '<div class="card-head"><div><div class="card-title">Шаблон извлечения</div>' +
      '<div class="card-subtitle">Что именно бот извлекает из каждого сообщения</div></div></div>' +
      '<div class="settings-grid">' +
      (templateCards ||
        emptyState("layers", "Шаблоны недоступны", "Не удалось загрузить список шаблонов.")) +
      "</div>" +
      "</div>" +

      '<div class="card card-pad">' +
      '<div class="card-head"><div><div class="card-title">Промпты и длина ответов</div>' +
      '<div class="card-subtitle">Свой текст инструкции для «Дать пинка» и «Дать совет» и лимит символов</div></div></div>' +
      renderPromptsForm() +
      "</div>" +

      '<div class="card card-pad">' +
      '<div class="card-head"><div><div class="card-title">MAX-бот</div>' +
      '<div class="card-subtitle">Основной бот «Слово в дело» подключён на уровне сервера</div></div></div>' +
      '<div class="info-list">' +
      '<div class="info-row"><span class="label">Собственный бот</span><span class="value">' +
      botStatus +
      "</span></div>" +
      '<div class="info-row"><span class="label">Токен</span><span class="value">' +
      hasToken +
      "</span></div>" +
      (maxSettings.max_bot_id
        ? '<div class="info-row"><span class="label">ID бота</span><span class="value mono">' +
          esc(maxSettings.max_bot_id) +
          "</span></div>"
        : "") +
      "</div>" +
      '<div class="auth-hint" style="margin-top:.9rem">' +
      icon("info") +
      "<div>Чтобы пользоваться ботом, просто напишите <code>/start</code> боту «Слово в дело» в MAX. Подключать собственного бота необязательно.</div>" +
      "</div>" +
      "</div>" +
      "</div>" +

      '<div class="stack">' +
      '<div class="card card-pad">' +
      '<div class="card-head"><div><div class="card-title">Аккаунт</div>' +
      '<div class="card-subtitle">Вход на портал</div></div></div>' +
      '<div class="info-list">' +
      '<div class="info-row"><span class="label">Имя</span><span class="value">' +
      esc(user.display_name || "—") +
      "</span></div>" +
      '<div class="info-row"><span class="label">Логин</span><span class="value mono">' +
      esc(user.email || "—") +
      "</span></div>" +
      '<div class="info-row"><span class="label">Создан</span><span class="value">' +
      esc(createdAt) +
      "</span></div>" +
      "</div>" +
      '<div class="auth-hint" style="margin-top:.9rem">' +
      icon("bot") +
      "<div>Управление аккаунтом — в чате с ботом: <code>/portal</code>, <code>/reset_password</code>, <code>/delete</code>.</div>" +
      "</div>" +
      '<button class="btn btn-danger btn-block" type="button" data-action="logout" style="margin-top:.9rem">' +
      icon("logout") +
      "Выйти из аккаунта</button>" +
      "</div>" +

      '<div class="card card-pad">' +
      '<div class="card-head"><div><div class="card-title">Свой MAX-бот</div>' +
      '<div class="card-subtitle">Необязательно: личный бот вместо общего</div></div></div>' +
      '<form id="max-bot-form" class="auth-form" autocomplete="off">' +
      '<label class="field"><span>Токен бота</span>' +
      '<input class="input" type="password" name="bot_token" placeholder="Вставьте токен из MAX для бизнеса" required></label>' +
      '<label class="field"><span>Секрет webhook</span>' +
      '<input class="input" type="text" name="webhook_secret" placeholder="5–256 символов: латиница, цифры, _ и -" required pattern="[A-Za-z0-9_\\-]{5,256}"></label>' +
      '<button class="btn btn-secondary btn-block" type="submit" id="max-bot-submit">' +
      '<span class="spinner" aria-hidden="true"></span><span class="btn-label">Сохранить бота</span></button>' +
      "</form>" +
      "</div>" +
      "</div>" +
      "</div>"
    );
  }

  /* ---------- Рендер ---------- */

  function render() {
    renderNav();
    var meta = TAB_META[state.tab] || TAB_META.overview;
    var titleEl = document.getElementById("page-title");
    var subtitleEl = document.getElementById("page-subtitle");
    if (titleEl) titleEl.textContent = meta.title;
    if (subtitleEl) subtitleEl.textContent = meta.subtitle;
    document.title = meta.title + " — Слово в дело";

    if (!view) return;
    if (state.loading) {
      view.innerHTML = skeletonView();
      return;
    }
    if (state.tab === "overview") view.innerHTML = renderOverview();
    else if (state.tab === "tasks") view.innerHTML = renderTasks();
    else if (state.tab === "kanban") view.innerHTML = renderKanban();
    else if (state.tab === "finance") view.innerHTML = renderFinance();
    else view.innerHTML = renderSettings();

    if (
      state.tab === "settings" &&
      (!state.maxSettingsLoaded || !state.promptsLoaded)
    ) {
      Promise.all([loadMaxSettings(), loadPrompts()]).then(function () {
        if (state.tab === "settings") view.innerHTML = renderSettings();
      });
    }
  }

  /* ---------- Диалоги ---------- */

  function openTaskDialog(task) {
    if (!dialog || !taskForm) return;
    var titleEl = document.getElementById("task-dialog-title");
    taskForm.reset();
    var errorEl = document.getElementById("task-error");
    if (errorEl) {
      errorEl.textContent = "";
      errorEl.classList.remove("is-visible");
    }
    if (task) {
      if (titleEl) titleEl.textContent = "Редактировать задачу";
      taskForm.id.value = task.id;
      taskForm.title.value = task.title || "";
      taskForm.description.value = task.description || "";
      taskForm.assignee.value = task.assignee || "";
      taskForm.status.value = task.status || "open";
      if (task.due_at) {
        var date = parseDate(task.due_at);
        if (date) {
          var local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
          taskForm.due_at.value = local.toISOString().slice(0, 16);
        }
      }
    } else {
      if (titleEl) titleEl.textContent = "Новая задача";
      taskForm.id.value = "";
      taskForm.status.value = "open";
    }
    dialog.showModal();
    setTimeout(function () {
      taskForm.title.focus();
    }, 40);
  }

  function closeTaskDialog() {
    if (dialog && dialog.open) dialog.close();
  }

  async function submitTaskForm(event) {
    event.preventDefault();
    var errorEl = document.getElementById("task-error");
    var submit = document.getElementById("task-submit");
    if (errorEl) {
      errorEl.textContent = "";
      errorEl.classList.remove("is-visible");
    }
    var id = taskForm.id.value;
    var title = taskForm.title.value.trim();
    if (!title) {
      if (errorEl) {
        errorEl.textContent = "Введите название задачи";
        errorEl.classList.add("is-visible");
      }
      return;
    }
    var dueValue = taskForm.due_at.value;
    var dueIso = dueValue ? new Date(dueValue).toISOString() : null;
    var payload = {
      title: title,
      description: taskForm.description.value.trim() || null,
      due_at: dueIso,
      assignee: taskForm.assignee.value.trim() || null,
    };
    if (submit) submit.setAttribute("aria-busy", "true");
    try {
      if (id) {
        payload.status = taskForm.status.value;
        await api("/tasks/" + id, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        toast("Задача обновлена", "success");
      } else {
        payload.source = "text";
        await api("/tasks", { method: "POST", body: JSON.stringify(payload) });
        toast("Задача создана", "success");
      }
      closeTaskDialog();
      await loadAll(true);
    } catch (err) {
      if (errorEl) {
        errorEl.textContent = err.message || "Не удалось сохранить задачу";
        errorEl.classList.add("is-visible");
      }
    } finally {
      if (submit) submit.removeAttribute("aria-busy");
    }
  }

  /* ---------- Диалог финансовой операции ---------- */

  function openFinanceDialog(taskId, index) {
    if (!financeDialog || !financeForm) return;
    var entry = null;
    var entries = financeEntries();
    for (var i = 0; i < entries.length; i += 1) {
      if (entries[i].taskId === taskId && entries[i].index === index) {
        entry = entries[i];
        break;
      }
    }
    if (!entry) return;
    var errorEl = document.getElementById("finance-error");
    if (errorEl) {
      errorEl.textContent = "";
      errorEl.classList.remove("is-visible");
    }
    financeForm.reset();
    financeForm.task_id.value = taskId;
    financeForm.item_index.value = index;
    financeForm.entry_type.value = entry.entry_type;
    financeForm.amount.value = entry.amount;
    financeForm.currency.value = entry.currency || "RUB";
    financeForm.category.value = entry.category || "";
    financeForm.vendor.value = entry.vendor || "";
    financeForm.description.value = entry.description || "";
    financeForm.payment_method.value = entry.payment_method || "";
    financeForm.occurred_at.value = toLocalInputValue(entry.occurred_at);
    financeDialog.showModal();
    setTimeout(function () {
      financeForm.amount.focus();
    }, 40);
  }

  function closeFinanceDialog() {
    if (financeDialog && financeDialog.open) financeDialog.close();
  }

  async function submitFinanceForm(event) {
    event.preventDefault();
    var form = event.target;
    var errorEl = document.getElementById("finance-error");
    var submit = document.getElementById("finance-submit");
    if (errorEl) {
      errorEl.textContent = "";
      errorEl.classList.remove("is-visible");
    }
    var amount = parseFloat(String(form.amount.value).replace(",", "."));
    if (isNaN(amount) || amount < 0) {
      if (errorEl) {
        errorEl.textContent = "Укажите сумму числом (0 или больше)";
        errorEl.classList.add("is-visible");
      }
      return;
    }
    var dateValue = form.occurred_at.value;
    var payload = {
      entry_type: form.entry_type.value,
      amount: amount,
      currency: (form.currency.value.trim() || "RUB").toUpperCase(),
      category: form.category.value.trim() || null,
      vendor: form.vendor.value.trim() || null,
      description: form.description.value.trim() || null,
      payment_method: form.payment_method.value || null,
      occurred_at: dateValue ? new Date(dateValue).toISOString() : null,
    };
    if (submit) submit.setAttribute("aria-busy", "true");
    try {
      var updated = await api(
        "/tasks/" + form.task_id.value + "/finance/" + form.item_index.value,
        { method: "PATCH", body: JSON.stringify(payload) }
      );
      var idx = state.tasks.findIndex(function (t) {
        return t.id === updated.id;
      });
      if (idx !== -1) state.tasks[idx] = updated;
      closeFinanceDialog();
      render();
      toast("Операция обновлена", "success");
      await loadAll(true);
    } catch (err) {
      if (errorEl) {
        errorEl.textContent = err.message || "Не удалось сохранить операцию";
        errorEl.classList.add("is-visible");
      }
    } finally {
      if (submit) submit.removeAttribute("aria-busy");
    }
  }

  /* ---------- Диалоги канбана ---------- */

  function fillKanbanColumnOptions(selected) {
    var select = document.getElementById("kanban-column");
    if (!select) return;
    select.innerHTML = kanbanColumns()
      .map(function (column) {
        return (
          '<option value="' +
          esc(column.key) +
          '"' +
          (column.key === selected ? " selected" : "") +
          ">" +
          esc(column.title) +
          "</option>"
        );
      })
      .join("");
  }

  function openKanbanDialog(card, columnKey) {
    if (!kanbanDialog || !kanbanForm) return;
    var titleEl = document.getElementById("kanban-dialog-title");
    var errorEl = document.getElementById("kanban-error");
    kanbanForm.reset();
    if (errorEl) {
      errorEl.textContent = "";
      errorEl.classList.remove("is-visible");
    }
    if (card) {
      if (titleEl) titleEl.textContent = "Редактировать карточку";
      kanbanForm.card_id.value = card.id;
      kanbanForm.title.value = card.title || "";
      kanbanForm.description.value = card.description || "";
      fillKanbanColumnOptions(card.column);
    } else {
      if (titleEl) titleEl.textContent = "Новая карточка";
      kanbanForm.card_id.value = "";
      fillKanbanColumnOptions(columnKey || kanbanColumns()[0].key);
    }
    kanbanDialog.showModal();
    setTimeout(function () {
      kanbanForm.title.focus();
    }, 40);
  }

  function closeKanbanDialog() {
    if (kanbanDialog && kanbanDialog.open) kanbanDialog.close();
  }

  async function submitKanbanForm(event) {
    event.preventDefault();
    var form = event.target;
    var errorEl = document.getElementById("kanban-error");
    var submit = document.getElementById("kanban-submit");
    if (errorEl) {
      errorEl.textContent = "";
      errorEl.classList.remove("is-visible");
    }
    var title = form.title.value.trim();
    if (!title) {
      if (errorEl) {
        errorEl.textContent = "Введите название карточки";
        errorEl.classList.add("is-visible");
      }
      return;
    }
    var id = form.card_id.value;
    var payload = {
      title: title,
      description: form.description.value.trim() || null,
      column: form.column.value,
    };
    if (submit) submit.setAttribute("aria-busy", "true");
    try {
      if (id) {
        await api("/kanban/cards/" + id, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        toast("Карточка обновлена", "success");
      } else {
        await api("/kanban/cards", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        toast("Карточка добавлена", "success");
      }
      closeKanbanDialog();
      await loadAll(true);
    } catch (err) {
      if (errorEl) {
        errorEl.textContent = err.message || "Не удалось сохранить карточку";
        errorEl.classList.add("is-visible");
      }
    } finally {
      if (submit) submit.removeAttribute("aria-busy");
    }
  }

  function openKanbanColumnsDialog() {
    if (!kanbanColumnsDialog) return;
    var container = document.getElementById("kanban-columns-fields");
    if (!container) return;
    container.innerHTML = kanbanColumns()
      .map(function (column, index) {
        return (
          '<label class="field"><span>Колонка ' +
          (index + 1) +
          "</span>" +
          '<input class="input" type="text" name="col_' +
          esc(column.key) +
          '" maxlength="60" value="' +
          esc(column.title) +
          '" required></label>'
        );
      })
      .join("");
    kanbanColumnsDialog.showModal();
  }

  function closeKanbanColumnsDialog() {
    if (kanbanColumnsDialog && kanbanColumnsDialog.open) {
      kanbanColumnsDialog.close();
    }
  }

  async function submitKanbanColumnsForm(event) {
    event.preventDefault();
    var form = event.target;
    var columns = kanbanColumns();
    var payload = {};
    for (var i = 0; i < columns.length; i += 1) {
      var key = columns[i].key;
      var input = form["col_" + key];
      var value = input ? input.value.trim() : "";
      if (!value) {
        toast("Название колонки не может быть пустым", "error");
        return;
      }
      payload[key] = value;
    }
    var submit = document.getElementById("kanban-columns-submit");
    if (submit) submit.setAttribute("aria-busy", "true");
    try {
      var board = await api("/kanban/columns", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      state.kanban = board || state.kanban;
      closeKanbanColumnsDialog();
      render();
      toast("Колонки обновлены", "success");
    } catch (err) {
      handleError(err);
    } finally {
      if (submit) submit.removeAttribute("aria-busy");
    }
  }

  async function moveKanbanCard(id, direction) {
    var card = findKanbanCard(id);
    if (!card) return;
    var columns = kanbanColumns();
    var currentIndex = -1;
    for (var i = 0; i < columns.length; i += 1) {
      if (columns[i].key === card.column) {
        currentIndex = i;
        break;
      }
    }
    var nextIndex = currentIndex + direction;
    if (currentIndex === -1 || nextIndex < 0 || nextIndex >= columns.length) {
      return;
    }
    try {
      await api("/kanban/cards/" + id, {
        method: "PATCH",
        body: JSON.stringify({ column: columns[nextIndex].key }),
      });
      await loadAll(true);
    } catch (err) {
      handleError(err);
    }
  }

  function askDeleteKanban(id) {
    var card = findKanbanCard(id);
    if (!card) return;
    state.pendingDelete = { type: "kanban", id: id };
    setConfirmDialog(
      "Удалить карточку?",
      "Карточка «" + card.title + "» будет удалена безвозвратно. Продолжить?",
      "Удалить карточку"
    );
    if (confirmDialog) confirmDialog.showModal();
  }

  /* ---------- Перетаскивание карточек ---------- */

  function clearDropIndicators() {
    if (!view) return;
    var nodes = view.querySelectorAll(
      ".kanban-column.is-drop-target, .kanban-card.drop-before, .kanban-card.drop-after"
    );
    for (var i = 0; i < nodes.length; i += 1) {
      nodes[i].classList.remove(
        "is-drop-target",
        "drop-before",
        "drop-after"
      );
    }
  }

  function onViewDragStart(event) {
    var card = event.target.closest(".kanban-card");
    if (!card) return;
    state.dragCardId = Number(card.getAttribute("data-card-id"));
    card.classList.add("is-dragging");
    if (event.dataTransfer) {
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", String(state.dragCardId));
    }
  }

  function onViewDragEnd(event) {
    var card = event.target.closest(".kanban-card");
    if (card) card.classList.remove("is-dragging");
    state.dragCardId = null;
    clearDropIndicators();
  }

  function onViewDragOver(event) {
    if (!state.dragCardId) return;
    var column = event.target.closest(".kanban-column");
    if (!column) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    clearDropIndicators();
    column.classList.add("is-drop-target");
    var card = event.target.closest(".kanban-card");
    if (card && !card.classList.contains("is-dragging")) {
      var rect = card.getBoundingClientRect();
      var before = event.clientY < rect.top + rect.height / 2;
      card.classList.add(before ? "drop-before" : "drop-after");
    }
  }

  async function onViewDrop(event) {
    if (!state.dragCardId) return;
    var column = event.target.closest(".kanban-column");
    if (!column) return;
    event.preventDefault();
    var cardId = state.dragCardId;
    state.dragCardId = null;
    var targetColumn = column.getAttribute("data-column");
    var cardsEl = column.querySelector(".kanban-cards");
    var cardEls = cardsEl
      ? Array.prototype.slice.call(
          cardsEl.querySelectorAll(".kanban-card:not(.is-dragging)")
        )
      : [];
    var targetCard = event.target.closest(".kanban-card:not(.is-dragging)");
    var position = cardEls.length;
    if (targetCard) {
      var index = cardEls.indexOf(targetCard);
      if (index !== -1) {
        var rect = targetCard.getBoundingClientRect();
        position =
          event.clientY < rect.top + rect.height / 2 ? index : index + 1;
      }
    }
    clearDropIndicators();
    try {
      await api("/kanban/cards/" + cardId, {
        method: "PATCH",
        body: JSON.stringify({ column: targetColumn, position: position }),
      });
      await loadAll(true);
    } catch (err) {
      handleError(err);
    }
  }

  function setConfirmDialog(title, text, okLabel) {
    var titleEl = document.getElementById("confirm-title");
    var textEl = document.getElementById("confirm-text");
    var okEl = document.getElementById("confirm-ok");
    if (titleEl) titleEl.textContent = title;
    if (textEl) textEl.textContent = text;
    if (okEl) okEl.textContent = okLabel;
  }

  function askDelete(id) {
    var task = state.tasks.find(function (t) {
      return t.id === id;
    });
    if (!task) return;
    state.pendingDelete = { type: "task", id: id };
    setConfirmDialog(
      "Удалить задачу?",
      "Задача «" + task.title + "» будет удалена безвозвратно. Продолжить?",
      "Удалить задачу"
    );
    if (confirmDialog) confirmDialog.showModal();
  }

  function askDeleteFinance(taskId, index) {
    var entry = null;
    var entries = financeEntries();
    for (var i = 0; i < entries.length; i += 1) {
      if (entries[i].taskId === taskId && entries[i].index === index) {
        entry = entries[i];
        break;
      }
    }
    if (!entry) return;
    state.pendingDelete = { type: "finance", taskId: taskId, index: index };
    var label =
      entry.category || entry.vendor || entry.description || "Операция";
    setConfirmDialog(
      "Удалить операцию?",
      "Операция «" +
        label +
        "» на " +
        formatMoney(entry.amount, entry.currency) +
        " будет удалена безвозвратно. Продолжить?",
      "Удалить операцию"
    );
    if (confirmDialog) confirmDialog.showModal();
  }

  async function confirmDelete() {
    var pending = state.pendingDelete;
    state.pendingDelete = null;
    if (confirmDialog && confirmDialog.open) confirmDialog.close();
    if (!pending) return;
    try {
      if (pending.type === "kanban") {
        await api("/kanban/cards/" + pending.id, { method: "DELETE" });
        if (state.kanban && Array.isArray(state.kanban.cards)) {
          state.kanban.cards = state.kanban.cards.filter(function (card) {
            return card.id !== pending.id;
          });
        }
        render();
        toast("Карточка удалена", "success");
        await loadAll(true);
        return;
      }
      if (pending.type === "finance") {
        var updated = await api(
          "/tasks/" + pending.taskId + "/finance/" + pending.index,
          { method: "DELETE" }
        );
        if (updated) {
          var idx = state.tasks.findIndex(function (t) {
            return t.id === pending.taskId;
          });
          if (idx !== -1) state.tasks[idx] = updated;
        } else {
          state.tasks = state.tasks.filter(function (t) {
            return t.id !== pending.taskId;
          });
          state.total = Math.max((state.total || 1) - 1, 0);
        }
        render();
        toast("Операция удалена", "success");
        await loadAll(true);
        return;
      }
      await api("/tasks/" + pending.id, { method: "DELETE" });
      // Убираем задачу из текущего списка сразу, не дожидаясь перезагрузки.
      state.tasks = state.tasks.filter(function (t) {
        return t.id !== pending.id;
      });
      state.total = Math.max((state.total || 1) - 1, 0);
      render();
      toast("Задача удалена", "success");
      await loadAll(true);
    } catch (err) {
      handleError(err);
    }
  }

  /* ---------- Действия ---------- */

  async function toggleTask(id) {
    var task = state.tasks.find(function (t) {
      return t.id === id;
    });
    if (!task) return;
    var next = task.status === "done" ? "open" : "done";
    try {
      var updated = await api("/tasks/" + id, {
        method: "PATCH",
        body: JSON.stringify({ status: next }),
      });
      // Берём задачу из ответа сервера и перерисовываем вкладку: если новый
      // статус не подходит под текущий фильтр, задача сразу уходит из списка.
      var index = state.tasks.findIndex(function (t) {
        return t.id === id;
      });
      if (index !== -1) {
        state.tasks[index] = updated || task;
      }
      render();
      toast(next === "done" ? "Задача выполнена" : "Задача возвращена в работу", "success");
    } catch (err) {
      handleError(err);
    }
  }

  async function showStimul() {
    if (stimulText) stimulText.textContent = "Секунду, подбираю слова...";
    if (stimulDialog) stimulDialog.showModal();
    try {
      var data = await api("/tasks/stimul");
      if (stimulText) {
        stimulText.textContent =
          (data && data.text) || "Пока нечего сказать — сделай хоть что-нибудь.";
      }
    } catch (err) {
      if (stimulDialog && stimulDialog.open) stimulDialog.close();
      handleError(err);
    }
  }

  async function showAdvice() {
    if (adviceText) adviceText.textContent = "Секунду, готовлю разбор...";
    if (adviceDialog) adviceDialog.showModal();
    try {
      var data = await api("/tasks/advice");
      if (adviceText) {
        adviceText.textContent =
          (data && data.text) || "Пока нечего советовать — начни с одной задачи.";
      }
    } catch (err) {
      if (adviceDialog && adviceDialog.open) adviceDialog.close();
      handleError(err);
    }
  }

  async function selectTemplate(name) {
    if (!name || name === state.template.current) return;
    try {
      await api("/settings/template", {
        method: "PUT",
        body: JSON.stringify({ template: name }),
      });
      state.template.current = name;
      render();
      toast("Шаблон извлечения изменён: " + templateTitle(name), "success");
    } catch (err) {
      handleError(err);
    }
  }

  function resetPrompt(kind) {
    if (!state.prompts) return;
    var isAdvice = kind === "advice";
    var input = document.getElementById(
      isAdvice ? "advice-prompt" : "stimul-prompt"
    );
    var defField = isAdvice ? "advice_default_prompt" : "stimul_default_prompt";
    if (input) input.value = state.prompts[defField] || "";
    toast(
      "Промпт сброшен к стандартному — нажмите «Сохранить промпты»",
      "info"
    );
  }

  async function submitPromptsForm(event) {
    event.preventDefault();
    var form = event.target;
    var submit = document.getElementById("prompts-submit");
    var stimulMax = parseInt(form.stimul_max_chars.value, 10);
    var adviceMax = parseInt(form.advice_max_chars.value, 10);
    var payload = {
      stimul_prompt: form.stimul_prompt.value.trim(),
      advice_prompt: form.advice_prompt.value.trim(),
      stimul_max_chars: stimulMax,
      advice_max_chars: adviceMax,
    };
    if (!payload.stimul_prompt || !payload.advice_prompt) {
      toast("Промпт не может быть пустым", "error");
      return;
    }
    if (
      !(stimulMax >= 100 && stimulMax <= 10000) ||
      !(adviceMax >= 100 && adviceMax <= 10000)
    ) {
      toast("Длина ответа — от 100 до 10 000 символов", "error");
      return;
    }
    if (submit) submit.setAttribute("aria-busy", "true");
    try {
      await api("/settings/prompts", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      state.prompts = Object.assign({}, state.prompts, payload);
      toast("Промпты сохранены", "success");
    } catch (err) {
      handleError(err);
    } finally {
      if (submit) submit.removeAttribute("aria-busy");
    }
  }

  async function submitMaxBotForm(event) {
    event.preventDefault();
    var form = event.target;
    var submit = document.getElementById("max-bot-submit");
    var botToken = form.bot_token.value.trim();
    var secret = form.webhook_secret.value.trim();
    if (!botToken || !secret) return;
    if (submit) submit.setAttribute("aria-busy", "true");
    try {
      await api("/settings/max", {
        method: "PUT",
        body: JSON.stringify({ bot_token: botToken, webhook_secret: secret }),
      });
      form.reset();
      await loadMaxSettings(true);
      if (state.tab === "settings") view.innerHTML = renderSettings();
      toast("Собственный бот подключён", "success");
    } catch (err) {
      toast(err.message || "Не удалось подключить бота", "error");
    } finally {
      if (submit) submit.removeAttribute("aria-busy");
    }
  }

  function logout() {
    localStorage.removeItem(TOKEN_KEY);
    window.location.href = "/login";
  }

  /* ---------- События ---------- */

  function onViewClick(event) {
    var target = event.target.closest("[data-action]");
    if (!target) return;
    var action = target.getAttribute("data-action");
    var id = target.getAttribute("data-id");
    if (action === "add-task") {
      openTaskDialog(null);
    } else if (action === "edit") {
      var task = state.tasks.find(function (t) {
        return t.id === Number(id);
      });
      if (task) openTaskDialog(task);
    } else if (action === "delete") {
      askDelete(Number(id));
    } else if (action === "delete-finance") {
      askDeleteFinance(
        Number(target.getAttribute("data-task-id")),
        Number(target.getAttribute("data-index"))
      );
    } else if (action === "edit-finance") {
      openFinanceDialog(
        Number(target.getAttribute("data-task-id")),
        Number(target.getAttribute("data-index"))
      );
    } else if (action === "add-kanban") {
      openKanbanDialog(null, target.getAttribute("data-column"));
    } else if (action === "edit-kanban") {
      var kanbanCard = findKanbanCard(Number(id));
      if (kanbanCard) openKanbanDialog(kanbanCard, null);
    } else if (action === "delete-kanban") {
      askDeleteKanban(Number(id));
    } else if (action === "kanban-columns") {
      openKanbanColumnsDialog();
    } else if (action === "kanban-move") {
      moveKanbanCard(Number(id), Number(target.getAttribute("data-direction")));
    } else if (action === "reset-prompt") {
      resetPrompt(target.getAttribute("data-prompt"));
    } else if (action === "toggle") {
      toggleTask(Number(id));
    } else if (action === "status-filter") {
      state.statusFilter = target.getAttribute("data-status") || "all";
      render();
    } else if (action === "finance-filter") {
      state.financeFilter = target.getAttribute("data-filter") || "all";
      render();
    } else if (action === "select-template") {
      selectTemplate(target.getAttribute("data-template"));
    } else if (action === "go-tasks") {
      setTab("tasks");
    } else if (action === "go-finance") {
      setTab("finance");
    } else if (action === "go-settings") {
      setTab("settings");
    } else if (action === "refresh") {
      loadAll(true);
    } else if (action === "stimul") {
      showStimul();
    } else if (action === "advice") {
      showAdvice();
    } else if (action === "logout") {
      logout();
    }
  }

  function onViewInput(event) {
    if (event.target && event.target.id === "task-search") {
      state.search = event.target.value;
      var filtered = filteredTasks();
      // Перерисовываем только список, чтобы не терять фокус в поиске.
      var parent = view;
      if (!parent) return;
      var html = filtered.length
        ? '<div class="task-list">' +
          filtered
            .map(function (task) {
              return renderTaskCard(task, false);
            })
            .join("") +
          "</div>"
        : emptyState(
            "search",
            "Ничего не найдено",
            "Попробуйте изменить поиск или фильтр по статусу."
          );
      var existing = parent.querySelector(".task-list");
      if (existing) {
        existing.outerHTML = html;
      } else {
        var empty = parent.querySelector(".empty-state");
        if (empty) empty.outerHTML = html;
      }
    }
  }

  function initEvents() {
    if (view) {
      view.addEventListener("click", onViewClick);
      view.addEventListener("input", onViewInput);
      view.addEventListener("dragstart", onViewDragStart);
      view.addEventListener("dragend", onViewDragEnd);
      view.addEventListener("dragover", onViewDragOver);
      view.addEventListener("drop", onViewDrop);
    }

    var addBtn = document.getElementById("add-task-btn");
    if (addBtn) {
      addBtn.addEventListener("click", function () {
        openTaskDialog(null);
      });
    }

    var logoutBtn = document.getElementById("logout-btn");
    if (logoutBtn) logoutBtn.addEventListener("click", logout);

    if (taskForm) taskForm.addEventListener("submit", submitTaskForm);

    var cancelBtns = [
      document.getElementById("task-cancel"),
      document.getElementById("task-cancel-2"),
    ];
    cancelBtns.forEach(function (btn) {
      if (btn) btn.addEventListener("click", closeTaskDialog);
    });

    var financeCancelBtns = [
      document.getElementById("finance-cancel"),
      document.getElementById("finance-cancel-2"),
    ];
    financeCancelBtns.forEach(function (btn) {
      if (btn) btn.addEventListener("click", closeFinanceDialog);
    });
    if (financeDialog) {
      financeDialog.addEventListener("click", function (event) {
        if (event.target === financeDialog) closeFinanceDialog();
      });
    }

    var kanbanCancelBtns = [
      document.getElementById("kanban-cancel"),
      document.getElementById("kanban-cancel-2"),
    ];
    kanbanCancelBtns.forEach(function (btn) {
      if (btn) btn.addEventListener("click", closeKanbanDialog);
    });
    if (kanbanDialog) {
      kanbanDialog.addEventListener("click", function (event) {
        if (event.target === kanbanDialog) closeKanbanDialog();
      });
    }

    var columnsCancelBtns = [
      document.getElementById("kanban-columns-cancel"),
      document.getElementById("kanban-columns-cancel-2"),
    ];
    columnsCancelBtns.forEach(function (btn) {
      if (btn) btn.addEventListener("click", closeKanbanColumnsDialog);
    });
    if (kanbanColumnsDialog) {
      kanbanColumnsDialog.addEventListener("click", function (event) {
        if (event.target === kanbanColumnsDialog) closeKanbanColumnsDialog();
      });
    }

    var confirmCancel = document.getElementById("confirm-cancel");
    if (confirmCancel) {
      confirmCancel.addEventListener("click", function () {
        state.pendingDelete = null;
        if (confirmDialog && confirmDialog.open) confirmDialog.close();
      });
    }
    var confirmOk = document.getElementById("confirm-ok");
    if (confirmOk) confirmOk.addEventListener("click", confirmDelete);

    var stimulClose = document.getElementById("stimul-close");
    var stimulOk = document.getElementById("stimul-ok");
    [stimulClose, stimulOk].forEach(function (btn) {
      if (btn) {
        btn.addEventListener("click", function () {
          if (stimulDialog && stimulDialog.open) stimulDialog.close();
        });
      }
    });
    if (stimulDialog) {
      stimulDialog.addEventListener("click", function (event) {
        if (event.target === stimulDialog) stimulDialog.close();
      });
    }

    var adviceClose = document.getElementById("advice-close");
    var adviceOk = document.getElementById("advice-ok");
    [adviceClose, adviceOk].forEach(function (btn) {
      if (btn) {
        btn.addEventListener("click", function () {
          if (adviceDialog && adviceDialog.open) adviceDialog.close();
        });
      }
    });
    if (adviceDialog) {
      adviceDialog.addEventListener("click", function (event) {
        if (event.target === adviceDialog) adviceDialog.close();
      });
    }

    if (dialog) {
      dialog.addEventListener("click", function (event) {
        if (event.target === dialog) closeTaskDialog();
      });
    }
    if (confirmDialog) {
      confirmDialog.addEventListener("click", function (event) {
        if (event.target === confirmDialog) confirmDialog.close();
      });
    }

    window.addEventListener("hashchange", function () {
      state.tab = tabFromLocation();
      render();
    });

    document.addEventListener("submit", function (event) {
      if (!event.target || !event.target.getAttribute) return;
      // Не event.target.id: если в форме есть поле name="id", браузер
      // возвращает в form.id сам input, а не строку с id формы.
      var formId = event.target.getAttribute("id");
      if (formId === "max-bot-form") {
        submitMaxBotForm(event);
      } else if (formId === "prompts-form") {
        submitPromptsForm(event);
      } else if (formId === "finance-form") {
        submitFinanceForm(event);
      } else if (formId === "kanban-form") {
        submitKanbanForm(event);
      } else if (formId === "kanban-columns-form") {
        submitKanbanColumnsForm(event);
      }
    });
  }

  /* ---------- Старт ---------- */

  function init() {
    state.tab = tabFromLocation();
    initEvents();
    renderUser();
    render();
    loadAll();
    connectWs();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
