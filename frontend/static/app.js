"use strict";

/*
 * Страница автосервиса: список автомобилей, вход, создание, редактирование, удаление,
 * страница автомобиля со списком ремонтов.
 *
 * Безопасность:
 *  - весь текст из API выводится через textContent / createTextNode, разметка из данных не строится;
 *  - вход через HttpOnly-cookie (JavaScript её не видит), токены в браузерном хранилище не лежат;
 *  - CSRF-токен лежит только в памяти страницы и уходит в заголовке X-CSRF-Token.
 */
(() => {
  const BASE = document.currentScript.dataset.apiBase || "";
  const PAGE_SIZE = 10;

  const state = {
    me: null, // текущий пользователь или null
    csrf: null, // CSRF-токен текущей сессии (только в памяти)
    q: "", // строка поиска
    offset: 0, // смещение в списке
    editingId: null, // id автомобиля, который сейчас редактируется
  };
  let renderToken = 0; // чтобы устаревший ответ не перерисовал страницу

  const FIELD_LABELS = {
    brand: "Марка",
    plate: "Госномер",
    owner: "Владелец",
    year: "Год выпуска",
    description: "Описание работ",
    cost: "Стоимость",
    username: "Логин",
    password: "Пароль",
    status: "Статус",
    limit: "Размер страницы",
    offset: "Смещение",
  };
  const STATUS_LABELS = { accepted: "Принят", in_progress: "В работе", done: "Готов" };
  const NEXT_STATUS = { accepted: "in_progress", in_progress: "done" };

  // ------------------------------------------------------------ построение DOM из безопасных узлов

  /** Создаёт элемент. Дети-строки становятся текстовыми узлами, а не HTML-разметкой. */
  function h(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === false || value === null || value === undefined) continue;
      if (key === "class") node.className = value;
      else if (key === "value") node.value = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  const $ = (id) => document.getElementById(id);

  function showAlert(kind, text) {
    const box = $("alert");
    box.className = `alert ${kind}`;
    box.textContent = text;
    box.hidden = false;
  }

  function hideAlert() {
    const box = $("alert");
    box.hidden = true;
    box.textContent = "";
  }

  // ------------------------------------------------------------ работа с API

  class ApiError extends Error {
    constructor(status, body, headers) {
      super(`HTTP ${status}`);
      this.status = status; // 0 = нет связи с сервером
      this.body = body;
      this.headers = headers;
    }
  }

  async function api(method, path, body) {
    const headers = {};
    const options = { method, headers, credentials: "include" };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    if (method !== "GET" && state.csrf) headers["X-CSRF-Token"] = state.csrf;

    let response;
    try {
      response = await fetch(BASE + path, options);
    } catch (e) {
      throw new ApiError(0, null, null);
    }
    let data = null;
    if (response.status !== 204) {
      try {
        data = await response.json();
      } catch (e) {
        data = null;
      }
    }
    if (!response.ok) throw new ApiError(response.status, data, response.headers);
    return { data, headers: response.headers };
  }

  /** Переводит текст ошибки валидации сервера в понятную фразу. */
  function humanize(text) {
    if (/обязательн|required/i.test(text)) return "обязательное поле";
    if (/at least|не может быть пуст/i.test(text)) return "не может быть пустым";
    if (/at most|слишком длин/i.test(text)) return "слишком длинное значение";
    if (/greater than|less than|ge |le /i.test(text)) return "значение вне допустимых пределов";
    if (/integer|number|float|valid/i.test(text)) return "нужно указать число";
    return text;
  }

  function describeError(err) {
    if (!(err instanceof ApiError)) return `Что-то пошло не так: ${err.message}`;
    const text = err.body && typeof err.body.error === "string" ? err.body.error : "";
    const field = err.body && err.body.field;
    switch (err.status) {
      case 0:
        return "Нет связи с сервером. Проверьте, что он запущен.";
      case 400:
        if (field && field !== "body") {
          return `Проверьте поле «${FIELD_LABELS[field] || field}»: ${humanize(text)}.`;
        }
        return `Некорректный запрос: ${text}`;
      case 401:
        return text && text !== "Требуется аутентификация" ? text : "Нужно войти в систему.";
      case 403:
        return state.me ? `Нет прав на это действие: ${text}` : "Нужно войти в систему.";
      case 404:
        return "Не найдено: такой записи нет (возможно, её уже удалили).";
      case 409:
        return `Действие невозможно: ${text}`;
      case 429: {
        const wait = err.headers && err.headers.get("Retry-After");
        return `Слишком много неудачных попыток входа. Повторите через ${wait || "минуту"} с.`;
      }
      default:
        return err.status >= 500
          ? "Ошибка сервера, попробуйте позже."
          : `Ошибка ${err.status}: ${text}`;
    }
  }

  function resetSession() {
    state.me = null;
    state.csrf = null;
    state.editingId = null;
  }

  function handleError(err) {
    if (err instanceof ApiError && err.status === 401 && state.me) {
      resetSession();
      renderAuth();
      route(true);
      showAlert("error", "Сессия истекла, войдите снова.");
      return;
    }
    showAlert("error", describeError(err));
  }

  // ------------------------------------------------------------ форматирование

  function fmtDate(iso) {
    if (!iso) return "—";
    const hasZone = /[zZ]$|[+-]\d\d:?\d\d$/.test(iso);
    const date = new Date(hasZone ? iso : `${iso}Z`);
    return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString("ru-RU");
  }

  const fmtMoney = (value) => `${Number(value).toLocaleString("ru-RU")} ₽`;
  const roleLabel = (role) => (role === "admin" ? "администратор" : "пользователь");
  const canModify = (car) =>
    Boolean(state.me) && (state.me.role === "admin" || car.owner_id === state.me.id);

  // ------------------------------------------------------------ вход и выход

  async function createSession(username, password) {
    const { data } = await api("POST", "/auth/session", { username, password });
    state.me = data.user;
    state.csrf = data.csrf_token;
  }

  async function loadSession() {
    try {
      const { data } = await api("GET", "/auth/session");
      state.me = data.user;
      state.csrf = data.csrf_token;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return; // просто не вошли
      handleError(e);
    }
  }

  async function onLogin(username, password) {
    hideAlert();
    try {
      await createSession(username, password);
      renderAuth();
      route(true);
      showAlert("info", `Вы вошли как ${state.me.username}.`);
    } catch (e) {
      handleError(e);
    }
  }

  async function onRegister(username, password) {
    hideAlert();
    try {
      await api("POST", "/auth/register", { username, password });
      await createSession(username, password);
      renderAuth();
      route(true);
      showAlert("info", `Аккаунт создан, вы вошли как ${state.me.username}.`);
    } catch (e) {
      handleError(e);
    }
  }

  async function onLogout() {
    hideAlert();
    try {
      await api("DELETE", "/auth/session");
    } catch (e) {
      if (!(e instanceof ApiError) || e.status !== 401) {
        handleError(e);
        return;
      }
    }
    resetSession();
    renderAuth();
    route(true);
    showAlert("info", "Вы вышли из системы.");
  }

  function renderAuth() {
    const box = $("auth");
    box.replaceChildren();
    if (state.me) {
      box.append(
        h("span", {}, "Вы вошли как ", h("strong", {}, state.me.username), ` (${roleLabel(state.me.role)})`),
        h("button", { type: "button", class: "secondary", onclick: onLogout }, "Выйти"),
      );
      return;
    }
    const user = h("input", {
      name: "username", placeholder: "Логин", autocomplete: "username", required: true, "aria-label": "Логин",
    });
    const pass = h("input", {
      name: "password", type: "password", placeholder: "Пароль", autocomplete: "current-password",
      required: true, "aria-label": "Пароль",
    });
    box.append(
      h(
        "form",
        { onsubmit: (e) => { e.preventDefault(); onLogin(user.value, pass.value); } },
        user,
        pass,
        h("button", { type: "submit" }, "Войти"),
        h("button", { type: "button", class: "secondary", onclick: () => onRegister(user.value, pass.value) }, "Регистрация"),
      ),
    );
  }

  // ------------------------------------------------------------ список автомобилей

  function searchCard() {
    const input = h("input", { name: "q", placeholder: "Поиск по марке", value: state.q, "aria-label": "Поиск по марке" });
    return h(
      "section",
      { class: "card" },
      h(
        "form",
        {
          class: "row",
          onsubmit: (e) => {
            e.preventDefault();
            state.q = input.value.trim();
            state.offset = 0;
            route(true);
          },
        },
        input,
        h("button", { type: "submit" }, "Найти"),
        h("button", {
          type: "button", class: "secondary",
          onclick: () => { state.q = ""; state.offset = 0; route(true); },
        }, "Сбросить"),
      ),
    );
  }

  function createCard() {
    if (!state.me) {
      return h("section", { class: "card muted" }, "Чтобы добавлять, менять и удалять записи, войдите в систему. Читать список можно без входа.");
    }
    const brand = h("input", { name: "brand", placeholder: "Марка", "aria-label": "Марка" });
    const plate = h("input", { name: "plate", placeholder: "Госномер", "aria-label": "Госномер" });
    const owner = h("input", { name: "owner", placeholder: "Владелец", "aria-label": "Владелец" });
    const year = h("input", { name: "year", type: "number", placeholder: "Год", "aria-label": "Год выпуска" });
    return h(
      "section",
      { class: "card" },
      h("h2", {}, "Новый автомобиль"),
      h(
        "form",
        {
          class: "row",
          onsubmit: async (e) => {
            e.preventDefault();
            hideAlert();
            try {
              await api("POST", "/api/cars", {
                brand: brand.value,
                plate: plate.value,
                owner: owner.value,
                year: year.value === "" ? "" : Number(year.value),
              });
              state.offset = 0;
              route(true);
              showAlert("info", "Автомобиль добавлен.");
            } catch (err) {
              handleError(err);
            }
          },
        },
        brand, plate, owner, year,
        h("button", { type: "submit" }, "Добавить"),
      ),
    );
  }

  async function onDelete(car) {
    if (!window.confirm(`Удалить автомобиль «${car.brand}»? Его ремонты тоже удалятся.`)) return;
    hideAlert();
    try {
      await api("DELETE", `/api/cars/${Number(car.id)}`);
      route(true);
      showAlert("info", "Автомобиль удалён.");
    } catch (e) {
      handleError(e);
    }
  }

  function editRow(car) {
    const brand = h("input", { value: car.brand, "aria-label": "Марка" });
    const plate = h("input", { value: car.plate, "aria-label": "Госномер" });
    const owner = h("input", { value: car.owner, "aria-label": "Владелец" });
    const year = h("input", { type: "number", value: car.year, "aria-label": "Год выпуска" });
    const save = async () => {
      hideAlert();
      try {
        await api("PATCH", `/api/cars/${Number(car.id)}`, {
          brand: brand.value,
          plate: plate.value,
          owner: owner.value,
          year: year.value === "" ? "" : Number(year.value),
        });
        state.editingId = null;
        route(true);
        showAlert("info", "Изменения сохранены.");
      } catch (e) {
        handleError(e);
      }
    };
    return h(
      "tr",
      {},
      h("td", {}, brand),
      h("td", {}, plate),
      h("td", {}, owner),
      h("td", {}, year),
      h("td", { class: "muted" }, car.owner_id == null ? "—" : `#${car.owner_id}`),
      h(
        "td",
        { class: "actions" },
        h("button", { type: "button", onclick: save }, "Сохранить"),
        h("button", { type: "button", class: "secondary", onclick: () => { state.editingId = null; route(true); } }, "Отмена"),
      ),
    );
  }

  function carRow(car) {
    if (state.editingId === car.id) return editRow(car);
    const actions = h("td", { class: "actions" });
    if (canModify(car)) {
      actions.append(
        h("button", { type: "button", class: "secondary", onclick: () => { state.editingId = car.id; route(true); } }, "Изменить"),
        h("button", { type: "button", class: "danger", onclick: () => onDelete(car) }, "Удалить"),
      );
    }
    return h(
      "tr",
      {},
      h("td", {}, h("a", { href: `#/cars/${Number(car.id)}` }, car.brand)),
      h("td", {}, car.plate),
      h("td", {}, car.owner),
      h("td", {}, car.year),
      h("td", { class: "muted" }, car.owner_id == null ? "—" : `#${car.owner_id}`),
      actions,
    );
  }

  function listCard(cars, total) {
    const from = total === 0 ? 0 : state.offset + 1;
    const to = state.offset + cars.length;
    const table = cars.length
      ? h(
          "div",
          { class: "table-wrap" },
          h(
            "table",
            {},
            h("thead", {}, h("tr", {}, ["Марка", "Госномер", "Владелец", "Год", "Автор", ""].map((t) => h("th", {}, t)))),
            h("tbody", {}, cars.map(carRow)),
          ),
        )
      : h("p", { class: "muted" }, state.q ? "По этому запросу ничего не найдено." : "Автомобилей пока нет.");
    return h(
      "section",
      { class: "card" },
      h("h1", {}, "Автомобили"),
      table,
      h(
        "div",
        { class: "pager" },
        h("button", {
          type: "button", class: "secondary", disabled: state.offset === 0,
          onclick: () => { state.offset = Math.max(0, state.offset - PAGE_SIZE); route(true); },
        }, "Назад"),
        h("button", {
          type: "button", class: "secondary", disabled: to >= total,
          onclick: () => { state.offset += PAGE_SIZE; route(true); },
        }, "Вперёд"),
        h("span", { class: "muted" }, `Показано ${from}–${to} из ${total}`),
      ),
    );
  }

  function statsCard(stats) {
    let body;
    if (!stats) {
      body = h("p", { class: "muted" }, "Статистику сейчас получить не удалось.");
    } else if (stats.length === 0) {
      body = h("p", { class: "muted" }, "Пока нет завершённых ремонтов.");
    } else {
      body = h(
        "div",
        { class: "table-wrap" },
        h(
          "table",
          {},
          h("thead", {}, h("tr", {}, ["Месяц", "Ремонтов", "Выручка", "Средний чек"].map((t) => h("th", {}, t)))),
          h(
            "tbody",
            {},
            stats.map((m) =>
              h("tr", {}, h("td", {}, m.month), h("td", {}, m.repairs_count), h("td", {}, fmtMoney(m.revenue)), h("td", {}, fmtMoney(m.avg_cost))),
            ),
          ),
        ),
      );
    }
    return h("section", { class: "card" }, h("h2", {}, "Выручка по месяцам"), body);
  }

  async function renderList(token) {
    const params = new URLSearchParams({ limit: PAGE_SIZE, offset: state.offset });
    if (state.q) params.set("q", state.q);
    let list;
    let stats = null;
    try {
      [list, stats] = await Promise.all([
        api("GET", `/api/cars?${params}`),
        api("GET", "/api/cars/stats").then((r) => r.data).catch(() => null),
      ]);
    } catch (e) {
      if (token === renderToken) handleError(e);
      return;
    }
    if (token !== renderToken) return;
    const cars = list.data;
    const total = Number(list.headers.get("X-Total-Count")) || cars.length;
    if (cars.length === 0 && state.offset > 0) {
      state.offset = Math.max(0, state.offset - PAGE_SIZE);
      route(true);
      return;
    }
    $("view").replaceChildren(searchCard(), createCard(), listCard(cars, total), statsCard(stats));
  }

  // ------------------------------------------------------------ страница автомобиля

  function repairRow(carId, repair) {
    const actions = h("td", { class: "actions" });
    const next = NEXT_STATUS[repair.status];
    if (state.me && next) {
      actions.append(
        h("button", {
          type: "button", class: "secondary",
          onclick: async () => {
            hideAlert();
            try {
              await api("PATCH", `/api/cars/${carId}/repairs/${Number(repair.id)}/status`, { status: next });
              route(true);
              showAlert("info", `Статус изменён: «${STATUS_LABELS[next]}».`);
            } catch (e) {
              handleError(e);
            }
          },
        }, `→ ${STATUS_LABELS[next]}`),
      );
    }
    return h(
      "tr",
      {},
      h("td", {}, repair.description),
      h("td", {}, fmtMoney(repair.cost)),
      h("td", {}, h("span", { class: `badge ${repair.status}` }, STATUS_LABELS[repair.status] || repair.status)),
      h("td", { class: "muted" }, fmtDate(repair.created_at)),
      h("td", { class: "muted" }, fmtDate(repair.completed_at)),
      actions,
    );
  }

  function repairForm(carId) {
    const description = h("input", { name: "description", placeholder: "Описание работ", "aria-label": "Описание работ" });
    const cost = h("input", { name: "cost", type: "number", min: 0, step: "any", placeholder: "Стоимость, ₽", "aria-label": "Стоимость" });
    return h(
      "form",
      {
        class: "row",
        onsubmit: async (e) => {
          e.preventDefault();
          hideAlert();
          try {
            await api("POST", `/api/cars/${carId}/repairs`, {
              description: description.value,
              cost: cost.value === "" ? "" : Number(cost.value),
            });
            route(true);
            showAlert("info", "Ремонт добавлен.");
          } catch (err) {
            handleError(err);
          }
        },
      },
      description, cost,
      h("button", { type: "submit" }, "Добавить ремонт"),
    );
  }

  async function renderCar(id, token) {
    let car;
    let repairs;
    try {
      const [c, r] = await Promise.all([
        api("GET", `/api/cars/${id}`),
        api("GET", `/api/cars/${id}/repairs?limit=100`),
      ]);
      car = c.data;
      repairs = r.data;
    } catch (e) {
      if (token !== renderToken) return;
      handleError(e);
      $("view").replaceChildren(h("section", { class: "card" }, h("a", { href: "#/" }, "← К списку автомобилей")));
      return;
    }
    if (token !== renderToken) return;

    const info = h(
      "section",
      { class: "card" },
      h("a", { href: "#/" }, "← К списку автомобилей"),
      h("h1", {}, `${car.brand} ${car.plate}`),
      h("p", {}, "Владелец: ", h("strong", {}, car.owner), `. Год выпуска: ${car.year}.`),
    );

    const repairsTable = repairs.length
      ? h(
          "div",
          { class: "table-wrap" },
          h(
            "table",
            {},
            h("thead", {}, h("tr", {}, ["Работы", "Стоимость", "Статус", "Принят", "Готов", ""].map((t) => h("th", {}, t)))),
            h("tbody", {}, repairs.map((r) => repairRow(Number(car.id), r))),
          ),
        )
      : h("p", { class: "muted" }, "Ремонтов пока нет.");

    const form = canModify(car)
      ? repairForm(Number(car.id))
      : h("p", { class: "muted" }, state.me ? "Ремонты добавляет владелец записи или администратор." : "Чтобы добавить ремонт, войдите в систему.");

    $("view").replaceChildren(info, h("section", { class: "card" }, h("h2", {}, "Ремонты"), repairsTable, form));
  }

  // ------------------------------------------------------------ маршрутизация

  function route(keepAlert = false) {
    if (!keepAlert) hideAlert();
    const token = ++renderToken;
    const match = location.hash.match(/^#\/cars\/(\d+)$/);
    if (match) renderCar(Number(match[1]), token);
    else renderList(token);
  }

  window.addEventListener("hashchange", () => {
    state.editingId = null;
    route();
  });

  (async () => {
    await loadSession();
    renderAuth();
    route(true);
  })();
})();
