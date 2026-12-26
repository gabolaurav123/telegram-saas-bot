"use strict";

const strings = {
  loading: ["Abriendo tu club…", "Opening your club…", "Abrindo seu clube…"],
  errorTitle: [
    "No pudimos abrir tu cuenta",
    "We couldn't open your account",
    "Não foi possível abrir sua conta",
  ],
  openBot: ["Abrir el bot", "Open bot", "Abrir o bot"],
  retry: ["Reintentar", "Try again", "Tentar novamente"],
  session: [
    "Abre la Mini App desde el menú del bot en Telegram.",
    "Open the Mini App from the bot menu in Telegram.",
    "Abra o Mini App pelo menu do bot no Telegram.",
  ],
  home: ["Mi club", "My club", "Meu clube"],
  plans: ["Planes", "Plans", "Planos"],
  payments: ["Pagos", "Payments", "Pagamentos"],
  help: ["Ayuda", "Help", "Ajuda"],
  plansTitle: ["Planes del club", "Club plans", "Planos do clube"],
  plansIntro: [
    "Elige un plan y continúa el pago en el chat del bot.",
    "Choose a plan and continue payment in the bot chat.",
    "Escolha um plano e continue o pagamento na conversa com o bot.",
  ],
  paymentsTitle: ["Mis pagos", "My payments", "Meus pagamentos"],
  paymentsIntro: [
    "Revisa tus diez solicitudes más recientes.",
    "See your ten most recent payment requests.",
    "Consulte suas dez solicitações de pagamento mais recentes.",
  ],
  helpTitle: ["Ayuda del club", "Club help", "Ajuda do clube"],
  helpIntro: [
    "Escríbenos por aquí. Recibirás la respuesta en el chat del bot.",
    "Write to us here. You'll receive the reply in the bot chat.",
    "Escreva por aqui. Você receberá a resposta na conversa com o bot.",
  ],
  message: ["Tu mensaje", "Your message", "Sua mensagem"],
  send: ["Enviar mensaje", "Send message", "Enviar mensagem"],
  refresh: ["Actualizar", "Refresh", "Atualizar"],
  updated: [
    "Tus pagos están actualizados.",
    "Your payments are up to date.",
    "Seus pagamentos estão atualizados.",
  ],
  working: ["Un momento…", "One moment…", "Um momento…"],
  language: ["Idioma", "Language", "Idioma"],
  newLanguage: ["Idioma actualizado.", "Language updated.", "Idioma atualizado."],
  sections: ["Secciones del club", "Club sections", "Seções do clube"],
  hello: ["Hola, {name}", "Hello, {name}", "Olá, {name}"],
  clubPass: ["Tu pase al club", "Your club pass", "Seu passe para o clube"],
  helloFallback: ["Mi cuenta", "My account", "Minha conta"],
  joinInfo: [
    "Elige tu membresía para entrar al canal privado en Telegram.",
    "Choose your membership to join the private Telegram channel.",
    "Escolha sua assinatura para entrar no canal privado no Telegram.",
  ],
  viewPlans: ["Explorar planes", "Explore plans", "Explorar planos"],
  allPlans: ["Ver todos", "View all", "Ver todos"],
  noPlans: [
    "Todavía no hay planes disponibles.",
    "There are no plans available yet.",
    "Ainda não há planos disponíveis.",
  ],
  noPlansHelp: [
    "Puedes escribir al equipo para consultar las próximas aperturas.",
    "Ask the team about upcoming openings.",
    "Fale com a equipe sobre as próximas aberturas.",
  ],
  askTeam: ["Contactar al equipo", "Contact the team", "Falar com a equipe"],
  planSpot: ["Plan disponible", "Available plan", "Plano disponível"],
  clubActive: ["Tu membresía", "Your membership", "Sua assinatura"],
  nextExpiry: [
    "Tu acceso vence el {date}.",
    "Your access expires on {date}.",
    "Seu acesso termina em {date}.",
  ],
  multiExpiry: [
    "Tienes {n} membresías activas.",
    "You have {n} active memberships.",
    "Você tem {n} assinaturas ativas.",
  ],
  viewAccess: ["Ver mi acceso", "View my access", "Ver meu acesso"],
  accesses: ["Mis accesos", "My access", "Meus acessos"],
  latest: ["Último pago", "Latest payment", "Último pagamento"],
  viewPayments: ["Ver mis pagos", "View my payments", "Ver meus pagamentos"],
  active: ["Activa", "Active", "Ativa"],
  expiresSoon: ["Vence pronto", "Expires soon", "Vence em breve"],
  renew: ["Renovar en Telegram", "Renew in Telegram", "Renovar no Telegram"],
  oneTime: [
    "Black Friday fue una oferta de una sola vez.",
    "Black Friday was a one-time offer.",
    "A Black Friday foi uma oferta única.",
  ],
  continueWith: ["Continúa con {plan}", "Continue with {plan}", "Continue com {plan}"],
  accessHelp: ["Ayuda con mi acceso", "Get help with access", "Ajuda com meu acesso"],
  enter: ["Entrar a {title}", "Enter {title}", "Entrar em {title}"],
  enterDefault: ["Abrir invitación", "Open invitation", "Abrir convite"],
  inviteExpiry: [
    "Invitación válida hasta {date}.",
    "Invitation valid until {date}.",
    "Convite válido até {date}.",
  ],
  accessDraft: [
    "Necesito ayuda con el acceso de mi membresía «{plan}». ",
    "I need help accessing my “{plan}” membership. ",
    "Preciso de ajuda com o acesso à minha assinatura “{plan}”. ",
  ],
  durationOne: ["1 día", "1 day", "1 dia"],
  durationMany: ["{n} días", "{n} days", "{n} dias"],
  destOne: ["1 canal o grupo", "1 channel or group", "1 canal ou grupo"],
  destMany: ["{n} canales o grupos", "{n} channels or groups", "{n} canais ou grupos"],
  buy: ["Elegir en Telegram", "Choose in Telegram", "Escolher no Telegram"],
  noMethods: [
    "Pago temporalmente no disponible",
    "Payment temporarily unavailable",
    "Pagamento temporariamente indisponível",
  ],
  toChat: ["Ir al chat del bot", "Go to bot chat", "Ir para o chat do bot"],
  buySent: [
    "Tus opciones de pago están en el chat del bot.",
    "Your payment options are in the bot chat.",
    "Suas opções de pagamento estão na conversa com o bot.",
  ],
  renewSent: [
    "Las opciones de renovación están en el chat del bot.",
    "Your renewal options are in the bot chat.",
    "As opções de renovação estão na conversa com o bot.",
  ],
  noPayments: [
    "Aún no tienes pagos registrados.",
    "You have no recorded payments yet.",
    "Você ainda não tem pagamentos registrados.",
  ],
  paymentDraft: [
    "Tengo una consulta sobre la solicitud #{id} del plan «{plan}». ",
    "I have a question about request #{id} for “{plan}”. ",
    "Tenho uma dúvida sobre a solicitação #{id} do plano “{plan}”. ",
  ],
  paymentHelp: ["Consultar este pago", "Ask about this payment", "Perguntar sobre este pagamento"],
  payRef: ["Solicitud #{id}", "Request #{id}", "Solicitação #{id}"],
  rejection: ["Motivo: {reason}", "Reason: {reason}", "Motivo: {reason}"],
  AWAITING_PROOF: ["Falta comprobante", "Receipt needed", "Falta comprovante"],
  INVOICE_CREATED: ["Factura emitida", "Invoice issued", "Fatura emitida"],
  PENDING: ["En revisión", "Under review", "Em análise"],
  SUSPECT: ["En revisión", "Under review", "Em análise"],
  APPROVED: ["Aprobado", "Approved", "Aprovado"],
  REJECTED: ["Rechazado", "Declined", "Recusado"],
  REFUNDED: ["Reembolsado", "Refunded", "Reembolsado"],
  CANCELLED: ["Cancelado", "Cancelled", "Cancelado"],
  BANNED: ["Bloqueado", "Blocked", "Bloqueado"],
  otherStatus: ["Registrado", "Recorded", "Registrado"],
  awaitingHint: [
    "Completa el envío del comprobante en el chat donde empezaste la compra.",
    "Finish sending the receipt in the bot chat where you started the purchase.",
    "Envie o comprovante na conversa em que você iniciou a compra.",
  ],
  invoiceHint: [
    "Abre la factura en el chat para completar el pago.",
    "Open the invoice in the chat to complete your payment.",
    "Abra a fatura na conversa para concluir o pagamento.",
  ],
  pendingHint: [
    "El equipo revisará la solicitud. Recibirás la resolución en Telegram.",
    "The team will review your request. You'll receive the result in Telegram.",
    "A equipe analisará a solicitação. Você receberá a resposta no Telegram.",
  ],
  approvedHint: [
    "Consulta el mensaje de confirmación en Telegram para ver los detalles de la entrega.",
    "See the confirmation message in Telegram for delivery details.",
    "Consulte a mensagem de confirmação no Telegram para ver os detalhes da entrega.",
  ],
  reviewTitle: ["Tu pago está en revisión", "Your payment is under review", "Seu pagamento está em análise"],
  unfinished: ["Tu pago está pendiente", "Your payment is pending", "Seu pagamento está pendente"],
  seeRequest: ["Ver mi solicitud", "View my request", "Ver minha solicitação"],
  minLength: [
    "Escribe al menos dos caracteres.",
    "Enter at least two characters.",
    "Escreva pelo menos dois caracteres.",
  ],
  received: [
    "Mensaje recibido en soporte. La respuesta llegará por Telegram.",
    "Support received your message. The reply will arrive in Telegram.",
    "O suporte recebeu sua mensagem. A resposta chegará pelo Telegram.",
  ],
  faq: ["Preguntas frecuentes", "Frequently asked questions", "Perguntas frequentes"],
  supportContact: ["Contacto de soporte", "Support contact", "Contato do suporte"],
  admin: ["Panel de administración", "Admin panel", "Painel administrativo"],
  fail: [
    "No se pudo completar la acción. Vuelve a intentarlo.",
    "Unable to complete the action. Please try again.",
    "Não foi possível concluir a ação. Tente novamente.",
  ],
};
const state = {
  data: null,
  tab: "home",
  language: "es",
  readyActions: new Set(),
  pendingActions: new Set(),
  generation: 0,
};
const bridge = window.ClubApp;
const tg = window.Telegram?.WebApp;
const byId = (id) => document.getElementById(id);
const languageNames = { es: "Español", en: "English", pt: "Português" };
const locales = { es: "es-MX", en: "en-US", pt: "pt-BR" };
let toastTimer;
let refreshedAt = 0;

function tr(key, values = {}) {
  const index = { es: 0, en: 1, pt: 2 }[state.language] ?? 0;
  const template = strings[key]?.[index] ?? strings[key]?.[0] ?? "";
  return template.replace(/\{(\w+)\}/g, (_, name) => String(values[name] ?? ""));
}
function element(tag, className, content) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (content !== undefined) item.textContent = content;
  return item;
}
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg"),
    use = document.createElementNS(ns, "use");
  svg.setAttribute("class", "club-icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}
function action(label, handler, className = "club-button") {
  const node = element("button", className, label);
  node.type = "button";
  node.addEventListener("click", handler);
  return node;
}
function heading(label, control) {
  const header = element("div", "club-heading");
  header.append(element("h2", "", label));
  if (control) header.append(control);
  return header;
}
function empty(title, copy, control) {
  const box = element("div", "club-empty");
  box.append(element("strong", "", title));
  if (copy) box.append(element("p", "", copy));
  if (control) box.append(control);
  return box;
}
function toast(message) {
  const node = byId("toast");
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.hidden = true;
  }, 5000);
}
function formatDate(value, withTime = false) {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat(locales[state.language] || locales.es, {
    dateStyle: "medium",
    ...(withTime ? { timeStyle: "short" } : {}),
  }).format(date);
}
function money(value, currency) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return [value, currency].filter(Boolean).join(" ");
  return (
    new Intl.NumberFormat(locales[state.language] || locales.es, { maximumFractionDigits: 2 }).format(
      amount,
    ) +
    " " +
    currency
  );
}
function externalUrl(value, telegramOnly = false) {
  try {
    const url = new URL(value);
    if (url.protocol !== "https:" || url.username || url.password) return null;
    if (telegramOnly && !["t.me", "telegram.me"].includes(url.hostname)) return null;
    return url.href;
  } catch {
    return null;
  }
}
function link(label, href, className = "club-text") {
  const a = element("a", className, label);
  a.href = href;
  return a;
}
function telegramLink(label, url, className = "club-text", chat = false) {
  const a = link(label, url, className);
  a.addEventListener("click", (event) => {
    if (!tg?.initData || typeof tg.openTelegramLink !== "function" || !url.startsWith("https://t.me/"))
      return;
    try {
      tg.openTelegramLink(url);
      event.preventDefault();
      if (chat && typeof tg.close === "function") tg.close();
    } catch {
      /* The ordinary link remains available on older Telegram clients. */
    }
  });
  return a;
}
function chatLink(label, className = "club-text") {
  const username = String(state.data?.botUsername || "").replace(/^@/, "");
  const url = /^[A-Za-z0-9_]+$/.test(username) ? "https://t.me/" + username : "/open-bot";
  return telegramLink(label, url, className, true);
}
function translateLayout() {
  document.documentElement.lang = state.language;
  document.querySelectorAll("[data-i18n]").forEach((node) => {
    node.textContent = tr(node.dataset.i18n);
  });
  byId("language-select").setAttribute("aria-label", tr("language"));
  byId("club-nav").setAttribute("aria-label", tr("sections"));
  const options = (state.data?.languages || []).map((item) => {
    const option = element("option", "", languageNames[item.code] || item.label);
    option.value = item.code;
    option.selected = item.code === state.data.user.language;
    return option;
  });
  byId("language-select").replaceChildren(...options);
  byId("language-control").hidden = options.length < 2;
}
function switchTab(name, focus = true) {
  if (!["home", "plans", "payments", "support"].includes(name)) return;
  state.tab = name;
  for (const button of byId("club-nav").querySelectorAll("[data-tab]")) {
    const selected = button.dataset.tab === name;
    if (selected) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
    byId("tab-" + button.dataset.tab).hidden = !selected;
  }
  bridge.back(name === "home" ? null : () => switchTab("home"));
  if (focus) {
    byId(name + "-title").focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
}
function scrollToAccess() {
  byId("access-heading")?.focus({ preventScroll: true });
  byId("access-heading")?.scrollIntoView({ block: "center" });
}
function helpDraft(message) {
  switchTab("support", false);
  const textarea = byId("support-message");
  if (!textarea.value.trim()) {
    textarea.value = message;
    textarea.dispatchEvent(new Event("input"));
  }
  textarea.focus();
}
function eligibleMethods(plan) {
  return (plan.methods || []).filter((method) => method.active && method.enabledForPlan !== false);
}
function canBuy(plan) {
  return plan.canBuy ?? (plan.active !== false && eligibleMethods(plan).length > 0);
}
function renderHandoff(holder, key, path, isRenew) {
  holder.dataset.handoff = key;
  if (state.readyActions.has(key)) {
    holder.append(
      element("p", "club-meta", tr(isRenew ? "renewSent" : "buySent")),
      chatLink(tr("toChat"), "club-button"),
    );
    return;
  }
  const btn = action(
    tr(isRenew ? "renew" : "buy"),
    async () => {
      if (state.pendingActions.has(key)) return;
      state.pendingActions.add(key);
      btn.disabled = true;
      btn.textContent = tr("working");
      try {
        await bridge.request(path, { method: "POST" });
        state.readyActions.add(key);
        toast(tr(isRenew ? "renewSent" : "buySent"));
        renderAll();
        const currentButton = byId("tab-" + state.tab)?.querySelector('[data-handoff="' + key + '"] a');
        currentButton?.focus({ preventScroll: true });
      } catch (error) {
        toast(error.message || tr("fail"));
      } finally {
        state.pendingActions.delete(key);
        if (btn.isConnected) {
          btn.disabled = false;
          btn.textContent = tr(isRenew ? "renew" : "buy");
        }
      }
    },
    isRenew ? "club-button club-outline" : "club-button",
  );
  btn.disabled = state.pendingActions.has(key);
  holder.append(btn);
}
function planCard(plan, small = false) {
  const card = element("article", "club-card");
  const header = element("div", "club-plan-head");
  header.append(
    element(small ? "h3" : "h2", "", plan.name),
    element("span", "club-price", money(plan.price, plan.currency)),
  );
  card.append(header);
  const facts = [tr(plan.durationDays === 1 ? "durationOne" : "durationMany", { n: plan.durationDays })];
  if (plan.accessCount > 0)
    facts.push(tr(plan.accessCount === 1 ? "destOne" : "destMany", { n: plan.accessCount }));
  card.append(element("p", "club-meta", facts.join(" · ")));
  if (plan.description) card.append(element("p", "club-desc", plan.description));
  const methods = eligibleMethods(plan);
  if (methods.length) {
    const list = element("div", "club-tags");
    methods.forEach((method) => {
      const label =
        method.provider === "TELEGRAM_STARS" && plan.stars ? money(plan.stars.amount, "Stars") : method.name;
      list.append(element("span", "club-tag", label));
    });
    card.append(list);
  }
  if (canBuy(plan)) {
    const holder = element("div", "club-plan-action");
    renderHandoff(holder, "p" + plan.id, "/api/client/plans/" + plan.id + "/buy", false);
    card.append(holder);
  } else {
    card.append(element("p", "club-state-tag", tr("noMethods")));
  }
  return card;
}
function membershipCard(member) {
  const card = element("article", "club-card");
  const head = element("div", "club-plan-head");
  head.append(
    element("h3", "", member.plan),
    element(
      "span",
      member.daysLeft <= 3 ? "club-state-tag attention" : "club-state-tag good",
      tr(member.daysLeft <= 3 ? "expiresSoon" : "active"),
    ),
  );
  card.append(
    head,
    element(
      "p",
      "club-desc",
      tr("nextExpiry", { date: formatDate(member.expiresAt, true) || member.expiresLabel }),
    ),
  );
  const links = (member.links || []).filter(
    (item) => externalUrl(item.url, true) && (!item.expiresAt || Date.parse(item.expiresAt) > Date.now()),
  );
  if (links.length) {
    const group = element("div", "club-invites");
    links.forEach((item) => {
      const a = telegramLink(
        item.title ? tr("enter", { title: item.title }) : tr("enterDefault"),
        externalUrl(item.url, true),
        "club-text club-invite",
      );
      a.prepend(icon("link"));
      group.append(a);
      if (item.expiresAt)
        group.append(
          element("span", "club-meta", tr("inviteExpiry", { date: formatDate(item.expiresAt, true) })),
        );
    });
    card.append(group);
  }
  if (member.oneTime) {
    card.append(element("p", "club-meta", tr("oneTime")));
    const next = member.renewalPlan;
    if (member.canRenew && next) {
      const duration = tr(next.durationDays === 1 ? "durationOne" : "durationMany", { n: next.durationDays });
      card.append(element("p", "club-meta", [
        tr("continueWith", { plan: next.name }), money(next.price, next.currency), duration,
      ].join(" · ")));
    }
  }
  const actions = element("div", "club-member-actions");
  if (member.canRenew !== false) {
    const holder = element("div", "");
    renderHandoff(holder, "m" + member.id, "/api/client/memberships/" + member.id + "/renew", true);
    actions.append(holder);
  }
  actions.append(
    action(tr("accessHelp"), () => helpDraft(tr("accessDraft", { plan: member.plan })), "club-text"),
  );
  card.append(actions);
  return card;
}
function paymentCard(payment) {
  const item = element("details", "club-card club-payment"),
    summary = element("summary");
  const title = element("span", "club-pay-summary");
  const arrow = element("span", "club-chevron");
  arrow.setAttribute("aria-hidden", "true");
  title.append(arrow, element("span", "club-payment-name", payment.plan));
  const status = String(payment.status || "").toUpperCase();
  const tone =
    status === "APPROVED"
      ? "good"
      : ["PENDING", "AWAITING_PROOF", "INVOICE_CREATED", "SUSPECT"].includes(status)
        ? "attention"
        : "closed";
  summary.append(
    title,
    element("span", "club-state-tag " + tone, tr(strings[status] ? status : "otherStatus")),
    element(
      "span",
      "club-pay-meta",
      [money(payment.amount, payment.currency), formatDate(payment.submittedAt) || payment.submittedLabel]
        .filter(Boolean)
        .join(" · "),
    ),
  );
  const details = element("div", "club-pay-details");
  details.append(
    element("p", "club-meta", [tr("payRef", { id: payment.id }), payment.method].filter(Boolean).join(" · ")),
  );
  if (status === "REJECTED" && payment.rejectionReason)
    details.append(element("p", "", tr("rejection", { reason: payment.rejectionReason })));
  const tips = {
    AWAITING_PROOF: "awaitingHint",
    INVOICE_CREATED: "invoiceHint",
    PENDING: "pendingHint",
    SUSPECT: "pendingHint",
    APPROVED: "approvedHint",
  };
  if (tips[status]) details.append(element("p", "", tr(tips[status])));
  if (["AWAITING_PROOF", "INVOICE_CREATED", "APPROVED"].includes(status))
    details.append(chatLink(tr("toChat"), "club-text club-status-action"));
  details.append(
    action(
      tr("paymentHelp"),
      () => helpDraft(tr("paymentDraft", { id: payment.id, plan: payment.plan })),
      "club-text club-status-action",
    ),
  );
  item.append(summary, details);
  return item;
}
function renderHome(data) {
  const members = data.memberships || [],
    plans = data.plans || [],
    payments = data.payments || [];
  const payable = plans.some(canBuy),
    pending = payments.find((item) =>
      ["AWAITING_PROOF", "PENDING", "SUSPECT", "INVOICE_CREATED"].includes(item.status),
    );
  const first = String(data.user.name || "")
    .trim()
    .replace(/^@/, "")
    .split(/\s+/)[0];
  byId("hero-eyebrow").textContent = first ? tr("hello", { name: first }) : tr("helloFallback");
  const member = members[0];
  let title, sub, cta, perform;
  if (member) {
    title = member.plan;
    sub =
      members.length === 1
        ? tr("nextExpiry", { date: formatDate(member.expiresAt) || member.expiresLabel })
        : tr("multiExpiry", { n: members.length });
    cta = tr("viewAccess");
    perform = scrollToAccess;
  } else if (pending) {
    const review = ["PENDING", "SUSPECT"].includes(pending.status);
    title = tr(review ? "reviewTitle" : "unfinished");
    sub = pending.plan + " · " + money(pending.amount, pending.currency);
    cta = tr("seeRequest");
    perform = () => {
      switchTab("payments");
      const row = byId("payments-list").querySelector('[data-payment="' + pending.id + '"]');
      if (row) {
        row.open = true;
        row.querySelector("summary")?.focus();
      }
    };
  } else {
    title = tr("clubPass");
    sub = tr(payable ? "joinInfo" : "noPlans");
    cta = tr(payable ? "viewPlans" : "askTeam");
    perform = () => switchTab(payable ? "plans" : "support");
  }
  byId("home-title").textContent = title;
  byId("hero-sub").textContent = sub;
  const primary = action(cta, perform);
  primary.append(icon("next"));
  byId("hero-actions").replaceChildren(primary);
  const area = byId("home-content");
  area.replaceChildren();
  if (members.length) {
    const h = heading(tr("accesses"));
    h.firstElementChild.id = "access-heading";
    h.firstElementChild.tabIndex = -1;
    const list = element("div", "club-list");
    list.append(...members.map(membershipCard));
    area.append(h, list);
  }
  if (payments.length) {
    const latest = paymentCard(payments[0]);
    area.append(
      heading(
        tr("latest"),
        action(tr("viewPayments"), () => switchTab("payments"), "club-text"),
      ),
      latest,
    );
  }
  if (!members.length && !pending && plans.length) {
    const featured = plans.find(canBuy) || plans[0];
    area.append(
      heading(
        tr("planSpot"),
        plans.length > 1 ? action(tr("allPlans"), () => switchTab("plans"), "club-text") : null,
      ),
      planCard(featured, true),
    );
  }
}
function renderHelp(data) {
  const links = byId("help-links");
  links.replaceChildren();
  for (const [label, href] of [
    ["faq", data.faqUrl],
    ["supportContact", data.supportUrl],
  ]) {
    const url = externalUrl(href);
    if (!url) continue;
    const a = link(tr(label), url);
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    links.append(a);
  }
  if (data.adminAvailable) links.append(link(tr("admin"), "/admin" + window.location.hash));
}
function renderAll() {
  const data = state.data;
  if (!data) return;
  const displayBrand = bridge.brand(data.brand);
  byId("brand-name").textContent = displayBrand;
  document.title = displayBrand + " · " + tr("home");
  translateLayout();
  renderHome(data);
  const plans = data.plans || [],
    payments = data.payments || [];
  byId("plans-list").replaceChildren(
    ...(plans.length
      ? plans.map((plan) => planCard(plan))
      : [
          empty(
            tr("noPlans"),
            tr("noPlansHelp"),
            action(tr("askTeam"), () => switchTab("support"), "club-text"),
          ),
        ]),
  );
  byId("payments-list").replaceChildren(
    ...(payments.length
      ? payments.map((payment) => {
          const row = paymentCard(payment);
          row.dataset.payment = String(payment.id);
          return row;
        })
      : [
          empty(
            tr("noPayments"),
            "",
            action(tr("viewPlans"), () => switchTab("plans"), "club-text"),
          ),
        ]),
  );
  renderHelp(data);
}
async function loadDashboard(announce = false) {
  const initial = !state.data,
    generation = ++state.generation;
  if (initial) {
    byId("error-view").hidden = true;
    byId("loading-view").hidden = false;
  }
  try {
    const data = await bridge.request("/api/client/dashboard");
    if (generation !== state.generation) return;
    state.data = data;
    refreshedAt = Date.now();
    state.language = Object.hasOwn(languageNames, data.user.language) ? data.user.language : "es";
    renderAll();
    byId("loading-view").hidden = true;
    byId("app-view").hidden = false;
    byId("club-nav").hidden = false;
    if (announce) toast(tr("updated"));
  } catch (error) {
    if (generation !== state.generation) return;
    if (!initial && error.status !== 401 && error.status !== 403) {
      toast(error.message || tr("fail"));
      return;
    }
    state.data = null;
    byId("app-view").hidden = true;
    byId("club-nav").hidden = true;
    byId("language-control").hidden = true;
    byId("loading-view").hidden = true;
    byId("error-view").hidden = false;
    byId("error-message").textContent = error.message || tr("session");
    bridge.back(null);
  }
}
function bindControls() {
  byId("club-nav").addEventListener("click", (event) => {
    const b = event.target.closest("[data-tab]");
    if (b) switchTab(b.dataset.tab);
  });
  byId("retry-load").addEventListener("click", () => loadDashboard());
  byId("refresh-payments").addEventListener("click", async (event) => {
    const b = event.currentTarget;
    b.disabled = true;
    try {
      await loadDashboard(true);
    } finally {
      b.disabled = false;
    }
  });
  byId("language-select").addEventListener("change", async (event) => {
    const select = event.currentTarget,
      next = select.value;
    select.disabled = true;
    state.generation++;
    try {
      const result = await bridge.request("/api/client/language", {
        method: "POST",
        body: JSON.stringify({ language: next }),
      });
      state.data.user.language = result.language;
      state.language = Object.hasOwn(languageNames, result.language) ? result.language : "es";
      renderAll();
      toast(tr("newLanguage"));
    } catch (error) {
      select.value = state.data?.user.language || state.language;
      toast(error.message || tr("fail"));
    } finally {
      select.disabled = false;
    }
  });
  const message = byId("support-message"),
    feedback = byId("support-feedback");
  message.addEventListener("input", () => {
    byId("support-count").textContent = message.value.length + " / 3000";
    message.setCustomValidity("");
    feedback.hidden = true;
  });
  byId("support-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = message.value.trim(),
      button = byId("send-support");
    if (button.disabled) return;
    if (body.length < 2) {
      message.setCustomValidity(tr("minLength"));
      message.reportValidity();
      return;
    }
    button.disabled = true;
    message.readOnly = true;
    button.textContent = tr("working");
    try {
      await bridge.request("/api/client/support", {
        method: "POST",
        body: JSON.stringify({ message: body }),
      });
      message.value = "";
      message.dispatchEvent(new Event("input"));
      feedback.textContent = tr("received");
      feedback.hidden = false;
    } catch (error) {
      feedback.textContent = error.message || tr("fail");
      feedback.hidden = false;
    } finally {
      button.disabled = false;
      message.readOnly = false;
      button.textContent = tr("send");
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (
      document.visibilityState === "visible" &&
      state.data &&
      !byId("language-select").disabled &&
      Date.now() - refreshedAt > 30000
    )
      loadDashboard();
  });
}
bridge.ready();
bindControls();
loadDashboard();
