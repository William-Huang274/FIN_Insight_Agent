import { uiText } from '../i18n/locale';
import {submissionFetch} from './submissionFetch';
export async function conversationRequest<T>(path: string, body?: unknown): Promise<T> {
  const response = await submissionFetch(`/api/v1/conversations${path}`, { method: body === undefined ? "GET" : "POST", headers: {"Content-Type":"application/json","X-Workbench-Request":"1"}, ...(body === undefined ? {} : {body:JSON.stringify(body)}) });
  const result = await response.json();
  if (!response.ok) {
    const unavailable = "运行服务暂不可用或请求结果未确定；请刷新会话确认。不会自动重发付费请求。";
    const message = result.detail === unavailable ? uiText(unavailable)
      : typeof result.detail === "string" ? result.detail : uiText("请求未完成 ({0})", response.status);
    throw Object.assign(new Error(message),{status:response.status});
  }
  return result;
}

export async function uploadConversation(thread:string,file:File){
  const response=await fetch('/api/v1/conversations/'+encodeURIComponent(thread)+'/attachments',{
    method:'POST',headers:{'X-Workbench-Request':'1','X-Filename':encodeURIComponent(file.name)},body:file,
  });
  const result=await response.json();
  if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:uiText("资料上传失败"));
}
