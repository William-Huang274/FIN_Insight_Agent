import { uiText } from '../i18n/locale';
import { useRef, useState } from "react";
import { ChartNoAxesCombined, Library, Database } from "lucide-react";
import { ChevronRight, FolderPlus, Pin, Workflow, BookOpen, CircleUserRound, FileClock, Files, FolderOpen, House, Layers, MessageSquare, PanelLeftClose, PanelLeftOpen, Plus, Radio, Settings2, ShieldCheck, X } from "lucide-react";
import type { ProjectIndex } from "./workspaceProjects";
import {statusLabel} from './questionGroups';
import type { Session } from "../api/reportSessions";

export const taskViews = [
  { id: "graph", title: uiText("研究地图"), icon: Layers }, { id: "report", title: uiText("研究报告"), icon: BookOpen },
  { id: "sources", title: uiText("研究资料"), icon: Files }, { id: "revisions", title: uiText("修订记录"), icon: FileClock },
  { id: "conversation", title: uiText("追问与反馈"), icon: MessageSquare }, { id: "activity", title: uiText("运行与费用"), icon: Radio },
] as const;
export const pageTitles: Record<string, string> = { completed: uiText("已完成研究"), home: uiText("开始研究"), studio: uiText("研究配置"), all: uiText("全部研究"), inbox: uiText("待审阅"), new: uiText("新建研究"), preferences: uiText("外观与偏好"), review: uiText("审查意见"), ...Object.fromEntries(taskViews.map(v => [v.id, v.title])) };
export const isResearchComplete = (s: Session) => !["busy","error"].includes(s.status) && ["human_completed","human_reviewed_not_released"].includes(s.phase || "");
export const sessionStatus = (s: Session) => statusLabel(s,s.phase === "research_orientation_submitted" ? "预研究完成" : s.phase === "research_needs_attention" ? "研究受阻 · 待处理" : s.phase === "single_agent_unreviewed" ? "单 Agent 结果 · 未复核" : s.phase === "human_completed" ? `人工修改 ${s.human_edit_count || s.human_edits?.length || 0} 次 · 已完成` : s.phase === "human_reviewed_not_released" ? "已人工审阅" : "已保存");

export function WorkspaceNavigation({ sessions, id, page, collapsed, onCollapse, navigate, projects, onProjects, editingDisabled, onOpenProject }: { sessions: Session[]; id: string; page: string; collapsed: boolean; onCollapse: () => void; navigate: (page: string, id?: string) => void; projects: ProjectIndex; onProjects: (index: ProjectIndex) => Promise<boolean>; editingDisabled: boolean; onOpenProject: (id:string)=>void }) {
  const dataArea = ["library", "financial-data"].includes(page);
  const organize = useRef<HTMLDialogElement>(null);
  const [projectName, setProjectName] = useState("");
  const drawer = useRef<HTMLDialogElement>(null);
  const go = (view: string, thread?: string) => { if(['library','financial-data'].includes(view)){window.location.assign(`/workspace/assets?view=${view}`);return;} navigate(view, thread); drawer.current?.close(); };
  const content = (mobile = false) => <>
    <div className="fs-brand"><span className="fs-logo"><Layers size={21} /></span><strong>FinSight<small>RESEARCH WORKSPACE</small></strong>
      <button aria-label={mobile ? uiText("关闭导航") : collapsed ? uiText("展开侧边栏") : uiText("收起侧边栏")} onClick={() => mobile ? drawer.current?.close() : onCollapse()}>{mobile ? <X size={17} /> : collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}</button></div>
    <div className="fs-area-switch" aria-label={uiText("工作区域")}><button title={uiText("研究工作台")} aria-pressed={!dataArea} onClick={()=>go("home")}><Layers size={16}/><span>{uiText("研究工作台")}</span></button><button title={uiText("资产工作区")} aria-pressed={dataArea} onClick={()=>go("library")}><Database size={16}/><span>{uiText("资产工作区")}</span></button></div>
    {dataArea ? <><nav className="fs-global-nav" aria-label={uiText("资料与数据导航")}><button aria-current={page==="library"?"page":undefined} onClick={()=>go("library")}><BookOpen size={17}/><span>{uiText("公司资料库")}</span></button><button aria-current={page==="financial-data"?"page":undefined} onClick={()=>go("financial-data")}><Database size={17}/><span>{uiText("财务数据")}</span></button></nav><div className="fs-library-guide">{uiText("查阅公开资料与财务数据覆盖。研究问题、底稿和历史报告在研究工作台中。")}</div></> : <>
    <button className="fs-create" title={uiText("新建研究")} onClick={() => go("new")}><Plus size={17} /><span>{uiText("新建研究")}</span></button>
    <a className="fs-assistant-entry" href="/workspace/assistant"><MessageSquare size={17}/><span>{uiText("通用对话")}</span></a>
    <a className="fs-assistant-entry" href="/workspace/markets"><ChartNoAxesCombined size={17}/><span>{uiText("市场行情")}</span></a>
    <a className="fs-assistant-entry" href="/workspace/assets?view=library"><Library size={17}/><span>{uiText("知识库")}</span></a>
    <a className="fs-assistant-entry" href="/workspace/projects"><FolderOpen size={17}/><span>{uiText("所有项目")}</span></a>
    <a className="fs-assistant-entry" href="/workspace/assets?view=files"><Database size={17}/><span>{uiText("资料库")}</span></a>
    <nav aria-label={mobile ? uiText("移动工作区导航") : uiText("工作区导航")} className="fs-global-nav">{[
      { id: "home", title: "开始研究", icon: House }, { id: "studio", title: "研究配置", icon: Workflow }, { id: "completed", title: "已完成研究", icon: BookOpen }, { id: "all", title: "全部研究", icon: FolderOpen }, { id: "inbox", title: "待审阅", icon: ShieldCheck },
    ].map(item => <button title={item.title} aria-current={page === item.id ? "page" : undefined} key={item.id} onClick={() => go(item.id)}><item.icon size={17} /><span>{item.title}</span></button>)}</nav>
    <div className="fs-recent"><div className="fs-side-caption">{uiText("项目与研究") + " "}<button title={uiText("管理项目")} aria-label={uiText("管理项目")} onClick={() => { drawer.current?.close(); organize.current?.showModal(); }}><FolderPlus size={16} /></button></div>
      <nav aria-label={uiText("最近研究")}>
        {!!projects.pinned.length && <div className="fs-pinned"><span className="fs-side-caption">{uiText("置顶")}</span>{sessions.filter(s => projects.pinned.includes(s.thread_id)).map(s => <button key={s.thread_id} onClick={() => go("graph", s.thread_id)}><Pin size={13} />{s.title}</button>)}</div>}
        {[{id:"__completed",name:"已完成研究"}, ...projects.projects, {id:"",name:"进行中与待处理"}].map(project => {
          const items = sessions.filter(s => project.id === "__completed" ? isResearchComplete(s) : !isResearchComplete(s) && (projects.assignments[s.thread_id] || "") === project.id);
          if (!project.id && !items.length) return null;
          return <details className="fs-project" key={project.id} open><summary><ChevronRight size={13} /><FolderOpen size={16} /><span>{project.name}</span><small>{items.length}</small>{project.id && project.id !== '__completed' && <button aria-label={uiText("打开项目 {0}", project.name)} onClick={e=>{e.preventDefault();e.stopPropagation();drawer.current?.close();onOpenProject(project.id);}}>{uiText("资料")}</button>}</summary>
            {items.map(s => <div key={s.thread_id} className={s.thread_id === id ? "fs-task selected" : "fs-task"}>
              <button className="fs-task-link" title={s.title} onClick={() => go("graph", s.thread_id)}><FileClock size={15} /><span><span className="fs-task-title">{s.title || uiText("未命名研究")}</span><small>{sessionStatus(s)} · {s.thread_id.slice(-6)}</small></span></button>
              {s.thread_id === id && !["home","all","completed","inbox","preferences","studio","new"].includes(page) && <div className="fs-subnav">{taskViews.map(v => <button key={v.id} aria-current={page === v.id ? "page" : undefined} onClick={() => go(v.id, id)}><v.icon size={15} />{v.title}</button>)}</div>}
            </div>)}{!items.length && <p className="fs-project-empty">{uiText("在管理项目中添加研究")}</p>}
          </details>;
        })}
        {!sessions.length && <p>{uiText("尚无已保存研究")}</p>}
      </nav>
    </div>
    </>}
    <div className="fs-sidebar-footer"><button title={uiText("外观与偏好")} onClick={() => go("preferences")}><Settings2 size={17} /><span>{uiText("外观与偏好")}</span></button><div title={uiText("本地个人工作区")}><CircleUserRound size={25} /><span>{uiText("个人工作区")}<small>{uiText("本地环境 · FIN 0.1.3")}</small></span></div></div>
  </>;
  return <><aside className={`fs-sidebar ${collapsed ? "is-collapsed" : ""}`}>{content()}</aside>
    <button className="fs-mobile-nav" aria-label={uiText("打开导航")} onClick={() => drawer.current?.showModal()}><PanelLeftOpen size={18} /></button>
    <dialog ref={drawer} className="fs-nav-dialog">{content(true)}</dialog>
    <dialog ref={organize} className="fs-organize-dialog" aria-label={uiText("管理项目")}>
      <header><div><h2>{uiText("整理你的研究")}</h2><p>{uiText("项目 → 研究任务 → 报告、追问与修订。项目、归类与置顶保存在当前工作台服务。")}</p></div><button aria-label={uiText("关闭项目管理")} onClick={() => organize.current?.close()}><X size={19} /></button></header>
      <fieldset disabled={editingDisabled}><form onSubmit={e => { e.preventDefault(); const name = projectName.trim(); if (!name || projects.projects.some(p => p.name === name)) return; void onProjects({...projects, projects:[...projects.projects,{id:crypto.randomUUID(),name}]}).then(saved=>{if(saved)setProjectName("");}); }}>
        <input aria-label={uiText("新项目名称")} maxLength={60} value={projectName} onChange={e => setProjectName(e.target.value)} placeholder={uiText("如：AI 基础设施、消费行业…")} /><button disabled={!projectName.trim() || projects.projects.some(p => p.name === projectName.trim())}><FolderPlus size={16} />{uiText("创建项目")}</button>
      </form>
      <div className="fs-organize-list">{sessions.map(s => <div key={s.thread_id}><span>{s.title || uiText("未命名研究")}<small>{s.thread_id.slice(-6)}</small></span>
        <select aria-label={uiText("归类 {0}", s.title)} value={projects.assignments[s.thread_id] || ""} onChange={e => onProjects({...projects,assignments:{...projects.assignments,[s.thread_id]:e.target.value}})}><option value="">{uiText("未归类研究")}</option>{projects.projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
        <button aria-label={uiText("置顶 {0}", s.title)} aria-pressed={projects.pinned.includes(s.thread_id)} onClick={() => onProjects({...projects,pinned:projects.pinned.includes(s.thread_id) ? projects.pinned.filter(p => p !== s.thread_id) : [...projects.pinned,s.thread_id]})}><Pin size={16} /></button>
      </div>)}</div></fieldset>
    </dialog></>;
}
