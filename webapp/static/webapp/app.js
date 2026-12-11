let activeJobId = null;
let pollTimer = null;
let currentFilename = "script_manual.sql";

document.addEventListener("DOMContentLoaded", () => {
  const fileInput = document.getElementById("sqlFileInput");
  const sqlEditor = document.getElementById("sqlEditor");
  const fileBadge = document.getElementById("loadedFileName");
  const exampleSelect = document.getElementById("exampleSelect");
  const rangeInput = document.getElementById("recordsRange");
  const numInput = document.getElementById("recordsNumber");
  const runBtn = document.getElementById("runPipelineBtn");
  const refreshHealthBtn = document.getElementById("refreshHealthBtn");

  // Sincronizar control numérico y slider (validación 1..50)
  rangeInput.addEventListener("input", () => {
    numInput.value = rangeInput.value;
  });
  numInput.addEventListener("change", () => {
    let val = parseInt(numInput.value || "5", 10);
    if (isNaN(val) || val < 1) val = 1;
    if (val > 50) val = 50;
    numInput.value = val;
    rangeInput.value = val;
  });

  // Carga de archivo local .sql y previsualización inmediata
  fileInput.addEventListener("change", (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    currentFilename = file.name;
    fileBadge.textContent = `Archivo: ${file.name}`;
    const reader = new FileReader();
    reader.onload = (e) => {
      sqlEditor.value = e.target.result;
    };
    reader.readAsText(file, "UTF-8");
  });

  // Carga rápida desde ejemplos_sql/
  exampleSelect.addEventListener("change", async () => {
    const fname = exampleSelect.value;
    if (!fname) return;
    try {
      const res = await fetch(`/api/examples/${encodeURIComponent(fname)}/`);
      const data = await res.json();
      if (data.sql_content) {
        currentFilename = data.filename;
        fileBadge.textContent = `Ejemplo: ${data.filename}`;
        sqlEditor.value = data.sql_content;
      }
    } catch (err) {
      alert("No se pudo cargar el script de ejemplo: " + err);
    }
  });

  // Pestañas del visor de auditoría
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById(btn.dataset.target).classList.add("active");
    });
  });

  refreshHealthBtn.addEventListener("click", checkHealth);
  runBtn.addEventListener("click", startPipeline);

  checkHealth();

  const urlParams = new URLSearchParams(window.location.search);
  const preloadedJob = urlParams.get("job");
  const preloadedEx = urlParams.get("example");
  if (preloadedEx) {
    exampleSelect.value = preloadedEx;
    exampleSelect.dispatchEvent(new Event("change"));
  }
  if (preloadedJob) {
    activeJobId = preloadedJob;
    pollJobStatus();
  }
});

async function checkHealth() {
  try {
    const res = await fetch("/api/health/");
    const data = await res.json();
    if (!data.services) return;
    for (const [svc, info] of Object.entries(data.services)) {
      const dot = document.getElementById(`dot-${svc}`);
      const pill = document.getElementById(`pill-${svc}`);
      if (dot) {
        dot.className = "dot " + (info.ok ? "ok" : "err");
      }
      if (pill) {
        pill.title = info.detail || "";
      }
    }
  } catch (e) {
    console.error("Error verificando contenedores:", e);
  }
}

async function startPipeline() {
  const sqlContent = document.getElementById("sqlEditor").value.trim();
  const recordsPerTable = parseInt(document.getElementById("recordsNumber").value, 10);
  const errBox = document.getElementById("globalErrorBox");
  errBox.style.display = "none";

  if (!sqlContent) {
    errBox.textContent = "Por favor carga un archivo .sql o pega un script SQL antes de ejecutar.";
    errBox.style.display = "block";
    return;
  }
  if (isNaN(recordsPerTable) || recordsPerTable < 1 || recordsPerTable > 50) {
    errBox.textContent = "El número de registros por tabla debe estar entre 1 y 50.";
    errBox.style.display = "block";
    return;
  }

  const runBtn = document.getElementById("runPipelineBtn");
  runBtn.disabled = true;
  runBtn.textContent = "Ejecutando Flujo Multi-Agente...";

  resetUIProgress();

  try {
    const res = await fetch("/api/run/", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sql_content: sqlContent,
        records_per_table: recordsPerTable,
        filename: currentFilename,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || "Error al iniciar flujo");
    }
    activeJobId = data.job_id;
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(pollJobStatus, 850);
  } catch (err) {
    errBox.textContent = err.message;
    errBox.style.display = "block";
    runBtn.disabled = false;
    runBtn.textContent = "Ejecutar Flujo Políglota Completo";
  }
}

function resetUIProgress() {
  document.getElementById("progressBarFill").style.width = "2%";
  document.getElementById("progressPctLabel").textContent = "2%";
  document.getElementById("consoleLogs").innerHTML = "";
  document.querySelectorAll(".stage-chip").forEach((el) => {
    el.className = "stage-chip";
    const st = el.querySelector(".stage-state");
    if (st) st.textContent = "Pendiente";
  });
}

async function pollJobStatus() {
  if (!activeJobId) return;
  try {
    const res = await fetch(`/api/jobs/${activeJobId}/`);
    const job = await res.json();
    if (!res.ok) return;

    updateProgressAndLogs(job);
    renderAuditResults(job);

    if (job.status === "completed" || job.status === "failed") {
      clearInterval(pollTimer);
      pollTimer = null;
      const runBtn = document.getElementById("runPipelineBtn");
      runBtn.disabled = false;
      runBtn.textContent = "Ejecutar Flujo Políglota Completo";

      if (job.status === "failed") {
        const errBox = document.getElementById("globalErrorBox");
        errBox.textContent = "El flujo se detuvo por un error: " + (job.error || "Revisa la consola de eventos.");
        errBox.style.display = "block";
      }
    }
  } catch (e) {
    console.error("Error consultando estado:", e);
  }
}

function updateProgressAndLogs(job) {
  const pct = job.progress_pct || 0;
  document.getElementById("progressBarFill").style.width = `${pct}%`;
  document.getElementById("progressPctLabel").textContent = `${pct}%`;

  const statusLabels = {
    pending: "Pendiente",
    running: "En curso...",
    completed: "OK",
    failed: "Error",
  };

  for (const [sid, sinfo] of Object.entries(job.stages || {})) {
    const chip = document.getElementById(`chip-${sid}`);
    if (chip) {
      chip.className = `stage-chip ${sinfo.status}`;
      const st = chip.querySelector(".stage-state");
      if (st) st.textContent = statusLabels[sinfo.status] || sinfo.status;
    }
  }

  const consoleBox = document.getElementById("consoleLogs");
  consoleBox.innerHTML = (job.logs || [])
    .map((l) => {
      const isErr = l.message.startsWith("ERROR:");
      return `<div class="log-entry">
        <span class="log-time">[${escapeHtml(l.time)}]</span>
        <span class="log-stage">[${escapeHtml(l.stage.toUpperCase())}]</span>
        <span class="${isErr ? "log-err" : ""}">${escapeHtml(l.message)}</span>
      </div>`;
    })
    .join("");
  consoleBox.scrollTop = consoleBox.scrollHeight;
}

function renderAuditResults(job) {
  const r = job.results || {};
  if (r.stage1) renderStage1(r.stage1, job.job_id);
  if (r.stage2) renderStage2And3(r.stage2, r.stage3);
  if (r.stage4) renderStage4(r.stage4);
  if (r.stage5) renderStage5(r.stage5);
  if (r.stage6) renderStage6(r.stage6);
}

function renderStage1(s1, jobId) {
  const det = s1.detection;
  const container = document.getElementById("pane-sql-content");
  const patternsRows = (det.matched_patterns || [])
    .map(
      (p) => `<tr>
        <td><span class="badge ${p.engine === "mysql" ? "badge-mysql" : "badge-pg"}">${p.engine.toUpperCase()}</span></td>
        <td>${escapeHtml(p.pattern)}</td>
        <td>${p.occurrences}</td>
        <td><strong>+${p.points}</strong> (base ${p.weight})</td>
        <td><code>${escapeHtml((p.samples || []).join(", "))}</code></td>
      </tr>`
    )
    .join("");

  const iterRows = (s1.iterations || [])
    .map(
      (it) => `<tr>
        <td>#${it.attempt}</td>
        <td>${it.static_valid ? "✅ Válido" : "❌ " + escapeHtml((it.static_errors || []).join(" | "))}</td>
        <td>${it.docker_rollback_valid ? "✅ ROLLBACK exitoso" : "❌ " + escapeHtml(it.docker_error || "")}</td>
        <td>${escapeHtml(it.action)}</td>
      </tr>`
    )
    .join("");

  container.innerHTML = `
    <div class="metrics-row">
      <div class="metric-card">
        <div class="metric-label">Dialecto Detectado</div>
        <div class="metric-value">${escapeHtml(det.display_name)}</div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Puntaje MySQL vs PostgreSQL</div>
        <div class="metric-value">${det.mysql_score} pts / ${det.postgresql_score} pts</div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Confianza Ponderal</div>
        <div class="metric-value">${det.confidence_pct}%</div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Intentos de Validación</div>
        <div class="metric-value">${s1.attempts_used} ${s1.was_modified ? "(Autocorregido)" : "(Original limpio)"}</div>
      </div>
    </div>

    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
      <h4 style="margin:0.4rem 0;">Patrones Léxicos Evaluados (sin comentarios ni literales)</h4>
      <a class="btn-secondary" style="text-decoration:none; color:#38bdf8; border-color:#38bdf8;"
         href="/api/jobs/${jobId}/download-sql/">⬇ Descargar SQL Corregido (.sql)</a>
    </div>
    <table class="audit-table">
      <thead><tr><th>Motor</th><th>Patrón Detectado</th><th>Apariciones</th><th>Puntaje</th><th>Muestras</th></tr></thead>
      <tbody>${patternsRows || "<tr><td colspan='5'>SQL estándar sin patrones específicos (desempate sqlglot).</td></tr>"}</tbody>
    </table>

    <h4 style="margin:1.1rem 0 0.4rem;">Bitácora de Validación Estática (sqlglot) y Transaccional (Docker ROLLBACK)</h4>
    <table class="audit-table">
      <thead><tr><th>Intento</th><th>sqlglot Estático</th><th>Ejecución Docker con ROLLBACK</th><th>Acción del Agente</th></tr></thead>
      <tbody>${iterRows}</tbody>
    </table>

    <div class="diff-grid">
      <div>
        <h4 style="margin:0.4rem 0;">Script SQL Original</h4>
        <pre class="code-view">${escapeHtml(s1.original_sql)}</pre>
      </div>
      <div>
        <h4 style="margin:0.4rem 0; color:#10b981;">Script SQL Validado / Corregido por Gemini</h4>
        <pre class="code-view">${escapeHtml(s1.corrected_sql)}</pre>
      </div>
    </div>
  `;
}

function renderStage2And3(s2, s3) {
  const schema = s2.schema;
  const container = document.getElementById("pane-relational-content");

  const routines = schema.routines || [];
  const routinesHtml = routines.length
    ? `<div class="justification-box" style="margin-bottom:0.9rem;">
         <strong>Procedimientos / Funciones Almacenadas en <code>information_schema.routines</code> (${routines.length}):</strong>
         ${routines.map((r) => `<span class="badge badge-mysql" style="margin-left:0.4rem;">${escapeHtml(r.type)}: ${escapeHtml(r.name)}</span>`).join("")}
       </div>`
    : "";

  const tablesHtml = Object.values(schema.tables || {})
    .map((t) => {
      const cols = t.columns
        .map((c) => {
          const pk = c.is_primary_key ? '<span class="badge badge-pk">PK</span> ' : "";
          const fkMatch = (t.foreign_keys || []).find((f) => f.source_column === c.name);
          const fk = fkMatch
            ? `<span class="badge badge-fk">FK → ${escapeHtml(fkMatch.target_table)}.${escapeHtml(fkMatch.target_column)}</span> `
            : "";
          return `<li>${pk}${fk}<strong>${escapeHtml(c.name)}</strong> <span style="color:#94a3b8;">(${escapeHtml(c.raw_type)}${c.is_nullable ? "" : ", NOT NULL"})</span></li>`;
        })
        .join("");
      return `<div class="metric-card">
        <div style="display:flex; justify-content:space-between;">
          <strong>Tabla: <code>${escapeHtml(t.table_name)}</code></strong>
          <span class="badge badge-pg">${escapeHtml(t.role || "")}</span>
        </div>
        <ul style="margin:0.5rem 0 0; padding-left:1.1rem; font-size:0.82rem;">${cols}</ul>
      </div>`;
    })
    .join("");

  let popHtml = `<p style="color:#94a3b8;">Ejecutando poblado sintético...</p>`;
  if (s3) {
    const repRows = (s3.table_reports || [])
      .map(
        (rep) => `<tr>
          <td><code>${escapeHtml(rep.table_name)}</code></td>
          <td>${rep.requested}</td>
          <td><strong style="color:#10b981;">${rep.inserted}</strong></td>
          <td><pre class="code-view" style="max-height:140px;">${escapeHtml(JSON.stringify(rep.sample_rows, null, 2))}</pre></td>
        </tr>`
      )
      .join("");

    const sqlQueriesHtml = (s3.sql_query_results || [])
      .map(
        (qr) => `<div class="card" style="background:var(--bg-card-alt); margin-top:0.75rem; padding:0.85rem;">
          <div style="font-size:0.82rem;">
            <span class="badge ${qr.kind === "procedure_call" ? "badge-mysql" : "badge-pg"}">${qr.kind === "procedure_call" ? "CALL PROCEDIMIENTO" : "CONSULTA SQL"}</span>
            <code style="margin-left:0.4rem;">${escapeHtml(qr.query)}</code>
          </div>
          ${
            qr.error
              ? `<div class="alert-error" style="margin-top:0.5rem;">${escapeHtml(qr.error)}</div>`
              : `<pre class="code-view" style="max-height:160px;">${escapeHtml(JSON.stringify(qr.rows, null, 2))}</pre>`
          }
        </div>`
      )
      .join("");

    popHtml = `
      <div class="justification-box">
        <strong>Orden Topológico Aplicado:</strong> <code>${escapeHtml((s3.topological_order || []).join(" → "))}</code>
        &nbsp;|&nbsp; <strong>Total Registros Sintéticos Insertados:</strong> ${s3.total_records_inserted}
      </div>
      <table class="audit-table">
        <thead><tr><th>Tabla</th><th>Solicitados</th><th>Insertados Reales</th><th>Muestra Persistida en SQL</th></tr></thead>
        <tbody>${repRows}</tbody>
      </table>
      ${sqlQueriesHtml ? `<h4 style="margin:1.2rem 0 0.4rem;">Resultados de Procedimientos (<code>CALL</code>) y Consultas en Motor SQL</h4>${sqlQueriesHtml}` : ""}
    `;
  }

  container.innerHTML = `
    <h4 style="margin:0 0 0.6rem;">Catálogo Verificado desde <code>information_schema</code> (${schema.table_count} tablas, ${(schema.relationships || []).length} FKs, ${routines.length} rutinas)</h4>
    ${routinesHtml}
    <div class="metrics-row" style="grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));">${tablesHtml}</div>
    <h4 style="margin:1.2rem 0 0.6rem;">Verificación de Poblado Sintético e Integridad Referencial</h4>
    ${popHtml}
  `;
}

function renderStage4(s4) {
  const bp = s4.blueprint;
  const ex = s4.execution;
  const container = document.getElementById("pane-mongo-content");

  const collsHtml = (bp.collections || [])
    .map((c) => {
      const stats = (ex.collections || {})[c.collection_name] || { count: 0, sample_documents: [] };
      const embeds = (c.embed_children || [])
        .map((e) => `<li><strong>Embebido</strong> <code>${escapeHtml(e.field_name)}[]</code> desde <code>${escapeHtml(e.child_table)}</code>: ${escapeHtml(e.reason)}</li>`)
        .join("");
      const refs = (c.references_kept || [])
        .map((r) => `<li><strong>Referencia ID</strong> <code>${escapeHtml(r.fk_column)}</code> → colección <code>${escapeHtml(r.target_table)}</code>: ${escapeHtml(r.reason)}</li>`)
        .join("");

      return `<div class="card" style="background:var(--bg-card-alt); margin-bottom:1rem;">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <h4 style="margin:0;">Colección: <code>${escapeHtml(c.collection_name)}</code> (Raíz: <code>${escapeHtml(c.root_table)}</code>)</h4>
          <span class="badge badge-pg">${stats.count} documentos reales</span>
        </div>
        <p style="font-size:0.85rem; color:#cbd5e1; margin:0.4rem 0;">${escapeHtml(c.justification)}</p>
        <ul style="font-size:0.82rem; margin:0.4rem 0;">${embeds}${refs}</ul>
        <pre class="code-view" style="max-height:220px;">${escapeHtml(JSON.stringify(stats.sample_documents, null, 2))}</pre>
      </div>`;
    })
    .join("");

  const eqMongoHtml = (s4.equivalent_queries || [])
    .map(
      (q) => `<div class="card" style="background:var(--bg-card-alt); margin-top:0.75rem; padding:0.85rem;">
        <div style="font-size:0.81rem; color:#94a3b8;">SQL Original: <code>${escapeHtml(q.sql_original)}</code></div>
        <div style="font-size:0.83rem; color:#38bdf8; margin-top:0.25rem;">Mongo Pipeline: <code>${escapeHtml(q.mongo_query)}</code></div>
        ${q.error ? `<div class="alert-error" style="margin-top:0.5rem;">${escapeHtml(q.error)}</div>` : `<pre class="code-view" style="max-height:170px;">${escapeHtml(JSON.stringify(q.results, null, 2))}</pre>`}
      </div>`
    )
    .join("");

  container.innerHTML = `
    <div class="justification-box">
      <strong>Justificación Arquitectónica MongoDB (Embebido vs. Referencia):</strong><br>
      ${escapeHtml(bp.general_justification)}
    </div>
    <div class="metrics-row">
      <div class="metric-card"><div class="metric-label">Base Documental</div><div class="metric-value">${escapeHtml(ex.database)}</div></div>
      <div class="metric-card"><div class="metric-label">Colecciones Creadas</div><div class="metric-value">${ex.collection_count}</div></div>
      <div class="metric-card"><div class="metric-label">Documentos Insertados</div><div class="metric-value">${ex.total_documents}</div></div>
    </div>
    ${collsHtml}
    ${eqMongoHtml ? `<h4 style="margin:1.2rem 0 0.4rem;">Consultas Equivalentes Ejecutadas en MongoDB</h4>${eqMongoHtml}` : ""}
  `;
}

function renderStage5(s5) {
  const bp = s5.blueprint;
  const ex = s5.execution;
  const container = document.getElementById("pane-cassandra-content");

  const tblRows = (bp.tables || [])
    .map((t) => {
      const stats = (ex.tables || {})[t.cql_table_name] || { count: 0, sample_rows: [] };
      return `<tr>
        <td><code>${escapeHtml(t.cql_table_name)}</code><br><span class="badge badge-mysql">${stats.count} filas</span></td>
        <td>${escapeHtml(t.target_query)}</td>
        <td><code>(${escapeHtml((t.partition_keys || []).join(", "))})</code></td>
        <td><code>${escapeHtml((t.clustering_keys || []).join(", ")) || "—"}</code> (${escapeHtml(t.clustering_order)})</td>
        <td>${escapeHtml(t.justification)}</td>
      </tr>`;
    })
    .join("");

  const samplesObj = {};
  for (const [k, v] of Object.entries(ex.tables || {})) {
    samplesObj[k] = v.sample_rows;
  }

  const eqCassHtml = (s5.equivalent_queries || [])
    .map(
      (q) => `<div class="card" style="background:var(--bg-card-alt); margin-top:0.75rem; padding:0.85rem;">
        <div style="font-size:0.81rem; color:#94a3b8;">SQL Original: <code>${escapeHtml(q.sql_original)}</code></div>
        <div style="font-size:0.83rem; color:#fbbf24; margin-top:0.25rem;">Consulta CQL: <code>${escapeHtml(q.cql_query)}</code></div>
        ${q.error ? `<div class="alert-error" style="margin-top:0.5rem;">${escapeHtml(q.error)}</div>` : `<pre class="code-view" style="max-height:170px;">${escapeHtml(typeof q.results === "string" ? q.results : JSON.stringify(q.results, null, 2))}</pre>`}
      </div>`
    )
    .join("");

  container.innerHTML = `
    <div class="justification-box">
      <strong>Justificación Query-Driven en Apache Cassandra (Sin JOINs ni FKs):</strong><br>
      ${escapeHtml(bp.general_justification)}
    </div>
    <div class="metrics-row">
      <div class="metric-card"><div class="metric-label">Keyspace CQL</div><div class="metric-value">${escapeHtml(ex.keyspace)}</div></div>
      <div class="metric-card"><div class="metric-label">Tablas por Consulta</div><div class="metric-value">${ex.table_count}</div></div>
      <div class="metric-card"><div class="metric-label">Filas Desnormalizadas</div><div class="metric-value">${ex.total_rows}</div></div>
      <div class="metric-card"><div class="metric-label">Conector Utilizado</div><div class="metric-value">${escapeHtml(ex.method)}</div></div>
    </div>
    <table class="audit-table">
      <thead><tr><th>Tabla CQL</th><th>Patrón de Consulta</th><th>Partition Key</th><th>Clustering Key</th><th>Justificación de Claves</th></tr></thead>
      <tbody>${tblRows}</tbody>
    </table>
    <div class="diff-grid">
      <div>
        <h4 style="margin:0.8rem 0 0.4rem;">Esquema DDL CQL Ejecutado</h4>
        <pre class="code-view">${escapeHtml(s5.cql_ddl_script)}</pre>
      </div>
      <div>
        <h4 style="margin:0.8rem 0 0.4rem;">Muestra de Filas Leídas desde Cassandra</h4>
        <pre class="code-view">${escapeHtml(JSON.stringify(samplesObj, null, 2))}</pre>
      </div>
    </div>
    ${eqCassHtml ? `<h4 style="margin:1.2rem 0 0.4rem;">Consultas Equivalentes CQL Ejecutadas en Cassandra</h4>${eqCassHtml}` : ""}
  `;
}

function renderStage6(s6) {
  const bp = s6.blueprint;
  const ex = s6.execution;
  const container = document.getElementById("pane-neo4j-content");

  const nodesList = (bp.nodes || [])
    .map((n) => `<li>Nodo <code>:${escapeHtml(n.label)}</code> (desde <code>${escapeHtml(n.source_table)}</code>, PK <code>${escapeHtml(n.pk_column)}</code>): ${escapeHtml(n.reason)}</li>`)
    .join("");

  const relsList = [
    ...(bp.fk_relationships || []).map(
      (r) => `<li>Arista FK <code>(:${escapeHtml(r.source_table)})-[:${escapeHtml(r.rel_type)}]->(:${escapeHtml(r.target_table)})</code>: ${escapeHtml(r.reason)}</li>`
    ),
    ...(bp.bridge_relationships || []).map(
      (b) => `<li>Tabla Puente <code>${escapeHtml(b.bridge_table)}</code> → Arista <code>-[:${escapeHtml(b.rel_type)} {${escapeHtml((b.property_columns || []).join(", "))}}]-></code>: ${escapeHtml(b.reason)}</li>`
    ),
  ].join("");

  let neo4jUrl = ex.browser_url;
  if (window.location.hostname.endsWith(".app.github.dev")) {
    neo4jUrl = window.location.origin.replace("-8000.app.github.dev", "-7474.app.github.dev");
  }

  container.innerHTML = `
    <div class="justification-box">
      <strong>Justificación del Grafo de Propiedades en Neo4j:</strong><br>
      ${escapeHtml(bp.general_justification)}
    </div>
    <div class="metrics-row">
      <div class="metric-card"><div class="metric-label">Nodos Creados</div><div class="metric-value">${ex.total_nodes}</div></div>
      <div class="metric-card"><div class="metric-label">Relaciones Dirigidas</div><div class="metric-value">${ex.total_relationships}</div></div>
      <div class="metric-card">
        <div class="metric-label">Inspección Visual</div>
        <div style="margin-top:0.35rem;">
          <a href="${escapeHtml(neo4jUrl)}" target="_blank" style="color:#38bdf8; font-weight:700;">Abrir Neo4j Browser ↗</a>
        </div>
      </div>
    </div>

    <div class="card" style="background:var(--bg-card-alt); margin-bottom:1rem;">
      <h4 style="margin:0 0 0.4rem;">Decisiones de Nodos y Relaciones</h4>
      <ul style="font-size:0.83rem; margin:0;">${nodesList}${relsList}</ul>
      <p style="font-size:0.82rem; margin:0.7rem 0 0; color:#a7f3d0;">
        Consulta Cypher para visualización completa en Neo4j Browser:
        <code>${escapeHtml(ex.cypher_visual_query)}</code>
      </p>
    </div>

    <div class="diff-grid">
      <div>
        <h4 style="margin:0.4rem 0;">Sentencias Cypher Generadas (Muestra)</h4>
        <pre class="code-view">${escapeHtml(s6.cypher_script_preview)}</pre>
      </div>
      <div>
        <h4 style="margin:0.4rem 0;">Conteos y Tripletas Reales en Neo4j</h4>
        <pre class="code-view">${escapeHtml(
          JSON.stringify(
            {
              nodes_by_label: ex.nodes_by_label,
              relationships_by_type: ex.relationships_by_type,
              sample_paths: ex.sample_paths,
            },
            null,
            2
          )
        )}</pre>
      </div>
    </div>
    ${
      (s6.equivalent_queries || []).length
        ? `<h4 style="margin:1.2rem 0 0.4rem;">Consultas Equivalentes Cypher Ejecutadas en Neo4j</h4>` +
          (s6.equivalent_queries || [])
            .map(
              (q) => `<div class="card" style="background:var(--bg-card-alt); margin-top:0.75rem; padding:0.85rem;">
                <div style="font-size:0.81rem; color:#94a3b8;">SQL Original: <code>${escapeHtml(q.sql_original)}</code></div>
                <div style="font-size:0.83rem; color:#a7f3d0; margin-top:0.25rem;">Consulta Cypher: <code>${escapeHtml(q.cypher_query)}</code></div>
                ${q.error ? `<div class="alert-error" style="margin-top:0.5rem;">${escapeHtml(q.error)}</div>` : `<pre class="code-view" style="max-height:170px;">${escapeHtml(JSON.stringify(q.results, null, 2))}</pre>`}
              </div>`
            )
            .join("")
        : ""
    }
  `;
}

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
