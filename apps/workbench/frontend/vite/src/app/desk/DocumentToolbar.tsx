import { uiText } from '../../i18n/locale';
import React from 'react';
import type { Editor } from '@tiptap/core';
import {
  AlignCenter, AlignJustify, AlignLeft, AlignRight, Bold, Columns3, Eraser, Highlighter, Italic,
  List, ListOrdered, Merge, Quote, Rows3, Split, Strikethrough, Trash2, Underline,
} from 'lucide-react';
import { fonts, hexColor, sizes } from './DocumentModel';
import { Tool } from './PublishingTools';

export function FormatBar({editor}: {editor: Editor}) {
  const style = editor.getAttributes('textStyle');
  const heading = editor.getAttributes('heading').level;
  const color = hexColor(style.color) || '#192f49';
  const size = style.fontSize ?? '';
  const block = editor.isActive('codeBlock') ? 'code' : heading ? String(heading) : '0';
  return <div className="fp-bar fp-format" role="toolbar" aria-label={uiText("字体和段落")}>
    <div className="fp-group">
      <select aria-label={uiText("段落样式")} title={uiText("段落样式")} value={block} onChange={e => {
        const value = e.target.value;
        if (value === 'code') editor.chain().focus().setCodeBlock().run();
        else if (value === '0') editor.chain().focus().setParagraph().run();
        else editor.chain().focus().setHeading({level: Number(value) as 1 | 2 | 3 | 4 | 5 | 6}).run();
      }}>
        <option value="0">{uiText("正文")}</option>
        {[1, 2, 3, 4, 5, 6].map(n => <option value={n} key={n}>{uiText("标题") + " "}{n}</option>)}
        <option value="code">{uiText("代码")}</option>
      </select>
      <select aria-label={uiText("字体")} title={uiText("字体")} value={style.fontFamily ?? ''} onChange={e => {
        if (e.target.value) editor.chain().focus().setFontFamily(e.target.value).run();
        else editor.chain().focus().unsetFontFamily().run();
      }}>
        <option value="">{uiText("默认字体")}</option>
        {fonts.map(font => <option key={font} value={font} style={{fontFamily: font}}>{uiText(font)}</option>)}
      </select>
      <select aria-label={uiText("字号")} title={uiText("字号（磅）")} value={size} onChange={e => {
        if (e.target.value) editor.chain().focus().setFontSize(e.target.value).run();
        else editor.chain().focus().unsetFontSize().run();
      }}>
        <option value="">{uiText("字号")}</option>
        {size && !sizes.some(n => n + 'pt' === size) && <option value={size}>{size}</option>}
        {sizes.map(n => <option key={n} value={n + 'pt'}>{n}</option>)}
      </select>
    </div>
    <div className="fp-group">
      <Tool label={uiText("加粗")} shortcut="Ctrl+B" icon={Bold} active={editor.isActive('bold')} action={() => editor.chain().focus().toggleBold().run()}/>
      <Tool label={uiText("斜体")} shortcut="Ctrl+I" icon={Italic} active={editor.isActive('italic')} action={() => editor.chain().focus().toggleItalic().run()}/>
      <Tool label={uiText("下划线")} shortcut="Ctrl+U" icon={Underline} active={editor.isActive('underline')} action={() => editor.chain().focus().toggleUnderline().run()}/>
      <Tool label={uiText("删除线")} icon={Strikethrough} active={editor.isActive('strike')} action={() => editor.chain().focus().toggleStrike().run()}/>
      <label className="fp-color" title={uiText("文字颜色")} style={{borderBottomColor: color}}>A
        <input type="color" aria-label={uiText("文字颜色")} value={color} onChange={e => editor.chain().setColor(e.target.value).run()}/>
      </label>
      <Tool label={uiText("高亮")} icon={Highlighter} active={editor.isActive('highlight')} action={() => editor.chain().focus().toggleHighlight().run()}/>
      <Tool label={uiText("清除字符格式")} icon={Eraser} action={() => editor.chain().focus().unsetAllMarks().run()}/>
    </div>
    <div className="fp-group">
      {([
        ['left', uiText("左对齐"), AlignLeft], ['center', uiText("居中"), AlignCenter],
        ['right', uiText("右对齐"), AlignRight], ['justify', uiText("两端对齐"), AlignJustify]
      ] as const).map(([mode, label, icon]) =>
        <Tool key={mode} icon={icon} label={label} active={editor.isActive({textAlign: mode})}
          action={() => editor.chain().focus().setTextAlign(mode).run()}/>)}
    </div>
    <div className="fp-group">
      <Tool label={uiText("项目符号")} icon={List} active={editor.isActive('bulletList')} action={() => editor.chain().focus().toggleBulletList().run()}/>
      <Tool label={uiText("编号列表")} icon={ListOrdered} active={editor.isActive('orderedList')} action={() => editor.chain().focus().toggleOrderedList().run()}/>
      <Tool label={uiText("引文段落")} icon={Quote} active={editor.isActive('blockquote')} action={() => editor.chain().focus().toggleBlockquote().run()}/>
    </div>
  </div>;
}

export function TableBar({editor}: {editor: Editor}) {
  const can = editor.can();
  return <div className="fp-bar fp-tablebar" role="toolbar" aria-label={uiText("表格工具")}>
    <Tool label={uiText("下方插入行")} caption={uiText("加行")} icon={Rows3} action={() => editor.chain().focus().addRowAfter().run()}/>
    <Tool label={uiText("右侧插入列")} caption={uiText("加列")} icon={Columns3} action={() => editor.chain().focus().addColumnAfter().run()}/>
    <Tool label={uiText("切换表头行")} caption={uiText("表头")} icon={Rows3} action={() => editor.chain().focus().toggleHeaderRow().run()}/>
    <Tool label={uiText("合并单元格")} caption={uiText("合并")} icon={Merge} disabled={!can.mergeCells()} action={() => editor.chain().focus().mergeCells().run()}/>
    <Tool label={uiText("拆分单元格")} caption={uiText("拆分")} icon={Split} disabled={!can.splitCell()} action={() => editor.chain().focus().splitCell().run()}/>
    <div className="fp-spacer"/>
    <button type="button" className="fp-button" onClick={() => editor.chain().focus().deleteRow().run()}>{uiText("删行")}</button>
    <button type="button" className="fp-button" onClick={() => editor.chain().focus().deleteColumn().run()}>{uiText("删列")}</button>
    <Tool label={uiText("删除表格")} caption={uiText("删表")} icon={Trash2} action={() => editor.chain().focus().deleteTable().run()}/>
  </div>;
}

export function PictureBar({editor, replace}: {editor: Editor; replace?: () => void}) {
  const image = editor.getAttributes('image');
  // Attribute edits replace the inline node. Keep its selection and the
  // toolbar alive while users type a description or change the width.
  const setImage = (attrs: Record<string, string | number | null>) => {
    const {from} = editor.state.selection;
    editor.chain().updateAttributes('image', attrs).setNodeSelection(from).run();
  };
  return <div className="fp-bar fp-tablebar" role="toolbar" aria-label={uiText("图片工具")}>
    <label>{uiText("图片说明") + " "}<input aria-label={uiText("图片说明")} value={image.alt ?? ''} onChange={e =>
      setImage({alt: e.target.value})}/></label>
    <select aria-label={uiText("图片宽度")} value={image.width ?? ''} onChange={e =>
      setImage({width: Number(e.target.value) || null, height: null})}>
      <option value="">{uiText("原始大小")}</option>
      <option value="240">{uiText("小图")}</option>
      <option value="420">{uiText("中图")}</option>
      <option value="620">{uiText("通栏")}</option>
    </select>
    <span className="fp-spacer"/>
    {replace && <button className="fp-button" type="button" onMouseDown={e => e.preventDefault()}
      onClick={replace}>{uiText("替换图表与出处")}</button>}
    <Tool label={uiText("删除图片")} caption={uiText("删除图片")} icon={Trash2} action={() => editor.chain().focus().deleteSelection().run()}/>
  </div>;
}
