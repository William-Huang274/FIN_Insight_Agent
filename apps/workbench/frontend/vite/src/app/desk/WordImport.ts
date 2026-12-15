import { uiText } from '../../i18n/locale';
import mammoth from 'mammoth';
import { unzipSync, zipSync } from 'fflate';
import { cleanHTML } from './DocumentModel';
import { imageData } from './PublishingContent';

// Parse a bounded, local copy. Mammoth must not follow external relationships or
// use document-defined mappings to choose arbitrary output elements.
function localWordPackage(bytes: Uint8Array): ArrayBuffer {
  let count = 0, total = 0;
  const parts = unzipSync(bytes, {filter: entry => {
    const name = entry.name;
    total += entry.originalSize;
    if (++count > 1600 || total > 40 * 1024 * 1024 || entry.originalSize > 12 * 1024 * 1024) {
      throw new Error(uiText("解包后内容过大，请拆分文稿再导入。"));
    }
    if (/vbaProject\.bin$/i.test(name)) throw new Error(uiText("为保护项目资料，请先将含宏文件另存为普通 DOCX。"));
    if (name.includes('..') || name.includes('\\') || name.endsWith('/')) return false;
    return name === '[Content_Types].xml' || name === '_rels/.rels' ||
      /^word\/(?:_rels\/[^/]+\.rels|[^/]+\.xml|media\/[^/]+)$/i.test(name);
  }});
  if (!parts['word/document.xml'] || !parts['[Content_Types].xml']) throw new Error(uiText("没有找到 DOCX 正文。"));
  return zipSync(parts, {level: 0}).slice().buffer;
}

export async function importWord(file: File) {
  if (file.size > 12 * 1024 * 1024) throw new Error(uiText("DOCX 文件最大 12 MiB，请先精简或拆分。"));
  let bytes: ArrayBuffer;
  try {
    bytes = localWordPackage(new Uint8Array(await file.arrayBuffer()));
  } catch (e) {
    if (e instanceof Error && /[\u4e00-\u9fff]/.test(e.message)) throw e;
    throw new Error(uiText("无法读取该文件，请确认选择的是普通、未加密的 DOCX。"));
  }
  let imageBytes = 0, omitted = 0;
  const result = await mammoth.convertToHtml({arrayBuffer: bytes}, {
    externalFileAccess: false,
    includeEmbeddedStyleMap: false,
    ignoreEmptyParagraphs: false,
    styleMap: [
      "p[style-name='标题 1'] => h1:fresh", "p[style-name='标题 2'] => h2:fresh",
      "p[style-name='标题 3'] => h3:fresh", "p[style-name='Title'] => h1:fresh",
      "p[style-name='Quote'] => blockquote > p:fresh", 'u => u', 'strike => s',
    ],
    convertImage: mammoth.images.imgElement(async image => {
      if (['image/png', 'image/jpeg'].includes(image.contentType) && imageBytes < 15 * 1024 * 1024) {
        try {
          const src = imageData('data:' + image.contentType + ';base64,' + await image.readAsBase64String());
          imageBytes += src.length;
          if (src && imageBytes < 15 * 1024 * 1024) return {src};
        } catch { /* An external or missing part cannot be copied. */ }
      }
      omitted++;
      return {src: ''};
    })
  });
  if (imageBytes >= 15 * 1024 * 1024) throw new Error(uiText("内嵌图片超过保存限制，请压缩图片后再导入。"));
  if (result.messages.some(m => m.type === 'error')) throw new Error(uiText("DOCX 中有无法读取的内容，请检查原文件后再试。"));
  const html = cleanHTML(result.value);
  return {html, omitted, warnings: result.messages.length};
}
