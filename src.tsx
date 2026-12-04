import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  AudioLines,
  Clapperboard,
  FileVideo,
  LayoutDashboard,
  Menu,
  Moon,
  Network,
  Radio,
  Search,
  Settings,
  Sun,
  Workflow,
} from "lucide-react";
import { groups, pages, pageFromHash } from "./navigation";
import { Field, Row } from "./ui/types";
import { OverviewPage } from "./ui/OverviewPage";
import { ChannelsWorkspace } from "./ui/ChannelsWorkspace";
import { AutopilotPage } from "./ui/AutopilotPage";
import { LiveStatusPage } from "./ui/LiveStatusPage";
import { VideosPage } from "./ui/VideosPage";
import { SettingsPage } from "./ui/SettingsPage";
import "./style.css";

const icons = [
  LayoutDashboard,
  Network,
  Workflow,
  Radio,
  FileVideo,
  Settings,
];

const stages =
  "IDEA RESEARCHED SCRIPTED APPROVED GENERATING GENERATED QUALITY_CHECK READY SCHEDULED PUBLISHED ANALYZED".split(
    " ",
  );

function App() {
  const [page, P] = useState(pageFromHash(location.hash)),
    [cid, C] = useState(1),
    [data, D] = useState<Row | null>(null),
    [dialog, M] = useState(""),
    [notice, N] = useState(""),
    [busy, B] = useState(false),
    [small, S] = useState(false),
    [theme, T] = useState(localStorage.theme || "dark"),
    [days, Y] = useState("28"),
    [query, Q] = useState("");
  const credentialFile = useRef<HTMLInputElement>(null),
    file = useRef<HTMLInputElement>(null),
    active = useRef(cid);
  active.current = cid;

  async function refresh() {
    const id = cid;
    try {
      const r = await fetch("/api/workspace/" + id + "?days=" + days);
      if (!r.ok) throw Error();
      const d = await r.json();
      if (active.current === id) D(d);
    } catch {
      N("Could not load the local service.");
    }
  }

  useEffect(() => {
    refresh();
    const e = new EventSource("/api/events");
    e.onmessage = refresh;
    return () => e.close();
  }, [cid, days]);

  useEffect(() => {
    const f = () => {
      P(pageFromHash(location.hash));
      Q("");
      M("");
    };
    window.addEventListener("hashchange", f);
    return () => window.removeEventListener("hashchange", f);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.theme = theme;
  }, [theme]);

  useEffect(() => {
    if (notice) {
      const t = setTimeout(() => N(""), 6500);
      return () => clearTimeout(t);
    }
  }, [notice]);

  async function post(action: string, fields: Row = {}, media?: File) {
    B(true);
    try {
      let body: any = JSON.stringify({ action, fields }),
        headers: Record<string, string> = {
          "x-channel-desk": "local",
          "Content-Type": "application/json",
        };
      if (media) {
        delete headers["Content-Type"];
        body = new FormData();
        body.append("file", media);
      }
      const r = await fetch(
        action === "credential"
          ? "/api/credentials"
          : "/api/channels/" + cid + (media ? "/media" : "/actions"),
        { method: "POST", headers, body },
      );
      if (!r.ok) throw Error((await r.json()).detail || "Request failed");
      M("");
      await refresh();
      N(
        action === "connect"
          ? "Complete consent in the browser."
          : "Saved to your workspace.",
      );
    } catch (e) {
      N(String((e as Error).message));
    } finally {
      B(false);
    }
  }

  function go(p: string) {
    location.hash = encodeURIComponent(p);
  }

  if (!data)
    return (
      <main className="loading">{notice || "Loading channel workspace…"}</main>
    );

  const ch = data.channels.find((c: Row) => c.id === cid) || data.channels[0],
    records = data.records as Row[],
    ideas = data.ideas as Row[],
    jobs = data.jobs as Row[],
    videos = data.videos as Row[];

  const options = (a: Row[], k = "title") => a.map((x) => [x.id, x[k]]);
  const ideaFields: Field[] = [
    ["idea", "Content idea", "select", options(ideas)],
  ];

  const forms: Record<string, [string, string, Field[]]> = {
    automation: [
      "Automation settings",
      "automation",
      [
        [
          "mode",
          "Operating mode",
          "select",
          ["Manual", "Semi-automatic", "Fully automatic"].map((x) => [x, x]),
        ],
        [
          "ai_limit",
          "Daily Gemini request budget (0 disables calls)",
          "number",
          ch.ai_limit,
        ],
        ["window", "Preferred time in Kolkata", "time", ch.window],
        [
          "kids",
          "Designate automated videos as made for kids",
          "check",
          ch.kids,
        ],
        [
          "synthetic",
          "Disclose synthetic content on automated uploads",
          "check",
          ch.synthetic,
        ],
        [
          "enabled",
          "Authorize daily automation for this channel",
          "check",
          ch.enabled,
        ],
      ],
    ],
    report: [
      "Retrieve targeted report",
      "report",
      [
        [
          "report",
          "Report type",
          "select",
          [
            "Engaged views",
            "Traffic sources",
            "Geography",
            "Demographics",
            "Content format",
            "Audience retention",
            "Revenue",
          ].map((x) => [x, x]),
        ],
        ["days", "Reporting days", "number", days],
        ["video", "Video ID for retention", "optional"],
      ],
    ],
    csv: [
      "Import Studio metrics",
      "csv",
      [
        ["title", "Export name"],
        ["csv", "Paste CSV including the header row", "area"],
      ],
    ],
    decision: [
      "Review recommendation",
      "decision",
      [
        [
          "record",
          "Recommendation",
          "select",
          records
            .filter((x) => x.kind === "Recommendation")
            .map((x) => [x.id, x.title]),
        ],
        [
          "decision",
          "Decision",
          "select",
          [
            ["Accept", "Accept"],
            ["Reject", "Reject"],
          ],
        ],
        ["concept", "Edited concept for acceptance", "optional"],
      ],
    ],
    idea: [
      "New content idea",
      "idea",
      [
        ["title", "Concept"],
        ["category", "Story category", "optional"],
        ["planned", "Planned date", "date"],
      ],
    ],
    channel: [
      "Add channel",
      "channel",
      [
        ["name", "Channel name"],
        ["niche", "Content niche"],
        ["skill", "Generator", "select", options(data.skills, "name")],
      ],
    ],
    connect: [
      "Authorize channel",
      "connect",
      [
        ["identity", "Intended YouTube channel ID", "text", ch.identity],
        [
          "credential",
          "Desktop OAuth client",
          "select",
          data.clients.map((x: string) => [x, x]),
        ],
        ["monetary", "Request revenue report access", "check"],
      ],
    ],
    profile: [
      "Channel settings",
      "profile",
      [
        ["niche", "Content niche", "text", ch.niche],
        ["strategy", "Strategy", "area", ch.strategy],
        ["duration", "Experimental duration (seconds)", "text", ch.duration],
        ["skill", "Assigned generator", "select", options(data.skills, "name")],
        ["daily_limit", "Daily upload limit", "number", ch.daily_limit],
        ["public", "Allow public and scheduled publishing", "check", ch.public],
      ],
    ],
    research: [
      "Research public videos",
      "research",
      [["query", "Keyword or competitor @handle"]],
    ],
    recommend: [
      "Request Gemini strategy",
      "recommend",
      [
        [
          "prompt",
          "Research question · sends channel evidence to Gemini",
          "area",
        ],
      ],
    ],
    experiment: [
      "Record experiment",
      "experiment",
      [
        ["hypothesis", "Hypothesis"],
        ["measure", "Success metric"],
        ["youtube_id", "Synced video ID for automatic comparison", "optional"],
        ["expected", "Predicted views at observation age", "optional"],
        [
          "hours",
          "Observation age in hours",
          "select",
          [1, 6, 24, 48, 72, 168].map((x) => [x, x]),
        ],
        ["outcome", "Observed outcome", "optional"],
      ],
    ],
    script: [
      "Save script version",
      "script",
      [
        ...ideaFields,
        ["body", "Script", "area"],
        ["scenes", "Scene plan", "optional"],
        ["hooks", "Hook variants", "optional"],
      ],
    ],
    stage: [
      "Update production stage",
      "stage",
      [...ideaFields, ["stage", "Stage", "select", stages.map((x) => [x, x])]],
    ],
    generate: ["Queue generation", "generate", ideaFields],
    media_edit: [
      "Edit video metadata",
      "media_edit",
      [
        ["video", "Library video", "select", options(videos)],
        ["title", "Video title"],
        [
          "idea",
          "Associated script or idea",
          "select",
          [["", "Unassigned"], ...options(ideas)],
        ],
      ],
    ],
    upload: [
      "Queue YouTube upload",
      "upload",
      [
        ["video", "Library video", "select", options(videos)],
        ["title", "Video title"],
        ["description", "Description", "optional"],
        ["tags", "Tags (comma separated)", "optional"],
        ["categoryId", "YouTube category ID", "text", "24"],
        [
          "privacyStatus",
          "Visibility",
          "select",
          ["private", "unlisted", "public"].map((x) => [x, x]),
        ],
        ["publishAt", "Schedule in Kolkata time", "datetime-local"],
        ["selfDeclaredMadeForKids", "Made for kids", "check"],
        [
          "containsSyntheticMedia",
          "Contains realistic altered or synthetic content",
          "check",
        ],
      ],
    ],
    retry: [
      "Retry failed generation",
      "retry",
      [
        [
          "job",
          "Generation job",
          "select",
          jobs
            .filter((x) => x.state === "Review" && x.kind === "Generation")
            .map((x) => [x.id, "Generation #" + x.id]),
        ],
      ],
    ],
    cancel: [
      "Cancel queued or running job",
      "cancel",
      [
        [
          "job",
          "Job",
          "select",
          jobs
            .filter((x) => ["Queued", "Running"].includes(x.state))
            .map((x) => [x.id, x.kind + " #" + x.id]),
        ],
      ],
    ],
  };

  const btn = (label: string, fn: () => void, primary = false) => (
    <button disabled={busy} className={primary ? "primary" : ""} onClick={fn}>
      {label}
    </button>
  );

  const empty = (title: string, sub: string, Icon = Clapperboard) => (
    <div className="empty">
      <Icon size={26} />
      <strong>{title}</strong>
      <span>{sub}</span>
    </div>
  );

  function renderTable(title: string, items: Row[], columns: string[]) {
    const list = (items || []).filter((x) =>
      JSON.stringify(x).toLowerCase().includes(query.toLowerCase()),
    );
    return (
      <section>
        <h2>{title}</h2>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {columns.map((k) => (
                  <th key={k}>{k}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {list.map((r, i) => (
                <tr key={i}>
                  {columns.map((k) => (
                    <td key={k}>
                      {k === "remote" && r[k] ? (
                        <a
                          href={
                            "https://www.youtube.com/watch?v=" +
                            encodeURIComponent(r[k])
                          }
                          target="_blank"
                          rel="noreferrer"
                        >
                          {r[k]} ↗
                        </a>
                      ) : typeof r[k] === "object" && r[k] !== null ? (
                        JSON.stringify(r[k])
                      ) : (
                        (r[k] ?? "—")
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!list.length &&
          empty(
            query ? "No matches" : "No records yet",
            query
              ? "Try another search."
              : "Records for " + ch.name + " will appear here.",
          )}
      </section>
    );
  }

  const actions: Record<string, React.ReactNode> = {
    Overview: (
      <>
        {btn("+ New idea", () => M("idea"))}
        {btn("Full Strategy", () => post("strategist", { task: "full_strategy_cycle" }), true)}
      </>
    ),
    Channels: (
      <>
        {btn("Sync analytics", () => post("analytics", { days }))}
        {btn("Run research", () => post("research", { autonomous: true }))}
        {btn("+ New idea", () => M("idea"), true)}
      </>
    ),
    Autopilot: (
      <>
        {btn("Run cycle now", () => post("autopilot_run_now", {}))}
        {btn("Live status", () => go("Live Status"))}
        {btn(
          data.paused ? "Resume queue" : "Emergency stop",
          () => post("pause", { paused: !data.paused }),
          true,
        )}
      </>
    ),
    "Live Status": (
      <>
        {btn("Refresh now", refresh)}
        {btn("Run cycle now", () => post("autopilot_run_now", {}))}
        {btn(
          data.paused ? "Resume queue" : "Emergency stop",
          () => post("pause", { paused: !data.paused }),
          true,
        )}
      </>
    ),
    Videos: (
      <>
        {btn("Import MP4", () => file.current?.click())}
        {btn("Generate video", () => M("generate"))}
        {btn("Queue upload", () => M("upload"), true)}
      </>
    ),
    Settings: (
      <>
        {btn("Import client", () => credentialFile.current?.click())}
        {btn("Edit channel", () => M("profile"), true)}
      </>
    ),
  };

  const pageProps = {
    cid,
    ch,
    data,
    days,
    setDays: Y,
    query,
    busy,
    onSelectChannel: (id: number) => {
      C(id);
      D(null);
      M("");
    },
    onGo: go,
    onModal: M,
    onPost: post,
    onNotice: N,
    onRefresh: refresh,
    onImportMedia: () => file.current?.click(),
    onImportCredential: () => credentialFile.current?.click(),
    renderTable,
  };

  return (
    <div className={"shell " + (small ? "compact" : "")}>
      <aside>
        <div className="brand">
          <span className="logo">
            <AudioLines />
          </span>
          <b>Channel Desk</b>
        </div>
        {Object.entries(groups).map(([g, ns]) => (
          <div className="navgroup" key={g}>
            <small>{g}</small>
            {ns.map((n) => {
              const I = icons[pages.indexOf(n)];
              return (
                <button
                  title={n}
                  aria-current={n === page ? "page" : undefined}
                  className={page === n ? "active" : ""}
                  key={n}
                  onClick={() => go(n)}
                >
                  <I size={16} />
                  <span>{n}</span>
                </button>
              );
            })}
          </div>
        ))}
        <div className="local">
          <i />
          Local workspace
        </div>
      </aside>
      <div className="body">
        <header>
          <button aria-label="Toggle sidebar" onClick={() => S(!small)}>
            <Menu size={17} />
          </button>
          <span>
            Workspace <em>/</em> <b>{page}</b>
          </span>
          <div className="right">
            <select
              aria-label="Active channel"
              value={cid}
              onChange={(e) => {
                C(+e.target.value);
                D(null);
                M("");
              }}
            >
              {data.channels.map((c: Row) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
            <button
              aria-label="Toggle theme"
              onClick={() => T(theme === "dark" ? "light" : "dark")}
            >
              {theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}
            </button>
          </div>
        </header>
        <main>
          <div className="eyebrow">
            <i />
            {ch.name.toUpperCase()} WORKSPACE
          </div>
          <div className="heading">
            <h1>{page === "Overview" ? "Channel overview" : page}</h1>
            <div className="actions">{actions[page]}</div>
          </div>

          {page !== "Overview" && (
            <label className="search">
              <Search size={15} />
              <input
                aria-label="Search records"
                placeholder="Search records…"
                value={query}
                onChange={(e) => Q(e.target.value)}
              />
            </label>
          )}

          {page === "Overview" && <OverviewPage {...pageProps} />}
          {page === "Channels" && <ChannelsWorkspace {...pageProps} />}
          {page === "Autopilot" && <AutopilotPage {...pageProps} />}
          {page === "Live Status" && <LiveStatusPage {...pageProps} />}
          {page === "Videos" && <VideosPage {...pageProps} />}
          {page === "Settings" && <SettingsPage {...pageProps} />}
        </main>
      </div>

      <input
        hidden
        ref={file}
        type="file"
        accept="video/mp4"
        onChange={(e) => {
          if (e.target.files?.[0]) post("media", {}, e.target.files[0]);
          e.target.value = "";
        }}
      />
      {notice && (
        <div className="toast" role="status">
          {notice}
          <button onClick={() => N("")}>×</button>
        </div>
      )}
      <input
        hidden
        type="file"
        accept=".json"
        ref={credentialFile}
        onChange={(e) => {
          if (e.target.files?.[0]) post("credential", {}, e.target.files[0]);
          e.target.value = "";
        }}
      />

      {dialog && forms[dialog] && (
        <dialog
          open
          onKeyDown={(e) => {
            if (e.key === "Escape") M("");
          }}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const fields: Row = Object.fromEntries(
                new FormData(e.currentTarget),
              );
              for (const [key, , type] of forms[dialog][2])
                if (type === "check") fields[key] = fields[key] === "on";
              if (fields.publishAt) fields.publishAt += ":00+05:30";
              if (typeof fields.tags === "string")
                fields.tags = fields.tags
                  .split(",")
                  .map((s: string) => s.trim())
                  .filter(Boolean);
              post(forms[dialog][1], fields);
            }}
          >
            <small>{ch.name}</small>
            <h2>{forms[dialog][0]}</h2>
            {forms[dialog][2].map(([k, label, t, v]) => (
              <label key={k}>
                {label}
                {t === "select" ? (
                  <select
                    name={k}
                    required={!(dialog === "media_edit" && k === "idea")}
                    onChange={(e) => {
                      if (dialog === "script" && k === "idea") {
                        const version = data.scripts.find(
                          (s: Row) => s.idea === +e.target.value,
                        );
                        for (const key of ["body", "scenes", "hooks"]) {
                          const field =
                            e.currentTarget.form?.elements.namedItem(
                              key,
                            ) as HTMLInputElement;
                          if (field) field.value = version?.[key] || "";
                        }
                      }
                    }}
                    defaultValue={
                      k === "skill"
                        ? ch.skill
                        : k === "mode"
                          ? ch.mode
                          : undefined
                    }
                  >
                    {v.map(([id, n]: any) => (
                      <option key={id} value={id}>
                        {n}
                      </option>
                    ))}
                  </select>
                ) : t === "area" ? (
                  <textarea
                    name={k}
                    defaultValue={
                      dialog === "script"
                        ? data.scripts.find(
                            (s: Row) => s.idea === ideas[0]?.id,
                          )?.[k]
                        : v
                    }
                    required={k !== "strategy"}
                  />
                ) : (
                  <input
                    name={k}
                    type={
                      t === "check"
                        ? "checkbox"
                        : t === "optional"
                          ? "text"
                          : t || "text"
                    }
                    defaultChecked={t === "check" && !!v}
                    defaultValue={t === "check" ? undefined : v}
                    required={
                      !["check", "optional", "datetime-local", "date"].includes(
                        t || "",
                      )
                    }
                  />
                )}
              </label>
            ))}
            <div className="actions">
              <button type="button" onClick={() => M("")}>
                Cancel
              </button>
              <button className="primary" disabled={busy}>
                {busy
                  ? "Working…"
                  : dialog === "recommend"
                    ? "Send Gemini request"
                    : "Confirm"}
              </button>
            </div>
          </form>
        </dialog>
      )}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
