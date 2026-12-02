(() => {
  const body = document.body;
  const tenantId = body.dataset.tenant || "";
  const output = document.getElementById("terminal-output");
  const emailForm = document.getElementById("email-form");
  const emailInput = document.getElementById("email-input");
  const authWall = document.getElementById("auth-wall");
  const authOptions = document.getElementById("auth-options");
  const cocPrompt = document.getElementById("coc-prompt");
  const roomsPanel = document.getElementById("rooms-panel");
  const roomGrid = document.getElementById("room-grid");
  const statusLine = document.getElementById("status-line");
  const badge = document.getElementById("familiarity-badge");
  const errorModal = document.getElementById("error-modal");
  const cocModal = document.getElementById("coc-modal");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const ERROR_TEXT =
    "Backend Time: Adds ~8–10 hours for the /api/session/init endpoint, Firestore familiarity lookup, BigQuery interaction logger, and Telegram/WhatsApp OTP handlers (add another 6–8 hours if you want to self-host signal-cli for Signal auth).";

  const AUTH_OPTIONS = [
    "Password",
    "Magic Link",
    "QR Code",
    "SMS",
    "YubiKey",
    "Passkey",
    "Zero-Knowledge",
    "Hardware Enclave",
    "BIP-39 Seed Phrase",
    "SSO via Notion",
    "x86_64 Register Handshake",
    "eBPF Kernel Probe",
    "BGP Anycast Challenge",
    "RFC 1149 (Avian Carrier)",
    "Raw /dev/urandom Entropy",
    "K8s Admission Webhook",
  ];

  let session = null;
  let tenant = null;
  let events = [];
  let dodgeCount = 0;
  let lastMove = 0;
  let clickTimes = [];
  let flushTimer = null;

  function print(text, className = "") {
    const line = document.createElement("p");
    if (className) line.className = className;
    line.textContent = text;
    output.appendChild(line);
    output.scrollTop = output.scrollHeight;
  }

  function printTyped(text, className = "", delay = 240) {
    if (reduceMotion) return print(text, className);
    window.setTimeout(() => print(text, className), delay);
  }

  function setStatus() {
    if (!session) return;
    const badgeText = session.authenticated
      ? "Member"
      : session.status_badge || "Visitor";
    const coc = session.has_read_coc ? "verified" : "pending";
    const room = session.authenticated ? "/lobby" : "/lobby";
    statusLine.textContent = `NORMAL |* | "${badgeText}" | room: ${room} | coc: ${coc} | CDMX`;
    badge.textContent = `${session.predicted_bucket} · ${session.familiarity_score}`;
  }

  function randomizeBlink() {
    if (reduceMotion) return;
    document.querySelectorAll(".cursor").forEach((cursor) => {
      cursor.style.animationDuration = `${(0.35 + Math.random() * 0.75).toFixed(2)}s`;
    });
    window.setTimeout(randomizeBlink, 900 + Math.random() * 2400);
  }

  function track(type, data = {}) {
    events.push({ type, t: Date.now(), ...data });
  }

  function specialKey(event) {
    return ["Escape", "Tab", "F1", "F2", "F12", "ArrowUp", "ArrowDown", "Control", "Meta", "Alt"].includes(event.key)
      || (event.ctrlKey && event.key.toLowerCase() === "c")
      || (event.metaKey && event.key.toLowerCase() === "i");
  }

  async function flushTelemetry() {
    if (!session || events.length === 0) return;
    const batch = events.splice(0, events.length);
    try {
      await fetch("/api/telemetry", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        keepalive: true,
        body: JSON.stringify({ session_id: session.session_id, events: batch }),
      });
    } catch {
      events = batch.concat(events);
    }
  }

  function startTelemetry() {
    document.addEventListener("mousemove", (event) => {
      const now = Date.now();
      if (now - lastMove < 100) return;
      lastMove = now;
      track("mousemove", { x: Math.round(event.clientX), y: Math.round(event.clientY) });
    }, { passive: true });

    document.addEventListener("click", (event) => {
      const now = Date.now();
      clickTimes = clickTimes.filter((t) => now - t < 600);
      clickTimes.push(now);
      if (clickTimes.length > 3) track("rage_click", { target: event.target.tagName });
      track("click", { target: event.target.tagName, x: Math.round(event.clientX), y: Math.round(event.clientY) });
    }, { passive: true });

    document.addEventListener("keydown", (event) => {
      if (specialKey(event)) {
        track("key_combo", { key: event.key, ctrl: event.ctrlKey, meta: event.metaKey });
        return;
      }
      if (event.target && event.target.matches("input, textarea")) return;
      track("key_type", { key_type: "printable" });
    }, { passive: true });

    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") flushTelemetry();
    });
    window.addEventListener("pagehide", () => {
      if (session && events.length) {
        const blob = new Blob(
          [JSON.stringify({ session_id: session.session_id, events })],
          { type: "application/json" },
        );
        navigator.sendBeacon("/api/telemetry", blob);
      }
    });
    flushTimer = window.setInterval(flushTelemetry, 5000);
  }

  function showError() {
    errorModal.hidden = false;
    track("error_modal", { text: ERROR_TEXT.slice(0, 40) });
  }

  function hideError() {
    errorModal.hidden = true;
  }

  function showCoc() {
    cocModal.hidden = false;
    track("coc_modal", {});
  }

  function hideCoc() {
    cocModal.hidden = true;
  }

  function renderAuthOptions() {
    authOptions.textContent = "";
    AUTH_OPTIONS.forEach((label) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "auth-option unavailable";
      button.textContent = label;
      button.dataset.label = label;
      button.addEventListener("click", () => {
        track("auth_option_click", { label });
        showError();
      });
      button.addEventListener("focus", () => {
        track("auth_option_focus", { label });
      });
      authOptions.appendChild(button);
    });
    authWall.hidden = false;

    authOptions.addEventListener("mousemove", (event) => {
      if (reduceMotion) return;
      authOptions.querySelectorAll(".auth-option").forEach((button) => {
        if (button.classList.contains("dodging")) return;
        const rect = button.getBoundingClientRect();
        const cx = rect.left + rect.width / 2;
        const cy = rect.top + rect.height / 2;
        const distance = Math.hypot(event.clientX - cx, event.clientY - cy);
        if (distance < 70) {
          button.classList.add("dodging");
          dodgeCount += 1;
          track("auth_dodge", { label: button.dataset.label, dodge_count: dodgeCount });
        }
      });
    });
  }

  function renderRooms() {
    roomGrid.textContent = "";
    const rooms = (tenant && tenant.rooms) || [];
    rooms.forEach((room) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "room-card";
      const strong = document.createElement("strong");
      strong.textContent = room.name;
      const span = document.createElement("span");
      span.textContent = `${room.label} — ${room.description}`;
      button.append(strong, span);
      button.addEventListener("click", () => {
        track("room_enter", { room: room.id });
        if (room.id === "work_room") {
          window.location.href = "/portal";
          return;
        }
        print(`// ${room.name}: ${room.description}`, "muted");
        print("// Placeholder. La integración real viene después.", "dim");
      });
      roomGrid.appendChild(button);
    });
    roomsPanel.hidden = false;
    cocPrompt.hidden = true;
  }

  async function login(email) {
    try {
      const response = await fetch("/api/demo/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ email }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) {
        print(`// ${result.detail || "No se pudo entrar."}`, "warn");
        return;
      }
      session = result.session;
      printTyped(`Bienvenido, ${result.user.display_name}.`, "ok", 120);
      printTyped(`// new_line: "\\n"`, "dim", 360);
      setStatus();
      track("login", { role: result.user.role });
      if (session.has_read_coc) {
        print("// Código de conducta ya aceptado.", "muted");
        renderRooms();
      } else {
        cocPrompt.hidden = false;
        print("// Antes de entrar: ¿has leído el código de conducta?", "warn");
      }
    } catch {
      print("// Error de red al entrar.", "warn");
    }
  }

  async function acceptCoc() {
    try {
      const response = await fetch("/api/session/coc", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ accepted: true, version: "v1" }),
      });
      if (!response.ok) {
        print("// No se pudo guardar la aceptación.", "warn");
        return;
      }
      session.has_read_coc = true;
      hideCoc();
      print("// Código de conducta aceptado. Bienvenido al lobby.", "ok");
      track("coc_accepted", {});
      setStatus();
      renderRooms();
    } catch {
      print("// Error de red al aceptar el código.", "warn");
    }
  }

  async function init() {
    randomizeBlink();
    renderAuthOptions();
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
      if (!response.ok) {
        print("// No se pudo iniciar la sesión local.", "warn");
        return;
      }
      session = await response.json();
      tenant = session.tenant;
      print(`${session.greeting}, visitante.`, "accent");
      printTyped(
        session.first_visit
          ? "// Primera vez por aquí. Guardamos una cookie para reconocerte."
          : "// Ya te reconocí. La familiaridad subió.",
        "muted",
        280,
      );
      printTyped(`// familiaridad: ${session.familiarity_score} · ${session.predicted_bucket}`, "dim", 520);
      setStatus();
      startTelemetry();
      track("terminal_boot", { first_visit: session.first_visit, score: session.familiarity_score });
      if (session.authenticated) {
        print("// Sesión demo ya autenticada.", "ok");
        if (session.has_read_coc) renderRooms();
        else cocPrompt.hidden = false;
      }
    } catch {
      print("// Error de red al iniciar la sesión.", "warn");
    }
  }

  emailForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const email = emailInput.value.trim();
    if (!email || !email.includes("@")) {
      print("// Escribe un correo válido para la demo.", "warn");
      emailInput.focus();
      return;
    }
    track("email_submit", {});
    login(email);
  });

  document.querySelectorAll("[data-coc]").forEach((button) => {
    button.addEventListener("click", () => {
      track("coc_answer", { answer: button.dataset.coc });
      print(`// Respuesta: ${button.dataset.coc}.`, "muted");
      showCoc();
    });
  });

  document.getElementById("coc-acknowledge").addEventListener("click", acceptCoc);
  document.querySelectorAll("[data-close-coc]").forEach((button) => {
    button.addEventListener("click", hideCoc);
  });
  document.querySelectorAll("[data-close-modal]").forEach((button) => {
    button.addEventListener("click", hideError);
  });
  errorModal.addEventListener("click", (event) => {
    if (event.target === errorModal) hideError();
  });
  cocModal.addEventListener("click", (event) => {
    if (event.target === cocModal) hideCoc();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      hideError();
      hideCoc();
    }
  });
  window.addEventListener("beforeunload", () => {
    if (flushTimer) window.clearInterval(flushTimer);
  });

  init();
})();
