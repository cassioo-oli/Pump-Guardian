// Envia o arquivo à API e monta a prévia com as leituras devolvidas pelo servidor.
const form = document.querySelector("#upload-form");
const fileInput = document.querySelector("#file");
const statusText = document.querySelector("#status");
const section = document.querySelector("#preview-section");
const button = form.querySelector("button");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = fileInput.files[0];
  if (!file) return;
  section.hidden = true;
  const format = file.name.split(".").pop().toLowerCase();
  if (
    !["csv", "xlsx"].includes(format) ||
    !file.size ||
    file.size > 25 * 1024 ** 2
  ) {
    statusText.textContent = "Escolha um CSV ou XLSX com conteúdo e até 25 MB.";
    return;
  }
  button.disabled = fileInput.disabled = true;
  statusText.textContent = "Enviando e conferindo as leituras…";
  try {
    const response = await fetch("/api/importar", {
      method: "POST",
      headers: {
        "X-Formato": format,
        "X-Nome-Arquivo": encodeURIComponent(file.name),
      },
      body: file,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    const table = section.querySelector("table");
    table.replaceChildren();
    const head = table.createTHead().insertRow();
    for (const title of data.headers) {
      const cell = document.createElement("th");
      cell.scope = "col";
      cell.textContent = title;
      head.append(cell);
    }
    const body = table.createTBody();
    for (const record of data.rows) {
      const row = body.insertRow();
      for (const value of record) row.insertCell().textContent = value ?? "—";
    }
    document.querySelector("#summary").textContent =
      data.machines.join(", ") +
      " · Primeiras " +
      data.rows.length +
      " de " +
      data.count.toLocaleString("pt-BR") +
      " leituras · " +
      data.headers.length +
      " colunas";
    section.hidden = false;
    statusText.textContent =
      file.name +
      " — " +
      data.novas.toLocaleString("pt-BR") +
      " leituras salvas, " +
      data.repetidas.toLocaleString("pt-BR") +
      " repetidas e " +
      data.ausentes +
      " campos de sensor vazios.";
    window.dispatchEvent(new Event("importacao-concluida"));
  } catch (error) {
    statusText.textContent =
      error instanceof TypeError
        ? "Falha ao conectar ao servidor."
        : error.message;
  } finally {
    button.disabled = fileInput.disabled = false;
  }
});

// As abas e os atalhos usam o mesmo painel ativo, inclusive pelo teclado.
const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
for (const [index, tab] of tabs.entries()) {
  tab.tabIndex = tab.getAttribute("aria-selected") === "true" ? 0 : -1;
  tab.addEventListener("click", () => activatePanel(tab.dataset.panel));
  tab.addEventListener("keydown", (event) => {
    const positions = {
      ArrowRight: (index + 1) % tabs.length,
      ArrowLeft: (index - 1 + tabs.length) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    };
    if (!Object.hasOwn(positions, event.key)) return;
    event.preventDefault();
    const next = tabs[positions[event.key]];
    next.focus();
    next.click();
  });
}
for (const shortcut of document.querySelectorAll("[data-go]")) {
  shortcut.addEventListener("click", (event) => {
    event.preventDefault();
    activatePanel(shortcut.dataset.go);
    tabs
      .find((tab) => tab.dataset.panel === shortcut.dataset.go)
      ?.focus({ preventScroll: true });
  });
}

function activatePanel(panelId) {
  for (const panel of document.querySelectorAll(".panel")) {
    panel.hidden = panel.id !== panelId;
    panel.classList.toggle("active", panel.id === panelId);
  }
  for (const tab of document.querySelectorAll(".tab")) {
    const selected = tab.dataset.panel === panelId;
    tab.classList.toggle("active", selected);
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
  }
  window.scrollTo({
    top: 0,
    behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ? "auto"
      : "smooth",
  });
}
