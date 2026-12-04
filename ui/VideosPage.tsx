import React, { useState } from "react";
import {
  CheckCircle2,
  Film,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Upload,
} from "lucide-react";
import { Row, WorkspaceProps } from "./types";
import { asText, fmtNum, fmtTime, parseJson } from "./utils";

const STATUS_FILTERS = [
  "All",
  "Generated",
  "Quality Review",
  "Scheduled",
  "Published",
  "Failed",
] as const;

export function VideosPage({
  cid,
  ch,
  data,
  query,
  busy,
  onSelectChannel,
  onModal,
  onPost,
  onImportMedia,
}: WorkspaceProps) {
  const [statusFilter, setStatusFilter] = useState<(typeof STATUS_FILTERS)[number]>("All");
  const [selectedVideoId, setSelectedVideoId] = useState<number | null>(null);

  const channels = (data.channels || []) as Row[];
  const videos = (data.videos || []) as Row[];
  const jobs = (data.jobs || []) as Row[];
  const published = (data.published || []) as Row[];
  const creativeReviews = (data.creative_reviews || []) as Row[];

  const uploadByVideo = new Map<number, Row>();
  jobs
    .filter((j) => j.kind === "Upload" && j.video)
    .forEach((j) => {
      if (!uploadByVideo.has(j.video)) uploadByVideo.set(j.video, j);
    });

  const reviewsForVideo = (vid: number) =>
    creativeReviews.filter((r) => r.video === vid);

  function lifecycleOf(v: Row): string {
    const up = uploadByVideo.get(v.id);
    if (v.qc_status === "Failed" || v.creative_status === "Failed") return "Failed";
    if (up?.remote && up.state === "Done") return "Published";
    if (up && ["Queued", "Running"].includes(up.state)) return "Scheduled";
    if (v.creative_status === "NeedsCorrection" || !v.creative_status || v.creative_status === "Pending") {
      return "Quality Review";
    }
    return "Generated";
  }

  const filtered = videos.filter((v) => {
    const matchesSearch = `${v.title} ${v.qc_status} ${v.creative_status}`
      .toLowerCase()
      .includes(query.toLowerCase());
    if (!matchesSearch) return false;
    if (statusFilter === "All") return true;
    return lifecycleOf(v) === statusFilter;
  });

  const activeVideo =
    filtered.find((v) => v.id === selectedVideoId) || filtered[0] || null;
  const activeQc = activeVideo ? parseJson<Row>(activeVideo.qc_report, {}) : {};
  const activeReviews = activeVideo ? reviewsForVideo(activeVideo.id) : [];
  const latestReview = activeReviews[0] || null;
  const minScore = Number(ch.quality_min_score || 80);

  function canPublishAnyway(v: Row): boolean {
    if (!v || !ch.connected || !ch.public) return false;
    if (v.qc_status === "TestOnly" || v.creative_status === "TestOnly") return false;
    const up = uploadByVideo.get(v.id);
    if (up && up.state !== "Cancelled") return false;
    const lowScore = v.creative_score != null && Number(v.creative_score) < minScore;
    return v.creative_status !== "Passed" || v.qc_status !== "Passed" || lowScore;
  }

  const uploadHistory = jobs.filter((j) => j.kind === "Upload");

  return (
    <>
      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">VIDEO LIBRARY & QUALITY GATE · {ch.name.toUpperCase()}</div>
            <h2>Filter by channel & lifecycle</h2>
          </div>
          <div className="actions">
            {onImportMedia && (
              <button disabled={busy} onClick={onImportMedia}>
                <Film size={13} /> Import MP4
              </button>
            )}
            <button disabled={busy} onClick={() => onModal("generate")}>
              + Generate Video
            </button>
            <button disabled={busy} className="primary" onClick={() => onModal("upload")}>
              <Upload size={13} /> Queue Upload
            </button>
          </div>
        </div>

        <div className="pill-row" style={{ marginBottom: 10 }}>
          {channels.map((c) => (
            <button
              key={c.id}
              className={c.id === cid ? "primary" : ""}
              onClick={() => {
                setSelectedVideoId(null);
                onSelectChannel(c.id);
              }}
            >
              {c.name}
            </button>
          ))}
        </div>

        <div className="pill-row">
          {STATUS_FILTERS.map((st) => (
            <button
              key={st}
              className={statusFilter === st ? "primary" : ""}
              onClick={() => setStatusFilter(st)}
            >
              {st}
            </button>
          ))}
        </div>
      </section>

      {activeVideo ? (
        <div className="pair-even">
          <section>
            <div className="sectionhead">
              <div>
                <div className="eyebrow">VIDEO INSPECTOR · #{activeVideo.id}</div>
                <h2>{activeVideo.title}</h2>
              </div>
              <span
                className={`pill ${
                  activeVideo.creative_status === "Passed"
                    ? "pill-ok"
                    : activeVideo.creative_status === "Failed"
                      ? "pill-err"
                      : "pill-warn"
                }`}
              >
                {lifecycleOf(activeVideo)}
              </span>
            </div>

            <video
              key={activeVideo.id}
              controls
              preload="metadata"
              src={`/api/channels/${cid}/media/${activeVideo.id}`}
              style={{ width: "100%", maxHeight: 420, borderRadius: 10, background: "#000" }}
            />

            <div className="pill-row" style={{ marginTop: 10 }}>
              <span className="pill">
                {activeVideo.width} × {activeVideo.height}
              </span>
              <span className="pill">
                {activeVideo.duration ? `${Number(activeVideo.duration).toFixed(1)}s` : "—"}
              </span>
              <span className="pill">
                {activeVideo.audio ? "Audio present" : "Silent"}
              </span>
              <span className="pill">
                {(Number(activeVideo.size || 0) / (1024 * 1024)).toFixed(2)} MB
              </span>
              {activeVideo.parent_video_id && (
                <span className="pill pill-ok">
                  Corrected from #{activeVideo.parent_video_id}
                </span>
              )}
            </div>

            <div className="actions" style={{ marginTop: 12 }}>
              <button
                disabled={busy}
                className="primary"
                onClick={() => onPost("creative_review", { video: activeVideo.id })}
              >
                <Sparkles size={13} /> Run 12-Point Creative QC
              </button>
              <button
                disabled={busy}
                onClick={() => onPost("qc_check", { video: activeVideo.id })}
              >
                <RefreshCw size={13} /> Re-run Technical QC
              </button>
              <button disabled={busy} onClick={() => onModal("media_edit")}>
                Edit metadata
              </button>
              <button disabled={busy} onClick={() => onModal("upload")}>
                <Upload size={13} /> Prepare upload
              </button>
              {canPublishAnyway(activeVideo) && (
                <button
                  disabled={busy}
                  className="primary"
                  title="Override QC block and auto-schedule at the channel's decided publish time with full SEO title, description & tags"
                  onClick={() => onPost("publish_anyway", { video: activeVideo.id })}
                >
                  <Upload size={13} /> Publish Anyway
                </button>
              )}
            </div>
          </section>

          <section>
            <div className="sectionhead">
              <div>
                <div className="eyebrow">TECHNICAL & CREATIVE QUALITY REVIEW</div>
                <h2>
                  Creative Score:{" "}
                  {activeVideo.creative_score != null ? `${activeVideo.creative_score}/100` : "Not reviewed"}
                </h2>
              </div>
              <div className="pill-row">
                <span
                  className={`pill ${
                    activeVideo.qc_status === "Passed"
                      ? "pill-ok"
                      : activeVideo.qc_status === "Failed"
                        ? "pill-err"
                        : "pill-warn"
                  }`}
                >
                  {activeVideo.qc_status === "Passed" ? <ShieldCheck size={12} /> : <ShieldAlert size={12} />}
                  Tech: {activeVideo.qc_status || "Pending"}
                </span>
                <span
                  className={`pill ${
                    activeVideo.creative_status === "Passed"
                      ? "pill-ok"
                      : activeVideo.creative_status === "Failed"
                        ? "pill-err"
                        : "pill-warn"
                  }`}
                >
                  Creative: {activeVideo.creative_status || "Pending"}
                </span>
              </div>
            </div>

            {activeQc.issues?.length > 0 && (
              <div className="alert-list" style={{ marginBottom: 12 }}>
                {activeQc.issues.map((iss: string, idx: number) => (
                  <div key={idx} className="alert-item">
                    <ShieldAlert size={14} />
                    <span>{iss}</span>
                  </div>
                ))}
              </div>
            )}

            {latestReview ? (
              <div className="diagnosis-panel">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <b>Attempt #{latestReview.attempt} · {latestReview.status}</b>
                  <small className="muted-note">{fmtTime(latestReview.created, ch.timezone || "Asia/Kolkata")}</small>
                </div>

                {latestReview.rubric && Object.keys(latestReview.rubric).length > 0 && (
                  <>
                    <h4>12-Criterion Rubric Breakdown</h4>
                    <div className="mini-grid">
                      {Object.entries(latestReview.rubric).map(([k, val]) => (
                        <div key={k} className="mini-card">
                          <small>{k.replace(/_/g, " ")}</small>
                          <b>{typeof val === "number" ? `${val}/10` : asText(val)}</b>
                        </div>
                      ))}
                    </div>
                  </>
                )}

                {latestReview.issues?.length > 0 && (
                  <>
                    <h4>Detected Issues</h4>
                    <ul>
                      {(latestReview.issues as any[]).map((iss, idx) => (
                        <li key={idx}>{asText(iss)}</li>
                      ))}
                    </ul>
                  </>
                )}

                {latestReview.correction_instructions && (
                  <>
                    <h4>Targeted Correction Instructions</h4>
                    <p style={{ margin: 0, fontSize: 13 }}>{latestReview.correction_instructions}</p>
                  </>
                )}
              </div>
            ) : (
              <p className="muted-note">
                No multimodal creative review stored for this video yet. Click “Run 12-Point Creative QC” to inspect script, shots, audio & frames.
              </p>
            )}
          </section>
        </div>
      ) : (
        <section>
          <p className="muted-note">No videos match this filter in {ch.name}. Generate a video or import an MP4.</p>
        </section>
      )}

      <section>
        <h2>Generated & local library ({filtered.length})</h2>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Title</th>
                <th>Lifecycle</th>
                <th>Tech QC</th>
                <th>Creative QC</th>
                <th>Duration / Size</th>
                <th>Created</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((v) => (
                <tr
                  key={v.id}
                  className={activeVideo?.id === v.id ? "row-selected" : ""}
                  style={{ cursor: "pointer" }}
                  onClick={() => setSelectedVideoId(v.id)}
                >
                  <td>#{v.id}</td>
                  <td>{v.title}</td>
                  <td><span className="pill">{lifecycleOf(v)}</span></td>
                  <td>{v.qc_status || "Pending"}</td>
                  <td>
                    {v.creative_status || "Pending"}
                    {v.creative_score != null ? ` (${v.creative_score})` : ""}
                  </td>
                  <td>
                    {v.duration ? `${Number(v.duration).toFixed(1)}s` : "—"} ·{" "}
                    {(Number(v.size || 0) / (1024 * 1024)).toFixed(1)} MB
                  </td>
                  <td>{v.created}</td>
                  <td onClick={(e) => e.stopPropagation()}>
                    {canPublishAnyway(v) ? (
                      <button
                        disabled={busy}
                        onClick={() => onPost("publish_anyway", { video: v.id })}
                      >
                        Publish Anyway
                      </button>
                    ) : (
                      <span className="muted-note">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div className="pair-even">
        <section>
          <div className="sectionhead">
            <div>
              <div className="eyebrow">UPLOAD PIPELINE & SCHEDULED RELEASES</div>
              <h2>Upload history ({uploadHistory.length})</h2>
            </div>
          </div>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Job</th>
                  <th>Title</th>
                  <th>State</th>
                  <th>Schedule / Remote</th>
                </tr>
              </thead>
              <tbody>
                {uploadHistory.map((j) => {
                  const p = parseJson<Row>(j.payload, {});
                  return (
                    <tr key={j.id}>
                      <td>#{j.id}</td>
                      <td>{p.title || `Video #${j.video}`}</td>
                      <td>{j.state}</td>
                      <td>
                        {j.remote ? (
                          <a
                            href={`https://www.youtube.com/watch?v=${encodeURIComponent(j.remote)}`}
                            target="_blank"
                            rel="noreferrer"
                          >
                            {j.remote} ↗
                          </a>
                        ) : (
                          fmtTime(p.publishAt, ch.timezone || "Asia/Kolkata")
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {!uploadHistory.length && (
              <p className="muted-note">No uploads queued or executed for {ch.name}.</p>
            )}
          </div>
        </section>

        <section>
          <div className="sectionhead">
            <div>
              <div className="eyebrow">YOUTUBE LIVE PERFORMANCE</div>
              <h2>Synced published videos ({published.length})</h2>
            </div>
            <button disabled={busy || !ch.connected} onClick={() => onPost("analytics", { days: "28" })}>
              <CheckCircle2 size={13} /> Refresh performance
            </button>
          </div>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Views</th>
                  <th>Likes</th>
                  <th>AVD (s)</th>
                  <th>Avg %</th>
                  <th>Subs</th>
                </tr>
              </thead>
              <tbody>
                {published.slice(0, 20).map((p) => (
                  <tr key={p.youtube_id}>
                    <td>
                      <a
                        href={`https://www.youtube.com/watch?v=${encodeURIComponent(p.youtube_id)}`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {p.title}
                      </a>
                    </td>
                    <td>{fmtNum(p.views)}</td>
                    <td>{fmtNum(p.likes)}</td>
                    <td>{p.avg_view_duration ?? "—"}</td>
                    <td>{p.avg_view_pct != null ? `${p.avg_view_pct}%` : "—"}</td>
                    <td>{fmtNum(p.subs_gained)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!published.length && (
              <p className="muted-note">No synced YouTube videos loaded for {ch.name} yet.</p>
            )}
          </div>
        </section>
      </div>
    </>
  );
}
