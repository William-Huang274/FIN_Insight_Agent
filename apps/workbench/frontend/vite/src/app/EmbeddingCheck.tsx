import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react';
import {businessRequest} from '../api/businessResearch';

export type ProfileDiagnostics={
  measurement?:{dimensions:number;checked:string;reported_model?:string;version?:string;route:string};
  health?:{state:string;reason:string;guidance:string;baseline_model?:string;previous_dimensions?:number;comparison:string};
};
type Release={release_id:string;model:string;dimensions:number;published_at:string;resource_ids:string[]};

export const reindex='如果资料库采用新的向量模型，请从原文另建索引，抽查相同问题的召回和引用后再切换。原文件、研究底稿和旧索引都要保留，验证失败时继续用旧版。';

export function EmbeddingCheck({item,project}:{item:ProfileDiagnostics&{model:string};project?:string}){
  const [rows,set]=useState<Release[]>(),[chosen,choose]=useState(''),[error,fail]=useState(false);
  useEffect(()=>{
    let current=true;
    set(undefined);choose('');fail(false);
    if(project)void businessRequest<{items:Release[]}>('workspaces/projects/'+encodeURIComponent(project)+'/retrieval-releases')
      .then(d=>{if(current)set(d.items.filter(r=>r.release_id&&r.model&&Number.isInteger(r.dimensions)))})
      .catch(()=>{if(current)fail(true)});
    return ()=>{current=false};
  },[project]);
  const reference=rows?.find(r=>r.release_id===chosen)??rows?.[0];
  const {measurement:m,health:h}=item;
  return <section className="cn-health" aria-label={uiText("向量兼容性")}>
    <h3>{uiText("向量兼容性") + " "}<span>{m?m.dimensions+(" " + uiText("维 · 实测")):uiText("尚未实测")}</span></h3>
    {m&&<small>{m.reported_model||item.model}{m.version?' · '+m.version:''} · {m.route==='proxy'?uiText("代理"):uiText("直连")} · {new Date(m.checked).toLocaleString()}</small>}
    {h?.baseline_model&&<small>{uiText("对照")}{h.comparison==='preferred'?uiText("首选连接"):uiText("上次配置")} · {h.baseline_model} · {h.previous_dimensions?h.previous_dimensions+(" " + uiText("维")):uiText("维度未知")}</small>}
    {h&&<p data-risk={h.state}>{h.reason} {h.guidance}</p>}
    {reference?<div className="cn-reference">
      <label>{uiText("资助项目已发布的索引")}<select value={reference.release_id} onChange={e=>choose(e.target.value)}>
        {rows?.map(r=><option key={r.release_id} value={r.release_id}>{r.model} · {r.dimensions}{" " + uiText("维 ·") + " "}{r.published_at.slice(0,10)} · {r.release_id.slice(0,8)}</option>)}
      </select></label>
      <small>{uiText("比较所选版本，未指定时展示最近发布的一版。此选择不会改变研究任务。")}</small>
      <p>{m&&m.dimensions!==reference.dimensions?uiText("维度不一致，不能直接查询此索引。"):
        (m?.reported_model||item.model)!==reference.model?uiText("模型标识不同，即便同维也应先另建索引。"):
        m?uiText("名称与维度一致，仍需核对原索引使用的版本、输入处理和相似度算法。"):uiText("请先实测维度，不可仅凭名称判断兼容。")}</p>
    </div>:<small>{!project?uiText("未选择资助项目。"):error?uiText("无权读取或暂时无法核对项目索引。"):rows?uiText("当前项目没有可见的发布记录。"):uiText("正在核对项目索引…")}{" " + uiText("个人首选不会替换项目索引。")}</small>}
    <details><summary>{uiText("为什么同维度也要检查？")}</summary><p>{uiText("不同模型可能把一句话映射到不同的坐标。维度相同只代表向量长度一样，混用后可能仍能返回结果，排序却不可靠。")}{reindex}</p>
      <p>{uiText("也可以在普通对话里问「我的向量模型换了，旧索引还能用吗？」助手只能查看本人保存的模型标识、检测维度和兼容性结论，不会读取密钥或自动重建。")}</p>
    </details>
  </section>
}
