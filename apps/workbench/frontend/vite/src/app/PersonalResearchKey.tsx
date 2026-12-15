import { uiText } from '../i18n/locale';
import {useModelAccess} from './ModelAccessContext';
import { useState } from "react";
import type { ResearchConfiguration } from "../api/reportSessions";

export function PersonalResearchKey({ configuration, onChange }: {
  configuration: Pick<ResearchConfiguration, "personal_keys_enabled" | "personal_key_required" | "personal_key_configured">;
  onChange: (configured: boolean) => void;
}) {
  const {invalidate}=useModelAccess();
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!configuration.personal_keys_enabled) {
    return configuration.personal_key_required ? <p role="alert">{uiText("请联系管理员启用个人模型密钥存储后启动研究。")}</p> : null;
  }

  async function update(remove: boolean) {
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/v1/personal-research-key", {
        method: remove ? "DELETE" : "PUT",
        credentials: "same-origin", redirect: "error", cache: "no-store",
        headers: { "X-Workbench-Request": "1", "Content-Type": "text/plain" },
        body: remove ? undefined : key,
      });
      if (!response.ok) throw Error(uiText("无法更新个人模型密钥。请检查登录状态和密钥格式。"));
      invalidate();onChange(!remove);
    } catch {
      setError(uiText("无法更新个人模型密钥。请检查登录状态和密钥格式。"));
    } finally {
      setKey("");
      setBusy(false);
    }
  }

  return <fieldset className="fs-execution-picker" disabled={busy}><legend>{uiText("个人模型密钥")}</legend>
    <p>{uiText("推荐使用自己的 DeepSeek 官方 API Key。模型费用计入该密钥的账户。")}</p>
    <label>DeepSeek API Key <input type="password" autoComplete="off" spellCheck={false} value={key}
      maxLength={512} onChange={event => setKey(event.target.value)} /></label>
    <label>{uiText("或从本机导入单行密钥文件")}<input type="file" accept=".txt" aria-label={uiText("选择密钥文件")} disabled={busy} onChange={async event=>{
        const file=event.currentTarget.files?.[0];
        event.currentTarget.value='';
        if(!file)return;
        setBusy(true);setKey('');setError('');
        try{
          if(file.size>516)throw Error();
          const secret=(await file.text()).trim();
          if(!/^[!-~]{10,512}$/.test(secret))throw Error();
          setKey(secret);
        }catch{setError(uiText("请选择只包含一行密钥的文本文件。"))}
        finally{setBusy(false)}
      }}/>
    </label>
    <button type="button" disabled={busy||!key} onClick={() => update(false)}>{uiText("保存密钥")}</button>
    {configuration.personal_key_configured && <><span role="status">{uiText("已配置个人密钥")}</span>
      <button type="button" onClick={() => update(true)}>{uiText("移除密钥")}</button></>}
    {error && <p role="alert">{error}</p>}
  </fieldset>;
}
