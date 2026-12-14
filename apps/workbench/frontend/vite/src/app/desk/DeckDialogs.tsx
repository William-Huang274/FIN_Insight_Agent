import React from 'react';
import { ChevronLeft, ChevronRight, X } from 'lucide-react';
import type { Figure, TableSeed } from './EditorBridge';
import { figureCaption, figureSource, imageData, type Slide } from './PublishingContent';
import { Dialog, Tool } from './PublishingTools';
import { patterns } from './DeckModel';
import { themes, type Deck } from './DeckLayout';
import { parseClipboard } from './sheets/clipboard';
import { DeckCanvas } from './DeckCanvas';

export function TemplateDialog({blank, choose, close}: {
  blank: boolean; choose: (pattern: (typeof patterns)[number]) => void; close: () => void;
}) {
  return <Dialog title="选择演示模板" close={close} kind="fp-template-dialog">
    <p className="fp-help">{blank ? '为这份空白演示设置主题并加入模板页。' : '模板会插入当前页之后，并沿用当前主题。'}每页的备注中有核对提示。</p>
    <div className="fp-template-grid">
      {patterns.map(pattern => {
        const color = themes[pattern.theme];
        return <button type="button" key={pattern.name} onClick={() => {choose(pattern); close();}}
          aria-label={'使用' + pattern.name + '模板'}>
          <div style={{background: color.deep, borderRightColor: color.light}}>
            <i style={{background: color.light}}/>
            <strong>{pattern.name}</strong>
            <small>{pattern.pages.length} 页</small>
          </div>
          <p>{pattern.pages.slice(1).map(row => row[0]).join(' · ')}</p>
        </button>;
      })}
    </div>
  </Dialog>;
}

export function FigureDialog({figure, apply, close}: {figure: Figure; apply: (f: Figure) => void; close: () => void}) {
  const [title, setTitle] = React.useState(figure.title);
  return <Dialog title="编辑图表信息" close={close}>
    <img className="fp-figure-preview" src={imageData(figure.png)} alt={figure.title}/>
    <form className="fp-form" onSubmit={e => {
      e.preventDefault();
      apply({...figure, title: title.trim()});
      close();
    }}>
      <label>图表标题<input value={title} required onChange={e => setTitle(e.target.value)}/></label>
      {figureSource(figure) && <details className="fp-help"><summary>原始来源　{figureCaption(figure)}</summary>{figureSource(figure)}</details>}
      <div className="fp-actions">
        <button type="button" className="fp-button" onClick={close}>取消</button>
        <button type="submit" className="fp-button fp-primary" disabled={!title.trim()}>更新图表</button>
      </div>
    </form>
  </Dialog>;
}

const blankTable = [['项目', '本期', '上期'], ['', '', ''], ['', '', ''], ['', '', '']];
const tableLimit = 3000;

export function DataDialog({table, apply, close}: {
  table?: TableSeed; apply: (t: TableSeed) => void; close: () => void;
}) {
  const [title, setTitle] = React.useState(table?.title ?? '');
  const [rows, setRows] = React.useState<TableSeed['rows']>(table?.rows ?? blankTable);
  const [problem, fail] = React.useState('');
  const [pasted, notice] = React.useState('');
  function change(next: TableSeed['rows']) {
    setRows(next);
    fail('');
    notice('');
  }
  const linked = !!(table?.sourceRange || table?.originId || table?.sources?.length || table?.sourceCells);
  const width = rows.reduce((n, row) => Math.max(n, row.length), 1);
  function update(r: number, c: number, value: string) {
    const copy = rows.slice();
    copy[r] = copy[r].slice();
    copy[r][c] = value;
    change(copy);
  }
  function paste(e: React.ClipboardEvent, r: number, c: number) {
    const raw = e.clipboardData.getData('text/plain');
    if (!/[\t\r\n]/.test(raw)) return;
    e.preventDefault();
    e.stopPropagation();
    notice('');
    try {
      const block = parseClipboard(raw);
      const columns = block[0].length;
      if (block.some(row => row.length !== columns)) throw Error('各行列数不同，请从工作表复制一个连续区域。');
      const replace = rows === blankTable && !r && !c;
      const height = Math.max(replace ? 0 : rows.length, r + block.length);
      const length = Math.max(replace ? 0 : width, c + columns);
      if (height * length > tableLimit) throw Error('一张表最多 3,000 格，请分次插入较小的区域。');
      if (linked && (height > rows.length || length > width))
        throw Error('粘贴内容超出原表范围。请缩小选区，或另插一张空白表格。');
      // Plain text only. Keep the types and source bindings of untouched cells.
      const next = Array.from({length: height}, (_, i) =>
        Array.from({length}, (_, j) => block[i - r]?.[j - c] ?? rows[i]?.[j] ?? ''));
      change(next);
      notice('已粘贴 ' + block.length + ' 行 × ' + columns + ' 列');
    } catch (error) {
      fail((error instanceof Error ? error.message : '无法识别这些单元格。') + ' 表格未更改。');
    }
  }
  return <Dialog title={table ? '编辑表格' : '新建表格'} close={close} kind="fp-data-dialog">
    <form className="fp-form" onSubmit={e => {
      e.preventDefault();
      apply({...table, title: title.trim(), rows});
      close();
    }}>
      <label>表格标题<input aria-label="表格标题" placeholder="例如，收入与现金流" value={title} onChange={e => setTitle(e.target.value)}/></label>
      <p className="fp-help">选中任一格即可从 Excel 粘贴多行多列。仅保留显示文字，首行作为表头。</p>
      <div className="fp-row-actions">
        <button type="button" className="fp-button" disabled={(rows.length + 1) * width > tableLimit} onClick={() => change([...rows, Array(width).fill('')])}>加行</button>
        <button type="button" className="fp-button" disabled={rows.length * (width + 1) > tableLimit} onClick={() => change(rows.map(r =>
          Array.from({length: width + 1}, (_, c) => r[c] ?? '')))}>加列</button>
        <button type="button" className="fp-button" disabled={rows.length < 2} onClick={() => change(rows.slice(0, -1))}>删末行</button>
        <button type="button" className="fp-button" disabled={width < 2} onClick={() => change(rows.map(r => r.slice(0, width - 1)))}>删末列</button>
        <span className="fp-help" role="status">{pasted || rows.length + ' 行 × ' + width + ' 列'}</span>
      </div>
      {problem && <div role="alert" className="fp-warning">{problem}</div>}
      <div className="fp-table-input">
        <table><tbody>{rows.map((row, r) => <tr key={r}>{Array.from({length: width}, (_, c) => <td key={c}>
          <textarea rows={1} onPaste={e => paste(e, r, c)} aria-label={'第 ' + (r + 1) + ' 行第 ' + (c + 1) + ' 列'} value={row[c] ?? ''}
            onChange={e => update(r, c, e.target.value)}/>
        </td>)}</tr>)}</tbody></table>
      </div>
      <p className="fp-help">{table ? '修改只应用到本页副本，原表与其来源记录保留。' : '可在页面下方补充来源、期间和单位。'}较大的表格将拆页。</p>
      <div className="fp-actions">
        <button type="button" className="fp-button" onClick={close}>取消</button>
        <button type="submit" className="fp-button fp-primary">{table ? '更新表格' : '插入表格'}</button>
      </div>
    </form>
  </Dialog>;
}

export function Presentation({deck, index, go, close}: {
  deck: Deck; index: number; go: (i: number) => void; close: () => void;
}) {
  const dialog = React.useRef<HTMLDialogElement>(null);
  React.useLayoutEffect(() => {
    const node = dialog.current!;
    node.showModal();
    node.focus();
    return () => node.close();
  }, []);
  const slide: Slide = deck.slides[index];
  const count = deck.slides.length;
  return <dialog className="fp-slideshow" aria-label="幻灯片放映" ref={dialog}
    onCancel={e => {e.preventDefault(); close();}}
    onKeyDown={e => {
      e.stopPropagation();
      if (['ArrowLeft', 'ArrowUp', 'PageUp'].includes(e.key)) go(index - 1);
      else if (['ArrowRight', 'ArrowDown', 'PageDown', ' '].includes(e.key)) go(index + 1);
      else if (e.key === 'Home') go(0);
      else if (e.key === 'End') go(count - 1);
      else return;
      e.preventDefault();
    }}>
    <div className="fp-show-page" onClick={() => go(index + 1)}>
      <DeckCanvas slide={slide} index={index} count={count} theme={deck.theme}/>
    </div>
    <div className="fp-show-actions">
      <Tool icon={ChevronLeft} label="放映上一页" disabled={!index} action={() => go(index - 1)}/>
      <span aria-live="polite">{index + 1} / {count}</span>
      <Tool icon={ChevronRight} label="放映下一页" disabled={index + 1 >= count} action={() => go(index + 1)}/>
      <Tool icon={X} label="结束放映" caption="退出放映" shortcut="Esc" action={close}/>
    </div>
  </dialog>;
}
