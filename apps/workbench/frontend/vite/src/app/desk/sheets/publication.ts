import { uiText } from '../../../i18n/locale';
import type { Content, TableSeed, TableSource } from '../EditorBridge';
import { address, area, parseAddress, rangeName, region, type Bounds, type Point } from './addresses';
import { calculate, display, isFormula, plain } from './calculation';
import { loadBook, used } from './workbook';

export type PublicationSheet = {
  key: string; id: string; active: boolean; book: string; revision: number; name: string; extent: Bounds;
  links: TableSource[];
  sections: { name: string; location: string }[];
  value: (point: Point, raw: boolean) => string;
  extract: (box: Bounds, raw: boolean, title: string) => TableSeed;
};

// Keep formula evaluation local to the pinned workbook. Paginate previews
// independently of the selected range and never mutate the original cells.
export function publicationSheets(data: Content, book: {id: string; title: string; revision: number},
                                  ref: TableSource, links: TableSource[] = []): PublicationSheet[] {
  // Previews and range selection only need typed cells, not imported file bytes.
  const { sheets, active, format } = loadBook(data);
  const parsed = { sheets, active, format };
  const calc = calculate(parsed);
  return parsed.sheets.map(sheet => {
    const extent = used(sheet);
    function value(p: Point, raw: boolean) {
      const key = address(p);
      const cell = sheet.cells[key];
      if (!cell) return '';
      const v = calc.get(sheet, key);
      if (raw) return cell.kind === 'source' && cell.original != null ? String(cell.original) : plain(v);
      const shown = display(v, cell.format);
      // Digits stored as text (e.g. tickers and identifiers) stay untouched.
      if (typeof v !== 'object' || !/^-?\d+(?:\.\d+)?$/.test(shown)) return shown;
      return shown.replace(/^-?\d+/, n => n.replace(/\B(?=(\d{3})+(?!\d))/g, ','));
    }

    // Suggest rectangular blocks separated by blank lines. An explicit A1
    // address always wins. Index only populated cells in sparse books.
    const occupied = new Map<number, [number, number]>();
    for (const [key, cell] of Object.entries(sheet.cells)) {
      if (!cell.raw && !cell.source) continue;
      const p = parseAddress(key);
      if (!p) continue;
      const edge = occupied.get(p.r) ?? [p.c, p.c];
      occupied.set(p.r, [Math.min(edge[0], p.c), Math.max(edge[1], p.c)]);
    }
    const groups: Bounds[] = [];
    for (const r of [...occupied.keys()].sort((a,b) => a-b)) {
      const [left,right] = occupied.get(r)!;
      const last = groups.at(-1);
      if (!last || last.bottom + 1 < r) groups.push({top:r, bottom:r, left, right});
      else {
        last.bottom = r;
        last.left = Math.min(left, last.left);
        last.right = Math.max(right, last.right);
      }
    }
    const sections = groups.map(box => ({
      name: (sheet.cells[address({r:box.top, c:occupied.get(box.top)![0]})]?.raw || '数据区').slice(0,34),
      location: rangeName(region(box)),
    }));

    function extract(box: Bounds, raw: boolean, title: string): TableSeed {
      if (box.top < 0 || box.left < 0 || box.bottom > extent.bottom || box.right > extent.right
          || box.left > box.right || box.top > box.bottom) throw Error(uiText("请选择这张表内的连续区域。"));
      if (area(box) > 3000) throw Error(uiText("一次排版最多 3,000 格，请缩小区域或分段插入。"));
      const sourceRange = rangeName(region(box));
      const rows: TableSeed['rows'] = [];
      const sourceCells: Record<string,TableSource> = {};
      const sources = new Map<string, TableSource>();
      const add = (s:TableSource) => sources.set(JSON.stringify(s),s);
      add({...ref, title:sheet.name+'!'+sourceRange+' · 工作簿版本 '+book.revision,
        ref:[book.title,ref.ref,raw ? '原始数值' : '工作表显示格式'].filter(Boolean).join(' · ')});
      const located = new Set(Object.values(sheet.cells).filter(x=>x.source).map(x=>JSON.stringify(x.source)));
      for (const s of sheet.sources ?? []) if (!located.has(JSON.stringify(s))) add(s);
      let content = false;
      for (let r=box.top;r<=box.bottom;r++){
        const row: string[] = [];
        for(let c=box.left;c<=box.right;c++){
          const key=address({r,c}), cell=sheet.cells[key];
          const label=value({r,c},raw);
          row.push(label);
          if(label.trim())content=true;
          if(cell?.kind==='source'&&cell.source)sourceCells[key]=cell.source;
          if(isFormula(cell)) {
            for (const dep of calc.leaves(sheet,key)) {
              const start=dep.sheet.cells[dep.key];
              if(start?.kind==='source'&&start.source) add(start.source);
            }
          }
        }
        rows.push(row);
      }
      if(!content)throw Error(uiText("所选区域没有可插入的内容。"));
      return {title:title.trim() || sheet.name, sheetId:sheet.id, originId:book.id,
        originRevision:book.revision, sourceRange, rows, sourceCells, sources:[...sources.values()]};
    }
    return {id:sheet.id,active:sheet.id===active,key:JSON.stringify([book.id,book.revision,sheet.id]),book:book.title,
      name:sheet.name,revision:book.revision,extent,sections,value,extract,links};
  });
}
