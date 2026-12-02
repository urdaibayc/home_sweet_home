(() => {
  const body = document.body;
  const tenantId = body.dataset.tenant || "";
  const greetingEl = document.getElementById("portal-greeting");
  const subtitleEl = document.getElementById("portal-subtitle");
  const loginPanel = document.getElementById("login-panel");
  const loginForm = document.getElementById("demo-login-form");
  const loginStatus = document.getElementById("login-status");
  const taskList = document.getElementById("task-list");
  const taskCount = document.getElementById("task-count");
  const chartGrid = document.getElementById("chart-grid");
  const statusLine = document.getElementById("portal-status-line");

  let session = null;

  function el(tag, className = "", text = "") {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function formatNumber(value) {
    return new Intl.NumberFormat("es-MX", { maximumFractionDigits: 0 }).format(value);
  }

  function setStatus() {
    const badge = session && session.authenticated ? "Member" : "Visitor";
    const coc = session && session.has_read_coc ? "verified" : "pending";
    statusLine.textContent = `NORMAL |* | "${badge}" | room: /work_room | coc: ${coc} | CDMX`;
  }

  function renderTasks(tasks) {
    taskList.textContent = "";
    taskCount.textContent = `${tasks.length} tareas`;
    if (!tasks.length) {
      taskList.appendChild(el("p", "dim", "No hay tareas en los fixtures."));
      return;
    }
    tasks.forEach((task, index) => {
      const row = el("div", "task");
      const number = el("span", "task-index", String(index + 1).padStart(2, "0"));
      const main = el("div");
      const title = el("h3", "", task.title);
      const progress = el("div", "progress");
      const fill = el("span");
      const pct = task.progress_total ? Math.min(100, Math.round((task.progress_current / task.progress_total) * 100)) : 0;
      fill.style.width = `${pct}%`;
      progress.appendChild(fill);
      main.append(title, progress);
      const count = el("span", "task-progress", `${task.progress_current}/${task.progress_total}`);
      row.append(number, main, count);
      taskList.appendChild(row);
    });
  }

  function renderBarChart(chart) {
    const wrap = el("div", "chart");
    wrap.appendChild(el("h3", "", chart.title));
    const max = Math.max(...chart.values, 1);
    chart.labels.forEach((label, index) => {
      const value = chart.values[index] || 0;
      const row = el("div", "bar-row");
      row.appendChild(el("span", "bar-label", label));
      const track = el("span", "bar-track");
      const fill = el("span", "bar-fill");
      fill.style.width = `${Math.max(2, Math.round((value / max) * 100))}%`;
      track.appendChild(fill);
      row.appendChild(track);
      row.appendChild(el("span", "bar-value", formatNumber(value)));
      wrap.appendChild(row);
    });
    if (chart.unit) wrap.appendChild(el("p", "dim small", `Unidad: ${chart.unit}`));
    return wrap;
  }

  function renderFunnelChart(chart) {
    const wrap = el("div", "chart");
    wrap.appendChild(el("h3", "", chart.title));
    const max = Math.max(...chart.values, 1);
    chart.labels.forEach((label, index) => {
      const value = chart.values[index] || 0;
      const row = el("div", "bar-row");
      row.appendChild(el("span", "bar-label", label));
      const track = el("span", "bar-track");
      const fill = el("span", "bar-fill");
      fill.style.width = `${Math.max(2, Math.round((value / max) * 100))}%`;
      track.appendChild(fill);
      row.appendChild(track);
      row.appendChild(el("span", "bar-value", formatNumber(value)));
      wrap.appendChild(row);
    });
    if (chart.unit) wrap.appendChild(el("p", "dim small", `Unidad: ${chart.unit}`));
    return wrap;
  }

  function renderLineChart(chart) {
    const wrap = el("div", "chart");
    wrap.appendChild(el("h3", "", chart.title));
    const width = 360;
    const height = 130;
    const pad = 14;
    const max = Math.max(...chart.values, 1);
    const min = Math.min(...chart.values, 0);
    const span = Math.max(max - min, 1);
    const points = chart.values
      .map((value, index) => {
        const x = pad + (index * (width - pad * 2)) / Math.max(chart.values.length - 1, 1);
        const y = height - pad - ((value - min) / span) * (height - pad * 2);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", chart.title);
    const polyline = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    polyline.setAttribute("points", points);
    polyline.setAttribute("fill", "none");
    polyline.setAttribute("stroke", "var(--accent)");
    polyline.setAttribute("stroke-width", "3");
    polyline.setAttribute("stroke-linecap", "round");
    polyline.setAttribute("stroke-linejoin", "round");
    svg.appendChild(polyline);
    wrap.appendChild(svg);

    const labels = el("div", "bar-row");
    labels.style.gridTemplateColumns = `repeat(${chart.labels.length}, 1fr)`;
    chart.labels.forEach((label) => labels.appendChild(el("span", "bar-label", label)));
    wrap.appendChild(labels);
    if (chart.unit) wrap.appendChild(el("p", "dim small", `Unidad: ${chart.unit}`));
    return wrap;
  }

  function renderCharts(charts) {
    chartGrid.textContent = "";
    if (!charts.length) {
      chartGrid.appendChild(el("p", "dim", "No hay gráficas en los fixtures."));
      return;
    }
    charts.forEach((chart) => {
      if (chart.type === "line") chartGrid.appendChild(renderLineChart(chart));
      else if (chart.type === "funnel") chartGrid.appendChild(renderFunnelChart(chart));
      else chartGrid.appendChild(renderBarChart(chart));
    });
  }

  async function loadPortal() {
    if (!session) return;
    greetingEl.textContent = `${session.greeting}, ${session.user ? session.user.display_name : "visitante"}.`;
    subtitleEl.textContent = session.authenticated
      ? "Tus pendientes y la galería de datos sintéticos de esta demo."
      : "Inicia la demo local para ver tareas y gráficas.";
    setStatus();

    if (!session.authenticated) {
      loginPanel.hidden = false;
      taskList.textContent = "";
      chartGrid.textContent = "";
      taskCount.textContent = "—";
      return;
    }

    loginPanel.hidden = true;
    try {
      const [tasksResponse, chartsResponse] = await Promise.all([
        fetch("/api/tasks", { credentials: "same-origin" }),
        fetch("/api/charts", { credentials: "same-origin" }),
      ]);
      const tasks = await tasksResponse.json();
      const charts = await chartsResponse.json();
      renderTasks(tasks.tasks || []);
      renderCharts(charts.charts || []);
    } catch {
      subtitleEl.textContent = "No se pudieron cargar los datos locales.";
    }
  }

  async function initSession() {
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
    return response.ok ? response.json() : null;
  }

  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const email = new FormData(loginForm).get("email");
    loginStatus.textContent = "Entrando…";
    try {
      const response = await fetch("/api/demo/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ email }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) {
        loginStatus.textContent = result.detail || "No se pudo entrar.";
        return;
      }
      session = result.session;
      loginStatus.textContent = "Listo.";
      await loadPortal();
    } catch {
      loginStatus.textContent = "Error de red.";
    }
  });

  initSession()
    .then((current) => {
      session = current;
      return loadPortal();
    })
    .catch(() => {
      subtitleEl.textContent = "No se pudo iniciar la sesión local.";
    });
})();
