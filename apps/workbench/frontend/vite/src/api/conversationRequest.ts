import {submissionFetch} from './submissionFetch';
export async function conversationRequest<T>(path: string, body?: unknown): Promise<T> {
  const response = await submissionFetch(`/api/v1/conversations${path}`, { method: body === undefined ? "GET" : "POST", headers: {"Content-Type":"application/json","X-Workbench-Request":"1"}, ...(body === undefined ? {} : {body:JSON.stringify(body)}) });
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(typeof result.detail === "string" ? result.detail : `请求未完成 (${response.status})`),{status:response.status});
  return result;
}

export async function uploadConversation(thread:string,file:File){
  const response=await fetch('/api/v1/conversations/'+encodeURIComponent(thread)+'/attachments',{
    method:'POST',headers:{'X-Workbench-Request':'1','X-Filename':encodeURIComponent(file.name)},body:file,
  });
  const result=await response.json();
  if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'资料上传失败');
}
