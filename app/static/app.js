"use strict";

/* Интерфейс без сборки и без внешних библиотек.
   Все тексты из данных вставляются через textContent — названия товаров вводит пользователь. */

const state = { from: "", to: "", meta: null, dash: null, sales: [], purchases: [], tab: "sales" };

const SEGMENTS = [
  { key: "cogs", label: "Себестоимость товара", cls: "seg-cogs", metric: "cogs" },
  { key: "commission", label: "Комиссия", cls: "seg-commission", metric: "expenses" },
  { key: "logistics", label: "Логистика", cls: "seg-logistics", metric: "expenses" },
  { key: "advertising", label: "Реклама", cls: "seg-advertising", metric: "expenses" },
  { key: "profit", label: "Прибыль", cls: "seg-profit", metric: "profit" },
];
const EXPENSE_SEGMENTS = SEGMENTS.filter((s) => s.metric === "expenses");

const $ = (id) => document.getElementById(id);

// --- Форматирование ---------------------------------------------------------

const numberFmt = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const pctFmt = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });

function money(value) {
  const v = Number(value) || 0;
  return (v < 0 ? "−" : "") + numberFmt.format(Math.abs(v)) + " ₽";
}
function pct(value) {
  if (value === null || value === undefined) return "—";
  return (value < 0 ? "−" : "") + pctFmt.format(Math.abs(value)) + " %";
}
function pieces(n) {
  return numberFmt.format(n) + " шт.";
}
function dateRu(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.split("-");
  return `${d}.${m}.${y}`;
}
function isoLocal(d) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
function periodText() {
  if (state.from && state.to) return `с ${dateRu(state.from)} по ${dateRu(state.to)}`;
  if (state.from) return `с ${dateRu(state.from)}`;
  if (state.to) return `по ${dateRu(state.to)}`;
  return "за всё время";
}

// --- DOM --------------------------------------------------------------------

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "onclick") node.addEventListener("click", v);
    else if (k === "style") node.style.cssText = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}
function replace(target, ...children) {
  target.replaceChildren(...children.flat().filter(Boolean));
}

// --- API --------------------------------------------------------------------

async function api(path, options) {
  const resp = await fetch(path, options);
  let body = null;
  try { body = await resp.json(); } catch (_) { /* пустой ответ */ }
  if (!resp.ok) {
    let message = "Не удалось выполнить запрос. Проверьте, что сервер запущен.";
    if (body && typeof body.detail === "string") message = body.detail;
    else if (body && Array.isArray(body.detail)) {
      message = "Проверьте поля: " + body.detail.map((d) => d.msg.replace(/^Value error, /, "")).join("; ");
    }
    throw new Error(message);
  }
  return body;
}
function post(path, payload) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
}
function query(extra) {
  const q = new URLSearchParams();
  if (state.from) q.set("date_from", state.from);
  if (state.to) q.set("date_to", state.to);
  for (const [k, v] of Object.entries(extra || {})) if (v !== null && v !== undefined) q.set(k, v);
  const s = q.toString();
  return s ? "?" + s : "";
}

// --- Уведомление и подсказка ------------------------------------------------

let toastTimer = null;
function toast(text, isError) {
  const t = $("toast");
  t.textContent = text;
  t.classList.toggle("is-error", Boolean(isError));
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, isError ? 7000 : 4000);
}

function showTip(target, value, label) {
  const tip = $("tooltip");
  replace(tip, el("strong", null, value), label);
  tip.hidden = false;
  const r = target.getBoundingClientRect();
  const w = tip.offsetWidth;
  const left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
  tip.style.left = left + "px";
  tip.style.top = Math.max(8, r.top - tip.offsetHeight - 8) + "px";
}
function hideTip() { $("tooltip").hidden = true; }

// --- Детализация ------------------------------------------------------------

function drill(text, metric, scope, cls) {
  return el("button", {
    class: "drill" + (cls ? " " + cls : ""),
    type: "button",
    title: "Показать операции",
    onclick: () => openDetails(metric, scope),
  }, text);
}

function cellValue(col, row) {
  const v = row[col.key];
  if (col.type === "money") return money(v);
  if (col.type === "date") return dateRu(v);
  if (col.type === "pct") return pct(v);
  if (col.type === "int") return numberFmt.format(v);
  return v;
}
const isNum = (col) => ["money", "int", "pct"].includes(col.type);

async function openDetails(metric, scope) {
  scope = scope || {};
  let data;
  try {
    data = await api("/api/details" + query({
      metric, product_id: scope.product_id, marketplace_id: scope.marketplace_id,
    }));
  } catch (e) { toast(e.message, true); return; }

  const scopeParts = [scope.product_name, scope.marketplace_name].filter(Boolean);
  const when = metric === "stock"
    ? (state.to ? `на конец ${dateRu(state.to)}` : "на сегодня")
    : periodText();
  $("drawer-title").textContent = data.title;
  $("drawer-scope").textContent = [...scopeParts, when].join(", ");
  $("drawer-formula").textContent = data.formula;

  const totalText = data.total_type === "pct" ? pct(data.total) : money(data.total);
  const body = [];
  if (!data.rows.length) {
    body.push(el("p", { class: "empty" }, "В этом периоде нет операций, из которых складывается показатель."));
  } else {
    const last = data.columns.length - 1;
    body.push(el("table", null,
      el("thead", null, el("tr", null, data.columns.map((c) => el("th", { class: isNum(c) ? "num" : null }, c.label)))),
      el("tbody", null, data.rows.map((r) => el("tr", null, data.columns.map((c) => {
        const negative = c.type === "money" && r[c.key] < 0;
        return el("td", { class: (isNum(c) ? "num" : "") + (negative ? " neg" : "") }, cellValue(c, r));
      })))),
      el("tfoot", null, el("tr", null,
        el("th", { colspan: last }, data.total_note ? `Итого: ${data.total_note}` : "Итого"),
        el("td", { class: "num drawer-total" }, totalText))),
    ));
  }
  replace($("drawer-body"), body);
  if (!$("drawer").open) $("drawer").showModal();
}

function openSale(sale) {
  $("drawer-title").textContent = "Расчёт прибыли по продаже";
  $("drawer-scope").textContent = `${dateRu(sale.date)}, ${sale.marketplace_name}, ${sale.product_name}`;
  $("drawer-formula").textContent = "Выручка − себестоимость списанных партий (FIFO) − расходы площадки";

  const line = (name, calc, amount, cls) => el("tr", { class: cls || null },
    el("td", null, name), el("td", { class: "muted" }, calc),
    el("td", { class: "num" }, money(amount)));   // вычеты — обычным цветом: красный оставлен для убытка
  const rows = [line("Выручка", `${sale.quantity} × ${money(sale.unit_price)}`, sale.revenue)];
  for (const a of sale.allocations) {
    rows.push(line(`Себестоимость, партия от ${dateRu(a.lot_date)}`, `${a.quantity} × ${money(a.unit_cost)}`, -a.amount));
  }
  for (const seg of EXPENSE_SEGMENTS) {
    if (sale[seg.key] > 0) rows.push(line(seg.label, "расход площадки", -sale[seg.key]));
  }
  replace($("drawer-body"), el("table", null,
    el("thead", null, el("tr", null, el("th", null, "Статья"), el("th", null, "Расчёт"), el("th", { class: "num" }, "Сумма"))),
    el("tbody", null, rows),
    el("tfoot", null, el("tr", null,
      el("th", { colspan: 2 }, `Прибыль, маржинальность ${pct(sale.margin_pct)}`),
      el("td", { class: "num drawer-total" + (sale.profit < 0 ? " neg" : "") }, money(sale.profit)))),
  ));
  if (!$("drawer").open) $("drawer").showModal();
}

// --- Главный блок -----------------------------------------------------------

function renderHero() {
  const t = state.dash.totals;
  const title = $("hero-title");
  const sub = $("hero-sub");
  const split = $("hero-split");

  if (!t.revenue) {
    title.textContent = "За этот период продаж нет";
    sub.textContent = "Выберите другой период или добавьте продажу в разделе «Операции».";
    replace(split);
  } else if (t.profit >= 0) {
    title.textContent = `Из ${money(t.revenue)} выручки осталось ${money(t.profit)} прибыли`;
    sub.textContent = `Маржинальность ${pct(t.margin_pct)}. Продано ${pieces(t.units)} ${periodText()}.`;
  } else {
    replace(title, `При выручке ${money(t.revenue)} получился `, el("span", { class: "loss" }, `убыток ${money(Math.abs(t.profit))}`));
    sub.textContent = `Себестоимость и расходы площадок превысили выручку. Продано ${pieces(t.units)} ${periodText()}.`;
  }

  if (t.revenue) {
    const parts = SEGMENTS.map((s) => ({ ...s, value: t[s.key] })).filter((p) => p.value > 0);
    const whole = parts.reduce((sum, p) => sum + p.value, 0);
    const bar = el("div", {
      class: "split-bar", role: "group",
      "aria-label": "Куда ушла выручка: " + parts.map((p) => `${p.label} ${money(p.value)}`).join(", "),
    }, parts.map((p) => {
      const share = pctFmt.format((p.value / t.revenue) * 100) + " % выручки";
      const btn = el("button", {
        type: "button", class: p.cls, style: `flex: ${p.value / whole} 1 0`,
        "aria-label": `${p.label}: ${money(p.value)}, ${share}. Показать операции`,
        onclick: () => openDetails(p.metric),
      }, numberFmt.format(p.value));
      btn.addEventListener("pointerenter", () => showTip(btn, money(p.value), `${p.label}, ${share}`));
      btn.addEventListener("focus", () => showTip(btn, money(p.value), `${p.label}, ${share}`));
      btn.addEventListener("pointerleave", hideTip);
      btn.addEventListener("blur", hideTip);
      return btn;
    }));
    const legend = el("ul", { class: "legend", "aria-hidden": "true" },
      parts.map((p) => el("li", null, el("span", { class: "swatch " + p.cls }), p.label)));
    replace(split, el("div", { class: "split" }, bar, legend));
    fitSplitLabels();
  }

  const stockNote = state.to ? `на конец ${dateRu(state.to)}` : "на сегодня";
  const figure = (label, value, metric, note, negative) => el("button", {
    class: "figure", type: "button", onclick: () => openDetails(metric),
  }, el("span", { class: "figure-label" }, label),
     el("span", { class: "figure-value" + (negative ? " neg" : "") }, value),
     note ? el("span", { class: "figure-note" }, note) : null);
  replace($("figures"),
    figure("Выручка", money(t.revenue), "revenue"),
    figure("Себестоимость по FIFO", money(t.cogs), "cogs"),
    figure("Расходы площадок", money(t.expenses), "expenses"),
    figure("Прибыль", money(t.profit), "profit", null, t.profit < 0),
    figure("Маржинальность", pct(t.margin_pct), "margin", null, t.profit < 0),
    figure("В товарных остатках", money(t.stock_value), "stock", `${pieces(t.stock_units)} ${stockNote}`),
  );
}

/* Подпись в блоке полосы показывается, только если помещается целиком. */
function fitSplitLabels() {
  document.querySelectorAll(".split-bar button").forEach((b) => {
    b.classList.remove("is-clipped");
    b.classList.toggle("is-clipped", b.scrollWidth > b.clientWidth);
  });
}

// --- Таблицы прибыли --------------------------------------------------------

function thinBar(row, maxRevenue, segments) {
  const parts = segments.map((s) => ({ ...s, value: row[s.key] })).filter((p) => p.value > 0);
  const whole = parts.reduce((sum, p) => sum + p.value, 0);
  if (!whole) return null;
  const scale = segments === SEGMENTS ? row.revenue / maxRevenue : whole / maxRevenue;
  return el("div", {
    class: "thin", style: `width: ${Math.max(4, Math.min(1, scale) * 100)}%`,
    title: parts.map((p) => `${p.label}: ${money(p.value)}`).join("\n"),
  }, parts.map((p) => el("span", { class: p.cls, style: `flex: ${p.value / whole} 1 0` })));
}

function pnlTable(rows, firstHeader, scopeOf, withStock) {
  if (!rows.length) return el("p", { class: "empty" }, "За выбранный период продаж нет.");
  const maxRevenue = Math.max(...rows.map((r) => r.revenue), 1);
  const head = [firstHeader, "Состав выручки", "Продано", "Выручка", "Себестоимость", "Расходы", "Прибыль", "Маржа"];
  if (withStock) head.push("Остаток");
  return el("table", null,
    el("thead", null, el("tr", null, head.map((h, i) => el("th", { class: i > 1 ? "num" : null }, h)))),
    el("tbody", null, rows.map((r) => {
      const scope = scopeOf(r);
      return el("tr", null,
        el("th", { scope: "row" }, r.name),
        el("td", { class: "bar-cell" }, thinBar(r, maxRevenue, SEGMENTS) || el("span", { class: "muted" }, "нет продаж")),
        el("td", { class: "num" }, pieces(r.units)),
        el("td", { class: "num" }, drill(money(r.revenue), "revenue", scope)),
        el("td", { class: "num" }, drill(money(r.cogs), "cogs", scope)),
        el("td", { class: "num" }, drill(money(r.expenses), "expenses", scope)),
        el("td", { class: "num" }, drill(money(r.profit), "profit", scope, r.profit < 0 ? "neg" : "")),
        el("td", { class: "num" + (r.profit < 0 ? " neg" : "") }, pct(r.margin_pct)),
        withStock ? el("td", { class: "num" }, drill(`${pieces(r.stock_units)} на ${money(r.stock_value)}`, "stock", scope)) : null,
      );
    })),
  );
}

function renderPnl() {
  replace($("products-table"), pnlTable(
    state.dash.by_product, "Товар", (r) => ({ product_id: r.product_id, product_name: r.name }), true));
  replace($("marketplaces-table"), pnlTable(
    state.dash.by_marketplace, "Площадка", (r) => ({ marketplace_id: r.marketplace_id, marketplace_name: r.name }), false));
}

// --- Расходы ----------------------------------------------------------------

function renderExpenses() {
  const rows = state.dash.by_product_marketplace;
  const t = state.dash.totals;
  const insight = $("expenses-insight");
  if (!rows.length || !t.expenses) {
    insight.textContent = "";
    replace($("expenses-table"), el("p", { class: "empty" }, "За выбранный период расходов площадок нет."));
    return;
  }
  const top = rows[0];
  const byShare = [...rows].filter((r) => r.expense_share_pct !== null).sort((a, b) => b.expense_share_pct - a.expense_share_pct)[0];
  const topCat = [...EXPENSE_SEGMENTS].sort((a, b) => t[b.key] - t[a.key])[0];
  let text = `Больше всего уходит на «${top.product_name}» на ${top.marketplace_name}: ${money(top.expenses)}, ` +
    `это ${pct(top.expense_share_pct)} его выручки. `;
  if (byShare && (byShare.product_id !== top.product_id || byShare.marketplace_id !== top.marketplace_id)) {
    text += `Самая высокая доля расходов в выручке — «${byShare.product_name}» на ${byShare.marketplace_name}: ${pct(byShare.expense_share_pct)}. `;
  }
  text += `Крупнейшая статья — ${topCat.label.toLowerCase()}: ${money(t[topCat.key])}.`;
  insight.textContent = text;

  const maxExpenses = Math.max(...rows.map((r) => r.expenses), 1);
  replace($("expenses-table"), el("table", null,
    el("thead", null, el("tr", null,
      el("th", null, "Товар и площадка"), el("th", null, "Состав расходов"),
      ...EXPENSE_SEGMENTS.map((s) => el("th", { class: "num" }, el("span", { class: "swatch " + s.cls, style: "display:inline-block;margin-right:6px" }), s.label)),
      el("th", { class: "num" }, "Всего"), el("th", { class: "num" }, "Доля от выручки"))),
    el("tbody", null, rows.map((r) => {
      const scope = { product_id: r.product_id, marketplace_id: r.marketplace_id, product_name: r.product_name, marketplace_name: r.marketplace_name };
      return el("tr", null,
        el("th", { scope: "row" }, `${r.product_name}, ${r.marketplace_name}`),
        el("td", { class: "bar-cell" }, thinBar(r, maxExpenses, EXPENSE_SEGMENTS)),
        ...EXPENSE_SEGMENTS.map((s) => el("td", { class: "num" }, money(r[s.key]))),
        el("td", { class: "num" }, drill(money(r.expenses), "expenses", scope)),
        el("td", { class: "num" }, pct(r.expense_share_pct)));
    })),
    el("tfoot", null, el("tr", null,
      el("th", { colspan: 2 }, "Итого"),
      ...EXPENSE_SEGMENTS.map((s) => el("td", { class: "num" }, money(t[s.key]))),
      el("td", { class: "num" }, drill(money(t.expenses), "expenses")),
      el("td", { class: "num" }, pct(t.revenue ? (t.expenses / t.revenue) * 100 : null)))),
  ));
}

// --- Остатки ----------------------------------------------------------------

function renderStock() {
  const stock = state.dash.stock;
  const t = state.dash.totals;
  const when = state.to ? `На конец ${dateRu(state.to)}` : "Сейчас";
  const withStock = stock.products.filter((p) => p.units > 0);
  if (!stock.products.length) {
    $("stock-insight").textContent = "";
    replace($("stock-table"), el("p", { class: "empty" }, "Поступлений ещё не было. Добавьте первое в разделе «Операции»."));
    return;
  }
  $("stock-insight").textContent = withStock.length
    ? `${when} на складе ${pieces(t.stock_units)} на ${money(t.stock_value)} по цене закупки. Остаток оценён по партиям, которые ещё не списаны.`
    : `${when} на складе ничего нет: всё, что поступило, продано.`;

  const body = [];
  for (const p of stock.products) {
    body.push(el("tr", null,
      el("th", { scope: "row" }, p.name), el("td", null), el("td", { class: "num" }), el("td", { class: "num" }),
      el("td", { class: "num" }, pieces(p.units)), el("td", { class: "num" }),
      el("td", { class: "num" }, drill(money(p.value), "stock", { product_id: p.product_id, product_name: p.name }))));
    for (const lot of p.lots) {
      body.push(el("tr", { class: "sub" },
        el("td", null, "Партия"), el("td", null, dateRu(lot.date)),
        el("td", { class: "num" }, numberFmt.format(lot.received)), el("td", { class: "num" }, numberFmt.format(lot.sold)),
        el("td", { class: "num" }, numberFmt.format(lot.remaining)), el("td", { class: "num" }, money(lot.unit_cost)),
        el("td", { class: "num" }, money(lot.value))));
    }
  }
  replace($("stock-table"), el("table", null,
    el("thead", null, el("tr", null,
      el("th", null, "Товар"), el("th", null, "Дата поступления"), el("th", { class: "num" }, "Поступило"),
      el("th", { class: "num" }, "Продано"), el("th", { class: "num" }, "Остаток"),
      el("th", { class: "num" }, "Цена закупки"), el("th", { class: "num" }, "Стоимость остатка"))),
    el("tbody", null, body),
    el("tfoot", null, el("tr", null,
      el("th", { colspan: 4 }, "Итого"), el("td", { class: "num" }, pieces(t.stock_units)), el("td", null),
      el("td", { class: "num" }, drill(money(t.stock_value), "stock")))),
  ));
}

// --- Операции ---------------------------------------------------------------

function renderOps() {
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === state.tab)));
  const target = $("ops-table");
  target.setAttribute("aria-labelledby", "tab-" + state.tab);

  if (state.tab === "sales") {
    if (!state.sales.length) {
      replace(target, el("p", { class: "empty" }, "В выбранном периоде продаж нет. Добавьте продажу или расширьте период."));
      return;
    }
    replace(target, el("table", null,
      el("thead", null, el("tr", null,
        ["Дата", "Площадка", "Товар"].map((h) => el("th", null, h)),
        ["Кол-во", "Цена", "Выручка", "Себестоимость", "Расходы", "Прибыль", "Маржа"].map((h) => el("th", { class: "num" }, h)),
        el("th", null))),
      el("tbody", null, state.sales.map((s) => el("tr", null,
        el("td", null, dateRu(s.date)), el("td", null, s.marketplace_name), el("td", null, s.product_name),
        el("td", { class: "num" }, numberFmt.format(s.quantity)), el("td", { class: "num" }, money(s.unit_price)),
        el("td", { class: "num" }, money(s.revenue)), el("td", { class: "num" }, money(s.cogs)),
        el("td", { class: "num" }, money(s.expenses)),
        el("td", { class: "num" + (s.profit < 0 ? " neg" : "") }, money(s.profit)),
        el("td", { class: "num" + (s.profit < 0 ? " neg" : "") }, pct(s.margin_pct)),
        el("td", { class: "actions" },
          el("button", { class: "link-btn", type: "button", onclick: () => openSale(s) }, "Расчёт"),
          el("button", { class: "link-btn danger", type: "button", onclick: () => removeOp("sales", s.id, `продажу от ${dateRu(s.date)}`) }, "Удалить"))))),
    ));
    return;
  }

  if (!state.purchases.length) {
    replace(target, el("p", { class: "empty" }, "В выбранном периоде поступлений нет. Добавьте поступление или расширьте период."));
    return;
  }
  replace(target, el("table", null,
    el("thead", null, el("tr", null,
      ["Дата", "Товар"].map((h) => el("th", null, h)),
      ["Кол-во", "Цена закупки", "Сумма", "Продано", "Осталось"].map((h) => el("th", { class: "num" }, h)),
      el("th", null))),
    el("tbody", null, state.purchases.map((p) => el("tr", null,
      el("td", null, dateRu(p.date)), el("td", null, p.product_name),
      el("td", { class: "num" }, numberFmt.format(p.quantity)), el("td", { class: "num" }, money(p.unit_cost)),
      el("td", { class: "num" }, money(p.amount)), el("td", { class: "num" }, numberFmt.format(p.sold)),
      el("td", { class: "num" }, numberFmt.format(p.remaining)),
      el("td", { class: "actions" },
        el("button", { class: "link-btn danger", type: "button", onclick: () => removeOp("purchases", p.id, `поступление от ${dateRu(p.date)}`) }, "Удалить"))))),
  ));
}

async function removeOp(kind, id, what) {
  if (!window.confirm(`Удалить ${what}? Показатели пересчитаются.`)) return;
  try {
    await api(`/api/${kind}/${id}`, { method: "DELETE" });
    await load();
    toast("Удалено, показатели пересчитаны.");
  } catch (e) { toast(e.message, true); }
}

// --- Загрузка ---------------------------------------------------------------

async function load() {
  const main = $("main");
  main.classList.add("loading");
  try {
    const [meta, dash, sales, purchases] = await Promise.all([
      api("/api/meta"), api("/api/dashboard" + query()), api("/api/sales" + query()), api("/api/purchases" + query()),
    ]);
    Object.assign(state, { meta, dash, sales, purchases });
    renderHero();
    renderPnl();
    renderExpenses();
    renderStock();
    renderOps();
  } catch (e) {
    toast(e.message, true);
  } finally {
    main.classList.remove("loading");
  }
}

// --- Период -----------------------------------------------------------------

function syncPeriodControls() {
  $("date-from").value = state.from;
  $("date-to").value = state.to;
  const today = new Date();
  const presets = {
    all: ["", ""],
    month: [isoLocal(new Date(today.getFullYear(), today.getMonth(), 1)), isoLocal(today)],
    week: [isoLocal(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 6)), isoLocal(today)],
  };
  document.querySelectorAll(".presets button").forEach((b) => {
    const [f, t] = presets[b.dataset.preset];
    b.setAttribute("aria-pressed", String(f === state.from && t === state.to));
    b.onclick = () => { state.from = f; state.to = t; syncPeriodControls(); load(); };
  });
}
function onDateChange() {
  let from = $("date-from").value;
  let to = $("date-to").value;
  if (from && to && from > to) [from, to] = [to, from];
  state.from = from;
  state.to = to;
  syncPeriodControls();
  load();
}

// --- Формы ------------------------------------------------------------------

function fillSelect(select, items, extra) {
  replace(select, items.map((i) => el("option", { value: i.id }, i.name)), extra || null);
}
function outsidePeriod(iso) {
  return (state.from && iso < state.from) || (state.to && iso > state.to);
}
function showFormError(form, message) {
  const box = form.querySelector(".form-error");
  box.textContent = message || "";
  box.hidden = !message;
}

function openPurchaseDialog() {
  const form = $("purchase-form");
  form.reset();
  showFormError(form, "");
  fillSelect(form.product, state.meta.products, el("option", { value: "new" }, "Новый товар…"));
  form.purchase_date.value = isoLocal(new Date());
  form.querySelector(".new-product").hidden = form.product.value !== "new";
  $("purchase-dialog").showModal();
}

function openSaleDialog() {
  const form = $("sale-form");
  form.reset();
  showFormError(form, "");
  fillSelect(form.marketplace_id, state.meta.marketplaces);
  fillSelect(form.product_id, state.meta.products);
  form.sale_date.value = isoLocal(new Date());
  $("sale-dialog").showModal();
}

async function submitForm(event, path, buildPayload, doneText) {
  event.preventDefault();
  const form = event.target;
  if (!form.reportValidity()) return;
  const button = form.querySelector('button[type="submit"]');
  const { payload, opDate } = buildPayload(form);
  button.disabled = true;
  try {
    await post(path, payload);
    form.closest("dialog").close();
    await load();
    toast(doneText + (outsidePeriod(opDate) ? " Дата операции вне выбранного периода, поэтому в цифрах на экране её нет." : " Показатели пересчитаны."));
  } catch (e) {
    showFormError(form, e.message);
  } finally {
    button.disabled = false;
  }
}

// --- Запуск -----------------------------------------------------------------

function init() {
  $("date-from").addEventListener("change", onDateChange);
  $("date-to").addEventListener("change", onDateChange);
  $("period").addEventListener("submit", (e) => e.preventDefault());

  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
    state.tab = b.dataset.tab;
    renderOps();
  }));

  $("add-purchase").addEventListener("click", openPurchaseDialog);
  $("add-sale").addEventListener("click", openSaleDialog);
  $("drawer-close").addEventListener("click", () => $("drawer").close());
  document.querySelectorAll("dialog").forEach((d) => {
    d.addEventListener("click", (e) => { if (e.target === d) d.close(); });   // клик по затемнению
    d.querySelectorAll("[data-cancel]").forEach((b) => b.addEventListener("click", () => d.close()));
  });

  const purchaseForm = $("purchase-form");
  purchaseForm.product.addEventListener("change", () => {
    const isNew = purchaseForm.product.value === "new";
    purchaseForm.querySelector(".new-product").hidden = !isNew;
    purchaseForm.product_name.required = isNew;
    if (isNew) purchaseForm.product_name.focus();
  });
  purchaseForm.addEventListener("submit", (e) => submitForm(e, "/api/purchases", (f) => ({
    opDate: f.purchase_date.value,
    payload: {
      product_id: f.product.value === "new" ? null : Number(f.product.value),
      product_name: f.product.value === "new" ? f.product_name.value : null,
      purchase_date: f.purchase_date.value,
      quantity: Number(f.quantity.value),
      unit_cost: f.unit_cost.value,
    },
  }), "Поступление добавлено."));

  $("sale-form").addEventListener("submit", (e) => submitForm(e, "/api/sales", (f) => ({
    opDate: f.sale_date.value,
    payload: {
      product_id: Number(f.product_id.value),
      marketplace_id: Number(f.marketplace_id.value),
      sale_date: f.sale_date.value,
      quantity: Number(f.quantity.value),
      unit_price: f.unit_price.value,
      commission: f.commission.value || "0",
      logistics: f.logistics.value || "0",
      advertising: f.advertising.value || "0",
    },
  }), "Продажа добавлена."));

  $("reimport").addEventListener("click", async () => {
    try {
      const r = await post("/api/import/mock");
      await load();
      toast(`Импорт с площадок: новых ${r.created}, обновлено ${r.updated}, без изменений ${r.unchanged}. Дублей нет.`);
    } catch (e) { toast(e.message, true); }
  });
  $("reset").addEventListener("click", async () => {
    if (!window.confirm("Вернуть тестовые данные? Все добавленные операции будут удалены.")) return;
    try {
      await post("/api/reset");
      await load();
      toast("Тестовые данные восстановлены.");
    } catch (e) { toast(e.message, true); }
  });

  window.addEventListener("resize", fitSplitLabels);
  window.addEventListener("scroll", hideTip, { passive: true });

  syncPeriodControls();
  load();
}

init();
