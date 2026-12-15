import { uiText } from '../../../i18n/locale';
import Decimal from "decimal.js";
import { address, area, bounds, LIMIT, points, type Point, type Reference } from "./addresses";
import { FormulaError, Fx, limitError, parseFormula, refError, type Expression } from "./formulas";
import type { Cell, Format, Workbook, Worksheet } from "./types";

export type Scalar = Decimal | boolean | string | null;
export type Value = Scalar | FormulaError;
export type Dependency = { sheet: Worksheet; key: string };
type Evaluated = Scalar | Scalar[];

const invalid = (message = "运算需要数字，请检查引用的内容") => new FormulaError("#VALUE!", message);
const noNumber = () => new FormulaError("#NUM!", uiText("输入超出数值范围或函数无实数解"));
const zero = () => new FormulaError("#DIV/0!", uiText("除数为零或缺少可计算的数字"));
const numericPattern = /^[+-]?(?:(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?$/;

function checked(value: Decimal): Decimal {
  if (!value.isFinite() || value.e > 307 || value.e < -307) throw noNumber();
  return value;
}

export function parseNumber(raw: string): Decimal | undefined {
  let text = raw.trim();
  if (!text || text.length > 512) return;
  if (text.startsWith("(") && text.endsWith(")")) text = "-" + text.slice(1, -1);
  const percent = /[%％]$/.test(text);
  if (percent) text = text.slice(0, -1);
  if (!numericPattern.test(text)) return;
  const n = new Fx(text.replaceAll(",", ""));
  return checked(percent ? n.div(100) : n);
}

export function isFormula(cell?: Cell): boolean {
  return !!cell && cell.raw.startsWith("=") && !cell.literal && cell.format?.number !== "text" && cell.kind !== "source";
}

export function scalar(cell?: Cell): Scalar {
  if (!cell || cell.raw === "") return null;
  if (cell.literal || cell.format?.number === "text") return cell.raw;
  if (cell.raw.startsWith("'")) return cell.raw.slice(1);
  if (/^0\d+$/.test(cell.raw)) return cell.raw;
  return parseNumber(cell.raw) ?? cell.raw;
}

export function plain(value: Value): string {
  if (value === null) return "";
  if (typeof value === "boolean") return value ? "TRUE" : "FALSE";
  return String(value);
}

export function display(value: Value, style?: Format): string {
  if (!Decimal.isDecimal(value)) return plain(value);
  const kind = style?.number;
  const percent = kind === "percent", accounting = kind === "accounting";
  const n = percent ? value.times(100) : value;
  if ((n.e > 16 || n.e < -12) && style?.decimals === undefined) {
    return n.toSignificantDigits(12).toExponential() + (percent ? "%" : "");
  }
  if ((!kind || kind === "general") && style?.decimals === undefined) return n.toSignificantDigits(15).toString();
  const digits = Math.max(0, Math.min(12, style?.decimals ?? (percent ? 1 : 2)));
  const [units, fraction] = n.abs().toFixed(digits).split(".");
  const grouped = units.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (fraction ? "." + fraction : "");
  const minus = n.isNegative() && !n.isZero();
  if (accounting && n.isZero()) return "—";
  return (minus && accounting ? "(" + grouped + ")" : (minus ? "-" : "") + grouped) + (percent ? "%" : "");
}

export function summaryValue(value: Value): number | string | null {
  if (!Decimal.isDecimal(value)) return value === null ? null : plain(value);
  // JSON numbers with more than 15 significant digits are unsafe to round silently.
  return value.sd() > 15 ? value.toString() : value.toNumber();
}

function numeric(v: Scalar): Decimal {
  if (Decimal.isDecimal(v)) return v;
  if (v === null || typeof v === "boolean") return new Fx(v ? 1 : 0);
  const n = parseNumber(v);
  if (!n) throw invalid();
  return n;
}

function one(v: Evaluated): Scalar {
  if (!Array.isArray(v)) return v;
  if (v.length === 1) return v[0];
  throw invalid("范围需要配合 SUM、AVERAGE 等函数使用");
}

function truth(value: Scalar): boolean {
  if (value === null || value === "") return false;
  return !numeric(value).isZero();
}

function divide(a: Decimal, b: Decimal): Decimal {
  if (b.isZero()) throw zero();
  return checked(a.div(b));
}

function power(a: Decimal, b: Decimal): Decimal {
  if (b.abs().gt(10000)) throw noNumber();
  return checked(a.pow(b));
}

function binary(op: string, a: Scalar, b: Scalar): Scalar {
  switch (op) {
    case "+": return checked(numeric(a).plus(numeric(b)));
    case "-": return checked(numeric(a).minus(numeric(b)));
    case "*": return checked(numeric(a).times(numeric(b)));
    case "/": return divide(numeric(a), numeric(b));
    case "^": return power(numeric(a), numeric(b));
    case "&": {
      const s = plain(a) + plain(b);
      if (s.length > LIMIT.text) throw limitError();
      return s;
    }
  }
  let order: number;
  if (typeof a === "string" || typeof b === "string") {
    const aText = plain(a).toUpperCase(), bText = plain(b).toUpperCase();
    order = aText < bText ? -1 : aText > bText ? 1 : 0;
  } else order = numeric(a).cmp(numeric(b));
  switch (op) {
    case "=": return order === 0;
    case "<>": return order !== 0;
    case ">": return order > 0;
    case ">=": return order >= 0;
    case "<": return order < 0;
    case "<=": return order <= 0;
    default: throw invalid();
  }
}

function evaluate(node: Expression, lookup: (ref: Reference) => Evaluated): Evaluated {
  const run = (expr: Expression): Evaluated => evaluate(expr, lookup);
  if (node.kind === "literal") return Decimal.isDecimal(node.value) ? checked(node.value) : node.value;
  if (node.kind === "reference") return lookup(node.ref);
  if (node.kind === "unary") {
    const n = numeric(one(run(node.arg)));
    return node.op === "-" ? n.negated() : node.op === "%" ? checked(n.div(100)) : n;
  }
  if (node.kind === "binary") return binary(node.op, one(run(node.a)), one(run(node.b)));
  const { name, args } = node;
  const arity = (min: number, max = min) => {
    if (args.length < min || args.length > max) throw invalid(name + " 的参数数量有误");
  };
  if (name === "IF") {
    arity(2, 3);
    return truth(one(run(args[0]))) ? run(args[1]) : args[2] ? run(args[2]) : false;
  }
  if (name === "IFERROR") {
    arity(2);
    try { return run(args[0]); } catch (e) {
      if (!(e instanceof FormulaError) || ["#CYCLE!", "#LIMIT!", "#ERROR!", "#NAME?"].includes(e.code)) throw e;
      return run(args[1]);
    }
  }
  arity(1, 255);
  const groups = args.map(run);
  const n = (i: number) => numeric(one(groups[i]));
  switch (name) {
    case "ABS": arity(1); return n(0).abs();
    case "SQRT": arity(1); return checked(n(0).sqrt());
    case "POWER": arity(2); return power(n(0), n(1));
    case "NOT": arity(1); return !truth(one(groups[0]));
    case "ROUND":
    case "ROUNDUP":
    case "ROUNDDOWN": {
      arity(2);
      const places = n(1).trunc().toNumber();
      if (Math.abs(places) > 100) throw noNumber();
      const factor = new Fx(10).pow(places);
      const rounding = name === "ROUND" ? Fx.ROUND_HALF_UP : name === "ROUNDUP" ? Fx.ROUND_UP : Fx.ROUND_DOWN;
      return checked(n(0).times(factor).toDecimalPlaces(0, rounding).div(factor));
    }
    case "SUMPRODUCT": {
      const vectors = groups.map(g => Array.isArray(g) ? g : [g]);
      if (vectors.some(g => g.length !== vectors[0].length)) throw invalid("SUMPRODUCT 需要等长范围");
      let sum = new Fx(0);
      for (let i = 0; i < vectors[0].length; i++) {
        sum = sum.plus(vectors.reduce((acc, row) => acc.times(Decimal.isDecimal(row[i]) ? row[i] as Decimal : 0), new Fx(1)));
      }
      return checked(sum);
    }
    case "NPV": {
      arity(2, 255);
      const factor = n(0).plus(1);
      const flows = groups.slice(1).flat().filter(Decimal.isDecimal);
      let sum = new Fx(0);
      for (let i = flows.length - 1; i >= 0; i--) sum = divide(sum.plus(flows[i]), factor);
      return sum;
    }
  }
  const all = groups.flat(), numbers = all.filter(Decimal.isDecimal);
  const sum = () => checked(numbers.reduce((acc, item) => acc.plus(item), new Fx(0)));
  switch (name) {
    case "COUNT": return new Fx(numbers.length);
    case "COUNTA": return new Fx(all.filter(v => v !== null).length);
    case "AND": return all.every(truth);
    case "OR": return all.some(truth);
    case "SUM": return sum();
    case "AVG":
    case "AVERAGE": return divide(sum(), new Fx(numbers.length));
    case "PRODUCT": return checked(numbers.reduce((acc, item) => acc.times(item), new Fx(numbers.length ? 1 : 0)));
    case "MIN":
    case "MAX": return numbers.reduce((a, b) => (name === "MIN" ? a.lt(b) : a.gt(b)) ? a : b, numbers[0] ?? new Fx(0));
    case "MEDIAN": {
      if (!numbers.length) throw noNumber();
      numbers.sort((a, b) => a.cmp(b));
      const mid = Math.floor(numbers.length / 2);
      return numbers.length % 2 ? numbers[mid] : numbers[mid].plus(numbers[mid - 1]).div(2);
    }
  }
}

/** Every evaluation owns a snapshot. Overrides for scenarios never enter the workbook or its cache. */
export function calculate(book: Workbook, overrides = new Map<string, Decimal>()) {
  const cache = new Map<string, Value>(), visiting = new Set<string>();
  const dependencies = new Map<string, Dependency[]>();
  const names = new Map(book.sheets.map(s => [s.name.toUpperCase(), s]));
  const keyOf = (sheet: Worksheet, key: string) => sheet.id + "!" + key;
  let visits = 0;
  function cellValue(sheet: Worksheet, key: string): Value {
    const id = keyOf(sheet, key);
    if (overrides.has(id)) return overrides.get(id)!;
    if (cache.has(id)) return cache.get(id)!;
    if (visiting.has(id)) return new FormulaError("#CYCLE!", "存在循环引用，请检查 " + sheet.name + "!" + key);
    if (visiting.size > 160) return limitError();
    const cell = sheet.cells[key];
    if (!cell) return null;
    visiting.add(id);
    let result: Value;
    try {
      if (!isFormula(cell)) result = scalar(cell);
      else {
        const direct: Dependency[] = [];
        dependencies.set(id, direct);
        const lookup = (ref: Reference): Evaluated => {
          const target = ref.sheet ? names.get(ref.sheet.toUpperCase()) : sheet;
          if (!target) throw refError();
          const box = bounds({ anchor: ref.start, focus: ref.end ?? ref.start });
          const count = area(box);
          if (count > LIMIT.cells || (visits += count) > 750000) throw limitError();
          const read = (key: string) => {
            direct.push({ sheet: target, key });
            const value = cellValue(target, key);
            if (value instanceof FormulaError) throw value;
            return value;
          };
          if (!ref.end) return read(address({ r: ref.start.r, c: ref.start.c }));
          return Array.from(points(box), p => read(address(p)));
        };
        result = one(evaluate(parseFormula(cell.raw), lookup));
        if (result === null) result = new Fx(0);
      }
    } catch (e) {
      result = e instanceof FormulaError ? e : invalid("计算失败，请检查公式");
    } finally { visiting.delete(id); }
    cache.set(id, result);
    return result;
  }
  function inputs(sheet: Worksheet, key: string) {
    cellValue(sheet, key);
    return dependencies.get(keyOf(sheet, key)) ?? [];
  }
  function leaves(sheet: Worksheet, key: string) {
    const seen = new Set<string>(), result: Dependency[] = [];
    function visit(node: Dependency) {
      const id = keyOf(node.sheet, node.key);
      if (seen.has(id)) return;
      seen.add(id);
      const links = inputs(node.sheet, node.key);
      if (links.length) links.forEach(visit); else result.push(node);
    }
    visit({ sheet, key });
    return result;
  }
  return { get: cellValue, inputs, leaves };
}
export type Calculation = ReturnType<typeof calculate>;

/** Attribute a net forecast only when its subtracted term uses the same
 * expense field as the observed difference. No text evaluation or workbook mutations. */
export function deduction(calc:Calculation,sheet:Worksheet,key:string,expense:Point,vertical:boolean){
  const cell=sheet.cells[key]
  if(!cell||!isFormula(cell))return
  const node=parseFormula(cell.raw)
  if(node.kind!=='binary'||node.op!=='-')return
  let reads=0
  const result=one(evaluate(node.b,ref=>{
    if(ref.sheet&&ref.sheet!==sheet.name)throw refError()
    const box=bounds({anchor:ref.start,focus:ref.end??ref.start})
    if((reads+=area(box))>1024)throw limitError()
    const values=Array.from(points(box),p=>{
      if(vertical?p.c!==expense.c:p.r!==expense.r)throw refError()
      const x=calc.get(sheet,address(p))
      if(!Decimal.isDecimal(x))throw refError()
      return x
    })
    return ref.end?values:values[0]
  }))
  if(reads&&Decimal.isDecimal(result))return result
}
