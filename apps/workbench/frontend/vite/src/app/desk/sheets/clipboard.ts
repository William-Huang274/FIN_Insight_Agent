import { uiText } from '../../../i18n/locale';
import { LIMIT } from "./addresses";

export function parseClipboard(raw: string, expectedRows?: number) {
  if (raw.length > 4 * 1024 * 1024) throw new Error(uiText("一次最多粘贴 4 MiB 文本"));
  const normalized = raw.replace(/\r\n?/g, "\n");
  const text = normalized.replace(/\n$/, "");
  const rows: string[][] = [[]];
  let field = "", quoted = false, count = 0;
  for (let i = 0; i <= text.length; i++) {
    const ch = text[i];
    if (quoted && ch === '"') {
      if (text[i + 1] === '"') { field += '"'; i++; }
      else quoted = false;
    } else if (ch === '"' && !quoted && !field) quoted = true;
    else if (ch === undefined || (!quoted && (ch === "\t" || ch === "\n"))) {
      if (++count > LIMIT.cells) throw new Error(uiText("一次最多粘贴 60,000 个单元格"));
      rows[rows.length - 1].push(field);
      field = "";
      if (ch === "\n") rows.push([]);
    } else field += ch;
  }
  if (quoted) throw new Error(uiText("粘贴的表格中有未闭合的引号"));
  // An explicit rectangular selection can distinguish an empty final row from Excel's terminator.
  if (expectedRows === rows.length + 1 && normalized.endsWith("\n")) rows.push([""]);
  return rows;
}
