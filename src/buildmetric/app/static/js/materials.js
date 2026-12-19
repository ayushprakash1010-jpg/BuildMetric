// Materials consumption statement (M7e): explicit materials, cited coefficients, and server
// calculations across all blocks and per block (zero default coefficients).

import { isHeading } from "./agreement.js";
import { api, estimateUrl } from "./api.js";
import { UNITS } from "./constants.js";
import { badge, fmt, h, panel, table } from "./dom.js";
import {
  addForm, DECIMAL_TEXT, estimateErrorBox, figureInput, figureText, listButtons, optIntInput,
  savedEstimate, textInput,
} from "./estimate-forms.js";
import { estimateBlocked } from "./estimates.js";
import { downloadFrom, exportProfileQuery, profilePicker } from "./export.js";
import { ask, toast } from "./messages.js";
import { estimateChanged } from "./saving.js";
import { state } from "./state.js";

export async function viewMaterials() {
  const draft = state.estimateDraft;
  draft.materials = draft.materials || [];
  draft.consumption = draft.consumption || [];
  const mats = draft.materials;
  const rules = draft.consumption;
  const [errors, showErrors] = estimateErrorBox();
  const out = h("div");
  const failed = h("p", { class: "err" });
  const matsBox = h("div");
  const rulesBox = h("div");

  const contractDesc = new Map([
    ...(draft.agreement || []).filter((r) => !isHeading(r) && r.code).map((r) => [String(r.code), r.description || ""]),
    ...(draft.extra_items || []).filter((r) => r.code).map((r) => [String(r.code), r.description || ""]),
  ]);
  const measuredDesc = new Map((state.estimateResult?.items || []).map((i) => [String(i.code), i.description || ""]));

  const drawRules = () => {
    const theadCols = [
      "Item no.",
      "Description",
      "Expected unit",
      ...mats.map((m) => `${m.name} (${m.unit})`),
      "Citation",
      "Review note",
      "",
    ];
    const tbody = h(
      "tbody",
      {},
      rules.map((row, i) => {
        row.coefficients = row.coefficients || {};
        const codeIn = textInput(row, "code", { required: true, width: 70 });
        codeIn.addEventListener("change", () => (codeIn.closest("tr").dataset.code = row.code || ""));
        const unitSel = h("select", {}, h("option", { value: "" }, "(from blocks)"), UNITS.map((u) => h("option", { value: u, selected: row.unit === u }, u)));
        unitSel.addEventListener("change", () => {
          if (unitSel.value) row.unit = unitSel.value;
          else delete row.unit;
          estimateChanged();
        });
        const note = row.review_note
          ? h(
              "span",
              {},
              h("span", { class: "warn" }, row.review_note),
              " ",
              h("button", {
                class: "small",
                onclick: () => {
                  delete row.review_note;
                  drawRules();
                  estimateChanged();
                },
              }, "Clear"),
            )
          : "";
        return h(
          "tr",
          { "data-code": row.code },
          h("td", {}, codeIn),
          h("td", { class: "notes" }, measuredDesc.get(String(row.code)) || contractDesc.get(String(row.code)) || ""),
          h("td", {}, unitSel),
          ...mats.map((m) => {
            const inp = h("input", { value: fmt(row.coefficients[m.id]), inputmode: "decimal", "data-mat": m.id });
            const mark = () => {
              const raw = row.coefficients[m.id];
              inp.classList.toggle("bad", raw !== undefined && (!DECIMAL_TEXT.test(String(raw)) || String(raw).startsWith("-")));
            };
            inp.addEventListener("change", () => {
              const v = figureText(inp.value);
              if (v) row.coefficients[m.id] = v;
              else delete row.coefficients[m.id];
              inp.value = fmt(row.coefficients[m.id]);
              mark();
              estimateChanged();
            });
            mark();
            return h("td", { class: "num" }, inp);
          }),
          h("td", {}, textInput(row, "citation", { width: 160, title: "Required source citation (e.g. CPWD DAR 2021)" })),
          h("td", { class: "notes" }, note),
          listButtons(rules, i, drawRules, `consumption item ${row.code}`),
        );
      }),
    );

    const addRule = addForm(
      [
        ["code", "Item no.", "text", { required: true, width: 70 }],
        ["unit", "Expected unit", "unit"],
        ["citation", "Citation", "text", { width: 180, placeholder: "e.g. CPWD DAR 2021" }],
      ],
      "Add item row",
      (entry) => {
        if (rules.some((r) => String(r.code) === String(entry.code))) return `Item ${entry.code} is already listed.`;
        rules.push({ ...entry, coefficients: {} });
        drawRules();
      },
    );

    const seedItems = async () => {
      if (!(await savedEstimate())) return;
      let result = state.estimateResult;
      if (!result) {
        try {
          result = await api("POST", estimateUrl("/takeoff"));
          state.estimateResult = result;
        } catch (_) {}
      }
      const have = new Set(rules.map((r) => String(r.code)));
      let added = 0;
      for (const it of result?.items || []) {
        if (!have.has(String(it.code))) {
          measuredDesc.set(String(it.code), it.description || "");
          rules.push({ code: String(it.code), unit: it.unit, coefficients: {} });
          have.add(String(it.code));
          added += 1;
        }
      }
      for (const r of [...(draft.agreement || []), ...(draft.extra_items || [])]) {
        if (!isHeading(r) && r.code && !have.has(String(r.code))) {
          rules.push({ code: String(r.code), ...(r.unit ? { unit: r.unit } : {}), coefficients: {} });
          have.add(String(r.code));
          added += 1;
        }
      }
      if (!added) return toast("All BOQ items are already listed.");
      drawRules();
      estimateChanged();
    };

    rulesBox.replaceChildren(
      panel(
        "Item consumption coefficients",
        h("p", { class: "hint" }, "Enter material coefficients per unit of each BOQ item alongside a cited source (for example CPWD DAR 2021). Items or materials without a cited source stay NEEDS_REVIEW. Leaving Cement out when paid under an extra-cement item excludes it cleanly."),
        mats.length
          ? [
              h("div", { class: "table-wrap", style: "max-height:55vh" }, h("table", { class: "edit consumption-rules" }, h("thead", {}, h("tr", {}, theadCols.map((t) => h("th", {}, t)))), tbody)),
              addRule,
              h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: seedItems }, "Seed measured & agreement BOQ items")),
            ]
          : h("p", { class: "muted" }, "Add at least one material above before entering item coefficients."),
      ),
    );
  };

  const drawMats = () => {
    const tbody = h(
      "tbody",
      {},
      mats.map((row, i) => {
        const idInput = h("input", { value: fmt(row.id), style: "min-width:90px" });
        idInput.addEventListener("change", () => {
          const oldId = row.id;
          const newId = idInput.value.trim();
          if (!newId) {
            idInput.value = fmt(oldId);
            return;
          }
          row.id = newId;
          idInput.closest("tr").dataset.mat = newId;
          if (oldId && oldId !== newId) {
            for (const rule of rules) {
              if (rule.coefficients && oldId in rule.coefficients) {
                rule.coefficients[newId] = rule.coefficients[oldId];
                delete rule.coefficients[oldId];
              }
            }
          }
          drawRules();
          estimateChanged();
        });
        const move = (to) => () => {
          mats.splice(to, 0, ...mats.splice(i, 1));
          drawMats();
          drawRules();
          estimateChanged();
        };
        return h(
          "tr",
          { "data-mat": row.id },
          h("td", {}, idInput),
          h("td", {}, textInput(row, "name", { required: true, width: 130 })),
          h("td", {}, textInput(row, "unit", { required: true, width: 70 })),
          h("td", {}, textInput(row, "display_unit", { width: 90, title: "Optional reporting unit (e.g. Thousand or MT)" })),
          h("td", { class: "num" }, figureInput(row, "divisor", { title: "Positive divisor to convert unit total to reporting unit (e.g. 1000)" })),
          h("td", { class: "num" }, optIntInput(row, "decimals", "Line decimals (0..6)")),
          h("td", { class: "num" }, optIntInput(row, "display_decimals", "Reporting unit decimals (0..6)")),
          h("td", {}, textInput(row, "citation", { width: 160, title: "Source specification / schedule" })),
          h(
            "td",
            { class: "nowrap" },
            h("button", { class: "small", disabled: i === 0, onclick: move(i - 1) }, "↑"),
            " ",
            h("button", { class: "small", disabled: i === mats.length - 1, onclick: move(i + 1) }, "↓"),
            " ",
            h("button", {
              class: "small danger",
              onclick: async () => {
                if (!(await ask(`Remove material '${row.name}'? Its item coefficients will also be cleared.`, { yes: "Remove", danger: true }))) return;
                const removed = mats.splice(i, 1)[0];
                for (const rule of rules) {
                  if (rule.coefficients) delete rule.coefficients[removed.id];
                }
                drawMats();
                drawRules();
                estimateChanged();
              },
            }, "Remove"),
          ),
        );
      }),
    );

    const addMat = addForm(
      [
        ["id", "ID", "text", { required: true, width: 85, placeholder: "bricks" }],
        ["name", "Name", "text", { required: true, width: 120, placeholder: "Bricks" }],
        ["unit", "Unit", "text", { required: true, width: 70, placeholder: "Nos" }],
        ["display_unit", "Report unit", "text", { width: 90, placeholder: "Thousand" }],
        ["divisor", "Divisor", "figure", { width: 75, placeholder: "1000" }],
        ["citation", "Citation", "text", { width: 160, placeholder: "CPWD DAR 2021" }],
      ],
      "Add material",
      (entry) => {
        if (mats.some((m) => m.id.toLowerCase() === entry.id.toLowerCase())) return `Material id '${entry.id}' already exists.`;
        mats.push(entry);
        drawMats();
        drawRules();
      },
    );

    matsBox.replaceChildren(
      panel(
        "Materials tracked",
        h("p", { class: "hint" }, "Define only the materials you want in the consumption statement (for instance Bricks, Sand, Aggregate, Cement), with units and optional reporting-unit divisor (for example Nos -> Thousand ÷ 1000)."),
        h("div", { class: "table-wrap" }, h("table", { class: "edit materials-specs" }, h("thead", {}, h("tr", {}, ["ID", "Material", "Unit", "Reporting unit", "Divisor", "Decimals", "Disp dec", "Citation", ""].map((t) => h("th", {}, t)))), tbody)),
        addMat,
      ),
    );
  };

  drawMats();
  drawRules();

  const runCons = async () => {
    if (!(await savedEstimate())) return;
    out.replaceChildren(h("p", { class: "muted" }, "Running materials consumption…"));
    try {
      state.estimateResult = await api("POST", estimateUrl("/takeoff"));
      if (state.estimateResult.consumption) {
        out.replaceChildren(consumptionPanel(state.estimateResult.consumption));
      } else {
        out.replaceChildren(panel("Materials Consumption Statement", h("p", { class: "muted" }, "Add materials and coefficients below to compute consumption.")));
      }
    } catch (e) {
      state.estimateResult = null;
      out.replaceChildren(estimateBlocked(e));
    }
  };

  if (state.estimateResult?.consumption) {
    out.replaceChildren(consumptionPanel(state.estimateResult.consumption));
  } else {
    out.replaceChildren(panel("Materials Consumption Statement", h("p", { class: "muted" }, "Click 'Run materials consumption' to compute material requirements from the server.")));
  }
  state.afterSave = showErrors;

  return [
    panel(
      "Materials Consumption Statement",
      h("p", { class: "hint" }, "Multiplies each block's and the estimate's measured BOQ quantities by explicit cited coefficients on the server; zero default coefficients are assumed."),
      errors,
      h("div", { class: "row" },
        h("button", { class: "primary", onclick: runCons }, "Run materials consumption"),
        profilePicker(),
        h("button", { onclick: () => downloadFrom(estimateUrl(`/export.xlsx${exportProfileQuery()}`), "estimate.xlsx", failed) }, "Export Excel (Materials Consumption)")),
      failed,
    ),
    out,
    matsBox,
    rulesBox,
  ];
}

function consumptionPanel(cons) {
  const numCols = [];
  for (const m of cons.materials) {
    numCols.push(`${m.name} coeff`, `${m.name} (${m.unit})`);
  }
  const makeRows = (lines, totals) => [
    ...lines.map((ln) => {
      const cells = [];
      for (const m of totals) {
        const mv = ln.values?.[m.material_id];
        cells.push(h("td", { class: "num" }, mv ? mv.coefficient : ""));
        cells.push(h("td", { class: "num", "data-mat": m.material_id }, mv?.qty ?? (mv ? "—" : "")));
      }
      return h(
        "tr",
        { "data-item": ln.code },
        h("td", {}, ln.code),
        h("td", {}, ln.description),
        h("td", {}, ln.unit ?? ""),
        h("td", { class: "num" }, ln.quantity ?? "—"),
        ...cells,
        h("td", {}, badge(ln.status)),
        h("td", { class: "notes" }, ln.remark ?? ""),
      );
    }),
    h(
      "tr",
      { class: "total" },
      h("td", { colspan: 4 }, "Total"),
      ...totals.flatMap((m) => [
        h("td"),
        h("td", { class: "num", "data-total-mat": m.material_id }, m.total ?? "—"),
      ]),
      h("td", {}, badge(cons.status)),
      h("td"),
    ),
    ...(totals.some((m) => m.display_unit)
      ? [
          h(
            "tr",
            { class: "sub total" },
            h("td", { colspan: 4 }, "In reporting unit"),
            ...totals.flatMap((m) => [
              h("td", {}, m.display_unit ?? ""),
              h("td", { class: "num", "data-display-mat": m.material_id }, m.display_total ?? ""),
            ]),
            h("td"),
            h("td"),
          ),
        ]
      : []),
  ];

  const headers = ["BOQ no.", "Description", "Unit", "Measured qty", ...numCols, "Status", "Remark"];
  return h(
    "div",
    {},
    panel(
      "Material Totals — All Blocks",
      h("div", { class: "table-wrap" }, table(
        ["Material", "Unit", "Total qty", "Report unit", "Report qty", "Status", "Citation"],
        cons.materials.map((m) => h(
          "tr",
          { "data-mat-total": m.material_id },
          h("td", {}, m.name),
          h("td", {}, m.unit),
          h("td", { class: "num total" }, m.total ?? "—"),
          h("td", {}, m.display_unit ?? ""),
          h("td", { class: "num total" }, m.display_total ?? ""),
          h("td", {}, badge(m.status)),
          h("td", { class: "notes" }, m.citation ?? h("span", { class: "warn" }, "no citation")),
        )),
        { class: "consumption-totals", num: ["Total qty", "Report qty"] },
      )),
    ),
    panel(
      "Breakdown by BOQ item (all blocks combined)",
      h("div", { class: "table-wrap", style: "max-height:55vh" }, table(headers, makeRows(cons.lines, cons.materials), { class: "consumption-combined", num: ["Measured qty", ...numCols] })),
    ),
    ...cons.blocks.map((b) => panel(
      `Block ${b.block_id}: ${b.block_name}`,
      h("div", { class: "table-wrap", style: "max-height:45vh" }, table(headers, makeRows(b.lines, b.totals), { class: "consumption-block", num: ["Measured qty", ...numCols] })),
    )),
  );
}
