import { uiText } from '../../i18n/locale';
import React from 'react';
import { EditorContent, useEditor } from '@tiptap/react';
import { Extension, getSchema, type Editor, type JSONContent } from '@tiptap/core';
import { TextSelection } from '@tiptap/pm/state';
import StarterKit from '@tiptap/starter-kit';
import { TextStyleKit } from '@tiptap/extension-text-style';
import Highlight from '@tiptap/extension-highlight';
import TextAlign from '@tiptap/extension-text-align';
import Image from '@tiptap/extension-image';
import { TableKit } from '@tiptap/extension-table';
import {
  BookOpen, ChartColumn, Download, FileUp, Link2, ListTree, Redo2, Search,
  Sparkles, Table2, Undo2,
} from 'lucide-react';
import type { EditorProps } from './EditorBridge';
import { extractDocument, imageData, safeLink, text } from './PublishingContent';
import { checkSize, Dialog, download, localFigure, MediaPicker, Tool, type Media } from './PublishingTools';
import { describeSelection, printDocument, readDocument } from './DocumentActions';
import { cleanDocument, cleanHTML, figureBlocks, parseMarkdown, tableBlocks } from './DocumentModel';
import { FormatBar, PictureBar, TableBar } from './DocumentToolbar';
import { ExportDialog, ImportDialog, ReferenceDialog, TableDialog, type ImportDraft } from './DocumentDialogs';
import { DocumentSearch, FindBar } from './DocumentSearch';
import './document.css';

const localImage = Image.extend({
  // Disable the built-in Markdown shortcut that turns any typed URL into an image request.
  addInputRules: () => [],
  parseHTML: () => [{tag: 'img[src]', getAttrs: node => imageData(node.getAttribute('src')) ? {} : false}],
  renderHTML: ({HTMLAttributes}) => {
    const src = imageData(HTMLAttributes.src);
    return src ? ['img', {...HTMLAttributes, src}] : ['span', uiText("【图片未加载】")];
  }
}).configure({inline: true, allowBase64: true});

const extensions = [
  StarterKit.configure({
    link: {
      openOnClick: false, defaultProtocol: 'https', isAllowedUri: url => !!safeLink(url),
      HTMLAttributes: {rel: 'noopener noreferrer', target: '_blank'},
    },
  }),
  TextStyleKit.configure({backgroundColor: false, lineHeight: false}),
  Highlight,
  TextAlign.configure({types: ['heading', 'paragraph']}),
  TableKit.configure({table: {resizable: true, renderWrapper: true, cellMinWidth: 60}}),
  localImage,
  DocumentSearch,
  Extension.create({
    name: 'finDocumentSources',
    addGlobalAttributes() {
      return [{types: ['paragraph'], attributes: {
        finTrace: {
          default: null, keepOnSplit: false,
          parseHTML: () => null,
          renderHTML: attrs => attrs.finTrace ? {class: 'fp-origin', title: '可在下方「图表出处」核对明细'} : {},
        },
      }}];
    },
  }),
];

type Panel = 'replaceFigure' | 'media' | 'export' | 'link' | 'citation' | 'table' | 'origins' | '';
const message = (e: unknown) => e instanceof Error ? e.message : uiText("无法完成操作，请检查输入。");

export default function DocumentEditor(props: EditorProps) {
  return <Draft key={props.project + ':' + props.id} {...props}/>;
}

export function savedDocument(data: EditorProps['data']) {
  const doc = data.doc ? cleanDocument(data.doc as JSONContent) : parseMarkdown(text(data.markdown));
  getSchema(extensions).nodeFromJSON(doc).check();
  return doc;
}

function Draft(props: EditorProps) {
  const [initial] = React.useState(() => {
    try {
      return savedDocument(props.data);
    } catch {
      return null;
    }
  });
  if (!initial) return <div className="fp-editor"><div className="fp-bar" role="alert">{uiText("文稿格式无法读取。为保护原文，本次未进入编辑，请检查历史版本。")}</div></div>;
  return <Writer {...props} initial={initial}/>;
}

function selectedFigure(editor: Editor) {
  // Replace only a stand-alone image and its explicitly tagged source paragraph.
  const {selection, doc} = editor.state;
  const at = selection.$from;
  if (at.depth !== 1 || at.parent.type.name !== 'paragraph' ||
      at.parent.childCount !== 1 || at.parent.firstChild?.type.name !== 'image' ||
      selection.empty || selection.to !== at.end()) return null;
  const next = doc.nodeAt(at.after());
  if (next?.type.name !== 'paragraph' || !next.attrs.finTrace || !next.textContent ||
      next.childCount !== 1 || !next.firstChild?.isText) return null;
  return {from: at.before(), to: at.after() + next.nodeSize, label: next.textContent,
    width: at.parent.firstChild.attrs.width, doc};
}

function Writer(props: EditorProps & {initial: JSONContent}) {
  const latest = React.useRef<EditorProps>(props);
  latest.current = props;
  const [outline, setOutline] = React.useState(false);
  const [find, setFind] = React.useState(false);
  const [zoom, setZoom] = React.useState(1);
  const [panel, setPanel] = React.useState<Panel>('');
  const [importing, setImporting] = React.useState<ImportDraft | null>(null);
  const [busy, setBusy] = React.useState('');
  const fileInput = React.useRef<HTMLInputElement>(null);
  const hadSelection = React.useRef(false);
  const readOnly = !!props.readOnly;

  function publishSelection(editor: Editor) {
    const selected = describeSelection(editor, latest);
    if (selected || hadSelection.current) latest.current.onSelection(selected);
    hadSelection.current = !!selected;
  }

  async function pasteImage(file: File) {
    if (!editor || !editor.isEditable) return;
    const {doc, selection} = editor.state;
    try {
      const figure = await localFigure(file);
      if (editor.isDestroyed || doc !== editor.state.doc || !selection.eq(editor.state.selection)) {
        latest.current.onNotify('光标已移动，请重新粘贴图片。');
        return;
      }
      insertMedia({figure});
    } catch (e) { latest.current.onNotify(message(e)); }
  }

  // Keep view options stable across transactions. Reapplying editorProps
  // every render can restore the previous cursor between Home and Shift+End.
  // Callback bodies read latest.current and editability is managed below.
  const editor = useEditor({
    extensions,
    editable: !readOnly,
    content: props.initial,
    shouldRerenderOnTransaction: true,
    editorProps: {
      attributes: {class: 'fp-manuscript', 'aria-label': '文稿正文', role: 'textbox', 'aria-multiline': 'true', spellcheck: 'false'},
      transformPastedHTML: cleanHTML,
      handleKeyDown(view, event) {
        // ProseMirror may treat a jump to the start just after re-focusing
        // as a browser reset. Commit an explicit Home on the first visual
        // line through a transaction. Leave wrapped lines and IME to the browser.
        if (event.key !== 'Home' || event.shiftKey || event.altKey || event.isComposing || view.composing) return false;
        const {selection, doc, tr} = view.state;
        if (!(selection instanceof TextSelection) || !doc.firstChild?.isTextblock) return false;
        if (!event.ctrlKey && !event.metaKey) {
          if (selection.$head.start() !== 1) return false;
          const first = view.coordsAtPos(1);
          const current = view.coordsAtPos(selection.head);
          if (current.top >= first.bottom || current.bottom <= first.top) return false;
        }
        view.dispatch(tr.setSelection(TextSelection.create(doc, 1)).scrollIntoView());
        return true;
      },
      handlePaste: (_view, event) => {
        const image = Array.from(event.clipboardData?.files ?? []).find(f => f.type.startsWith('image/'));
        if (!image || latest.current.readOnly) return false;
        void pasteImage(image);
        return true;
      },
      handleDrop: (_view, event) => {
        const file = event.dataTransfer?.files[0];
        if (!file || latest.current.readOnly) return false;
        event.preventDefault();
        if (file.type.startsWith('image/')) void pasteImage(file);
        else latest.current.onNotify('请使用工具栏的“导入”打开文稿。');
        return true;
      },
      handleDOMEvents: {
        click: (_view, event) => {
          const a = event.target instanceof Element ? event.target.closest('a') : null;
          if (!a) return false;
          event.preventDefault();
          const url = safeLink(a.getAttribute('href'));
          if (url && (latest.current.readOnly || event.ctrlKey || event.metaKey)) window.open(url, '_blank', 'noopener,noreferrer');
          return true;
        }
      }
    },
    onUpdate: ({editor}) => {
      if (!latest.current.readOnly) latest.current.onChange({doc: editor.getJSON()});
      if (!editor.state.selection.empty) publishSelection(editor);
    },
    onSelectionUpdate: ({editor}) => publishSelection(editor),
  }, [extensions]);

  React.useEffect(() => {
    if (!editor) return;
    if (editor.isEditable !== !readOnly) editor.setEditable(!readOnly, false);
    if (readOnly) {setPanel(''); setImporting(null);}
  }, [editor, readOnly]);
  React.useEffect(() => () => {
    if (hadSelection.current) latest.current.onSelection(null);
  }, []);

  const doc = editor?.state.doc;
  const stats = React.useMemo(() => {
    const headings: {pos: number; level: number; label: string}[] = [];
    const origins: {label: string; detail: string}[] = [];
    let characters = 0;
    doc?.descendants((node, pos) => {
      if (node.type.name === 'paragraph' && node.attrs.finTrace && node.textContent.trim()) {
        origins.push({label: node.textContent, detail: node.attrs.finTrace});
      }
      if (node.type.name === 'heading') headings.push({pos: pos + 1, level: node.attrs.level, label: node.textContent || uiText("空标题")});
      if (node.isText) characters += node.text!.replace(/\s/g, '').length;
    });
    return {headings, characters, origins};
  }, [doc]);
  if (!editor || !doc) return null;
  const active = editor;
  const table = editor.isActive('table');
  const selected = editor.isActive('image') ? selectedFigure(editor) : null;
  const close = () => {setPanel(''); setImporting(null);};
  function insertMedia(media: Media) {
    if (!active.isEditable || latest.current.readOnly) return;
    const blocks = 'figure' in media ? figureBlocks(media.figure) : tableBlocks(media.table);
    if (panel === 'replaceFigure') {
      if (!selected || !('figure' in media) || active.state.doc !== selected.doc || !media.figure.originId)
        throw new Error(uiText("原图或编辑位置已改变，请重新选择。"));
      const picture = blocks[0]?.content?.[0];
      if (selected.width && picture?.attrs) picture.attrs.width = selected.width;
      // Exclude the trailing insertion point. Keep the original paragraph after the caption.
      const pair = blocks.slice(0, 2).map(b => active.schema.nodeFromJSON(b));
      const tr = active.state.tr.replaceWith(selected.from, selected.to, pair);
      checkSize({doc: tr.doc.toJSON()});
      active.view.dispatch(tr.scrollIntoView());
      return;
    }
    checkSize({doc: active.getJSON(), blocks});
    if (!active.chain().focus().insertContent(blocks).run()) throw new Error(uiText("请把光标移到正文段落中再插入。"));
  }

  async function openFile(file: File) {
    const {doc, selection} = active.state;
    setBusy('正在读取文件…');
    try {
      const draft = await readDocument(active, file);
      if (active.isDestroyed || latest.current.readOnly) return;
      if (active.state.doc !== doc || !selection.eq(active.state.selection)) throw new Error(uiText("读取期间文稿已变化，请重新选择文件。"));
      setImporting(draft);
    } catch (e) { latest.current.onNotify(message(e)); }
    finally { setBusy(''); }
  }
  function applyFile(replace: boolean) {
    if (!importing || !active.isEditable || latest.current.readOnly) return;
    try {
      if (!replace) checkSize([active.getJSON(), importing.doc]);
      const chain = active.chain().focus();
      const result = replace ? chain.setContent(importing.doc).run() : chain.insertContent(importing.doc.content ?? []).run();
      if (!result) throw new Error(uiText("无法在此处导入，请选择一个普通段落。"));
      close();
      props.onNotify('已导入 ' + importing.name + '，可撤销。');
    } catch (e) { props.onNotify(message(e)); }
  }
  async function save(kind: 'docx' | 'md' | 'pdf', compact: boolean, includeNotes: boolean) {
    close();
    setBusy('正在准备导出…');
    const doc = active.getJSON();
    try {
      if (kind === 'pdf') await printDocument(active, props.title, compact);
      if (kind === 'md') download(props.title, 'md', new Blob([extractDocument({doc}, true, includeNotes)], {type: 'text/markdown;charset=utf-8'}));
      if (kind === 'docx') {
        const {wordBlob} = await import('./WordExport');
        download(props.title, 'docx', await wordBlob(doc, props.title, {compact, includeNotes}));
      }
    } catch (e) { latest.current.onNotify('导出失败。' + message(e)); }
    finally { setBusy(''); }
  }
  function ask() {
    const selection = describeSelection(active, latest, true);
    if (selection) props.onAsk(selection);
    else props.onNotify('请先选中要讨论的文字，或将光标放到正文段落里。');
  }
  return <div className="fp-editor fp-document" onKeyDown={e => {
    if (panel || importing || e.nativeEvent.isComposing) return;
    if (e.ctrlKey || e.metaKey) {
      if (['f', 'h'].includes(e.key.toLowerCase())) {e.preventDefault(); setFind(true);}
      if (e.key.toLowerCase() === 'k' && !readOnly) {e.preventDefault(); active.commands.extendMarkRange('link'); setPanel('link');}
    }
  }}>
    <div className="fp-bar fp-doc-tools" role="toolbar" aria-label={uiText("文稿工具")}>
      <div className="fp-group">
        <Tool icon={ListTree} label={uiText("文稿大纲")} caption={uiText("大纲")} active={outline} action={() => setOutline(!outline)}/>
        <Tool icon={Search} label={uiText("查找和替换")} shortcut="Ctrl+F" active={find} action={() => setFind(!find)}/>
      </div>
      {!readOnly && <>
        <div className="fp-group">
          <Tool icon={Undo2} label={uiText("撤销")} shortcut="Ctrl+Z" disabled={!editor.can().undo()} action={() => editor.chain().focus().undo().run()}/>
          <Tool icon={Redo2} label={uiText("重做")} shortcut="Ctrl+Y" disabled={!editor.can().redo()} action={() => editor.chain().focus().redo().run()}/>
        </div>
        <div className="fp-group">
          <Tool icon={Table2} label={uiText("插入空白表格")} caption={uiText("表格")} disabled={table} action={() => setPanel('table')}/>
          <Tool icon={ChartColumn} label={uiText("插入图片或项目数据")} caption={uiText("图表与数据")} action={() => setPanel('media')}/>
          <Tool icon={Link2} label={uiText("编辑或插入链接")} shortcut="Ctrl+K" active={editor.isActive('link')} action={() => {
            editor.commands.extendMarkRange('link');
            setPanel('link');
          }}/>
          <Tool icon={BookOpen} label={uiText("添加引用")} caption={uiText("引用")} action={() => setPanel('citation')}/>
        </div>
      </>}
      <span className="fp-spacer"/>
      <div className="fp-group">
        <Tool icon={Sparkles} label={uiText("向 AI 提问或编辑选区")} caption="AI" action={ask}/>
        {!readOnly && <>
          <Tool icon={FileUp} label={uiText("导入 Word、Markdown 或 TXT")} caption={uiText("导入")} disabled={!!busy} action={() => fileInput.current?.click()}/>
          <input type="file" hidden ref={fileInput} aria-label={uiText("选择文稿文件")} accept=".docx,.md,.markdown,.txt" onChange={e => {
            const file = e.target.files?.[0]; e.target.value = ''; if (file) void openFile(file);
          }}/>
        </>}
        <Tool icon={Download} label={uiText("导出文稿")} caption={uiText("导出")} primary disabled={!!busy} action={() => setPanel('export')}/>
      </div>
    </div>
    {!readOnly && <FormatBar editor={editor}/>}
    {find && <FindBar editor={editor} readOnly={readOnly} close={() => {setFind(false); editor.commands.focus();}}/>}
    <div className="fp-doc-layout">
      {outline && <nav className="fp-outline" aria-label={uiText("章节导航")}>
        <strong>{uiText("大纲")}</strong>
        {!stats.headings.length && <p className="fp-help">{uiText("为段落设置标题样式后，可从此处跳转。")}</p>}
        {stats.headings.map(h => <button key={h.pos} type="button" title={h.label}
          style={{paddingLeft: 8 + (h.level - 1) * 10}} onClick={() => {
            editor.chain().focus().setTextSelection(h.pos).run();
            const heading = editor.view.nodeDOM(h.pos - 1);
            if (heading instanceof HTMLElement) heading.scrollIntoView({block: 'start'});
          }}>{h.label}</button>)}
      </nav>}
      <div className="fp-pages">
        <div className="fp-page" style={{zoom}}>
          <EditorContent editor={editor} className={editor.isEmpty ? 'fp-empty' : ''}/>
        </div>
      </div>
    </div>
    {/* Keep the paper stationary between pointerdown and pointerup when
        moving from a table or figure into another paragraph. */}
    {!readOnly && table && <TableBar editor={editor}/>}
    {!readOnly && editor.isActive('image') && <PictureBar editor={editor} replace={selected ? () => setPanel('replaceFigure') : undefined}/>}
    <div className="fp-status">
      <span>{readOnly ? (uiText("只读") + " ") : ''}{stats.characters.toLocaleString()}{" " + uiText("字符")}</span>
      {!!stats.origins.length && <button type="button" onClick={() => setPanel('origins')} className="fp-origin-toggle">
        <BookOpen size={14}/>{uiText("图表出处 ·") + " "}{stats.origins.length}
      </button>}
      {busy && <span role="status">{busy}</span>}
      {editor.isActive('link') && !readOnly && <span>{uiText("按 Ctrl 并单击打开链接")}</span>}
      <span className="fp-spacer"/>
      <select aria-label={uiText("文稿缩放")} value={zoom} onChange={e => setZoom(+e.target.value)}>
        {[.75, .9, 1, 1.1, 1.25, 1.5].map(n => <option value={n} key={n}>{Math.round(n * 100)}%</option>)}
      </select>
    </div>
    {(panel === 'media' || panel === 'replaceFigure' && selected) && <MediaPicker
      replacing={panel === 'replaceFigure' ? selected?.label : undefined} figures={props.figures} tables={props.tables} insert={insertMedia} close={close}/>}
    {panel === 'table' && <TableDialog editor={editor} close={close}/>}
    {(panel === 'citation' || panel === 'link') && <ReferenceDialog editor={editor} citation={panel === 'citation'} close={close}/>}
    {panel === 'origins' && <Dialog title={uiText("图表出处")} close={close} kind="fp-media-dialog">
      <p className="fp-help">{uiText("按插入时的版本保存。编辑图注不会改变原始记录。")}</p>
      {stats.origins.map(({label, detail}, index) => <details key={index} open={index === 0} className="fp-trace-view">
        <summary>{label}</summary><pre>{detail}</pre>
      </details>)}
    </Dialog>}
    {panel === 'export' && <ExportDialog close={close} save={save} hasNotes={!!stats.origins.length}/>}
    {importing && <ImportDialog close={close} draft={importing} apply={applyFile}/>}
  </div>;
}
