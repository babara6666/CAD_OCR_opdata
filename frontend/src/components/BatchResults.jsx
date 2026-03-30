import { useState } from "react";
import ReactMarkdown from "react-markdown";
import JSZip from "jszip";
import { saveAs } from "file-saver";

// ── JSON syntax highlighter (lightweight, no dependency) ──────────────────────
const JsonHighlight = ({ text }) => {
  const highlighted = text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(
      /("(?:[^"\\]|\\.)*")\s*:/g,
      '<span style="color:#7dd3fc">$1</span>:'
    )
    .replace(
      /:\s*("(?:[^"\\]|\\.)*")/g,
      ': <span style="color:#86efac">$1</span>'
    )
    .replace(
      /:\s*(-?\d+(?:\.\d+)?)/g,
      ': <span style="color:#fbbf24">$1</span>'
    )
    .replace(
      /:\s*(true|false|null)/g,
      ': <span style="color:#f472b6">$1</span>'
    );
  return (
    <pre
      className="text-xs font-mono text-slate-200 whitespace-pre-wrap leading-relaxed"
      dangerouslySetInnerHTML={{ __html: highlighted }}
    />
  );
};

// ── HTML preview via sandboxed iframe ────────────────────────────────────────
const HtmlPreview = ({ html }) => {
  const blob = new Blob([html], { type: "text/html" });
  const url = URL.createObjectURL(blob);
  return (
    <iframe
      src={url}
      className="w-full h-[400px] rounded border border-slate-200 dark:border-[#233648] bg-white"
      sandbox="allow-same-origin"
      title="HTML preview"
    />
  );
};

// ── Helpers ───────────────────────────────────────────────────────────────────
const formatFileSize = (bytes) => {
  if (!bytes) return "—";
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / (1024 * 1024)).toFixed(1) + " MB";
};

const EXT_MAP = { markdown: ".md", json: ".json", html: ".html" };
const MIME_MAP = {
  markdown: "text/markdown",
  json: "application/json",
  html: "text/html",
};

// ── Component ─────────────────────────────────────────────────────────────────
const BatchResults = ({ results, onNewUpload }) => {
  const [expandedIndex, setExpandedIndex] = useState(null);
  // "preview" | "raw"  (markdown), "pretty" | "raw" (json), "preview" | "raw" (html)
  const [viewModes, setViewModes] = useState({});

  const succeeded = results.filter((r) => r.success);
  const failed = results.filter((r) => !r.success);
  const totalTime = results.reduce((s, r) => s + (r.processing_time || 0), 0);

  const fmt = results[0]?.output_format || "markdown";

  const getViewMode = (idx) => viewModes[idx] || (fmt === "json" ? "pretty" : "preview");
  const setViewMode = (idx, mode) =>
    setViewModes((prev) => ({ ...prev, [idx]: mode }));

  const handleCopy = (content) => navigator.clipboard.writeText(content);

  const handleDownloadSingle = (result) => {
    const ext = EXT_MAP[fmt] || ".txt";
    const mime = MIME_MAP[fmt] || "text/plain";
    const blob = new Blob([result.content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = result.filename.replace(/\.[^.]+$/, ext);
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const handleDownloadAll = async () => {
    const zip = new JSZip();
    const ext = EXT_MAP[fmt] || ".txt";
    succeeded.forEach((r) => {
      zip.file(r.filename.replace(/\.[^.]+$/, ext), r.content);
    });
    const blob = await zip.generateAsync({ type: "blob" });
    saveAs(blob, `ocr_results_${fmt}.zip`);
  };

  return (
    <div className="w-full max-w-[1024px] flex flex-col gap-6">

      {/* Header */}
      <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4">
        <div className="flex flex-col gap-1">
          <div className="flex items-center gap-2 text-green-600 dark:text-green-400">
            <span className="material-symbols-outlined text-[20px] fill-1">check_circle</span>
            <span className="text-sm font-semibold uppercase tracking-wider">Batch Complete</span>
          </div>
          <h1 className="text-3xl font-bold tracking-tight text-slate-900 dark:text-white">
            {succeeded.length} of {results.length} files converted
          </h1>
          <div className="flex items-center gap-3 text-sm text-slate-500 dark:text-[#92adc9]">
            <span>Total: {totalTime.toFixed(1)}s</span>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-slate-100 dark:bg-[#233648] text-xs font-medium">
              <span className="material-symbols-outlined text-[12px]">data_object</span>
              {fmt.toUpperCase()}
            </span>
            {failed.length > 0 && (
              <span className="text-red-500">{failed.length} failed</span>
            )}
          </div>
        </div>
        <div className="flex gap-3">
          {succeeded.length > 1 && (
            <button
              onClick={handleDownloadAll}
              className="flex items-center gap-2 rounded-lg h-10 px-5 bg-primary hover:bg-blue-600 text-white text-sm font-bold transition-all shadow-md shadow-primary/20"
            >
              <span className="material-symbols-outlined text-[20px]">folder_zip</span>
              Download All (.zip)
            </button>
          )}
        </div>
      </div>

      {/* Results list */}
      <div className="flex flex-col gap-3">
        {results.map((result, index) => {
          const isExpanded = expandedIndex === index;
          const viewMode = getViewMode(index);

          return (
            <div
              key={`${result.filename}-${index}`}
              className="rounded-xl border border-slate-200 dark:border-[#233648] bg-white dark:bg-[#15202b] shadow-sm overflow-hidden"
            >
              {/* File row */}
              <button
                onClick={() => setExpandedIndex(isExpanded ? null : index)}
                className="w-full flex items-center gap-4 p-4 hover:bg-slate-50 dark:hover:bg-[#192633] transition-colors text-left"
              >
                <div className={`flex-shrink-0 size-10 rounded-lg flex items-center justify-center ${
                  result.success
                    ? "bg-green-50 dark:bg-green-500/10 text-green-500"
                    : "bg-red-50 dark:bg-red-500/10 text-red-500"
                }`}>
                  <span className="material-symbols-outlined text-xl">
                    {result.success ? "check_circle" : "error"}
                  </span>
                </div>

                <div className="flex flex-col flex-1 min-w-0 gap-1">
                  <p className="text-sm font-bold truncate">{result.filename}</p>
                  <div className="flex items-center gap-3 text-xs text-slate-500 dark:text-[#92adc9]">
                    {result.success ? (
                      <>
                        <span>{formatFileSize(result.file_size)}</span>
                        <span>·</span>
                        <span>{result.processing_time?.toFixed(2)}s</span>
                        {result.page_count > 0 && (
                          <><span>·</span><span>{result.page_count} page{result.page_count > 1 ? "s" : ""}</span></>
                        )}
                        {result.element_count > 0 && (
                          <><span>·</span><span>{result.element_count} elements</span></>
                        )}
                      </>
                    ) : (
                      <span className="text-red-500">{result.error}</span>
                    )}
                  </div>
                  {result.blur_score > 0 && (
                    <div className="flex items-center gap-1.5 flex-wrap">
                      {[
                        { icon: "blur_on", label: `Blur ${result.blur_score?.toFixed(2)}` },
                        { icon: "light_mode", label: `Brightness ${result.brightness?.toFixed(0)}` },
                        { icon: "contrast", label: `Contrast ${result.contrast?.toFixed(0)}` },
                      ].map(({ icon, label }) => (
                        <span key={label} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-slate-100 dark:bg-[#233648] text-xs text-slate-500 dark:text-[#92adc9]">
                          <span className="material-symbols-outlined text-[12px]">{icon}</span>
                          {label}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                {result.success && (
                  <span className={`material-symbols-outlined text-xl text-slate-400 transition-transform ${isExpanded ? "rotate-180" : ""}`}>
                    expand_more
                  </span>
                )}
              </button>

              {/* Expanded content */}
              {isExpanded && result.success && (
                <div className="border-t border-slate-200 dark:border-[#233648]">
                  {/* Toolbar */}
                  <div className="flex items-center justify-between p-3 bg-slate-50 dark:bg-[#111a22]">
                    {/* View toggle */}
                    <div className="flex h-8 items-center justify-center rounded-lg bg-slate-200 dark:bg-[#233648] p-1">
                      {fmt === "markdown" && (
                        <>
                          {["preview", "raw"].map((m) => (
                            <button
                              key={m}
                              onClick={() => setViewMode(index, m)}
                              className={`flex cursor-pointer h-full items-center justify-center rounded px-3 text-xs font-medium transition-all capitalize ${
                                viewMode === m
                                  ? "bg-white dark:bg-[#111a22] text-primary shadow-sm"
                                  : "text-slate-500 dark:text-[#92adc9]"
                              }`}
                            >
                              {m === "preview" ? "Preview" : "Raw MD"}
                            </button>
                          ))}
                        </>
                      )}
                      {fmt === "json" && (
                        <>
                          {["pretty", "raw"].map((m) => (
                            <button
                              key={m}
                              onClick={() => setViewMode(index, m)}
                              className={`flex cursor-pointer h-full items-center justify-center rounded px-3 text-xs font-medium transition-all ${
                                viewMode === m
                                  ? "bg-white dark:bg-[#111a22] text-primary shadow-sm"
                                  : "text-slate-500 dark:text-[#92adc9]"
                              }`}
                            >
                              {m === "pretty" ? "Highlighted" : "Raw JSON"}
                            </button>
                          ))}
                        </>
                      )}
                      {fmt === "html" && (
                        <>
                          {["preview", "raw"].map((m) => (
                            <button
                              key={m}
                              onClick={() => setViewMode(index, m)}
                              className={`flex cursor-pointer h-full items-center justify-center rounded px-3 text-xs font-medium transition-all ${
                                viewMode === m
                                  ? "bg-white dark:bg-[#111a22] text-primary shadow-sm"
                                  : "text-slate-500 dark:text-[#92adc9]"
                              }`}
                            >
                              {m === "preview" ? "HTML Preview" : "Raw HTML"}
                            </button>
                          ))}
                        </>
                      )}
                    </div>

                    <div className="flex gap-2">
                      <button
                        onClick={() => handleCopy(result.content)}
                        className="flex items-center gap-1.5 rounded-lg h-8 px-3 bg-white border border-slate-200 hover:bg-slate-50 dark:bg-[#233648] dark:border-transparent dark:hover:bg-[#2f455a] text-slate-700 dark:text-white text-xs font-bold transition-all"
                      >
                        <span className="material-symbols-outlined text-[16px]">content_copy</span>
                        Copy
                      </button>
                      <button
                        onClick={() => handleDownloadSingle(result)}
                        className="flex items-center gap-1.5 rounded-lg h-8 px-3 bg-primary hover:bg-blue-600 text-white text-xs font-bold transition-all"
                      >
                        <span className="material-symbols-outlined text-[16px]">download</span>
                        {EXT_MAP[fmt]}
                      </button>
                    </div>
                  </div>

                  {/* Content */}
                  <div className={`max-h-[500px] overflow-y-auto p-6 ${fmt === "json" ? "bg-[#0d1117]" : "bg-white dark:bg-[#0d131a]"}`}>
                    {fmt === "markdown" && viewMode === "preview" && (
                      <div className="max-w-none prose prose-sm prose-slate dark:prose-invert prose-headings:font-display prose-headings:font-bold prose-a:text-primary">
                        <ReactMarkdown>{result.content}</ReactMarkdown>
                      </div>
                    )}
                    {fmt === "markdown" && viewMode === "raw" && (
                      <pre className="text-sm font-mono text-slate-800 dark:text-slate-200 whitespace-pre-wrap">
                        {result.content}
                      </pre>
                    )}
                    {fmt === "json" && viewMode === "pretty" && (
                      <JsonHighlight text={result.content} />
                    )}
                    {fmt === "json" && viewMode === "raw" && (
                      <pre className="text-xs font-mono text-slate-200 whitespace-pre-wrap">
                        {result.content}
                      </pre>
                    )}
                    {fmt === "html" && viewMode === "preview" && (
                      <HtmlPreview html={result.content} />
                    )}
                    {fmt === "html" && viewMode === "raw" && (
                      <pre className="text-xs font-mono text-slate-800 dark:text-slate-200 whitespace-pre-wrap">
                        {result.content}
                      </pre>
                    )}
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Footer */}
      <div className="flex flex-col sm:flex-row justify-between items-center bg-slate-50 dark:bg-[#111a22] border border-slate-200 dark:border-[#233648] rounded-xl p-6 gap-4">
        <div className="flex flex-col gap-1">
          <h3 className="text-slate-900 dark:text-white font-semibold">Done!</h3>
          <p className="text-slate-500 dark:text-[#92adc9] text-sm">
            Download the results or process another batch.
          </p>
        </div>
        <div className="flex gap-3 w-full sm:w-auto">
          <button
            onClick={onNewUpload}
            className="flex-1 sm:flex-none flex items-center justify-center rounded-lg h-12 px-6 bg-slate-200 dark:bg-[#233648] hover:bg-slate-300 dark:hover:bg-[#2f455a] text-slate-900 dark:text-white text-base font-bold transition-all"
          >
            New Batch
          </button>
          {succeeded.length > 1 && (
            <button
              onClick={handleDownloadAll}
              className="flex-1 sm:flex-none flex min-w-[160px] cursor-pointer items-center justify-center rounded-lg h-12 px-6 bg-primary hover:bg-blue-600 active:bg-blue-700 text-white text-base font-bold leading-normal tracking-wide transition-all shadow-lg shadow-primary/25"
            >
              Download All (.zip)
            </button>
          )}
          {succeeded.length === 1 && (
            <button
              onClick={() => handleDownloadSingle(succeeded[0])}
              className="flex-1 sm:flex-none flex min-w-[160px] cursor-pointer items-center justify-center rounded-lg h-12 px-6 bg-primary hover:bg-blue-600 active:bg-blue-700 text-white text-base font-bold leading-normal tracking-wide transition-all shadow-lg shadow-primary/25"
            >
              Download {EXT_MAP[fmt]}
            </button>
          )}
        </div>
      </div>
    </div>
  );
};

export default BatchResults;
