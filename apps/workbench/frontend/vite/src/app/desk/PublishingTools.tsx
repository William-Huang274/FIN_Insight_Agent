import { uiText } from '../../i18n/locale';
import { TableRange } from './TableRange';
import { ExtraMedia } from './MediaContext';
import React from 'react';
import { ChartColumn, FileImage, Table2, X, type LucideIcon } from 'lucide-react';
import type { EditorProps, Figure, TableSeed } from './EditorBridge';
import { figureCaption, imageData } from './PublishingContent';
import './publishing.css';

export function Tool({icon: Icon, label, active, caption, action, disabled, primary, shortcut}: {
  icon: LucideIcon; label: string; active?: boolean; caption?: string; action: () => void;
  disabled?: boolean; primary?: boolean; shortcut?: string;
}) {
  return <button type="button" className={'fp-tool' + (primary ? ' fp-primary' : '')}
    aria-label={label} title={label + (shortcut ? '  ' + shortcut : '')} aria-pressed={active}
    onMouseDown={e => e.preventDefault()} onClick={action} disabled={disabled}>
    <Icon size={16} strokeWidth={1.8} aria-hidden="true"/>{caption && <span>{caption}</span>}
  </button>;
}

export function Dialog({title, close, children, kind = ''}: {
  title: string; close: () => void; children: React.ReactNode; kind?: string;
}) {
  const ref = React.useRef<HTMLDialogElement>(null);
  React.useLayoutEffect(() => {
    const node = ref.current!;
    node.showModal();
    return () => node.close();
  }, []);
  return <dialog className={'fp-dialog ' + kind} aria-label={title} ref={ref}
    onCancel={e => {e.preventDefault(); close();}}
    onMouseDown={e => {if (e.target === e.currentTarget) close();}}>
    <div className="fp-dialog-body">
      <div className="fp-heading"><strong>{title}</strong><Tool icon={X} label={uiText("关闭对话框")} action={close}/></div>
      {children}
    </div>
  </dialog>;
}

export function download(name: string, extension: string, file: Blob) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(file);
  const clean = name.replace(/[<>:"/\\|?*\x00-\x1F]/g, '_').trim().slice(0, 130);
  link.download = (clean || 'FinSight') + '.' + extension;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

export function checkSize(data: unknown) {
  if (new Blob([JSON.stringify(data)]).size > 16 * 1024 * 1024 - 8192) {
    throw new Error(uiText("总大小将超过 16 MiB，请压缩图片或拆成多个文件。"));
  }
}

export function imageSize(src: string): Promise<{width: number; height: number}> {
  return new Promise((resolve, reject) => {
    const local = imageData(src);
    const invalid = () => reject(new Error(uiText("图片无效，请选择可读取的 PNG 或 JPEG 文件。")));
    if (!local) {invalid(); return;}
    const image = new Image();
    image.onload = () => {
      if (image.naturalWidth * image.naturalHeight > 30000000) reject(new Error(uiText("图片分辨率过大，请缩小后再试。")));
      else resolve({width: image.naturalWidth, height: image.naturalHeight});
    };
    image.onerror = invalid;
    image.src = local;
  });
}

export async function localFigure(file: File): Promise<Figure> {
  if (file.size > 8 * 1024 * 1024) throw new Error(uiText("单张图片最大 8 MiB，请先压缩。"));
  const png = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error(uiText("图片读取失败。")));
    reader.readAsDataURL(file);
  });
  await imageSize(png);
  return {title: file.name.replace(/\.(png|jpe?g)$/i, ''), png};
}

export type Media = {figure: Figure} | {table: TableSeed};
type PickerProps = Pick<EditorProps, 'tables' | 'figures'> & {
  insert: (media: Media) => void; close: () => void; isDeck?: boolean; replacing?: string;
};

export function MediaPicker({figures, tables, insert, close, isDeck, replacing}: PickerProps) {
  const extra = React.useContext(ExtraMedia);
  const entries = (extra?.entries ?? []).filter(e => !replacing || e.kind === 'figure');
  const available = entries.filter(e => e.kind === 'figure').length;
  const books = extra?.entries.filter(e => e.kind === 'sheet').length || 0;
  const [target, open] = React.useState('');
  const sheets = extra?.sheets ?? [];
  const sheet = target && !replacing ? sheets.find(row => row.key===target) : undefined;
  const [error, setError] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const mounted = React.useRef(false);
  React.useEffect(() => {
    mounted.current = true;
    return () => {mounted.current = false;};
  }, []);

  async function choose(source: Media | File) {
    try {
      setBusy(true);
      const media = source instanceof File ? {figure: await localFigure(source)} : source;
      if ('figure' in media && !(source instanceof File)) await imageSize(media.figure.png);
      if (!mounted.current) return;
      insert(media);
      extra?.inserted('figure' in media ? media.figure : media.table);
      close();
    } catch (e) {
      setError(e instanceof Error ? e.message : uiText("插入失败，请检查素材。"));
    } finally {
      setBusy(false);
    }
  }
  if(sheet)return <Dialog title={uiText("选择表格区域")} close={close} kind="fp-range-dialog">
    {error && <div role="alert" className="fp-error">{error}</div>}
    <TableRange key={sheet.key} sheet={sheet} back={()=>{open('');setError('');}}
      submit={table=>void choose({table})} isDeck={isDeck} busy={busy}/>
  </Dialog>;
  return <Dialog title={replacing ? uiText("替换图表与出处") : uiText("插入图片或项目数据")} close={close} kind="fp-media-dialog">
    {replacing ? <p className="fp-help">{uiText("选择新图将同时替换原图和图注「")}{replacing}{uiText("」。可以撤销。")}</p> : <>
    <label className="fp-local"><FileImage size={18}/>{uiText("本地图片")}<input type="file" aria-label={uiText("选择本地图片")} accept="image/png,image/jpeg" disabled={busy}
        onChange={e => {const file = e.target.files?.[0]; e.target.value = ''; if (file) void choose(file);}}/>
    </label>
    <p className="fp-help">{uiText("支持 PNG 和 JPEG，单张最大 8 MiB。")}{isDeck ? uiText("大表会按行列拆页并保留表头。") : uiText("项目数据按插入时的版本保存。")}</p>
    </>}
    {error && <div role="alert" className="fp-error">{error}</div>}
    {extra && !!entries.length && <label className="aw-field">{uiText("从项目中读取")}<select className="aw-input" disabled={busy} value="" onChange={e=>{
        const row=entries.find(r=>r.id===e.target.value);
        if(!row)return;
        setBusy(true);setError('');
        extra.select(row).catch(err=>setError(err.message)).finally(()=>setBusy(false));
      }}>
        <option value="">{replacing ? uiText("选择图库里的图表…") : uiText("选择已有工作簿或图表…")}</option>
        {entries.map(r=><option key={r.id} value={r.id}>{r.title} · v{r.revision}</option>)}
      </select>
    </label>}
    <div className="fp-media-list">
      <strong><ChartColumn size={15}/>{uiText("项目图表 ·") + " "}{figures.length + available}</strong>
      {figures.length === 0 && <p className="fp-help">{available ? uiText("从上方选择图表以预览并插入。") : uiText("在工作簿中点击「加入图库」后，可在这里插入。")}</p>}
      {figures.map((figure, i) => {
        const src = imageData(figure.png);
        return <button key={i} type="button" disabled={busy || !src} onClick={() => void choose({figure})}>
          {src && <img src={src} alt="" loading="lazy"/>}
          <span>{figure.title}<small>{src ? figureCaption(figure) : uiText("图片不可用")}</small></span>
        </button>;
      })}
      {!replacing && <>
      <strong><Table2 size={15}/>{uiText("已读数据表 ·") + " "}{tables.length + sheets.length}</strong>
      {sheets.map(t=><button key={t.key} type="button" disabled={busy} onClick={()=>{setError('');open(t.key);}}>
        <Table2 size={20}/><span>{t.book} / {t.name}
          <small>v{t.revision} · {t.extent.bottom+1}{" " + uiText("行 ×") + " "}{t.extent.right+1}{" " + uiText("列　选择区域 →")}</small>
        </span>
      </button>)}
      {tables.length + sheets.length === 0 && <p className="fp-help">{books ? uiText("从上方选择工作簿以查看其中的数据表。") : uiText("项目中暂无可用的数据表。")}</p>}
      {tables.map((table, i) => <button key={i} type="button" disabled={busy || !table.rows.length}
        onClick={() => void choose({table})}>
        <Table2 size={20}/><span>{table.title}
          <small>{table.rows.length}{" " + uiText("行 ·") + " "}{table.rows.reduce((max, r) => Math.max(max, r.length), 0)}{" " + uiText("列") + " "}{table.rows[0]?.slice(0, 5).join('　')}</small>
        </span>
      </button>)}
      </>}
    </div>
  </Dialog>;
}
