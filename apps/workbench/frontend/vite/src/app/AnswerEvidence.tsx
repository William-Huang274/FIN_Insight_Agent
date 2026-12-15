import { uiText } from '../i18n/locale';
import {useMemo,useState} from 'react';
import ReactMarkdown from './ResearchMarkdown';
import remarkGfm from 'remark-gfm';
import {BookOpen} from 'lucide-react';
import {EvidenceBrowser} from './EvidencePanel';
import type {Binding,Trail} from './evidence';

import {locate,ProofButton,ProofDialog,type BookRead,type Match} from './WorkbookProof';
import {ReadingTools} from './ReadingTools';

type Node={type:string;children?:Node[];position?:{start:{offset?:number};end:{offset?:number}};data?:object;value?:string};

// A receipt number alone does not certify a claim. Collapse only bare IDs
// in prose, after offset checks and without rewriting the source or links.
const receiptId = /(?<![a-zA-Z0-9_:/#?=.%&-])(?:PASSAGE::(?:CHUNK::|WEB::)?|CALC::|SRC::|WEB::|CHUNK::|NUMFACT::|DOC::)[0-9a-fA-F]{16,128}(?![a-zA-Z0-9_:/-])/g;
function foldReceiptIds(node: Node) {
  if (!node.children || ['link', 'linkReference', 'image', 'imageReference', 'code', 'inlineCode', 'html', 'definition'].includes(node.type)) return;
  node.children = node.children.flatMap((part): Node[] => {
    if (part.type !== 'text' || !part.value?.includes('::')) {
      foldReceiptIds(part);
      return [part];
    }
    const value = part.value, pieces: Node[] = [];
    let offset = 0;
    for (const match of value.matchAll(receiptId)) {
      const from = match.index!, code = match[0];
      if (from > offset) pieces.push({type: 'text', value: value.slice(offset, from)});
      pieces.push({
        type: 'emphasis',
        data: {hName: 'span', hProperties: {'data-receipt': code}},
        children: [{type: 'text', value: code}],
      });
      offset = from + code.length;
    }
    if (!offset) return [part];
    if (offset < value.length) pieces.push({type: 'text', value: value.slice(offset)});
    return pieces;
  });
}
function ReceiptNumber({code}: {code: string}) {
  const [show, set] = useState(false);
  const kind = code.startsWith('CALC::') ? '计算' : /^(PASSAGE|CHUNK)::/.test(code) ? '段落' : '来源';
  return <>
    <button type="button" className="answer-receipt-code" aria-expanded={show}
      aria-label={(show ? uiText("收起") : uiText("展开")) + kind + (uiText("编号") + " ") + code}
      title={code} onClick={() => set(!show)}>
      {kind}{uiText("号 ·") + " "}{code.slice(-4)}
    </button>
    {show && <code className="reading-identity">{code}</code>}
  </>;
}

// Attach a control to the exact containing paragraph, list item or table cell.
// The public offsets count Unicode code points. Markdown positions count UTF-16 units.
function annotated({text,bindings,books,matches}:{text:string;bindings:Binding[];books?:BookRead[];matches:Match[]}){
  const offsets=[0];
  for(const c of text)offsets.push(offsets[offsets.length-1]+c.length);
  return (tree:Node)=>{
    const blocks:Node[]=[];
    function walk(node:Node){
      node.children?.forEach(walk);
      if(['paragraph','tableCell','heading'].includes(node.type))blocks.push(node);
    }
    walk(tree);
    bindings.forEach((b,i)=>{
      const start=offsets[b.start],end=offsets[b.end];
      if(start==null||end==null||start>=end||!b.marker||text.slice(start,end)!==b.marker)return;
      const block=blocks.find(n=>n.position&&n.position.start.offset!<=start&&n.position.end.offset!>=end);
      block?.children?.push({type:'text',value:' '},{type:'emphasis',data:{hName:'span',hProperties:{'data-evidence':i}},children:[{type:'text',value:'依据'}]});
    });
    if(books?.length){
      matches.length=0;
      const lookup=locate(books);
      const targets:Node[]=[];
      function collect(node:Node){
        if(node.type==='paragraph'||node.type==='tableRow')targets.push(node);
        else if(!['code','inlineCode'].includes(node.type))node.children?.forEach(collect);
      }
      collect(tree);
      for(const block of targets){
        const pos=block.position;
        if(!pos||!block.children)continue;
        const excerpt=text.slice(pos.start.offset,pos.end.offset);
        for(const item of lookup(excerpt)){
          const index=matches.push(item)-1;
          const container=block.type==='tableRow'?block.children[0]:block;
          container?.children?.push({type:'emphasis',data:{hName:'span',hProperties:{'data-workbook':index}},children:[{type:'text',value:'工作簿'}]});
        }
      }
    }
    if (text.includes('::')) foldReceiptIds(tree);
  };
}
export function AnswerEvidence({id,text,trail,finished,workbooks}:{id:string;text:string;trail:Trail;finished:boolean;workbooks?:BookRead[]}){
  const [proof,show]=useState<Match>();
  const [selection,set]=useState<Binding>();
  // Typing in the composer or ticking a progress timer must not parse the
  // entire answer again. Keep the live reader outside this memo.
  const citations=trail.data?.citations;
  const {bindings,markdown}=useMemo(()=>{
  const candidates=(citations||[]).filter(c=>!!id&&c.message_id===id&&c.field==='content'&&c.sources.length);
  const chars=candidates.length?Array.from(text):[];
  const bindings=candidates.filter(c=>Number.isInteger(c.start)&&Number.isInteger(c.end)&&c.start>=0&&c.end<=chars.length&&
    c.end>c.start&&c.marker&&chars.slice(c.start,c.end).join('')===c.marker);
  const matches:Match[]=[];
  const markdown=<ReactMarkdown skipHtml remarkPlugins={[remarkGfm,[annotated,{text,bindings,books:finished?workbooks:undefined,matches}]]} components={{
    span:({node,children})=>{
      const wi=node?.properties['data-workbook']??node?.properties.dataWorkbook;
      if(typeof wi==='number'&&matches[wi])return <ProofButton item={matches[wi]} open={show}/>;
      const code=node?.properties['data-receipt']??node?.properties.dataReceipt;
      if(typeof code==='string')return <ReceiptNumber key={code} code={code}/>;
      const index=node?.properties['data-evidence']??node?.properties.dataEvidence;
      const b=typeof index==='number'?bindings[index]:undefined;
      return b?<button className="trace-button" onClick={()=>set(b)}><BookOpen size={14}/>{uiText("依据") + " "}{Number(index)+1}</button>:<span>{children}</span>;
    },

    img:({alt})=><span>{alt||uiText("图片未自动加载")}</span>,
    table:({children})=><div className="fs-report-table" tabIndex={0}><table>{children}</table></div>
  }}>{text}</ReactMarkdown>;
  return {bindings,markdown};
  },[citations,id,text,finished,workbooks]);
  return <>
    {finished&&text.length>450?<ReadingTools>{markdown}</ReadingTools>:markdown}
    {!!bindings.length&&<details className="answer-bindings"><summary>{uiText("回答中明确对应的依据 ·") + " "}{bindings.length}</summary>
      {bindings.map((b,i)=><button key={i} className="trace-button" onClick={()=>set(b)}>[{i+1}] {b.claim||b.marker}</button>)}
    </details>}
    {finished&&workbooks?.length?<div>{uiText("本轮读取") + " "}{workbooks.map((book,i)=><ProofButton key={i} open={show} item={{book,parts:book.segments,reason:book.title}}/>)}</div>:null}
    {proof&&workbooks?.includes(proof.book)&&<ProofDialog item={proof} close={()=>show(undefined)}/>}
    {finished&&trail.data&&!bindings.length&&!workbooks?.length&&<small className="answer-unbound">{uiText("这条回答没有保存逐段引用关系。可查阅会话资料，逐项核对。")}</small>}
    {selection&&bindings.some(b=>b.citation_id===selection.citation_id&&b.start===selection.start)&&
      <EvidenceBrowser trail={trail} initial={{binding:selection,item:selection.sources[0]}} close={()=>set(undefined)}/>}
  </>;
}
