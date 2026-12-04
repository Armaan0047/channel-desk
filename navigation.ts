export const groups = {
  Workspace: ["Overview", "Channels", "Autopilot", "Live Status", "Videos", "Settings"],
};

export const pages = Object.values(groups).flat();

const LEGACY_MAP: Record<string, string> = {
  "My Channels": "Channels",
  Analytics: "Channels",
  "Research Hub": "Channels",
  "AI Strategist": "Channels",
  "Content Planner": "Channels",
  "Script Studio": "Channels",
  "Publishing Calendar": "Channels",
  "Automation Center": "Autopilot",
  "Video Library": "Videos",
  "Upload Queue": "Videos",
  "Skill Manager": "Settings",
  "Activity Logs": "Settings",
};

export function pageFromHash(hash: string) {
  const name = decodeURIComponent(hash.replace(/^#/, ""));
  if (pages.includes(name)) return name;
  if (name in LEGACY_MAP) return LEGACY_MAP[name];
  return "Overview";
}
