import { uiText, displayLocale } from '../i18n/locale';
import { Component, useState, type ReactNode, type RefObject } from 'react';
import './conversation-history.css';
import './chat-activity.css';

export function AnswerTail({body,at,children}:{body:string;at?:string;children:ReactNode}){
  const [caption,show]=useState(uiText("复制"))
  return <div className="chat-answer-tail">
    <button type="button" aria-label={uiText("复制回答")} onClick={async()=>{
      try{await navigator.clipboard.writeText(body);show(uiText("已复制"))}catch{show(uiText("请手动复制"))}
    }}>{caption}</button>
    {children}
    {at&&Number.isFinite(Date.parse(at))&&<time title={at}>{new Date(at).toLocaleTimeString(displayLocale,{hour:'2-digit',minute:'2-digit',hour12:false})}</time>}
  </div>
}

type Props = {
  view: RefObject<HTMLDivElement | null>;
  follow: RefObject<boolean>;
  latest: string;
  answer: string;
  requested?: string;
  onAbove: (value: boolean) => void;
  children: (reading: string) => ReactNode;
};
type Anchor = { key: string; top: number };
// Take the anchor before React inserts delayed receipts or collapses earlier
// questions. Native scroll anchoring alone loses it when an ancestor closes.
export class Transcript extends Component<Props, { reading: string }, Anchor | null> {
  state = { reading: '' };
  private positioned = '';
  private openedAnswer = '';
  private target: number | undefined;
  private nodes() {
    return Array.from(this.props.view.current!.querySelectorAll<HTMLElement>('[data-scroll]'));
  }
  private visible() {
    const v = this.props.view.current!,
      top = v.getBoundingClientRect().top;
    return this.nodes().find((n) => n.getBoundingClientRect().bottom > top + 20);
  }
  getSnapshotBeforeUpdate() {
    if (this.props.follow.current) return null;
    const node = this.visible();
    return node ? { key: node.dataset.scroll!, top: node.getBoundingClientRect().top } : null;
  }
  componentDidMount() {
    this.position(null);
  }
  componentDidUpdate(_: Props, __: unknown, anchor: Anchor | null) {
    this.position(anchor);
  }
  private position(anchor: Anchor | null) {
    const { view, answer, follow, onAbove } = this.props,
      v = view.current!;
    const requested=this.props.requested;
    const exact=requested&&requested!==this.openedAnswer&&v.querySelector<HTMLElement>('[data-quote-id="'+CSS.escape(requested)+'"]');
    if(exact){
      this.openedAnswer=requested;
      v.scrollTop+=exact.getBoundingClientRect().top-v.getBoundingClientRect().top-14;
      follow.current=false;
    } else if (anchor) {
      const node = this.nodes().find((n) => n.dataset.scroll === anchor.key);
      if (node) v.scrollTop += node.getBoundingClientRect().top - anchor.top;
    } else if (follow.current) {
      const latest = v.querySelector<HTMLElement>(
        '[data-latest] .fs-assistant-message.assistant:last-of-type',
      );
      if (answer && latest) {
        if (this.positioned !== answer) {
          v.scrollTop += latest.getBoundingClientRect().top - v.getBoundingClientRect().top - 14;
          this.positioned = answer;
          follow.current = this.nearEnd();
        } else v.scrollTop = v.scrollHeight;
      } else {
        this.positioned = '';
        v.scrollTop = v.scrollHeight;
      }
    }
    this.target = v.scrollTop;
    onAbove(!this.nearEnd());
  }
  private nearEnd() {
    const v = this.props.view.current!;
    return v.scrollHeight - v.scrollTop - v.clientHeight < 48;
  }
  private track = () => {
    const { follow, onAbove, view, latest } = this.props;
    if (this.target === view.current!.scrollTop) return;
    this.target = undefined;
    follow.current = this.nearEnd();
    onAbove(!follow.current);
    const reading = follow.current
      ? ''
      : this.visible()?.closest<HTMLElement>('[data-turn]')?.dataset.turn || '';
    // Keep the question under the reader open when another tab advances.
    if (reading && reading !== this.state.reading) this.setState({ reading });
    else if (follow.current && this.state.reading) this.setState({ reading: '' });
  };
  render() {
    return (
      <div
        className="fs-assistant-messages chat-transcript"
        aria-live="polite"
        ref={this.props.view}
        onScroll={this.track}
        onClickCapture={(e) => {
          if ((e.target as Element).closest('summary,button[aria-expanded],.flow-meta button'))
            this.props.follow.current = false;
        }}
      >
        {this.props.children(this.state.reading)}
      </div>
    );
  }
}
