import { uiText } from '../../../i18n/locale';
import { exportFile, importFile } from "./spreadsheetFile";
import type { Workbook } from "./types";
import type { ScenarioDelivery } from "./scenarioFile";

export type ImportResult = ReturnType<typeof importFile>;
export type ExportResult = ReturnType<typeof exportFile>;
export type FileRequest = { book: Workbook; file?: { name: string; data: Uint8Array }; delivery?: ScenarioDelivery };

self.onmessage = ({ data }: MessageEvent<FileRequest>) => {
  try {
    if (data.file) self.postMessage(importFile(data.book, data.file.name, data.file.data));
    else {
      const result = exportFile(data.book, data.delivery);
      self.postMessage(result, { transfer: [result.buffer] });
    }
  } catch (error) {
    const message = error instanceof Error && /[\u4e00-\u9fff]/.test(error.message)
      ? error.message : uiText("工作簿格式异常，请检查文件是否损坏、加密或包含不受支持的内容");
    self.postMessage({ error: message });
  }
};
