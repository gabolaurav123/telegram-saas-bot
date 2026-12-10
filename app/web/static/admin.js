"use strict";
(() => {
  const club = window.ClubApp;
  const $ = (id) => document.getElementById(id);
  const state = {
    data: null,
    view: "overview",
    requestId: 0,
    listId: 0,
    search: "",
    offset: 0,
    modalId: 0,
    proofUrl: "",
    busy: false
  };
  const sections = {
    overview: ["Inicio", "Panel de administración", "home"],
    pending: ["Pagos", "Pagos por revisar", "wallet", "review_payments"],
    inbox: ["Soporte", "Bandeja de soporte", "chat", "support"],
    plans: ["Planes", "Planes del club", "layers", "manage_catalog"],
    system: ["Ajustes", "Ajustes del bot", "sliders", "manage_settings"]
  };
  const roles = {
    OWNER: "Propietario",
    SUPERVISOR: "Supervisión",
    ADMIN: "Administración",
    SUPPORT: "Soporte",
    PAYMENTS: "Pagos",
    SALES: "Ventas",
    MODERATOR: "Moderación",
    READ_ONLY: "Consulta"
  };
  const icons = {
    home: "M3 10.5 12 3l9 7.5V21h-6v-7H9v7H3Z",
    wallet: "M3 7h16a2 2 0 0 1 2 2v10H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2l13-2v4 M21 12h-5v4h5",
    chat: "M20 4H4v13h6l4 4v-4h6Z M7 8h10 M7 12h7",
    layers: "m3 7 9-4 9 4-9 4Z M3 12l9 4 9-4 M3 17l9 4 9-4",
    sliders: "M4 6h8m4 0h4M4 12h2m4 0h10M4 18h10m4 0h2 M12 4v4M6 10v4m8 2v4",
    arrow: "m9 5 7 7-7 7",
    refresh: "M20 5v5h-5 M20 10a8 8 0 1 0 0 5",
    close: "m6 6 12 12 M18 6 6 18"
  };
  const numeric = new Intl.NumberFormat("es-MX", { maximumFractionDigits: 2 });
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  }
  function icon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg"),
      path = document.createElementNS(ns, "path");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("class", "ad-icon");
    svg.setAttribute("aria-hidden", "true");
    path.setAttribute("d", icons[name]);
    svg.append(path);
    return svg;
  }
  function button(text, cls, onClick) {
    const btn = el("button", cls, text);
    btn.type = "button";
    btn.addEventListener("click", onClick);
    return btn;
  }
  const plural = (n, single, multiple) => numeric.format(n) + " " + (Number(n) === 1 ? single : multiple);
  const price = (amount, currency) => numeric.format(Number(amount)) + " " + currency;
  const kind = (p) => (String(p.kind).startsWith("Renov") ? "Renovación" : "Compra");
  const brandName = club.brand;
  function empty(title, copy) {
    const box = el("div", "ad-empty");
    box.append(el("strong", "", title));
    if (copy) box.append(el("p", "", copy));
    return box;
  }
  function api(path, verb, body) {
    return club.request(path, {
      method: verb || "GET",
      body: body === undefined ? undefined : JSON.stringify(body)
    });
  }
  let timer;
  function notify(message) {
    $("ad-toast").textContent = message;
    $("ad-toast").hidden = false;
    clearTimeout(timer);
    timer = setTimeout(() => {
      $("ad-toast").hidden = true;
    }, 5500);
  }
  function showAccess(message) {
    state.data = null;
    state.listId++;
    closeDetail(true);
    $("workspace").hidden = $("navigation").hidden = $("profile").hidden = $("loading").hidden = true;
    $("access").hidden = false;
    $("access-message").textContent = message;
    club.back(null);
  }
  function errorMessage(error) {
    return error?.message || "No se pudo completar la acción. Vuelve a intentarlo.";
  }
  function allowed(key) {
    const permission = sections[key]?.[3];
    return key in sections && (!permission || Boolean(state.data?.permissions?.[permission]));
  }
  async function dashboard(announce = false) {
    const id = ++state.requestId;
    $("refresh").disabled = $("retry").disabled = true;
    try {
      const data = await api("/api/admin/dashboard");
      if (id !== state.requestId) return;
      state.data = data;
      $("brand-name").textContent = brandName(data.brand);
      document.title = "Administración · " + brandName(data.brand);
      $("admin-name").textContent = data.user.name;
      $("admin-role").textContent = roles[data.role] || data.role;
      $("admin-avatar").textContent = String(data.user.name || "A")
        .replace(/^@/, "")
        .slice(0, 1)
        .toUpperCase();
      $("today").textContent = new Intl.DateTimeFormat("es", {
        weekday: "long",
        day: "numeric",
        month: "long"
      }).format(new Date());
      $("access").hidden = $("loading").hidden = true;
      $("workspace").hidden = $("navigation").hidden = $("profile").hidden = false;
      buildMenu();
      activate(allowed(state.view) ? state.view : "overview", false);
      if (announce) notify("Vista actualizada.");
    } catch (error) {
      if (id !== state.requestId) return;
      if (!state.data || error.status === 401 || error.status === 403) showAccess(errorMessage(error));
      else notify(errorMessage(error));
    } finally {
      if (id === state.requestId) $("refresh").disabled = $("retry").disabled = false;
    }
  }
  function buildMenu() {
    const nav = $("navigation");
    nav.replaceChildren();
    for (const [key, [label, , symbol]] of Object.entries(sections)) {
      if (!allowed(key)) continue;
      const btn = button("", "", () => {
        state.offset = 0;
        activate(key);
      });
      btn.dataset.view = key;
      btn.append(icon(symbol), el("span", "", label));
      const count =
        key === "pending" ? state.data.stats?.pending_payments : key === "inbox" ? state.data.supportOpen : 0;
      if (count > 0) btn.append(el("span", "ad-nav-count", count > 99 ? "99+" : count));
      nav.append(btn);
    }
  }
  function updateBack() {
    if ($("detail").open) club.back(() => closeDetail());
    else if (state.view !== "overview")
      club.back(() => {
        state.offset = 0;
        activate("overview");
      });
    else club.back(null);
  }
  function activate(key, focus = true) {
    if (!allowed(key)) return;
    state.listId++;
    state.view = key;
    for (const id of Object.keys(sections)) $(id).hidden = id !== key;
    $("navigation")
      .querySelectorAll("button")
      .forEach((node) => {
        if (node.dataset.view === key) node.setAttribute("aria-current", "page");
        else node.removeAttribute("aria-current");
      });
    $("view-title").textContent = sections[key][1];
    if (key === "overview") overview();
    if (key === "pending" || key === "inbox") loadList(key);
    if (key === "plans") renderPlans();
    if (key === "system") renderSettings();
    if (focus) {
      window.scrollTo(0, 0);
      $("view-title").focus({ preventScroll: true });
    }
    updateBack();
  }
  function moduleCard(title, contents, action) {
    const box = el("section", "ad-module"),
      head = el("div", "ad-block-head");
    head.append(el("h2", "", title));
    if (action) head.append(action);
    box.append(head, contents);
    return box;
  }
  function openSection(key) {
    state.offset = 0;
    activate(key);
  }
  function overview() {
    const { stats, pending, permissions, plans, supportOpen } = state.data;
    const count = Number(stats?.pending_payments || 0),
      threads = Number(supportOpen || 0);
    const focus = el("div", "ad-focus"),
      heading = el("div");
    let label = "Actividad del club",
      title = "Resumen del club",
      copy = "",
      go = null,
      cta = "";
    if (permissions.review_payments && count) {
      label = "Próxima tarea";
      title = plural(count, "pago por revisar", "pagos por revisar");
      copy = "Consulta el comprobante antes de decidir sobre el acceso.";
      go = "pending";
      cta = "Revisar pagos";
    } else if (permissions.support && threads) {
      label = "Próxima tarea";
      title = plural(threads, "consulta abierta", "consultas abiertas");
      copy = "Lee los mensajes recientes y cierra las consultas atendidas.";
      go = "inbox";
      cta = "Abrir soporte";
    } else if (permissions.review_payments || permissions.support) {
      label = "Trabajo pendiente";
      title = "Todo al día";
      copy =
        permissions.review_payments && permissions.support
          ? "Los pagos y las consultas están al día."
          : permissions.review_payments
            ? "Ya se revisaron los pagos pendientes."
            : "La bandeja de soporte está al día.";
      if (permissions.manage_catalog) {
        go = "plans";
        cta = "Ver planes";
      }
    } else if (permissions.view_stats) {
      label = "Membresías vigentes";
      title = plural(stats.active_memberships || 0, "membresía activa", "membresías activas");
      copy = plural(stats.active_today || 0, "usuario con actividad hoy", "usuarios con actividad hoy") + ".";
    }
    heading.append(el("p", "ad-kicker", label), el("h2", "", title));
    if (copy) heading.append(el("p", "", copy));
    focus.append(heading);
    if (go) {
      const action = button(cta, "ad-button ad-accent", () => openSection(go));
      action.append(icon("arrow"));
      focus.append(action);
    }
    $("focus-card").replaceChildren(focus);
    const statsBox = $("stats");
    statsBox.replaceChildren();
    if (permissions.view_stats) {
      const items = [
        ["Membresías activas", stats.active_memberships],
        ["Usuarios registrados", stats.total_users],
        ["Ingresos aprobados", price(stats.revenue || 0, "USD")],
        ["Renovaciones aprobadas", stats.renewal_approved]
      ];
      const metrics = el("dl", "ad-stats");
      for (const [key, value] of items) {
        const cell = el("div", "ad-stat");
        cell.append(
          el("dt", "", key),
          el("dd", "", typeof value === "number" ? numeric.format(value) : (value ?? "—"))
        );
        metrics.append(cell);
      }
      statsBox.append(metrics);
      if (stats.unconverted_currencies?.length)
        statsBox.append(
          el(
            "p",
            "ad-meta",
            "Ingresos pendientes de conversión a USD · " + stats.unconverted_currencies.join(", ")
          )
        );
    }
    const blocks = $("overview-content");
    blocks.replaceChildren();
    if (permissions.review_payments) {
      const queue = pending?.length
        ? list(pending.slice(0, 3), paymentRow)
        : empty("Pagos al día", "Aquí aparecerán las solicitudes pendientes.");
      blocks.append(
        moduleCard(
          "Primeros en la fila",
          queue,
          button("Ver pagos", "ad-link-button", () => openSection("pending"))
        )
      );
    }
    if (permissions.view_stats) {
      const ranking = el("ol", "ad-rank"),
        top = stats.top_plans || [];
      for (const [name, sales] of top) {
        const line = el("li"),
          group = el("div"),
          meter = el("meter");
        group.append(el("strong", "", name), el("span", "", plural(sales, "venta", "ventas")));
        meter.min = 0;
        meter.max = Math.max(1, Number(top[0][1]));
        meter.value = Number(sales);
        meter.setAttribute("aria-label", "Ventas de " + name);
        line.append(group, meter);
        ranking.append(line);
      }
      blocks.append(
        moduleCard(
          "Planes con más ventas",
          top.length ? ranking : empty("Todavía no hay ventas aprobadas."),
          permissions.manage_catalog
            ? button("Ver planes", "ad-link-button", () => openSection("plans"))
            : null
        )
      );
      const activity = el("dl", "ad-fields");
      const activityBox = el("div", "ad-card");
      for (const [name, value] of [
        ["Usuarios activos hoy", stats.active_today],
        ["Usuarios activos en siete días", stats.active_week],
        ["Ingresos al canal confirmados", stats.successful_joins],
        ["Membresías vencidas", stats.expirations]
      ])
        fact(activity, name, numeric.format(value || 0));
      activityBox.append(activity);
      blocks.append(moduleCard("Actividad de la comunidad", activityBox));
    }
    if (permissions.support && (go !== "inbox" || !permissions.view_stats)) {
      blocks.append(
        moduleCard(
          "Consultas de soporte",
          empty(plural(threads, "conversación abierta", "conversaciones abiertas")),
          button("Ver bandeja", "ad-link-button", () => openSection("inbox"))
        )
      );
    }
  }
  function list(items, row) {
    const container = el("ul", "ad-list");
    for (const item of items) {
      const li = el("li");
      li.append(row(item));
      container.append(li);
    }
    return container;
  }
  function paymentRow(p) {
    const row = button("", "ad-row", () => paymentDetail(p));
    const who = el("span", "ad-grow");
    who.append(el("strong", "", p.user), el("small", "", "#" + p.id + " · " + p.plan + " · " + kind(p)));
    row.append(who, el("span", "ad-amount", price(p.amount, p.currency)), icon("arrow"));
    return row;
  }
  function threadRow(t) {
    const row = button("", "ad-row", () => threadDetail(t));
    const name = el("span", "ad-grow");
    name.append(el("strong", "", t.user), el("small", "", "Actualizada " + t.updatedLabel));
    row.append(name);
    if (t.unread > 0) row.append(el("span", "ad-pill", plural(t.unread, "sin leer", "sin leer")));
    row.append(icon("arrow"));
    return row;
  }
  async function loadList(view) {
    const id = ++state.listId,
      payments = view === "pending",
      pageSize = 20;
    const container = $(payments ? "payment-list" : "thread-list"),
      pages = $(payments ? "payment-pages" : "inbox-pages"),
      count = $(payments ? "payment-count" : "inbox-count");
    count.textContent = "";
    container.setAttribute("aria-busy", "true");
    container.replaceChildren(empty("Cargando…"));
    pages.replaceChildren();
    const params = new URLSearchParams({ offset: String(state.offset) });
    if (payments && state.search) params.set("q", state.search);
    try {
      const data = await api((payments ? "/api/admin/payments?" : "/api/admin/inbox?") + params);
      if (id !== state.listId) return;
      if (!data.items.length && state.offset > 0) {
        state.offset = 0;
        return loadList(view);
      }
      count.textContent = data.total
        ? state.offset +
          1 +
          "–" +
          (state.offset + data.items.length) +
          " de " +
          plural(
            data.total,
            payments ? "pago pendiente" : "consulta abierta",
            payments ? "pagos pendientes" : "consultas abiertas"
          )
        : "";
      const blank = empty(
        payments ? (state.search ? "Sin coincidencias" : "Pagos al día") : "No hay consultas abiertas",
        payments && state.search ? "Prueba con otro nombre o número de solicitud." : ""
      );
      if (payments && state.search && !data.items.length)
        blank.append(
          button("Quitar búsqueda", "ad-link-button", () => {
            $("payment-query").value = "";
            state.search = "";
            state.offset = 0;
            loadList(view);
          })
        );
      container.replaceChildren(
        data.items.length ? list(data.items, payments ? paymentRow : threadRow) : blank
      );
      if (state.offset || data.nextOffset != null) {
        const controls = el("div", "ad-pager");
        if (state.offset)
          controls.append(
            button("Anterior", "ad-button ad-outline", () => {
              state.offset = Math.max(0, state.offset - pageSize);
              loadList(view);
            })
          );
        if (data.nextOffset != null)
          controls.append(
            button("Siguiente", "ad-button ad-outline", () => {
              state.offset = data.nextOffset;
              loadList(view);
            })
          );
        pages.append(controls);
      }
    } catch (error) {
      if (id !== state.listId) return;
      if (error.status === 401 || error.status === 403) {
        showAccess(errorMessage(error));
        return;
      }
      const fail = empty("No se pudo cargar la lista", errorMessage(error));
      fail.append(button("Reintentar", "ad-button ad-outline", () => loadList(view)));
      container.replaceChildren(fail);
    } finally {
      if (id === state.listId) container.removeAttribute("aria-busy");
    }
  }
  function fact(list, name, value) {
    const group = el("div");
    group.append(el("dt", "", name), el("dd", "", value));
    list.append(group);
  }
  function resetProof() {
    if (state.proofUrl) URL.revokeObjectURL(state.proofUrl);
    state.proofUrl = "";
  }
  function openDetail(type, title) {
    const id = ++state.modalId;
    resetProof();
    $("detail-type").textContent = type;
    $("detail-title").textContent = title;
    $("detail-content").replaceChildren();
    $("detail-error").hidden = true;
    if (!$("detail").open) $("detail").showModal();
    $("detail").scrollTop = 0;
    updateBack();
    return id;
  }
  function closeDetail(force = false) {
    if ($("detail").open && (!state.busy || force)) $("detail").close();
  }
  function setModalBusy(value) {
    state.busy = value;
    $("close-detail").disabled = value;
    $("detail").setAttribute("aria-busy", String(value));
    $("detail-content")
      .querySelectorAll("button")
      .forEach((b) => {
        b.disabled = value;
      });
  }
  function modalError(message) {
    $("detail-error").textContent = message;
    $("detail-error").hidden = false;
  }
  async function modalAction(action, success) {
    if (state.busy) return;
    const id = state.modalId;
    setModalBusy(true);
    $("detail-error").hidden = true;
    try {
      const result = await action();
      if (id !== state.modalId) return;
      const message = typeof success === "function" ? success(result) : success;
      closeDetail(true);
      await dashboard();
      notify(message);
    } catch (error) {
      if (id !== state.modalId) return;
      if (error.status === 401 || error.status === 403) showAccess(errorMessage(error));
      else modalError(errorMessage(error));
    } finally {
      setModalBusy(false);
    }
  }
  function paymentDetail(p) {
    const id = openDetail(kind(p), "Solicitud #" + p.id);
    const fields = el("dl", "ad-fields");
    for (const [key, val] of [
      ["Suscriptor", p.user],
      ["ID de Telegram", p.telegramId],
      ["Plan", p.plan],
      ["Importe", price(p.amount, p.currency)],
      ["Método", p.method],
      ["Recibida", p.submittedLabel]
    ])
      fact(fields, key, val);
    const content = $("detail-content");
    content.append(fields);
    if (p.receiptWarnings)
      content.append(
        el(
          "p",
          "ad-warning",
          "El comprobante tiene " +
            plural(p.receiptWarnings, "alerta de revisión", "alertas de revisión") +
            ". Comprueba el ingreso antes de aprobar."
        )
      );
    if (p.hasProof) {
      const proof = el("div", "ad-proof"),
        load = button("Ver comprobante", "ad-button ad-outline", () => showProof(p.id, id, load, proof));
      proof.append(load);
      content.append(proof);
    } else content.append(el("p", "ad-meta", "Este pago no tiene comprobante adjunto."));
    const actions = el("div", "ad-actions");
    actions.append(
      button("Aprobar…", "ad-button ad-primary", () => paymentDecision(p, true)),
      button("Rechazar…", "ad-button ad-outline", () => paymentDecision(p, false))
    );
    content.append(actions);
  }
  async function showProof(paymentId, dialogId, btn, container) {
    btn.disabled = true;
    btn.textContent = "Cargando comprobante…";
    $("detail-error").hidden = true;
    try {
      const response = await fetch("/api/admin/payments/" + paymentId + "/proof", {
        headers: { "X-Telegram-Init-Data": window.Telegram?.WebApp?.initData || "" },
        cache: "no-store"
      });
      if (!response.ok) {
        const json = await response.json().catch(() => ({}));
        throw new Error(json.error || "No se pudo cargar el comprobante.");
      }
      const data = await response.blob();
      if (dialogId !== state.modalId || !$("detail").open) return;
      const allowedImages = ["image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"];
      const inlineImage = allowedImages.includes(data.type),
        pdf = data.type === "application/pdf";
      const safeBlob = inlineImage || pdf ? data : new Blob([data], { type: "application/octet-stream" });
      state.proofUrl = URL.createObjectURL(safeBlob);
      const ext = inlineImage ? data.type.split("/")[1] : pdf ? "pdf" : "bin";
      const attachment = el("a", "ad-link-button", "Descargar comprobante");
      attachment.href = state.proofUrl;
      attachment.download = "comprobante-" + paymentId + "." + ext;
      container.replaceChildren();
      if (inlineImage) {
        const img = el("img");
        img.alt = "Comprobante de la solicitud #" + paymentId;
        img.src = state.proofUrl;
        container.append(img);
      }
      if (pdf)
        container.append(el("p", "ad-meta", "Comprobante en PDF. Descárgalo para abrirlo en tu lector."));
      container.append(attachment);
    } catch (error) {
      if (dialogId !== state.modalId) return;
      modalError(errorMessage(error));
      btn.disabled = false;
      btn.textContent = "Volver a cargar el comprobante";
    }
  }
  function paymentDecision(p, approve) {
    openDetail("Solicitud #" + p.id, approve ? "Confirmar aprobación" : "Rechazar pago");
    const form = el("form", "ad-field");
    const description = approve
      ? "Se aprobará el pago de " +
        price(p.amount, p.currency) +
        " y se activará " +
        p.plan +
        " para " +
        p.user +
        "."
      : "Se comunicará el rechazo de esta solicitud a " + p.user + ".";
    form.append(el("p", "ad-copy", description));
    let reason;
    if (!approve) {
      const label = el("label", "ad-label", "Motivo para el suscriptor (opcional)");
      reason = el("textarea");
      reason.id = "reason";
      reason.rows = 3;
      reason.maxLength = 500;
      label.htmlFor = reason.id;
      form.append(label, reason);
    }
    const actions = el("div", "ad-actions"),
      send = el(
        "button",
        approve ? "ad-button ad-primary" : "ad-button ad-danger",
        approve ? "Confirmar aprobación" : "Confirmar rechazo"
      );
    send.type = "submit";
    actions.append(
      send,
      button("Volver al detalle", "ad-button ad-outline", () => paymentDetail(p))
    );
    form.append(actions);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      modalAction(
        () =>
          api(
            "/api/admin/payments/" + p.id + (approve ? "/approve" : "/reject"),
            "POST",
            approve ? undefined : { reason: reason.value.trim() }
          ),
        (r) =>
          "Pago #" +
          p.id +
          (approve ? " aprobado." : " rechazado.") +
          (r.notified === false
            ? " Telegram no pudo notificar al suscriptor. Revisa su acceso desde el bot."
            : "")
      );
    });
    $("detail-content").append(form);
    (reason || send).focus();
  }
  const messageTypes = {
    photo: "Fotografía adjunta",
    video: "Vídeo adjunto",
    document: "Documento adjunto",
    audio: "Audio adjunto",
    voice: "Nota de voz",
    sticker: "Sticker",
    animation: "Animación adjunta",
    video_note: "Mensaje de vídeo"
  };
  const deliveries = {
    SENT: "Enviado",
    PENDING: "Entrega pendiente de confirmar",
    BLOCKED: "El bot está bloqueado",
    FAILED: "Entrega fallida"
  };
  const drafts = new Map();
  function replyId() {
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
    return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
  }
  function replyForm(thread) {
    const form = el("form", "ad-field"),
      label = el("label", "", "Responder a " + thread.user);
    const area = el("textarea"),
      send = el("button", "ad-button ad-primary", "Enviar respuesta");
    const draft = drafts.get(thread.id) || { text: "", requestId: null };
    area.id = "support-reply";
    label.htmlFor = area.id;
    area.rows = 3;
    area.maxLength = 3000;
    area.required = true;
    area.value = draft.text;
    send.type = "submit";
    send.disabled = !area.value.trim();
    area.addEventListener("input", () => {
      if (area.value !== draft.text) {
        draft.text = area.value;
        draft.requestId = null;
      }
      if (draft.text) drafts.set(thread.id, draft);
      else drafts.delete(thread.id);
      send.disabled = !draft.text.trim();
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (state.busy || !area.value.trim()) return;
      const id = state.modalId;
      draft.requestId ||= replyId();
      drafts.set(thread.id, draft);
      setModalBusy(true);
      area.disabled = true;
      send.textContent = "Enviando…";
      $("detail-error").hidden = true;
      try {
        const result = await api("/api/admin/inbox/" + thread.id + "/reply", "POST", {
          message: area.value.trim(),
          requestId: draft.requestId,
          lastMessageId: thread.lastMessageId
        });
        if (state.modalId !== id) return;
        if (result.delivery === "SENT") drafts.delete(thread.id);
        if (result.delivery === "FAILED" || result.delivery === "BLOCKED") draft.requestId = null;
        const feedback = {
          SENT: "Respuesta enviada al suscriptor.",
          PENDING: "La entrega sigue pendiente. Actualiza la conversación para comprobarla.",
          BLOCKED: "Telegram indica que el suscriptor ha bloqueado el bot.",
          FAILED: "Telegram no pudo entregar la respuesta. Puedes revisar el texto y reintentar."
        };
        setModalBusy(false);
        await threadDetail(
          thread,
          feedback[result.delivery] || "Revisa el historial para comprobar la entrega."
        );
      } catch (error) {
        if (state.modalId !== id) return;
        setModalBusy(false);
        area.disabled = false;
        send.textContent = "Enviar respuesta";
        modalError(errorMessage(error));
      }
    });
    form.append(label, area, send);
    return form;
  }
  async function threadDetail(item, feedback = "") {
    const id = openDetail("Consulta #" + item.id, item.user);
    const box = $("detail-content");
    box.append(empty("Cargando conversación…"));
    try {
      const data = await api("/api/admin/inbox/" + item.id);
      if (id !== state.modalId || !$("detail").open) return;
      const thread = data.thread,
        msgs = el("ol", "ad-thread");
      for (const m of data.messages) {
        const out = m.direction === "OUT",
          one = el("li", out ? "out" : "");
        one.append(el("small", "", (out ? "Equipo" : thread.user) + " · " + m.dateLabel));
        if (m.text && messageTypes[m.type]) one.append(el("small", "", " · " + messageTypes[m.type]));
        one.append(el("p", "", m.text || messageTypes[m.type] || "Mensaje adjunto"));
        if (out && m.delivery) one.append(el("small", "", deliveries[m.delivery] || m.delivery));
        msgs.append(one);
      }
      box.replaceChildren();
      if (data.messages.length >= 20) box.append(el("p", "ad-caption", "Últimos 20 mensajes"));
      box.append(data.messages.length ? msgs : empty("La conversación aún no tiene mensajes."));
      if (feedback) {
        const note = el("p", "ad-warning", feedback);
        note.setAttribute("role", "status");
        box.append(note);
      }
      if (thread.status !== "RESOLVED") {
        box.append(replyForm(thread));
        const actions = el("div", "ad-actions"),
          reload = button("Actualizar conversación", "ad-link-button", () => threadDetail(item));
        actions.append(
          button("Marcar como resuelta", "ad-button ad-outline", () =>
            modalAction(
              () =>
                api("/api/admin/inbox/" + thread.id + "/resolve", "POST", {
                  lastMessageId: thread.lastMessageId
                }),
              () => {
                drafts.delete(thread.id);
                return "Consulta resuelta.";
              }
            )
          ),
          reload
        );
        box.append(actions);
      } else box.append(el("p", "ad-meta", "Esta conversación ya está resuelta."));
    } catch (error) {
      if (id !== state.modalId || !$("detail").open) return;
      box.replaceChildren(button("Reintentar", "ad-button ad-outline", () => threadDetail(item)));
      modalError(errorMessage(error));
    }
  }
  async function fieldAction(btn, action) {
    if (btn.disabled) return;
    const original = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Guardando…";
    try {
      await action();
    } catch (error) {
      if (error.status === 401 || error.status === 403) showAccess(errorMessage(error));
      else notify(errorMessage(error));
    } finally {
      btn.disabled = false;
      btn.textContent = original;
    }
  }
  function planVisibility(p) {
    const enabling = !p.active;
    openDetail("Visibilidad del plan", enabling ? "Activar " + p.name : "Desactivar " + p.name);
    const box = $("detail-content");
    box.append(
      el(
        "p",
        "ad-copy",
        enabling
          ? "El plan volverá a aparecer en el catálogo del bot."
          : "El plan saldrá del catálogo. Las membresías vigentes conservan su acceso."
      )
    );
    const actions = el("div", "ad-actions");
    actions.append(
      button(enabling ? "Activar plan" : "Desactivar plan", "ad-button ad-primary", () =>
        modalAction(
          () => api("/api/admin/plans/" + p.id + "/active", "PATCH", { active: enabling }),
          enabling ? "Plan activado." : "Plan desactivado."
        )
      ),
      button("Cancelar", "ad-button ad-outline", () => closeDetail())
    );
    box.append(actions);
  }
  function methodRow(p, m) {
    const line = el("div"),
      label = el("span", "ad-method-name", m.name);
    if (!m.active) {
      label.append(el("small", "", "Desactivado en todo el bot"));
      line.append(label);
      return line;
    }
    const toggle = button("", "ad-switch", async () => {
      if (toggle.disabled) return;
      toggle.disabled = true;
      try {
        const result = await api("/api/admin/plans/" + p.id + "/methods/" + m.id + "/toggle", "POST", {
          enabled: !m.enabledForPlan
        });
        m.enabledForPlan = result.enabled;
        toggle.setAttribute("aria-checked", String(m.enabledForPlan));
        notify(m.name + (m.enabledForPlan ? " activado" : " desactivado") + " para " + p.name + ".");
      } catch (error) {
        if (error.status === 401 || error.status === 403) showAccess(errorMessage(error));
        else notify(errorMessage(error));
      } finally {
        toggle.disabled = false;
      }
    });
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-label", m.name + " para " + p.name);
    toggle.setAttribute("aria-checked", String(m.enabledForPlan));
    toggle.append(el("span"));
    line.append(label, toggle);
    return line;
  }
  function planCard(p) {
    const card = el("article", "ad-card"),
      head = el("div", "ad-card-head");
    head.append(
      el("h2", "", p.name),
      el("span", "ad-pill" + (p.active ? " live" : ""), p.active ? "Activo" : "Inactivo")
    );
    card.append(
      head,
      el("p", "ad-price", price(p.price, p.currency)),
      el(
        "p",
        "ad-meta",
        plural(p.durationDays, "día", "días") +
          " · " +
          plural(p.accessCount, "destino de acceso", "destinos de acceso")
      )
    );
    const desc = el("p", "ad-copy", p.description);
    desc.hidden = !p.description;
    card.append(desc);
    const edit = el("details"),
      editor = el("form", "ad-field"),
      area = el("textarea");
    edit.append(el("summary", "", "Editar descripción"));
    area.rows = 3;
    area.maxLength = 2000;
    area.value = p.description || "";
    area.setAttribute("aria-label", "Descripción de " + p.name);
    const save = el("button", "ad-button ad-outline", "Guardar descripción");
    save.type = "submit";
    editor.addEventListener("submit", (e) => {
      e.preventDefault();
      fieldAction(save, async () => {
        const result = await api("/api/admin/plans/" + p.id + "/description", "PATCH", {
          description: area.value
        });
        p.description = result.description;
        area.value = p.description;
        desc.textContent = p.description;
        desc.hidden = !p.description;
        edit.open = false;
        notify("Descripción guardada.");
      });
    });
    editor.append(area, save);
    edit.append(editor);
    card.append(edit);
    const methods = el("details"),
      methodRows = el("div", "ad-plan-methods");
    methods.append(el("summary", "", "Métodos de pago"));
    for (const m of p.methods) methodRows.append(methodRow(p, m));
    if (!p.methods.length)
      methodRows.append(el("p", "ad-meta", "Todavía no hay métodos de pago configurados."));
    methods.append(methodRows);
    if (p.stars && p.methods.some((m) => m.active && m.enabledForPlan && m.provider === "TELEGRAM_STARS"))
      methods.append(
        el("p", "ad-meta", "Precio con Telegram Stars · " + numeric.format(p.stars.amount) + " XTR")
      );
    card.append(
      methods,
      button(p.active ? "Desactivar plan" : "Activar plan", "ad-link-button", () => planVisibility(p))
    );
    return card;
  }
  function renderPlans() {
    const filter = $("plan-filter").value,
      data = state.data.plans;
    const plans = data.filter((p) => filter === "all" || (filter === "active" ? p.active : !p.active));
    $("catalog-count").textContent = plural(plans.length, "plan", "planes");
    $("catalog").replaceChildren(
      ...(plans.length
        ? plans.map(planCard)
        : [
            empty(
              "No hay planes en esta vista.",
              !data.length ? "Puedes crear el primer plan desde /settings en el chat del bot." : ""
            )
          ])
    );
  }
  function settingField(key, title, current, options = {}) {
    const form = el("form", "ad-field"),
      label = el("label", "", title),
      input = el(options.choices?.length ? "select" : "input");
    input.id = "setting-" + key;
    label.htmlFor = input.id;
    if (options.choices?.length)
      for (const value of options.choices) {
        const opt = el("option", "", { es: "Español", en: "Inglés", pt: "Portugués" }[value] || value);
        opt.value = value;
        input.append(opt);
      }
    input.value = current || "";
    if (options.max) input.maxLength = options.max;
    if (options.required) input.required = true;
    if (options.inputMode) input.inputMode = options.inputMode;
    const save = el("button", "ad-button ad-outline", "Guardar");
    save.type = "submit";
    save.setAttribute("aria-label", "Guardar " + title.toLowerCase());
    form.append(label, input);
    if (options.hint) form.append(el("p", "ad-meta", options.hint));
    form.append(save);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      fieldAction(save, async () => {
        const result = await api("/api/admin/settings/" + key, "POST", { value: input.value.trim() });
        const value =
          key === "currency_rates"
            ? Object.entries(result.value)
                .map(([code, rate]) => code + "=" + rate)
                .join(",")
            : String(result.value ?? "");
        state.data.settings[key] = value;
        input.value = value;
        if (key === "brand") {
          state.data.brand = value;
          $("brand-name").textContent = brandName(value);
          document.title = "Administración · " + brandName(value);
        }
        notify(title + " guardado.");
      });
    });
    return form;
  }
  function renderSettings() {
    const s = state.data.settings;
    const brand = el("section", "ad-card"),
      contact = el("section", "ad-card"),
      payments = el("section", "ad-card");
    function group(box, label, fields) {
      const f = el("div", "ad-setting-fields");
      f.append(...fields);
      box.append(el("h2", "", label), f);
    }
    group(brand, "Identidad e idioma", [
      settingField("brand", "Nombre público", s.brand, { max: 80, required: true }),
      settingField("default_language", "Idioma inicial", s.default_language, {
        choices: s.supportedLanguages,
        required: true
      })
    ]);
    group(contact, "Enlaces de ayuda", [
      settingField("support_url", "Enlace de soporte", s.support_url, { inputMode: "url" }),
      settingField("faq_url", "Preguntas frecuentes", s.faq_url, { inputMode: "url" })
    ]);
    group(payments, "Conversión de precios", [
      settingField("stars_per_usd", "Stars por dólar", s.stars_per_usd, {
        inputMode: "decimal",
        required: true
      }),
      settingField("currency_rates", "Valor de cada moneda en USD", s.currency_rates, {
        required: true,
        hint: "Escribe la moneda y el valor de una unidad en dólares, por ejemplo USD=1,MXN=0.05."
      })
    ]);
    $("settings").replaceChildren(brand, contact, payments);
  }
  $("refresh").append(icon("refresh"));
  $("refresh").addEventListener("click", () => dashboard(true));
  $("retry").addEventListener("click", () => dashboard());
  $("close-detail").append(icon("close"));
  $("close-detail").addEventListener("click", () => closeDetail());
  $("detail").addEventListener("cancel", (e) => {
    if (state.busy) e.preventDefault();
  });
  $("detail").addEventListener("close", () => {
    state.modalId++;
    resetProof();
    $("detail-content").replaceChildren();
    updateBack();
  });
  $("plan-filter").addEventListener("change", renderPlans);
  $("payment-search").addEventListener("submit", (e) => {
    e.preventDefault();
    state.search = $("payment-query").value.trim();
    state.offset = 0;
    loadList("pending");
  });
  $("client-link").href = "/miniapp" + window.location.hash;
  club.ready();
  dashboard();
})();
