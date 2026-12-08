const historyStatus = document.querySelector("#history-status");
const filterForm = document.querySelector("#filters");
const machineSelect = document.querySelector("#machine");
const $ = (selector) => document.querySelector(selector);
let page = 1;
let requestNumber = 0;
let loadNumber = 0;
let importedRows = [];
const replay = {
  sim: null,
  index: 0,
  timer: null,
  projectionTimer: null,
  projectionRequest: 0,
  shown: new Set(),
};

// ---------------------------------------------------------------------------
// Utilidades
// ---------------------------------------------------------------------------
async function getJson(url) {
  const response = await fetch(url);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function showTable(target, records) {
  target.replaceChildren();
  if (!records.length) return;
  const headers = [
    ...new Set(records.flatMap((record) => Object.keys(record))),
  ];
  const head = target.createTHead().insertRow();
  for (const title of headers) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = title;
    head.append(cell);
  }
  const body = target.createTBody();
  for (const record of records) {
    const row = body.insertRow();
    for (const title of headers)
      row.insertCell().textContent = record[title] ?? "—";
  }
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function fmtTime(iso, withYear = false) {
  if (!iso) return "—";
  const d = new Date(iso);
  const date = d.toLocaleDateString(
    "pt-BR",
    withYear ? {} : { day: "2-digit", month: "2-digit" },
  );
  return (
    date +
    " " +
    d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })
  );
}

function fmtDuration(minutes) {
  if (minutes === null || minutes === undefined) return "—";
  const amount = Math.abs(minutes);
  const days = Math.floor(amount / 1440),
    hours = Math.floor((amount % 1440) / 60),
    rest = amount % 60;
  return [
    days ? days + " d" : "",
    hours ? hours + " h" : "",
    rest || (!days && !hours) ? rest + " min" : "",
  ]
    .filter(Boolean)
    .join(" ");
}

function addMinutes(iso, minutes) {
  const d = new Date(iso);
  d.setMinutes(d.getMinutes() + minutes);
  const pad = (n) => String(n).padStart(2, "0");
  return (
    d.getFullYear() +
    "-" +
    pad(d.getMonth() + 1) +
    "-" +
    pad(d.getDate()) +
    "T" +
    pad(d.getHours()) +
    ":" +
    pad(d.getMinutes())
  );
}

function scoreLevel(score) {
  if (score === null || score === undefined)
    return { cls: "", text: "Sem nota" };
  if (score >= 80) return { cls: "good", text: "Normal" };
  if (score >= 50) return { cls: "warn", text: "Atenção" };
  return { cls: "bad", text: "Crítica" };
}

// ---------------------------------------------------------------------------
// Dados salvos e lista de bombas
// ---------------------------------------------------------------------------
async function loadReadings() {
  const currentRequest = ++requestNumber;
  const readingsTable = $("#saved-readings");
  $("#previous").disabled = true;
  $("#next").disabled = true;
  readingsTable.replaceChildren();
  if (!machineSelect.value) {
    historyStatus.textContent =
      "Selecione uma bomba no cabeçalho para consultar as leituras salvas.";
    return;
  }
  historyStatus.textContent = "Consultando histórico…";
  const params = new URLSearchParams(new FormData(filterForm));
  params.set("maquina", machineSelect.value);
  params.set("pagina", page);
  try {
    const data = await getJson("/api/leituras?" + params);
    if (currentRequest !== requestNumber) return;
    showTable(readingsTable, data.leituras);
    historyStatus.textContent =
      data.total.toLocaleString("pt-BR") +
      " leituras encontradas. Página " +
      page +
      " de " +
      Math.max(1, Math.ceil(data.total / 50)) +
      ". " +
      data.lacunas +
      " intervalo(s) maiores que 1 minuto no período.";
    $("#previous").disabled = page <= 1;
    $("#next").disabled = page * 50 >= data.total;
  } catch (error) {
    if (currentRequest !== requestNumber) return;
    historyStatus.textContent = error.message;
  }
}

async function refreshHistory() {
  try {
    const data = await getJson("/api/historico");
    const selected = machineSelect.value;
    machineSelect.replaceChildren(new Option("Selecione uma bomba…", ""));
    for (const name of data.bombas) machineSelect.add(new Option(name, name));
    if (data.bombas.includes(selected)) machineSelect.value = selected;
    else if (!selected && data.bombas.length === 1)
      machineSelect.value = data.bombas[0];
    importedRows = data.importacoes.map((item) => ({
      Arquivo: item.nome,
      Enviado: item.criado_em.replace("T", " "),
      Leituras: item.total,
      Novas: item.novas,
      Repetidas: item.repetidas,
      "Campos vazios": item.ausentes,
    }));
    await machineChanged();
  } catch (error) {
    historyStatus.textContent =
      "Não foi possível carregar o histórico. " + error.message;
  }
}

async function machineChanged() {
  page = 1;
  $("#imports-section").hidden = !machineSelect.value;
  showTable($("#imports"), machineSelect.value ? importedRows : []);
  loadReadings();
  loadRules();
  const current = ++loadNumber;
  stopReplay();
  if (!machineSelect.value) {
    clearPanel("Selecione uma bomba no cabeçalho.");
    return;
  }
  clearPanel(
    "Reproduzindo as leituras com as regras… (alguns segundos na primeira vez)",
  );
  try {
    await loadSimulation(current);
    if (current !== loadNumber) return;
    await Promise.all([loadDaily(current), loadBaseline()]);
  } catch (error) {
    if (current === loadNumber) clearPanel(error.message);
  }
}

filterForm.addEventListener("submit", (event) => {
  event.preventDefault();
  page = 1;
  loadReadings();
});
$("#previous").addEventListener("click", () => {
  page = Math.max(1, page - 1);
  loadReadings();
});
$("#next").addEventListener("click", () => {
  page += 1;
  loadReadings();
});
window.addEventListener("importacao-concluida", refreshHistory);
machineSelect.addEventListener("change", machineChanged);

// ---------------------------------------------------------------------------
// Painel da bomba + simulação
// ---------------------------------------------------------------------------
function clearPanel(message) {
  replay.sim = null;
  $("#pump-zone-actions").replaceChildren();
  $("#pump-all-alerts").textContent = "Todos os avisos →";
  $("#replay-moment").textContent = machineSelect.value
    ? "Preparando a simulação"
    : "Selecione uma bomba";
  $("#replay-sub").textContent = message;
  $("#health-status").textContent = message;
  for (const id of ["#replay-play", "#replay-end", "#replay-slider"])
    $(id).disabled = true;
  $("#health-score").innerHTML = "— <small>/ 100</small>";
  $("#health-score").className = "score";
  $("#score-label").textContent = "";
  $("#active-alerts").replaceChildren(el("p", "muted", "Nenhum aviso ativo."));
  $("#score-reasons").replaceChildren(el("li", "muted", "—"));
  $("#replay-jumps").replaceChildren();
  $("#daily-table").replaceChildren();
  $("#alert-list").replaceChildren();
  $("#alerts-table").replaceChildren();
  $("#evaluation-status").textContent = message;
  closeModal();
  $("#active-zones").textContent = "";
  window.pumpHealthAlerts = [];
  window.dispatchEvent(new CustomEvent("pump-health-updated", { detail: [] }));
}

async function loadSimulation(current) {
  const data = await getJson(
    "/api/simulacao?" + new URLSearchParams({ maquina: machineSelect.value }),
  );
  if (current !== loadNumber) return;
  replay.sim = data;
  const slider = $("#replay-slider");
  slider.max = Math.max(0, data.timeline.length - 1);
  slider.disabled = false;
  $("#replay-play").disabled = false;
  $("#replay-end").disabled = false;
  $("#health-formula").textContent = data.formula;
  replay.shown = new Set();
  showPeriod(data);
  renderJumps();
  renderAlertsTab();
  setIndex(0);
  $("#replay-sub").textContent = "Avance pelo histórico e acompanhe os avisos.";
}

function momentEnd(point) {
  return addMinutes(point.hora, 59);
}

function activeAlertsAt(instant) {
  return (replay.sim?.alertas || []).filter(
    (alert) =>
      alert.confirmado_em <= instant &&
      (!alert.encerrado_em || alert.encerrado_em > instant),
  );
}

function setIndex(index) {
  if (!replay.sim) return;
  const timeline = replay.sim.timeline;
  replay.index = Math.max(0, Math.min(timeline.length - 1, index));
  $("#replay-slider").value = replay.index;
  renderMoment();
}

function renderMoment() {
  const timeline = replay.sim.timeline;
  const point = timeline[replay.index];
  const instant = momentEnd(point);
  const scored = point;
  const score =
    point.operando &&
    typeof point.nota === "number" &&
    Number.isFinite(point.nota)
      ? Math.max(0, Math.min(100, point.nota))
      : null;
  const level = scoreLevel(score);
  const isEnd = replay.index === timeline.length - 1;
  $("#replay-moment").textContent =
    (isEnd ? "Fim do histórico · " : "Simulando · ") +
    new Date(point.hora).toLocaleDateString("pt-BR", {
      weekday: "short",
      day: "2-digit",
      month: "2-digit",
    }) +
    " · " +
    point.hora.slice(11, 13) +
    ":00–" +
    point.hora.slice(11, 13) +
    ":59";
  $("#replay-sub").textContent = point.operando
    ? "O sistema só conhece as leituras até este momento."
    : "Bomba desligada (ou sem leituras) nesta hora: nenhuma regra roda.";
  $("#health-score").innerHTML =
    (score === null
      ? "—"
      : score.toLocaleString("pt-BR", { maximumFractionDigits: 1 })) +
    " <small>/ 100</small>";
  $("#health-score").className = "score " + level.cls;
  $("#score-label").textContent =
    score === null ? "Sem avaliação nesta hora" : level.text;
  $("#score-label").className = "score-label " + level.cls;
  $("#health-status").textContent =
    score === null
      ? "Bomba parada ou sem dados suficientes nesta hora."
      : "Nota de saúde em pontos, de 0 a 100.";

  const active = activeAlertsAt(instant);
  renderActiveAlerts(active, instant);
  renderReasons(scored);
  window.pumpHealthAlerts = active;
  window.dispatchEvent(
    new CustomEvent("pump-health-updated", { detail: active }),
  );
  $("#active-zones").textContent = active.length
    ? active.map((a) => a.regra + " " + a.nome).join(" · ")
    : "Nenhuma região em alerta.";
  const zoneActions = $("#pump-zone-actions");
  zoneActions.replaceChildren();
  const names = {
    motor: "Motor",
    mancal: "Mancal",
    rotor: "Rotor / hidráulica",
    impulsor: "Impulsor / hidráulica",
  };
  for (const zone of [...new Set(active.map((a) => a.zona))]) {
    const chip = el("button", "zone-focus", "◎ " + (names[zone] || zone));
    chip.type = "button";
    chip.title = active
      .filter((a) => a.zona === zone)
      .map((a) => a.nome)
      .join(" · ");
    chip.addEventListener("click", () =>
      window.dispatchEvent(
        new CustomEvent("pump-zone-focus", { detail: zone }),
      ),
    );
    zoneActions.append(chip);
  }
  $("#pump-all-alerts").textContent =
    "Todos os avisos (" + replay.sim.alertas.length + ") →";
  scheduleProjection(instant, active);
}

function renderActiveAlerts(active, instant) {
  const box = $("#active-alerts");
  box.replaceChildren();
  if (!active.length) {
    box.append(el("p", "muted", "Nenhum aviso ativo neste momento."));
    return;
  }
  for (const alert of active) {
    const card = el("article", "alert-card");
    card.dataset.tipo = alert.tipo;
    const head = el("div", "alert-card-head");
    head.append(
      el("strong", "", alert.regra + " · " + alert.nome),
      el("span", "badge", "−" + alert.desconto + " pts"),
    );
    card.append(head);
    card.append(el("p", "alert-message", alert.mensagem));
    const facts = el("dl", "alert-facts");
    const add = (label, value) => {
      facts.append(el("dt", "", label), el("dd", "", value));
    };
    add(
      "Aviso confirmado",
      fmtTime(alert.confirmado_em) +
        " (condição desde " +
        fmtTime(alert.inicio_condicao) +
        ")",
    );
    add("Por quê", alert.valores);
    facts.append(
      el("dt", "", "Até o alarme"),
      el("dd", "projection", "calculando…"),
    );
    const detail = el("details", "alert-evidence");
    detail.append(el("summary", "", "Ver sinais e horários"), facts);
    card.append(detail);
    box.append(card);
  }
}

function renderReasons(point) {
  const list = $("#score-reasons");
  list.replaceChildren();
  const items = [
    ...point.regras.map((r) => ({
      text: r.id + " " + r.nome + " ativa",
      pts: r.desconto,
      rule: true,
    })),
    ...point.sinais.map((s) => ({
      text:
        s.sinal +
        ": média " +
        String(s.media).replace(".", ",") +
        " (normal " +
        String(s.normal).replace(".", ",") +
        " ± " +
        String(s.variacao).replace(".", ",") +
        ") — " +
        s.direcao +
        " do normal",
      pts: s.desconto,
    })),
  ];
  if (!items.length) {
    list.append(
      el(
        "li",
        "muted",
        point.nota === null
          ? "Sem nota nesta hora."
          : "Nada: todos os sinais dentro do normal e nenhuma regra ativa.",
      ),
    );
    return;
  }
  for (const item of items) {
    const li = el("li", item.rule ? "rule" : "");
    li.append(
      el("span", "pts", "−" + String(item.pts).replace(".", ",")),
      el("span", "", item.text),
    );
    list.append(li);
  }
}

function scheduleProjection(instant, active) {
  clearTimeout(replay.projectionTimer);
  const pending = active.filter(
    (a) => a.tipo === "mancal" || a.tipo === "rotor",
  );
  for (const card of document.querySelectorAll(".alert-card")) {
    if (!pending.some((a) => a.tipo === card.dataset.tipo)) {
      const target = card.querySelector(".projection");
      if (!target) continue;
      target.previousElementSibling.remove();
      target.remove();
    }
  }
  if (!pending.length) return;
  const request = ++replay.projectionRequest;
  replay.projectionTimer = setTimeout(
    async () => {
      try {
        const data = await getJson(
          "/api/saude?" +
            new URLSearchParams({ maquina: machineSelect.value, em: instant }),
        );
        if (request !== replay.projectionRequest) return;
        for (const item of data.descontos) {
          const card = document.querySelector(
            '.alert-card[data-tipo="' + item.tipo + '"] .projection',
          );
          if (!card) continue;
          card.textContent = item.projecao
            ? item.projecao.texto +
              " Hoje: " +
              item.projecao.sinal +
              " em " +
              item.projecao.valor_atual +
              " (limite " +
              item.projecao.limite +
              "), " +
              item.projecao.tendencia_por_dia +
              "."
            : "Poucos dados para estimar.";
          card.title = item.projecao?.nota || "";
        }
      } catch (error) {
        if (request === replay.projectionRequest) {
          for (const node of document.querySelectorAll(".projection"))
            node.textContent = "Não foi possível estimar.";
        }
      }
    },
    replay.timer ? 900 : 250,
  );
}

// Reprodução
function stopReplay() {
  clearInterval(replay.timer);
  replay.timer = null;
  $("#replay-play").textContent =
    replay.sim && replay.index > 0 ? "▶ Continuar" : "▶ Simular o mês";
}

function startReplay() {
  if (!replay.sim || replay.timer) return;
  if (replay.index >= replay.sim.timeline.length - 1) {
    replay.shown = new Set();
    setIndex(0);
  }
  $("#replay-play").textContent = "❚❚ Pausar";
  replay.timer = setInterval(() => {
    const timeline = replay.sim.timeline;
    const step = Math.max(1, Math.round(Number($("#replay-speed").value) / 10));
    if (replay.index >= timeline.length - 1) {
      stopReplay();
      return;
    }
    const from = momentEnd(timeline[replay.index]);
    const target = Math.min(timeline.length - 1, replay.index + step);
    const to = momentEnd(timeline[target]);
    // O próximo alerta ainda não mostrado dentro deste passo pausa a simulação.
    const next = replay.sim.alertas.find(
      (a) =>
        !replay.shown.has(a.id) &&
        a.confirmado_em > from &&
        a.confirmado_em <= to,
    );
    if (next) {
      stopReplay();
      setIndex(indexOfTime(next.confirmado_em));
      openModal(next);
      return;
    }
    setIndex(target);
  }, 100);
}

$("#replay-play").addEventListener("click", () => {
  if (!replay.sim) return;
  if (replay.timer) stopReplay();
  else startReplay();
});
$("#replay-end").addEventListener("click", () => {
  stopReplay();
  if (replay.sim) setIndex(replay.sim.timeline.length - 1);
});
$("#replay-slider").addEventListener("input", (event) => {
  stopReplay();
  const target = Number(event.target.value);
  if (target < replay.index) {
    // Voltar no tempo permite rever o aviso quando a simulação chegar nele outra vez.
    const instant = momentEnd(replay.sim.timeline[target]);
    for (const alert of replay.sim.alertas) {
      if (alert.confirmado_em > instant) replay.shown.delete(alert.id);
    }
  }
  setIndex(target);
});

function indexOfTime(iso) {
  const timeline = replay.sim.timeline;
  const hour = iso.slice(0, 13);
  const found = timeline.findIndex((point) => point.hora.slice(0, 13) === hour);
  if (found >= 0) return found;
  return timeline.findIndex((point) => point.hora > iso);
}

function renderJumps() {
  const box = $("#replay-jumps");
  box.replaceChildren();
  if (!replay.sim.alertas.length) {
    box.append(el("span", "muted small", "Nenhum aviso no histórico."));
    return;
  }
  box.append(el("span", "small muted", "Ir para o alerta:"));
  for (const alert of replay.sim.alertas) {
    const button = el(
      "button",
      "jump",
      alert.id + " · " + alert.nome + " · " + fmtTime(alert.confirmado_em),
    );
    button.type = "button";
    button.addEventListener("click", () => {
      stopReplay();
      setIndex(indexOfTime(alert.confirmado_em));
      openModal(alert);
    });
    box.append(button);
  }
}

async function loadDaily(current) {
  const data = await getJson(
    "/api/saude-historico?" +
      new URLSearchParams({ maquina: machineSelect.value }),
  );
  if (current !== loadNumber) return;
  showTable(
    $("#daily-table"),
    data.dias.map((day) => ({
      Dia: day.data.slice(8, 10) + "/" + day.data.slice(5, 7),
      "Nota média": String(day.nota).replace(".", ","),
      "Menor nota do dia": day.minima,
      "O que mais tirou pontos": day.regra_principal || "—",
      "Horas ligada": day.horas_ligada,
    })),
  );
}

// ---------------------------------------------------------------------------
// Aba Alertas e popup
// ---------------------------------------------------------------------------
function renderAlertsTab() {
  const list = $("#alert-list");
  list.replaceChildren();
  const alerts = replay.sim.alertas;
  $("#evaluation-status").textContent = alerts.length
    ? alerts.length +
      " possível(is) problema(s) encontrado(s) entre " +
      fmtTime(replay.sim.inicio) +
      " e " +
      fmtTime(replay.sim.fim) +
      "."
    : "Nenhum possível problema encontrado nas leituras.";
  alerts.forEach((alert, n) => {
    const card = el("article", "alert-card big");
    const head = el("div", "alert-card-head");
    head.append(
      el("strong", "", n + 1 + "º alerta · " + alert.regra + " " + alert.nome),
      el("span", "badge", fmtTime(alert.confirmado_em)),
    );
    card.append(head, el("p", "alert-message", alert.mensagem));
    const facts = el("dl", "alert-facts");
    facts.append(
      el("dt", "", "Começou a aparecer"),
      el("dd", "", fmtTime(alert.inicio_condicao)),
      el("dt", "", "Por quê"),
      el("dd", "", alert.valores),
      el("dt", "", "Situação"),
      el(
        "dd",
        "",
        alert.encerrado_em
          ? "normalizou em " + fmtTime(alert.encerrado_em)
          : "ainda ativo no fim dos dados",
      ),
    );
    const detail = el("details", "alert-evidence");
    detail.append(el("summary", "", "Ver sinais e horários"), facts);
    card.append(detail);
    // O cartão permanece no histórico e pode reabrir o aviso a qualquer momento.
    const go = el("button", "jump", "Rever aviso no painel");
    go.type = "button";
    go.addEventListener("click", () => {
      $("#tab-saude").click();
      setIndex(indexOfTime(alert.confirmado_em));
      openModal(alert);
    });
    card.append(go);
    list.append(card);
  });
  showTable(
    $("#alerts-table"),
    alerts.map((alert, n) => ({
      "#": n + 1,
      Quando: fmtTime(alert.confirmado_em),
      "Possível problema": alert.regra + " " + alert.nome,
      "O que fazer": alert.mensagem,
      "Sinais que causaram": alert.valores,
      "Normalizou em": alert.encerrado_em
        ? fmtTime(alert.encerrado_em)
        : "ainda ativo",
    })),
  );
}

let forecastRequest = 0;

function openModal(alert) {
  replay.shown.add(alert.id);
  const zoneNames = {
    motor: "Motor",
    mancal: "Mancal",
    rotor: "Rotor",
    impulsor: "Impulsor",
  };
  let snapshot = null;
  try {
    snapshot = window.pumpZoneSnapshot?.(alert.zona);
  } catch (error) {
    console.warn("Não foi possível capturar a região da bomba.", error);
  }
  const figure = $("#modal-pump");
  figure.hidden = !snapshot;
  if (snapshot) {
    const name = zoneNames[alert.zona] || alert.zona;
    $("#modal-pump-image").src = snapshot;
    $("#modal-pump-image").alt =
      "Modelo ilustrativo da bomba com a região " + name + " destacada em vermelho";
    $("#modal-pump-zone").textContent = name + " · região a inspecionar";
  }
  $("#modal-focus").hidden = !snapshot;
  $("#modal-focus").onclick = () => {
    closeModal();
    $("#tab-saude").click();
    window.dispatchEvent(new CustomEvent("pump-zone-focus", { detail: alert.zona }));
    $("#pump-viewer").scrollIntoView({ behavior: "smooth", block: "center" });
  };
  $("#modal-title").textContent = alert.regra + " · " + alert.nome;
  $("#modal-when").textContent =
    "Sinal começou em " + fmtTime(alert.inicio_condicao) +
    " · aviso emitido em " + fmtTime(alert.confirmado_em);
  const request = ++forecastRequest;
  const forecast = $("#modal-forecast");
  forecast.textContent = "Calculando a tendência até o limite…";
  getJson(
    "/api/saude?" + new URLSearchParams({
      maquina: machineSelect.value,
      em: alert.confirmado_em,
    }),
  ).then((data) => {
    if (request !== forecastRequest) return;
    const projection = data.avisos_ativos?.find(
      (item) => item.tipo === alert.tipo,
    )?.projecao;
    forecast.textContent = projection
      ? "Estimativa até o limite: " + projection.texto
      : "Ainda não há estimativa confiável de quando o limite será atingido.";
  }).catch(() => {
    if (request === forecastRequest)
      forecast.textContent = "Não foi possível calcular a estimativa agora.";
  });
  $("#modal-message").textContent = alert.mensagem;
  const facts = $("#modal-facts");
  facts.replaceChildren(
    el("dt", "", "Por quê"),
    el("dd", "", alert.valores),
    el("dt", "", "Sinais"),
    el("dd", "", alert.sinais),
  );
  const remaining = replay.sim.alertas.some(
    (a) => !replay.shown.has(a.id) && a.confirmado_em > alert.confirmado_em,
  );
  $("#modal-next").textContent = remaining
    ? "Continuar até o próximo ▶"
    : "Continuar simulação ▶";
  $("#alert-modal").hidden = false;
  $("#modal-next").focus();
}

function closeModal() {
  forecastRequest += 1;
  $("#alert-modal").hidden = true;
}

$("#modal-close").addEventListener("click", closeModal);
$("#modal-next").addEventListener("click", () => {
  closeModal();
  if (replay.index >= replay.sim.timeline.length - 1) return;
  startReplay();
});
$("#alert-modal").addEventListener("click", (event) => {
  if (event.target.id === "alert-modal") closeModal();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("#alert-modal").hidden) closeModal();
});

// ---------------------------------------------------------------------------
// Período normal escolhido pelo usuário
// ---------------------------------------------------------------------------
const brDate = (iso) => (iso ? iso.split("-").reverse().join("/") : "—");

function showPeriod(data) {
  const ref = data.referencia;
  const range = data.dados_disponiveis;
  for (const id of [
    "#period-start",
    "#period-end",
    "#baseline-start",
    "#baseline-end",
  ]) {
    $(id).min = range.inicio;
    $(id).max = range.fim;
  }
  $("#period-start").value = $("#baseline-start").value = ref.inicio;
  $("#period-end").value = $("#baseline-end").value = ref.fim;
  const status = $("#period-status");
  status.className = "small muted";
  status.textContent =
    "Em uso: " +
    brDate(ref.inicio) +
    " a " +
    brDate(ref.fim) +
    (ref.padrao ? " (padrão: primeiros dias)" : " (escolhido)") +
    " · " +
    ref.leituras.toLocaleString("pt-BR") +
    " leituras com a bomba ligada. Os alertas só começam depois desse período.";
}

async function applyPeriod(body, statusTarget) {
  const machine = machineSelect.value;
  if (!machine) return;
  const status = statusTarget || $("#period-status");
  status.className = "small muted";
  status.textContent = "Recalculando com o novo período normal…";
  try {
    const response = await fetch("/api/referencia", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ maquina: machine, ...body }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    const current = ++loadNumber;
    stopReplay();
    clearPanel("Recalculando as regras com o novo período normal…");
    await loadSimulation(current);
    if (current !== loadNumber) return;
    await Promise.all([loadDaily(current), loadBaseline()]);
  } catch (error) {
    status.className = "small error";
    status.textContent = error.message;
  }
}

$("#period-form").addEventListener("submit", (event) => {
  event.preventDefault();
  applyPeriod({
    inicio: $("#period-start").value,
    fim: $("#period-end").value,
  });
});
$("#period-default").addEventListener("click", () =>
  applyPeriod({ padrao: true }),
);
$("#use-baseline").addEventListener("click", () =>
  applyPeriod(
    { inicio: $("#baseline-start").value, fim: $("#baseline-end").value },
    $("#baseline-status"),
  ),
);

// ---------------------------------------------------------------------------
// Regras e normal
// ---------------------------------------------------------------------------
let rulesLoaded = false;
async function loadRules() {
  if (rulesLoaded) return;
  try {
    const data = await getJson("/api/regras");
    showTable(
      $("#rules-table"),
      data.regras.map((rule) => ({
        "#": rule.id,
        Nome: rule.nome,
        "Sinais usados": rule.sinais,
        "Condição (SE …)": rule.condicao,
        Janela: rule.janela,
        Persistência: rule.persistencia,
        Desconto: rule.desconto,
        "Mensagem para quem opera": rule.mensagem,
        "Quando apaga": rule.apaga,
      })),
    );
    for (const cell of $("#rules-table").querySelectorAll("td"))
      cell.classList.add("wrap");
    rulesLoaded = true;
  } catch (error) {
    $("#rules-table").replaceChildren();
  }
}

async function loadBaseline() {
  const machine = machineSelect.value;
  const status = $("#baseline-status");
  status.className = "muted";
  if (!machine) {
    status.textContent = "Selecione uma bomba no cabeçalho.";
    return;
  }
  const params = new URLSearchParams({ maquina: machine });
  if ($("#baseline-start").value)
    params.set("inicio", $("#baseline-start").value);
  if ($("#baseline-end").value) params.set("fim", $("#baseline-end").value);
  const fmt = (v, d = 2) =>
    v === null || v === undefined ? "—" : v.toFixed(d).replace(".", ",");
  try {
    const data = await getJson("/api/referencia?" + params);
    showTable(
      $("#baseline-table"),
      data.sinais.map((s) => ({
        Sinal: s.nome + " (" + s.unidade + ")",
        Média: fmt(s.media),
        Mínimo: fmt(s.minimo),
        Máximo: fmt(s.maximo),
        "Quanto varia no normal":
          s.variacao === null ? "—" : "± " + fmt(s.variacao),
        "Peso (0 a 10)": s.peso ?? "—",
        "Por que esse peso": s.motivo_peso,
      })),
    );
    for (const cell of $("#baseline-table").querySelectorAll("td:last-child"))
      cell.classList.add("wrap");
    status.textContent = data.e_o_periodo_em_uso
      ? ""
      : 'Prévia de ' + brDate(data.inicio) + ' a ' + brDate(data.fim) +
        '. Clique em "Usar como normal" para aplicar este período.';
    $("#baseline-notes").textContent = [
      data.aviso,
      data.explicacao_variacao,
      data.explicacao_pesos,
      data.regras_usam,
    ]
      .filter(Boolean)
      .join(" ");
  } catch (error) {
    status.className = "error";
    status.textContent = error.message;
    $("#baseline-table").replaceChildren();
  }
}
$("#calculate-baseline").addEventListener("click", loadBaseline);

loadRules();
refreshHistory();

$("#pump-all-alerts").addEventListener("click", () => {
  stopReplay();
  $("#tab-avisos").click();
});
