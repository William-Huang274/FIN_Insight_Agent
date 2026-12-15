import { uiText } from '../../../i18n/locale';
import Decimal from "decimal.js";
import { parseAddress, refName, type Reference } from "./addresses";

/** This is a deliberately closed spreadsheet grammar. There are no executable JS identifiers. */
export class FormulaError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
  toString() { return this.code; }
}

export const Fx = Decimal.clone({ precision: 28, rounding: Decimal.ROUND_HALF_UP });
export const limitError = () => new FormulaError("#LIMIT!", uiText("公式过长、引用过多或嵌套太深，请拆开计算"));
export const refError = () => new FormulaError("#REF!", uiText("引用的工作表或单元格不存在"));
const syntax = () => new FormulaError("#ERROR!", uiText("请检查运算符、括号、参数和单元格地址"));
const unknown = (name: string) => new FormulaError("#NAME?", "暂不支持此函数或名称 " + name);

export const FUNCTIONS = {
  SUM: uiText("求和"), AVERAGE: uiText("平均值"), AVG: uiText("平均值"), COUNT: uiText("数值计数"), COUNTA: uiText("非空计数"),
  MIN: uiText("最小值"), MAX: uiText("最大值"), MEDIAN: uiText("中位数"), PRODUCT: uiText("连乘"), SUMPRODUCT: uiText("对应项乘积之和"),
  IF: uiText("按条件返回值"), IFERROR: uiText("错误时返回备用值"), AND: uiText("全部满足"), OR: uiText("任一满足"), NOT: uiText("逻辑取反"),
  ABS: uiText("绝对值"), ROUND: uiText("四舍五入"), ROUNDUP: uiText("向远离零的方向取整"), ROUNDDOWN: uiText("向零取整"),
  SQRT: uiText("平方根"), POWER: uiText("乘方"), NPV: uiText("等间隔期末现金流净现值"),
} as const;

type Token = {
  tag: "number" | "text" | "word" | "reference" | "punct" | "invalid" | "end";
  text: string;
  begin: number;
  end: number;
  ref?: Reference;
};
export type Expression =
  | { kind: "literal"; value: Decimal | string | boolean }
  | { kind: "reference"; ref: Reference }
  | { kind: "unary"; op: string; arg: Expression }
  | { kind: "binary"; op: string; a: Expression; b: Expression }
  | { kind: "call"; name: keyof typeof FUNCTIONS; args: Expression[] };

const weights = new Map([
  ["=", 1], ["<>", 1], ["<", 1], [">", 1], ["<=", 1], [">=", 1],
  ["&", 2], ["+", 3], ["-", 3], ["*", 4], ["/", 4], ["^", 5],
]);

function tokenize(raw: string): Token[] {
  if (raw.length > 8192) throw limitError();
  const tokens: Token[] = [];
  let i = raw[0] === "=" ? 1 : 0;
  const reference = /(?:(?:'((?:[^']|'')+)'|([\p{L}_][\p{L}\p{N}_.]*))!)?(\$?[A-Z]{1,3}\$?[1-9]\d{0,6})(?:\s*:\s*(\$?[A-Z]{1,3}\$?[1-9]\d{0,6}))?(?![\p{L}\p{N}_.(])/iuy;
  const literal = /"((?:[^"]|"")*)"/y;
  const number = /(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?/y;
  const word = /[A-Za-z_][A-Za-z0-9_.]*/y;
  const punct = /<>|<=|>=|[-+*/^%,()&=<>]/y;
  function read(regex: RegExp) {
    regex.lastIndex = i;
    return regex.exec(raw);
  }
  function push(tag: Token["tag"], text: string, ref?: Reference) {
    tokens.push({ tag, text, begin: i, end: i + text.length, ref });
    i += text.length;
  }
  while (i < raw.length) {
    if (tokens.length >= 512) throw limitError();
    if (/\s/.test(raw[i])) { i++; continue; }
    const ref = read(reference);
    if (ref) {
      const start = parseAddress(ref[3]), end = ref[4] && parseAddress(ref[4]);
      const sheet = ref[1]?.replaceAll("''", "'") ?? ref[2];
      const external = sheet && (sheet.length > 31 || /[\u0000-\u001f\\/*?:\[\]]/.test(sheet));
      if (external || !start || (ref[4] && !end)) push("invalid", ref[0]);
      else push("reference", ref[0], { sheet, start, end: end || undefined });
      continue;
    }
    if (raw.startsWith("#REF!", i)) { push("invalid", "#REF!"); continue; }
    const text = read(literal);
    if (text) { push("text", text[0]); continue; }
    const num = read(number);
    if (num) { push("number", num[0]); continue; }
    const id = read(word);
    if (id) { push("word", id[0]); continue; }
    const op = read(punct);
    if (op) { push("punct", op[0]); continue; }
    throw syntax();
  }
  push("end", "");
  return tokens;
}

export function parseFormula(raw: string): Expression {
  const tokens = tokenize(raw);
  let pos = 0;
  function take(value: string) {
    if (tokens[pos]?.text !== value) return false;
    pos++;
    return true;
  }
  function primary(depth: number): Expression {
    const t = tokens[pos++];
    if (t.tag === "number") return { kind: "literal", value: new Fx(t.text) };
    if (t.tag === "text") return { kind: "literal", value: t.text.slice(1, -1).replaceAll('""', '"') };
    if (t.tag === "reference" && t.ref) return { kind: "reference", ref: t.ref };
    if (t.tag === "invalid") throw refError();
    if (t.tag === "word") {
      const name = t.text.toUpperCase();
      if (name === "TRUE" || name === "FALSE") return { kind: "literal", value: name === "TRUE" };
      if (!Object.hasOwn(FUNCTIONS, name)) throw unknown(name);
      if (!take("(")) throw syntax();
      const args: Expression[] = [];
      if (!take(")")) {
        do { args.push(expression(1, depth + 1)); } while (take(","));
        if (!take(")")) throw syntax();
      }
      return { kind: "call", name: name as keyof typeof FUNCTIONS, args };
    }
    if (t.text === "(") {
      const arg = expression(1, depth + 1);
      if (!take(")")) throw syntax();
      return arg;
    }
    if (t.text === "+" || t.text === "-") return { kind: "unary", op: t.text, arg: expression(7, depth + 1) };
    throw syntax();
  }
  function expression(min: number, depth: number): Expression {
    if (depth > 64) throw limitError();
    let a = primary(depth);
    while (min <= 6 && take("%")) a = { kind: "unary", op: "%", arg: a };
    for (;;) {
      const op = tokens[pos]?.text, weight = weights.get(op);
      if (!weight || weight < min) return a;
      pos++;
      const b = expression(weight + 1, depth + 1);
      a = { kind: "binary", op, a, b };
    }
  }
  const result = expression(1, 0);
  if (tokens[pos]?.tag !== "end") throw syntax();
  return result;
}

/** Rewrite reference tokens only. Quoted labels such as "B2" must retain their identity. */
export function rewriteFormula(raw: string, change: (ref: Reference) => Reference | undefined): string {
  let tokens: Token[];
  try { tokens = tokenize(raw); } catch { return raw; }
  let result = "", last = 0;
  for (const token of tokens) {
    if (!token.ref) continue;
    const next = change(token.ref);
    result += raw.slice(last, token.begin) + (next ? (next === token.ref ? token.text : refName(next)) : "#REF!");
    last = token.end;
  }
  return result + raw.slice(last);
}

/** Serialize the accepted grammar only. Never forward untrusted XLSX, AI or clipboard formula text. */
export function excelFormula(expr: Expression): string {
  switch (expr.kind) {
    case "literal":
      return typeof expr.value === "string" ? '"' + expr.value.replaceAll('"', '""') + '"' : String(expr.value).toUpperCase();
    case "reference": return refName(expr.ref);
    case "unary": return expr.op === "%" ? "(" + excelFormula(expr.arg) + ")%" : expr.op + "(" + excelFormula(expr.arg) + ")";
    case "binary": return "(" + excelFormula(expr.a) + expr.op + excelFormula(expr.b) + ")";
    case "call": return (expr.name === "AVG" ? "AVERAGE" : expr.name) + "(" + expr.args.map(excelFormula).join(",") + ")";
  }
}
