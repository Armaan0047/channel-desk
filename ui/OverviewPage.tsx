import React, { useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  Bot,
  CalendarClock,
  CheckCircle2,
  Clapperboard,
  PauseCircle,
  Play,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { HealthBadge } from "./HealthBadge";
import { Row, WorkspaceProps } from "./types";
import { asText, fmtNum, fmtTime, isTodayLocal, parseJson } from "./utils";

export function OverviewPage({
  ch,
  data,
  days,
  setDays,
  busy,
  onSelectChannel,
  onGo,
  onPost,
}: WorkspaceProps) {
  const [chartScope, setChartScope] = useState<"channel" | "portfolio">("channel");

  const channels = (data.channels || []) as Row[];
  const portfolio = (data.portfolio || []) as Row[];
  const records = (data.records || []) as Row[];
  const jobs = (data.jobs || []) as Row[];
  const videos = (data.videos || []) as Row[];
  const published = (data.published || []) as Row[];
  const aiCfg = data.ai_config || {};
  const readiness = data.readiness || {};

  const report =
    records.find((r) => r.kind === "Analytics" && r.data?.days === +days) ||
    records.find((r) => r.kind === "Analytics");
  const daily = (report?.data?.daily || []) as Row[];
  const totals = report?.data?.totals || {};

  const dailySeries = daily.map((d: Row) => ({
    day: String(d.day || "").slice(5),
    views: d.views || 0,
    subs: (d.subscribersGained || 0) - (d.subscribersLost || 0),
  }));

  const portfolioSeries = portfolio.map((p: Row) => ({
    name: p.name,
    views: p.window_views ?? p.total_views ?? 0,
    subs: p.subscriber_count ?? 0,
  }));

  const activeAutopilotCount = channels.filter((c) => Boolean(c.autopilot_active || c.enabled)).length;
  const activeGenJobs = jobs.filter((j) => ["Queued", "Running"].includes(j.state) && j.kind === "Generation");
  const scheduledUploads = jobs
    .filter((j) => j.kind === "Upload" && ["Queued", "Running"].includes(j.state))
    .map((j) => {
      const p = parseJson<Row>(j.payload, {});
      return { ...j, title: p.title || j.video || `Upload #${j.id}`, publishAt: p.publishAt };
    });

  const tz = ch.timezone || "Asia/Kolkata";
  const completedToday = published.filter((p) => isTodayLocal(p.published, tz));

  const latestStrategy = records.find((r) => ["Strategy", "Recommendation"].includes(r.kind));
  const latestDailyReport = (data.daily_reports || [])[0];

  // Problems requiring attention across active channel & system
  const alerts: { label: string; detail: string; target: string }[] = [];
  if (data.paused) {
    alerts.push({
      label: "Upload queue paused (Safety Mode)",
      detail: "Uploads are paused locally so no video leaves this computer unexpectedly.",
      target: "Autopilot",
    });
  }
  channels.forEach((c) => {
    const h = parseJson<Row>(c.health_json, {});
    if (!c.connected || h.error) {
      alerts.push({
        label: `${c.name}: YouTube API attention needed`,
        detail: h.error || "Authorize YouTube connection in Settings.",
        target: "Settings",
      });
    }
  });
  jobs
    .filter((j) => j.state === "Review" || j.error)
    .slice(0, 4)
    .forEach((j) => {
      alerts.push({
        label: `${ch.name} ${j.kind} #${j.id} in ${j.state}`,
        detail: j.error || "Inspect job in Autopilot.",
        target: "Autopilot",
      });
    });
  videos
    .filter((v) => v.creative_status === "Failed" || v.qc_status === "Failed")
    .slice(0, 4)
    .forEach((v) => {
      alerts.push({
        label: `Video held by QC: ${v.title}`,
        detail: `Technical: ${v.qc_status || "Pending"} · Creative: ${v.creative_status || "Pending"}`,
        target: "Videos",
      });
    });
  if (!aiCfg.configured) {
    alerts.push({
      label: "Primary AI provider needs setup",
      detail: `Active provider (${aiCfg.provider}) is not ready.`,
      target: "Settings",
    });
  }

  return (
    <>
      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">3-CHANNEL OVERVIEW · PORTFOLIO COMMAND</div>
            <h2>All managed channels</h2>
          </div>
          <div className="actions">
            <select aria-label="Period preset" value={days} onChange={(e) => setDays(e.target.value)}>
              {[7, 14, 28, 90].map((n) => (
                <option key={n} value={String(n)}>
                  Last {n} days
                </option>
              ))}
            </select>
            <button disabled={busy || !ch.connected} onClick={() => onPost("analytics", { days })}>
              <RefreshCw size={13} /> Sync {ch.name}
            </button>
            <button className="primary" onClick={() => onGo("Autopilot")}>
              <Bot size={13} /> Autopilot ({activeAutopilotCount}/{channels.length} active)
            </button>
          </div>
        </div>

        <div className="channel-grid">
          {channels.map((c) => {
            const p = portfolio.find((item) => item.id === c.id) || {};
            const h = parseJson<Row>(c.health_json, {});
            const active = c.id === ch.id;
            const autoOn = Boolean(c.autopilot_active || c.enabled);
            return (
              <section
                key={c.id}
                className={active ? "channel-card-active" : ""}
                style={{ margin: 0 }}
              >
                <div className="channel-card-head">
                  {c.avatar_url ? (
                    <img src={c.avatar_url} alt={c.youtube_title || c.name} className="avatar" />
                  ) : (
                    <span className="avatar-fallback">{(c.name || "C")[0]}</span>
                  )}
                  <div>
                    <h3>{c.name}</h3>
                    <small>{c.youtube_title || c.niche}</small>
                  </div>
                  <span className={`pill ${autoOn ? "pill-ok" : "pill-warn"}`}>
                    {autoOn ? "Autopilot ON" : "Paused"}
                  </span>
                </div>

                <div className="channel-card-metrics">
                  <div>
                    <small>Subscribers</small>
                    <b>{fmtNum(c.subscriber_count ?? p.subscriber_count)}</b>
                  </div>
                  <div>
                    <small>Total Views</small>
                    <b>{fmtNum(c.total_views ?? p.total_views)}</b>
                  </div>
                  <div>
                    <small>{days}d Views</small>
                    <b>{fmtNum(p.window_views)}</b>
                  </div>
                </div>

                <div className="mini-card">
                  <small>STATUS · {c.current_stage || "Idle"}</small>
                  <span style={{ fontSize: 12 }}>{c.human_status || "Ready for next strategy or production step."}</span>
                  {c.next_task && <small className="muted-note">Next: {c.next_task}</small>}
                </div>

                <div className="pill-row">
                  <HealthBadge label="Data" state={h.data_api} />
                  <HealthBadge label="Analytics" state={h.analytics_api} />
                  <HealthBadge label="Upload" state={h.publishing_auth} />
                  <span className="pill">{c.public ? "Public" : "Private gate"}</span>
                </div>

                <div className="actions">
                  <button
                    onClick={() => {
                      onSelectChannel(c.id);
                      onGo("Channels");
                    }}
                  >
                    Open workspace <ArrowUpRight size={13} />
                  </button>
                  {!active && (
                    <button onClick={() => onSelectChannel(c.id)}>Focus</button>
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
              <div className="eyebrow">GROWTH METRICS · {ch.name.toUpperCase()}</div>
              <h2>Views & subscriber trajectory ({days}d)</h2>
            </div>
            <div className="actions">
              <button
                className={chartScope === "channel" ? "primary" : ""}
                onClick={() => setChartScope("channel")}
              >
                {ch.name} daily
              </button>
              <button
                className={chartScope === "portfolio" ? "primary" : ""}
                onClick={() => setChartScope("portfolio")}
              >
                All 3 channels
              </button>
            </div>
          </div>

          <div className="stats-6" style={{ marginBottom: 14 }}>
            <div className="mini-card">
              <small>Window Views</small>
              <b>{fmtNum(totals.views)}</b>
            </div>
            <div className="mini-card">
              <small>Engaged Views</small>
              <b>{fmtNum(totals.engagedViews)}</b>
            </div>
            <div className="mini-card">
              <small>Avg % Viewed</small>
              <b>{totals.avgViewPercentage != null ? `${totals.avgViewPercentage}%` : "—"}</b>
            </div>
            <div className="mini-card">
              <small>Net Subs</small>
              <b>
                {totals.subscribersGained != null
                  ? fmtNum((totals.subscribersGained || 0) - (totals.subscribersLost || 0))
                  : "—"}
              </b>
            </div>
          </div>

          {chartScope === "channel" && dailySeries.length > 0 ? (
            <div style={{ width: "100%", height: 220 }}>
              <ResponsiveContainer>
                <AreaChart data={dailySeries}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.08)" />
                  <XAxis dataKey="day" tick={{ fontSize: 11, fill: "var(--muted)" }} />
                  <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "var(--panel)",
                      borderColor: "var(--edge-strong)",
                      color: "var(--text)",
                      borderRadius: 10,
                    }}
                  />
                  <Area type="monotone" dataKey="views" stroke="var(--accent)" strokeWidth={2} fill="var(--tint)" />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          ) : chartScope === "portfolio" && portfolioSeries.length > 0 ? (
            <div style={{ width: "100%", height: 220 }}>
              <ResponsiveContainer>
                <AreaChart data={portfolioSeries}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.08)" />
                  <XAxis dataKey="name" tick={{ fontSize: 11, fill: "var(--muted)" }} />
                  <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "var(--panel)",
                      borderColor: "var(--edge-strong)",
                      color: "var(--text)",
                      borderRadius: 10,
                    }}
                  />
                  <Area type="monotone" dataKey="views" stroke="var(--accent)" strokeWidth={2} fill="var(--tint)" />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <p className="muted-note">No daily analytics snapshots loaded for {ch.name} in this window. Click Sync {ch.name}.</p>
          )}
        </section>

        <section>
          <div className="sectionhead">
            <div>
              <div className="eyebrow">PRODUCTION & SCHEDULE · {ch.name.toUpperCase()}</div>
              <h2>Today’s uploads & active generation</h2>
            </div>
            <button onClick={() => onGo("Videos")}>Open Videos</button>
          </div>

          <div className="mini-grid" style={{ marginTop: 0 }}>
            <div className="mini-card">
              <small><CheckCircle2 size={12} /> TODAY’S COMPLETED UPLOADS</small>
              <b>{completedToday.length}</b>
              <small className="muted-note">
                {completedToday.length
                  ? completedToday.map((v) => v.title).slice(0, 2).join(" · ")
                  : "No videos published today."}
              </small>
            </div>
            <div className="mini-card">
              <small><CalendarClock size={12} /> UPCOMING SCHEDULED</small>
              <b>{scheduledUploads.length}</b>
              <small className="muted-note">
                {scheduledUploads.length
                  ? `${scheduledUploads[0].title} (${fmtTime(scheduledUploads[0].publishAt, tz)})`
                  : "Queue empty / safety paused."}
              </small>
            </div>
            <div className="mini-card">
              <small><Clapperboard size={12} /> GENERATION JOBS</small>
              <b>{activeGenJobs.length} running / queued</b>
              <small className="muted-note">
                {activeGenJobs.length
                  ? `Job #${activeGenJobs[0].id}: ${activeGenJobs[0].state} (${activeGenJobs[0].progress || 0}%)`
                  : `${videos.length} rendered videos in library`}
              </small>
            </div>
          </div>

          <div className="diagnosis-panel" style={{ marginTop: 12 }}>
            <h4><Sparkles size={12} /> Latest AI growth finding</h4>
            {latestStrategy ? (
              <p style={{ margin: 0, fontSize: 13 }}>
                <b>{latestStrategy.title}:</b>{" "}
                {asText(
                  latestStrategy.data?.result?.diagnosis?.summary ||
                    latestStrategy.data?.result?.strategy_summary ||
                    latestStrategy.data?.result?.plan_summary ||
                    latestStrategy.data?.selected_concept ||
                    "Run a strategy cycle in Channels → AI Strategist for fresh recommendations.",
                )}
              </p>
            ) : latestDailyReport ? (
              <p style={{ margin: 0, fontSize: 13 }}>
                {asText(latestDailyReport.data?.summary || latestDailyReport.summary)}
              </p>
            ) : (
              <p className="muted-note" style={{ margin: 0 }}>
                No strategy findings recorded yet for {ch.name}.
              </p>
            )}
          </div>
        </section>
      </div>

      <div className="pair-even">
        <section>
          <div className="sectionhead">
            <div>
              <div className="eyebrow">OVERALL AUTOMATION STATUS</div>
              <h2>Autonomous system controls</h2>
            </div>
            <div className="actions">
              <button
                disabled={busy}
                onClick={() => onPost("autopilot_all", { enabled: activeAutopilotCount === 0 })}
              >
                {activeAutopilotCount > 0 ? <PauseCircle size={13} /> : <Play size={13} />}
                {activeAutopilotCount > 0 ? " Pause all channels" : " Start all channels"}
              </button>
              <button className="primary" onClick={() => onGo("Autopilot")}>
                Open Autopilot
              </button>
            </div>
          </div>
          <div className="pill-row">
            <span className={`pill ${readiness.fully_automatic_ready ? "pill-ok" : "pill-warn"}`}>
              Readiness ({ch.name}): {readiness.fully_automatic_ready ? "Ready" : "Gated"}
            </span>
            <span className={`pill ${aiCfg.configured ? "pill-ok" : "pill-err"}`}>
              AI Brain: {aiCfg.provider} ({aiCfg.active_model || "default"})
            </span>
            <span className={`pill ${data.paused ? "pill-warn" : "pill-ok"}`}>
              Queue: {data.paused ? "Safety Paused" : "Active"}
            </span>
            <span className="pill">
              Public gate: {ch.public ? "LIVE PUBLIC" : "OFF (Safe dev mode)"}
            </span>
          </div>
        </section>

        <section>
          <div className="sectionhead">
            <div>
              <div className="eyebrow">PROBLEMS REQUIRING ATTENTION</div>
              <h2>Alerts & blockers ({alerts.length})</h2>
            </div>
          </div>
          {alerts.length > 0 ? (
            <div className="alert-list">
              {alerts.map((a, idx) => (
                <button key={idx} className="alert-item" onClick={() => onGo(a.target)}>
                  {a.label.includes("QC") ? <ShieldAlert size={15} /> : <AlertTriangle size={15} />}
                  <div>
                    <div style={{ fontWeight: 600 }}>{a.label}</div>
                    <small className="muted-note">{a.detail}</small>
                  </div>
                </button>
              ))}
            </div>
          ) : (
            <p className="muted-note">
              <TrendingUp size={14} /> No active errors or QC blockers across connected channels.
            </p>
          )}
        </section>
      </div>
    </>
  );
}
