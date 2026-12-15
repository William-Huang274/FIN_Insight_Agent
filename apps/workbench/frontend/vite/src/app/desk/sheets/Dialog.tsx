import { uiText } from '../../../i18n/locale';
import React, { useEffect, useRef } from "react";
import { X } from "lucide-react";

export function Dialog({ title, close, children, className = "" }: {
  title: string; close: () => void; children: React.ReactNode; className?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return <dialog className={"fsx-dialog " + className} aria-label={title} ref={ref}
    onCancel={e => { e.preventDefault(); close(); }} onClick={e => { if (e.target === e.currentTarget) close(); }}>
    <section>
      <div className="fsx-heading"><strong>{title}</strong>
        <button type="button" aria-label={uiText("关闭")} onClick={close}><X size={17} /></button>
      </div>
      {children}
    </section>
  </dialog>;
}

export function errorText(reason: unknown) {
  return reason instanceof Error ? reason.message : uiText("操作未完成，请核对输入后重试");
}

export function download(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob), anchor = document.createElement("a");
  anchor.download = name.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "-");
  anchor.href = url;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
