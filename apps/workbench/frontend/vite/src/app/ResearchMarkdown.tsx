import { uiText } from '../i18n/locale';
import { Children, cloneElement, isValidElement, useState, type ComponentProps, type ReactNode } from 'react';
import Markdown from 'react-markdown';
import gfm from 'remark-gfm';
import cjk from 'remark-cjk-friendly';
import { Info } from 'lucide-react';
import { readingHref } from './readingLinks';
import './research-markdown.css';

const suffix =
  /(?:^|[\s，,、；;·（(])((?:SRC|DOC|PASSAGE|NUMFACT|UPLOAD|WEB|CALC|CHUNK)::[a-z0-9][a-z0-9.:_-]{7,})[）)]?\s*$/i;
function cleanLabel(children: ReactNode, ids: string[]): ReactNode {
  const parts = Children.toArray(children);
  for (let i = parts.length - 1; i >= 0; i--) {
    const part = parts[i];
    if (typeof part === 'string') {
      let value = part;
      while (true) {
        const match = suffix.exec(value);
        if (!match) break;
        ids.unshift(match[1]);
        value = value.slice(0, match.index).trimEnd();
      }
      if (ids.length) value = value.replace(/[\s，,、；;·（(]+$/, '');
      parts[i] = value;
      if (value) break;
    } else if (isValidElement<{ children?: ReactNode }>(part) && part.props.children) {
      const before = ids.length,
        inside = cleanLabel(part.props.children, ids);
      if (ids.length === before) break;
      parts[i] = inside ? cloneElement(part, {}, inside) : '';
      if (inside) break;
    } else break;
  }
  return parts.some(Boolean) ? parts : null;
}
// Markdown autolinks may swallow a closing full-width parenthesis and
// the next clause. A pair inside the path still belongs to the URL.
function proseBoundary(label: string) {
  let depth = 0;
  for (const match of label.matchAll(/[（）；。！？，]/gu)) {
    const i = match.index!, next = label.slice(i + 1);
    if (match[0] === '（') depth++;
    else if (match[0] === '）') {
      if (depth) depth--;
      else if (!next || /^[：:；。！？，、]/u.test(next)) return i;
    } else if (!depth && /^\p{Script=Han}/u.test(next)) return i;
  }
  return -1;
}
export function ReadingLink({
  node,
  href,
  title,
  children,
}: {
  node?: { position?: { start: { offset?: number }; end: { offset?: number } } };
  href?: string;
  title?: string;
  children?: ReactNode;
}) {
  const [show, set] = useState(false);
  if (href?.startsWith('#user-content-fn')) return <a href={href}>{children}</a>;
  // A bare URL followed by a Chinese sentence is sometimes parsed as one GFM autolink.
  // Only split literal URL labels. Authored Markdown labels and escaped paths stay intact.
  const literal = typeof children === 'string' && /^https?:\/\//i.test(children) ? children : ''
  const start = node?.position?.start.offset, end = node?.position?.end.offset;
  const boundary = start != null && end != null && end - start === literal.length ? proseBoundary(literal) : -1;
  let target = href, trailing = ''
  if (boundary > 0 && href) {
    try {
      if (decodeURI(href) === literal || href === literal) {
        target = literal.slice(0, boundary)
        trailing = literal.slice(boundary)
        children = target
      }
    } catch { /* Keep malformed escapes subject to the usual link checks. */ }
  }
  const url = readingHref(target);
  if (!url) return <span>{children}{trailing}</span>;
  const ids: string[] = [];
  const label = cleanLabel(children, ids);
  const detail = [title, ...ids].filter(Boolean).join(' · ');
  return (
    <>
      <a
        className="reading-link"
        href={url}
        title={detail || undefined}
        target="_blank"
        rel="noopener noreferrer"
      >
        {label || uiText("查看来源")}
      </a>
      {trailing}
      {ids.length > 0 && (
        <>
          <button
            type="button"
            className="reading-id"
            aria-label={uiText("查看来源编号")}
            aria-expanded={show}
            title={detail}
            onClick={() => set(!show)}
          >
            <Info size={14} />
          </button>
          {show && <code className="reading-identity">{ids.join(' · ')}</code>}
        </>
      )}
    </>
  );
}

// The parser handles punctuation at CJK emphasis boundaries without adding
// spaces to the input. Citation offsets and exact selections stay unchanged.
export default function ResearchMarkdown({
  remarkPlugins = [gfm],
  components,
  ...rest
}: ComponentProps<typeof Markdown>) {
  return (
    <Markdown
      skipHtml
      {...rest}
      remarkPlugins={[cjk, ...(remarkPlugins ?? [])]}
      components={{
        a: ReadingLink,
        img: ({ alt }) => <span>{alt || uiText("图片未自动加载")}</span>,
        table: ({ children }) => (
          <div className="fs-report-table" tabIndex={0}>
            <table>{children}</table>
          </div>
        ),
        ...components,
      }}
    />
  );
}
export function hasFormatting(text: string) {
  return /(?:^|\n)[ \t]{0,3}(?:#{1,6}\s|[-+*>]\s|\d+[.)]\s|[|~])|\*\*|__|\x60|\[[^\]\n]+\][([]|https?:\/\//.test(
    text,
  );
}
export function ReadableCopy({ text }: { text: string }) {
  const [raw, set] = useState(false);
  const format = hasFormatting(text);
  return (
    <>
      {format && (
        <button type="button" className="reading-switch" aria-pressed={raw} onClick={() => set(!raw)}>
          {raw ? uiText("返回排版阅读") : uiText("查看逐字原文")}
        </button>
      )}
      {format && !raw ? (
        <div className="reading-copy">
          <ResearchMarkdown>{text}</ResearchMarkdown>
        </div>
      ) : (
        <pre className="wk-original">{text}</pre>
      )}
    </>
  );
}
