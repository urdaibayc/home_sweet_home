(() => {
  const body = document.body;
  const tenant = body.dataset.tenant || "";
  const utmKeys = ["utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"];
  const params = new URLSearchParams(window.location.search);
  let session = null;

  function captureUtm() {
    const values = {};
    utmKeys.forEach((key) => {
      const value = params.get(key) || "";
      values[key] = value;
      document.querySelectorAll(`input[name="${key}"]`).forEach((input) => {
        input.value = value;
      });
    });
    return values;
  }

  function whatsappHref() {
    const number = body.dataset.whatsapp || "";
    const source = params.get("utm_source") || "web";
    const text = `Hola, vi el sitio de ${tenant || "home_sweet_home"} (${source}) y quiero más información.`;
    return `https://wa.me/${number}?text=${encodeURIComponent(text)}`;
  }

  function wireTenantLinks() {
    if (window.location.hostname !== "localhost" && window.location.hostname !== "127.0.0.1") return;
    const port = window.location.port ? `:${window.location.port}` : "";
    document.querySelectorAll("[data-tenant-link]").forEach((link) => {
      link.href = `${window.location.protocol}//${link.dataset.tenantLink}${port}/`;
    });
  }

  async function initSession() {
    try {
      const response = await fetch("/api/session/init", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
          screen: `${window.screen.width}x${window.screen.height}`,
          language: navigator.language,
        }),
      });
      if (!response.ok) return null;
      session = await response.json();
      return session;
    } catch {
      return null;
    }
  }

  async function log(event) {
    if (!session) return;
    try {
      await fetch("/api/telemetry", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ session_id: session.session_id, events: [event] }),
        keepalive: true,
      });
    } catch {
      // Local demo: telemetry failure must never break the page.
    }
  }

  async function submitLead(form) {
    const status = document.getElementById("lead-status");
    const data = Object.fromEntries(new FormData(form).entries());
    const utm = {};
    utmKeys.forEach((key) => {
      utm[key] = data[key] || "";
    });
    const payload = {
      name: data.name,
      email: data.email,
      phone: data.phone,
      message: data.message,
      consent: data.consent === "on",
      website: data.website || "",
      utm,
    };

    status.textContent = "Enviando…";
    try {
      const response = await fetch("/api/leads", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify(payload),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) {
        status.textContent = result.detail || "No se pudo guardar el mensaje.";
        return;
      }
      status.textContent = "Listo. Guardamos tu mensaje en la base local de esta demo.";
      form.reset();
      log({ type: "lead_submit", tenant });
    } catch {
      status.textContent = "Error de red. Revisa que el servidor local siga corriendo.";
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    wireTenantLinks();
    const utm = captureUtm();

    document.querySelectorAll("[data-whatsapp-cta]").forEach((link) => {
      link.href = whatsappHref();
      link.addEventListener("click", () => log({ type: "whatsapp_click", tenant, utm }));
    });

    const form = document.getElementById("lead-form");
    if (form) {
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        submitLead(form);
      });
    }

    initSession().then((current) => {
      log({
        type: "page_view",
        tenant,
        path: window.location.pathname,
        referrer: document.referrer || "",
        utm,
      });
      if (current) {
        document.querySelectorAll("[data-session-badge]").forEach((badge) => {
          badge.textContent = current.predicted_bucket;
        });
      }
    });
  });
})();
