export type Language = 'zh-CN' | 'en'
export const preference = 'finsight.ui.language'

function supported(tag?: string | null): Language | undefined {
  if (/^zh(?:-|$)/i.test(tag || '')) return 'zh-CN'
  if (/^en(?:-|$)/i.test(tag || '')) return 'en'
}

export function chooseLanguage(link: string | null, saved: string | null, browser: readonly string[]): Language {
  return supported(link) ?? supported(saved) ?? browser.map(supported).find(Boolean) ?? 'zh-CN'
}

function currentLanguage(): Language {
  if (typeof window === 'undefined') return 'zh-CN'
  const link = new URL(window.location.href).searchParams.get('lang')
  let saved: string | null = null
  try {
    saved = localStorage.getItem(preference)
    // Persist on arrival only. Cancelling a navigation with an unsaved draft
    // must not silently change the preferred language for the next visit.
    const requested = supported(link)
    if (requested && window.top === window) localStorage.setItem(preference, requested)
  } catch { /* Private browsing can disable storage. Keep the URL usable. */ }
  return chooseLanguage(link, saved, navigator.languages || [navigator.language])
}

export const language = currentLanguage()
export const english = language === 'en'
export const displayLocale = english ? 'en-US' : 'zh-CN'

let messages: Record<string,string> = {}

export async function prepareLanguage() {
  document.documentElement.lang = language
  if (english) messages = (await import('./en.json')).default
}

// Application-owned UI literals only. Never pass user text, generated
// research, spreadsheet contents, provider messages or identifiers here.
export function uiText(source: string, ...values: unknown[]) {
  const text = english && Object.hasOwn(messages, source) ? messages[source] : source
  return values.length ? text.replace(/\{(\d+)\}/g, (_, index) => String(values[Number(index)])) : text
}
