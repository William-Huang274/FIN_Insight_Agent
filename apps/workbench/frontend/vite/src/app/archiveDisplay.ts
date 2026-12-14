// Old exports are immutable files. Keep their full filenames for search and downloads.
export const archiveLabel=(title:string)=>title.match(/^【(历史交付|历史稿|试跑|历史题目|原版文件)】/)?.[1];

export function archiveTitle(title:string){
  if(!archiveLabel(title))return title;
  return title.replace(/^【[^】]+】/,'').replace(/(?: · (?:\d{8} · )?[a-f0-9]{7})?\.(?:md|pdf|docx)$/,'');
}

export function archiveRank(title:string){
  return ({历史交付:1,原版文件:2,历史稿:3,试跑:4,历史题目:5} as Record<string,number>)[archiveLabel(title)||'']||0;
}

export function archiveVersion(title:string){
  const match=title.match(/ · (?:(\d{8}) · )?([a-f0-9]{7})\.(?:md|pdf|docx)$/);
  return match?[match[1],match[2]].filter(Boolean).join(' · '):'';
}
