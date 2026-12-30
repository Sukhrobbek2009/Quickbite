"use strict";
/* The mini app. The server owns the cart, prices and orders; this file shows them.
   Every answer from the server is the complete state `S`, and draw() paints it. */

const tg = window.Telegram?.WebApp;
const $ = (id) => document.getElementById(id);
const STEPS = ["new", "accepted", "cooking", "on_the_way", "delivered"];
const STATUS = {
  new: ["Order placed", "Waiting for the kitchen to accept it."],
  accepted: ["Accepted", "The kitchen will start cooking soon."],
  cooking: ["Cooking", "Your food is on the stove."],
  on_the_way: ["On the way", "The courier is driving to you."],
  delivered: ["Delivered", "Enjoy your meal!"],
  cancelled: ["Cancelled", "This order was cancelled."],
};
const PAY = { cash: ["Cash", "Pay the courier"], card: ["Card", "Courier's terminal"] };
const ICON = {
  menu: '<path d="M4 11a8 6 0 0 1 16 0zM3 14.5h18M5 18h14a1 1 0 0 1-1 2H6a1 1 0 0 1-1-2z"/>',
  orders: '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2zM9.5 8h5M9.5 12h5"/>',
  profile: '<circle cx="12" cy="8" r="4"/><path d="M4.5 20.5a7.5 7.5 0 0 1 15 0"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
};

let S = null;                       // the newest state from the server
let page = { name: "menu" };        // what is on the screen
let history = [];
let wanted = {};                    // quantities the user tapped that are not saved yet
let saving = false, busy = false, toastTimer;
const form = { step: 0, address: null, phone: null, payment: null, error: "" };

// --- Small helpers ---

const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const money = (n) => `${String(n).replace(/\B(?=(\d{3})+$)/g, "\u00a0")}\u00a0so'm`;
const img = (name) => `/static/img/${encodeURIComponent(name)}.png`;
const icon = (name) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[name]}</svg>`;
const label = (name) => name.replace(/^\P{L}+/u, "");   // "🍔 Burgers" becomes "Burgers"
const dishes = () => S.menu.flatMap((c) => c.dishes);
const quantity = (id) => wanted[id] ?? S.cart[id] ?? 0;
const active = () => S.orders.filter((o) => !["delivered", "cancelled"].includes(o.status));
const buzz = (kind) => { if (tg?.isVersionAtLeast?.("6.1")) kind === "tap" ? tg.HapticFeedback.impactOccurred("light") : tg.HapticFeedback.notificationOccurred(kind); };

function toast(text) {
  $("toast").textContent = text;
  $("toast").classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("on"), 2800);
}

async function api(path, body) {
  let response, answer;
  try {
    response = await fetch(`/api/${path}`, {
      method: body ? "POST" : "GET",
      headers: { "X-Telegram-Init-Data": tg?.initData ?? "", "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
    });
    answer = await response.json();
  } catch {
    throw new Error("No connection. Please try again.");
  }
  if (!response.ok) throw Object.assign(new Error(answer.error), { status: response.status });
  return (S = answer);
}

/* Run one action at a time, so a double tap sends one request. */
async function act(action) {
  if (busy) return;
  busy = true;
  try { await action(); } catch (error) {
    buzz("error"); toast(error.message);
    if (error.status === 409) await api("state").catch(() => {});
  } finally { busy = false; draw(); }
}

// --- Cart: the number changes at once, then the newest number is saved ---

function setQuantity(id, value) {
  if (value > S.limits.dish) return toast(`You can order at most ${S.limits.dish} of one dish.`);
  wanted[id] = Math.max(0, value);
  buzz("tap"); draw(); save();
}

async function save() {
  if (saving) return;
  saving = true;
  try {
    for (let id; (id = Object.keys(wanted)[0]); ) {
      const value = wanted[id];
      await api("cart", { dish: id, quantity: value });
      if (wanted[id] === value) delete wanted[id];
    }
  } catch (error) { wanted = {}; toast(error.message); }
  saving = false;
  draw();
}

// --- Moving between pages ---

function go(name, data = {}) {
  history.push(page);
  page = { name, ...data };
  open();
}
function back() {
  if ($("sheet").classList.contains("open")) return closeSheet();
  if (page.name === "checkout" && form.step > 0) { form.step--; form.error = ""; return open(); }
  page = history.pop() ?? { name: "menu" };
  open();
}
function tab(name) { history = []; page = { name }; open(); }
function open() {
  draw();
  $("toast").classList.remove("on");
  $("view").classList.remove("enter"); void $("view").offsetWidth; $("view").classList.add("enter");
  window.scrollTo(0, 0);
}

// --- Pieces ---

const plate = (dish, size = "") => `<span class="plate ${size}"><img src="${img(dish?.image ?? "bags")}" alt="">${dish?.accent ? `<img class="accent" src="${img(dish.accent)}" alt="">` : ""}</span>`;
const title = (text) => `<header class="head"><button class="round" data-do="back" aria-label="Back">${icon("back")}</button><h2>${text}</h2></header>`;
const stepper = (id, wide = "") => `<span class="step ${wide}"><button data-do="less" data-id="${esc(id)}" aria-label="One less">−</button><b>${quantity(id)}</b><button data-do="more" data-id="${esc(id)}" aria-label="One more">+</button></span>`;
const avatar = (size) => S.user.photo ? `<img class="avatar" style="width:${size}px;height:${size}px" src="${esc(S.user.photo)}" alt="">` : `<span class="avatar" style="width:${size}px;height:${size}px">${esc([...S.user.name][0] ?? "?")}</span>`;
const pill = (o) => `<span class="pill ${o.status === "delivered" ? "done" : o.status === "cancelled" ? "" : "live"}">${STATUS[o.status][0]}</span>`;
const stars = (n) => `<span class="stars tiny" role="img" aria-label="${n} stars">${`<img src="${img("star")}" alt="">`.repeat(n)}</span>`;
const when = (o) => new Date(o.created_at.replace(" ", "T") + "Z").toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const empty = (picture, head, text, button, action) => `<div class="empty"><img src="${img(picture)}" alt=""><h2>${head}</h2><p class="soft">${text}</p><button class="btn" data-do="${action}">${button}</button></div>`;

function sums(s) {
  return `<div class="sum"><span class="soft">Food</span><span class="num">${money(s.food)}</span></div>
    ${s.discount ? `<div class="sum good"><span>Discount</span><span class="num">−${money(s.discount)}</span></div>` : ""}
    <div class="sum"><span class="soft">Delivery</span><span class="num ${s.delivery ? "" : "good"}">${s.delivery ? money(s.delivery) : "Free"}</span></div>
    <div class="sum total"><span>Total</span><span class="num">${money(s.total)}</span></div>`;
}

// --- Pages ---

const pages = {
  menu() {
    const offer = S.offer, live = active()[0];
    const canUse = !offer.used && !S.promo;
    return `<header class="head"><span class="brand grow">Quick<b>Bite</b></span><button data-do="tab" data-id="profile" aria-label="Profile">${avatar(44)}</button></header>
      ${live ? `<button class="card row item" style="margin-bottom:16px" data-do="track" data-id="${live.id}"><img src="${img("scooter")}" alt="" style="width:52px"><span class="grow"><h3>${STATUS[live.status][0]}</h3><span class="soft small">Order #${live.id}, tap to follow it</span></span>${pill(live)}</button>` : ""}
      <div class="space"><section class="hero tilt" data-tilt>
        <div>${canUse
          ? `<h1>${offer.percent}% off your food</h1><p>Once, up to ${money(offer.max_discount)}.</p><button class="btn" data-do="offer">Use ${esc(offer.code)}</button>`
          : `<h1>${S.promo ? "Your discount is on" : "Free delivery"}</h1><p>${S.promo ? `${esc(S.promo)} is in your cart.` : `For orders from ${money(S.limits.free_from)}.`}</p><button class="btn" data-do="jump" data-id="${esc(S.menu[0].id)}">See the menu</button>`}</div>
        <img class="big" src="${img("hamburger")}" alt=""><img class="bit b1" src="${img("tomato")}" alt=""><img class="bit b2" src="${img("cheese")}" alt="">
      </section></div>
      <div class="cats">${S.menu.map((c) => `<button class="cat" data-do="jump" data-id="${esc(c.id)}"><img src="${img(c.image ?? "bags")}" alt="">${esc(label(c.name))}</button>`).join("")}</div>
      ${S.menu.map((c) => `<section class="section" id="c-${esc(c.id)}"><h2>${esc(label(c.name))}</h2><div class="grid">${c.dishes.map((d) => `
        <article class="dish"><button class="open" data-do="dish" data-id="${esc(d.id)}">${plate(d)}<h3>${esc(d.name)}</h3><p class="soft small">${esc(d.description)}</p></button>
          <div class="foot"><span class="price num">${money(d.price)}</span>${quantity(d.id) ? stepper(d.id) : `<button class="add" data-do="more" data-id="${esc(d.id)}" aria-label="Add ${esc(d.name)}">+</button>`}</div></article>`).join("")}</div></section>`).join("")}`;
  },

  cart() {
    const lines = dishes().filter((d) => quantity(d.id)), s = S.summary, limit = S.limits;
    if (!lines.length) return title("Cart") + empty("bags", "Your cart is empty", "Add something tasty and it will wait for you here.", "See the menu", "home");
    const goal = s.missing ? limit.min_order : limit.free_from, done = s.food >= limit.free_from;
    const hint = s.missing ? `Add ${money(s.missing)} to reach the minimum order` : done ? "You have free delivery" : `Add ${money(limit.free_from - s.food)} for free delivery`;
    return `${title("Cart")}<div class="stack">
      <section class="card"><h3>${hint}</h3><div class="meter ${done ? "done" : ""}"><i style="width:${Math.min(100, (s.food / goal) * 100)}%"></i></div></section>
      <section class="card">${lines.map((d) => `<div class="line row">${plate(d, "mini")}<div class="grow"><h3>${esc(d.name)}</h3><span class="soft small num">${money(d.price * quantity(d.id))}</span></div>${stepper(d.id)}</div>`).join("")}</section>
      <section class="card">${S.promo
        ? `<div class="row"><img src="${img("gift")}" alt="" width="40"><div class="grow"><h3>${esc(S.promo)}</h3><span class="good small">Discount applied</span></div><button class="link" data-do="unpromo">Remove</button></div>`
        : `<form class="row" data-form="promo"><label class="field grow"><input name="code" placeholder="Promo code" aria-label="Promo code" autocomplete="off" autocapitalize="characters" maxlength="30"></label><button class="btn plain low" style="width:auto;min-height:52px">Apply</button></form>`}</section>
      <section class="card">${sums(s)}</section></div>`;
  },

  checkout() {
    const names = ["Address", "Phone", "Payment", "Review"], s = S.summary, i = form.step;
    const steps = `<ol class="steps">${names.map((n, k) => `<li class="${k < i ? "ok" : k === i ? "on" : ""}" ${k === i ? 'aria-current="step"' : ""}><i>${k < i ? "✓" : k + 1}</i>${n}</li>`).join("")}</ol>`;
    const body = [
      () => `<img class="art" src="${img("pin")}" alt=""><form id="step" class="card stack" data-form="address"><label class="field"><span>Where should we deliver?</span><textarea name="address" rows="2" maxlength="200" placeholder="Amir Temur street 12, apt 5" autocomplete="street-address">${esc(form.address)}</textarea></label><p class="soft small">Street and house number. Add the entrance, floor and apartment if you have them.</p><p class="error" role="alert">${esc(form.error)}</p></form>`,
      () => `<img class="art" src="${img("phone")}" alt=""><form id="step" class="card stack" data-form="phone"><label class="field"><span>Your phone number</span><input name="phone" type="tel" inputmode="tel" maxlength="24" placeholder="+998 90 123 45 67" autocomplete="tel" value="${esc(form.phone)}"></label><p class="soft small">The courier calls only if they cannot find you.</p><p class="error" role="alert">${esc(form.error)}</p>${tg?.isVersionAtLeast?.("6.9") ? '<button type="button" class="btn plain low" data-do="contact">Share from Telegram</button>' : ""}</form>`,
      () => `<h2 style="text-align:center;margin-bottom:16px">How will you pay the courier?</h2><div class="pick">${Object.entries(PAY).map(([key, [name, text]]) => `<button data-do="pay" data-id="${key}" aria-pressed="${form.payment === key}"><img src="${img(key)}" alt="">${name}<small>${text}</small></button>`).join("")}</div>`,
      () => `<div class="stack"><section class="card">${s.lines.map((l) => `<div class="sum"><span>${l.quantity} × ${esc(l.name)}</span><span class="num">${money(l.cost)}</span></div>`).join("")}<div style="height:10px"></div>${sums(s)}</section>
        <section class="card">${[["pin", "Deliver to", form.address, 0], ["phone", "Phone", form.phone, 1], [form.payment, "Pay the courier", PAY[form.payment][0], 2]].map(([p, head, text, k]) => `<div class="line row"><img src="${img(p)}" alt="" width="38"><div class="grow"><span class="soft small">${head}</span><h3>${esc(text)}</h3></div><button class="link" data-do="step" data-id="${k}" aria-label="Edit ${head}">Edit</button></div>`).join("")}</section></div>`,
    ][i]();
    return title("Checkout") + steps + body;
  },

  track() {
    const o = S.orders.find((x) => x.id === page.id);
    if (!o) return title("Order") + empty("receipt", "This order is not in your last 5", "Older orders are not shown here.", "My orders", "orders");
    const at = STEPS.indexOf(o.status), place = o.status === "delivered" ? 27 : o.status === "on_the_way" ? 50 : 73;
    return `${title(`Order #${o.id}`)}<div class="${o.status} ${o.status === "on_the_way" ? "moving" : ""}">
      <div class="scene" role="img" aria-label="${STATUS[o.status][0]}"><div class="ground"><div class="road"></div></div><img class="t1" src="${img("tree")}" alt=""><img class="t2" src="${img("tree")}" alt=""><img class="home" src="${img("house")}" alt=""><img class="shop" src="${img("store")}" alt="">
        ${o.status === "cooking" ? `<img class="pan" src="${img("cooking")}" alt="">` : ""}${o.status === "delivered" ? `<img class="yay" src="${img("party")}" alt="">` : ""}<img class="rider" id="rider" style="--at:${place}%" src="${img("scooter")}" alt=""></div>
      <h1>${STATUS[o.status][0]}</h1><p class="soft" style="margin:6px 0 18px">${STATUS[o.status][1]}</p><div class="stack">
      ${o.status === "delivered" ? rating(o) : ""}
      ${at >= 0 && o.status !== "delivered" ? `<section class="card"><ol class="timeline">${STEPS.map((x, k) => `<li class="${k < at ? "ok" : k === at ? "on" : ""}">${STATUS[x][0]}</li>`).join("")}</ol></section>` : ""}
      <section class="card">${o.summary.lines.map((l) => `<div class="sum"><span>${l.quantity} × ${esc(l.name)}</span><span class="num">${money(l.cost)}</span></div>`).join("")}<div style="height:10px"></div>${sums(o.summary)}</section>
      <section class="card"><div class="line row"><img src="${img("pin")}" alt="" width="38"><div class="grow"><span class="soft small">Deliver to</span><h3>${esc(o.address)}</h3></div></div><div class="line row"><img src="${img(o.payment)}" alt="" width="38"><div class="grow"><span class="soft small">Pay the courier</span><h3>${PAY[o.payment][0]}</h3></div></div></section>
      ${o.can_cancel ? `<button class="btn plain" data-do="cancel" data-id="${o.id}">Cancel order</button>` : ""}
      ${at === 4 || at < 0 ? `<button class="btn" data-do="again" data-id="${o.id}">Same again</button>` : ""}</div></div>`;
  },

  orders() {
    if (!S.orders.length) return `<header class="head"><h1>Orders</h1></header>` + empty("receipt", "No orders yet", "Your last 5 orders will be here.", "See the menu", "home");
    return `<header class="head"><h1>Orders</h1></header><div class="stack">${S.orders.map((o) => `<article class="card"><button class="item" data-do="track" data-id="${o.id}">
      <span class="row"><span class="grow"><h3>Order #${o.id}</h3><span class="soft small">${when(o)}</span></span>${pill(o)}</span>
      <span class="row" style="margin:12px 0"><span class="row" style="gap:2px">${o.summary.lines.slice(0, 3).map((l) => plate(dishes().find((d) => d.id === l.id || d.name === l.name), "mini")).join("")}</span><span class="grow soft small cut">${o.summary.lines.map((l) => `${l.quantity} × ${esc(l.name)}`).join(", ")}</span></span></button>
      <div class="row"><span class="grow"><b class="num">${money(o.summary.total)}</b>${o.rating ? stars(o.rating) : ""}</span>
      ${o.status === "delivered" && !o.rating ? `<button class="btn plain low" style="width:auto" data-do="track" data-id="${o.id}">Rate</button>` : ""}<button class="btn low" style="width:auto" data-do="again" data-id="${o.id}">Same again</button></div></article>`).join("")}</div>`;
  },

  profile() {
    const u = S.user, offer = S.offer;
    return `<header class="head"><h1>Profile</h1></header><section class="card me">${avatar(92)}<h2>${esc(u.full_name)}</h2>${u.username ? `<p class="soft">@${esc(u.username)}</p>` : ""}</section>
      <div class="facts"><section class="card"><img src="${img("bags")}" alt=""><b class="num">${S.order_count}</b><span class="soft small">${S.order_count === 1 ? "order" : "orders"}</span></section>
        <section class="card"><img src="${img("gift")}" alt=""><b>${esc(offer.code)}</b><span class="soft small">${offer.used ? "already used" : `${offer.percent}% off, not used yet`}</span></section></div>
      <div class="stack"><section class="card"><button class="line row item" data-do="editphone"><img src="${img("phone")}" alt=""><span class="grow"><span class="soft small">Phone</span><h3>${esc(S.phone ?? "Not added yet")}</h3></span><span class="link">${S.phone ? "Edit" : "Add"}</span></button>
        <div class="line row"><img src="${img("pin")}" alt="" width="38"><span class="grow"><span class="soft small">Last delivery address</span><h3>${esc(S.address ?? "None yet")}</h3></span></div></section>
      <section class="card"><h3 style="margin-bottom:8px">Good to know</h3><div class="sum"><span class="soft">Minimum order</span><span class="num">${money(S.limits.min_order)}</span></div><div class="sum"><span class="soft">Delivery</span><span class="num">${money(S.limits.delivery)}</span></div><div class="sum"><span class="soft">Free delivery from</span><span class="num">${money(S.limits.free_from)}</span></div><div class="sum"><span class="soft">Payment</span><span>To the courier</span></div></section></div>`;
  },
};

function rating(o) {
  if (!o.rating) return `<section class="card" style="text-align:center"><h2>How was it?</h2><div class="stars" style="margin-top:10px">${[1, 2, 3, 4, 5].map((n) => `<button data-do="rate" data-id="${n}" aria-label="${n} of 5 stars"><img src="${img("star")}" alt=""></button>`).join("")}</div></section>`;
  const row = `<div class="stars">${[1, 2, 3, 4, 5].map((n) => `<span class="${n > o.rating ? "off" : ""}"><img src="${img("star")}" alt="" style="width:36px"></span>`).join("")}</div>`;
  if (!o.needs_comment) return `<section class="card" style="text-align:center">${row}<h3 style="margin-top:10px">Thank you for your rating</h3></section>`;
  return `<section class="card">${row}<form class="stack" style="margin-top:14px" data-form="comment"><label class="field"><span>What went wrong?</span><textarea name="comment" rows="3" maxlength="${S.limits.comment}" placeholder="Cold food, a missing dish, a late courier"></textarea></label><button class="btn">Send to the owner</button></form></section>`;
}

/* The big button above the tabs. */
function bar() {
  const food = dishes().reduce((sum, d) => sum + d.price * quantity(d.id), 0), pending = saving || busy || Object.keys(wanted).length;
  const count = dishes().reduce((sum, d) => sum + quantity(d.id), 0);
  if (page.name === "menu" && count) return `<button class="btn split" data-do="cart"><span class="count">${count}</span><span>Open cart</span><span class="num">${money(food)}</span></button>`;
  if (page.name === "cart" && count) return `<button class="btn split" data-do="checkout" ${pending || S.summary.missing ? "disabled" : ""}><span>Checkout</span><span class="num">${money(S.summary.total)}</span></button>`;
  if (page.name !== "checkout") return "";
  if (form.step === 3) return `<button class="btn split" data-do="place" ${pending ? "disabled" : ""}><span>Place order</span><span class="num">${money(S.summary.total)}</span></button>`;
  if (form.step === 2) return `<button class="btn" data-do="step" data-id="3" ${form.payment ? "" : "disabled"}>Continue</button>`;
  return `<button class="btn" type="submit" form="step" ${busy ? "disabled" : ""}>Continue</button>`;
}

let painted = "";
function draw() {
  if (!S) return;
  if (page.name === "checkout" && !S.summary.lines.length) page = { name: "cart" };
  const html = pages[page.name]();
  if (html !== painted) {
    // The same page again: move the courier smoothly instead of jumping.
    const rider = $("rider")?.style.getPropertyValue("--at");
    $("view").innerHTML = painted = html;
    if (rider && $("rider")) {
      const target = $("rider").style.getPropertyValue("--at");
      $("rider").style.setProperty("--at", rider); void $("rider").offsetWidth; $("rider").style.setProperty("--at", target);
    }
  }
  $("bar").innerHTML = bar();
  const main = ["menu", "orders", "profile"];
  document.body.classList.toggle("no-tabs", !main.includes(page.name));
  $("tabs").innerHTML = main.map((n) => `<button data-do="tab" data-id="${n}" ${page.name === n ? 'aria-current="page"' : ""}>${icon(n)}${n[0].toUpperCase() + n.slice(1)}</button>`).join("");
  if (page.sheet) $("sheet").firstElementChild.innerHTML = dishSheet(page.sheet);
  if (tg?.isVersionAtLeast?.("6.1")) main.includes(page.name) && !$("sheet").classList.contains("open") ? tg.BackButton.hide() : tg.BackButton.show();
}

// --- Sheets that slide up ---

function sheet(html) { $("sheet").innerHTML = `<div class="panel" role="dialog" aria-modal="true">${html}</div>`; $("sheet").classList.add("open"); document.body.style.overflow = "hidden"; $("sheet").querySelector("button, input")?.focus({ preventScroll: true }); }
function closeSheet() { delete page.sheet; $("sheet").classList.remove("open"); document.body.style.overflow = ""; draw(); }
const dishSheet = (id) => {
  const d = dishes().find((x) => x.id === id), n = quantity(id);
  return `<button class="round shut" data-do="close" aria-label="Close">${icon("close")}</button><div class="space"><div class="tilt" data-tilt>${plate(d, "large")}</div></div><div class="row" style="align-items:flex-start"><h1 class="grow">${esc(d.name)}</h1><b class="num" style="font-size:18px;padding-top:5px">${money(d.price)}</b></div><p class="soft" style="margin:8px 0 20px">${esc(d.description)}</p>${n ? `${stepper(id, "wide")}<div style="height:12px"></div><button class="btn" data-do="close">Done</button>` : `<button class="btn" data-do="more" data-id="${esc(id)}">Add to cart</button>`}`;
};
function ask(head, text, yes, action, id) {
  sheet(`<h2>${head}</h2><p class="soft" style="margin:8px 0 20px">${text}</p><div class="stack"><button class="btn plain" data-do="close">No, go back</button><button class="btn" data-do="${action}" data-id="${id}">${yes}</button></div>`);
}

// --- What the buttons do ---

const actions = {
  back, close: closeSheet, tab, home: () => tab("menu"), orders: () => tab("orders"), cart: () => go("cart"),
  jump: (id) => document.getElementById(`c-${id}`)?.scrollIntoView({ behavior: "smooth" }),
  dish: (id) => { page.sheet = id; sheet(dishSheet(id)); draw(); },
  more: (id) => setQuantity(id, quantity(id) + 1), less: (id) => setQuantity(id, quantity(id) - 1),
  offer: () => act(async () => { await api("promo", { code: S.offer.code }); buzz("success"); toast(`${S.promo} is on. Add your food.`); }),
  unpromo: () => act(() => api("promo", { code: "" })),
  checkout: () => { Object.assign(form, { step: 0, error: "", address: form.address ?? S.address, phone: form.phone ?? S.phone }); go("checkout"); },
  step: (n) => { form.step = Number(n); form.error = ""; open(); },
  pay: (kind) => { form.payment = kind; buzz("tap"); draw(); },
  contact: () => tg.requestContact((shared, answer) => {
    const phone = answer?.responseUnsafe?.contact?.phone_number;
    if (shared && phone) { form.phone = `+${phone.replace(/^\+/, "")}`; draw(); }
  }),
  place: () => act(async () => {
    await api("order", { address: form.address, payment: form.payment, total: S.summary.total });
    buzz("success"); history = [{ name: "menu" }]; page = { name: "track", id: S.placed }; form.step = 0; open();
  }),
  track: (id) => go("track", { id: Number(id) }),
  cancel: (id) => ask(`Cancel order #${id}?`, "You can cancel only until the kitchen starts cooking.", "Yes, cancel it", "cancelyes", id),
  cancelyes: (id) => { closeSheet(); act(() => api(`orders/${id}/cancel`, {})); },
  again: (id) => Object.keys(S.cart).length ? ask("Replace your cart?", "Your cart already has dishes. This order will replace them.", "Yes, replace it", "againyes", id) : actions.againyes(id),
  againyes: (id) => { closeSheet(); act(async () => {
    await api(`orders/${id}/again`, {});
    go("cart");
    if (S.missing_dishes.length) toast(`No longer on the menu: ${S.missing_dishes.join(", ")}`);
  }); },
  rate: (n) => act(async () => { await api(`orders/${page.id}/rate`, { stars: Number(n) }); buzz("success"); }),
  editphone: () => sheet(`<h2 style="margin-bottom:14px">Your phone number</h2><form class="stack" data-form="myphone"><label class="field"><input name="phone" type="tel" inputmode="tel" maxlength="24" aria-label="Phone number" placeholder="+998 90 123 45 67" value="${esc(S.phone)}"></label><p class="error" role="alert"></p><button class="btn">Save</button><button type="button" class="btn plain" data-do="close">Cancel</button></form>`),
};

/* Checkout forms: check on the server, then move on, or show the problem under the field. */
async function next(request, fill) {
  if (busy) return;
  busy = true; form.error = "";
  try { await request(); fill(); form.step++; } catch (error) { form.error = error.message; buzz("error"); }
  busy = false;
  form.error ? draw() : open();
}
const forms = {
  promo: (f) => act(async () => { await api("promo", { code: f.code.value.trim() || "-" }); buzz("success"); }),
  address: (f) => { form.address = f.address.value; next(() => api("address", { address: form.address }), () => { form.address = S.clean_address; }); },
  phone: (f) => { form.phone = f.phone.value; next(() => api("phone", { phone: form.phone }), () => { form.phone = S.phone; }); },
  comment: (f) => { const text = f.comment.value.trim(); text ? act(async () => { await api(`orders/${page.id}/comment`, { comment: text }); toast("Sent. Thank you for telling us."); }) : toast("Please write what went wrong."); },
  myphone: async (f) => {
    try { await api("phone", { phone: f.phone.value }); form.phone = S.phone; closeSheet(); toast("Phone saved."); }
    catch (error) { f.querySelector(".error").textContent = error.message; }
  },
};

document.addEventListener("click", (event) => {
  if (event.target === $("sheet")) return closeSheet();
  const button = event.target.closest("[data-do]");
  if (button && S) actions[button.dataset.do](button.dataset.id);
});
document.addEventListener("submit", (event) => { event.preventDefault(); forms[event.target.dataset.form]?.(event.target); });
document.addEventListener("input", (event) => { if (page.name === "checkout" && event.target.name in form) form[event.target.name] = event.target.value; });
document.addEventListener("keydown", (event) => { if (event.key === "Escape" && $("sheet").classList.contains("open")) closeSheet(); });

/* 3D: cards with data-tilt lean towards the finger or the mouse. */
document.addEventListener("pointermove", (event) => {
  const card = event.target.closest?.("[data-tilt]");
  if (!card) return;
  const box = card.getBoundingClientRect();
  card.style.setProperty("--ry", `${((event.clientX - box.left) / box.width - 0.5) * 16}deg`);
  card.style.setProperty("--rx", `${(0.5 - (event.clientY - box.top) / box.height) * 12}deg`);
});
for (const name of ["pointerout", "pointerup", "pointercancel"]) document.addEventListener(name, (event) => {
  const card = event.target.closest?.("[data-tilt]");
  if (card && !card.contains(event.relatedTarget)) { card.style.removeProperty("--rx"); card.style.removeProperty("--ry"); }
});

/* Follow active orders. Do not redraw while the user is typing or tapping. */
setInterval(async () => {
  if (!S || document.hidden || busy || saving || Object.keys(wanted).length || !active().length) return;
  if (["cart", "checkout"].includes(page.name) || $("sheet").classList.contains("open")) return;
  const before = S;
  try { await api("state"); } catch { return; }
  if (busy || saving || Object.keys(wanted).length) { S = before; return; }
  draw();
}, 4000);

function theme() {
  document.documentElement.classList.toggle("dark", tg?.initData ? tg.colorScheme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
  if (tg?.isVersionAtLeast?.("6.9")) { const color = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim(); tg.setHeaderColor(color); tg.setBackgroundColor(color); }
}

async function start() {
  tg?.ready(); tg?.expand(); theme();
  tg?.onEvent?.("themeChanged", theme);
  if (tg?.isVersionAtLeast?.("6.1")) tg.BackButton.onClick(back);
  if (tg?.isVersionAtLeast?.("7.7")) tg.disableVerticalSwipes();
  try { await api("state"); draw(); } catch (error) {
    $("view").innerHTML = `<div class="empty"><img src="${img("scooter")}" alt=""><h2>We could not open the app</h2><p class="soft">${esc(error.message)}</p><button class="btn" id="retry">Try again</button></div>`;
    $("retry").onclick = start;
  }
}
start();
