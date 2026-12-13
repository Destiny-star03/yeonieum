import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../../shared/api";
import type { FolderColor, LibraryFolder, LibraryOptions } from "./api";

export const folderColors: [FolderColor, string][] = [
  ["red", "빨강"],
  ["orange", "주황"],
  ["yellow", "노랑"],
  ["green", "초록"],
  ["blue", "파랑"],
  ["indigo", "남색"],
  ["violet", "보라"],
];

/**
 * A new folder is made where you are: inside the open folder, in the open organization,
 * or, on the year page (no organization open), in every organization at once.
 * Only the name and color are asked.
 */
export default function FolderDialog({
  options,
  year,
  org,
  audience,
  parent,
  onClose,
  onSaved,
}: {
  options: LibraryOptions;
  year: number;
  /** The open organization; empty on the year page. */
  org: string;
  audience: "private" | "organization";
  parent: LibraryFolder | null;
  onClose: () => void;
  onSaved: (folder: LibraryFolder) => Promise<void>;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [color, setColor] = useState<FolderColor>("blue");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [saved, setSaved] = useState<LibraryFolder | null>(null);
  // A private folder always belongs to one organization, so "everywhere" is shared only.
  const everywhere = !org && !parent && audience !== "private";
  const organizations = options.organizations.filter((o) =>
    options.units.some((u) => u.org_id === o.id),
  );
  const orgName = options.organizations.find((o) => o.id === org)?.name || "";
  const where = parent
    ? `‘${parent.name}’ 안에 만듭니다.`
    : everywhere
      ? `${year}년의 모든 단체(${organizations.length}개)에 함께 만듭니다. 연도 화면에는 폴더 하나로 보이고, 각 단체의 자료는 그 단체 사람만 봅니다.`
      : `${year}년 ${orgName} · ${audience === "private" ? "개인 보관" : "단체 공유"}에 만듭니다.`;
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    let folder = saved;
    try {
      if (!folder && everywhere) {
        const data = {
          name,
          academic_year: year,
          audience: "organization" as const,
          color,
        };
        const result = await api<{
          folders: { id: string; org_id: string }[];
        }>("/documents/folders/all", data);
        folder = {
          ...data,
          ...result.folders[0],
          parent_id: null,
          created_by: "",
          can_remove: true,
        };
        setSaved(folder);
      } else if (!folder) {
        const data = {
          name,
          org_id: parent?.org_id || org,
          academic_year: parent?.academic_year || year,
          audience: parent?.audience || audience,
          parent_id: parent?.id || null,
          color,
        };
        const result = await api<{ id: string }>("/documents/folders", data);
        folder = { ...data, id: result.id, created_by: "", can_remove: true };
        setSaved(folder);
      }
      await onSaved(folder!);
      onClose();
    } catch (e) {
      setError(
        `${folder ? "폴더가 생성되었습니다. 결과를 다시 확인해 주세요. " : ""}${(e as Error).message}`,
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <dialog
      ref={dialog}
      className="library-dialog library-folder-dialog"
      aria-labelledby="folder-dialog-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
    >
      <form onSubmit={submit}>
        <h2 id="folder-dialog-title">새 폴더 만들기</h2>
        <fieldset
          className="library-upload-fields"
          disabled={busy || Boolean(saved)}
        >
          <label>
            폴더 이름
            <input
              autoFocus
              required
              maxLength={100}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="예: 정기 회의, 행사 준비"
            />
          </label>
          <fieldset className="library-folder-colors">
            <legend>폴더 색</legend>
            <div>
              {folderColors.map(([value, label]) => (
                <label key={value} title={label} data-folder-color={value}>
                  <input
                    type="radio"
                    name="folder-color"
                    value={value}
                    aria-label={label}
                    checked={color === value}
                    onChange={() => setColor(value)}
                  />
                  <span aria-hidden="true" />
                </label>
              ))}
            </div>
          </fieldset>
          <p className="form-note">{where}</p>
        </fieldset>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="library-actions">
          <button type="button" disabled={busy} onClick={onClose}>
            취소
          </button>
          <button
            className="primary"
            disabled={busy || (!everywhere && !org && !parent)}
          >
            {busy ? "만드는 중…" : saved ? "결과 다시 확인" : "폴더 만들기"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
