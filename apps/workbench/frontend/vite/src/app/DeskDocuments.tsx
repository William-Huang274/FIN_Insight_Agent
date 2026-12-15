import { uiText } from '../i18n/locale';
import {ReadableCopy} from './ResearchMarkdown';
import { useEffect, useRef, useState } from 'react';
import { assetRequest } from '../api/assetWorkspace';
import { carry, link, desk, resolveRefs, type Fragment } from '../api/desk';
import { failure, sourceRange } from '../api/projectWork';
import { DocumentChoices } from './LaunchMaterials';
import { WorkDialog } from './WorkDialog';

type Page = {
  document_id: string;
  title: string;
  digest: string;
  sha256: string;
  characters: number;
  offset: number;
  end_offset: number;
  next_offset: number | null;
  text: string;
};
export function DeskDocuments({
  project: p,
  items,
  id,
  close,
  ro,
  reload,
}: {
  project: string;
  items: Fragment[];
  id: string | null;
  close: () => void;
  ro: boolean;
  reload: () => void;
}) {
  const [adding, add] = useState(false),
    [doc, setDoc] = useState(''),
    [page, set] = useState<Page>(),
    [range, select] = useState<number[]>(),
    [title, name] = useState('');
  const [error, warn] = useState(''),
    [text, read] = useState(''),
    [busy, wait] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  function mark() {
    const t = area.current;
    if (!t || !page) return;
    const r = sourceRange(page.text, t.selectionStart, t.selectionEnd);
    select(r ? [r.start, r.end] : undefined);
  }
  // Selection handles and programmatic selections can fire only the native event.
  useEffect(() => {
    const t = area.current;
    if (!t) return;
    t.addEventListener('select', mark);
    return () => t.removeEventListener('select', mark);
  }, [page, adding]);
  const item = items.find((x) => x.id === id);
  useEffect(() => {
    let live = true;
    read('');
    if (item)
      resolveRefs(p, [{ ...item, kind: 'item' }]).then(
        (x) => {
          if (live) read(x[0].text);
        },
        (e) => {
          if (live) warn(failure(e));
        },
      );
    return () => {
      live = false;
    };
  }, [p, id, item?.revision]);
  async function load(doc: string, offset = 0, more = false) {
    wait(true);
    warn('');
    select(undefined);
    try {
      const r = await assetRequest<Page>(
        desk(p) +
          '/document?' +
          new URLSearchParams({ document_id: doc, offset: String(offset), limit: '8000' }),
      );
      if (
        r.document_id !== doc ||
        r.offset !== offset ||
        Array.from(r.text).length !== r.end_offset - offset ||
        (more &&
          (!page || page.sha256 !== r.sha256 || page.digest !== r.digest || page.end_offset !== offset))
      )
        throw Error(uiText("文件版本或范围变化，请重新选择。"));
      set(more ? { ...r, offset: 0, text: page!.text + r.text } : r);
      setDoc(doc);
    } catch (e) {
      set(undefined);
      warn(failure(e));
    } finally {
      wait(false);
    }
  }
  async function write(remove: boolean) {
    wait(true);
    warn('');
    try {
      if (remove && item) {
        await assetRequest(desk(p) + '/documents/' + item.id + '?revision=' + item.revision, 'DELETE');
        close();
      } else if (page && range) {
        await assetRequest(desk(p) + '/documents', 'POST', {
          document_id: doc,
          digest: page.digest,
          sha256: page.sha256,
          start: range[0],
          end: range[1],
          title,
        });
        add(false);
        set(undefined);
        name('');
      } else return;
      reload();
    } catch (e) {
      warn(failure(e));
    } finally {
      wait(false);
    }
  }
  return (
    <>
      <div className="rd-row">
        <h3>{uiText("项目原件摘录")}</h3>
        {!ro && (
          <button
            onClick={() => {
              warn('');
              add(true);
            }}
          >{uiText("从文件摘录")}</button>
        )}
      </div>
      {items.map((x) => (
        <a
          key={x.id}
          className="rd-list"
          href={'/workspace/projects?' + new URLSearchParams({ project: p, view: 'network', document: x.id })}
        >
          {x.title}
          <span>{x.preview}</span>
        </a>
      ))}
      {adding && (
        <WorkDialog
          title={uiText("从项目原件摘录")}
          caption={uiText("在原文中选中一段，最多 16,000 字")}
          locked={busy}
          close={() => add(false)}
        >
          <fieldset className="rd rd-form" disabled={busy}>
            {!page ? (
              <DocumentChoices
                single
                project={p}
                docs={[]}
                change={(v) => {
                  if (v[0]) void load(v[0].document_id);
                }}
              />
            ) : (
              <>
                <b>{page.title}</b>
                <button onClick={() => set(undefined)}>{uiText("换文件")}</button>
                <textarea
                  aria-label={uiText("文件原文")}
                  rows={16}
                  readOnly
                  value={page.text}
                  ref={area}
                  onSelect={mark}
                />
                {range && (
                  <small role="status">{uiText("已选第") + " "}{range[0] + 1}{" " + uiText("至") + " "}{range[1]}{" " + uiText("字 ·")}{' '}
                    {Array.from(page.text)
                      .slice(range[0], Math.min(range[1], range[0] + 80))
                      .join('')}
                    {range[1] - range[0] > 80 ? '…' : ''}
                  </small>
                )}
                {page.next_offset != null && (
                  <button onClick={() => load(doc, page.next_offset!, true)}>{uiText("继续读取")}</button>
                )}
                <label>{uiText("摘录标题")}<input maxLength={160} value={title} onChange={(e) => name(e.target.value)} />
                </label>
                <button
                  disabled={!title.trim() || !range || range[1] <= range[0] || range[1] - range[0] > 16000}
                  onClick={() => write(false)}
                >{uiText("保存选段（")}{range ? range[1] - range[0] : 0}{" " + uiText("字）")}</button>
              </>
            )}
            {error && <p role="alert">{error}</p>}
          </fieldset>
        </WorkDialog>
      )}
      {id && (
        <WorkDialog
          title={item?.title || uiText("摘录不可用")}
          caption={
            item?.source_title
              ? item.source_title + (" " + uiText("· 第") + " ") + ((item.start || 0) + 1) + (" " + uiText("至") + " ") + item.end + (" " + uiText("字"))
              : uiText("项目原件 · 固定选段")
          }
          locked={busy}
          close={close}
        >
          {error && <p role="alert">{error}</p>}
          <ReadableCopy text={text}/>
          {!ro && item && text && (
            <>
              <a href={link(p, 'network', { attach: item.id, iv: String(item.revision) })}>{uiText("关联到问题")}</a> ·{' '}
              <a href={carry(p, { ...item, kind: 'item' })}>{uiText("带入会话")}</a>{' '}
              <button
                onClick={() => {
                  if (confirm(uiText("移除此摘录将影响引用它的关系和后续读取。确认移除？"))) void write(true);
                }}
              >{uiText("移除摘录")}</button>
            </>
          )}
        </WorkDialog>
      )}
    </>
  );
}
