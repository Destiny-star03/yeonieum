/** A colored file-type mark: PDF red, Word blue, 한글 sky, Excel green, PowerPoint orange. */
const TYPES: Record<string, { label: string; kind: string; name: string }> = {
  PDF: { label: "PDF", kind: "pdf", name: "PDF 문서" },
  DOC: { label: "DOC", kind: "word", name: "Word 문서" },
  DOCX: { label: "DOC", kind: "word", name: "Word 문서" },
  HWP: { label: "HWP", kind: "hwp", name: "한글 문서" },
  HWPX: { label: "HWP", kind: "hwp", name: "한글 문서" },
  XLS: { label: "XLS", kind: "sheet", name: "Excel 표" },
  XLSX: { label: "XLS", kind: "sheet", name: "Excel 표" },
  CSV: { label: "CSV", kind: "sheet", name: "CSV 표" },
  PPT: { label: "PPT", kind: "slide", name: "PowerPoint 발표 자료" },
  PPTX: { label: "PPT", kind: "slide", name: "PowerPoint 발표 자료" },
  PNG: { label: "IMG", kind: "image", name: "이미지" },
  JPG: { label: "IMG", kind: "image", name: "이미지" },
  JPEG: { label: "IMG", kind: "image", name: "이미지" },
  TXT: { label: "TXT", kind: "text", name: "텍스트" },
};

export function fileType(filename: string) {
  const extension = filename.split(".").pop()?.toUpperCase() || "";
  return (
    TYPES[extension] || {
      label: extension.slice(0, 4) || "FILE",
      kind: "other",
      name: "파일",
    }
  );
}

export default function FileTypeBadge({ filename }: { filename: string }) {
  const type = fileType(filename);
  return (
    <span className={`file-type-badge is-${type.kind}`} title={type.name}>
      {type.label}
    </span>
  );
}
