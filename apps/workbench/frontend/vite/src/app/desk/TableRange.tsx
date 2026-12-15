import { uiText } from '../../i18n/locale';
import React from 'react';
import type { TableSeed } from './EditorBridge';
import type { PublicationSheet } from './sheets/publication';
import { address, area, bounds, columnName, parseRange, rangeName, region, type Point } from './sheets/addresses';

const height = 32, width = 12;
const page = (index: number, count: number) => Math.floor(index / count) * count;

type RangeMode = { study?: never; submit: (table: TableSeed) => void } | {
  submit?: never;
  study: { range?: string; title?: string; raw?: boolean; save: (location:string, raw:boolean, title:string) => void };
};
export function TableRange({sheet, back, submit, busy, isDeck, study}: RangeMode & {
  sheet: PublicationSheet; back: () => void; busy: boolean; isDeck?: boolean;
}) {
  const {extent, sections} = sheet;
  const all = rangeName(region(extent));
  const [draft, write] = React.useState(study?.range || sections[0]?.location || all);
  const [raw, precise] = React.useState(!!study?.raw);
  const [selectedLinks, pickLinks] = React.useState<number[]>([]);
  const [title, rename] = React.useState(study?.title || sheet.name);
  const [error, fail] = React.useState('');
  const [top, scrollRows] = React.useState(0);
  const [left, scrollCols] = React.useState(0);
  const start = React.useRef<Point | null>(null);
  const anchor = React.useRef<Point | null>(null);
  const viewport = React.useRef<HTMLDivElement>(null);
  const selection = parseRange(draft.replaceAll('：',':'));
  const box = selection && bounds(selection);
  const valid = box && box.bottom <= extent.bottom && box.right <= extent.right;
  const location = selection && valid ? rangeName(selection) : '';
  const large = box && area(box) > 3000;
  const rows = Array.from({length:Math.min(height, extent.bottom-top+1)},(_,i)=>i+top);
  const cols = Array.from({length:Math.min(width, extent.right-left+1)},(_,i)=>i+left);
  function move(text:string) {
    fail('');
    write(text);
    const picked = parseRange(text.replaceAll('：',':'));
    if (!picked) return;
    const first = region(bounds(picked)).anchor;
    if (first.r > extent.bottom || first.c > extent.right) return;
    anchor.current = first;
    scrollRows(page(first.r, height));
    scrollCols(page(first.c, width));
    requestAnimationFrame(()=>{
      const v=viewport.current;
      const el=v?.querySelector<HTMLElement>('[data-cell="'+address(first)+'"]');
      if(v&&el){
        v.scrollTop=Math.max(0,el.offsetTop-48);
        v.scrollLeft=Math.max(0,el.offsetLeft-60);
      }
    });
  }
  React.useEffect(()=>{ if(study?.range)move(study.range); },[sheet.key]);
  function select(point:Point, extend=false) {
    const origin=extend?(anchor.current??selection?.anchor??point):point;
    anchor.current=origin;
    start.current=origin;
    write(rangeName({anchor:origin,focus:point}));
    fail('');
  }
  function shift(vertical:boolean,direction:number){
    if(vertical)scrollRows(top+direction*height);
    else scrollCols(left+direction*width);
    if(viewport.current){
      if(vertical)viewport.current.scrollTop=0;
      else viewport.current.scrollLeft=0;
    }
  }
  function insert(e:React.FormEvent){
    e.preventDefault();
    if(!valid||!box||busy||large)return;
    try{
      const table=sheet.extract(box,raw,title);
      if(study){study.save(location,raw,table.title);return;}
      const picked=sheet.links.filter((_,i)=>selectedLinks.includes(i));
      submit(picked.length ? {...table,sources:[...table.sources||[],...picked]} : table);
    }
    catch(err){fail(err instanceof Error?err.message:uiText("请重新选择数据区域。"));}
  }
  return <form className="fp-range" onSubmit={insert}>
    <div className="fp-range-row"><button className="fp-button" type="button" onClick={back}>{study?uiText("取消"):uiText("返回素材")}</button>
      <strong>{sheet.book} · v{sheet.revision}</strong></div>
    <div className="fp-range-inputs">
      <label>{uiText("工作表区域")}<input value={draft} maxLength={28} aria-label={uiText("工作表区域")} placeholder="A1:D5"
        onChange={e=>move(e.target.value)} onFocus={e=>e.currentTarget.select()} aria-invalid={!valid}/></label>
      <label>{uiText("数据区")}<select value={sections.find(s=>s.location===location)?.location ?? (all===location?all:'')}
        aria-label={uiText("快速选择数据区")} onChange={e=>move(e.target.value)}>
        <option value="" disabled>{uiText("自选区域")}</option>
        <option value={all}>{uiText("整张表 ·") + " "}{all}</option>
        {sections.filter(s=>s.location!==all).map(s=><option key={s.location} value={s.location}>{s.name} · {s.location}</option>)}
      </select></label>
      <label>{uiText("数字格式")}<select value={raw?'raw':'display'} aria-label={uiText("插入数字格式")} onChange={e=>precise(e.target.value==='raw')}>
        <option value="display">{uiText("沿用工作表")}</option><option value="raw">{uiText("原始数值")}</option>
      </select></label>
    </div>
    <label className="fp-range-row">{uiText("表格标题")}<input value={title} onChange={e=>rename(e.target.value)} maxLength={180}
      aria-label={uiText("插入表格标题")} placeholder={sheet.name}/></label>
    {!!sheet.links.length&&<details className="fp-range-links">
      <summary>{uiText("附上原始资料链接 · 已选") + " "}{selectedLinks.length} / {sheet.links.length}</summary>
      <div>{sheet.links.map((s,i)=><label key={i} title={s.url}>
        <input type="checkbox" checked={selectedLinks.includes(i)}
          onChange={e=>pickLinks(e.target.checked?[...selectedLinks,i]:selectedLinks.filter(n=>n!==i))}/>
        <span>{s.title}</span>
      </label>)}</div>
    </details>}
    <div className="fp-range-row fp-help">
      <span>{sheet.name}{" " + uiText("· 拖选单元格，或按住 Shift 点击终点。首行用作表头。")}</span>
      {extent.bottom>=height&&<><button type="button" className="fp-button" disabled={!top} onClick={()=>shift(true,-1)}>{uiText("上一组行")}</button>
        <button type="button" className="fp-button" disabled={top+height>extent.bottom} onClick={()=>shift(true,1)}>{uiText("下一组行")}</button></>}
      {extent.right>=width&&<><button type="button" className="fp-button" disabled={!left} onClick={()=>shift(false,-1)}>{uiText("上一组列")}</button>
        <button type="button" className="fp-button" disabled={left+width>extent.right} onClick={()=>shift(false,1)}>{uiText("下一组列")}</button></>}
    </div>
    <div ref={viewport} className="fp-range-view" tabIndex={0}>
      <table aria-label={uiText("工作表区域预览")}>
        <thead><tr><th scope="col"></th>{cols.map(c=><th key={c} scope="col">{columnName(c)}</th>)}</tr></thead>
        <tbody>{rows.map(r=><tr key={r}><th scope="row">{r+1}</th>
          {cols.map(c=>{
            const point={r,c};
            const included=valid&&box&&box.top<=r&&r<=box.bottom&&box.left<=c&&c<=box.right;
            const text=sheet.value(point,raw);
            return <td key={c} data-cell={address(point)} title={address(point)+'  '+text}
              data-selected={!!included} data-head={!!included&&r===box?.top}
              onPointerDown={e=>{
                if(e.button!==0)return;
                if(e.pointerType==='mouse')e.preventDefault();
                select(point,e.shiftKey);
              }}
              onPointerEnter={e=>{
                if(e.pointerType==='mouse'&&e.buttons===1&&start.current)select(point,true);
                else start.current=null;
              }}
              onPointerUp={()=>{start.current=null;}}>{text}</td>;
          })}</tr>)}</tbody>
      </table>
    </div>
    <div className="fp-range-row">
      {error||!valid||large ? <span className="fp-error" role="alert">{error||(!valid?(uiText("请填写") + " ")+all+(" " + uiText("内的连续区域。")):uiText("区域超过 3,000 格，请分段插入。"))}</span>
        : <span className="fp-help">{location} · {box!.bottom-box!.top+1}{" " + uiText("行 ×") + " "}{box!.right-box!.left+1}{" " + uiText("列")}{isDeck&&(box!.bottom-box!.top>8||box!.right-box!.left>=7)?(" " + uiText("· 将拆页并保留表头和首列")):''}</span>}
      <button type="submit" disabled={busy||!valid||large} className="fp-button fp-primary">{study?uiText("应用到研究页"):uiText("插入选区")}</button>
    </div>
  </form>;
}
