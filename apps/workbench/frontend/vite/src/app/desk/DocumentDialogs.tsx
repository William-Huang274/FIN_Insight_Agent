import { uiText } from '../../i18n/locale';
import React from 'react';
import type { Editor } from '@tiptap/core';
import { FileText, FileType2, Printer } from 'lucide-react';
import { literal } from './DocumentModel';
import { safeLink, sourceLabel } from './PublishingContent';
import { Dialog } from './PublishingTools';
import type { readDocument } from './DocumentActions';

export function ReferenceDialog({editor, close, citation}: {editor: Editor; close: () => void; citation: boolean}) {
  const {doc, selection} = editor.state;
  const selected = doc.textBetween(selection.from, selection.to, ' ');
  const link = citation ? '' : safeLink(editor.getAttributes('link').href);
  const [title, setTitle] = React.useState(citation ? '' : selected);
  const [url, setURL] = React.useState(link);
  const [period, setPeriod] = React.useState('');
  const [unit, setUnit] = React.useState('');
  const [ref, setRef] = React.useState('');
  const target = safeLink(url);
  const invalid = url.trim() ? !target : !citation;
  const multiple = !selection.$from.sameParent(selection.$to);
  function submit() {
    if (invalid || !editor.isEditable) return;
    const mark = target ? [{type: 'link', attrs: {href: target}}] : [];
    if (citation) {
      const label = sourceLabel({title: title.trim(), period: period.trim(), unit: unit.trim(), ref: ref.trim()});
      editor.chain().focus().insertContentAt(selection.to, literal('〔' + label + '〕', mark)).run();
    } else if (selected && selected === title) {
      editor.chain().focus().setLink({href: target}).run();
    } else {
      editor.chain().focus().insertContent(literal(title.trim() || target, mark)).run();
    }
    close();
  }

  const label = citation ? uiText("添加引用") : link ? uiText("编辑链接") : uiText("插入链接");
  return <Dialog title={label} close={close}>
    <form className="fp-form" onSubmit={e => {e.preventDefault(); submit();}}>
      <label>{citation ? uiText("来源名称") : uiText("显示文字")}
        <input autoFocus={citation || !selected} required={citation} readOnly={!citation && multiple} value={title}
          placeholder={citation ? uiText("例如，公司年度报告") : uiText("留空则显示网址")} onChange={e => setTitle(e.target.value)}/>
      </label>
      {citation && <>
        <label>{uiText("报告期")}<input placeholder={uiText("例如，2025 年度")} value={period} onChange={e => setPeriod(e.target.value)}/></label>
        <label>{uiText("单位")}<input placeholder={uiText("例如，人民币百万元")} value={unit} onChange={e => setUnit(e.target.value)}/></label>
        <label>{uiText("原文定位")}<input placeholder={uiText("页码、表号、版次或来源编号")} value={ref} onChange={e => setRef(e.target.value)}/></label>
      </>}
      <label>{citation ? uiText("原文链接（选填）") : uiText("链接地址")}
        <input autoFocus={!citation && !!selected} placeholder="https://" value={url} required={!citation} onChange={e => setURL(e.target.value)}/>
      </label>
      {invalid && url && <p className="fp-error" role="alert">{uiText("请使用有效的公开网页或已授权的项目资料链接。")}</p>}
      {target && <a href={target} target="_blank" rel="noopener noreferrer">{uiText("在新标签页查看")}</a>}
      <div className="fp-actions">
        {link && <button type="button" className="fp-button" onClick={() => {
          editor.chain().focus().unsetLink().run();
          close();
        }}>{uiText("移除链接")}</button>}
        <button type="button" className="fp-button" onClick={close}>{uiText("取消")}</button>
        <button type="submit" disabled={invalid || (citation && !title.trim())} className="fp-button fp-primary">{label}</button>
      </div>
    </form>
  </Dialog>;
}

export function TableDialog({editor, close}: {editor: Editor; close: () => void}) {
  const [rows, setRows] = React.useState('4');
  const [cols, setCols] = React.useState('3');
  const [header, setHeader] = React.useState(true);
  return <Dialog title={uiText("插入空白表格")} close={close}>
    <form className="fp-form" onSubmit={e => {
      e.preventDefault();
      editor.chain().focus().insertTable({rows: +rows, cols: +cols, withHeaderRow: header}).run();
      close();
    }}>
      <label>{uiText("行数")}<input type="number" min={1} max={200} required value={rows} onChange={e => setRows(e.target.value)}/></label>
      <label>{uiText("列数")}<input type="number" min={1} max={63} required value={cols} onChange={e => setCols(e.target.value)}/></label>
      <label className="fp-tick">
        <input type="checkbox" checked={header} onChange={e => setHeader(e.target.checked)}/>{uiText("首行为表头")}</label>
      <div className="fp-actions">
        <button type="button" className="fp-button" onClick={close}>{uiText("取消")}</button>
        <button type="submit" className="fp-button fp-primary">{uiText("插入表格")}</button>
      </div>
    </form>
  </Dialog>;
}

export type ImportDraft = Awaited<ReturnType<typeof readDocument>>;
export function ImportDialog({draft, close, apply}: {draft: ImportDraft; close: () => void; apply: (replace: boolean) => void}) {
  return <Dialog title={uiText("导入文稿")} close={close}>
    <strong className="fp-filename">{draft.name}</strong>
    <div className="fp-preview">{draft.preview}</div>
    <p className="fp-help">{draft.hint}{" " + uiText("导入后可撤销。")}</p>
    <div className="fp-actions">
      <button type="button" className="fp-button" onClick={close}>{uiText("取消")}</button>
      <button type="button" className="fp-button" onClick={() => apply(true)}>{uiText("替换整篇")}</button>
      <button type="button" className="fp-button fp-primary" onClick={() => apply(false)}>{uiText("插入到光标处")}</button>
    </div>
  </Dialog>;
}

export function ExportDialog({close, save, hasNotes}: {
  close: () => void; save: (kind: 'docx' | 'md' | 'pdf', compact: boolean, includeNotes: boolean) => void; hasNotes: boolean;
}) {
  const [compact, layout] = React.useState(false);
  const [notes, include] = React.useState(hasNotes);
  return <Dialog title={uiText("导出文稿")} close={close}>
    <div className="fp-delivery-options">
      <label><input type="checkbox" checked={compact} onChange={e => layout(e.target.checked)}/>{uiText("紧凑排版（Word 和 PDF）")}</label>
      <small>{uiText("缩小页边距、段距和图片，适合一页简报。请检查实际分页。")}</small>
      {hasNotes && <>
        <label><input type="checkbox" checked={notes} onChange={e => include(e.target.checked)}/>{uiText("附图表出处明细")}</label>
        <small>{uiText("Word 加入批注，Markdown 附在文末。可能含内部链接和版本编号。PDF 仅显示图注。")}</small>
      </>}
    </div>
    <div className="fp-media-list">
      <button type="button" onClick={() => save('docx', compact, notes)}><FileType2 size={23}/>
        <span>{uiText("Word 文档（.docx）")}<small>{uiText("保留可编辑的标题、文字、表格和内嵌图片。")}</small></span>
      </button>
      <button type="button" onClick={() => save('pdf', compact, notes)}><Printer size={23}/>
        <span>{uiText("打印或保存为 PDF")}<small>{uiText("在打印窗口选择“另存为 PDF”。")}</small></span>
      </button>
      <button type="button" onClick={() => save('md', compact, notes)}><FileText size={23}/>
        <span>Markdown（.md）<small>{uiText("图片以数据形式内嵌，复杂格式和跨行表格会简化。")}</small></span>
      </button>
    </div>
  </Dialog>;
}
