import { uiText } from '../../i18n/locale';
import React from 'react';
import { ChartColumn } from 'lucide-react';
import type { TableSeed } from './EditorBridge';
import { gridPlan, slideNumber, slidePlan, themes, W, H, type Box, type TextBox, type ThemeName } from './DeckLayout';
import type { Slide } from './PublishingContent';

export type SlideField = 'title' | 'body' | 'notes' | 'source';
export type SlideInput = {
  edit: (field: SlideField, value: string) => void;
  select: (field: SlideField, start: number, end: number) => void;
  openMedia: () => void;
};
const px = (size: number) => size * 100 / W + 'cqw';
const place = (b: Box): React.CSSProperties => ({
  position: 'absolute', left: b.x * 100 / W + '%', top: b.y * 100 / H + '%', width: b.w * 100 / W + '%', height: b.h * 100 / H + '%',
});

function DataGrid({table, area, theme}: {table: TableSeed; area: Box; theme: ThemeName}) {
  const grid = gridPlan(table, area);
  const colors = themes[theme];
  return <table className="fp-slide-table" aria-label={table.title} style={{fontSize: px(grid.font), color: colors.ink}}>
    <colgroup>{grid.widths.map((width, c) => <col key={c} style={{width: 100 * width / area.w + '%'}}/>)}</colgroup>
    <tbody>
      {grid.rows.map((row, r) => {
        const Cell = r ? 'td' : 'th';
        return <tr key={r} style={{height: px(grid.heights[r]), color: r ? colors.ink : 'white', background: r ? r % 2 ? '#fff' : colors.tint : colors.deep}}>
          {grid.widths.map((_, c) => <Cell key={c} style={{
            padding: px(4) + ' ' + px(grid.padding), textAlign: grid.numeric[c] ? 'right' : 'left',
            borderBottom: px(1) + ' solid ' + colors.tint,
          }}>{row[c] ?? ''}</Cell>)}
        </tr>;
      })}
    </tbody>
  </table>;
}

function CanvasField({field, slide, area, color, input}: {
  field: 'title' | 'body'; slide: Slide; area: TextBox; color: string; input?: SlideInput;
}) {
  const heading = field === 'title';
  const styles: React.CSSProperties = {
    ...place(area), fontSize: px(area.font), lineHeight: area.line,
    fontWeight: heading || slide.bold ? 700 : 400,
    fontStyle: !heading && slide.italic ? 'italic' : 'normal',
    textAlign: slide.align ?? 'left', color,
  };
  if (!input) return <div className="fp-slide-text" style={styles}>{slide[field]}</div>;
  function selection(fieldNode: HTMLTextAreaElement) {
    input!.select(field, fieldNode.selectionStart, fieldNode.selectionEnd);
  }
  return <textarea className="fp-slide-text" style={styles} value={slide[field]} spellCheck={false}
    aria-label={heading ? uiText("幻灯片标题") : uiText("幻灯片正文")}
    placeholder={heading ? uiText("输入标题") : uiText("输入本页要点")}
    onChange={e => {input.edit(field, e.target.value); selection(e.target);}}
    onFocus={e => selection(e.target)} onSelect={e => selection(e.currentTarget)}
    onKeyDown={e => {
      if (heading && e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
        e.preventDefault();
        e.currentTarget.parentNode?.querySelector<HTMLTextAreaElement>('[aria-label="幻灯片正文"]')?.focus();
      }
    }}/>;
}

type Props = {
  slide: Slide; index: number; count: number; theme: ThemeName;
  input?: SlideInput; thumbnail?: boolean;
};

export const DeckCanvas = React.memo(function DeckCanvas({slide, index, count, theme, input, thumbnail}: Props) {
  const plan = slidePlan(slide);
  const colors = themes[theme];
  const heading = plan.dark ? '#ffffff' : colors.ink;
  const body = plan.dark ? '#e6edf3' : '#283f55';
  const muted = plan.dark ? '#c1d2df' : '#53697b';
  const accent = plan.dark ? colors.light : colors.accent;
  const image = slide.figure;
  const table = slide.table;
  const controls = input ? {
    role: 'button', tabIndex: 0, 'aria-label': table ? uiText("编辑幻灯片表格") : uiText("编辑图表信息"),
    onClick: input.openMedia,
    onKeyDown: (e: React.KeyboardEvent) => {
      if (e.key === 'Enter' || e.key === ' ') {e.preventDefault(); input.openMedia();}
    },
  } : {};
  return <div className={'fp-slide' + (plan.dark ? ' fp-slide-dark' : '') + (thumbnail ? ' fp-thumbnail' : '')}
    style={{background: plan.dark ? colors.deep : '#fff', '--slide-focus': accent} as React.CSSProperties}>
    <div style={{...place({x: 66, y: 44, w: 10, h: 20}), background: accent}}/>
    <div className="fp-slide-tag" style={{...place({...plan.marker, x: 90}), fontSize: px(18), color: accent}}>
      {slide.series || uiText("研究简报")}
    </div>
    <div className="fp-slide-counter" style={{...place(plan.counter), fontSize: px(18), color: muted}}>{slideNumber(index, count)}</div>
    {plan.dark ? <>
      <div style={{...place({x: 1244, y: 0, w: 36, h: 530}), background: colors.accent}}/>
      <div style={{...place({x: 1244, y: 530, w: 36, h: 190}), background: colors.light}}/>
      <div style={{...place({x: 70, y: plan.cover ? 132 : 202, w: 77, h: 6}), background: colors.light}}/>
    </> : <div style={{...place({x: 66, y: 191, w: 1148, h: 3}), background: colors.accent}}/>}
    <CanvasField field="title" slide={slide} area={plan.title} color={heading} input={input}/>
    <CanvasField field="body" slide={slide} area={plan.body} color={body} input={input}/>
    {!image && !table && slide.layout === 'evidence' && input &&
      <button className="fp-media-prompt" type="button" style={place(plan.media)} onClick={input.openMedia}>
        <ChartColumn size={22}/>{uiText("插入图表或项目数据")}</button>}
    {(image || table) && <>
      <div className="fp-slide-media" style={place(plan.media)} {...controls}>
        {image && <img src={image.png} loading={thumbnail ? 'lazy' : 'eager'} alt={thumbnail ? '' : image.title}/>}
        {table && <DataGrid table={table} area={plan.media} theme={theme}/>}
      </div>
      <div className="fp-slide-text" style={{
        ...place(plan.caption), fontSize: px(plan.caption.font), lineHeight: plan.caption.line, color: muted,
      }}>{plan.label}</div>
    </>}
    <div style={{...place({x: 66, y: 649, w: 1148, h: 1}), background: plan.dark ? '#678092' : '#cfdae3'}}/>
    <div className="fp-slide-source" title={thumbnail ? undefined : plan.sources.join('\n')}
      style={{...place(plan.footer), fontSize: px(16), color: muted}}>{plan.source}</div>
  </div>;
});
