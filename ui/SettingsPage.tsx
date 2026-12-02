import React, { useEffect, useState } from "react";
import {
  Activity,
  Bot,
  ChevronDown,
  ChevronRight,
  FolderSearch,
  KeyRound,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  Sparkles,
} from "lucide-react";
import { HealthBadge } from "./HealthBadge";
import { Row, WorkspaceProps } from "./types";
import { asText, parseJson } from "./utils";

export function SettingsPage({
  cid,
  ch,
  data,
  query,
  busy,
  onSelectChannel,
  onModal,
  onPost,
  onNotice,
  onRefresh,
  onImportCredential,
  renderTable,
}: WorkspaceProps) {
  const ai = data.ai_config || {};
  const settings = data.settings || {};
  const channels = (data.channels || []) as Row[];
  const skills = (data.skills || []) as Row[];
  const activity = (data.activity || []) as Row[];
  const dailyReports = (data.daily_reports || []) as Row[];

  const [provider, setProvider] = useState(ai.provider || "antigravity");
  const [fallbackProvider, setFallbackProvider] = useState(ai.fallback_provider || "gemini");
  const [agyModel, setAgyModel] = useState(ai.antigravity_model || "");
  const [agyEffort, setAgyEffort] = useState(ai.antigravity_effort || "medium");
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState(ai.model || "");
  const [openaiBase, setOpenaiBase] = useState(ai.openai_base_url || "https://api.openai.com/v1");
  const [openaiModel, setOpenaiModel] = useState(ai.openai_model || "");
  const [openaiKey, setOpenaiKey] = useState("");
  const [ollamaBase, setOllamaBase] = useState(ai.ollama_base_url || "http://127.0.0.1:11434");
  const [ollamaModel, setOllamaModel] = useState(ai.ollama_model || "");
  const [models, setModels] = useState<Row[]>([]);
  const [temp, setTemp] = useState(String(ai.temperature ?? 0.7));
  const [maxTokens, setMaxTokens] = useState(String(ai.max_output_tokens ?? 4096));
  const [dailyBudget, setDailyBudget] = useState(String(ai.daily_budget ?? 50));
  const [testResult, setTestResult] = useState("");

  const [maxAttempts, setMaxAttempts] = useState(String(ch.max_correction_attempts ?? 2));
  const [minScore, setMinScore] = useState(String(ch.quality_min_score ?? 75));

  const [syncMin, setSyncMin] = useState(String(settings.sync_interval_minutes ?? 45));
  const [quotaLim, setQuotaLim] = useState(String(settings.quota_daily_limit ?? 8000));
  const [autoSync, setAutoSync] = useState(Boolean(settings.auto_sync_enabled));

  const [schedWin, setSchedWin] = useState(ch.publishing_windows || ch.window || "18:00");
  const [schedDays, setSchedDays] = useState(ch.allowed_days || "Mon,Tue,Wed,Thu,Fri,Sat,Sun");
  const [schedGap, setSchedGap] = useState(String(ch.min_gap_hours ?? 6));
  const [schedTz, setSchedTz] = useState(ch.timezone || "Asia/Kolkata");
  const [schedDaily, setSchedDaily] = useState(String(ch.daily_limit ?? 1));
  const [schedQueued, setSchedQueued] = useState(String(ch.max_queued ?? 5));
  const [autoRes, setAutoRes] = useState(ch.auto_research !== 0);
  const [autoGen, setAutoGen] = useState(ch.auto_generate !== 0);

  const currentSkillDir =
    (skills.find((s) => s.id === ch.skill)?.source_dir as string) || "";
  const [inspectPath, setInspectPath] = useState(currentSkillDir);
  const [inspected, setInspected] = useState<Row | null>(null);
  const [showAdvanced, setShowAdvanced] = useState(false);

  useEffect(() => {
    setMaxAttempts(String(ch.max_correction_attempts ?? 2));
    setMinScore(String(ch.quality_min_score ?? 75));
    setSchedWin(ch.publishing_windows || ch.window || "18:00");
    setSchedDays(ch.allowed_days || "Mon,Tue,Wed,Thu,Fri,Sat,Sun");
    setSchedGap(String(ch.min_gap_hours ?? 6));
    setSchedTz(ch.timezone || "Asia/Kolkata");
    setSchedDaily(String(ch.daily_limit ?? 1));
    setSchedQueued(String(ch.max_queued ?? 5));
    setAutoRes(ch.auto_research !== 0);
    setAutoGen(ch.auto_generate !== 0);
    setInspectPath(currentSkillDir);
  }, [ch.id, currentSkillDir]);

  async function saveAi() {
    const r = await fetch("/api/ai/config", {
      method: "POST",
      headers: { "x-channel-desk": "local", "Content-Type": "application/json" },
      body: JSON.stringify({
        provider,
        fallback_provider: fallbackProvider,
        antigravity_model: agyModel,
        antigravity_effort: agyEffort,
        ...(apiKey ? { api_key: apiKey } : {}),
        model,
        openai_base_url: openaiBase,
        openai_model: openaiModel,
        ...(openaiKey ? { openai_api_key: openaiKey } : {}),
        ollama_base_url: ollamaBase,
        ollama_model: ollamaModel,
        temperature: parseFloat(temp),
        max_output_tokens: parseInt(maxTokens, 10),
        daily_budget: parseInt(dailyBudget, 10),
      }),
    });
    const j = await r.json();
    if (!r.ok) return onNotice(j.detail || "Failed to save AI config.");
    setApiKey("");
    setOpenaiKey("");
    await onRefresh();
    onNotice(`AI provider (${provider}) settings saved.`);
  }

  async function fetchModels() {
    const r = await fetch(`/api/ai/models?provider=${encodeURIComponent(provider)}`);
    const j = await r.json();
    if (!r.ok) return onNotice(j.detail || `Could not load ${provider} models.`);
    const list = j.models || [];
    setModels(list);
    if (provider === "antigravity" && !agyModel && list.length) setAgyModel(list[0].id);
    if (provider === "gemini" && !model && list.length) setModel(list[0].id);
    if (provider === "openai_compatible" && !openaiModel && list.length) setOpenaiModel(list[0].id);
    if (provider === "ollama" && !ollamaModel && list.length) setOllamaModel(list[0].id);
    onNotice(`Loaded ${list.length} ${provider} models.`);
  }

  async function testAi() {
    setTestResult(`Testing ${provider} (text + structured JSON)…`);
    const activeModel =
      provider === "antigravity"
        ? agyModel
        : provider === "gemini"
          ? model
          : provider === "openai_compatible"
            ? openaiModel
            : ollamaModel;
    const r = await fetch("/api/ai/test", {
      method: "POST",
      headers: { "x-channel-desk": "local", "Content-Type": "application/json" },
      body: JSON.stringify({
        provider,
        model: activeModel,
        effort: agyEffort,
        ...(apiKey ? { api_key: apiKey } : {}),
      }),
    });
    const j = await r.json();
    if (!r.ok) {
      setTestResult("Failed: " + (j.detail || "Error"));
      return;
    }
    setTestResult(
      `Verified · ${j.provider} (${j.model}) · ${j.latency_ms}ms · finish=${j.finish_reason} · structured=${j.structured_ok ? "OK" : "NO"} · "${j.reply}"`,
    );
  }

  async function saveGlobal() {
    const r = await fetch("/api/settings", {
      method: "POST",
      headers: { "x-channel-desk": "local", "Content-Type": "application/json" },
      body: JSON.stringify({
        sync_interval_minutes: parseInt(syncMin, 10),
        quota_daily_limit: parseInt(quotaLim, 10),
        auto_sync_enabled: autoSync,
      }),
    });
    if (!r.ok) return onNotice("Failed to save global settings.");
    await onRefresh();
    onNotice("Background sync & quota settings saved.");
  }

  async function runInspect() {
    const r = await fetch("/api/skills/inspect", {
      method: "POST",
      headers: { "x-channel-desk": "local", "Content-Type": "application/json" },
      body: JSON.stringify({ folder: inspectPath }),
    });
    const j = await r.json();
    if (!r.ok) return onNotice(j.detail || "Inspection failed.");
    setInspected(j);
  }

  return (
    <>
      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">1 · AI PROVIDER & FALLBACK</div>
            <h2>Antigravity, Gemini, OpenAI-compatible & Ollama</h2>
          </div>
          <span className={`pill ${ai.configured ? "pill-ok" : "pill-warn"}`}>
            {ai.configured ? `${ai.provider}: ${ai.active_model}` : `${ai.provider} setup needed`}
          </span>
        </div>

        <div className="form-grid">
          <label>
            Primary AI provider
            <select
              value={provider}
              onChange={(e) => {
                setProvider(e.target.value);
                setModels([]);
                setTestResult("");
              }}
            >
              <option value="antigravity">
                Antigravity CLI ({ai.antigravity_available ? "Detected" : "Missing"})
              </option>
              <option value="gemini">Gemini API</option>
              <option value="openai_compatible">OpenAI-compatible API</option>
              <option value="ollama">Ollama (Local)</option>
            </select>
          </label>

          <label>
            Fallback provider
            <select value={fallbackProvider} onChange={(e) => setFallbackProvider(e.target.value)}>
              <option value="none">None</option>
              <option value="gemini">Gemini API</option>
              <option value="antigravity">Antigravity CLI</option>
              <option value="openai_compatible">OpenAI-compatible API</option>
              <option value="ollama">Ollama</option>
            </select>
          </label>

          {provider === "antigravity" && (
            <>
              <label>
                Antigravity model
                <div className="actions">
                  {models.length > 0 ? (
                    <select value={agyModel} onChange={(e) => setAgyModel(e.target.value)} style={{ flex: 1 }}>
                      {models.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.display_name} ({m.id})
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input value={agyModel} onChange={(e) => setAgyModel(e.target.value)} style={{ flex: 1 }} />
                  )}
                  <button type="button" onClick={fetchModels}>
                    <Sparkles size={13} /> Fetch
                  </button>
                </div>
              </label>
              <label>
                Reasoning effort
                <select value={agyEffort} onChange={(e) => setAgyEffort(e.target.value)}>
                  {["low", "medium", "high", "xhigh"].map((e) => (
                    <option key={e} value={e}>
                      {e}
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}

          {provider === "gemini" && (
            <>
              <label>
                Gemini API key (Windows keyring)
                <input
                  type="password"
                  placeholder={ai.gemini_configured ? `Saved (${ai.key_hint}) — enter to replace…` : "Paste Gemini API key…"}
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                />
              </label>
              <label>
                Gemini model
                <div className="actions">
                  {models.length > 0 ? (
                    <select value={model} onChange={(e) => setModel(e.target.value)} style={{ flex: 1 }}>
                      {models.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.display_name} ({m.id})
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input value={model} onChange={(e) => setModel(e.target.value)} style={{ flex: 1 }} />
                  )}
                  <button type="button" onClick={fetchModels}>Fetch</button>
                </div>
              </label>
            </>
          )}

          {provider === "openai_compatible" && (
            <>
              <label>
                Base URL
                <input value={openaiBase} onChange={(e) => setOpenaiBase(e.target.value)} />
              </label>
              <label>
                API key (Windows keyring)
                <input
                  type="password"
                  placeholder={ai.openai_configured ? "Saved — enter to replace…" : "Bearer key"}
                  value={openaiKey}
                  onChange={(e) => setOpenaiKey(e.target.value)}
                />
              </label>
              <label>
                Model
                <input value={openaiModel} onChange={(e) => setOpenaiModel(e.target.value)} />
              </label>
            </>
          )}

          {provider === "ollama" && (
            <>
              <label>
                Ollama Base URL
                <input value={ollamaBase} onChange={(e) => setOllamaBase(e.target.value)} />
              </label>
              <label>
                Ollama model
                <input value={ollamaModel} onChange={(e) => setOllamaModel(e.target.value)} />
              </label>
            </>
          )}

          <label>
            Daily AI budget (calls)
            <input type="number" value={dailyBudget} onChange={(e) => setDailyBudget(e.target.value)} />
          </label>
          <label>
            Max output tokens
            <input type="number" value={maxTokens} onChange={(e) => setMaxTokens(e.target.value)} />
          </label>
        </div>

        <div className="actions" style={{ marginTop: 12 }}>
          <button disabled={busy} className="primary" onClick={saveAi}>
            Save AI Settings
          </button>
          <button disabled={busy} onClick={testAi}>
            <KeyRound size={13} /> Test AI Provider
          </button>
        </div>
        {testResult && <p className="muted-note" style={{ marginTop: 8 }}>{testResult}</p>}
      </section>

      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">2 · YOUTUBE CONNECTIONS & OAUTH HEALTH</div>
            <h2>Connected channels ({channels.filter((c) => c.connected).length}/{channels.length})</h2>
          </div>
          <div className="actions">
            {onImportCredential && (
              <button disabled={busy} onClick={onImportCredential}>
                Import client JSON
              </button>
            )}
            <button disabled={busy} onClick={() => onModal("channel")}>
              Add channel
            </button>
            <button disabled={busy} className="primary" onClick={() => onModal("connect")}>
              Authorize channel
            </button>
          </div>
        </div>

        <div className="channel-grid">
          {channels.map((c) => {
            const h = parseJson<Row>(c.health_json, {});
            return (
              <section key={c.id} className={c.id === cid ? "channel-card-active" : ""} style={{ margin: 0 }}>
                <div className="channel-card-head">
                  {c.avatar_url ? (
                    <img src={c.avatar_url} alt={c.name} className="avatar" />
                  ) : (
                    <span className="avatar-fallback">{(c.name || "C")[0]}</span>
                  )}
                  <div>
                    <h3>{c.name}</h3>
                    <small>{c.identity || "Unbound"}</small>
                  </div>
                  <span className={`pill ${c.connected ? "pill-ok" : "pill-warn"}`}>
                    {c.connected ? "Connected" : "Awaiting auth"}
                  </span>
                </div>
                <div className="pill-row">
                  <HealthBadge label="Data" state={h.data_api} />
                  <HealthBadge label="Analytics" state={h.analytics_api} />
                  <HealthBadge label="Upload" state={h.publishing_auth} />
                </div>
                {h.error && <small className="err-text">{h.error}</small>}
                <div className="actions">
                  {c.id !== cid && <button onClick={() => onSelectChannel(c.id)}>Select</button>}
                  {c.id === cid && (
                    <>
                      <button disabled={busy} onClick={() => onPost("health_check", { test_refresh: true })}>
                        <RefreshCw size={12} /> Verify &amp; refresh token
                      </button>
                      <button disabled={busy} onClick={() => onPost("disconnect")}>
                        Disconnect
                      </button>
                    </>
                  )}
                </div>
              </section>
            );
          })}
        </div>
      </section>

      <div className="pair-even">
        <section>
          <div className="sectionhead">
            <div>
              <div className="eyebrow">3 · QUALITY & CORRECTION THRESHOLDS · {ch.name.toUpperCase()}</div>
              <h2>12-criterion Creative QC & Technical rules</h2>
            </div>
            <button disabled={busy} onClick={() => onModal("qc_rules")}>
              Edit tech QC rules
            </button>
          </div>
          <div className="form-grid">
            <label>
              Minimum Creative QC passing score (40–95)
              <input type="number" value={minScore} onChange={(e) => setMinScore(e.target.value)} />
            </label>
            <label>
              Max auto-correction retries (0–5)
              <input type="number" value={maxAttempts} onChange={(e) => setMaxAttempts(e.target.value)} />
            </label>
          </div>
          <div className="actions" style={{ marginTop: 12 }}>
            <button
              disabled={busy}
              className="primary"
              onClick={() =>
                onPost("quality_settings", {
                  quality_min_score: parseInt(minScore, 10),
                  max_correction_attempts: parseInt(maxAttempts, 10),
                })
              }
            >
              <ShieldCheck size={13} /> Save Quality Thresholds
            </button>
          </div>
          <p className="muted-note" style={{ marginTop: 8 }}>
            Videos failing technical or creative review are automatically blocked from YouTube upload. Original renders are preserved alongside corrected attempts.
          </p>
        </section>

        <section>
          <div className="sectionhead">
            <div>
              <div className="eyebrow">4 · PUBLISHING PERMISSIONS & SCHEDULES · {ch.name.toUpperCase()}</div>
              <h2>Schedules, caps & upload safety gate</h2>
            </div>
            <button disabled={busy} onClick={() => onModal("profile")}>
              Edit Channel & Public Gate
            </button>
          </div>
          <div className="pill-row" style={{ marginBottom: 10 }}>
            <span className={`pill ${ch.public ? "pill-err" : "pill-ok"}`}>
              {ch.public ? <ShieldAlert size={12} /> : <ShieldCheck size={12} />}
              {ch.public ? "PUBLIC UPLOADS ENABLED" : "Safe Mode: Private / Non-public only"}
            </span>
            <span className="pill">Generator: {ch.skill}</span>
            <span className="pill">Mode: {ch.mode}</span>
          </div>
          <div className="form-grid">
            <label>
              Publishing windows
              <input value={schedWin} onChange={(e) => setSchedWin(e.target.value)} />
            </label>
            <label>
              Allowed days
              <input value={schedDays} onChange={(e) => setSchedDays(e.target.value)} />
            </label>
            <label>
              Min gap (hours)
              <input type="number" value={schedGap} onChange={(e) => setSchedGap(e.target.value)} />
            </label>
            <label>
              Daily upload cap
              <input type="number" value={schedDaily} onChange={(e) => setSchedDaily(e.target.value)} />
            </label>
            <label>
              Max queued videos
              <input type="number" value={schedQueued} onChange={(e) => setSchedQueued(e.target.value)} />
            </label>
            <label>
              Timezone
              <input value={schedTz} onChange={(e) => setSchedTz(e.target.value)} />
            </label>
          </div>
          <div className="actions" style={{ marginTop: 10 }}>
            <label className="inline-check">
              <input type="checkbox" checked={autoRes} onChange={(e) => setAutoRes(e.target.checked)} />
              Auto-research
            </label>
            <label className="inline-check">
              <input type="checkbox" checked={autoGen} onChange={(e) => setAutoGen(e.target.checked)} />
              Auto-generate
            </label>
          </div>
          <div className="actions" style={{ marginTop: 10 }}>
            <button
              disabled={busy}
              className="primary"
              onClick={() =>
                onPost("scheduler", {
                  publishing_windows: schedWin,
                  allowed_days: schedDays,
                  min_gap_hours: parseInt(schedGap, 10),
                  timezone: schedTz,
                  daily_limit: parseInt(schedDaily, 10),
                  max_queued: parseInt(schedQueued, 10),
                  auto_research: autoRes,
                  auto_generate: autoGen,
                })
              }
            >
              <Sliders size={13} /> Save Schedule Rules
            </button>
          </div>
        </section>
      </div>

      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">5 · GENERATOR SKILLS & GLOBAL SYNC</div>
            <h2>Skill manager & background quota limits</h2>
          </div>
          <button disabled={busy} onClick={() => onPost("manifest")}>
            Reload manifests
          </button>
        </div>

        <div className="mini-grid" style={{ marginTop: 0, marginBottom: 14 }}>
          {skills.map((s) => (
            <div key={s.id} className="mini-card">
              <div style={{ display: "flex", justifyContent: "space-between" }}>
                <b>{s.name} ({s.id})</b>
                <span className={`pill ${s.configured ? "pill-ok" : "pill-warn"}`}>
                  {s.configured ? "Manifest ready" : "Not configured"}
                </span>
              </div>
              <small className="muted-note">{s.source_dir || "Local runtime"}</small>
            </div>
          ))}
        </div>

        <div className="actions" style={{ marginBottom: 12 }}>
          <input
            aria-label="Skill folder path"
            placeholder="Enter path to local skill or generator folder…"
            value={inspectPath}
            onChange={(e) => setInspectPath(e.target.value)}
            style={{ flex: 1 }}
          />
          <button onClick={runInspect}>
            <FolderSearch size={13} /> Inspect Skill Folder
          </button>
        </div>
        {inspected && (
          <pre className="json-pre" style={{ marginBottom: 12 }}>
            {JSON.stringify(inspected, null, 2)}
          </pre>
        )}

        <div className="form-grid">
          <label>
            Background sync interval (min)
            <input type="number" value={syncMin} onChange={(e) => setSyncMin(e.target.value)} />
          </label>
          <label>
            Daily YouTube API quota ceiling
            <input type="number" value={quotaLim} onChange={(e) => setQuotaLim(e.target.value)} />
          </label>
          <label className="inline-check">
            <input type="checkbox" checked={autoSync} onChange={(e) => setAutoSync(e.target.checked)} />
            Auto background sync (Used today: {settings.quota_today ?? 0})
          </label>
        </div>
        <div className="actions" style={{ marginTop: 10 }}>
          <button disabled={busy} onClick={saveGlobal}>
            Save Sync & Quota Limits
          </button>
        </div>
      </section>

      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">6 · ADVANCED TOOLS</div>
            <h2>Activity logs, daily growth reports & diagnostics</h2>
          </div>
          <button onClick={() => setShowAdvanced(!showAdvanced)}>
            {showAdvanced ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            {showAdvanced ? "Hide Advanced Tools" : "Show Advanced Tools"}
          </button>
        </div>

        {showAdvanced && (
          <>
            <div className="actions" style={{ marginBottom: 12 }}>
              <button disabled={busy} onClick={() => onPost("daily_report", {})}>
                <Bot size={13} /> Generate Daily Report
              </button>
              <a href={`/api/workspace/${cid}`} target="_blank" rel="noreferrer">
                <Activity size={13} /> View Raw Workspace JSON ↗
              </a>
            </div>

            {dailyReports.length > 0 && (
              <div className="mini-grid" style={{ marginBottom: 14 }}>
                {dailyReports.slice(0, 4).map((dr) => (
                  <div key={dr.id} className="mini-card">
                    <b>{dr.report_date}</b>
                    <small>{asText(dr.summary || dr.data?.summary)}</small>
                  </div>
                ))}
              </div>
            )}

            {renderTable(
              `Activity log (${activity.length})`,
              activity.filter((a) =>
                JSON.stringify(a).toLowerCase().includes(query.toLowerCase()),
              ),
              ["id", "message", "created"],
            )}
          </>
        )}
      </section>
    </>
  );
}
