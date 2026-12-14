// Persisted citations retain their source identity. Local upload links are
// resolved at display time through the current workbench's authenticated BFF.
const attachmentPath = /^\/api\/v1\/research-sessions\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\/attachments\/UPLOAD(?:::|%3A%3A)[0-9a-f]{32}$/i;

export function sourceUrl(value?: string): string | undefined {
  if (!value) return undefined;
  if (attachmentPath.test(value)) return value;
  try {
    const url = new URL(value);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return undefined;
    if (["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)
      && attachmentPath.test(url.pathname) && !url.search && !url.hash) return url.pathname;
    return url.href;
  } catch { return undefined; }
}

export function sourceHost(value?:string):string {
  const url=sourceUrl(value);
  return !url?'已保存原文':url.startsWith('/')?'本地资料':new URL(url).hostname;
}

// Only for publisher links supplied by the evidence service. A saved citation
// or user attachment is not an instruction to open an external address.
export function publisherUrl(value?:string|null):URL|undefined{
  if(typeof value!=='string'||!/^https:\/\/[^/?#@]+(?:[/?#]|$)/i.test(value)||/[\s\\\u0000-\u001f\u007f]/.test(value))return;
  try{
    const url=new URL(value),host=url.hostname.replace(/\.$/,'');
    if(url.protocol!=='https:'||url.username||url.password||url.port||
      !/^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*$/i.test(host)||
      /\.(localhost|local|internal|lan|home|arpa)$/i.test(host)||url.origin===location.origin)return;
    const target=decodeURIComponent(url.search+url.hash);
    if(/(?:^|[?&#;])(?:[\w.-]*[_-])?(?:token|key|apikey|password|secret|signature|sig|credential|authorization|session|sessionid|code|jwt)=/i.test(target))return;
    return url;
  }catch{return;}
}
