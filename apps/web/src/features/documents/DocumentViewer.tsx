import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent,
  type UIEvent,
} from "react";
import { downloadFile, type LibraryDocument, type LibraryVersion } from "./api";
import FileTypeBadge from "./FileTypeBadge";
import { api } from "../../shared/api";

type ReaderContent =
  | { kind: "pages"; page_count: number }
  | { kind: "text"; text: string; truncated: boolean }
  | { kind: "unavailable" };

function ReaderPage({
  src,
  label,
  zoomed = false,
  fallback,
  lazy = false,
}: {
  src: string;
  label: string;
  zoomed?: boolean;
  fallback?: string;
  lazy?: boolean;
}) {
  const [status, setStatus] = useState<"loading" | "ready" | "error">(
    "loading",
  );
  return (
    <div className={`library-reader-page${zoomed ? " is-zoomed" : ""}`}>
      {status !== "error" && (
        <img
          src={src}
          alt={label}
          draggable={false}
          loading={lazy ? "lazy" : "eager"}
          onLoad={() => setStatus("ready")}
          onError={() => setStatus("error")}
        />
      )}
      {status === "loading" && <p>페이지를 불러오는 중…</p>}
      {status === "error" && (
        <p role="status">{fallback || "이 페이지를 표시할 수 없습니다."}</p>
      )}
    </div>
  );
}

export default function DocumentViewer({
  row,
  version,
  onClose,
}: {
  row: LibraryDocument;
  version: LibraryVersion;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const reader = useRef<HTMLDivElement>(null);
  const drag = useRef<{
    pointerId: number;
    x: number;
    y: number;
    top: number;
    left: number;
  } | null>(null);
  const zoomAnchor = useRef<number | null>(null);
  const [content, setContent] = useState<ReaderContent | null>(null);
  const [page, setPage] = useState(1);
  const [zoomed, setZoomed] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const [downloading, setDownloading] = useState(false);
  const versionUrl = `/documents/${row.id}/versions/${version.version}`;
  const url = `${versionUrl}/read`;
  const canPan =
    content?.kind === "pages" && (content.page_count > 1 || zoomed);
  const rail = useRef<HTMLDivElement>(null);
  const showPage = useCallback((number: number, smooth = false) => {
    const body = reader.current;
    const target = body?.children[number - 1];
    if (body && target instanceof HTMLElement) {
      const still = window.matchMedia(
        "(prefers-reduced-motion: reduce)",
      ).matches;
      // A thumbnail click glides down to its page; keyboard and buttons jump.
      body.scrollTo({
        top: target.offsetTop - 16,
        behavior: smooth && !still ? "smooth" : "auto",
      });
      setPage(number);
    }
  }, []);
  // Keep the highlighted thumbnail in view while the pages scroll.
  useEffect(() => {
    rail.current
      ?.querySelector<HTMLElement>(`[data-page="${page}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [page]);

  useLayoutEffect(() => {
    if (zoomAnchor.current !== null) {
      showPage(zoomAnchor.current);
      zoomAnchor.current = null;
    }
  }, [showPage, zoomed]);

  function trackPage(event: UIEvent<HTMLDivElement>) {
    if (content?.kind !== "pages" || content.page_count <= 1) return;
    const { children, scrollTop, clientHeight, scrollHeight } =
      event.currentTarget;
    // At the very bottom the last page is the one being read, even if it never reaches the top.
    if (scrollTop + clientHeight >= scrollHeight - 2) {
      setPage(children.length);
      return;
    }
    const center = scrollTop + clientHeight / 2;
    let first = 0;
    let last = children.length;
    while (first < last) {
      const middle = Math.floor((first + last) / 2);
      if ((children[middle] as HTMLElement).offsetTop <= center)
        first = middle + 1;
      else last = middle;
    }
    setPage(Math.max(1, first));
  }

  function startDrag(event: PointerEvent<HTMLDivElement>) {
    const body = event.currentTarget;
    if (
      !canPan ||
      event.pointerType !== "mouse" ||
      event.button !== 0 ||
      event.target === body
    )
      return;
    event.preventDefault();
    body.focus({ preventScroll: true });
    body.setPointerCapture(event.pointerId);
    drag.current = {
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      top: body.scrollTop,
      left: body.scrollLeft,
    };
    setDragging(true);
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    const start = drag.current;
    if (start?.pointerId !== event.pointerId) return;
    event.currentTarget.scrollTop = start.top + start.y - event.clientY;
    event.currentTarget.scrollLeft = start.left + start.x - event.clientX;
  }

  function finishDrag(event: PointerEvent<HTMLDivElement>) {
    if (drag.current?.pointerId !== event.pointerId) return;
    drag.current = null;
    setDragging(false);
  }

  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    let active = true;
    void api<ReaderContent>(url)
      .then((result) => {
        if (active) setContent(result);
      })
      .catch((reason: Error) => {
        if (active) {
          setContent({ kind: "unavailable" });
          setError(reason.message);
        }
      });
    return () => {
      active = false;
    };
  }, [url]);

  async function download() {
    setError("");
    setDownloading(true);
    try {
      await downloadFile(row.id, version);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setDownloading(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      className="library-viewer"
      aria-labelledby="library-viewer-title"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <div className="library-viewer-layout">
        <header className="library-viewer-toolbar">
          <h2 id="library-viewer-title">
            <FileTypeBadge filename={version.filename} />
            <span>
              {row.title}
              <small>
                미리보기 · v{version.version}
                {content?.kind === "pages" && content.page_count > 1
                  ? ` · ${content.page_count}쪽`
                  : ""}
              </small>
            </span>
          </h2>
          {content?.kind === "pages" && (
            <div className="library-viewer-pager">
              {content.page_count > 1 && (
                <>
                  <button
                    type="button"
                    aria-label="이전 페이지"
                    disabled={page === 1}
                    onClick={() => showPage(page - 1)}
                  >
                    ‹
                  </button>
                  <span aria-live="polite">
                    {page} / {content.page_count}
                  </span>
                  <button
                    type="button"
                    aria-label="다음 페이지"
                    disabled={page === content.page_count}
                    onClick={() => showPage(page + 1)}
                  >
                    ›
                  </button>
                </>
              )}
              <button
                type="button"
                className="library-viewer-zoom"
                aria-pressed={zoomed}
                onClick={() => {
                  zoomAnchor.current = page;
                  setZoomed(!zoomed);
                }}
              >
                {zoomed ? "화면 맞춤" : "확대"}
              </button>
            </div>
          )}
          <div className="library-viewer-actions">
            <button
              type="button"
              className="primary"
              disabled={downloading}
              onClick={() => void download()}
            >
              다운로드
            </button>
            <button
              type="button"
              className="library-viewer-close"
              aria-label="미리보기 닫기"
              title="닫기 (Esc)"
              onClick={onClose}
              autoFocus
            >
              ✕
            </button>
          </div>
        </header>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="library-viewer-main">
          {content?.kind === "pages" && content.page_count > 1 && (
            <nav
              ref={rail}
              className="library-viewer-rail"
              aria-label="페이지 목록"
            >
              {Array.from({ length: content.page_count }, (_, index) => (
                <button
                  type="button"
                  key={index + 1}
                  data-page={index + 1}
                  aria-current={page === index + 1 ? "page" : undefined}
                  aria-label={`${index + 1}페이지로 이동`}
                  onClick={() => showPage(index + 1, true)}
                >
                  <img
                    src={`/api${url}/pages/${index + 1}`}
                    alt=""
                    loading="lazy"
                    draggable={false}
                  />
                  <span>{index + 1}</span>
                </button>
              ))}
            </nav>
          )}
          <div
            ref={reader}
            className={`library-reader-body${canPan ? " can-pan" : ""}${dragging ? " is-dragging" : ""}`}
            tabIndex={0}
            role="region"
            aria-label="파일 내용"
            onScroll={trackPage}
            onPointerDown={startDrag}
            onPointerMove={moveDrag}
            onLostPointerCapture={finishDrag}
          >
            {!content && <p role="status">파일을 불러오는 중…</p>}
            {content?.kind === "pages" &&
              Array.from({ length: content.page_count }, (_, index) => (
                <ReaderPage
                  key={index + 1}
                  src={`/api${url}/pages/${index + 1}`}
                  label={`${index + 1}페이지`}
                  zoomed={zoomed}
                  lazy={index > 0}
                />
              ))}
            {content?.kind === "text" && (
              <article className="library-reader-text">
                <pre>{content.text || "표시할 텍스트가 없습니다."}</pre>
                {content.truncated && (
                  <p>
                    미리보기 분량을 넘는 내용은 다운로드에서 확인할 수 있습니다.
                  </p>
                )}
              </article>
            )}
            {content?.kind === "unavailable" && !error && (
              <ReaderPage
                src={`/api${versionUrl}/preview`}
                label="파일 표지"
                fallback="이 파일은 다운로드해서 열 수 있습니다."
              />
            )}
          </div>
        </div>
      </div>
    </dialog>
  );
}
