import {
  useId,
  useState,
  type ButtonHTMLAttributes,
  type MouseEvent,
} from "react";
import type { LibraryDocument, LibraryFolder } from "./api";
import FileTypeBadge from "./FileTypeBadge";
import { FolderIcon } from "./LibraryFiles";

type Mode = "favorite" | "year" | "private" | "organization" | "trash";
type Tree = {
  orgId: string;
  orgName: string;
  rootLabel: string;
  folders: LibraryFolder[];
  /** "root", a folder id, or "" outside a folder. */
  current: string;
  /** The most recently updated files of the open folder. */
  files: LibraryDocument[];
  openFile?: string;
};

/** While a file is dragged, a folder (or the top level, null) that can take it. */
export type FolderDrop = (
  folder: LibraryFolder | null,
) =>
  | (Pick<
      ButtonHTMLAttributes<HTMLButtonElement>,
      "onDragOver" | "onDragLeave" | "onDrop"
    > & { "data-drop-state": string })
  | undefined;

/** Folders of the chosen organization as an expandable tree, files under the open folder. */
function FolderTree({
  tree,
  onFolder,
  onFile,
  onFolderMenu,
  folderDropProps,
}: {
  tree: Tree;
  onFolder: (folder: LibraryFolder | null) => void;
  onFile: (id: string) => void;
  onFolderMenu: (
    event: MouseEvent<HTMLButtonElement>,
    folder: LibraryFolder,
  ) => void;
  folderDropProps?: FolderDrop;
}) {
  const byParent = new Map<string | null, LibraryFolder[]>();
  for (const folder of tree.folders) {
    const list = byParent.get(folder.parent_id) || [];
    list.push(folder);
    byParent.set(folder.parent_id, list);
  }
  // The path to the open folder is always expanded.
  const path = new Set<string>();
  for (
    let folder = tree.folders.find((f) => f.id === tree.current);
    folder && !path.has(folder.id);
    folder = tree.folders.find((f) => f.id === folder!.parent_id)
  )
    path.add(folder.id);
  const [closed, setClosed] = useState<Set<string>>(() => new Set());
  const [opened, setOpened] = useState<Set<string>>(() => new Set());
  const isOpen = (id: string) =>
    !closed.has(id) && (path.has(id) || opened.has(id));
  const toggle = (id: string) => {
    const open = isOpen(id);
    setClosed((set) => {
      const next = new Set(set);
      if (open) next.add(id);
      else next.delete(id);
      return next;
    });
    setOpened((set) => {
      const next = new Set(set);
      if (open) next.delete(id);
      else next.add(id);
      return next;
    });
  };
  const files = (depth: number) =>
    tree.files.length > 0 && (
      <ul className="library-tree-list">
        {tree.files.map((file) => (
          <li key={file.id}>
            <button
              type="button"
              className="library-tree-file"
              style={{ paddingInlineStart: `min(${12 + depth * 16}px, 30%)` }}
              aria-current={tree.openFile === file.id ? "true" : undefined}
              onClick={() => onFile(file.id)}
              title={file.title}
            >
              <FileTypeBadge filename={file.filename} />
              <span className="library-tree-label">{file.title}</span>
            </button>
          </li>
        ))}
      </ul>
    );
  const branch = (parent: string | null, depth: number) => (
    <ul className="library-tree-list">
      {(byParent.get(parent) || []).map((folder) => {
        const children = byParent.get(folder.id)?.length || 0;
        const open = isOpen(folder.id);
        const current = tree.current === folder.id;
        return (
          <li key={folder.id}>
            <div
              className="library-tree-row"
              style={{ paddingInlineStart: `min(${depth * 16}px, 30%)` }}
            >
              <button
                type="button"
                className="library-tree-toggle"
                aria-label={`${folder.name} ${open ? "접기" : "펼치기"}`}
                aria-expanded={open}
                disabled={!children && !current}
                onClick={() => toggle(folder.id)}
              >
                {children || current ? (open ? "▾" : "▸") : ""}
              </button>
              <button
                type="button"
                className="library-tree-folder"
                aria-current={current ? "true" : undefined}
                onClick={() => onFolder(folder)}
                onContextMenu={
                  folder.can_remove
                    ? (event) => onFolderMenu(event, folder)
                    : undefined
                }
                title={folder.name}
                {...folderDropProps?.(folder)}
              >
                <FolderIcon color={folder.color} />
                <span className="library-tree-label">{folder.name}</span>
              </button>
            </div>
            {open && branch(folder.id, depth + 1)}
            {current && open && files(depth + 1)}
          </li>
        );
      })}
    </ul>
  );
  return (
    <nav className="library-tree" aria-label="폴더 트리">
      <div className="library-tree-row">
        <span className="library-tree-toggle" aria-hidden="true">
          ▾
        </span>
        <button
          type="button"
          className="library-tree-folder"
          aria-current={tree.current === "root" ? "true" : undefined}
          onClick={() => onFolder(null)}
          {...folderDropProps?.(null)}
        >
          <FolderIcon />
          <span className="library-tree-label">{tree.rootLabel}</span>
        </button>
      </div>
      {branch(null, 1)}
      {tree.current === "root" && files(1)}
    </nav>
  );
}

export default function LibraryNavigation({
  years,
  year,
  mode,
  onYear,
  onMode,
  tree,
  onTreeFolder,
  onTreeFile,
  onFolderMenu,
  folderDropProps,
}: {
  years: number[];
  year: string;
  mode: Mode;
  onYear: (year: string) => void;
  onMode: (mode: Exclude<Mode, "year">) => void;
  tree: Tree | null;
  onTreeFolder: (folder: LibraryFolder | null) => void;
  onTreeFile: (id: string) => void;
  onFolderMenu: (
    event: MouseEvent<HTMLButtonElement>,
    folder: LibraryFolder,
  ) => void;
  /** The tree's folders also take files dragged from the list. */
  folderDropProps?: FolderDrop;
}) {
  const [otherYear, setOtherYear] = useState("");
  const [yearsOpen, setYearsOpen] = useState(false);
  const yearPickerId = useId();
  const validYear =
    /^\d{4}$/.test(otherYear) &&
    Number(otherYear) >= 1900 &&
    Number(otherYear) <= 2200;
  return (
    <div className="library-navigation" role="group" aria-label="자료 보관함">
      <div className="library-nav-primary">
        <button
          type="button"
          aria-pressed={mode === "favorite"}
          onClick={() => onMode("favorite")}
        >
          즐겨찾기
        </button>
        <button
          type="button"
          aria-pressed={mode === "private"}
          onClick={() => onMode("private")}
        >
          개인 보관
        </button>
        <button
          type="button"
          aria-pressed={mode === "trash"}
          onClick={() => onMode("trash")}
        >
          휴지통
        </button>
      </div>
      <section aria-label="연도별 자료실">
        <button
          type="button"
          className="library-year-toggle"
          aria-expanded={yearsOpen}
          aria-controls={yearPickerId}
          onClick={() => setYearsOpen((open) => !open)}
        >
          연도별 자료
          <span aria-hidden="true">{yearsOpen ? "▾" : "▸"}</span>
        </button>
        <div id={yearPickerId} hidden={!yearsOpen}>
          <div className="library-nav-years">
            {years.map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={String(value) === year}
                onClick={() => onYear(String(value))}
              >
                {value}년
              </button>
            ))}
          </div>
          <form
            className="library-add-year"
            onSubmit={(event) => {
              event.preventDefault();
              if (validYear) onYear(otherYear);
            }}
          >
            <input
              type="number"
              aria-label="열어볼 연도"
              placeholder="다른 연도"
              min={1900}
              max={2200}
              value={otherYear}
              onChange={(event) => setOtherYear(event.target.value)}
            />
            <button disabled={!validYear}>열기</button>
          </form>
        </div>
      </section>
      {tree && (
        <section aria-label="현재 단체">
          <h2 title={tree.orgName}>{tree.orgName}</h2>
          <FolderTree
            key={`${tree.orgId}-${year}-${tree.rootLabel}`}
            tree={tree}
            onFolder={onTreeFolder}
            onFile={onTreeFile}
            onFolderMenu={onFolderMenu}
            folderDropProps={folderDropProps}
          />
          {mode === "private" && (
            <button type="button" onClick={() => onMode("organization")}>
              단체 공유
            </button>
          )}
        </section>
      )}
    </div>
  );
}
