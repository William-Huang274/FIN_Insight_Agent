import type { TableSource } from "../EditorBridge";

export type Format = {
  number?: "general" | "number" | "percent" | "accounting" | "text";
  decimals?: number;
  bold?: boolean;
  italic?: boolean;
  color?: string;
  fill?: string;
  align?: "left" | "right" | "center";
};

export type Cell = {
  raw: string;
  kind: "input" | "formula" | "source" | "import" | "ai";
  format?: Format;
  // Never treat text beginning with "=" in a source or an imported text cell as executable.
  literal?: boolean;
  source?: TableSource;
  original?: string | number | null;
  sourceAddress?: string;
  note?: string;
};

export type ChartKind = "bar" | "line" | "area" | "scatter";
export type SeriesStyle = {
  name?: string;
  color?: string;
  type?: ChartKind;
  axis?: "left" | "right";
  hidden?: boolean;
};

export type Plot = {
  id: string;
  title: string;
  range: string;
  type: ChartKind | "mixed";
  layout: "columns" | "rows";
  headers: boolean;
  categories: boolean;
  legend: boolean;
  labels: boolean;
  xTitle?: string;
  leftTitle?: string;
  rightTitle?: string;
  series: Record<number, SeriesStyle>;
};

export type Assumption = { cell: string; value: string };
export type Scenario = { id: string; name: string; inputs: Assumption[]; outputs: string[]; step?: string; savedAt?: string };
export type Worksheet = {
  id: string;
  name: string;
  rows: number;
  cols: number;
  cells: Record<string, Cell>;
  widths: Record<number, number>;
  heights: Record<number, number>;
  freezeRows: number;
  freezeCols: number;
  charts: Plot[];
  scenarios: Scenario[];
  seedTitle?: string;
  upstream?: { id: string; sheetId?: string; revision?: number };
  sources?: TableSource[];
  fileId?: string;
  budget?: boolean;
};

export type Original = { id: string; name: string; base64: string; warnings: string[] };
export type Workbook = {
  format: "finsight.sheet.v1";
  active: string;
  sheets: Worksheet[];
  originals?: Original[];
};
