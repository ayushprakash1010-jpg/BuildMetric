// Rows copied from a spreadsheet, read as text: the cells of the clipboard, what a cell says for a
// column, and which column is which. What is not understood stays as it was written, so that the
// row is marked: nothing is dropped or made up. Lengths go from metres to millimetres by moving
// the decimal point in the text; no quantity is computed or taken here.

import { parse } from "./tables.js";

// Cells that mean "nothing here".
const NOTHING = /^(?:-+|[–—]|nil)?$/i;

/** The cells of each row that is not blank: tabs between cells, a line break after a row. A cell
 *  with a tab or a line break of its own comes in quotes, the quotes in it doubled. */
export function clipboardRows(text) {
  const source = text.replace(/\r\n?/g, "\n");
  const quoted = /"((?:[^"]|"")*)"(?=[\t\n]|$)/y;
  const bare = /[^\t\n]*/y;
  const rows = [[]];
  for (let at = 0; at <= source.length; at++) {
    quoted.lastIndex = bare.lastIndex = at;
    const q = source[at] === '"' ? quoted.exec(source) : null;
    const cell = q ? q[1].replaceAll('""', '"') : bare.exec(source)[0];
    rows.at(-1).push(cell.trim());
    at += q ? q[0].length : cell.length;
    if (source[at] === "\n") rows.push([]);
  }
  const filled = rows.filter((row) => row.some(Boolean));
  const width = Math.max(0, ...filled.map((row) => row.findLastIndex(Boolean) + 1));
  return filled.map((row) => Array.from({ length: width }, (_, i) => row[i] ?? ""));
}

const THOUSANDS = /^-?\d{1,3}(?:,\d{2,3})*,\d{3}(?:\.\d*)?$/;
const plainNumber = (text) => (THOUSANDS.test(text) ? text.replaceAll(",", "") : text);

/** A length in whole millimetres, written in ``unit`` ("m" or "mm") unless it says its own; null
 *  when it is not one (also a metre figure of a kilometre and more: that cell is in mm). */
function millimetres(text, unit) {
  const found = /^([\d.,]+)\s*(mm|m|mtrs?|met(?:re|er)s?)?\.?$/i.exec(text.trim());
  if (!found) return null;
  const number = /^(\d*)(?:\.(\d*))?$/.exec(plainNumber(found[1]));
  if (!number || !(number[1] || number[2])) return null;
  const metres = found[2] ? found[2].toLowerCase() !== "mm" : unit === "m";
  const decimals = (number[2] || "").padEnd(3, "0");
  const past = metres ? decimals.slice(3) : decimals;
  if (/[^0]/.test(past) || (metres && number[1].length > 3)) return null;
  return Number(number[1] + (metres ? decimals.slice(0, 3) : ""));
}

// Units as tenders write them, without dots and spaces: the same words as boq.py (tested).
const UNIT_WORDS = {
  Sqm: "sqm m2 sqmt sqmtr sqmeter sqmetre squaremetre squaremeter",
  Cum: "cum m3 cumt cumtr cumeter cumetre cubicmetre cubicmeter",
  Rmt: "rmt rm rmtr rmetre rmeter runningmetre runningmeter metre meter metres meters mtr mtrs m",
  Nos: "nos no no's each number numbers",
  Kg: "kg kgs kilogram kilograms",
  MT: "mt mts tonne tonnes metrictonne metrictonnes metricton metrictons",
  Quintal: "qtl qtls quintal quintals qntl qntls",
  Set: "set sets",
  Pair: "pair pairs",
  Point: "point points",
  Lot: "lot lots",
  Job: "job jobs",
  LS: "ls lumpsum",
  Litre: "litre litres liter liters ltr ltrs",
  Hour: "hour hours hr hrs",
  Day: "day days",
  kWp: "kwp",
  "1000 Nos": "1000nos 1000no 1000/nos thousandnos",
};

export function unitOf(text) {
  const plain = text.normalize("NFKC").toLowerCase().trim();
  const word = plain.replace(/^per\s+/, "").replace(/[\s.]+/g, ""); // a rate "per sqm"
  return Object.keys(UNIT_WORDS).find((unit) => UNIT_WORDS[unit].split(" ").includes(word));
}

const isLength = (c) => /_mm$/.test(c.key || "") && (c.type === "int" || c.type === "intlist");
const letters = (text) => String(text).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

// The value of the option a text names: by its value, its label, or the id or the name in a label
// such as "GF – Ground floor".
function optionNamed(c, text) {
  const options = (typeof c.options === "function" ? c.options({}) : c.options).flatMap((o) => (o?.group ? o.options : [o]));
  const names = (o) => (Array.isArray(o) ? [...o, ...String(o[1]).split(" – ")] : [o]).map(letters);
  const found = options.filter((o) => names(o).includes(letters(text))).map((o) => (Array.isArray(o) ? o[0] : o));
  return found.length === 1 ? found[0] : undefined;
}

/** What a cell says for a column: its value (null: blank), and whether it was understood. */
export function readCell(c, raw, unit) {
  const text = raw.replace(/\s+/g, " ").trim();
  if (NOTHING.test(text)) return { value: null, ok: true };
  if (c.paste || c.type === "select") {
    const value = c.paste ? c.paste(text) : optionNamed(c, text);
    return value === undefined ? { value: text, ok: false } : { value, ok: true };
  }
  if (isLength(c)) {
    const parts = c.type === "int" ? [text] : text.split(/[\s,;+]+/).filter(Boolean);
    const lengths = parts.map((part) => millimetres(part, unit));
    // Kept with the unit it was read in: "5700" of a sheet in metres is not 5700 mm.
    if (lengths.includes(null)) return { value: unit === "m" && /\d$/.test(text) ? `${text} m` : text, ok: false };
    return { value: c.type === "int" ? lengths[0] : lengths, ok: true };
  }
  const value = parse(c, c.num ? plainNumber(text).replace(c.type === "int" ? /\.0*$/ : /$^/, "") : text);
  const ok = !c.num || typeof value === "number";
  return { value: ok ? value : text, ok };
}

// -- which column is which ------------------------------------------------------------------------

// Headings of measurement sheets, schedules and tenders for a field, the likeliest first.
const HEADINGS = {
  id: ["room id", "room no", "wall id", "wall no"],
  code: ["item no", "item number", "agr no", "agreement no", "dsr code", "dsr no", "dsr", "code", "item", "sl no", "s no", "sr no", "serial no", "no"],
  tag: ["type", "mark", "opening type"],
  level: ["floor", "storey"],
  name: ["room", "room name", "name of room", "space"],
  description: ["particulars", "description of item", "description of items", "description of work", "item description", "item of work", "name of item"],
  unit: ["units", "uom"],
  nos: ["no", "number"],
  count: ["nos", "no", "number"],
  length_mm: ["length", "l"],
  breadth_mm: ["breadth", "width", "b", "w"],
  height_mm: ["height", "h", "depth", "d", "h d", "d h", "height depth"],
  thickness_mm: ["thickness", "thk", "t", "breadth", "width", "b"],
  width_mm: ["width", "w", "breadth", "b"],
  sill_mm: ["sill", "sill height", "sill level"],
  note: ["notes", "remark", "remarks"],
};

const words = (text) => text.toLowerCase().replace(/\(.*?\)/g, " ").replace(/[^a-z0-9]+/g, " ").trim().replace(/ (?:in )?(?:mm|m|mtr)$/, "");
const filledIn = (cells) => cells.filter((text) => !NOTHING.test(text));

// Columns by the headings in the first row; null when it has none.
function byHeadings(cols, first) {
  const heads = first.map(words);
  const claims = cols.flatMap((c) => [words(c.label), ...(HEADINGS[c.key] || [])].map((name, rank) => ({ c, rank, at: heads.indexOf(name) }))).filter((x) => x.at >= 0);
  const found = first.map(() => null);
  for (const { c, at } of claims.sort((a, b) => a.rank - b.rank)) if (!found[at] && !found.includes(c)) found[at] = c;
  const count = found.filter(Boolean).length;
  return count >= 2 || (count === 1 && filledIn(first).length === 1) ? found : null;
}

// Whether the cells of a pasted column can be a column's: half of them at least.
function fits(c, cells) {
  const given = filledIn(cells);
  if (!given.length) return true;
  const most = (test) => given.filter(test).length * 2 >= given.length;
  if (c.key === "id") return most((text) => /^(?=\S*\d)(?=\S*[a-z])\S+$/i.test(text));
  if (c.key === "code") return most((text) => text.length <= 15 && (/\d/.test(text) || text.length <= 3));
  if (c.paste || c.type === "select" || c.type === "int" || c.type === "intlist" || c.num) return most((text) => readCell(c, text, /\./.test(text) ? "m" : "mm").ok);
  return most((text) => /\p{L}/u.test(text));
}

// Columns in the table's order, each the next one its cells can be, from the column ``at`` on.
function byOrder(cols, rows, at) {
  let next = Math.max(0, cols.findIndex((c) => c.key === at));
  return rows[0].map((_, i) => {
    const found = cols.findIndex((c, k) => k >= next && fits(c, rows.map((row) => row[i])));
    if (found < 0) return null;
    next = found + 1;
    return cols[found];
  });
}

// What the lengths are written in: as the headings say; else metres where one has decimals, or
// where all are small.
function unitGuessed(columns, first, rows) {
  const lengths = columns.map((c, i) => (c && isLength(c) ? i : -1)).filter((i) => i >= 0);
  const said = first ? lengths.map((i) => /\b(mm|m|mtrs?|met(?:re|er)s?)\b/i.exec(first[i])?.[1].toLowerCase()).find(Boolean) : null;
  if (said) return said === "mm" ? "mm" : "m";
  const given = rows.flatMap((row) => lengths.map((i) => plainNumber(row[i]))).filter((text) => /^[\d.]+$/.test(text));
  if (given.some((text) => /\.\d*[1-9]/.test(text))) return "m";
  return given.length && given.every((text) => Number(text) < 50) ? "m" : "mm";
}

/** Which column each pasted column is (null: left out), whether the first row is headings, and
 *  the unit of the lengths. ``headings`` as a person said, ``at`` the column pasted into. */
export function guess(cols, rows, at = null, headings = null) {
  const named = headings === false ? null : byHeadings(cols, rows[0]);
  const first = headings ?? Boolean(named) ? rows[0] : null;
  const body = first ? rows.slice(1) : rows;
  const columns = named || (body.length ? byOrder(cols, body, at) : rows[0].map(() => null));
  return { columns, headings: Boolean(first), unit: unitGuessed(columns, first, body) };
}
