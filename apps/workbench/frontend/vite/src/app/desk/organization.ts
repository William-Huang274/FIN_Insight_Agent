import {asSource,inProject,type Start,keyOf,normalize,stableKey,tagsOf,type Card,type Entry,type Material,type Option} from './records'

export const subjectTypes=['公司','非上市公司','机构','行业','产品','技术','专题']
export const claimTypes=['事实记录','研究判断','假设','分歧','待核实']
export const workTypes=['公司覆盖','临时问答','日常跟踪','财报更新','专题研究','汇报准备']
export const frames:Record<string,string[]>={
  公司:['核心业务与客户','收入与盈利驱动','竞争格局','现金流与资本配置','预测假设与估值','催化剂与风险'],
  非上市公司:['产品与商业模式','客户与收入质量','股权与融资进度','经营数据与现金消耗','竞争与替代','需要求证的信息'],
  机构:['业务范围与策略','资产规模及结构','持仓与交易变化','同业差异','风险敞口'],
  行业:['市场规模与统计口径','产业链与关键参与者','需求与供给','技术路线与替代','价格与成本','竞争格局','政策与拐点'],
  产品:['用户与场景','商业模式与定价','产品能力','竞品与替代','迭代观察'],
  技术:['原理与术语','性能与成本','路线与替代','产业化进度','待验证的瓶颈'],
  专题:['核心问题','已知事实','主要分歧','可能的解释','后续验证'],
}
export type StudyRange={sheetId:string;name:string;range:string;raw:boolean;title:string;revision:number}
export type Block={tables?:Record<string,StudyRange>;id:string;title:string;text:string; links:string[]; page?:string; sources?:string[]; kind?:'text'|'table'|'figure';}
// Each checklist is an editable starting point. Changing a saved category later
// must never rebuild the researcher's existing notes or completion history.
export const workPlans:Record<string,{steps:string[];sections:string[];deliverable:string}>={
  公司覆盖:{
    steps:['划清业务和合并范围','核实关键指标及同业口径','拆分收入、利润和现金驱动','列出估值假设与反例','安排下次披露核对'],
    sections:['公司靠什么赚钱','与同业最大的不同','哪些假设会改变判断','下一次重点核实'],
    deliverable:'公司覆盖笔记',
  },
  临时问答:{
    steps:['确认要做的决定和时限','找到最近版本和原始依据','核对可能改变答案的反例','给出能直接转述的答复'],
    sections:['一句话回答','最重要的两个依据','适用条件和待核实项'],
    deliverable:'会前快答',
  },
  日常跟踪:{
    steps:['记录事件时间与首发来源','核对相对上次的增量','判断哪些公司或假设受影响','设置下次核实时间'],
    sections:['发生了什么','与原判断相比','影响范围与后续动作'],
    deliverable:'跟踪简报',
  },
  财报更新:{
    steps:['确认披露日、季度和累计口径','记录原预测与实际差额','拆解业务、会计和时点因素','更新模型副本并复核公式','列出改判条件和下一季观察点'],
    sections:['和披露前预测差在哪里','差异来自哪里','哪些假设要改','下次披露核实什么'],
    deliverable:'财报点评',
  },
  专题研究:{
    steps:['写清研究问题和比较边界','区分独立证据与同源引用','对比不同解释与反证','评估影响及不确定性','收束观点并安排验证'],
    sections:['核心问题','证据与口径','主要分歧和反例','对跟踪对象的影响','下一步验证'],
    deliverable:'专题研究笔记',
  },
  汇报准备:{
    steps:['确认受众、决策与时间','写好开场判断','核对图表、模型版本与出处','准备反方追问与回答','确认交付文件和后续动作'],
    sections:['开场结论','支撑材料与讲述顺序','预计追问','会后跟进'],
    deliverable:'汇报提纲',
  },
}
export const workSteps=(category:string)=>workPlans[category]?.steps.map(label=>({id:crypto.randomUUID(),label,done:false}))||[]
export const blocksFor=(category:string):Block[]=>{
  const headings=workPlans[category]?.sections||frames[category]||frames.专题
  return headings.map(title=>({id:crypto.randomUUID(),title,text:'',links:[]}))
}
export type Hint={name:string;category:string;aliases:string[];materials:Material[]}
// Only classify, never generate company information. Unrecognized entities
// can be created with their own names/aliases, with no instrument prerequisite.
const vocabulary:Record<string,Record<string,string[]>>={
  公司:{Alphabet:['GOOGL','GOOG','Google','谷歌'],Microsoft:['MSFT','微软','Azure'],Amazon:['AMZN','亚马逊','AWS'],NVIDIA:['NVDA','英伟达'],Meta:['META','Meta Platforms','脸书'],Apple:['AAPL','苹果公司'],Oracle:['ORCL','甲骨文'],AMD:['超威半导体'],台积电:['TSMC','TSM'],Broadcom:['AVGO','博通'],OpenAI:['Open AI'],Anthropic:[],阿里巴巴:['阿里云','BABA'],腾讯:['腾讯控股','腾讯云'],华为:['昇腾','华为云'],字节跳动:['火山引擎'],Tesla:['TSLA','特斯拉']},
  行业:{'AI 基础设施':['人工智能基础设施','AI基础设施','算力基础设施'],'云计算':['云业务','公有云'],'半导体':['芯片行业']},
  产品:{'Google Cloud':['GCP','谷歌云'],'Azure':['微软云'],'AWS':['亚马逊云'],'Gemini':[],'Claude':[]},
  技术:{TPU:[],GPU:[],HBM:['高带宽内存'],光互连:['光模块'],'大语言模型':['LLM','语言大模型']},
}
export function mentions(name:string,folded:string){
  const word=normalize(name)
  if(!word||word.length<2)return false
  if(!/^[a-z0-9 ]+$/.test(word))return folded.includes(word)
  return new RegExp('(^|[^a-z0-9])'+word+'([^a-z0-9]|$)').test(folded)
}
function eligible(m:Material,prefs:Option){
  return m.role!=='test'&&(m.kind!=='thread'||prefs.conversations)&&m.recall!==false
}
export function hints(items:Entry[],materials:Material[],prefs:Option):Hint[]{
  if(!prefs.suggestions)return []
  const names=new Set(items.filter(i=>i.kind==='subject').flatMap(i=>[i.title,...i.tags]).map(normalize))
  const pool=materials.filter(m=>eligible(m,prefs)).map(m=>({m,title:normalize([m.title,m.tags?.join(' '),m.folder].join(' ')),text:normalize(m.preview)}))
  const result:Hint[]=[]
  for(const [category,rows] of Object.entries(vocabulary))for(const [name,aliases] of Object.entries(rows)){
    if(names.has(normalize(name))||prefs.hidden.includes(name))continue
    const words=[name,...aliases]
    const main=pool.filter(r=>words.some(w=>mentions(w,r.title)))
    const secondary=pool.filter(r=>!main.includes(r)&&words.some(w=>mentions(w,r.text)))
    if(main.length||secondary.length>1)result.push({name,aliases,category,materials:[...main,...secondary].map(r=>r.m)})
  }
  return result.sort((a,b)=>b.materials.length-a.materials.length)
}
export const relates=(r:Card,s:Card)=>s.kind==='subject'&&[s.title,...s.tags].some(w=>mentions(w,normalize([r.title,r.brief,r.tags.join(' ')].join(' '))))
export const subjectLinks=(card:Card,items:Entry[],enabled:boolean)=>{
  if(!enabled||card.kind==='subject')return []
  return items.filter(r=>inProject(r)&&relates(card,r)).map(r=>r.id)
}
export function matches(record:Entry,materials:Material[],prefs:Option){
  const direct=new Set(record.sources.map(stableKey))
  return materials.filter(m=>{
    if(direct.has(stableKey(m)))return true
    if(!prefs.auto||!eligible(m,prefs)||prefs.excluded.includes(record.id+'|'+stableKey(m)))return false
    const text=normalize([tagsOf(m),m.folder].join(' '))
    return [record.title,...record.tags].some(word=>mentions(word,text))
  })
}
// Keep explicit citations (including web pages) and directory suggestions distinct.
// A saved revision and a newer copy are both useful. Workspace links are counted
// as related work instead of being presented a second time as source material.
export function subjectEvidence(record:Entry,rows:Material[]){
  const seen=new Set<string>()
  function first(s:Entry['sources'][number]){
    const key=keyOf(s)
    if(s.kind==='entry'||seen.has(key))return false
    seen.add(key)
    return true
  }
  const fixed=record.sources.filter(first)
  const related=rows.filter(first)
  return {fixed,related,total:seen.size}
}
// Links belong to the record on which they were added. Directory views
// resolve both directions without a write to the opposite record.
export const connected=(a:Entry,b?:Entry)=>!!b&&a.id!==b.id&&(a.links.includes(b.id)||b.links.includes(a.id))
export function conflicts(items:Entry[]){
  const rows=items.filter(r=>inProject(r)&&r.kind==='claim'&&r.state!=='rejected')
  const pairs:{a:Entry;b:Entry}[]=[]
  for(const [n,a] of rows.entries())for(const b of rows.slice(n+1)){
    if(!a.links.some(k=>b.links.includes(k)))continue
    if((a.position==='support'&&b.position==='oppose'||a.position==='oppose'&&b.position==='support')&&
      (normalize(a.title)===normalize(b.title)||a.tags.some(t=>b.tags.includes(t))||a.links.some(k=>b.links.includes(k)&&items.some(x=>x.id===k&&x.kind==='work'))))
      pairs.push({a,b})
  }
  return pairs
}
// A single objection is useful even before anyone writes the opposing case.
// Keep a preserved objection separate from the current support/oppose pairs.
export function dissent(items:Entry[]){
  const pairs=conflicts(items)
  const inPair=new Set(pairs.flatMap(({a,b})=>[a.id,b.id]))
  const single=items.filter(r=>inProject(r)&&r.kind==='claim'&&!inPair.has(r.id)&&(
    r.category==='分歧'||r.state==='rejected'||r.position==='oppose'||r.position==='uncertain'))
  return {pairs,single}
}

export function checkWork(r:Entry,items:Entry[]):Start{
  const topics=items.filter(e=>inProject(e)&&e.kind==='subject'&&connected(e,r))
  const proof=r.forecast?.proof
  const question=r.forecast?.next_check||r.next_check
  return {kind:'work',values:{
    title:('核实 · '+r.title).slice(0,180),category:'日常跟踪',tags:r.tags,
    brief:question||'',links:[r.id,...topics.map(e=>e.id)],sources:[asSource(r),...proof?[proof]:[]],
    origin:r.origin==='replay'?'replay':r.origin==='assistant'?'assistant':'manual'
  }}
}

export function changes(items:Entry[],materials:Material[]){
  const lookup=new Map(materials.map(s=>[stableKey(s),s]))
  const heads=new Map(items.map(e=>[e.id,e]))
  return items.filter(inProject).flatMap(entry=>{
    // When an analyst has compared or replaced a chart we retain both
    // citations. An older citation alone no longer means the latest is missing.
    const pinned=new Set(entry.sources.map(keyOf))
    const pending=new Map<string,{entry:Entry;source:Entry['sources'][number];current:string}>()
    for(const s of entry.sources){
      const key=stableKey(s)
      if(!s.version)continue
      if(s.kind==='entry'){
        const latest=heads.get(s.id)
        if(!latest||latest.revision<=Number(s.version)||pinned.has(key+'/'+latest.revision))continue
        if(Number(pending.get(key)?.source.version||0)<Number(s.version))
          pending.set(key,{entry,source:s,current:latest.title+' · v'+s.version+' → v'+latest.revision})
      }else{
        const latest=lookup.get(key)
        if(latest?.version&&!pinned.has(keyOf(latest)))pending.set(key,{entry,source:s,current:latest.title+(latest.sequence?' · v'+latest.sequence:'')})
      }
    }
    return Array.from(pending.values())
  })
}
export const templateMenu=[
  {title:'一页纸研究笔记',sections:['结论与适用范围','最关键的两条证据','与上次的不同','风险与改判条件','下一步']},
  {title:'晨会材料',sections:['今天最重要的变化','影响到谁','对预期的影响','需要基金经理关注的问题']},
  {title:'财报点评',sections:['本期结果与预期差','分业务驱动因素','现金流与资本配置','模型调整及敏感性','下次指引与验证']},
  {title:'公司跟踪',sections:['商业模式','核心指标与同业','管理层表述','关键假设与分歧','下次跟踪']},
  {title:'行业专题',sections:['研究边界','产业链与竞争格局','供需及成本','重点公司对照','结论与反证']},
  {title:'调研纪要',sections:['会议与参与方','原话及出处','研究员理解','与既有判断的分歧','待回访问题']},
]
export function markdownFor(title:string,sections:string[],intro=''){
  return ['# '+title,intro,...sections.map(s=>'## '+s+'\n\n')].filter(Boolean).join('\n\n')
}
