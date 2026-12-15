import { uiText } from '../../../i18n/locale';
import type { ExportResult, FileRequest, ImportResult } from "./fileWorker";

// Both single-file exports and a research handoff use the same worker path.
// Never recalculate or serialize a large workbook on the UI thread.
export function runFileTask(request: FileRequest & { file?: never }, signal?: AbortSignal): Promise<ExportResult>;
export function runFileTask(request: FileRequest, signal?: AbortSignal): Promise<ExportResult | ImportResult>;
export function runFileTask(request: FileRequest, signal?: AbortSignal): Promise<ExportResult | ImportResult> {
  return new Promise((resolve, reject) => {
    signal?.throwIfAborted();
    const task = new Worker(new URL("./fileWorker.ts", import.meta.url), { type: "module" });
    const stop = () => {
      clearTimeout(timeout);
      task.terminate();
      signal?.removeEventListener("abort", cancel);
    };
    const cancel = () => { stop(); reject(new DOMException("已取消", "AbortError")); };
    const timeout = window.setTimeout(() => { stop(); reject(new Error(uiText("处理超时，请精简工作簿后重试"))); }, 30000);
    signal?.addEventListener("abort", cancel, { once: true });
    task.onerror = () => { stop(); reject(new Error(uiText("文件处理组件未能加载，请刷新页面后重试"))); };
    task.onmessage = ({ data }) => {
      stop();
      if (data.error) reject(new Error(data.error)); else resolve(data);
    };
    try {
      task.postMessage(request, request.file ? [request.file.data.buffer as ArrayBuffer] : []);
    } catch (error) { stop(); reject(error); }
  });
}
