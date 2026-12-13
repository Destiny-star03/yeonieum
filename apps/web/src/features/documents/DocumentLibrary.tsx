import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
  type MouseEvent,
} from "react";
import { createPortal } from "react-dom";
import "./documents.css";
import { api } from "../../shared/api";
import { seoulYear } from "../../shared/tenure";
import DocumentViewer from "./DocumentViewer";
import LibraryNavigation from "./LibraryNavigation";
import UploadDialog from "./UploadDialog";
import FolderDialog, { folderColors } from "./FolderDialog";
import LibraryFiles, { FolderIcon, type CardAction } from "./LibraryFiles";
import type { NotificationTarget } from "../notifications/NotificationBell";
import {
  type FolderColor,
  type LibraryDocument,
  type LibraryFolder,
  type LibraryOptions,
  type LibraryVersion,
} from "./api";

type Filters = {
  q: string;
  org_id: string;
  academic_year: string;
  category: string;
  folder: string;
  event: string;
  trash: string;
  audience: string;
  folder_id: string;
  file_type: string;
  sort: string;
  descending: string;
  favorite: string;
  /** A year-page folder name: that folder in every organization, opened together. */
  folder_group: string;
};
const initial: Filters = {
  q: "",
  org_id: "",
  academic_year: "",
  category: "",
  folder: "",
  event: "",
  trash: "false",
  audience: "all",
  folder_id: "",
  file_type: "",
  sort: "updated",
  descending: "true",
  favorite: "",
  folder_group: "",
};
const treeFileLimit = 3;
const fileTypes = [
  ["", "전체"],
  ["pdf", "PDF"],
  ["text", "TXT·CSV"],
  ["document", "DOC·HWP"],
  ["slides", "PPT"],
  ["sheet", "XLS"],
  ["image", "이미지"],
];
const fileDragType = "application/x-yeonieum-document";

export default function DocumentLibrary({
  time,
  isAdmin,
  navigationTarget,
  notification,
}: {
  time: string;
  isAdmin: boolean;
  navigationTarget: HTMLElement | null;
  notification: Extract<NotificationTarget, { kind: "document" }> | null;
}) {
  const [options, setOptions] = useState<LibraryOptions>({
    units: [],
    organizations: [],
    extensions: [],
    max_size: 0,
  });
  const currentYear = seoulYear(time);
  const [filters, setFilters] = useState({
      ...initial,
      academic_year: currentYear,
    }),
    [applied, setApplied] = useState(filters);
  const [rows, setRows] = useState<LibraryDocument[]>([]),
    [total, setTotal] = useState(0),
    [page, setPage] = useState(0);
  const [folders, setFolders] = useState<LibraryFolder[]>([]);
  const [treeFiles, setTreeFiles] = useState<LibraryDocument[]>([]);
  const [folderMenu, setFolderMenu] = useState<{
    folder: LibraryFolder;
    trigger: HTMLButtonElement;
    x: number;
    y: number;
  } | null>(null);
  const folderMenuRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!folderMenu) return;
    // Start on the current color, as a radio group does.
    const menu = folderMenuRef.current;
    (
      menu?.querySelector<HTMLButtonElement>('[aria-checked="true"]') ??
      menu?.querySelector("button")
    )?.focus();
    const dismiss = (event: PointerEvent) => {
      const target = event.target as Node;
      if (
        !folderMenuRef.current?.contains(target) &&
        !folderMenu.trigger.contains(target)
      )
        setFolderMenu(null);
    };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [folderMenu]);
  const [detail, setDetail] = useState<
    (LibraryDocument & { versions: LibraryVersion[] }) | null
  >(null);
  const [upload, setUpload] = useState<LibraryDocument | "new" | null>(null),
    [newFolder, setNewFolder] = useState(false);
  const [grid, setGrid] = useState(true);
  // Several files picked with the select circles; cleared whenever the location changes.
  const [picked, setPicked] = useState<Set<string>>(() => new Set());
  // "Move to folder" panel for the picked files: their shared place and its folders.
  const [moveTargets, setMoveTargets] = useState<{
    org: string;
    year: number;
    audience: "private" | "organization";
    folders: LibraryFolder[];
  } | null>(null);
  const [moveIntoNewFolder, setMoveIntoNewFolder] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [searchHere, setSearchHere] = useState(false);
  const [draggedFile, setDraggedFile] = useState<LibraryDocument | null>(null);
  const [activeDropTarget, setActiveDropTarget] = useState<string | null>(null);
  const [busy, setBusy] = useState(false),
    [loading, setLoading] = useState(true),
    [error, setError] = useState(""),
    [notice, setNotice] = useState<{ message: string } | null>(null);
  // The notice floats at the bottom of the screen, centered over the file area.
  const libraryMain = useRef<HTMLDivElement>(null);
  const [noticeCenter, setNoticeCenter] = useState<number | null>(null);
  useLayoutEffect(() => {
    const main = libraryMain.current;
    if (!notice || !main) return;
    const place = () => {
      const box = main.getBoundingClientRect();
      setNoticeCenter(box.left + box.width / 2);
    };
    place();
    const observer = new ResizeObserver(place);
    observer.observe(main);
    window.addEventListener("resize", place);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", place);
    };
  }, [notice]);
  useEffect(() => {
    if (!notice) return;
    const timeout = window.setTimeout(() => {
      setNotice((current) => (current === notice ? null : current));
    }, 3000);
    return () => window.clearTimeout(timeout);
  }, [notice]);
  const latestRequest = useRef(0),
    latestSelection = useRef(0);
  const latestRefresh = useRef<() => Promise<void>>(async () => {});
  const browser = Boolean(applied.org_id),
    privateMode = applied.audience === "private";
  const currentFolder = folders.find((f) => f.id === applied.folder_id) || null;
  const currentOrg = options.organizations.find((o) => o.id === applied.org_id);
  const refresh = useCallback(async () => {
    const requestId = ++latestRequest.current;
    const params = new URLSearchParams(
      Object.entries(applied).filter(([, v]) => v),
    );
    params.set("offset", String(page * 20));
    // The year page lists files outside folders; filed ones are inside their folders.
    if (
      !applied.org_id &&
      !applied.folder_group &&
      !applied.q &&
      applied.trash === "false" &&
      applied.favorite !== "true" &&
      applied.academic_year
    )
      params.set("folder_id", "root");
    const listing = api<{ items: LibraryDocument[]; total: number }>(
      `/documents?${params}`,
    );
    const showTreeFiles =
      applied.org_id &&
      applied.folder_id &&
      !applied.q &&
      applied.trash === "false";
    const listingStartsWithLatest =
      page === 0 &&
      applied.sort === "updated" &&
      applied.descending === "true" &&
      !applied.file_type;
    const recent = showTreeFiles
      ? listingStartsWithLatest
        ? listing
        : api<{ items: LibraryDocument[] }>(
            `/documents?${new URLSearchParams({
              org_id: applied.org_id,
              academic_year: applied.academic_year,
              audience: applied.audience,
              folder_id: applied.folder_id,
              sort: "updated",
              descending: "true",
              limit: String(treeFileLimit),
            })}`,
          ).catch(() => null)
      : null;
    const [data, available, directories, recentFiles] = await Promise.all([
      listing,
      api<LibraryOptions>("/documents/options"),
      applied.academic_year && applied.trash === "false"
        ? api<LibraryFolder[]>(
            `/documents/folders?${new URLSearchParams({ org_id: applied.org_id, academic_year: applied.academic_year, audience: applied.audience })}`,
          )
        : Promise.resolve([] as LibraryFolder[]),
      recent,
    ]);
    if (requestId !== latestRequest.current) return;
    const lastPage = Math.max(0, Math.ceil(data.total / 20) - 1);
    if (page > lastPage) {
      setPage(lastPage);
      return;
    }
    setRows(data.items);
    setPicked((current) => {
      const next = new Set(
        data.items.filter((row) => current.has(row.id)).map((row) => row.id),
      );
      return next.size === current.size ? current : next;
    });
    setTotal(data.total);
    setOptions(available);
    setFolders(directories);
    setTreeFiles(recentFiles?.items.slice(0, treeFileLimit) ?? []);
  }, [applied, page]);
  useEffect(() => {
    let alive = true;
    latestRefresh.current = refresh;
    setLoading(true);
    setError("");
    setRows([]);
    setFolders([]);
    setTreeFiles([]);
    setDetail(null);
    setPreviewOpen(false);
    latestSelection.current++;
    refresh()
      .catch((e: Error) => {
        if (alive) {
          setRows([]);
          setTotal(0);
          setError(e.message);
        }
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
      latestRequest.current++;
    };
  }, [refresh]);
  async function perform(action: () => Promise<void>, message: string) {
    setBusy(true);
    setError("");
    setNotice(null);
    try {
      await action();
      if (message) setNotice({ message });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function open(id: string, preview = false) {
    const request = ++latestSelection.current;
    setDetail(null);
    const row = await api<LibraryDocument & { versions: LibraryVersion[] }>(
      `/documents/${id}`,
    );
    if (request === latestSelection.current) {
      setDetail(row);
      setPreviewOpen(preview && !row.deleted_at);
    }
  }
  useEffect(() => {
    if (notification) void perform(() => open(notification.id, true), "");
  }, [notification]);
  async function changed() {
    const selectedId = detail?.id;
    setDetail(null);
    setPreviewOpen(false);
    setRows([]);
    await refresh();
    if (selectedId) {
      try {
        await open(selectedId);
      } catch {
        setDetail(null);
      }
    }
  }
  function navigate(next: Partial<Filters>) {
    const updated = { ...initial, ...next };
    setFilters(updated);
    setApplied(updated);
    setPage(0);
    setDetail(null);
    setPreviewOpen(false);
    setSearchHere(false);
    setNotice(null);
    setPicked(new Set());
    setMoveTargets(null);
    setFolderMenu(null);
  }
  function openFolderMenu(
    event: MouseEvent<HTMLButtonElement>,
    folder: LibraryFolder,
  ) {
    event.preventDefault();
    if (busy) return;
    const trigger = event.currentTarget;
    const bounds = trigger.getBoundingClientRect();
    const atPointer =
      event.type === "contextmenu" && (event.clientX || event.clientY);
    setFolderMenu((current) =>
      event.type === "click" && current?.trigger === trigger
        ? null
        : {
            folder,
            trigger,
            x: Math.max(
              8,
              Math.min(
                atPointer ? event.clientX : bounds.right - 216,
                window.innerWidth - 224,
              ),
            ),
            y: Math.max(
              8,
              Math.min(
                atPointer ? event.clientY : bounds.bottom,
                window.innerHeight - 112,
              ),
            ),
          },
    );
  }
  /** A year-page folder stands for its same-named folders in every organization. */
  function realFolders(folder: LibraryFolder) {
    return folder.id.startsWith("group:")
      ? groupMembers(folder.name).filter((f) => f.can_remove)
      : [folder];
  }
  function recolorFolder(folder: LibraryFolder, color: FolderColor) {
    setFolderMenu(null);
    const targets = realFolders(folder).filter((f) => f.color !== color);
    if (!targets.length) return;
    void perform(async () => {
      for (const target of targets)
        await api(`/documents/folders/${target.id}/color`, { color });
      await refresh();
    }, "폴더 색을 바꿨습니다.");
  }
  function removeFolder(folder: LibraryFolder) {
    setFolderMenu(null);
    const targets = realFolders(folder);
    if (folder.id.startsWith("group:")) {
      if (
        !window.confirm(
          `모든 단체의 ‘${folder.name}’ 폴더(${targets.length}개)를 삭제할까요? 안의 자료와 하위 폴더는 각 단체의 최상위로 옮깁니다.`,
        )
      )
        return;
      void perform(async () => {
        for (const target of targets)
          await api(`/documents/folders/${target.id}/remove`, {});
        if (groupMode) navigate({ academic_year: applied.academic_year });
        else await refresh();
      }, "폴더를 삭제했습니다.");
      return;
    }
    if (
      !window.confirm(
        `‘${folder.name}’ 폴더를 삭제할까요? 안의 자료와 하위 폴더는 상위 위치로 옮깁니다.`,
      )
    )
      return;
    void perform(async () => {
      const result = await api<{ parent_id: string | null }>(
        `/documents/folders/${folder.id}/remove`,
        {},
      );
      if (applied.folder_id === folder.id) {
        navigate({ ...applied, folder_id: result.parent_id || "root" });
      } else {
        await refresh();
      }
    }, "폴더를 삭제했습니다.");
  }
  function enterOrg(id: string) {
    navigate({
      academic_year: applied.academic_year || currentYear,
      org_id: id,
      audience: options.organizations.find((org) => org.id === id)
        ?.can_read_shared
        ? "organization"
        : "private",
      folder_id: "root",
    });
  }
  function visitMode(mode: "favorite" | "private" | "organization" | "trash") {
    if (mode === "favorite") {
      navigate({ favorite: "true" });
      return;
    }
    navigate({
      academic_year: applied.academic_year,
      org_id: applied.org_id,
      audience: mode === "trash" ? "all" : mode,
      trash: mode === "trash" ? "true" : "false",
      folder_id: browser && mode !== "trash" ? "root" : "",
    });
  }
  function search(e: FormEvent) {
    e.preventDefault();
    setPage(0);
    const q = filters.q.trim();
    const acrossYear = q && !searchHere && filters.trash !== "true";
    const next = acrossYear
      ? {
          ...filters,
          q,
          folder_id: "",
          org_id: filters.org_id === applied.org_id ? "" : filters.org_id,
          audience: privateMode ? "private" : "all",
        }
      : { ...filters, q };
    setFilters(next);
    setApplied(next);
  }
  const crumbs: LibraryFolder[] = [];
  for (
    let f = currentFolder;
    f && !crumbs.some((c) => c.id === f!.id);
    f = folders.find((p) => p.id === f!.parent_id) || null
  )
    crumbs.unshift(f);
  const visibleFolders =
    applied.trash === "false"
      ? folders.filter((f) =>
          applied.q && !applied.folder_id
            ? f.name.toLocaleLowerCase().includes(applied.q.toLocaleLowerCase())
            : f.parent_id === (currentFolder?.id || null) &&
              f.name
                .toLocaleLowerCase()
                .includes(applied.q.toLocaleLowerCase()),
        )
      : [];
  // On the year page, same-named top-level shared folders of different organizations
  // show as one folder; opening it lists all of them together.
  const groupMode = applied.folder_group !== "";
  const yearView =
    !browser &&
    !groupMode &&
    !applied.q &&
    applied.trash === "false" &&
    applied.favorite !== "true" &&
    Boolean(applied.academic_year);
  const groupKey = (name: string) => name.trim().toLocaleLowerCase();
  const groupMembers = (name: string) =>
    folders.filter(
      (f) =>
        f.parent_id === null &&
        f.audience !== "private" &&
        groupKey(f.name) === groupKey(name),
    );
  const isGroup = (folder: LibraryFolder | null) =>
    Boolean(folder?.id.startsWith("group:"));
  const folderGroups: LibraryFolder[] = [];
  if (yearView)
    for (const folder of visibleFolders) {
      if (
        folder.audience === "private" ||
        folderGroups.some((g) => groupKey(g.name) === groupKey(folder.name))
      )
        continue;
      folderGroups.push({
        ...folder,
        id: `group:${groupKey(folder.name)}`,
        org_id: "",
        can_remove: groupMembers(folder.name).some((m) => m.can_remove),
      });
    }
  const groupFolderIds = new Set(
    groupMode ? groupMembers(applied.folder_group).map((f) => f.id) : [],
  );
  const shownFolders = yearView
    ? [
        ...folderGroups,
        ...visibleFolders.filter((f) => f.audience === "private"),
      ]
    : groupMode
      ? folders.filter((f) => f.parent_id && groupFolderIds.has(f.parent_id))
      : visibleFolders;
  function canMoveIntoGroup(row: LibraryDocument, group: LibraryFolder) {
    return (
      row.can_move &&
      row.audience !== "private" &&
      row.academic_year === group.academic_year &&
      !groupMembers(group.name).some((m) => m.id === row.folder_id)
    );
  }
  async function moveIntoGroup(row: LibraryDocument, group: LibraryFolder) {
    if (busy || loading || !canMoveIntoGroup(row, group)) return;
    await perform(async () => {
      await api(`/documents/${row.id}/move-into`, {
        name: group.name,
        color: group.color,
        expected_revision: row.revision,
      });
      await latestRefresh.current();
    }, `‘${row.title}’ 자료를 ‘${group.name}’ 폴더로 이동했습니다.`);
  }
  function canMoveTo(row: LibraryDocument, folder: LibraryFolder | null) {
    const folderId = folder?.id || "root";
    return (
      row.can_move &&
      (row.folder_id || "root") !== folderId &&
      row.org_id === (folder?.org_id || applied.org_id) &&
      row.academic_year ===
        (folder?.academic_year ?? Number(applied.academic_year)) &&
      // Shared folders take any shared file (each keeps its own readers); private only private.
      (row.audience === "private") ===
        ((folder?.audience || applied.audience) === "private")
    );
  }
  const trashView = applied.trash === "true";
  const showOrganizationPicker =
    Boolean(applied.academic_year) &&
    !browser &&
    !trashView &&
    !privateMode &&
    !applied.q &&
    applied.favorite !== "true" &&
    options.organizations.length > 0;
  function pick(id: string) {
    setPicked((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }
  async function setFavorite(ids: string[], favorite: boolean) {
    const before = rows;
    // Show the star at once; roll back if the server refuses.
    setRows((list) =>
      list
        .map((row) =>
          ids.includes(row.id) ? { ...row, is_favorite: favorite } : row,
        )
        .filter((row) => applied.favorite !== "true" || row.is_favorite),
    );
    setDetail((row) =>
      row && ids.includes(row.id) ? { ...row, is_favorite: favorite } : row,
    );
    try {
      for (const id of ids)
        await api(`/documents/${id}/favorite`, { favorite });
      if (applied.favorite === "true" && !favorite)
        setTotal((count) => Math.max(0, count - ids.length));
    } catch (e) {
      setRows(before);
      throw e;
    }
  }
  const pickedRows = rows.filter((row) => picked.has(row.id));
  const allStarred =
    pickedRows.length > 0 && pickedRows.every((row) => row.is_favorite);
  const trashable = pickedRows.filter((row) => row.can_manage);
  function download(row: LibraryDocument) {
    const link = document.createElement("a");
    link.href = `/api/documents/${encodeURIComponent(row.id)}/versions/${row.current_version}/download`;
    link.download = row.filename;
    link.click();
  }
  function cardAction(action: CardAction, row: LibraryDocument) {
    if (action === "preview") void perform(() => open(row.id, true), "");
    else if (action === "download") download(row);
    else if (action === "pick") pick(row.id);
    else if (action === "favorite")
      void perform(
        () => setFavorite([row.id], !row.is_favorite),
        row.is_favorite ? "즐겨찾기에서 뺐습니다." : "즐겨찾기에 추가했습니다.",
      );
    else if (
      action === "trash" &&
      window.confirm(`‘${row.title}’ 자료를 휴지통으로 옮길까요?`)
    )
      void perform(async () => {
        await api(`/documents/${row.id}/trash`, {
          expected_revision: row.revision,
        });
        setDetail((selected) => (selected?.id === row.id ? null : selected));
        await refresh();
      }, `‘${row.title}’ 자료를 휴지통으로 옮겼습니다.`);
    else if (action === "purge") void purgeRows([row]);
    else if (action === "restore")
      void perform(async () => {
        await api(`/documents/${row.id}/restore`, {
          expected_revision: row.revision,
        });
        setDetail((selected) => (selected?.id === row.id ? null : selected));
        await refresh();
      }, `‘${row.title}’ 자료를 복원했습니다.`);
  }
  const movable = pickedRows.filter(
    (row) =>
      row.can_move &&
      (row.audience === "organization" || row.audience === "private"),
  );
  async function openMove() {
    setError("");
    if (!movable.length) {
      setError(
        "고른 자료 중 옮길 수 있는 자료가 없습니다. 단체 공유·개인 보관 자료만 폴더로 옮길 수 있습니다.",
      );
      return;
    }
    const places = new Set(
      movable.map(
        (row) => `${row.org_id}|${row.academic_year}|${row.audience}`,
      ),
    );
    if (places.size > 1) {
      setError(
        "같은 단체·연도·공유 방식의 자료만 함께 옮길 수 있습니다. 한 곳의 자료만 골라 주세요.",
      );
      return;
    }
    const first = movable[0];
    const audience = first.audience as "private" | "organization";
    await perform(async () => {
      const list = await api<LibraryFolder[]>(
        `/documents/folders?${new URLSearchParams({ org_id: first.org_id, academic_year: String(first.academic_year), audience })}`,
      );
      setMoveTargets({
        org: first.org_id,
        year: first.academic_year,
        audience,
        folders: list.filter((folder) => folder.org_id === first.org_id),
      });
    }, "");
  }
  function pathOf(folder: LibraryFolder, list: LibraryFolder[]) {
    const names = [folder.name];
    let parentId = folder.parent_id;
    while (parentId && names.length <= list.length) {
      const parent = list.find((entry) => entry.id === parentId);
      if (!parent) break;
      names.unshift(parent.name);
      parentId = parent.parent_id;
    }
    return names.join(" / ");
  }
  async function movePicked(folder: LibraryFolder | null) {
    const target = folder?.id || null;
    const rowsToMove = movable.filter(
      (row) => (row.folder_id || null) !== target,
    );
    setMoveTargets(null);
    await perform(
      async () => {
        for (const row of rowsToMove)
          await api(`/documents/${row.id}/move`, {
            folder_id: target,
            expected_revision: row.revision,
          });
        setPicked(new Set());
        setDetail((selected) =>
          selected && rowsToMove.some((row) => row.id === selected.id)
            ? null
            : selected,
        );
        await refresh();
      },
      `${rowsToMove.length}개 자료를 ${folder ? `‘${folder.name}’ 폴더` : "최상위"}로 옮겼습니다.`,
    );
  }
  function downloadPicked() {
    pickedRows.forEach((row, index) =>
      window.setTimeout(() => download(row), index * 400),
    );
    setNotice({ message: `${pickedRows.length}개 파일을 내려받습니다.` });
  }
  /** Delete trashed files for good; the notice at the bottom counts them. */
  async function purgeRows(targets: LibraryDocument[]) {
    const purgeable = targets.filter((row) => row.deleted_at && row.can_manage);
    if (
      !purgeable.length ||
      !window.confirm(
        purgeable.length === 1
          ? `‘${purgeable[0].title}’ 파일을 영구 삭제할까요? 삭제하면 되돌릴 수 없습니다.`
          : `선택한 ${purgeable.length}개 파일을 영구 삭제할까요? 삭제하면 되돌릴 수 없습니다.`,
      )
    )
      return;
    let done = 0;
    await perform(async () => {
      try {
        for (const row of purgeable) {
          await api(`/documents/${row.id}/purge`, {
            expected_revision: row.revision,
          });
          done += 1;
        }
      } finally {
        setPicked(new Set());
        setDetail((row) =>
          row && purgeable.some((item) => item.id === row.id) ? null : row,
        );
        await refresh();
      }
    }, `${purgeable.length}개의 파일이 삭제되었습니다.`);
    if (done && done < purgeable.length)
      setNotice({ message: `${done}개의 파일이 삭제되었습니다.` });
  }
  /** 휴지통 비우기: everything in the trash this person may manage, across all pages. */
  async function emptyTrash() {
    if (
      !total ||
      !window.confirm(
        `휴지통의 자료 ${total}개를 모두 영구 삭제할까요? 삭제하면 되돌릴 수 없습니다.`,
      )
    )
      return;
    let purged: number | null = null;
    await perform(async () => {
      const result = await api<{ purged: number }>(
        "/documents/trash/empty",
        {},
      );
      purged = result.purged;
      setPicked(new Set());
      setDetail(null);
      await refresh();
    }, "");
    if (purged !== null)
      setNotice({ message: `${purged}개의 파일이 삭제되었습니다.` });
  }
  async function restorePicked() {
    const restorable = pickedRows.filter((row) => row.can_manage);
    if (!restorable.length) return;
    await perform(async () => {
      for (const row of restorable)
        await api(`/documents/${row.id}/restore`, {
          expected_revision: row.revision,
        });
      setPicked(new Set());
      await refresh();
    }, `${restorable.length}개 자료를 복원했습니다.`);
  }
  async function trashPicked() {
    if (
      !trashable.length ||
      !window.confirm(
        trashable.length === pickedRows.length
          ? `선택한 ${trashable.length}개 자료를 휴지통으로 옮길까요?`
          : `선택한 ${pickedRows.length}개 중 관리 권한이 있는 ${trashable.length}개만 휴지통으로 옮길까요?`,
      )
    )
      return;
    await perform(async () => {
      for (const row of trashable)
        await api(`/documents/${row.id}/trash`, {
          expected_revision: row.revision,
        });
      setPicked(new Set());
      setDetail((row) =>
        row && trashable.some((item) => item.id === row.id) ? null : row,
      );
      await refresh();
    }, `${trashable.length}개 자료를 휴지통으로 옮겼습니다.`);
  }
  useEffect(() => {
    if (!picked.size) setMoveTargets(null);
  }, [picked.size]);
  useEffect(() => {
    if (!moveTargets) return;
    const close = (event: PointerEvent) => {
      if (
        !(event.target as Element).closest(
          ".library-move, .folder-dialog, dialog",
        )
      )
        setMoveTargets(null);
    };
    window.addEventListener("pointerdown", close);
    return () => window.removeEventListener("pointerdown", close);
  }, [moveTargets]);
  useEffect(() => {
    if (!picked.size) return;
    const clear = (event: KeyboardEvent) => {
      if (event.key === "Escape") setPicked(new Set());
    };
    window.addEventListener("keydown", clear);
    return () => window.removeEventListener("keydown", clear);
  }, [picked.size]);
  function endFileDrag() {
    setDraggedFile(null);
    setActiveDropTarget(null);
  }
  async function moveFile(row: LibraryDocument, folder: LibraryFolder | null) {
    if (busy || loading || !canMoveTo(row, folder)) return;
    const requestId = latestRequest.current;
    await perform(
      async () => {
        await api(`/documents/${row.id}/move`, {
          folder_id: folder?.id ?? null,
          expected_revision: row.revision,
        });
        if (requestId === latestRequest.current) {
          setDetail((selected) => (selected?.id === row.id ? null : selected));
          if (applied.folder_id && rows.some((file) => file.id === row.id)) {
            setRows((files) => files.filter((file) => file.id !== row.id));
            setTotal((count) => Math.max(0, count - 1));
          }
        }
        try {
          await latestRefresh.current();
        } catch {
          setError("자료 목록을 갱신하지 못했습니다. 새로고침해 주세요.");
        }
      },
      `‘${row.title}’ 자료를 ${folder ? `‘${folder.name}’ 폴더` : "최상위"}로 이동했습니다.`,
    );
  }
  function fileDragProps(row: LibraryDocument) {
    if (
      busy ||
      loading ||
      (![null, ...crumbs, ...visibleFolders, ...folders].some((folder) =>
        canMoveTo(row, folder),
      ) &&
        !folderGroups.some((group) => canMoveIntoGroup(row, group)))
    )
      return;
    return {
      draggable: true,
      onDragStart: (event: DragEvent<HTMLButtonElement>) => {
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData(fileDragType, row.id);
        setDraggedFile(row);
      },
      onDragEnd: endFileDrag,
    };
  }
  function folderDropProps(folder: LibraryFolder | null) {
    if (folder && isGroup(folder)) return groupDropProps(folder);
    if (busy || loading || !draggedFile || !canMoveTo(draggedFile, folder))
      return;
    const target = folder?.id || "root";
    return {
      "data-drop-state": activeDropTarget === target ? "active" : "available",
      onDragOver: (event: DragEvent<HTMLButtonElement>) => {
        if (!event.dataTransfer.types.includes(fileDragType)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        setActiveDropTarget(target);
      },
      onDragLeave: (event: DragEvent<HTMLButtonElement>) => {
        if (
          event.relatedTarget instanceof Node &&
          event.currentTarget.contains(event.relatedTarget)
        )
          return;
        setActiveDropTarget((active) => (active === target ? null : active));
      },
      onDrop: (event: DragEvent<HTMLButtonElement>) => {
        if (event.dataTransfer.getData(fileDragType) !== draggedFile.id) return;
        event.preventDefault();
        endFileDrag();
        void moveFile(draggedFile, folder);
      },
    };
  }
  function groupDropProps(group: LibraryFolder) {
    if (
      busy ||
      loading ||
      !draggedFile ||
      !canMoveIntoGroup(draggedFile, group)
    )
      return;
    return {
      "data-drop-state": activeDropTarget === group.id ? "active" : "available",
      onDragOver: (event: DragEvent<HTMLButtonElement>) => {
        if (!event.dataTransfer.types.includes(fileDragType)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        setActiveDropTarget(group.id);
      },
      onDragLeave: (event: DragEvent<HTMLButtonElement>) => {
        if (
          event.relatedTarget instanceof Node &&
          event.currentTarget.contains(event.relatedTarget)
        )
          return;
        setActiveDropTarget((active) => (active === group.id ? null : active));
      },
      onDrop: (event: DragEvent<HTMLButtonElement>) => {
        if (event.dataTransfer.getData(fileDragType) !== draggedFile.id) return;
        event.preventDefault();
        endFileDrag();
        void moveIntoGroup(draggedFile, group);
      },
    };
  }
  function folderPath(folder: LibraryFolder) {
    const names = [folder.name];
    let parentId = folder.parent_id;
    while (parentId && names.length <= folders.length) {
      const parent = folders.find((entry) => entry.id === parentId);
      if (!parent) break;
      names.unshift(parent.name);
      parentId = parent.parent_id;
    }
    return names.join(" / ");
  }
  const writable = options.units.filter(
    (u) => !applied.org_id || u.org_id === applied.org_id,
  );
  const folderWritable = currentFolder
    ? writable.filter((unit) =>
        unit.audiences.some((a) => a.key === currentFolder.audience),
      )
    : writable;
  const uploadUnits = folderWritable.length ? folderWritable : options.units;
  const uploadFolder = folderWritable.length ? currentFolder : null;
  const uploadUnit =
    uploadUnits.find(
      (unit) =>
        browser &&
        !privateMode &&
        unit.audiences.some((a) => a.key === "organization"),
    ) || uploadUnits[0];
  const years = [
    ...new Set([
      ...(options.years || []),
      Number(currentYear),
      ...(applied.academic_year ? [Number(applied.academic_year)] : []),
    ]),
  ].sort((a, b) => b - a);
  const uploadOptions = { ...options, units: uploadUnits };
  const currentVersion = detail?.versions.find(
    (version) => version.version === detail.current_version,
  );
  return (
    <div className="document-library">
      <header className="library-heading">
        <h1>자료실</h1>
        <div className="library-actions">
          <button
            disabled={
              !writable.length ||
              busy ||
              loading ||
              groupMode ||
              trashView ||
              applied.favorite === "true" ||
              (privateMode && !browser)
            }
            onClick={() => setNewFolder(true)}
          >
            ＋ 새 폴더
          </button>
          <button
            className="primary"
            disabled={!options.units.length || busy || loading}
            onClick={() => setUpload("new")}
          >
            ＋ 자료 등록
          </button>
        </div>
      </header>
      {(applied.academic_year || browser) && (
        <nav className="library-breadcrumbs" aria-label="자료실 경로">
          <button
            aria-label="자료실 처음으로"
            onClick={() => navigate({ academic_year: currentYear })}
          >
            자료실
          </button>
          {applied.academic_year && (
            <>
              <span>›</span>
              <button
                onClick={() =>
                  navigate({ academic_year: applied.academic_year })
                }
              >
                {applied.academic_year}년
              </button>
            </>
          )}
          {groupMode && (
            <>
              <span>›</span>
              <button
                onClick={() =>
                  navigate({
                    academic_year: applied.academic_year,
                    folder_group: applied.folder_group,
                  })
                }
              >
                {applied.folder_group}
              </button>
            </>
          )}
          {browser && (
            <>
              <span>›</span>
              <button onClick={() => enterOrg(applied.org_id)}>
                {currentOrg?.name || "단체"}
              </button>
              <span>›</span>
              <button
                {...folderDropProps(null)}
                onClick={() =>
                  navigate({
                    academic_year: applied.academic_year,
                    org_id: applied.org_id,
                    audience: applied.audience,
                    folder_id: "root",
                  })
                }
              >
                {privateMode ? "개인 보관" : "단체 공유"}
              </button>
            </>
          )}
          {crumbs.map((f) => (
            <span className="library-crumb" key={f.id}>
              <span>›</span>
              <button
                {...folderDropProps(f)}
                onClick={() =>
                  navigate({
                    academic_year: applied.academic_year,
                    org_id: applied.org_id,
                    audience: applied.audience,
                    folder_id: f.id,
                  })
                }
              >
                {f.name}
              </button>
            </span>
          ))}
        </nav>
      )}
      {navigationTarget &&
        createPortal(
          <LibraryNavigation
            years={years}
            year={applied.academic_year}
            mode={
              applied.trash === "true"
                ? "trash"
                : applied.favorite === "true"
                  ? "favorite"
                  : privateMode
                    ? "private"
                    : browser
                      ? "organization"
                      : "year"
            }
            onYear={(year) => navigate({ academic_year: year })}
            onMode={visitMode}
            tree={
              currentOrg && !trashView
                ? {
                    orgId: currentOrg.id,
                    orgName: currentOrg.name,
                    rootLabel: privateMode ? "개인 보관" : "단체 공유",
                    folders,
                    current: applied.folder_id || "root",
                    files: treeFiles,
                    openFile: detail?.id,
                  }
                : null
            }
            onTreeFolder={(folder) =>
              navigate({
                academic_year: applied.academic_year,
                org_id: applied.org_id,
                audience: applied.audience,
                folder_id: folder?.id || "root",
              })
            }
            onTreeFile={(id) => void perform(() => open(id, true), "")}
            onFolderMenu={openFolderMenu}
            folderDropProps={folderDropProps}
          />,
          navigationTarget,
        )}
      <div className="library-workarea">
        <div className="library-main" ref={libraryMain}>
          <div className="library-file-heading">
            <h2>
              {applied.trash === "true"
                ? "휴지통"
                : applied.favorite === "true"
                  ? "즐겨찾기"
                  : applied.q
                    ? "검색 결과"
                    : (groupMode && applied.folder_group) ||
                      currentFolder?.name ||
                      (privateMode
                        ? "개인 보관"
                        : browser
                          ? "단체 공유"
                          : applied.academic_year
                            ? `${applied.academic_year}년 자료`
                            : "전체 자료")}{" "}
              <span className="count">{total}</span>
            </h2>
            {trashView && (
              <button
                type="button"
                className="library-empty-trash"
                disabled={busy || loading || !total}
                onClick={() => void emptyTrash()}
              >
                휴지통 비우기
              </button>
            )}
            <div className="library-view-buttons">
              <button
                aria-label="카드 보기"
                aria-pressed={grid}
                onClick={() => setGrid(true)}
              >
                ▦
              </button>
              <button
                aria-label="목록 보기"
                aria-pressed={!grid}
                onClick={() => setGrid(false)}
              >
                ☷
              </button>
              <button
                aria-label="자료 새로고침"
                disabled={busy || loading}
                onClick={() =>
                  void perform(changed, "자료 목록을 새로 확인했습니다.")
                }
              >
                ↻
              </button>
            </div>
          </div>
          <form className="library-search-form" onSubmit={search}>
            <label className="library-search-input">
              <span aria-hidden="true">⌕</span>
              <input
                aria-label="자료 검색"
                placeholder={
                  applied.academic_year
                    ? `${applied.academic_year}년 자료 검색`
                    : "제목·파일명·폴더 검색"
                }
                maxLength={150}
                value={filters.q}
                onChange={(e) => setFilters({ ...filters, q: e.target.value })}
              />
            </label>
            {browser && applied.trash === "false" && (
              <select
                aria-label="검색 범위"
                value={searchHere ? "location" : "year"}
                onChange={(event) =>
                  setSearchHere(event.target.value === "location")
                }
              >
                <option value="year">이 연도 전체</option>
                <option value="location">현재 위치</option>
              </select>
            )}
            <button disabled={loading || busy}>검색 적용</button>
          </form>
          <div className="library-list-toolbar">
            <div className="library-type-chips" aria-label="파일 형식 필터">
              {fileTypes.map(([key, label]) => (
                <button
                  key={key}
                  aria-pressed={applied.file_type === key}
                  onClick={() => {
                    setPage(0);
                    setFilters({ ...filters, file_type: key });
                    setApplied({ ...applied, file_type: key });
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
            <label className="library-sort">
              정렬
              <select
                aria-label="자료 정렬"
                value={applied.sort}
                onChange={(e) => {
                  setPage(0);
                  setFilters({ ...filters, sort: e.target.value });
                  setApplied({ ...applied, sort: e.target.value });
                }}
              >
                <option value="updated">수정 날짜</option>
                <option value="name">이름</option>
                <option value="size">크기</option>
              </select>
            </label>
            <button
              className="library-sort-direction"
              aria-label={
                applied.descending === "true"
                  ? "오름차순으로 정렬"
                  : "내림차순으로 정렬"
              }
              onClick={() => {
                const descending =
                  applied.descending === "true" ? "false" : "true";
                setPage(0);
                setFilters({ ...filters, descending });
                setApplied({ ...applied, descending });
              }}
            >
              {applied.descending === "true" ? "↓" : "↑"}
            </button>
          </div>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          {showOrganizationPicker && (
            <section
              className="library-organization-picker"
              aria-labelledby="library-organization-heading"
            >
              <h3 id="library-organization-heading">단체별 자료실</h3>
              <div className="library-folder-grid">
                {options.organizations.map((organization) => (
                  <button
                    type="button"
                    key={organization.id}
                    className="library-folder-card"
                    aria-label={organization.name}
                    disabled={busy}
                    onClick={() => enterOrg(organization.id)}
                  >
                    <FolderIcon />
                    <span>
                      <strong>{organization.name}</strong>
                      <small>
                        {organization.can_read_shared
                          ? "단체 공유"
                          : "개인 보관"}
                      </small>
                    </span>
                  </button>
                ))}
              </div>
            </section>
          )}
          {picked.size > 0 && (
            <div
              className="library-selection-bar"
              role="toolbar"
              aria-label="선택한 자료"
            >
              <strong className="library-selection-count">
                {picked.size}개 선택
              </strong>
              <button
                type="button"
                className="library-selection-all"
                onClick={() =>
                  setPicked(
                    picked.size === rows.length
                      ? new Set()
                      : new Set(rows.map((row) => row.id)),
                  )
                }
              >
                {picked.size === rows.length ? "모두 해제" : "모두 선택"}
              </button>
              {trashView ? (
                <div className="library-selection-actions">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void restorePicked()}
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3M4.5 4.5v4h4" />
                    </svg>
                    복원
                  </button>
                  <button
                    type="button"
                    className="is-danger"
                    disabled={busy}
                    onClick={() => void purgeRows(pickedRows)}
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5h9l1-12.5M10 11v5.5M14 11v5.5" />
                    </svg>
                    영구 삭제
                  </button>
                </div>
              ) : (
                <div className="library-selection-actions">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void perform(
                        () =>
                          setFavorite(
                            pickedRows.map((row) => row.id),
                            !allStarred,
                          ),
                        allStarred
                          ? "즐겨찾기에서 뺐습니다."
                          : "즐겨찾기에 추가했습니다.",
                      )
                    }
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M12 3.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.2-4.1 5.8-.8z" />
                    </svg>
                    {allStarred ? "즐겨찾기 해제" : "즐겨찾기"}
                  </button>
                  <span className="library-move">
                    <button
                      type="button"
                      disabled={busy}
                      aria-haspopup="dialog"
                      aria-expanded={Boolean(moveTargets)}
                      onClick={() =>
                        moveTargets ? setMoveTargets(null) : void openMove()
                      }
                    >
                      <svg viewBox="0 0 24 24" aria-hidden="true">
                        <path d="M3.5 7.5a2 2 0 0 1 2-2h3.8l1.7 1.8h7.5a2 2 0 0 1 2 2v8.2a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2zM12 10.5v5M9.5 13h5" />
                      </svg>
                      폴더로 옮기기
                    </button>
                    {moveTargets && (
                      <div
                        className="library-move-panel"
                        role="dialog"
                        aria-label="옮길 폴더 고르기"
                        onKeyDown={(event) => {
                          if (event.key === "Escape") {
                            event.stopPropagation();
                            setMoveTargets(null);
                          }
                        }}
                      >
                        <p>옮길 폴더</p>
                        <button
                          type="button"
                          onClick={() => void movePicked(null)}
                          autoFocus
                        >
                          <FolderIcon />
                          <span>
                            최상위 (
                            {moveTargets.audience === "private"
                              ? "개인 보관"
                              : "단체 공유"}
                            )
                          </span>
                        </button>
                        {moveTargets.folders.map((folder) => (
                          <button
                            type="button"
                            key={folder.id}
                            onClick={() => void movePicked(folder)}
                          >
                            <FolderIcon color={folder.color} />
                            <span>{pathOf(folder, moveTargets.folders)}</span>
                          </button>
                        ))}
                        <button
                          type="button"
                          className="library-move-new"
                          onClick={() => setMoveIntoNewFolder(true)}
                        >
                          ＋ 새 폴더 만들어 옮기기
                        </button>
                      </div>
                    )}
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={downloadPicked}
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M12 4v11M7 10.5l5 5 5-5M5 19.5h14" />
                    </svg>
                    내려받기
                  </button>
                  <button
                    type="button"
                    className="is-danger"
                    disabled={busy || !trashable.length}
                    onClick={() => void trashPicked()}
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5h9l1-12.5M10 11v5.5M14 11v5.5" />
                    </svg>
                    휴지통으로
                  </button>
                </div>
              )}
              <button
                type="button"
                className="library-selection-close"
                aria-label="선택 해제"
                title="선택 해제 (Esc)"
                onClick={() => setPicked(new Set())}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M6 6l12 12M18 6L6 18" />
                </svg>
              </button>
            </div>
          )}
          {notice && (
            <div
              className="library-notice"
              style={noticeCenter === null ? undefined : { left: noticeCenter }}
            >
              <span role="status">{notice.message}</span>
              <button
                type="button"
                className="library-notice-close"
                aria-label="알림 닫기"
                onClick={() => setNotice(null)}
              >
                <span aria-hidden="true">×</span>
              </button>
            </div>
          )}
          {loading ? (
            <p className="library-empty" role="status">
              자료를 불러오고 있습니다…
            </p>
          ) : (
            <LibraryFiles
              rows={rows}
              folders={shownFolders}
              grid={grid}
              selected={detail?.id}
              picked={picked}
              selectable
              onPick={pick}
              onAction={cardAction}
              onFavorite={(row) =>
                void perform(() => setFavorite([row.id], !row.is_favorite), "")
              }
              busy={busy}
              fileDragProps={fileDragProps}
              folderDropProps={folderDropProps}
              folderSubtitle={(folder) => {
                if (isGroup(folder)) {
                  const members = groupMembers(folder.name);
                  return members.length > 1
                    ? `${members.length}개 단체 · 단체 공유`
                    : `${options.organizations.find((o) => o.id === members[0]?.org_id)?.name || ""} · 단체 공유`;
                }
                return browser
                  ? applied.q
                    ? folderPath(folder)
                    : ""
                  : `${options.organizations.find((o) => o.id === folder.org_id)?.name || ""} · ${folder.parent_id ? folderPath(folder) : folder.audience === "private" ? "개인 보관" : "단체 공유"}`;
              }}
              onOpen={(id) => void perform(() => open(id, true), "")}
              onFolder={(f) => {
                if (isGroup(f)) {
                  navigate({
                    academic_year: applied.academic_year,
                    folder_group: f.name,
                  });
                  return;
                }
                navigate({
                  academic_year: String(f.academic_year),
                  org_id: f.org_id,
                  audience: f.audience,
                  folder_id: f.id,
                });
              }}
              onFolderMenu={openFolderMenu}
              folderMenuId={folderMenu?.folder.id}
            />
          )}
          {!loading && !rows.length && !shownFolders.length && (
            <div className="library-empty">
              <span aria-hidden="true">▱</span>
              <h3>
                {applied.trash === "true"
                  ? "휴지통이 비어 있습니다"
                  : applied.favorite === "true"
                    ? "즐겨찾기한 자료가 없습니다"
                    : "아직 자료가 없습니다"}
              </h3>
              <p>
                {applied.q || applied.file_type
                  ? "검색 조건을 바꾸어 다시 찾아보세요."
                  : applied.favorite === "true"
                    ? "자료 카드의 별을 누르면 여기에 모입니다."
                    : !isAdmin &&
                        !options.organizations.some(
                          (org) => org.can_read_shared,
                        )
                      ? "단체 공유 자료를 보려면 현재 유효한 담당 역할이 필요합니다."
                      : "새 폴더를 만들거나 첫 파일을 등록해 보세요."}
              </p>
            </div>
          )}
          <div className="library-pagination">
            <button
              disabled={!page || loading}
              onClick={() => setPage(page - 1)}
            >
              이전
            </button>
            <span>
              {page + 1} / {Math.max(1, Math.ceil(total / 20))}
            </span>
            <button
              disabled={(page + 1) * 20 >= total || loading}
              onClick={() => setPage(page + 1)}
            >
              다음
            </button>
          </div>
        </div>
      </div>
      {folderMenu &&
        createPortal(
          <div
            className="library-more-menu library-folder-menu"
            ref={folderMenuRef}
            role="menu"
            aria-label={`${folderMenu.folder.name} 폴더 메뉴`}
            style={{ left: folderMenu.x, top: folderMenu.y }}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                setFolderMenu(null);
                folderMenu.trigger.focus();
              }
              if (event.key === "Tab") setFolderMenu(null);
            }}
          >
            <div
              className="library-folder-swatches"
              role="group"
              aria-label="폴더 색 바꾸기"
            >
              {folderColors.map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  role="menuitemradio"
                  aria-checked={folderMenu.folder.color === value}
                  aria-label={label}
                  title={label}
                  data-folder-color={value}
                  onClick={() => {
                    folderMenu.trigger.focus();
                    recolorFolder(folderMenu.folder, value);
                  }}
                >
                  <span aria-hidden="true" />
                </button>
              ))}
            </div>
            <button
              type="button"
              role="menuitem"
              className="is-danger"
              onClick={() => {
                folderMenu.trigger.focus();
                removeFolder(folderMenu.folder);
              }}
            >
              폴더 삭제
            </button>
          </div>,
          document.body,
        )}
      {previewOpen && detail && currentVersion && !detail.deleted_at && (
        <DocumentViewer
          key={`${detail.id}-${detail.current_version}`}
          row={detail}
          version={currentVersion}
          onClose={() => {
            // Closing the preview leaves nothing open beside the cards.
            setPreviewOpen(false);
            setDetail(null);
          }}
        />
      )}
      {upload && (
        <UploadDialog
          target={upload}
          options={uploadOptions}
          time={time}
          folderName={uploadFolder?.name}
          defaults={{
            academic_year: Number(applied.academic_year || currentYear),
            unit_id: uploadUnit?.id || "",
            audience:
              uploadFolder?.audience ||
              (browser &&
              !privateMode &&
              uploadUnit?.org_id === applied.org_id &&
              uploadUnit.audiences.some((a) => a.key === "organization")
                ? "organization"
                : "private"),
            folder_id: uploadFolder?.id || null,
          }}
          onClose={() => setUpload(null)}
          onSaved={async (ids, audience) => {
            await refresh();
            setNotice({
              message: `${ids.length}개 파일을 등록했습니다.${audience ? ` 열람 대상은 ‘${audience}’입니다.` : ""}`,
            });
          }}
        />
      )}
      {moveIntoNewFolder && moveTargets && (
        <FolderDialog
          options={options}
          year={moveTargets.year}
          org={moveTargets.org}
          audience={moveTargets.audience}
          parent={null}
          onClose={() => setMoveIntoNewFolder(false)}
          onSaved={async (folder) => {
            setMoveIntoNewFolder(false);
            if (
              folder.org_id !== moveTargets.org ||
              folder.academic_year !== moveTargets.year ||
              folder.audience !== moveTargets.audience
            ) {
              setMoveTargets(null);
              setError(
                "새 폴더를 만들었지만 고른 자료와 단체·연도·공유 방식이 달라 옮기지 않았습니다.",
              );
              await refresh();
              return;
            }
            await movePicked(folder);
          }}
        />
      )}
      {newFolder && (
        <FolderDialog
          options={options}
          year={Number(applied.academic_year || currentYear)}
          org={applied.org_id}
          audience={privateMode ? "private" : "organization"}
          parent={currentFolder}
          onClose={() => setNewFolder(false)}
          onSaved={async (f) => {
            // On the year page the new folder appears there as one folder; stay.
            if (!applied.org_id) {
              await refresh();
              return;
            }
            await refresh();
            navigate({
              academic_year: String(f.academic_year),
              org_id: f.org_id,
              audience: f.audience,
              folder_id: f.id,
            });
          }}
        />
      )}
    </div>
  );
}
