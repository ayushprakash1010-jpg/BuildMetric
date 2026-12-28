// The one state of the page: who is signed in, what is open and what the server last returned.
// Modules read it and change it in place.

export const state = {
  session: null, // {auth: "off"}, or {auth: "required", user, can} (GET /api/auth/session)
  lastLogin: null, // who was signed in, to keep the open project when the same person signs in again
  info: null,
  pid: null,
  tab: "home",
  stageTab: {}, // each stage's tab last open in this project (its link opens it again)
  meta: null,
  model: null,
  version: null, // of the model as last read or saved here: a save names it (js/conflict.js)
  conflict: null, // another version was saved meanwhile, and nothing is sent until a person chose
  problems: [],
  dirty: false,
  saving: Promise.resolve(),
  timer: null,
  drawingId: null,
  result: null, // the takeoff of the model as last saved; dropped by every save (modelChanged)
  readiness: null, // GET /preflight: the check before issue, counted (the next-step guide)
  takeoffFilter: { show: "all", text: "" }, // the lines and items the Takeoff tab lists
  itemFocus: null, // BOQ code of the takeoff item to mark when the Takeoff tab opens
  openItems: new Set(),
  openExport: false, // the Takeoff tab opens with what stands before the Excel (the Assistant)
  evidence: null, // entity id -> {drawing, page, boxes}; null until loaded
  focus: null, // boxes to highlight when the drawing view opens
  pick: null, // model entry ids whose shapes are selected when the drawing view opens
  rowFocus: null, // model entry id whose table row is highlighted when its tab opens
  lineFocus: null, // takeoff line ids highlighted when the takeoff opens
  viewBoxes: {}, // drawing id -> the viewer's zoom and pan, kept while editing
  selected: new Set(), // takeoff line fingerprints ticked for verification
  bbs: null, // the bar bending schedule and steel abstract of the saved model (POST /bbs)
  bbsError: null, // why it could not be computed: {message, problems}
  barFilter: null, // the bars the Reinforcement tab lists: {member, level, dia}
  barSelected: null, // the bar group open in the Reinforcement tab's editor
  afterSave: null, // the open view's refresh of server-computed values after each save
  // An estimate of several blocks (#/e/<estimate>/<tab>): what the server says of it, the copy
  // being edited, and its last takeoff. It is stored only when valid; problems say why not.
  eid: null,
  estimate: null, // {meta, estimate, blocks, sheets}
  estimateDraft: null,
  estimateDirty: false,
  estimateErrors: [],
  estimateSaving: Promise.resolve(),
  estimateTimer: null,
  estimateResult: null,
  estimateNotice: null, // what an import or a copy did, shown once by the next view
  revisionNotice: null, // what uploading a drawing revision carried over, and edits that stopped matching
  progressBillIndex: null, // active bill index in the Progress tab
  profiles: null, // packaged workbook template profiles from GET /api/profiles
  profileId: "", // selected workbook template profile id for Excel export ("" = default)
  selectedFaceId: null, // active ExternalFace id in the Walls steps & gables editor
};
