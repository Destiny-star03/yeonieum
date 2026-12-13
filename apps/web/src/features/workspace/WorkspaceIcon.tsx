type Name =
  | "overview"
  | "documents"
  | "drafting"
  | "knowledge"
  | "budgets"
  | "handovers"
  | "roles"
  | "activity"
  | "settings"
  | "arrow"
  | "logout"
  | "bell"
  | "chevron";
const paths: Record<Name, string> = {
  overview: "M3 11l9-8 9 8 M5 10v11h5v-6h4v6h5V10",
  documents:
    "M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M8 12h8 M8 16h5",
  knowledge:
    "M20 13a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h7 M14 6l3-1 1-3 1 3 3 1-3 1-1 3-1-3z M7 10h5 M16 12h2",
  drafting:
    "M12 3l1.6 3.9L17.5 8.5l-3.9 1.6L12 14l-1.6-3.9L6.5 8.5l3.9-1.6z M18 14l.9 2.1 2.1.9-2.1.9L18 20l-.9-2.1-2.1-.9 2.1-.9z M4 20h8",
  budgets:
    "M4 5h16v15H4z M4 9h16 M8 3v4 M16 3v4 M8 13h2 M14 13h2 M8 17h2 M14 17h2",
  handovers: "M4 7h15 M15 3l4 4-4 4 M20 17H5 M9 13l-4 4 4 4",
  roles:
    "M15 21v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2 M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M17 3a4 4 0 0 1 0 8 M21 21v-2a4 4 0 0 0-3-3.87",
  activity: "M3 12a9 9 0 1 0 3-6.7 M3 3v5h5 M12 7v5l3 2",
  settings:
    "M4 6h5 M13 6h7 M9 4v4 M4 12h11 M19 12h1 M15 10v4 M4 18h3 M11 18h9 M7 16v4",
  arrow: "M5 12h14 M13 6l6 6-6 6",
  logout: "M9 4H4v16h5 M13 8l4 4-4 4 M8 12h13",
  bell: "M18 8a6 6 0 0 0-12 0c0 7-2 8-2 9h16c0-1-2-2-2-9z M10 20a2 2 0 0 0 4 0",
  chevron: "M14 6l-6 6 6 6",
};
export default function WorkspaceIcon({
  name,
  className = "",
}: {
  name: Name;
  className?: string;
}) {
  return (
    <svg
      className={`workspace-icon ${className}`}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[name]} />
    </svg>
  );
}
