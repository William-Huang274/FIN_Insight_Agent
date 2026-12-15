import { uiText } from '../../i18n/locale';
import React from 'react';
import {
  AlignCenter, AlignLeft, AlignRight, ArrowDown, ArrowUp, Bold, ChartColumn, ChevronDown, ChevronUp,
  Copy, Download, Italic, LayoutPanelLeft, List, ListOrdered, PanelLeft, PencilLine, Play, Plus, Redo2,
  Sparkles, Table2, Trash2, Undo2, X,
} from 'lucide-react';
import type { EditorProps } from './EditorBridge';
import { slideEditions, slideSources, tableSources, type Slide } from './PublishingContent';
import { download, MediaPicker, Tool } from './PublishingTools';
import { emptySlide, initialDeck } from './DeckModel';
import { layoutProblem, layouts, slidePlan, themes, type Deck, type ThemeName } from './DeckLayout';
import { DeckCanvas, type SlideField, type SlideInput } from './DeckCanvas';
import { DataDialog, FigureDialog, Presentation, TemplateDialog } from './DeckDialogs';
import { useDeck } from './useDeck';
import './deck.css';

type Mode = '' | 'templates' | 'media' | 'table' | 'edit-table' | 'figure' | 'show';
type Desk = ReturnType<typeof useDeck>;

export default function DeckEditor(props: EditorProps) {
  return <Draft key={props.project + ':' + props.id} {...props}/>;
}

function Draft(props: EditorProps) {
  const [initial] = React.useState(() => {
    try {return initialDeck(props.data, props.title);}
    catch {return null;}
  });
  if (!initial) return <div className="fp-editor"><div className="fp-bar" role="alert">{uiText("部分页面无法读取。本次未进入编辑，请检查历史版本中的表格和图片。")}</div></div>;
  return <Studio initial={initial} {...props}/>;
}

function Thumbnails({desk, readOnly}: {desk: Desk; readOnly: boolean}) {
  const {deck, index, go, move} = desk;
  const rail = React.useRef<HTMLDivElement>(null);
  const dragged = React.useRef<number | null>(null);
  const [target, setTarget] = React.useState<number | null>(null);
  React.useEffect(() => {
    const node = rail.current?.querySelector('[aria-pressed=true]');
    node?.scrollIntoView({block: 'nearest', inline: 'nearest'});
  }, [index, deck.slides.length]);

  return <div className="fp-rail">
    <div className="fp-rail-head">
      <span>{index + 1} / {deck.slides.length}</span>
      {!readOnly && <div>
        <Tool label={uiText("上移一页")} disabled={!index} action={() => move(index, index - 1)} icon={ArrowUp}/>
        <Tool label={uiText("下移一页")} disabled={index + 1 === deck.slides.length} action={() => move(index, index + 1)} icon={ArrowDown}/>
      </div>}
    </div>
    <div className="fp-thumbs" ref={rail} aria-label={uiText("幻灯片列表")} role="navigation"
      onKeyDown={e => {
        if (['ArrowUp', 'ArrowDown'].includes(e.key)) {
          e.preventDefault();
          const n = index + (e.key === 'ArrowDown' ? 1 : -1);
          go(n);
          rail.current?.querySelectorAll('button')[n]?.focus();
        }
      }}>
      {deck.slides.map((item, i) => <button type="button" key={item.id} aria-pressed={i === index}
        aria-label={uiText("选择第 {0} 页",i+1)} title={item.title || uiText("空白页")} onClick={() => go(i)}
        className={target === i ? 'fp-drop' : ''} draggable={!readOnly}
        onDragStart={e => {
          dragged.current = i;
          e.dataTransfer.effectAllowed = 'move';
          e.dataTransfer.setData('application/x-finsight-page', item.id);
        }}
        onDragOver={e => {
          if (dragged.current !== null) {e.preventDefault(); setTarget(i);}
        }}
        onDrop={e => {
          if (dragged.current === null) return;
          e.preventDefault();
          move(dragged.current, i);
          setTarget(null);
          dragged.current = null;
        }}
        onDragEnd={() => {dragged.current = null; setTarget(null);}}>
        <span>{i + 1}</span>
        <DeckCanvas slide={item} index={i} count={deck.slides.length} theme={deck.theme} thumbnail/>
      </button>)}
    </div>
  </div>;
}

function Details({desk, readOnly, project}: {desk: Desk; readOnly: boolean; project:string}) {
  const [tab, setTab] = React.useState<'notes' | 'copy' | 'source'>('notes');
  const [visible, show] = React.useState(true);
  const {slide, edit, select} = desk;
  const sources = slideSources({...slide, source: ''});
  const links = [
    ...slideEditions(slide,project),
    ...slide.table ? tableSources(slide.table).filter(s=>/^https?:\/\//.test(s.url)) : []
  ];
  const area = (field: SlideField, label: string, placeholder: string, lines: number) =>
    <textarea key={field} value={slide[field] ?? ''} rows={lines} aria-label={label}
      readOnly={readOnly} placeholder={readOnly ? uiText("暂无") + label : placeholder}
      onChange={e => {edit(field, e.target.value); select(field, e.target.selectionStart, e.target.selectionEnd);}}
      onFocus={e => select(field, e.target.selectionStart, e.target.selectionEnd)}
      onSelect={e => select(field, e.currentTarget.selectionStart, e.currentTarget.selectionEnd)}/>;
  return <div className="fp-detail">
    <div className="fp-detail-head">
      {([['notes', uiText("演讲者备注")], ['copy', uiText("文案")], ['source', uiText("来源与页眉")]] as const).map(([key, label]) =>
        <button type="button" className="fp-tool" aria-pressed={visible && tab === key} key={key}
          onClick={() => {setTab(key); show(true);}}>{label}</button>)}
      <span className="fp-spacer"/>
      <span className="fp-help">16 ∶ 9</span>
      <Tool icon={visible ? ChevronDown : ChevronUp} label={visible ? uiText("收起详情") : uiText("展开详情")} action={() => show(!visible)}/>
    </div>
    {visible && <div className={'fp-detail-box fp-detail-' + tab}>
      {tab === 'notes' && area('notes', uiText("本页演讲者备注"), uiText("写下讲解要点，仅随 PowerPoint 备注导出"), 3)}
      {tab === 'copy' && <>
        {area('title', uiText("编辑标题"), uiText("标题"), 2)}
        {area('body', uiText("编辑正文"), uiText("正文，换行分隔各项要点"), 4)}
      </>}
      {tab === 'source' && <>
        <label>{uiText("栏目")}<input value={slide.series ?? ''} readOnly={readOnly} placeholder={uiText("研究简报")} maxLength={36}
          onChange={e => desk.patch({series: e.target.value}, slide.id + ':series')}/></label>
        {area('source', uiText("补充来源"), uiText("补充原始出处、期间、单位和链接"), 2)}
        {!!links.length && <div className="fp-edition-links">
          {links.map(({label,url},i) => <a key={i} href={url} title={label} target="_blank" rel="noreferrer">{label}</a>)}
        </div>}
        {!!sources.length && <div className="fp-source-list">
          {sources.map((s, i) => <div key={i}>{uiText("原始来源") + " "}{i + 1}　{s}</div>)}
        </div>}
      </>}
    </div>}
  </div>;
}

function Studio(props: EditorProps & {initial: Deck}) {
  const desk = useDeck(props.initial, props);
  const {deck, index, slide, go} = desk;
  const [rail, setRail] = React.useState(true);
  const [mode, setMode] = React.useState<Mode>('');
  const [busy, setBusy] = React.useState(false);
  const readOnly = !!props.readOnly;
  const media = !!slide.table || !!slide.figure;
  const blank = deck.slides.length === 1 && emptySlide(slide);
  const lines = slide.body.split('\n');
  const bullets = slide.body.trim() !== '' && lines.every(line => !line.trim() || /^•\s/.test(line));
  const problem = layoutProblem(slide);
  const close = () => setMode('');
  const editMedia = () => setMode(slide.table ? 'edit-table' : slide.figure ? 'figure' : 'media');
  const input: SlideInput | undefined = readOnly ? undefined : {edit: desk.edit, select: desk.select, openMedia: editMedia};
  React.useEffect(() => {if (readOnly) setMode('');}, [readOnly]);

  async function save() {
    const bad = deck.slides.findIndex(s => !!layoutProblem(s));
    if (bad >= 0) {
      go(bad);
      props.onNotify('第 ' + (bad + 1) + ' 页' + layoutProblem(deck.slides[bad]));
      return;
    }
    setBusy(true);
    try {
      const {presentationBlob} = await import('./DeckExport');
      download(props.title, 'pptx', await presentationBlob(deck, props.title, props.project));
    } catch (e) {props.onNotify(e instanceof Error ? '导出失败。' + e.message : '导出失败，请检查图表和表格。');}
    finally {setBusy(false);}
  }

  return <div className="fp-editor fp-deck" onKeyDown={e => {
    if (mode || readOnly || e.nativeEvent.isComposing || !(e.metaKey || e.ctrlKey)) return;
    const key = e.key.toLowerCase();
    if (key === 'z' || key === 'y') {e.preventDefault(); desk.undo(key === 'y' || e.shiftKey);}
    if (key === 'm') {e.preventDefault(); desk.add();}
    if (key === 'd' && !(e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement)) {
      e.preventDefault();
      desk.duplicate();
    }
  }}>
    <div className="fp-bar fp-deck-tools" role="toolbar" aria-label={uiText("演示工具")}>
      <div className="fp-group">
        <Tool icon={PanelLeft} label={uiText("幻灯片列表")} active={rail} action={() => setRail(!rail)}/>
        {!readOnly && <>
          <Tool icon={Undo2} label={uiText("撤销")} shortcut="Ctrl+Z" disabled={!desk.canUndo} action={() => desk.undo()}/>
          <Tool icon={Redo2} label={uiText("重做")} shortcut="Ctrl+Y" disabled={!desk.canRedo} action={() => desk.undo(true)}/>
        </>}
      </div>
      {!readOnly && <>
        <div className="fp-group">
          <Tool icon={Plus} label={uiText("新增幻灯片")} shortcut="Ctrl+M" caption={uiText("新建页")} action={desk.add}/>
          <Tool icon={Copy} label={uiText("复制当前页")} action={desk.duplicate}/>
          <Tool icon={Trash2} label={uiText("删除当前页")} action={desk.remove} disabled={blank}/>
        </div>
        <div className="fp-group">
          <Tool icon={LayoutPanelLeft} label={uiText("选择演示模板")} caption={uiText("模板")} action={() => setMode('templates')}/>
          <Tool icon={ChartColumn} label={uiText("插入图片或项目数据")} caption={uiText("图表与数据")} action={() => setMode('media')}/>
          <Tool icon={Table2} label={uiText("插入空白表格")} action={() => setMode('table')}/>
        </div>
      </>}
      <div className="fp-spacer"/>
      <div className="fp-group">
        <Tool icon={Sparkles} label={uiText("向 AI 提问或编辑选区")} caption="AI" action={desk.ask}/>
        <Tool icon={Play} label={uiText("从当前页放映")} caption={uiText("放映")} action={() => setMode('show')}/>
        <Tool icon={Download} label={uiText("导出 PowerPoint")} caption={busy ? uiText("导出中") : 'PPTX'} primary disabled={busy} action={save}/>
      </div>
    </div>
    {!readOnly && <div className="fp-bar fp-layout-bar" role="toolbar" aria-label={uiText("幻灯片格式")}>
      <div className="fp-group">
        <select value={slide.layout} title={uiText("页面版式")} aria-label={uiText("页面版式")}
          onChange={e => desk.patch({layout: e.target.value as Slide['layout']})}>
          {Object.entries(layouts).map(([key, label]) => <option value={key} key={key}
            disabled={media && (key === 'cover' || key === 'section' || (key === 'analysis' && !!slide.table))}>{uiText(label)}</option>)}
        </select>
        <span className="fp-swatch" style={{background: themes[deck.theme].deep, borderColor: themes[deck.theme].light}}/>
        <select title={uiText("整份主题")} aria-label={uiText("整份主题")} value={deck.theme} onChange={e => desk.setTheme(e.target.value as ThemeName)}>
          {Object.entries(themes).map(([key, t]) => <option value={key} key={key}>{uiText(t.name)}</option>)}
        </select>
      </div>
      <div className="fp-group">
        <select title={uiText("正文最大字号")} aria-label={uiText("正文最大字号")} value={slide.size ?? ''}
          onChange={e => desk.patch({size: Number(e.target.value) || undefined})}>
          <option value="">{uiText("自动字号")}</option>
          {[14, 16, 18, 20, 22, 24, 28, 32].map(n => <option key={n} value={Math.round(n * 4 / 3)}>{n}{" " + uiText("磅")}</option>)}
        </select>
        <Tool icon={Bold} label={uiText("正文加粗")} active={!!slide.bold} action={() => desk.patch({bold: !slide.bold})}/>
        <Tool icon={Italic} label={uiText("正文斜体")} active={!!slide.italic} action={() => desk.patch({italic: !slide.italic})}/>
        <Tool icon={List} label={uiText("正文项目符号")} active={bullets} action={() => desk.patch({
          body: !slide.body ? '• ' : lines.map(line => !line.trim() ? line : bullets
            ? line.replace(/^•\s/, '') : /^•\s/.test(line) ? line : '• ' + line).join('\n')
        })}/>
        {([['left', uiText("左对齐"), AlignLeft], ['center', uiText("居中"), AlignCenter], ['right', uiText("右对齐"), AlignRight]] as const).map(([key, label, icon]) =>
          <Tool key={key} icon={icon} label={label} active={(slide.align ?? 'left') === key} action={() => desk.patch({align: key})}/>)}
      </div>
      {media && <div className="fp-group">
        <Tool icon={PencilLine} label={uiText("编辑图表或表格")} caption={slide.table ? uiText("编辑表格") : uiText("图表信息")} action={editMedia}/>
        <Tool icon={X} label={uiText("移除图表或表格")} action={() => desk.patch({
          figure: undefined, table: undefined, tableSlice: undefined, editedTable: undefined, layout: 'analysis',
        })}/>
      </div>}
      <span className="fp-spacer"/>
      <span className="fp-help">{uiText("第 {0} / {1} 页",index+1,deck.slides.length)}</span>
    </div>}
    <div className="fp-deck-layout">
      {rail && <Thumbnails readOnly={readOnly} desk={desk}/>}
      <div className="fp-center">
        {problem && <div className="fp-warning" role="alert">
          {problem}
          {!readOnly && slidePlan(slide).body.overflow && <Tool icon={ListOrdered} label={uiText("拆分长文")} caption={uiText("拆分长文")} action={desk.split}/>}
        </div>}
        <div className="fp-stage">
          <div className="fp-canvas">
            <DeckCanvas slide={slide} index={index} count={deck.slides.length} theme={deck.theme} input={input}/>
          </div>
        </div>
        <Details desk={desk} readOnly={readOnly} project={props.project}/>
      </div>
    </div>
    {mode === 'templates' && <TemplateDialog blank={blank} choose={desk.insertPattern} close={close}/>}
    {mode === 'media' && <MediaPicker tables={props.tables} figures={props.figures} insert={desk.addMedia} close={close} isDeck/>}
    {(mode === 'table' || mode === 'edit-table') && <DataDialog table={mode === 'edit-table' ? slide.table : undefined}
      apply={table => desk.addMedia({table}, mode === 'edit-table')} close={close}/>}
    {mode === 'figure' && slide.figure && <FigureDialog figure={slide.figure} apply={figure => desk.addMedia({figure}, true)} close={close}/>}
    {mode === 'show' && <Presentation deck={deck} index={index} go={go} close={close}/>}
  </div>;
}
