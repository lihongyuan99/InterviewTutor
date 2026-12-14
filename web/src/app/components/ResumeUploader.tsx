import { useRef, useState } from "react";
import { FileUp, Loader2, Upload } from "lucide-react";
import { uploadResume, type Resume } from "../../lib/api";
import { notifyError, notifySuccess } from "../../lib/toast";

const ACCEPT = ".pdf,.docx,.md,.markdown,.txt";
const MAX_BYTES = 10 * 1024 * 1024;

interface ResumeUploaderProps {
  onParsed?: (resume: Resume) => void;
  onCancel?: () => void;
  targetRole?: string;
  targetCompanies?: string;
}

export function ResumeUploader({ onParsed, onCancel, targetRole, targetCompanies }: ResumeUploaderProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [fileName, setFileName] = useState("");
  const [parsing, setParsing] = useState(false);
  const [dragging, setDragging] = useState(false);

  const handleFiles = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file || parsing) return;
    if (file.size > MAX_BYTES) {
      notifyError("文件超过 10MB 上限");
      return;
    }
    setFileName(file.name);
    setParsing(true);
    try {
      const result = await uploadResume(file, {
        targetRole: targetRole || undefined,
        targetCompanies: targetCompanies || undefined,
      });
      notifySuccess("简历解析完成");
      onParsed?.(result.resume);
    } catch (caught) {
      notifyError(caught instanceof Error ? caught.message : "简历上传失败");
    } finally {
      setParsing(false);
    }
  };

  return (
    <>
      <input
        ref={inputRef}
        type="file"
        accept={ACCEPT}
        className="hidden"
        onChange={(event) => {
          void handleFiles(event.target.files);
          event.target.value = "";
        }}
      />
      <button
        type="button"
        aria-label="上传简历"
        disabled={parsing}
        className={`group flex w-full min-w-0 flex-1 cursor-pointer flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed px-4 py-10 text-center transition-colors disabled:cursor-wait sm:py-14 ${
          dragging
            ? "border-blue-500 bg-blue-50 dark:bg-blue-950/40"
            : "border-blue-200 bg-[#f6f9ff] hover:border-blue-400 hover:bg-blue-50 dark:border-blue-900 dark:bg-blue-950/20 dark:hover:border-blue-500 dark:hover:bg-blue-950/40"
        }`}
        onClick={() => inputRef.current?.click()}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          void handleFiles(event.dataTransfer.files);
        }}
      >
        <span className="pointer-events-none flex size-14 items-center justify-center rounded-2xl bg-[var(--detail-soft)] text-[var(--detail-accent)]">
          {parsing ? <Loader2 className="size-7 animate-spin" /> : <FileUp size={28} />}
        </span>
        <span className="pointer-events-none font-semibold">
          {parsing ? "正在解析简历…" : dragging ? "松开以上传简历" : "将简历拖到这里"}
        </span>
        <span className="pointer-events-none max-w-full text-xs text-[var(--detail-muted)]">
          {parsing ? fileName : "支持 PDF、DOCX、Markdown 和 TXT，最大 10 MB"}
        </span>
        {!parsing && <span className="goal-cta pointer-events-none mt-2"><Upload size={16} />选择文件</span>}
      </button>
      {onCancel && <button type="button" className="goal-secondary self-center" disabled={parsing} onClick={onCancel}>取消重新上传</button>}
    </>
  );
}
