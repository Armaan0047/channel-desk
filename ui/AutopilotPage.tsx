import React from "react";
import {
  Activity,
  AlertOctagon,
  AlertTriangle,
  Bot,
  CheckCircle2,
  OctagonX,
  PauseCircle,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  XCircle,
} from "lucide-react";
import { Row, WorkspaceProps } from "./types";
import { asText, fmtTime, parseJson } from "./utils";

export function AutopilotPage({
  ch,
  data,
  query,
  busy,
  onSelectChannel,
  onGo,
  onPost,
}: WorkspaceProps) {
  const channels = (data.channels || []) as Row[];
  const jobs = (data.jobs || []) as Row[];
  const activity = (data.activity || []) as Row[];
  const records = (data.records || []) as Row[];
  const creativeReviews = (data.creative_reviews || []) as Row[];
  const readiness = data.readiness || {};

  const activeChannels = channels.filter((c) => Boolean(c.autopilot_active || c.enabled)).length;
  const genJobs = jobs.filter((j) => j.kind === "Generation");
  const uploadJobs = jobs.filter((j) => j.kind === "Upload");
  const problemJobs = jobs.filter((j) => j.state === "Review" || Boolean(j.error));
  const blockedReviews = creativeReviews.filter((r) => ["Failed", "NeedsCorrection"].includes(r.status));

  const decisions = records.filter((r) =>
    ["Accepted recommendation", "Rejected recommendation", "Strategy", "Recommendation"].includes(r.kind),
  );

  const filteredActivity = activity.filter((a) =>
    `${a.message} ${a.created}`.toLowerCase().includes(query.toLowerCase()),
  );

  return (
    <>
      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">AUTONOMOUS GROWTH ENGINE · ALL CHANNELS</div>
            <h2>Master autopilot controls ({activeChannels}/{channels.length} active)</h2>
          </div>
          <div className="actions">
            <button
              disabled={busy}
              className="primary"
              onClick={() => onPost("autopilot_all", { enabled: true })}
            >
              <Play size={13} /> Start Autopilot (All)
            </button>
            <button disabled={busy} onClick={() => onPost("autopilot_all", { enabled: false })}>
              <PauseCircle size={13} /> Pause All
            </button>
            <button
              disabled={busy}
              onClick={() => onPost("pause", { paused: !data.paused })}
              style={!data.paused ? { borderColor: "#8b3a42", color: "#f38ba8" } : undefined}
            >
              <OctagonX size={13} /> {data.paused ? "Resume Job Queue" : "Emergency Stop"}
            </button>
          </div>
        </div>

        <div className="pill-row">
          <span className={`pill ${data.paused ? "pill-warn" : "pill-ok"}`}>
            Job Queue: {data.paused ? "PAUSED (Emergency / Safety Stop)" : "Running"}
          </span>
          <span className={`pill ${readiness.ai_configured ? "pill-ok" : "pill-err"}`}>
            AI Provider: {data.ai_config?.provider} ({data.ai_config?.active_model || "default"})
          </span>
          <span className={`pill ${ch.public ? "pill-err" : "pill-ok"}`}>
            Public Upload Gate: {ch.public ? "Authorized (Live Public)" : "Protected (Private-only gate)"}
          </span>
          {data.resources && (
            <>
              <span className="pill">
                RAM: {data.resources.ram_avail_mb ? `${(data.resources.ram_avail_mb / 1024).toFixed(1)} GB free` : "—"}
              </span>
              <span className="pill">
                Disk: {data.resources.disk_free_gb ?? "—"} GB free
              </span>
              <span className="pill">
                CPU/GPU: {data.resources.cpu_count}c · {data.resources.gpu || "CPU"}
              </span>
            </>
          )}
        </div>
      </section>

      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">INDEPENDENT CHANNEL AUTOPILOTS</div>
            <h2>Per-channel status, stage & next task</h2>
          </div>
        </div>

        <div className="channel-grid">
          {channels.map((c) => {
            const autoOn = Boolean(c.autopilot_active || c.enabled);
            const active = c.id === ch.id;
            return (
              <section
                key={c.id}
                className={active ? "channel-card-active" : ""}
                style={{ margin: 0 }}
              >
                <div className="channel-card-head">
                  {c.avatar_url ? (
                    <img src={c.avatar_url} alt={c.name} className="avatar" />
                  ) : (
                    <span className="avatar-fallback">{(c.name || "C")[0]}</span>
                  )}
                  <div>
                    <h3>{c.name}</h3>
                    <small>
                      {c.skill === "toon" ? "Toon Animation Skill" : c.skill === "roblox" ? "Roblox Studio Skill" : c.skill} ·{" "}
                      {c.public ? "Public enabled" : "Private gate"}
                    </small>
                  </div>
                  <span className={`pill ${autoOn ? "pill-ok" : "pill-warn"}`}>
                    {autoOn ? "Running" : "Paused"}
                  </span>
                </div>

                <div className="mini-card">
                  <small>CURRENT WORKFLOW STAGE</small>
                  <b>{c.current_stage || "Idle"}</b>
                  <span style={{ fontSize: 12 }}>{c.human_status || "Awaiting next instruction."}</span>
                  <small className="muted-note">Next task: {c.next_task || "None queued"}</small>
                  {c.last_decision && (
                    <small className="muted-note">Last decision: {c.last_decision}</small>
                  )}
                </div>

                <div className="pill-row">
                  <span className="pill">Windows: {c.publishing_windows || c.window} IST</span>
                  <span className="pill">AI budget: {c.ai_limit || 0}/day</span>
                  <span className="pill">Cap: {c.daily_limit || 1}/day</span>
                  <span className="pill">Max queue: {c.max_queued || 5}</span>
                </div>

                <div className="actions">
                  {!active && (
                    <button onClick={() => onSelectChannel(c.id)}>Inspect {c.name}</button>
                  )}
                  {active && (
                    <>
                      <button
                        disabled={busy || !c.connected}
                        className={autoOn ? "" : "primary"}
                        onClick={() => onPost("autopilot_toggle", { enabled: !autoOn })}
                      >
                        {autoOn ? <PauseCircle size={13} /> : <Play size={13} />}
                        {autoOn ? " Pause" : " Start"}
                      </button>
                      <button
                        disabled={busy || !c.connected}
                        onClick={() => onPost("autopilot_run_now", {})}
                      >
                        <RefreshCw size={13} /> Run cycle now
                      </button>
                    </>
                  )}
                </div>
                {active && c.ai_limit <= 0 && !autoOn && (
                  <small className="muted-note">
                    Tip: Daily AI budget is 0. Use Start Autopilot (All) or set AI budget in Settings before single-channel Start.
                  </small>
                )}
              </section>
            );
          })}
        </div>
      </section>

      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">ACTIVE PIPELINE · {ch.name.toUpperCase()}</div>
            <h2>Research, generation, creative review & upload progress</h2>
          </div>
          <div className="actions">
            <button onClick={() => onGo("Videos")}>Inspect in Videos</button>
            <button onClick={() => onGo("Channels")}>Open Strategy</button>
          </div>
        </div>

        <div className="stats-6">
          <div className="mini-card">
            <small>Research Records</small>
            <b>{records.filter((r) => r.kind === "Research").length}</b>
          </div>
          <div className="mini-card">
            <small>Strategy Cycles</small>
            <b>{records.filter((r) => r.kind === "Strategy").length}</b>
          </div>
          <div className="mini-card">
            <small>Active Generations</small>
            <b>{genJobs.filter((j) => ["Queued", "Running"].includes(j.state)).length}</b>
          </div>
          <div className="mini-card">
            <small>Creative Reviews</small>
            <b>{creativeReviews.length}</b>
          </div>
          <div className="mini-card">
            <small>Scheduled Uploads</small>
            <b>{uploadJobs.filter((j) => ["Queued", "Running"].includes(j.state)).length}</b>
          </div>
          <div className="mini-card">
            <small>Needs Attention</small>
            <b>{problemJobs.length + blockedReviews.length}</b>
          </div>
        </div>

        <div className="scroll" style={{ marginTop: 12 }}>
          <table>
            <thead>
              <tr>
                <th>Job</th>
                <th>Stage</th>
                <th>State</th>
                <th>Progress</th>
                <th>Target / Error</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {jobs.slice(0, 15).map((j) => {
                const payload = parseJson<Row>(j.payload, {});
                return (
                  <tr key={j.id}>
                    <td>{j.kind} #{j.id}</td>
                    <td>{j.skill || payload.privacyStatus || "—"}</td>
                    <td>
                      <span
                        className={`pill ${
                          j.state === "Done"
                            ? "pill-ok"
                            : j.state === "Review"
                              ? "pill-err"
                              : "pill-warn"
                        }`}
                      >
                        {j.state}
                      </span>
                    </td>
                    <td>{j.progress ?? 0}%</td>
                    <td>{j.error || payload.title || j.remote || "—"}</td>
                    <td>
                      <div className="actions">
                        {j.state === "Review" && j.kind === "Generation" && (
                          <button disabled={busy} onClick={() => onPost("retry", { job: j.id })}>
                            <RotateCcw size={12} /> Retry
                          </button>
                        )}
                        {["Queued", "Running"].includes(j.state) && (
                          <button disabled={busy} onClick={() => onPost("cancel", { job: j.id })}>
                            <XCircle size={12} /> Cancel
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!jobs.length && <p className="muted-note">No pipeline jobs queued for {ch.name} yet.</p>}
        </div>
      </section>

      <div className="pair-even">
        <section>
          <div className="sectionhead">
            <div>
              <div className="eyebrow">HUMAN-READABLE AI FEED · {ch.name.toUpperCase()}</div>
              <h2>Live agent activity</h2>
            </div>
          </div>
          <div className="checklist">
            {filteredActivity.slice(0, 25).map((a) => (
              <div key={a.id} className="mini-card">
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                  <span style={{ fontSize: 13 }}>
                    <Activity size={12} /> {a.message}
                  </span>
                  <small className="muted-note">{fmtTime(a.created, ch.timezone || "Asia/Kolkata")}</small>
                </div>
              </div>
            ))}
            {!filteredActivity.length && (
              <p className="muted-note">No activity events logged yet for {ch.name}.</p>
            )}
          </div>
        </section>

        <section>
          <div className="sectionhead">
            <div>
              <div className="eyebrow">DECISIONS & BLOCKERS</div>
              <h2>Recent decisions & errors ({problemJobs.length + blockedReviews.length} alerts)</h2>
            </div>
          </div>

          {(problemJobs.length > 0 || blockedReviews.length > 0) && (
            <div className="alert-list" style={{ marginBottom: 12 }}>
              {problemJobs.map((j) => (
                <div key={`err-${j.id}`} className="alert-item">
                  <AlertOctagon size={15} />
                  <div style={{ flex: 1 }}>
                    <div style={{ fontWeight: 600 }}>{j.kind} #{j.id} · {j.state}</div>
                    <small className="muted-note">{j.error || "Requires manual inspection."}</small>
                  </div>
                  {j.kind === "Generation" && j.state === "Review" && (
                    <button disabled={busy} onClick={() => onPost("retry", { job: j.id })}>Retry</button>
                  )}
                </div>
              ))}
              {blockedReviews.map((r) => (
                <div key={`qc-${r.id}`} className="alert-item">
                  <AlertTriangle size={15} />
                  <div style={{ flex: 1 }}>
                    <div style={{ fontWeight: 600 }}>
                      Creative QC {r.status} · Video #{r.video} (Score {r.score}/100)
                    </div>
                    <small className="muted-note">
                      {(r.issues || [])
                        .slice(0, 2)
                        .map((iss: any) => (typeof iss === "string" ? iss : iss?.issue || asText(iss)))
                        .join(" | ") || r.correction_instructions}
                    </small>
                  </div>
                  <button onClick={() => onGo("Videos")}>Review</button>
                </div>
              ))}
            </div>
          )}

          <div className="checklist">
            {decisions.slice(0, 8).map((d) => (
              <div key={d.id} className="mini-card">
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  {d.kind.includes("Rejected") ? (
                    <AlertTriangle size={13} />
                  ) : (
                    <Sparkles size={13} />
                  )}
                  <b>{d.title}</b>
                </div>
                <small className="muted-note">
                  {asText(
                    d.data?.note ||
                      d.data?.result?.selected_concept?.title ||
                      d.data?.result?.diagnosis?.summary ||
                      d.data?.prompt ||
                      d.kind,
                  )}
                </small>
              </div>
            ))}
            {!decisions.length && (
              <p className="muted-note">No agent decisions recorded yet for {ch.name}.</p>
            )}
          </div>
        </section>
      </div>
    </>
  );
}
