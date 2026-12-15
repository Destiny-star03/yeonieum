import {
  useEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type KeyboardEvent,
  type MouseEvent,
} from "react";
import { formatDate } from "../../shared/tenure";
import {
  type FolderColor,
  type LibraryDocument,
  type LibraryFolder,
} from "./api";
import FileTypeBadge from "./FileTypeBadge";

const KST_YEAR = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul",
  year: "numeric",
});
const KST_DAY = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul",
  month: "long",
  day: "numeric",
});
/** "11월 22일" this year, "2025. 11. 22." for older files. */
function shortDate(value: string) {
  const date = new Date(value);
  return KST_YEAR.format(date) === KST_YEAR.format(new Date())
    ? KST_DAY.format(date)
    : formatDate(value);
}
/** "42 KB", "1.2 MB": short enough for a card. */
function shortSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb < 10 ? kb.toFixed(1) : Math.round(kb)} KB`;
  const mb = kb / 1024;
  return `${mb < 10 ? mb.toFixed(1) : Math.round(mb)} MB`;
}
const audienceLabel = (row: LibraryDocument) =>
  row.audience === "private"
    ? "나만 보기"
    : row.audience === "organization"
      ? "단체 공유"
      : "범위 한정 공유";

function FileCover({ row, grid }: { row: LibraryDocument; grid: boolean }) {
  const extension = row.filename.split(".").pop()?.toUpperCase() || "FILE";
  const url = `/api/documents/${row.id}/versions/${row.current_version}/preview`;
  const textFile = extension === "TXT" || extension === "CSV";
  const showExcerpt = grid && textFile && !row.deleted_at;
  const [excerpt, setExcerpt] = useState("");
  const [imageLoaded, setImageLoaded] = useState(false);
  const [imageFailed, setImageFailed] = useState(false);
  useEffect(() => {
    if (!showExcerpt) return;
    const request = new AbortController();
    void fetch(url, { signal: request.signal })
      .then(async (response) => {
        if (
          response.ok &&
          response.headers.get("Content-Type")?.startsWith("text/plain")
        ) {
          const text = await response.text();
          if (!request.signal.aborted) setExcerpt(text);
        }
      })
      .catch(() => {});
    return () => request.abort();
  }, [showExcerpt, url]);
  return (
    <span
      className={`library-cover${imageLoaded ? " has-image" : ""}`}
      aria-hidden="true"
    >
      {!imageLoaded && (
        <span className="library-cover-paper">
          <b>{extension}</b>
          {showExcerpt && excerpt ? (
            <span className="library-cover-excerpt">{excerpt}</span>
          ) : (
            <>
              <i />
              <i />
              <i />
              <i />
              <i />
            </>
          )}
        </span>
      )}
      {!row.deleted_at && !textFile && !imageFailed && (
        <img
          className="library-cover-image"
          src={url}
          alt=""
          draggable={false}
          loading="lazy"
          decoding="async"
          onLoad={() => setImageLoaded(true)}
          onError={() => setImageFailed(true)}
        />
      )}
    </span>
  );
}

export type CardAction =
  "preview" | "download" | "favorite" | "pick" | "trash" | "restore" | "purge";

/** The ⋮ menu of one card: a small menu with arrow-key navigation, closed by Esc or a click elsewhere. */
function CardMenu({
  row,
  picked,
  selectable,
  busy,
  onAction,
}: {
  row: LibraryDocument;
  picked: boolean;
  selectable: boolean;
  busy: boolean;
  onAction: (action: CardAction) => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const items: [CardAction, string][] = row.deleted_at
    ? row.can_manage
      ? [
          ["restore", "복원"],
          ...(selectable
            ? [["pick", picked ? "선택 취소" : "선택"] as [CardAction, string]]
            : []),
          ["purge", "영구 삭제"],
        ]
      : []
    : [
        ["preview", "미리보기"],
        ["download", "내려받기"],
        ["favorite", row.is_favorite ? "즐겨찾기 해제" : "즐겨찾기"],
        ...(selectable
          ? [["pick", picked ? "선택 취소" : "선택"] as [CardAction, string]]
          : []),
        ...(row.can_manage
          ? [["trash", "휴지통으로"] as [CardAction, string]]
          : []),
      ];
  useEffect(() => {
    if (!open) return;
    root.current
      ?.querySelector<HTMLButtonElement>('[role="menuitem"]')
      ?.focus();
    const close = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("pointerdown", close);
    return () => window.removeEventListener("pointerdown", close);
  }, [open]);
  if (!items.length) return null;
  function keys(event: KeyboardEvent<HTMLDivElement>) {
    const entries = [
      ...(root.current?.querySelectorAll<HTMLButtonElement>(
        '[role="menuitem"]',
      ) || []),
    ];
    const index = entries.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === "Escape") {
      event.stopPropagation();
      setOpen(false);
      trigger.current?.focus();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      entries[(index + step + entries.length) % entries.length]?.focus();
    } else if (event.key === "Tab") setOpen(false);
  }
  return (
    <div
      ref={root}
      className={`library-more${open ? " is-open" : ""}`}
      onKeyDown={keys}
    >
      <button
        ref={trigger}
        type="button"
        className="library-more-trigger"
        aria-label={`${row.title} 더보기`}
        aria-haspopup="menu"
        aria-expanded={open}
        title="더보기"
        disabled={busy}
        onClick={() => setOpen((value) => !value)}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="12" cy="5.5" r="1.7" />
          <circle cx="12" cy="12" r="1.7" />
          <circle cx="12" cy="18.5" r="1.7" />
        </svg>
      </button>
      {open && (
        <div
          className="library-more-menu"
          role="menu"
          aria-label={`${row.title} 메뉴`}
        >
          {items.map(([action, label]) => (
            <button
              key={action}
              type="button"
              role="menuitem"
              className={
                action === "trash" || action === "purge" ? "is-danger" : ""
              }
              onClick={() => {
                setOpen(false);
                onAction(action);
              }}
            >
              {label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function FolderIcon({ color }: { color?: FolderColor }) {
  return (
    <svg
      viewBox="0 0 24 24"
      aria-hidden="true"
      className="library-folder-icon"
      data-folder-color={color}
    >
      <path
        d="M3 7.5A2.5 2.5 0 0 1 5.5 5h3.6c.6 0 1.2.2 1.6.7l1.2 1.3h6.6A2.5 2.5 0 0 1 21 9.5v8A2.5 2.5 0 0 1 18.5 20h-13A2.5 2.5 0 0 1 3 17.5z"
        fill="currentColor"
      />
    </svg>
  );
}

export default function LibraryFiles({
  rows,
  folders,
  grid,
  selected,
  picked,
  busy,
  selectable,
  onOpen,
  onPick,
  onFavorite,
  onAction,
  onFolder,
  onFolderMenu,
  folderMenuId,
  fileDragProps,
  folderDropProps,
  folderSubtitle,
}: {
  rows: LibraryDocument[];
  folders: LibraryFolder[];
  grid: boolean;
  selected?: string;
  /** Ids chosen with the select circles (multi-select). */
  picked: Set<string>;
  busy: boolean;
  /** Trash items are not starred or bulk-selected. */
  selectable: boolean;
  onOpen: (id: string) => void;
  onPick: (id: string) => void;
  onFavorite: (row: LibraryDocument) => void;
  onAction: (action: CardAction, row: LibraryDocument) => void;
  onFolder: (folder: LibraryFolder) => void;
  onFolderMenu: (
    event: MouseEvent<HTMLButtonElement>,
    folder: LibraryFolder,
  ) => void;
  folderMenuId?: string;
  folderSubtitle: (folder: LibraryFolder) => string;
  fileDragProps: (
    row: LibraryDocument,
  ) =>
    | Pick<
        ButtonHTMLAttributes<HTMLButtonElement>,
        "draggable" | "onDragStart" | "onDragEnd"
      >
    | undefined;
  folderDropProps: (
    folder: LibraryFolder,
  ) =>
    | (Pick<
        ButtonHTMLAttributes<HTMLButtonElement>,
        "onDragOver" | "onDragLeave" | "onDrop"
      > & { "data-drop-state": string })
    | undefined;
}) {
  const selecting = picked.size > 0;
  return (
    <>
      {folders.length > 0 && (
        <div className="library-folder-grid" aria-label="폴더 목록">
          {folders.map((f) => (
            <div className="library-folder-item" key={f.id}>
              <button
                type="button"
                className="library-folder-card"
                disabled={busy}
                onClick={() => onFolder(f)}
                onContextMenu={
                  f.can_remove ? (event) => onFolderMenu(event, f) : undefined
                }
                aria-label={`${f.name} 폴더 열기`}
                {...folderDropProps(f)}
              >
                <FolderIcon color={f.color} />
                <span>
                  <strong>{f.name}</strong>
                  <small>
                    {folderSubtitle(f) ||
                      (f.audience === "private" ? "나만 보기" : "단체 공유")}
                  </small>
                </span>
              </button>
              {f.can_remove && (
                <button
                  type="button"
                  className="library-more-trigger library-folder-more"
                  aria-label={`${f.name} 폴더 더보기`}
                  aria-haspopup="menu"
                  aria-expanded={folderMenuId === f.id}
                  disabled={busy}
                  onClick={(event) => onFolderMenu(event, f)}
                >
                  <span aria-hidden="true">⋮</span>
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      <ul
        className={`library-list ${grid ? "library-card-grid" : "library-file-rows"}${selecting ? " is-selecting" : ""}`}
      >
        {rows.map((row) => {
          const isPicked = picked.has(row.id);
          return (
            <li
              key={row.id}
              className={`${isPicked ? "is-picked" : ""} ${row.is_favorite ? "is-favorite" : ""}`}
            >
              <button
                className={`library-document ${selected === row.id ? "is-selected" : ""}`}
                disabled={busy}
                // While picking several files, a click adds or removes instead of opening.
                onClick={() =>
                  selecting && selectable ? onPick(row.id) : onOpen(row.id)
                }
                aria-label={`${row.title} 자료 열기`}
                // Full details stay one hover away; the card itself shows only what you scan for.
                title={`${row.title}\n${row.org_name} · ${row.academic_year}년${row.folder_name ? ` · ${row.folder_name}` : ""}\n${audienceLabel(row)} · ${row.filename} · v${row.current_version}`}
                {...fileDragProps(row)}
              >
                <FileCover key={row.current_version} row={row} grid={grid} />
                <span className="library-file-caption">
                  <span className="library-file-title">
                    <FileTypeBadge filename={row.filename} />
                    <strong>{row.title}</strong>
                  </span>
                  <small className="library-file-meta">
                    {grid
                      ? `${shortDate(row.updated_at)} · ${shortSize(row.size)}`
                      : `${row.org_name} · ${audienceLabel(row)} · ${shortDate(row.updated_at)}`}
                  </small>
                </span>
                {!grid && (
                  <span className="library-file-size">
                    {shortSize(row.size)}
                  </span>
                )}
              </button>
              {selectable && (
                <>
                  <label className="library-pick" title="선택">
                    <input
                      type="checkbox"
                      checked={isPicked}
                      disabled={busy}
                      onChange={() => onPick(row.id)}
                      aria-label={`${row.title} 선택`}
                    />
                    <span aria-hidden="true" />
                  </label>
                  {!row.deleted_at && (
                    <button
                      type="button"
                      className="library-star"
                      disabled={busy}
                      aria-pressed={row.is_favorite}
                      aria-label={`${row.title} ${row.is_favorite ? "즐겨찾기 해제" : "즐겨찾기"}`}
                      title={row.is_favorite ? "즐겨찾기 해제" : "즐겨찾기"}
                      onClick={() => onFavorite(row)}
                    >
                      <svg viewBox="0 0 24 24" aria-hidden="true">
                        <path d="M12 3.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.2-4.1 5.8-.8z" />
                      </svg>
                    </button>
                  )}
                </>
              )}
              <CardMenu
                row={row}
                picked={isPicked}
                selectable={selectable}
                busy={busy}
                onAction={(action) => onAction(action, row)}
              />
            </li>
          );
        })}
      </ul>
    </>
  );
}
