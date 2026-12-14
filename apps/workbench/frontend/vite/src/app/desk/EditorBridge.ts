// Shared contract between the project workspace and lazily loaded editors.
export type TableSource={title:string; url?:string; period?:string; unit?:string; ref?:string};
export type TableSeed={title:string;sheetId?:string;originId?:string;originRevision?:number;sourceRange?:string; rows:(string|number|null)[][]; sources?:TableSource[]; sourceCells?:Record<string,TableSource>};
export type Figure={title:string; png:string; source?:string; originId?:string; originRevision?:number; sheetId?:string; plotId?:string; galleryId?:string; galleryRevision?:number};
export type Content=Record<string,unknown>;
export type Selection={label:string; text:string; apply?:(replacement:string)=>void};
export type EditorProps={
  project:string; id:string; title:string; data:Content; readOnly?:boolean;
  onChange:(data:Content)=>void;
  onSelection:(s:Selection|null)=>void;
  onAsk:(s:Selection)=>void;
  onNotify:(message:string)=>void;
  onFigure:(image:Figure)=>void|Promise<void>;
  figures:Figure[];
  tables:TableSeed[];
};
