import { english, uiText } from '../i18n/locale';
import {useState} from 'react';
import {ArrowRight, Check, FileSpreadsheet, KeyRound} from 'lucide-react';
import {PersonalResearchKey} from './PersonalResearchKey';
import type {ResearchConfiguration} from '../api/reportSessions';
import './research-start.css';

export function ExampleSetup({config,ready,empty,create}:{
  config:ResearchConfiguration|null;ready:boolean;empty:boolean;create:(data:object)=>Promise<void>
}){
  const [message,report]=useState('');
  const [loading,setLoading]=useState(false);
  const [bound,bind]=useState<boolean>();
  const configured=bound??!!config?.personal_key_configured;
  const native=!!config?.fresh_research_enabled;
  async function start(){
    setLoading(true);report('');
    try {
      const response=await fetch('/assets/amazon-cash-v1.json');
      if(!response.ok||!response.headers.get('content-type')?.includes('json'))throw Error(uiText("当前部署缺少示例，请按安装指南重新构建工作台。"));
      const data=await response.json();
      if(data.format!=='finsight.sheet.v1'||!data.sheets?.length)throw Error(uiText("示例格式无法识别。"));
      await create(data);
    }catch(e){report((e as Error).message)}
    finally{setLoading(false)}
  }
  return <details className="rs-start" open={empty||undefined}>
    <summary>{uiText("开始研究 · 示例和运行设置")}</summary>
    <div className="rs-start-grid">
      <section>
        <small><FileSpreadsheet size={16}/> AMAZON · 2025 Q1 — 2026 Q3</small>
        <h2>{uiText("平均误差变小，最差一季呢？")}</h2>
        <p>{uiText("用 13 季公开现金流数据，比较两组公式。查看第 16–19 行，再回到最后一季找出风险最大的改动。")}</p>
        <button type="button" className="pw-primary" disabled={loading||!ready} onClick={start}>{loading?uiText("准备工作簿…"):uiText("打开 Amazon 示例")} <ArrowRight size={15}/></button>
        <p>{uiText("创建独立项目和可编辑副本，不调用模型。再次打开沿用已保存版本。")}</p>
        {message&&<p role="alert">{message}</p>}
      </section>
      <section>
        <small><KeyRound size={16}/>{" " + uiText("研究服务")}</small>
        <h2>{!config?uiText("检查当前部署"):native?uiText("原生研究已启用"):uiText("当前为基础工作台")}</h2>
        <p><Check size={14}/>{" " + uiText("可编辑表格、底稿，查看公式和离线复算。")}</p>
        {native&&config?<><p>{configured?uiText("已绑定个人密钥。"):uiText("使用个人密钥运行 Agent，费用由服务商收取。")}{" " + uiText("打开项目后选择新建会话，勾选允许检索项目工作簿。")}</p>
          <details open={!configured}><summary>{uiText("配置个人 API")}</summary><PersonalResearchKey configuration={{...config,personal_key_configured:configured}} onChange={bind}/></details></>
          :<p>{uiText("运行 Agent 还需要原生研究服务和模型 API。请按安装指南设置 LangSmith 凭据并启动服务，完成后重新打开本页。")}</p>}
        <p>{uiText("组织共享、完整数据库和向量索引需另外部署或接入数据。")}</p>
        <a href={'https://github.com/William-Huang274/FIN_Insight_Agent/blob/main/docs/public/quickstart.'+(english?'en':'zh-CN')+'.md'} target="_blank" rel="noreferrer">{uiText("查看安装与配置说明 ↗")}</a>
      </section>
    </div>
  </details>
}
