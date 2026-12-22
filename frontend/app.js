const charts = {};

const QUALITY_LABELS = {
  real_quota: "Cota Real",
  budget_limit: "Orçamento Financeiro",
  api_credits: "Créditos de API",
  token_estimate: "Estimativa de Tokens",
  request_limit: "Limite de Requisições",
  unknown: "Qualidade Desconhecida",
};

const RISK_LABELS = {
  critical: "Crítico",
  high: "Alto",
  moderate: "Moderado",
  low: "Baixo",
  unknown: "Indeterminado",
};

const CONFIDENCE_LABELS = {
  high: "Alta",
  medium: "Média",
  low: "Baixa",
};

const WEEKDAYS = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"];

function fmtDate(iso) {
  if (!iso) return "--";
  return new Date(iso).toLocaleString("pt-BR");
}

function fmtHours(h) {
  if (h === null || h === undefined) return "--";
  if (h < 1) return `${Math.round(h * 60)} min`;
  return `${h.toFixed(1)} h`;
}

function riskColor(risk) {
  return {
    critical: "#ef4444",
    high: "#f97316",
    moderate: "#eab308",
    low: "#22c55e",
    unknown: "#64748b",
  }[risk] || "#64748b";
}

function shortLabel(item) {
  const rawName = item.account_name || item.account_identifier || "";
  const isUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(rawName);
  const name = isUuid ? `...${rawName.slice(-6)}` : rawName.length > 18 ? `${rawName.slice(0, 16)}…` : rawName;
  return `${item.provider}:${name}`;
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, { credentials: "same-origin", cache: "no-store", ...options });
  if (resp.status === 401) {
    document.getElementById("auth-banner").classList.remove("hidden");
    throw new Error("Unauthorized");
  }
  document.getElementById("auth-banner").classList.add("hidden");
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  return resp.json();
}

function renderOverview(data) {
  document.getElementById("kpi-providers").textContent = data.providers_count;
  document.getElementById("kpi-accounts").textContent = data.accounts_count;
  document.getElementById("kpi-critical").textContent = data.critical_quotas_count;
  document.getElementById("kpi-risk").textContent = data.at_risk_quotas_count;
  document.getElementById("last-updated").textContent = `Atualizado: ${fmtDate(data.last_updated_at)}`;

  const list = document.getElementById("upcoming-resets");
  if (!data.upcoming_resets.length) {
    list.innerHTML = '<li class="muted">Sem dados de renovação disponíveis</li>';
    return;
  }
  list.innerHTML = data.upcoming_resets
    .map((r) => `<li><strong>${r.account_name}</strong> (${r.quota_type}): ${fmtDate(r.reset_at)}</li>`)
    .join("");
}

function renderCards(cards) {
  const grid = document.getElementById("cards-grid");
  if (!cards.length) {
    grid.innerHTML = '<div class="panel muted">Nenhuma cota coletada ainda. Verifique a conexão e o token do OmniRoute.</div>';
    return;
  }

  grid.innerHTML = cards
    .map((c) => {
      const used = c.used_percent !== null ? c.used_percent : 0;
      const rem = c.remaining_percent !== null ? `${c.remaining_percent.toFixed(1)}%` : "--";
      const usedTxt =
        c.used_percent !== null
          ? `${c.used_percent.toFixed(1)}%`
          : c.used_amount !== null
          ? `${Math.round(c.used_amount).toLocaleString("pt-BR")} unid.`
          : "--";
      const rateTxt = c.consumption_rate_per_hour !== null ? `${c.consumption_rate_per_hour.toFixed(2)}%/h` : "--";
      const qLabel = QUALITY_LABELS[c.data_quality] || c.data_quality;
      const rLabel = RISK_LABELS[c.risk_level] || c.risk_level;
      const confLabel = CONFIDENCE_LABELS[c.confidence_level] || c.confidence_level;
      const resetNote =
        c.will_reset_before_exhaustion === true
          ? "Renova antes do esgotamento"
          : c.will_reset_before_exhaustion === false
          ? "Pode esgotar antes da renovação"
          : "--";

      return `
        <article class="quota-card">
          <div class="card-top">
            <div>
              <div class="card-title">${c.provider.toUpperCase()} · ${c.account_name}</div>
              <div class="card-sub">Janela: ${c.quota_type} · Fonte: ${c.data_source}</div>
            </div>
            <span class="badge badge-${c.risk_level}">${rLabel}</span>
          </div>
          <div>
            <span class="badge badge-quality">${qLabel}</span>
            <span class="badge badge-neutral">Confiança: ${confLabel}</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill" style="width:${Math.min(100, used)}%; background:${riskColor(c.risk_level)}"></div>
          </div>
          <div class="card-metrics">
            <div><span>Utilizado / Restante</span>${usedTxt} / ${rem}</div>
            <div><span>Velocidade</span>${rateTxt}</div>
            <div><span>Esgotamento Est.</span>${fmtHours(c.estimated_hours_remaining)}</div>
            <div><span>Cenário (Otim./Pess.)</span>${fmtHours(c.optimistic_hours_remaining)} / ${fmtHours(c.pessimistic_hours_remaining)}</div>
            <div><span>Próxima Renovação</span>${fmtDate(c.reset_at)}</div>
            <div><span>Avaliação vs Reset</span>${resetNote}</div>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderRiskRanking(items) {
  const tbody = document.getElementById("risk-ranking-body");
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="muted">Sem previsões disponíveis</td></tr>';
    return;
  }
  tbody.innerHTML = items
    .map((p) => {
      const prob = p.exhaustion_probability_before_reset !== null
        ? `${Math.round(p.exhaustion_probability_before_reset * 100)}%`
        : "--";
      return `
        <tr>
          <td>${p.provider} · ${p.account_name}</td>
          <td>${p.quota_type}</td>
          <td><span class="badge badge-${p.risk_level}">${RISK_LABELS[p.risk_level] || p.risk_level}</span></td>
          <td>${fmtHours(p.estimated_hours_remaining)}</td>
          <td>${prob}</td>
        </tr>
      `;
    })
    .join("");
}

function renderRecommendations(recs) {
  const ul = document.getElementById("recommendations-list");
  if (!recs.length) {
    ul.innerHTML = '<li class="muted">Nenhuma recomendação no momento.</li>';
    return;
  }
  ul.innerHTML = recs
    .map((r) => `<li class="rec-item rec-${r.severity}">${r.message}</li>`)
    .join("");
}

function renderLogs(logs) {
  const tbody = document.getElementById("collection-logs-body");
  if (!logs.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="muted">Sem logs registrados</td></tr>';
    return;
  }
  tbody.innerHTML = logs
    .map(
      (l) => `
      <tr>
        <td>${l.endpoint}</td>
        <td><span class="badge badge-${l.status === "success" ? "low" : "moderate"}">${l.status}</span></td>
        <td>${l.execution_time.toFixed(3)}</td>
        <td>${l.error_message || "OK"}</td>
        <td>${fmtDate(l.created_at)}</td>
      </tr>
    `
    )
    .join("");
}

function upsertChart(id, config) {
  const ctx = document.getElementById(id);
  if (charts[id]) {
    charts[id].destroy();
  }
  charts[id] = new Chart(ctx, config);
}

function renderCharts(evolution, comparison, temporal, accuracy) {
  const palette = ["#4f8cff", "#22c55e", "#f97316", "#eab308", "#a855f7", "#ec4899"];

  const hasPercent = comparison.items.some(
    (i) => i.used_percent !== null && i.used_percent !== undefined && i.used_percent > 0
  );
  const evoHasPercent = evolution.series.some((s) =>
    s.points.some((p) => p.used_percent !== null && p.used_percent !== undefined && p.used_percent > 0)
  );

  // Build unified category labels for Chart.js line chart (avoids {x: string} parsing issues in Chart.js 4)
  const allTimestamps = Array.from(
    new Set(evolution.series.flatMap((s) => s.points.map((p) => p.t)))
  ).sort();
  const evoLabels = allTimestamps.map((t) => new Date(t).toLocaleTimeString("pt-BR"));

  upsertChart("chart-evolution", {
    type: "line",
    data: {
      labels: evoLabels,
      datasets: evolution.series.map((s, idx) => {
        const byTs = new Map(
          s.points.map((p) => [p.t, evoHasPercent ? (p.used_percent ?? 0) : (p.used_amount ?? 0)])
        );
        return {
          label: s.label.length > 28 ? `${s.label.slice(0, 26)}…` : s.label,
          data: allTimestamps.map((t) => (byTs.has(t) ? byTs.get(t) : null)),
          borderColor: palette[idx % palette.length],
          spanGaps: true,
          tension: 0.25,
        };
      }),
    },
    options: {
      responsive: true,
      scales: evoHasPercent ? { y: { min: 0, max: 100 } } : { y: { beginAtZero: true } },
    },
  });

  upsertChart("chart-comparison", {
    type: "bar",
    data: {
      labels: comparison.items.map((i) => shortLabel(i)),
      datasets: hasPercent
        ? [
            {
              label: "Utilizado (%)",
              data: comparison.items.map((i) => i.used_percent ?? 0),
              backgroundColor: "#4f8cff",
            },
            {
              label: "Restante (%)",
              data: comparison.items.map((i) => i.remaining_percent ?? 0),
              backgroundColor: "#22c55e",
            },
          ]
        : [
            {
              label: "Consumo Acumulado (unid./tokens)",
              data: comparison.items.map((i) => i.used_amount ?? 0),
              backgroundColor: "#4f8cff",
            },
          ],
    },
    options: {
      responsive: true,
      scales: hasPercent ? { y: { min: 0, max: 100 } } : {},
    },
  });

  upsertChart("chart-hourly", {
    type: "bar",
    data: {
      labels: temporal.hourly.map((h) => `${h.hour}h`),
      datasets: [
        {
          label: "Consumo médio (%/h)",
          data: temporal.hourly.map((h) => h.rate_per_hour),
          backgroundColor: "#a855f7",
        },
      ],
    },
    options: { responsive: true },
  });

  upsertChart("chart-weekday", {
    type: "bar",
    data: {
      labels: temporal.weekday.map((w) => WEEKDAYS[w.weekday] || w.weekday),
      datasets: [
        {
          label: "Consumo médio (%/h)",
          data: temporal.weekday.map((w) => w.rate_per_hour),
          backgroundColor: "#eab308",
        },
      ],
    },
    options: { responsive: true },
  });

  upsertChart("chart-exhaustion", {
    type: "bar",
    data: {
      labels: comparison.items.map((i) => shortLabel(i)),
      datasets: [
        {
          label: "Horas estimadas até esgotamento",
          data: comparison.items.map((i) => i.estimated_hours_remaining ?? 0),
          backgroundColor: "#f97316",
        },
      ],
    },
    options: { responsive: true },
  });

  upsertChart("chart-accuracy", {
    type: "line",
    data: {
      labels: accuracy.items.map((a) => new Date(a.evaluated_at).toLocaleTimeString("pt-BR")),
      datasets: [
        {
          label: "Previsto (%)",
          data: accuracy.items.map((a) => a.predicted_consumption ?? 0),
          borderColor: "#4f8cff",
        },
        {
          label: "Observado (%)",
          data: accuracy.items.map((a) => a.observed_consumption ?? 0),
          borderColor: "#22c55e",
        },
      ],
    },
    options: { responsive: true },
  });
}

async function loadAll() {
  try {
    const [overview, cards, ranking, recs, evolution, comparison, temporal, accuracy, logs] =
      await Promise.all([
        apiFetch("/api/overview"),
        apiFetch("/api/cards"),
        apiFetch("/api/risk-ranking"),
        apiFetch("/api/recommendations"),
        apiFetch("/api/charts/evolution"),
        apiFetch("/api/charts/comparison"),
        apiFetch("/api/charts/temporal"),
        apiFetch("/api/charts/accuracy"),
        apiFetch("/api/collection-logs"),
      ]);

    renderOverview(overview);
    renderCards(cards);
    renderRiskRanking(ranking);
    renderRecommendations(recs);
    renderCharts(evolution, comparison, temporal, accuracy);
    renderLogs(logs);
  } catch (err) {
    console.error("Failed to load dashboard data:", err);
  }
}

document.getElementById("btn-refresh").addEventListener("click", async () => {
  const btn = document.getElementById("btn-refresh");
  btn.disabled = true;
  btn.textContent = "Coletando...";
  try {
    await apiFetch("/api/admin/collect", { method: "POST" });
    await loadAll();
    btn.textContent = "Atualizado!";
    setTimeout(() => {
      btn.textContent = "Atualizar Agora";
    }, 1500);
  } catch (err) {
    console.error("Erro ao coletar:", err);
    btn.textContent = "Erro na coleta";
    setTimeout(() => {
      btn.textContent = "Atualizar Agora";
    }, 2500);
  } finally {
    btn.disabled = false;
  }
});

document.getElementById("btn-login").addEventListener("click", () => {
  loadAll();
});

loadAll();
setInterval(loadAll, 60000);
