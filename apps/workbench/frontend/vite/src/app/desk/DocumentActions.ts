import { uiText } from '../../i18n/locale';
import type { Editor, JSONContent } from '@tiptap/core';
import { DOMParser } from '@tiptap/pm/model';
import { TextSelection } from '@tiptap/pm/state';
import type { EditorProps, Selection } from './EditorBridge';
import { cleanDocument, literal, parseMarkdown } from './DocumentModel';
import { checkSize } from './PublishingTools';

export function describeSelection(editor: Editor, latest: {current: EditorProps}, paragraph = false): Selection | null {
  const {doc, selection} = editor.state;
  const id = latest.current.id;
  if (selection.empty && (!paragraph || !selection.$from.parent.isTextblock)) return null;
  const from = selection.empty ? selection.$from.start() : selection.from;
  const to = selection.empty ? selection.$from.end() : selection.to;
  const text = doc.textBetween(from, to, '\n', node => node.type.name === 'hardBreak' ? '\n' : node.attrs.alt || '');
  if (!text.trim() && !selection.empty) return null;
  const result: Selection = {label: selection.empty ? uiText("文稿 · 当前段落") : uiText("文稿 · 选中内容"), text};
  let structured = !(selection instanceof TextSelection);
  doc.nodesBetween(from, to, node => {
    if (!['paragraph', 'heading', 'text', 'hardBreak'].includes(node.type.name)) structured = true;
  });
  const same = selection.$from.sameParent(selection.$to);
  if (latest.current.readOnly || (structured && !same)) return result;
  if (same && (selection.$from.parent.type.name === 'codeBlock' ||
    selection.$from.parent.content.content.some(node => node.type.name === 'image'))) return result;
  result.apply = replacement => {
    const props = latest.current;
    if (props.readOnly || props.id !== id || editor.isDestroyed || !editor.isEditable ||
      editor.state.doc !== doc || !editor.state.selection.eq(selection)) {
      props.onNotify('文稿或选区已变化，请重新选择后再应用。');
      return;
    }
    const range = {from, to};
    if (!replacement) editor.chain().focus().deleteRange(range).run();
    else if (same && !replacement.includes('\n')) {
      editor.view.dispatch(editor.state.tr.insertText(replacement, from, to).scrollIntoView());
      editor.commands.focus();
    } else {
      const content = same
        ? replacement.split(/\r?\n/).flatMap((line, i) => [...(i ? [{type: 'hardBreak'}] : []), ...literal(line)])
        : parseMarkdown(replacement).content!;
      editor.chain().focus().insertContentAt(range, content).run();
    }
  };
  return result;
}

export async function readDocument(editor: Editor, file: File) {
  let doc: JSONContent, hint = '';
  if (/\.docx$/i.test(file.name)) {
    const {importWord} = await import('./WordImport');
    const {html, warnings, omitted} = await importWord(file);
    const body = document.createElement('div');
    body.innerHTML = html;
    doc = cleanDocument(DOMParser.fromSchema(editor.schema).parse(body).toJSON());
    hint = '将导入正文、基础格式、表格和能读取的内嵌图片。分页、页眉页脚、批注和复杂样式需重新检查。';
    if (omitted) hint += ' 未导入 ' + omitted + ' 张图片。';
    if (warnings) hint += ' 有 ' + warnings + ' 项格式或内容转换提示，请对照原件。';
  } else {
    if (file.size > 4 * 1024 * 1024) throw new Error(uiText("纯文本或 Markdown 文件最大 4 MiB。"));
    const value = await file.text();
    if (/\.(?:md|mdown|markdown)$/i.test(file.name)) doc = parseMarkdown(value);
    else if (/\.txt$/i.test(file.name)) doc = {type: 'doc', content: value.split(/\r?\n/).map(line => ({type: 'paragraph', content: literal(line)}))};
    else throw new Error(uiText("请选择 DOCX、Markdown 或 TXT 文件。"));
  }
  checkSize({doc});
  const parsed = editor.schema.nodeFromJSON(doc);
  parsed.check();
  if (!parsed.textContent.trim() && !parsed.textBetween(0, parsed.content.size, '', '•')) throw new Error(uiText("没有找到可导入的正文。"));
  return {doc, hint, name: file.name, preview: parsed.textBetween(0, parsed.content.size, '\n', '【图】').slice(0, 300)};
}

// Print an isolated copy, without the project navigation, controls or private side panels.
export async function printDocument(editor: Editor, title: string, compact = false) {
  const frame = document.createElement('iframe');
  frame.title = '打印文稿';
  frame.style.cssText = 'position:fixed;width:1px;height:1px;bottom:0;right:0;border:0;opacity:0;pointer-events:none';
  document.body.append(frame);
  try {
    const win = frame.contentWindow!;
    const body = win.document.body;
    win.document.title = title;
    const style = win.document.createElement('style');
    style.textContent = `
      @page {size:A4; margin:20mm}
      body{margin:0;font:11pt/1.7 "Microsoft YaHei",sans-serif;color:#172d45;overflow-wrap:anywhere}
      p{margin:0 0 .7em;white-space:pre-wrap}
      h1,h2,h3,h4,h5,h6{break-after:avoid;line-height:1.35}
      hr{border:0;border-top:1px solid #9daebe}
      img{max-width:100%;max-height:238mm;object-fit:contain;height:auto;break-inside:avoid}
      a{color:#125f63}blockquote{border-left:3px solid #196f64;margin:0 0 1em;padding-left:1em}
      table{border-collapse:collapse;min-width:0!important;width:100%!important;table-layout:fixed;font-size:10pt;margin:1em 0}
      th,td{border:1px solid #bbc9d3;padding:5pt;overflow-wrap:anywhere}td p,th p{margin:0}th{background:#e9f1f5}
      tr{break-inside:avoid}pre{white-space:pre-wrap}mark{background:#ffea98}
      *{-webkit-print-color-adjust:exact;print-color-adjust:exact}
    `;
    if (compact) style.textContent += `
      @page {size:A4; margin:14mm 15mm}
      body{font-size:10.5pt;line-height:1.44}
      p{margin:0 0 .38em} h1{font-size:17pt} h2{font-size:13pt}
      h1,h2,h3,h4,h5,h6{margin:.55em 0 .28em}
      img{max-height:95mm}p:has(img){break-after:avoid}
      table{font-size:9.5pt;margin:.5em 0}th,td{padding:3pt}
    `;
    win.document.head.append(style);
    // getHTML is generated from the editor schema. No user-provided HTML is rendered.
    body.innerHTML = editor.getHTML();
    body.querySelectorAll('colgroup').forEach(el => el.remove());
    await Promise.all(Array.from(win.document.images, img => img.decode()));
    win.addEventListener('afterprint', () => frame.remove(), {once: true});
    win.focus();
    win.print();
    setTimeout(() => frame.remove(), 120000);
  } catch (e) {
    frame.remove();
    throw e;
  }
}
