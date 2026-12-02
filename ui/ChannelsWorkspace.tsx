import React, { useEffect, useState } from "react";
import {
  AlertCircle,
  BarChart3,
  BookOpen,
  Bot,
  Brain,
  Compass,
  FlaskConical,
  NotebookPen,
  Play,
  Plus,
  RefreshCw,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { HealthBadge } from "./HealthBadge";
import { Row, WorkspaceProps } from "./types";
import { asText, fmtNum, parseJson } from "./utils";

type ChannelTab = "Workspace" | "Analytics" | "Research" | "Strategist" | "Planner";

const STRATEGIST_TASKS: [string, string][] = [
  ["full_strategy_cycle", "Full Strategy Cycle"],
  ["analyze_channel", "Analyze Channel"],
  ["growth_strategy", "Generate Growth Strategy"],
  ["research_competitors", "Research Competitors"],
  ["generate_ideas", "Generate Video Ideas"],
  ["create_content_plan", "Create Content Plan"],
  ["review_latest_upload", "Review Latest Upload"],
  ["optimize_next_video", "Optimize Next Video"],
];

export function ChannelsWorkspace({
  cid,
  ch,
  data,
  days,
  setDays,
  query,
  busy,
  onSelectChannel,
  onGo,
  onModal,
  onPost,
  onNotice,
  onRefresh,
  renderTable,
}: WorkspaceProps) {
  const [tab, setTab] = useState<ChannelTab>("Workspace");
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");
  const [selectedVideoId, setSelectedVideoId] = useState("");
  const [competitorInput, setCompetitorInput] = useState("");
  const [focusNote, setFocusNote] = useState("");

  useEffect(() => {
    try {
      setCompetitorInput((JSON.parse(ch.competitors_json || "[]") as string[]).join("\n"));
    } catch {
      setCompetitorInput("");
    }
  }, [ch.id, ch.competitors_json]);

  const channels = (data.channels || []) as Row[];
  const records = (data.records || []) as Row[];
  const ideas = (data.ideas || []) as Row[];
  const scripts = (data.scripts || []) as Row[];
  const videos = (data.videos || []) as Row[];
  const published = (data.published || []) as Row[];
  const findings = (data.findings || []) as Row[];
  const timing = data.timing || {};
  const plateau = data.plateau || {
    videos: [],
    best_shorts: [],
    worst_shorts: [],
    proposed_experiments: [],
  };
  const aiCfg = data.ai_config || {};
  const health = parseJson<Row>(ch.health_json, {});

  const report =
    records.find((r) => r.kind === "Analytics" && r.data?.days === +days) ||
    records.find((r) => r.kind === "Analytics");
  const daily = (report?.data?.daily || []) as Row[];
  const totals = report?.data?.totals || {};
  const traffic = (report?.data?.traffic_sources || []) as Row[];
  const geography = (report?.data?.geography || []) as Row[];
  const demographics = (report?.data?.demographics || []) as Row[];
  const plateauVideos = (plateau.videos || []) as Row[];
  const activeVid =
    plateauVideos.find((v) => v.youtube_id === selectedVideoId) || plateauVideos[0] || null;

  const retentionReport = activeVid
    ? records.find(
        (r) =>
          r.kind === "Report" &&
          r.title === "Audience retention" &&
          r.data?.video === activeVid.youtube_id,
      )
    : null;

  const dailySubsData = daily.map((d: Row) => ({
    day: d.day,
    net: (d.subscribersGained || 0) - (d.subscribersLost || 0),
  }));

  const researchItems = records.filter(
    (x) =>
      x.kind === "Research" &&
      (x.title + JSON.stringify(x.data)).toLowerCase().includes(query.toLowerCase()),
  );
  const strategies = records.filter(
    (x) =>
      ["Strategy", "Recommendation", "Benchmark", "Accepted recommendation", "Rejected recommendation"].includes(x.kind) &&
      (x.title + JSON.stringify(x.data)).toLowerCase().includes(query.toLowerCase()),
  );
  const experiments = records.filter((x) => x.kind === "Experiment");
  const latestStrategy = strategies.find((s) => s.kind === "Strategy" && s.data?.result);

  const renderStrategyResult = (rec: Row) => {
    if (rec.kind === "Benchmark" && Array.isArray(rec.data?.results)) {
      return (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Provider</th>
                <th>Status</th>
                <th>Latency</th>
                <th>Valid JSON</th>
                <th>Cited URLs</th>
                <th>Selected concept</th>
                <th>Cost</th>
              </tr>
            </thead>
            <tbody>
              {rec.data.results.map((b: Row, idx: number) => (
                <tr key={idx}>
                  <td>{b.provider} ({b.model || "—"})</td>
                  <td>{b.ok ? "OK" : b.error || "Failed"}</td>
                  <td>{b.latency_ms ? `${b.latency_ms} ms` : "—"}</td>
                  <td>{b.output_valid ? "Yes" : "No"}</td>
                  <td>{b.cited_valid_urls ?? "—"}</td>
                  <td>{asText(b.selected_concept) || "—"}</td>
                  <td>{b.cost_note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }

    const res = rec.data?.result;
    if (!res || typeof res !== "object") {
      return <p>{asText(rec.data?.text || rec.data)}</p>;
    }
    const ideaList = Array.isArray(res.concepts)
      ? res.concepts
      : Array.isArray(res.ideas)
        ? res.ideas
        : Array.isArray(res.items)
          ? res.items
          : null;
    const singleConcept = res.selected_concept || (res.concept && res.script ? res : null);

    return (
      <div className="strategy-body">
        {res.diagnosis?.summary && <p><b>Diagnosis:</b> {asText(res.diagnosis.summary)}</p>}
        {res.diagnosis_summary && <p><b>Diagnosis:</b> {asText(res.diagnosis_summary)}</p>}
        {res.strategy_summary && <p><b>Strategy:</b> {asText(res.strategy_summary)}</p>}
        {res.plan_summary && <p><b>Plan:</b> {asText(res.plan_summary)}</p>}
        {(res.diagnosis?.observed_facts || res.observed_facts) && (
          <ul>
            {((res.diagnosis?.observed_facts || res.observed_facts) as any[]).map((f, i) => (
              <li key={i}>{asText(f)}</li>
            ))}
          </ul>
        )}
        {res.plateau_explanations && (
          <>
            <b>Plateau explanations:</b>
            <ul>
              {(res.plateau_explanations as any[]).map((p, i) => (
                <li key={i}>
                  {typeof p === "string"
                    ? p
                    : `${asText(p.hypothesis)} (${asText(p.supporting_evidence)})`}
                </li>
              ))}
            </ul>
          </>
        )}
        {res.competitor_findings && (
          <>
            <b>Competitor findings:</b>
            <ul>
              {(res.competitor_findings as Row[]).map((c, i) => (
                <li key={i}>
                  {asText(c.creator)}: {asText(c.video_title)} ({asText(c.views) || "—"} views) —{" "}
                  {asText(c.takeaway)}{" "}
                  {c.source_url && (
                    <a target="_blank" rel="noreferrer" href={c.source_url}>
                      Source ↗
                    </a>
                  )}
                </li>
              ))}
            </ul>
          </>
        )}
        {ideaList && (
          <div className="mini-grid">
            {ideaList.map((item: Row, idx: number) => (
              <div key={idx} className="mini-card">
                <strong>{asText(item.concept || item.title)}</strong>
                <small>
                  {asText(item.category || ch.niche)} · {asText(item.recommended_duration || ch.duration)}
                </small>
                {item.opening_hook && <p style={{ margin: "4px 0" }}><b>Hook:</b> {asText(item.opening_hook)}</p>}
                {item.why_it_fits_evidence && <small>{asText(item.why_it_fits_evidence)}</small>}
                <div className="actions" style={{ marginTop: 6 }}>
                  <button
                    disabled={busy}
                    onClick={() =>
                      onPost("apply_idea", {
                        title: asText(item.concept || item.title),
                        category: asText(item.category),
                        script: asText(item.script),
                        scenes: asText(item.scenes),
                        hook: asText(item.opening_hook),
                      })
                    }
                  >
                    <Plus size={12} /> Send to Planner
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
        {singleConcept && (
          <div className="mini-card" style={{ marginTop: 10 }}>
            <strong>Selected: {asText(singleConcept.concept || singleConcept.title)}</strong>
            <small>
              Title: {asText(singleConcept.publishing_metadata?.title || singleConcept.title || singleConcept.concept)} · Duration:{" "}
              {asText(singleConcept.recommended_duration)}
            </small>
            {singleConcept.reasoning && <p><b>Reasoning:</b> {asText(singleConcept.reasoning)}</p>}
            <p><b>Hook:</b> {asText(singleConcept.opening_hook || singleConcept.hook)}</p>
            {singleConcept.script && <p><b>Script:</b> {asText(singleConcept.script)}</p>}
            <div className="actions">
              <button
                disabled={busy}
                className="primary"
                onClick={() =>
                  onPost("apply_idea", {
                    title: asText(singleConcept.concept || singleConcept.title),
                    category: asText(singleConcept.category),
                    script: asText(singleConcept.script),
                    scenes: asText(singleConcept.scenes),
                    hook: asText(singleConcept.opening_hook || singleConcept.hook),
                    experiment: singleConcept.experiment,
                  })
                }
              >
                <Plus size={12} /> Save concept, script &amp; experiment
              </button>
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <>
      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">CHANNEL SWITCHER & DEDICATED WORKSPACE</div>
            <h2>
              {ch.name} ({ch.youtube_title || ch.niche})
            </h2>
          </div>
          <div className="actions">
            <button disabled={busy} onClick={() => onPost("health_check", { test_refresh: true })}>
              <RefreshCw size={13} /> Verify APIs
            </button>
            <button disabled={busy} onClick={() => onModal("profile")}>
              Edit channel settings
            </button>
          </div>
        </div>

        <div className="channel-grid">
          {channels.map((c) => {
            const active = c.id === cid;
            return (
              <button
                key={c.id}
                type="button"
                className={`channel-card-btn ${active ? "channel-card-active" : ""}`}
                onClick={() => onSelectChannel(c.id)}
                style={{
                  textAlign: "left",
                  padding: 12,
                  borderRadius: 10,
                  display: "flex",
                  alignItems: "center",
                  gap: 10,
                  justifyContent: "space-between",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
                  {c.avatar_url ? (
                    <img src={c.avatar_url} alt={c.name} className="avatar" />
                  ) : (
                    <span className="avatar-fallback">{(c.name || "C")[0]}</span>
                  )}
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 700 }}>{c.name}</div>
                    <small className="muted-note">
                      {fmtNum(c.subscriber_count)} subs · {fmtNum(c.total_views)} views
                    </small>
                  </div>
                </div>
                <span className={`pill ${c.autopilot_active || c.enabled ? "pill-ok" : "pill-warn"}`}>
                  {c.autopilot_active || c.enabled ? "Auto" : "Manual"}
                </span>
              </button>
            );
          })}
        </div>

        <div className="pill-row" style={{ marginTop: 12 }}>
          {(
            [
              ["Workspace", "Workspace"],
              ["Analytics", "Analytics"],
              ["Research", "Research & Competitors"],
              ["Strategist", "AI Strategist"],
              ["Planner", "Planner & Scripts"],
            ] as [ChannelTab, string][]
          ).map(([id, label]) => (
            <button
              key={id}
              className={tab === id ? "primary" : ""}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </div>
      </section>

      {tab === "Workspace" && (
        <>
          <div className="stats-6">
            <div className="mini-card">
              <small>Subscribers</small>
              <b>{fmtNum(ch.subscriber_count)}</b>
            </div>
            <div className="mini-card">
              <small>Total Views</small>
              <b>{fmtNum(ch.total_views)}</b>
            </div>
            <div className="mini-card">
              <small>Videos ({days}d Views)</small>
              <b>
                {fmtNum(ch.video_count)} ({fmtNum(totals.views)})
              </b>
            </div>
            <div className="mini-card">
              <small>Assigned Generator</small>
              <b>{ch.skill === "toon" ? "Toon Animation Skill" : ch.skill === "roblox" ? "Roblox Studio Skill" : ch.skill}</b>
            </div>
            <div className="mini-card">
              <small>Publishing Window</small>
              <b>{ch.publishing_windows || ch.window || "18:00"} ({ch.timezone || "IST"})</b>
            </div>
            <div className="mini-card">
              <small>Quota / Daily Cap</small>
              <b>{ch.daily_limit || 1} vid/day · AI {ch.ai_limit || 0}/day</b>
            </div>
          </div>

          <div className="pair-even">
            <section>
              <div className="sectionhead">
                <div>
                  <div className="eyebrow">GROWTH DIAGNOSIS & PLATEAU MONITOR</div>
                  <h2>Channel diagnosis</h2>
                </div>
                <button
                  disabled={busy}
                  className="primary"
                  onClick={() => onPost("strategist", { task: "analyze_channel" })}
                >
                  <Brain size={13} /> Run diagnosis
                </button>
              </div>
              <p className="muted-note">
                Synced videos analyzed: <b>{plateau.video_count || 0}</b> · Plateaued videos:{" "}
                <b>{plateau.plateau_count || 0}</b> · Recommended IST windows:{" "}
                <b>{(timing.recommended_windows || []).join(", ") || ch.publishing_windows || "18:00"}</b>
              </p>
              <div className="diagnosis-panel">
                <h4>Strategy Memory</h4>
                <p style={{ margin: 0, fontSize: 13 }}>
                  {ch.strategy_memory || "No recurring strategy lessons recorded yet."}
                </p>
              </div>
              <div className="pill-row" style={{ marginTop: 10 }}>
                <HealthBadge label="Data API" state={health.data_api} />
                <HealthBadge label="Analytics API" state={health.analytics_api} />
                <HealthBadge label="Upload Auth" state={health.publishing_auth} />
                <span className={`pill ${ch.autopilot_active || ch.enabled ? "pill-ok" : "pill-warn"}`}>
                  {ch.human_status || (ch.autopilot_active ? "Autopilot ON" : "Paused")}
                </span>
              </div>
            </section>

            <section>
              <div className="sectionhead">
                <div>
                  <div className="eyebrow">LATEST AI RECOMMENDATIONS</div>
                  <h2>Next strategic moves</h2>
                </div>
                <button onClick={() => setTab("Strategist")}>Open AI Strategist</button>
              </div>
              {latestStrategy ? (
                renderStrategyResult(latestStrategy)
              ) : (
                <p className="muted-note">
                  Click “Full Strategy Cycle” in the AI Strategist tab to generate an evidence-backed plan and 5 original concepts.
                </p>
              )}
            </section>
          </div>

          <div className="pair-even">
            <section>
              <div className="sectionhead">
                <div>
                  <div className="eyebrow">RECENT PUBLISHED VIDEOS</div>
                  <h2>Synced YouTube releases</h2>
                </div>
                <button onClick={() => onGo("Videos")}>Open Videos</button>
              </div>
              {renderTable(
                "Recent synced videos",
                published.slice(0, 8),
                ["title", "views", "likes", "avg_view_duration", "avg_view_pct"],
              )}
            </section>

            <section>
              <div className="sectionhead">
                <div>
                  <div className="eyebrow">RECENT LOCAL OUTPUTS</div>
                  <h2>Generated videos ({videos.length})</h2>
                </div>
                <button disabled={busy} onClick={() => onModal("generate")}>
                  + Generate Video
                </button>
              </div>
              {renderTable(
                "Local generated library",
                videos.slice(0, 8),
                ["id", "title", "qc_status", "creative_status", "creative_score", "created"],
              )}
            </section>
          </div>
        </>
      )}

      {tab === "Analytics" && (
        <>
          <section>
            <div className="sectionhead">
              <div>
                <div className="eyebrow">DATE RANGE & SYNC</div>
                <h2>Analytics controls ({report?.title || `Last ${days} days`})</h2>
              </div>
              <div className="actions">
                <select aria-label="Period preset" value={days} onChange={(e) => setDays(e.target.value)}>
                  {[7, 14, 28, 90].map((n) => (
                    <option key={n} value={String(n)}>
                      Last {n} days
                    </option>
                  ))}
                </select>
                <input
                  type="date"
                  aria-label="Custom start date"
                  value={customStart}
                  onChange={(e) => setCustomStart(e.target.value)}
                />
                <input
                  type="date"
                  aria-label="Custom end date"
                  value={customEnd}
                  onChange={(e) => setCustomEnd(e.target.value)}
                />
                <button
                  disabled={busy || !customStart || !customEnd}
                  onClick={() => onPost("analytics", { start: customStart, end: customEnd })}
                >
                  Sync custom period
                </button>
                <button
                  disabled={busy || !ch.connected}
                  className="primary"
                  onClick={() => onPost("analytics", { days })}
                >
                  Sync {days}d
                </button>
                <button onClick={() => onModal("csv")}>Import CSV</button>
                <button onClick={() => onModal("report")}>Targeted report</button>
              </div>
            </div>
          </section>

          <div className="stats-6">
            {[
              ["Views", fmtNum(totals.views)],
              ["Engaged views", fmtNum(totals.engagedViews)],
              ["Watch time (hrs)", totals.watchMinutes != null ? (totals.watchMinutes / 60).toFixed(1) : "—"],
              ["Avg view duration (s)", totals.avgViewDuration ?? "—"],
              ["Avg % viewed", totals.avgViewPercentage != null ? `${totals.avgViewPercentage}%` : "—"],
              ["Likes / Comments / Shares", totals.views != null ? `${totals.likes || 0} / ${totals.comments || 0} / ${totals.shares || 0}` : "—"],
            ].map(([lbl, val]) => (
              <div className="mini-card" key={String(lbl)}>
                <small>{lbl}</small>
                <b>{val}</b>
              </div>
            ))}
          </div>

          <div className="pair-even">
            <section>
              <h2>Views over time</h2>
              <div style={{ width: "100%", height: 220 }}>
                <ResponsiveContainer>
                  <AreaChart data={daily}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.08)" />
                    <XAxis dataKey="day" tick={{ fontSize: 11, fill: "var(--muted)" }} />
                    <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} />
                    <Tooltip />
                    <Area type="monotone" dataKey="views" stroke="var(--accent)" fill="var(--tint)" />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </section>
            <section>
              <h2>Daily net subscriber growth</h2>
              <div style={{ width: "100%", height: 220 }}>
                <ResponsiveContainer>
                  <BarChart data={dailySubsData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.08)" />
                    <XAxis dataKey="day" tick={{ fontSize: 11, fill: "var(--muted)" }} />
                    <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} />
                    <Tooltip />
                    <Bar dataKey="net" fill="var(--accent)" />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </section>
          </div>

          <section>
            <div className="sectionhead">
              <div>
                <div className="eyebrow">PER-VIDEO RETENTION & DIAGNOSTICS</div>
                <h2>Video-level breakdown</h2>
              </div>
              {plateauVideos.length > 0 && (
                <select
                  aria-label="Select video"
                  value={activeVid?.youtube_id || ""}
                  onChange={(e) => setSelectedVideoId(e.target.value)}
                >
                  {plateauVideos.map((v) => (
                    <option key={v.youtube_id} value={v.youtube_id}>
                      {v.title} ({fmtNum(v.views)} views)
                    </option>
                  ))}
                </select>
              )}
            </div>
            {activeVid ? (
              <>
                <p>
                  <b>{activeVid.title}</b> — Views: <b>{fmtNum(activeVid.views)}</b> · AVD:{" "}
                  <b>{activeVid.avg_view_duration ?? "—"}s</b> · Avg %:{" "}
                  <b>{activeVid.avg_view_pct ?? "—"}%</b>
                </p>
                {retentionReport?.data?.rows?.length > 0 && (
                  <p className="muted-note">
                    Audience retention checkpoints: {retentionReport.data.rows.length} samples synced.
                  </p>
                )}
              </>
            ) : (
              <p className="muted-note">Sync analytics to inspect per-video retention and plateau diagnostics.</p>
            )}
          </section>

          <div className="pair-even">
            {renderTable("Traffic sources", traffic, ["insightTrafficSourceType", "views", "estimatedMinutesWatched"])}
            {renderTable("Geography", geography, ["country", "views", "estimatedMinutesWatched"])}
          </div>
          <div className="pair-even">
            {renderTable("Best performing Shorts", plateau.best_shorts || [], ["title", "views", "avg_view_pct"])}
            {renderTable("Demographics", demographics, ["ageGroup", "gender", "viewerPercentage"])}
          </div>
          {renderTable("Same-age upload performance (1h/6h/24h/48h/72h/7d)", findings, ["title", "hours", "views", "likes", "comments"])}
        </>
      )}

      {tab === "Research" && (
        <>
          <div className="pair-even">
            <section>
              <div className="sectionhead">
                <div>
                  <div className="eyebrow">AUTONOMOUS RESEARCH PIPELINE</div>
                  <h2>Niche & competitor scanner</h2>
                </div>
                <button
                  disabled={busy || !ch.connected}
                  className="primary"
                  onClick={() => onPost("research", { autonomous: true })}
                >
                  <Compass size={13} /> Run autonomous research
                </button>
              </div>
              <p className="muted-note">
                {ch.skill === "toon"
                  ? "Focus: toon animation, animated true stories, viral animated storytelling."
                  : `${ch.name} focus: Roblox animation, weird town rules, Gen Z storytelling, mystery & superpowers.`}
              </p>
            </section>

            <section>
              <div className="eyebrow">COMPETITOR WATCHLIST</div>
              <h2>Competitor @handles or UC IDs</h2>
              <textarea
                aria-label="Competitor handles"
                placeholder="@handle1&#10;@handle2"
                value={competitorInput}
                onChange={(e) => setCompetitorInput(e.target.value)}
              />
              <div className="actions" style={{ marginTop: 10 }}>
                <button
                  disabled={busy}
                  onClick={() => onPost("competitors", { competitors: competitorInput })}
                >
                  Save competitor list
                </button>
                <button disabled={busy} onClick={() => onModal("research")}>
                  Search keyword / @handle
                </button>
              </div>
            </section>
          </div>

          <section>
            <h2>Research history & breakout opportunities ({researchItems.length})</h2>
            {researchItems.map((r) => (
              <article key={r.id}>
                <div className="sectionhead">
                  <small>
                    {r.data?.creator || "Public"} · Query: {r.data?.query} · {r.data?.retrieved_at || r.created}
                  </small>
                  {r.data?.breakout && (
                    <span className="pill pill-ok">
                      Breakout · {r.data.multiple_of_peer_median}× median
                    </span>
                  )}
                </div>
                <h3>{r.title}</h3>
                <p>
                  Views: {fmtNum(r.data?.viewCount)} · Vel: {r.data?.views_per_hour ?? "—"}/hr · Eng:{" "}
                  {r.data?.engagement_pct ?? "—"}%
                </p>
                {r.source && (
                  <a target="_blank" rel="noreferrer" href={r.source}>
                    Watch on YouTube ↗
                  </a>
                )}
              </article>
            ))}
            {!researchItems.length && (
              <p className="muted-note">No saved research yet for {ch.name}.</p>
            )}
          </section>
        </>
      )}

      {tab === "Strategist" && (
        <>
          <section>
            <div className="sectionhead">
              <div>
                <div className="eyebrow">AI STRATEGIST · {ch.name.toUpperCase()}</div>
                <h2>Evidence-backed growth & concept engine</h2>
              </div>
              <span className={`pill ${aiCfg.configured ? "pill-ok" : "pill-warn"}`}>
                {aiCfg.configured ? `${aiCfg.provider}: ${aiCfg.active_model}` : "Configure AI in Settings"}
              </span>
            </div>
            <input
              aria-label="Optional strategy focus note"
              placeholder="Optional focus (e.g., boost retention past 75% on mystery Shorts)…"
              value={focusNote}
              onChange={(e) => setFocusNote(e.target.value)}
              style={{ width: "100%", marginBottom: 10 }}
            />
            <div className="btn-grid">
              {STRATEGIST_TASKS.map(([task, label]) => (
                <button
                  key={task}
                  disabled={busy}
                  className={task === "full_strategy_cycle" ? "primary" : ""}
                  onClick={() => onPost("strategist", { task, note: focusNote })}
                >
                  <Sparkles size={13} /> {label}
                </button>
              ))}
              <button
                disabled={busy}
                onClick={async () => {
                  onNotice("Benchmarking configured AI providers…");
                  const r = await fetch(`/api/channels/${ch.id}/benchmark`, {
                    method: "POST",
                    headers: { "x-channel-desk": "local", "Content-Type": "application/json" },
                    body: JSON.stringify({}),
                  });
                  const j = await r.json();
                  if (!r.ok) return onNotice(j.detail || "Benchmark failed.");
                  await onRefresh();
                  onNotice("AI provider benchmark complete.");
                }}
              >
                <FlaskConical size={13} /> Benchmark AI Providers
              </button>
              <button disabled={busy} onClick={() => onPost("daily_report", {})}>
                Daily Growth Report
              </button>
              <button disabled={busy} onClick={() => onModal("experiment")}>
                Record Experiment
              </button>
              <button disabled={busy} onClick={() => onModal("decision")}>
                Review Recommendation
              </button>
            </div>
          </section>

          <section>
            <h2>Strategy history & structured decisions ({strategies.length})</h2>
            {strategies.map((r) => (
              <article key={r.id}>
                <div className="sectionhead">
                  <h3>{r.title}</h3>
                  <small>{r.created} · {r.kind}</small>
                </div>
                {renderStrategyResult(r)}
              </article>
            ))}
            {!strategies.length && (
              <p className="muted-note">No strategy cycles run for {ch.name} yet.</p>
            )}
          </section>

          {renderTable("Experiments", experiments, ["title", "data", "created"])}
        </>
      )}

      {tab === "Planner" && (
        <>
          <section>
            <div className="sectionhead">
              <div>
                <div className="eyebrow">CONTENT PLANNER · {ch.name.toUpperCase()}</div>
                <h2>Ideas & production triggers</h2>
              </div>
              <div className="actions">
                <button onClick={() => onModal("stage")}>Change Stage</button>
                <button onClick={() => onModal("script")}>
                  <NotebookPen size={13} /> Write Script
                </button>
                <button className="primary" onClick={() => onModal("idea")}>
                  <BookOpen size={13} /> New Idea
                </button>
              </div>
            </div>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Title</th>
                    <th>Category</th>
                    <th>Stage</th>
                    <th>Planned</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {ideas
                    .filter((i) => JSON.stringify(i).toLowerCase().includes(query.toLowerCase()))
                    .map((i) => (
                      <tr key={i.id}>
                        <td>{i.title}</td>
                        <td>{i.category || "—"}</td>
                        <td><span className="pill">{i.stage}</span></td>
                        <td>{i.planned || "—"}</td>
                        <td>
                          <div className="actions">
                            {i.stage !== "APPROVED" && (
                              <button
                                disabled={busy}
                                onClick={() => onPost("stage", { idea: i.id, stage: "APPROVED" })}
                              >
                                Approve
                              </button>
                            )}
                            {i.stage === "APPROVED" && (
                              <>
                                <button
                                  disabled={busy}
                                  className="primary"
                                  onClick={() => onPost("generate", { idea: i.id })}
                                >
                                  <Play size={12} /> Full Generate
                                </button>
                                <button
                                  disabled={busy}
                                  onClick={() =>
                                    onPost("generate", {
                                      idea: i.id,
                                      draft: true,
                                      diagnostic_draft: true,
                                    })
                                  }
                                >
                                  Diagnostic Draft
                                </button>
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
              {!ideas.length && (
                <p className="muted-note">No content ideas planned yet for {ch.name}.</p>
              )}
            </div>
          </section>

          {renderTable("Script Studio versions", scripts, ["title", "body", "scenes", "hooks", "created"])}
        </>
      )}
    </>
  );
}
