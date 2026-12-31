/* watchcad studio — the browser only edits the spec and projects triangles.
   Every dimension comes from the server's deterministic solver. */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

let SCHEMA = null;
let STATE = null;
let IDEAS = {};
const CHAT = {
  messages: [],
  typing: false,
  prevSpec: null,
  engine: "local rules",
  conversationId: null,
  conversations: [],
  attachments: [],
  edits: [],
  editId: "",
  runId: "",
  streaming: false,
  status: "",
  pending: null,
  historyOpen: false,
  settingsOpen: false,
};
const AGENT = {
  running: false,
  runId: null,
  sessionId: null,
  engine: "local rules",
  events: [],
  result: null,
  changes: [],
  variants: [],
  pending: null,
  history: null,
  error: null,
};
const DESIGN = {
  providers: [],
  provider: null,
  optimisation: null,
  optimiseToken: 0,
  optimiseBusy: false,
  optimiseAxes: ["weight", "cost"],
  selectedCandidate: null,
  pendingApply: null,
  // Explicit rollback target for an applied optimisation candidate.  It is a
  // history version id found by matching the candidate's baseline checksum,
  // never a fresh snapshot taken after the apply.
  rollback: null,
  previewId: "",
  previewToken: 0,
  capabilities: {},
  capabilityKey: "",
  providerKey: false,
};
const INTEL = {
  research: null,
  assembly: null,
  reports: [],
  reportId: "",
  commitId: "",
  busy: false,
  status: "",
  error: "",
};
const CRITIC = {
  report: null,
  context: null,
  focus: null,
  loading: false,
  error: "",
};
const TREE = {
  components: [],
  checkOwners: new Map(),
  query: "",
  selected: null,
  expanded: new Set(),
  loading: true,
  error: "",
};
const WORKSPACE = {
  dock: "verification",
  dockCollapsed: false,
  previous: "design",
  navCollapsed: false,
  versions: [],
  historyVersion: null,
  restoreId: null,
  compare: new Set(),
};
// The design library is a thin view over real persisted specifications.  It
// never fabricates a preview: each thumbnail is drawn from the solved summary.
const LIBRARY = {
  starters: [],
  benchmarks: [],
  designs: [],
  loading: false,
  error: "",
  loaded: false,
  busy: "",
  // Session to return to when the user opens or creates another design.  It is
  // set from localStorage before the session switches, then reused by Undo.
  previousSession: "",
};
const MOVEMENT = {
  catalog: null,
  list: [],
  detail: null,
  proposal: null,
  loading: false,
  error: "",
};
// Engineering references are persisted evidence, never geometry.  The
// workbench reads only real backend records; it never fabricates a thumbnail
// or a measurement.  A comparison report is held in memory until another
// reference is opened.
const REFERENCE = {
  items: [],
  detail: null,
  selected: "",
  views: [],
  projections: [],
  kinds: [],
  loading: false,
  loaded: false,
  detailLoading: false,
  detailError: "",
  error: "",
  busy: "",
  compare: null,
  proposals: {},
  review: null,
  reviewed: false,
};
// Engineering views read the existing /api/engineering/* reports.  They cache
// backend responses only; no engineering result is computed in the browser.
const ENGINEERING = {
  assembly: null,
  interference: null,
  swept: null,
  tolerances: null,
  readiness: null,
  reports: [],
  loading: {},
  error: {},
  selectedIssue: null,
  clearanceMm: 0.05,
  includeExpected: false,
};
// Reverse-engineering evidence is grouped inside the canonical design session.
// The browser only caches backend responses; it never infers geometry, promotes
// a mesh or mutates the canonical spec from this workspace.
const RE = {
  loaded: false,
  loading: false,
  busy: "",
  error: "",
  project: null,
  workflow: null,
  evidence: null,
  disagreements: null,
  canonical: null,
  media: [],
  components: [],
  jobs: [],
  adapters: [],
  proposals: [],
  plans: [],
  comparisons: [],
  commits: [],
  mechanisms: [],
  mechanismSchema: null,
  validations: [],
  jobTimer: 0,
  selection: { mechanism: "", plan: "", validation: "", authorization: "" },
};
const DIAL_SWATCHES = [
  ["black", "#14171c"], ["blue", "#1c3f6e"], ["green", "#204436"],
  ["white", "#e9e6dd"], ["silver", "#c6c8cb"], ["salmon", "#c98d72"],
  ["burgundy", "#5a1f2a"], ["champagne", "#d8c49a"],
];
const AGENT_MODES = ["suggest", "approval", "safe", "autonomous"];
let activeTab = "spec";
let checkFilter = "all";
let sceneToken = 0;
let sceneTimer = 0;
let lastSceneSig = "";
// Tracks the newest *scheduled* signature, not just the installed one.  When a
// state flips away and back before the debounce fires, the pending request must
// target the latest revision instead of being left stale by an early equality
// check against the last installed scene.
let pendingSceneSig = "";
let toastTimer = 0;
let appliedRevision = 0;
let renderedRevision = 0;
const REVISIONED_POSTS = new Set([
  "/api/set", "/api/patch", "/api/lock", "/api/spec", "/api/reset",
  "/api/prompt", "/api/build", "/api/optimise/preview", "/api/agent/variant",
  "/api/agent/undo", "/api/agent/redo", "/api/agent/snapshot", "/api/agent/restore",
  "/api/movements/propose",
  "/api/reconstruction/compare", "/api/reconstruction/proposal",
  "/api/reconstruction/refine", "/api/reconstruction/commit",
  "/api/re/features/extract", "/api/re/vision/propose",
  "/api/re/geometry/compare", "/api/re/geometry/refine",
  "/api/re/geometry/plan", "/api/re/geometry/apply",
  "/api/re/validation/run", "/api/re/commit/final", "/api/re/rollback",
  "/api/intelligence/assembly/build", "/api/intelligence/apply",
  "/api/intelligence/rollback",
  "/api/engineering/interference", "/api/engineering/swept",
  "/api/chat/approve", "/api/chat/reject", "/api/agent/approve",
  "/api/agent/reject", "/api/chat", "/api/agent/run",
]);

const esc = (value) => String(value)
  .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
  .replaceAll('"', "&quot;");

/* --------------------------------------------------------------- markdown */
function mdInline(text) {
  let out = esc(text);
  out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
    '<a href="$2" target="_blank" rel="noreferrer noopener">$1</a>');
  return out;
}

function mdRow(line) {
  return String(line).trim().replace(/^\|/, "").replace(/\|$/, "").split("|")
    .map((cell) => cell.trim());
}

/* A deliberately small, escaped Markdown renderer: headings, lists, tables,
   fenced code, quotes, bold/italic/inline-code and safe http(s) links. */
function renderMarkdown(text) {
  const lines = String(text ?? "").replaceAll("\r\n", "\n").split("\n");
  const out = [];
  let para = [];
  let i = 0;
  const flush = () => {
    if (!para.length) return;
    out.push(`<p>${para.map(mdInline).join("<br>")}</p>`);
    para = [];
  };
  while (i < lines.length) {
    const line = lines[i];
    if (/^\s*```/.test(line)) {
      flush();
      const lang = line.trim().replace(/^```/, "").trim();
      const code = [];
      i += 1;
      while (i < lines.length && !/^\s*```/.test(lines[i])) {
        code.push(lines[i]);
        i += 1;
      }
      i += 1;
      out.push(`<pre><code${lang ? ` data-lang="${esc(lang)}"` : ""}>${esc(code.join("\n"))}</code></pre>`);
      continue;
    }
    if (/^\s*$/.test(line)) { flush(); i += 1; continue; }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      flush();
      const level = Math.min(6, heading[1].length + 2);
      out.push(`<h${level}>${mdInline(heading[2])}</h${level}>`);
      i += 1;
      continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      flush(); out.push("<hr>"); i += 1; continue;
    }
    if (/^\s*>\s?/.test(line)) {
      flush();
      const quote = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        quote.push(lines[i].replace(/^\s*>\s?/, ""));
        i += 1;
      }
      out.push(`<blockquote>${quote.map(mdInline).join("<br>")}</blockquote>`);
      continue;
    }
    if (/^\s*(?:\d+\.|[-*])\s+/.test(line)) {
      flush();
      const ordered = /^\s*\d+\./.test(line);
      const items = [];
      while (i < lines.length && /^\s*(?:\d+\.|[-*])\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*(?:\d+\.|[-*])\s+/, ""));
        i += 1;
      }
      const tag = ordered ? "ol" : "ul";
      out.push(`<${tag}>${items.map((item) => `<li>${mdInline(item)}</li>`).join("")}</${tag}>`);
      continue;
    }
    if (line.includes("|") && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1] || "")) {
      flush();
      const header = mdRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        rows.push(mdRow(lines[i]));
        i += 1;
      }
      out.push(`<table><thead><tr>${header.map((cell) => `<th>${mdInline(cell)}</th>`).join("")}</tr></thead><tbody>${
        rows.map((row) => `<tr>${row.map((cell) => `<td>${mdInline(cell)}</td>`).join("")}</tr>`).join("")
      }</tbody></table>`);
      continue;
    }
    para.push(line);
    i += 1;
  }
  flush();
  return out.join("");
}

const fmt = (value, digits = 2) => {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  const text = n.toFixed(digits);
  // Only trim zeros that belong to a fractional part: 90 with zero digits
  // must stay "90", not collapse to "9".
  return text.includes(".") ? text.replace(/0+$/, "").replace(/\.$/, "") : text;
};

const slug = (text) => String(text || "watch").toLowerCase()
  .replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "watch";

function currentSession() {
  try {
    let id = window.localStorage?.getItem("watchcad.session");
    if (!id) {
      id = `web-${Math.random().toString(36).slice(2, 10)}`;
      window.localStorage?.setItem("watchcad.session", id);
    }
    return id;
  } catch {
    return "default";
  }
}

function rememberSession(id) {
  if (!id) return;
  const previous = AGENT.sessionId ? String(AGENT.sessionId) : "";
  const next = String(id);
  const changed = Boolean(previous && previous !== next);
  if (changed) {
    // A different design session has its own monotonic revision sequence.
    appliedRevision = 0;
    renderedRevision = 0;
    // A cloned session can have an identical design signature.  Force a scene
    // reload so the viewer sees the new session identity instead of treating
    // the unchanged checksum as "already rendered".
    sceneToken += 1;
    clearTimeout(sceneTimer);
    pendingSceneSig = "";
    lastSceneSig = "";
    // A preview token belongs to the session that created it.
    DESIGN.previewToken += 1;
    DESIGN.previewId = "";
    // History version ids are session-local; do not offer a stale rollback.
    DESIGN.rollback = null;
    for (const id of ["btnClearPreview", "btnClearPreviewToolbar"]) {
      const clear = $(`#${id}`);
      if (clear) clear.hidden = true;
    }
    // References, calibrations and measurements are session-scoped evidence.
    REFERENCE.loaded = false;
    REFERENCE.items = [];
    REFERENCE.detail = null;
    REFERENCE.selected = "";
    REFERENCE.compare = null;
    REFERENCE.proposals = {};
    REFERENCE.error = "";
    REFERENCE.detailError = "";
    // A reverse-engineering project is bound to one canonical session.  Evidence
    // from the previous session must never be shown under a new one.
    RE.loaded = false;
    RE.loading = false;
    RE.busy = "";
    RE.error = "";
    RE.project = null;
    RE.workflow = null;
    RE.evidence = null;
    RE.disagreements = null;
    RE.canonical = null;
    RE.media = [];
    RE.components = [];
    for (const field of ["reverseProjectTitle", "reversePhysicalSubject",
      "reverseProjectGoal", "reverseAssetSource", "reverseAssetUnits",
      "reverseAssetCoordinateSystem"]) {
      const node = $(`#${field}`);
      if (node) node.value = "";
    }
  }
  AGENT.sessionId = id;
  try {
    window.localStorage?.setItem("watchcad.session", next);
  } catch { /* private mode: keep the in-memory value */ }
  if (changed) {
    // Invalidate in-flight loads before the new session's scene event arrives.
    viewerEvent("watchcad:session-changed", { session: next, previous });
  }
}

function withSession(url) {
  const separator = String(url).includes("?") ? "&" : "?";
  return `${url}${separator}session=${encodeURIComponent(currentSession())}`;
}

async function api(path, body) {
  let payload = body;
  if (payload !== undefined && REVISIONED_POSTS.has(path)
      && payload.expected_revision === undefined) {
    const revision = appliedRevision || Number(STATE?.revision || 0);
    if (revision > 0) payload = { ...payload, expected_revision: revision };
  }
  const options = payload === undefined ? { headers: {} } : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
  options.headers = options.headers || {};
  options.headers["X-WatchCAD-Session"] = currentSession();
  const response = await fetch(path, options);
  let data = {};
  try { data = await response.json(); } catch { /* empty response */ }
  try {
    Object.defineProperty(data, "__headers", {
      value: response.headers, enumerable: false, configurable: true,
    });
  } catch { /* non-extensible payload */ }
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function responseRevision(payload, name = "X-Design-Revision") {
  const raw = payload?.__headers?.get?.(name);
  const value = Number(raw);
  return Number.isFinite(value) ? value : 0;
}

function responseHeader(payload, name) {
  return String(payload?.__headers?.get?.(name) || "");
}

function livePreviewMeta() {
  return {
    session: currentSession(),
    revision: appliedRevision || Number(STATE?.revision || 0),
    checksum: String(STATE?.spec?.data?.derived?.checksum || ""),
    modification_id: String(STATE?.modification_id || ""),
    preview: false,
    preview_id: "",
  };
}

function revisionedUrl(path, revision) {
  if (!revision) return path;
  return `${path}${path.includes("?") ? "&" : "?"}revision=${revision}`;
}

function toast(message, bad = false) {
  const node = $("#toast");
  node.textContent = message;
  node.className = bad ? "on bad" : "on";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.className = ""; }, 3200);
}

function setLoading(on, text = "solving geometry") {
  const node = $("#loading");
  if (!node) return;
  node.classList.toggle("on", Boolean(on));
  if (on && text) node.lastElementChild.innerHTML = `<div class="spinner"></div>${esc(text)}`;
}

function getPath(obj, path) {
  return path.split(".").reduce((node, key) =>
    (node && typeof node === "object" ? node[key] : undefined), obj);
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  $("#btnParse").addEventListener("click", () => sendChat());
  $("#prompt").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendChat();
    }
  });
  $("#btnSave").addEventListener("click", saveSpec);
  $("#btnLoad").addEventListener("click", () => $("#fileLoad").click());
  $("#fileLoad").addEventListener("change", loadSpecFile);
  $("#btnNew").addEventListener("click", resetSpec);
  $("#btnBuildTop").addEventListener("click", buildPackage);
  $("#btnStop").addEventListener("click", stopRun);
  $("#btnUndo").addEventListener("click", undoTurn);
  $("#btnRedo").addEventListener("click", redoTurn);
  $("#btnHistory").addEventListener("click", openHistoryModal);
  $("#btnChats").addEventListener("click", toggleChatHistory);
  $("#btnNewChat").addEventListener("click", newChat);
  $("#btnSettings").addEventListener("click", toggleSettings);
  $("#btnSettingsBack")?.addEventListener("click", () =>
    setWorkspace(WORKSPACE.previous || "design"));
  $("#btnNavToggle")?.addEventListener("click", toggleNav);
  $("#btnProviders").addEventListener("click", openProviders);
  $("#btnProviderSettings").addEventListener("click", openProviders);
  $("#btnProviderTest").addEventListener("click", testProvider);
  $("#btnProviderSave").addEventListener("click", saveProvider);
  $("#btnProviderRemove").addEventListener("click", removeProvider);
  $("#providerModal").addEventListener("click", (event) => {
    if (event.target === event.currentTarget) closeProviders();
  });
  for (const id of ["movementModal", "historyModal", "compareModal"]) {
    $(`#${id}`)?.addEventListener?.("click", (event) => {
      if (event.target === event.currentTarget) hideModal(id);
    });
  }
  $("#btnVariations").addEventListener("click", generateVariations);
  $("#btnAppearanceAnalyse")?.addEventListener("click", analyseAppearanceReference);
  $("#btnAppearanceApply")?.addEventListener("click", applyAppearanceProposal);
  $("#btnImageBuild")?.addEventListener("click", convertReferenceImage);
  $("#btnImageBuildApply")?.addEventListener("click", loadImageBuildDesign);
  $("#btnDesignPrompt").addEventListener("click", describeFromReference);
  $("#btnDesignRef").addEventListener("click", () => $("#designReference").click());
  $("#designReference").addEventListener("change", (event) => {
    uploadDesignReferenceFiles(event.target?.files);
    if (event.target) event.target.value = "";
  });
  $("#designPanel").addEventListener("change", onDesignChange);
  $("#btnIntelResearch")?.addEventListener("click", runIntelResearch);
  $("#btnIntelSynthesise")?.addEventListener("click", runIntelAssembly);
  $("#btnIntelReports")?.addEventListener("click", showIntelReports);
  $("#btnIntelApply")?.addEventListener("click", applyIntelResearch);
  $("#btnIntelRollback")?.addEventListener("click", rollbackIntelResearch);
  $("#btnNewDesign")?.addEventListener("click", newDesign);
  $("#btnNewDesignTop")?.addEventListener("click", newDesign);
  $("#btnLibraryUndo")?.addEventListener("click", undoLibraryOpen);
  $("#btnRefreshDesigns")?.addEventListener("click", async () => {
    LIBRARY.loaded = false;
    await loadLibrary(true);
    toast("design library refreshed");
  });
  bindInspector();
  $("#btnOptimise").addEventListener("click", runOptimisation);
  ["optimiseAxisX", "optimiseAxisY"].forEach((id) => {
    $(`#${id}`)?.addEventListener("change", () => {
      const x = $("#optimiseAxisX")?.value;
      const y = $("#optimiseAxisY")?.value;
      if (!x || !y || x === y) return;
      DESIGN.optimiseAxes = [x, y];
      if (DESIGN.optimisation) runOptimisation();
    });
  });
  $("#btnClearPreview")?.addEventListener("click", clearCandidatePreview);
  $("#btnClearPreviewToolbar")?.addEventListener("click", clearCandidatePreview);
  $("#engineeringMore")?.addEventListener("change", (event) => {
    const value = event.target.value;
    if (!value) return;
    if (value === "movement") { openMovementModal(); event.target.value = ""; return; }
    switchTab(value);
    event.target.value = "";
  });
  document.addEventListener("submit", (event) => {
    if (!event.target?.dataset?.engineeringForm) return;
    event.preventDefault();
    saveEngineeringForm(event.target);
  });
  $("#btnExpandTree")?.addEventListener("click", () => setTreeExpanded(true));
  $("#btnCollapseTree")?.addEventListener("click", () => setTreeExpanded(false));
  $("#componentSearch")?.addEventListener("input", (event) => {
    TREE.query = String(event.target.value || "").trim().toLowerCase();
    renderComponentTree();
  });
  $("#btnSnapshot")?.addEventListener("click", createSnapshot);
  $("#btnRefreshVersions")?.addEventListener("click", loadVersions);
  $("#btnAddReference")?.addEventListener("click", () => $("#referenceUpload")?.click?.());
  $("#referenceUpload")?.addEventListener("change", (event) => {
    const file = event.target?.files?.[0];
    uploadReferenceFile(file);
    if (event.target) event.target.value = "";
  });
  $("#btnRefreshReferences")?.addEventListener("click", async () => {
    REFERENCE.loaded = false;
    await loadReferences(true);
    toast("references refreshed");
  });
  $("#btnReverseNewProject")?.addEventListener("click", createReverseProject);
  $("#btnReverseSaveProject")?.addEventListener("click", saveReverseProject);
  $("#btnReverseRefresh")?.addEventListener("click", async () => {
    await loadReverseProject(true);
    toast("reverse-engineering evidence refreshed");
  });
  $("#btnReverseAddAsset")?.addEventListener("click", () => $("#reverseAssetUpload")?.click?.());
  $("#reverseAssetUpload")?.addEventListener("change", (event) => {
    const file = event.target?.files?.[0];
    ingestReverseAsset(file);
    if (event.target) event.target.value = "";
  });
  $("#btnReverseMediaIngest")?.addEventListener("click", () => $("#reverseMediaUpload")?.click?.());
  $("#reverseMediaUpload")?.addEventListener("change", (event) => {
    const file = event.target?.files?.[0];
    ingestReverseMedia(file);
    if (event.target) event.target.value = "";
  });
  $("#btnReverseExport")?.addEventListener("click", exportReverseEvidence);
  $("#btnReverseFeatures")?.addEventListener("click", extractReverseFeatures);
  $("#btnReverseVisionPropose")?.addEventListener("click", proposeReverseVision);
  $("#btnReverseFeatureJob")?.addEventListener("click", () => startReverseJob("feature_extraction"));
  $("#btnReverseVisionJob")?.addEventListener("click", () => startReverseJob("vision_proposal"));
  $("#btnReverseJobRefresh")?.addEventListener("click", async () => {
    RE.loaded = false;
    await loadReverseProject(true);
    toast("reverse-engineering jobs refreshed");
  });
  $("#btnReverseAlignment")?.addEventListener("click", alignReverseViews);
  $("#btnReverseCompare")?.addEventListener("click", compareReverseGeometry);
  $("#btnReversePlan")?.addEventListener("click", planReverseGeometry);
  $("#btnReverseRefine")?.addEventListener("click", refineReverseGeometry);
  $("#btnReversePlanApprove")?.addEventListener("click", approveReversePlan);
  $("#btnReversePlanApply")?.addEventListener("click", applyReversePlan);
  $("#btnReverseMechanismBuild")?.addEventListener("click", buildReverseMechanism);
  $("#btnReverseMechanismReview")?.addEventListener("click", reviewReverseMechanism);
  $("#btnReverseValidationRun")?.addEventListener("click", runReverseValidation);
  $("#btnReverseValidationReview")?.addEventListener("click", reviewReverseValidation);
  $("#btnReverseFinalCommit")?.addEventListener("click", commitReverseFinal);
  $("#btnReverseRollback")?.addEventListener("click", rollbackReverseCommit);
  $("#reversePlanSelect")?.addEventListener("change", (event) => {
    RE.selection.plan = String(event.target.value || "");
    renderReverseGeometry();
  });
  $("#reverseMechanismGraph")?.addEventListener("change", (event) => {
    RE.selection.mechanism = String(event.target.value || "");
    renderReverseMechanics();
  });
  $("#reverseMechanismTargetType")?.addEventListener("change", renderReverseMechanics);
  $("#reverseValidationSelect")?.addEventListener("change", (event) => {
    RE.selection.validation = String(event.target.value || "");
    renderReverseValidation();
  });
  $("#reverseAuthorizationSelect")?.addEventListener("change", (event) => {
    RE.selection.authorization = String(event.target.value || "");
    renderReverseValidation();
  });
  $("#referenceDetail")?.addEventListener("submit", onReferenceSubmit);
  $("#referenceDetail")?.addEventListener("click", onReferenceClick);
  $("#referenceDetail")?.addEventListener("change", (event) => {
    if (!event.target?.matches?.("[data-reference-review-check]")) return;
    REFERENCE.reviewed = Boolean(event.target.checked);
    renderReferenceDetail();
  });
  $("#btnMovementSearch").addEventListener("click", loadMovementList);
  $("#movementSearch").addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); loadMovementList(); }
  });
  $("#movementMaker").addEventListener("change", loadMovementList);
  $("#movementType").addEventListener("change", loadMovementList);
  $("#movementMaxThickness")?.addEventListener("change", loadMovementList);
  $("#movementUnknown").addEventListener("change", loadMovementList);
  $("#btnAttach").addEventListener("click", () => $("#chatImages").click());
  $("#chatImages").addEventListener("change", attachImages);
  $("#conversationSearch").addEventListener("input", (event) => {
    loadConversations(event.target.value || "");
  });
  $("#settingsBox").addEventListener("click", (event) => {
    if (event.target.closest("[data-settings-save]")) saveSettings();
  });
  $("#autonomy").addEventListener("change", (event) => {
    try { window.localStorage?.setItem("watchcad.autonomy", event.target.value); } catch { /* ignore */ }
    toast(`mode: ${event.target.value}`);
  });
  $("#examples").addEventListener("click", (event) => {
    const button = event.target.closest("[data-preset]");
    if (!button) return;
    const prompt = IDEAS[button.dataset.preset];
    if (prompt) sendChat(prompt);
  });
  $("#specForm").addEventListener("change", onFieldChange);
  $("#specForm").addEventListener("click", onFieldStep);
  $("#explode").addEventListener("input", (event) => {
    setExplodeValue(Number(event.target.value), true);
  });
  const quality = $("#renderQuality");
  if (quality) {
    try { quality.value = window.localStorage?.getItem("watchcad.renderQuality") || "high"; }
    catch { quality.value = "high"; }
    quality.addEventListener("change", (event) => {
      viewerEvent("watchcad:quality", { name: event.target.value });
      if (!window.WatchCAD3D?.available) {
        renderGroupToggles(V.tree);
        requestRender();
      }
      toast(`render: ${event.target.value}`);
    });
  }
  const background = $("#renderBackground");
  if (background) {
    try { background.value = window.localStorage?.getItem("watchcad.background") || "studio"; }
    catch { background.value = "studio"; }
    background.addEventListener("change", (event) => {
      viewerEvent("watchcad:background", { name: event.target.value });
    });
  }
  document.addEventListener("click", onGlobalClick);
  document.addEventListener("keydown", onGlobalKeydown);
  setupViewer();
  restorePanels();
  restoreDock();
  try { setNavCollapsed(window.localStorage?.getItem("watchcad.nav.collapsed") === "1"); }
  catch { setNavCollapsed(false); }
  bindViewerBridge();
  try {
    setWorkspace(window.localStorage?.getItem("watchcad.workspace") || "design");
  } catch {
    setWorkspace("design");
  }
  try {
    const savedMode = window.localStorage?.getItem("watchcad.autonomy");
    if (AGENT_MODES.includes(savedMode)) $("#autonomy").value = savedMode;
  } catch { /* private mode or a non-browser harness */ }

  try {
    const [schema, state, components] = await Promise.all([
      api("/api/schema"), api("/api/state"),
      api("/api/components").catch(() => ({ components: [] })),
    ]);
    SCHEMA = schema;
    STATE = state;
    // /api/state identifies the session that produced this snapshot.  Record it
    // before any edits so later conversation switches are recognised as real
    // session changes and can invalidate in-flight scene loads.
    rememberSession(state.session?.session_id || currentSession());
    appliedRevision = Number(state.revision || 0) || appliedRevision;
    // First launch: the canonical server default is already the source-grounded
    // Vantara study. Older browser profiles may still hold a generic seed, so
    // migrate those once to the current flagship. Non-browser harnesses keep the
    // server default untouched.
    try {
      const seeded = window.localStorage?.getItem("watchcad.seed-vantara");
      const name = state.spec?.data?.meta?.name || "";
      if (document.body && !seeded) {
        let migrated = /vantara/i.test(name);
        if (!migrated) {
          const flagship = await api("/api/reset", {
            starter: "jacob-opera-vantara",
          });
          if (flagship?.spec) {
            STATE = flagship;
            rememberSession(flagship.session?.session_id || currentSession());
            appliedRevision = Number(flagship.revision || 0) || appliedRevision;
            LIBRARY.loaded = false;
            migrated = true;
          }
        }
        // Record the migration even when the server default was already the
        // flagship.  Otherwise the flag is never written and every later
        // reload of another starter is forced back to Vantara.
        if (migrated) window.localStorage?.setItem("watchcad.seed-vantara", "1");
      }
    } catch { /* a read-only harness keeps the server default */ }
    IDEAS = Object.fromEntries((schema.ideas || []).map((item) => [item.id, item.prompt]));
    setComponents(components);
    renderExamples();
    await initChat();
    renderAll();
    ensureViewerSize();
    await loadScene(true);
    setViewFromHash();
    // Workspace restoration happens before the canonical session is known.  Load
    // the reverse-engineering snapshot only after the session has settled.
    if (document.body?.dataset?.workspace === "reverse") await loadReverseProject(true);
  } catch (error) {
    toast(`cannot reach the engine: ${error.message}`, true);
  }
}

function renderAll() {
  renderHeader();
  renderFacts();
  renderSpec();
  renderChecks();
  renderPackage();
  renderChat();
  renderAgent();
  renderDesignPanel();
  renderInspector();
  renderOptimisation();
  renderCritic();
  renderMovement();
  renderComponentTree();
  renderVerificationDock();
  renderReferences();
  renderEngineeringViews();
  renderReverse();
  renderTimelineDock();
  renderComparisonDock();
}

function applyState(state, options = {}) {
  if (!state || !state.spec) return false;
  if (state.session?.session_id) rememberSession(state.session.session_id);
  const revision = Number(state.revision || responseRevision(state) || 0);
  if (revision && revision < appliedRevision) return false;
  const previous = STATE && STATE.spec && STATE.spec.data.derived
    ? STATE.spec.data.derived.checksum : "";
  const previousRevision = appliedRevision;
  STATE = state;
  if (revision) appliedRevision = revision;
  const checksum = state.spec?.data?.derived?.checksum || "";
  if (checksum !== previous) invalidateEngineering();
  renderHeader();
  renderFacts();
  renderChecks();
  renderPackage();
  if (options.spec === false) syncFormValues();
  else renderSpec();
  renderDesignPanel();
  renderInspector();
  renderOptimisation();
  renderCritic();
  renderMovement();
  renderComponentTree();
  renderVerificationDock();
  if (activeTab === "references") renderReferences();
  renderEngineeringViews();
  if (document.body?.dataset?.workspace === "reverse" && RE.loaded && !RE.busy
      && (checksum !== previous || revision !== previousRevision)) {
    // The canonical binding is read-only but its revision/checksum must stay
    // accurate when the user edits the design in another workspace.  An in-flight
    // RE action refreshes reports itself after applyState() returns; starting a
    // second unawaited load here would race it and clear RE.busy too early.
    loadReverseProject(true);
  }
  if (options.scene !== false
      && (checksum !== previous || revision !== previousRevision)) scheduleScene();
  renderSessionChip();
  if (state.render) {
    viewerEvent("watchcad:render-status", state.render);
    if (state.render.status === "failed" && state.render.error) {
      toast(`render failed: ${String(state.render.error).slice(0, 140)}`, true);
    }
  }
  return true;
}

/* ---------------------------------------------------------- workspaces */
const WORKSPACE_COPY = {
  design: {
    label: "Design Studio",
    hint: "Shape the design; every edit is solved and rebuilt.",
  },
  engineering: {
    label: "Engineering Studio",
    hint: "Inspect the canonical mesh, constraints and movement fit.",
  },
  optimise: {
    label: "Optimisation Lab",
    hint: "Compare deterministic candidates; nothing applies without confirmation.",
  },
  mydesigns: {
    label: "My Designs",
    hint: "Every card is a canonical specification; open one to continue.",
  },
  settings: {
    label: "Settings",
    hint: "Model endpoints and research options; keys stay in the provider vault.",
  },
  // Sixth workspace: keep the existing 1-5 shortcuts stable.
  reverse: {
    label: "Reverse Engineering",
    hint: "Group physical evidence, review uncertainty and bind it to the shared design session.",
  },
};
const WORKSPACES = Object.keys(WORKSPACE_COPY);

function setWorkspace(name) {
  const next = WORKSPACES.includes(name) ? name : "design";
  const current = String(document.body?.dataset?.workspace || "");
  if (current && current !== next) {
    WORKSPACE.previous = current === "settings" ? (WORKSPACE.previous || "design") : current;
  }
  if (document.body?.dataset) document.body.dataset.workspace = next;
  $$("#workspaces button").forEach((button) =>
    button.classList.toggle("active", button.dataset.workspace === next));
  const copy = WORKSPACE_COPY[next];
  const label = $("#workspaceLabel");
  const hint = $("#workspaceHint");
  if (label) label.textContent = copy.label;
  if (hint) hint.textContent = copy.hint;
  try { window.localStorage?.setItem("watchcad.workspace", next); } catch { /* ignore */ }
  if (next === "settings") {
    // Settings is a standalone page: no assistant drawer or inspector context
    // is needed to reach it, and incompatible overlays are closed.
    toggleAiDrawer(false);
    if ($("#chatSidebar")) $("#chatSidebar").hidden = true;
    for (const id of ["movementModal", "historyModal", "compareModal"]) {
      if ($(`#${id}`)?.hidden === false) hideModal(id);
    }
    CHAT.settingsOpen = true;
    const box = $("#settingsBox");
    if (box) box.hidden = false;
    loadSettings();
  } else {
    if (CHAT.settingsOpen) {
      CHAT.settingsOpen = false;
      const box = $("#settingsBox");
      if (box) box.hidden = true;
    }
  }
  if (next === "design") renderDesignPanel();
  if (next === "optimise") { renderOptimisation(); renderComparisonDock(); }
  if (next === "engineering") { renderVerificationDock(); loadEngineeringViews(); }
  if (next === "mydesigns") renderMyDesigns();
  if (next === "reverse") {
    renderReverse();
    // The initial workspace restore runs before boot has identified the
    // canonical session; boot reloads it once /api/state is available.
    if (STATE) loadReverseProject();
    scheduleReverseJobPolling();
  } else if (typeof scheduleReverseJobPolling === "function") {
    scheduleReverseJobPolling();
  }
  if (next !== "mydesigns" && next !== "settings") { ensureViewerSize(); requestRender(); }
}

/* The primary rail can collapse to icon-only mode.  The preference survives a
   reload; the grid column follows the body class so the viewport resizes with
   the rail instead of being overdrawn by it. */
function setNavCollapsed(collapsed) {
  const value = Boolean(collapsed);
  WORKSPACE.navCollapsed = value;
  if (document.body?.classList) document.body.classList.toggle("nav-collapsed", value);
  const rail = $("#navRail");
  rail?.classList?.toggle("collapsed", value);
  const button = $("#btnNavToggle");
  if (button) {
    button.setAttribute?.("aria-expanded", String(!value));
    button.setAttribute?.("aria-label", value ? "Expand navigation" : "Collapse navigation");
    button.title = value ? "Expand navigation (icons and labels)" : "Collapse navigation (icons only)";
    const icon = $(".nav-icon", button);
    if (icon) icon.textContent = value ? "⇥" : "⇤";
    const text = $(".nav-text", button);
    if (text) text.textContent = value ? "Expand" : "Collapse";
  }
  try { window.localStorage?.setItem("watchcad.nav.collapsed", value ? "1" : ""); } catch { /* ignore */ }
  ensureViewerSize();
  requestRender();
}

function toggleNav() { setNavCollapsed(!WORKSPACE.navCollapsed); }

/* -------------------------------------------------- engineering workbench */
const ENGINEERING_VIEWS = ["materials", "assembly", "clearance", "readiness"];

function invalidateEngineering() {
  for (const key of ["assembly", "interference", "swept", "tolerances",
    "readiness", "reports"]) ENGINEERING[key] = null;
  ENGINEERING.selectedIssue = null;
}

function engineeringStatus(value) {
  const map = {
    pass: ["Passed", "good"],
    review: ["Failed · review", "bad"],
    fail: ["Failed", "bad"],
    unknown: ["Not checked · truncated", "warn"],
    pending: ["Not checked", "dim"],
    manual_pending: ["Manual approval required", "warn"],
    blocked: ["Blocked by earlier stage", "bad"],
    met: ["Met", "good"],
  };
  const [label, cls] = map[String(value || "")] || ["Not checked", "dim"];
  return `<span class="eng-status ${cls}">${esc(label)}</span>`;
}

async function loadEngineeringViews(name = "all") {
  const targets = name === "all" ? ENGINEERING_VIEWS : [name];
  const jobs = [];
  if (targets.includes("assembly") && !ENGINEERING.assembly
      && !ENGINEERING.loading.assembly) {
    ENGINEERING.loading.assembly = true;
    jobs.push(api(withSession("/api/engineering/assembly"))
      .then((data) => { ENGINEERING.assembly = data; renderAssembly(); })
      .catch((error) => { ENGINEERING.error.assembly = error.message; renderAssembly(); })
      .finally(() => { ENGINEERING.loading.assembly = false; }));
  }
  if (targets.includes("clearance")) {
    if (!ENGINEERING.interference && !ENGINEERING.loading.interference) {
      ENGINEERING.loading.interference = true;
      jobs.push(api("/api/engineering/interference", {
        clearance_mm: ENGINEERING.clearanceMm,
        include_expected: ENGINEERING.includeExpected,
      }).then((data) => { ENGINEERING.interference = data.report || null; renderClearance(); })
        .catch((error) => { ENGINEERING.error.interference = error.message; renderClearance(); })
        .finally(() => { ENGINEERING.loading.interference = false; }));
    }
    if (!ENGINEERING.swept && !ENGINEERING.loading.swept) {
      ENGINEERING.loading.swept = true;
      jobs.push(api("/api/engineering/swept", {
        clearance_mm: ENGINEERING.clearanceMm,
        angles_deg: [0, 45, 90, 135, 180, 225, 270, 315],
      }).then((data) => { ENGINEERING.swept = data.report || null; renderClearance(); })
        .catch((error) => { ENGINEERING.error.swept = error.message; renderClearance(); })
        .finally(() => { ENGINEERING.loading.swept = false; }));
    }
    if (!ENGINEERING.tolerances && !ENGINEERING.loading.tolerances) {
      ENGINEERING.loading.tolerances = true;
      jobs.push(api(withSession("/api/engineering/tolerances"))
        .then((data) => { ENGINEERING.tolerances = data; renderClearance(); })
        .catch((error) => { ENGINEERING.error.tolerances = error.message; renderClearance(); })
        .finally(() => { ENGINEERING.loading.tolerances = false; }));
    }
  }
  if (targets.includes("readiness")) {
    if (!ENGINEERING.readiness && !ENGINEERING.loading.readiness) {
      ENGINEERING.loading.readiness = true;
      jobs.push(api(withSession("/api/engineering/readiness"))
        .then((data) => { ENGINEERING.readiness = data.readiness || null; renderReadiness(); })
        .catch((error) => { ENGINEERING.error.readiness = error.message; renderReadiness(); })
        .finally(() => { ENGINEERING.loading.readiness = false; }));
    }
    if (!ENGINEERING.reports) {
      jobs.push(api(withSession("/api/engineering/reports?kind=manual_approval"))
        .then((data) => { ENGINEERING.reports = data.reports || []; renderReadiness(); })
        .catch(() => { ENGINEERING.reports = []; }));
    }
  }
  await Promise.all(jobs);
  renderEngineeringViews();
}

function renderEngineeringViews() {
  renderMaterials();
  renderAssembly();
  renderClearance();
  renderReadiness();
}

function renderMaterials() {
  const holder = $("#materialsBody");
  if (!holder || !STATE || !SCHEMA) return;
  const spec = STATE.spec.data || {};
  const provenance = STATE.spec.provenance || {};
  const paths = [];
  for (const fields of Object.values(SCHEMA.groups || {})) {
    for (const field of fields || []) {
      if (/material|finish|colou?r|lume|index_material/.test(field.path || "")) {
        paths.push(field);
      }
    }
  }
  const rows = paths.map((field) => {
    const note = provenance[field.path]?.note || provenance[field.path]?.source || "";
    const tag = provenance[field.path]?.tag || "default";
    return `<div class="eng-row"><span>${esc(field.path)}</span>
      <b>${esc(String(getPath(spec, field.path) ?? "—"))}</b>
      <span class="provenance ${esc(tag)}">${esc(tag)}</span>
      <small>${esc(note)}</small></div>`;
  }).join("");
  holder.innerHTML = `<div class="eng-section">
    <header class="eng-section-head"><span class="eyebrow">Canonical fields</span>
      <h3>Materials and provenance</h3></header>
    <p class="eng-note">Values below come from the canonical specification. Tags describe
      where each value came from; a default value is not a verified material choice.</p>
    <div class="eng-rows">${rows || `<div class="empty-note">No material fields available.</div>`}</div>
    <div class="eng-actions"><button class="btn small" data-tool="movement-dialog">Inspect calibre provenance</button></div>
  </div>`;
}

function renderAssembly() {
  const holder = $("#assemblyBody");
  if (!holder) return;
  const report = ENGINEERING.assembly;
  if (ENGINEERING.loading.assembly && !report) {
    holder.innerHTML = `<div class="empty-note">Reading the assembly report…</div>`;
    return;
  }
  if (!report) {
    holder.innerHTML = `<div class="empty-note">${esc(ENGINEERING.error.assembly || "Assembly data is unavailable.")}</div>`;
    return;
  }
  const parts = report.parts || [];
  const selectedName = ENGINEERING.selectedPart || "";
  const selected = parts.find((part) => part.name === selectedName);
  const groups = new Map();
  for (const part of parts) {
    const parent = part.functional_parent || "root";
    if (!groups.has(parent)) groups.set(parent, []);
    groups.get(parent).push(part);
  }
  const tree = [...groups.entries()].map(([parent, children]) => `<div class="eng-group">
    <div class="eng-group-head"><b>${esc(parent)}</b><span>${children.length} part${children.length === 1 ? "" : "s"}</span></div>
    ${children.map((part) => `<button type="button" class="eng-part${part.name === selectedName ? " active" : ""}"
        data-assembly-part="${esc(part.name)}" aria-pressed="${part.name === selectedName}">
        <span>${esc(part.name)}</span><small>${esc(part.role)}</small></button>`).join("")}
  </div>`).join("");
  const detail = selected ? `<div class="eng-detail">
    <h4>${esc(selected.name)}</h4>
    <div class="eng-detail-grid">
      <span>Role</span><b>${esc(selected.role)}</b>
      <span>Functional parent</span><b>${esc(selected.functional_parent)}</b>
      <span>Material</span><b>${esc(selected.material || "—")}</b>
      <span>Triangles</span><b>${metric(selected.triangles || 0, 0)}</b>
      <span>Position (mm)</span><b>${(selected.approx_position_mm || []).map((v) => metric(v, 2)).join(", ")}</b>
      <span>Bounds (mm)</span><b>${(selected.bounds_mm?.size || []).map((v) => metric(v, 2)).join(" × ")}</b>
    </div>
    <p class="eng-note">${esc(selected.pose_source || "")}</p>
  </div>` : `<div class="empty-note">Select a part to inspect its measured mesh envelope and grouping.</div>`;
  const orphanRoles = parts.filter((part) => part.functional_parent === "root"
    && part.role !== "case").map((part) => part.name);
  const missing = orphanRoles.length
    ? `<div class="eng-issue"><b>Unmapped grouping</b><span>${esc(orphanRoles.join(", "))} has no functional parent in the report.</span></div>`
    : `<div class="eng-note">Every reported part has a functional grouping hint.</div>`;
  holder.innerHTML = `<div class="eng-section">
    <header class="eng-section-head"><span class="eyebrow">${metric(report.part_count || parts.length, 0)} parts</span>
      <h3>Assembly hierarchy</h3></header>
    <div class="eng-actions"><button class="btn small" data-engineering-action="explode">Exploded view</button>
      <button class="btn small ghost" data-engineering-action="collapse-explode">Reset view</button></div>
    <p class="eng-note">Functional parents are grouping hints from the mesh report, not validated mechanical joints.</p>
    <div class="eng-split"><div class="eng-tree">${tree || `<div class="empty-note">No parts reported.</div>`}</div>${detail}</div>
    <div class="eng-missing"><b>Relationship gaps</b>${missing}</div>
    <ul class="eng-limits">${(report.notes || []).map((note) => `<li>${esc(note)}</li>`).join("")}</ul>
  </div>`;
}

function highlightIssueParts(raw) {
  const names = String(raw || "").split("|").filter(Boolean);
  if (!names.length) return;
  selectPartByName(names[0]);
  const rest = names.slice(1).join(" and ");
  toast(rest ? `highlighted ${names[0]}; also check ${rest}` : `highlighted ${names[0]}`);
}

function renderClearance() {
  const holder = $("#clearanceBody");
  if (!holder) return;
  const interference = ENGINEERING.interference;
  const swept = ENGINEERING.swept;
  const tolerances = ENGINEERING.tolerances;
  const check = interference?.summary || {};
  const sweep = swept?.summary || {};
  const conflicts = (interference?.pairs || []).map((pair, index) => ({ pair, index }))
    .filter((row) => row.pair.action === "review"
      && (row.pair.narrow_phase || {}).intersection_detected);
  const rows = (interference?.pairs || []).slice(0, 80).map((pair, index) => {
    const narrow = pair.narrow_phase || {};
    const status = narrow.intersection_detected ? "Failed" : pair.expected_interface ? "Expected" : "Passed";
    const cls = narrow.intersection_detected ? "bad" : pair.expected_interface ? "warn" : "good";
    return `<tr><td>${esc(pair.a)}</td><td>${esc(pair.b)}</td>
      <td>${esc(pair.aabb_relation)}</td>
      <td>${pair.aabb_distance_mm === undefined ? "—" : metric(pair.aabb_distance_mm, 3)}</td>
      <td>${narrow.tested_pairs === undefined ? "not sampled" : `${metric(narrow.tested_pairs, 0)} pairs${narrow.truncated ? " · truncated" : ""}`}</td>
      <td><span class="eng-status ${cls}">${status}</span></td>
      <td><button class="btn small ghost" data-engineering-highlight="${esc(pair.a)}|${esc(pair.b)}">Show</button></td></tr>`;
  }).join("");
  const issues = conflicts.length ? conflicts.map(({ pair }) => `<div class="eng-issue">
    <b>${esc(pair.a)} ↔ ${esc(pair.b)}</b>
    <span>${esc(pair.roles.join(" / "))} · AABB ${esc(pair.aabb_relation)} ·
      ${metric(pair.aabb_distance_mm || 0, 3)} mm · sampled intersection</span>
    <button class="btn small" data-engineering-highlight="${esc(pair.a)}|${esc(pair.b)}">Highlight parts</button>
  </div>`).join("") : `<div class="eng-note">No sampled intersections were reported.</div>`;
  const contacts = (swept?.contacts || []).map((entry) => `<div class="eng-issue">
    <b>${esc(entry.hand)} ↔ ${esc(entry.obstacle)}</b>
    <span>${metric(entry.angle_deg, 0)}° · ${esc(entry.aabb_relation)}</span>
    <button class="btn small" data-engineering-highlight="${esc(entry.hand)}|${esc(entry.obstacle)}">Highlight parts</button>
  </div>`).join("") || `<div class="eng-note">No hand sweeps reported a sampled contact.</div>`;
  const entries = (tolerances?.entries || []).map((entry) => `<div class="eng-row">
    <span>${esc(entry.path)}</span><b>${metric(entry.nominal_mm, 2)} mm</b>
    <span>+${metric(entry.plus_mm, 2)} / −${metric(entry.minus_mm, 2)}</span>
    <span>[${metric(entry.lower_mm, 2)}, ${metric(entry.upper_mm, 2)}]</span></div>`).join("");
  const toleranceFields = (tolerances?.critical_paths || []).map((path) => {
    const entry = (tolerances.entries || []).find((row) => row.path === path);
    const nominal = STATE?.spec?.data ? getPath(STATE.spec.data, path) : null;
    return `<label>${esc(path)} <small>nominal ${nominal === null || nominal === undefined ? "—" : `${metric(nominal, 2)} mm`}</small>
      <span class="tol-inputs"><input type="number" step="0.01" min="0" name="plus:${esc(path)}" value="${entry ? esc(entry.plus_mm) : "0"}"> +
        <input type="number" step="0.01" min="0" name="minus:${esc(path)}" value="${entry ? esc(entry.minus_mm) : "0"}"></span></label>`;
  }).join("");
  const limits = (tolerances?.stale) ? `<p class="eng-warning">Stored tolerances were recorded against a different specification revision. Re-enter them before relying on the limits.</p>` : "";
  holder.innerHTML = `<div class="eng-section">
    <header class="eng-section-head"><span class="eyebrow">Sampled diagnostics</span><h3>Clearance and interference</h3></header>
    <div class="eng-controls">
      <label>Clearance (mm) <input id="engClearance" type="number" min="0" max="5" step="0.01" value="${esc(ENGINEERING.clearanceMm)}"></label>
      <label class="checkline"><input id="engIncludeExpected" type="checkbox" ${ENGINEERING.includeExpected ? "checked" : ""}> Include expected contacts</label>
      <button class="btn small" data-engineering-action="run-interference">Run interference</button>
      <button class="btn small" data-engineering-action="run-swept">Run swept check</button>
    </div>
    <div class="eng-chips">${engineeringStatus(check.status)}<span class="chip">${metric(check.broad_phase_pairs || 0, 0)} pairs</span>
      <span class="chip">${metric(check.expected_contact_pairs || 0, 0)} expected</span>
      <span class="chip ${check.approximate_intersections ? "bad" : ""}">${metric(check.approximate_intersections || 0, 0)} sampled intersections</span>
      ${engineeringStatus(sweep.status)}<span class="chip">${metric(sweep.contact_count || 0, 0)} sweep contacts</span></div>
    <div class="eng-issues"><b>Issues</b>${issues}</div>
    <div class="eng-issues"><b>Hand sweep contacts</b>${contacts}</div>
    <div class="eng-table-wrap"><table class="eng-table"><thead><tr><th>A</th><th>B</th><th>AABB</th><th>Gap</th><th>Narrow phase</th><th>Status</th><th></th></tr></thead>
      <tbody>${rows || `<tr><td colspan="7">${ENGINEERING.loading.interference ? "Running analysis…" : "No report available."}</td></tr>`}</tbody></table></div>
    <ul class="eng-limits">${(interference?.limitations || []).concat(swept?.limitations || []).map((note) => `<li>${esc(note)}</li>`).join("")}</ul>
  </div>
  <div class="eng-section">
    <header class="eng-section-head"><span class="eyebrow">Declared values</span><h3>Tolerance entry</h3></header>
    <p class="eng-note">The verifier models seven interfaces at ±0.04 mm each. Limits below are
      nominal ± declared tolerance; no per-feature solid stack is claimed.</p>
    ${limits}
    <div class="eng-rows">${entries || `<div class="empty-note">No tolerance entries recorded.</div>`}</div>
    <form class="eng-form" data-engineering-form="tolerances">
      ${toleranceFields}
      <button class="btn small primary" type="submit">Save tolerances</button>
    </form>
  </div>`;
}

function renderReadiness() {
  const holder = $("#readinessBody");
  if (!holder) return;
  const report = ENGINEERING.readiness;
  if (ENGINEERING.loading.readiness && !report) {
    holder.innerHTML = `<div class="empty-note">Reading readiness evidence…</div>`;
    return;
  }
  if (!report) {
    holder.innerHTML = `<div class="empty-note">${esc(ENGINEERING.error.readiness || "Readiness evidence is unavailable.")}</div>`;
    return;
  }
  const stages = (report.stages || []).map((stage) => {
    const evidence = (stage.evidence || []).slice(0, 4).map((item) => {
      const bits = Object.entries(item).filter(([key]) => !["kind", "id", "checksum"].includes(key))
        .slice(0, 3).map(([key, value]) => `${key}: ${typeof value === "object" ? "—" : String(value)}`);
      return `<li><b>${esc(item.kind || "evidence")}</b>${bits.length ? ` · ${esc(bits.join(" · "))}` : ""}${item.status ? ` · ${esc(item.status)}` : ""}</li>`;
    }).join("");
    return `<div class="eng-stage ${esc(stage.status)}">
      <div class="eng-stage-head"><b>${esc(stage.code)} · ${esc(stage.label)}</b>${engineeringStatus(stage.status)}</div>
      <ul>${stage.criteria.map((text) => `<li>${esc(text)}</li>`).join("")}</ul>
      <ul class="eng-evidence">${evidence || `<li>No evidence recorded.</li>`}</ul>
      ${stage.manual_required ? `<span class="chip warn">manual review</span>` : `<span class="chip">automated</span>`}
    </div>`;
  }).join("");
  holder.innerHTML = `<div class="eng-readiness">
    <div class="eng-chips"><span class="chip good">Current ${esc(report.current_code || "L0")}</span>
      ${engineeringStatus(report.stages?.[report.current_level]?.status)}</div>
    <p class="eng-note">Readiness follows evidence in order. A visually complete watch does not pass
      assembly, tolerance or prototype gates automatically.</p>
    <div class="eng-stages">${stages}</div>
    <div class="eng-issue"><b>Next requirements</b><span>${esc((report.next_requirements || []).join(" · ") || "All automated criteria met.")}</span></div>
    <form class="eng-form" data-engineering-form="approval">
      <label>Approval level <select name="level"><option value="4">L4 · manufacturing review</option><option value="5">L5 · prototype tested</option></select></label>
      <label>Review note <input name="note" placeholder="What was inspected and by whom"></label>
      <label>Approver <input name="approver" placeholder="Name or role"></label>
      <button class="btn small" type="submit">Record manual approval</button>
    </form>
    <ul class="eng-limits">${(report.unsupported || []).map((item) => `<li>${esc(item)}</li>`).join("")}</ul>
  </div>`;
}

async function runEngineeringAction(action) {
  if (!STATE) return;
  if (action === "explode") { setExplodeValue(70, true); toast("exploded assembly view"); return; }
  if (action === "collapse-explode") { setExplodeValue(0, true); toast("assembled view restored"); return; }
  try {
    if (action === "run-interference") {
      ENGINEERING.clearanceMm = Number($("#engClearance")?.value ?? ENGINEERING.clearanceMm);
      ENGINEERING.includeExpected = Boolean($("#engIncludeExpected")?.checked);
      ENGINEERING.interference = null;
      ENGINEERING.loading.interference = true;
      renderClearance();
      const data = await api("/api/engineering/interference", {
        clearance_mm: ENGINEERING.clearanceMm,
        include_expected: ENGINEERING.includeExpected,
      });
      ENGINEERING.interference = data.report || null;
      ENGINEERING.readiness = null;
    } else if (action === "run-swept") {
      ENGINEERING.swept = null;
      ENGINEERING.loading.swept = true;
      renderClearance();
      const data = await api("/api/engineering/swept", {
        clearance_mm: ENGINEERING.clearanceMm,
        angles_deg: [0, 45, 90, 135, 180, 225, 270, 315],
      });
      ENGINEERING.swept = data.report || null;
      ENGINEERING.readiness = null;
    }
    await loadEngineeringViews("readiness");
    renderEngineeringViews();
  } catch (error) {
    toast(error.message, true);
    renderEngineeringViews();
  } finally {
    ENGINEERING.loading.interference = false;
    ENGINEERING.loading.swept = false;
  }
}

async function saveEngineeringForm(form) {
  const values = referenceFormValues(form);
  const mode = form.dataset.engineeringForm;
  if (mode === "tolerances") {
    const entries = [];
    for (const [key, raw] of Object.entries(values)) {
      if (!key.startsWith("plus:")) continue;
      const path = key.slice(5);
      const plus = Number(raw || 0);
      const minus = Number(values[`minus:${path}`] || 0);
      if (!Number.isFinite(plus) || !Number.isFinite(minus) || plus < 0 || minus < 0) {
        toast("tolerances must be non-negative numbers", true);
        return;
      }
      if (plus || minus) entries.push({ path, plus_mm: plus, minus_mm: minus });
    }
    try {
      const data = await api("/api/engineering/tolerances", { entries });
      ENGINEERING.tolerances = {
        entries: (data.report || {}).entries || [],
        critical_paths: ENGINEERING.tolerances?.critical_paths || [],
        stale: false,
      };
      ENGINEERING.readiness = null;
      toast(entries.length ? "tolerances recorded" : "tolerances cleared");
      await loadEngineeringViews("readiness");
      renderEngineeringViews();
    } catch (error) { toast(error.message, true); }
  } else if (mode === "approval") {
    const level = Number(values.level);
    const note = String(values.note || "").trim();
    if (![4, 5].includes(level) || note.length < 8) {
      toast("choose L4 or L5 and enter a review note of at least 8 characters", true);
      return;
    }
    const question = level === 5
      ? "Record that a physical prototype was tested and approved? This is a manual approval and is never inferred from the model."
      : "Record manual manufacturing approval after reviewing the current evidence?";
    if (typeof confirm === "function" && !confirm(question)) return;
    try {
      await api("/api/engineering/approval", {
        level, note, approver: values.approver || "user",
      });
      ENGINEERING.readiness = null;
      ENGINEERING.reports = null;
      toast("manual approval recorded");
      await loadEngineeringViews("readiness");
      renderEngineeringViews();
    } catch (error) { toast(error.message, true); }
  }
}

/* --------------------------------------------------------- design studio */
function designField(path) {
  const [group, name] = String(path).split(".");
  return (SCHEMA?.groups?.[group] || []).find((field) => field.name === name);
}

function fillDesignSelect(select, path, value) {
  if (!select) return;
  const field = designField(path);
  const choices = field?.choices || [];
  if (!choices.length) return;
  const markup = choices.map((choice) =>
    `<option value="${esc(choice)}">${esc(choice)}</option>`).join("");
  if (select.innerHTML !== markup) select.innerHTML = markup;
  const current = String(value ?? "");
  if (choices.includes(current)) select.value = current;
  else if (!select.value) select.value = choices[0];
}

function renderDesignPanel() {
  if (!STATE || !SCHEMA) return;
  const spec = STATE.spec.data;
  for (const control of $$("#designPanel [data-design-path]")) {
    const path = control.dataset.designPath;
    if (control.tagName && control.tagName.toLowerCase() === "select") {
      fillDesignSelect(control, path, getPath(spec, path));
      continue;
    }
    const value = Number(getPath(spec, path));
    if (!Number.isFinite(value)) continue;
    const next = String(value);
    if (control.value !== next) control.value = next;
  }
  const facetInput = $("#designFacetCount");
  if (facetInput) facetInput.disabled = String(getPath(spec, "case.profile")) !== "faceted";
  renderDesignSwatches();
  renderDesignReferences();
  renderDesignVariations();
  renderIntel();
}

/* ------------------------------------------------ design intelligence UI */
function intelMessage(text, error = false) {
  INTEL.status = String(text || "");
  INTEL.error = error ? INTEL.status : "";
  renderIntel();
}

async function runIntelResearch() {
  if (INTEL.busy) return;
  const query = ($("#intelQuery")?.value || "").trim()
    || String(STATE?.spec?.data?.meta?.name || "");
  if (!query) { intelMessage("Enter a watch name or reference.", true); return; }
  INTEL.busy = true;
  intelMessage("Researching sources and synthesising the mechanism…");
  try {
    const research = await api("/api/intelligence/research", {
      query, web: false,
    });
    const built = await api("/api/intelligence/assembly/build", { query });
    INTEL.research = research.report || null;
    INTEL.assembly = built.report || null;
    INTEL.reportId = INTEL.assembly?.id || "";
    INTEL.commitId = "";
    // The canonical spec may have been re-solved by the build route; keep the
    // revision fence aligned without replacing the whole state for a report.
    INTEL.error = "";
    INTEL.status = "";
    renderIntel();
    toast("research report ready");
  } catch (error) {
    intelMessage(error.message, true);
  } finally {
    INTEL.busy = false;
  }
}

async function runIntelAssembly() {
  if (INTEL.busy) return;
  INTEL.busy = true;
  intelMessage("Synthesising hidden mechanisms and kinematic closure…");
  try {
    const query = ($("#intelQuery")?.value || "").trim()
      || String(STATE?.spec?.data?.meta?.name || "");
    const built = await api("/api/intelligence/assembly/build", { query });
    INTEL.assembly = built.report || null;
    INTEL.reportId = INTEL.assembly?.id || "";
    INTEL.commitId = "";
    INTEL.error = "";
    INTEL.status = "";
    renderIntel();
    toast("assembly report ready");
  } catch (error) {
    intelMessage(error.message, true);
  } finally {
    INTEL.busy = false;
  }
}

async function showIntelReports() {
  if (INTEL.busy) return;
  INTEL.busy = true;
  intelMessage("Loading stored intelligence reports…");
  try {
    const payload = await api(withSession("/api/intelligence/reports"));
    INTEL.reports = payload.reports || [];
    INTEL.error = "";
    INTEL.status = "";
    renderIntel();
  } catch (error) {
    intelMessage(error.message, true);
  } finally {
    INTEL.busy = false;
  }
}

function renderIntel() {
  const status = $("#intelStatus");
  const findings = $("#intelFindings");
  const applyBox = $("#intelApply");
  if (!status || !findings || !applyBox) return;
  if (INTEL.error) {
    status.textContent = INTEL.error;
    findings.innerHTML = "";
    applyBox.hidden = true;
    return;
  }
  const research = INTEL.research;
  const assembly = INTEL.assembly;
  if (INTEL.reports.length && !assembly && !research) {
    const rows = INTEL.reports.slice(0, 8).map((row) =>
      `<div class="intel-row-item"><b>${esc(row.kind)}</b>` +
      `<small>${esc(String(row.id || "").slice(-8))}</small></div>`).join("");
    status.textContent = `${INTEL.reports.length} stored report(s).`;
    findings.innerHTML = rows;
    applyBox.hidden = true;
    return;
  }
  if (!research && !assembly) {
    status.textContent = INTEL.status || "No research run yet.";
    findings.innerHTML = "";
    applyBox.hidden = true;
    return;
  }
  const lines = [];
  if (research) {
    const identity = research.resolved || {};
    lines.push(`<div class="intel-row-item"><b>${esc(identity.name || identity.model_id || "unresolved")}</b>` +
      `<small>${esc(research.identity_status || "unknown")}</small></div>`);
    for (const conflict of (research.conflicts || []).slice(0, 4)) {
      lines.push(`<div class="intel-row-item conflict"><b>${esc(conflict.path || "conflicting claim")}</b>` +
        `<small>conflict · unresolved</small></div>`);
    }
  }
  if (assembly) {
    const hypotheses = (assembly.hypotheses || {}).hypotheses || [];
    const blocked = (assembly.validation || {}).blocked || [];
    lines.push(`<div class="intel-row-item"><b>${hypotheses.length} mechanism hypothesis(ies)</b>` +
      `<small>unconfirmed</small></div>`);
    lines.push(`<div class="intel-row-item"><b>Kinematics ${esc((assembly.kinematics || {}).status || "unknown")}</b>` +
      `<small>${blocked.length ? esc(blocked[0]) : "validation clear"}</small></div>`);
  }
  const ops = (assembly?.spec_ops || []).filter((row) => row.review_required);
  status.textContent = INTEL.status || (ops.length
    ? `${ops.length} documented field(s) await review.`
    : "Research complete; the current spec already matches the documented values.");
  findings.innerHTML = lines.join("");
  applyBox.hidden = !ops.length;
  const note = $("#intelNote");
  const check = $("#intelApproved");
  if (note) note.value = "";
  if (check) check.checked = false;
  const rollback = $("#btnIntelRollback");
  if (rollback) rollback.hidden = !INTEL.commitId;
}

async function applyIntelResearch() {
  if (INTEL.busy || !INTEL.reportId) return;
  if (!$("#intelApproved")?.checked) {
    intelMessage("Check reviewed and approved before applying.", true);
    return;
  }
  const note = ($("#intelNote")?.value || "").trim();
  if (note.length < 8) {
    intelMessage("An apply note of at least 8 characters is required.", true);
    return;
  }
  INTEL.busy = true;
  intelMessage("Applying reviewed documented fields…");
  try {
    const payload = await api("/api/intelligence/apply", {
      id: INTEL.reportId, reviewed: true, approved: true, note,
    });
    INTEL.commitId = payload.intelligence_commit?.id || "";
    applyState(payload);
    INTEL.error = "";
    INTEL.status = "";
    renderIntel();
    toast("documented fields applied");
  } catch (error) {
    intelMessage(error.message, true);
  } finally {
    INTEL.busy = false;
  }
}

async function rollbackIntelResearch() {
  if (INTEL.busy || !INTEL.commitId) return;
  const note = "Revert the reviewed intelligence apply";
  INTEL.busy = true;
  intelMessage("Rolling back to the saved pre-apply specification…");
  try {
    const payload = await api("/api/intelligence/rollback", {
      id: INTEL.commitId, approved: true, note,
    });
    applyState(payload);
    INTEL.commitId = "";
    INTEL.error = "";
    INTEL.status = "";
    renderIntel();
    toast("intelligence apply rolled back");
  } catch (error) {
    intelMessage(error.message, true);
  } finally {
    INTEL.busy = false;
  }
}

function renderDesignSwatches() {
  const holder = $("#designSwatches");
  if (!holder) return;
  const current = String(STATE?.spec?.data?.dial?.color || "").toLowerCase();
  holder.innerHTML = DIAL_SWATCHES.map(([name, hex]) =>
    `<button type="button" data-dial-color="${esc(name)}" title="${esc(name)}"
      class="${current === name ? "active" : ""}" style="background:${esc(hex)}"></button>`).join("");
  const input = $("#designDialColor");
  if (!input) return;
  const swatch = DIAL_SWATCHES.find(([name]) => name === current);
  if (swatch) input.value = swatch[1];
  else if (/^#[0-9a-f]{6}$/i.test(current)) input.value = current;
}

function renderDesignReferences() {
  const strip = $("#designRefStrip");
  if (!strip) return;
  if (!REFERENCE.loaded && !REFERENCE.loading && document.body) ensureReferences();
  const items = REFERENCE.items || [];
  strip.hidden = !items.length && !REFERENCE.loading;
  if (!items.length) {
    strip.innerHTML = REFERENCE.loading
      ? `<div class="empty-note">Loading shared reference evidence…</div>`
      : "";
    return;
  }
  // Design Studio shows the same persisted evidence as Engineering.  The
  // thumbnails are the stored assets, never invented previews, and the badges
  // are the recorded view/projection/kind from the reference record.
  strip.innerHTML = items.map((reference) => {
    const thumb = reference.asset_id
      ? `<img src="${esc(referenceAssetUrl(reference.id))}" alt="">`
      : `<span class="design-ref-empty">no raster</span>`;
    const measurements = (reference.measurement_ids || []).length;
    return `<figure class="design-ref-card" data-design-reference="${esc(reference.id)}">
      ${thumb}
      <figcaption>
        <b title="${esc(reference.title || "")}">${esc(reference.title || "Untitled reference")}</b>
        <small>${esc(referenceLabel(reference.view))} · ${esc(referenceLabel(reference.projection))}</small>
        <small>${measurements} measurement${measurements === 1 ? "" : "s"} · ${esc(referenceLabel(reference.kind))}</small>
        <span class="design-ref-actions">
          <button class="btn small" type="button" data-design-open-reference="${esc(reference.id)}" title="Open this evidence in Engineering">Inspect</button>
          <button class="btn small ghost" type="button" data-design-replace-reference="${esc(reference.id)}" title="Replace the stored raster">Replace</button>
          <button class="btn small danger" type="button" data-design-delete-reference="${esc(reference.id)}" title="Delete this reference record">Delete</button>
        </span>
      </figcaption>
    </figure>`;
  }).join("");
}

function renderDesignVariations() {
  const holder = $("#designVariations");
  if (!holder) return;
  const variants = AGENT.variants || [];
  holder.innerHTML = variants.map((variant, index) => {
    const after = variant.verification || {};
    const palette = (variant.visual?.palette || []).map((hex) =>
      `<i style="background:${esc(hex)}"></i>`).join("");
    return `<div class="variant">
      <div class="variant-head"><b>${esc(variant.label || `Alternative ${index + 1}`)}</b>
        <button class="btn small" data-variant="${index}">Apply</button></div>
      <p>${esc(variant.rationale || "")}</p>
      ${palette ? `<div class="swatch-line">${palette}</div>` : ""}
      <div class="variant-meta">${Number(after.fail || 0)} failing · checksum ${esc(String(variant.checksum || "").slice(0, 8))}</div>
    </div>`;
  }).join("");
}

function onDesignChange(event) {
  const target = event.target;
  if (!target) return;
  if (target.id === "designDialColor") {
    setField("dial.color", target.value);
    return;
  }
  const control = target.closest?.("[data-design-path]");
  if (!control) return;
  const path = control.dataset.designPath;
  const field = designField(path);
  const kind = control.dataset.designKind || field?.kind || "";
  if (kind !== "num" && kind !== "int") {
    setField(path, control.value);
    return;
  }
  let value = Number(control.value);
  if (!Number.isFinite(value)) { syncFormValues(); return; }
  if (kind === "int") value = Math.round(value);
  const min = control.min === "" || control.min === undefined
    ? field?.min : Number(control.min);
  const max = control.max === "" || control.max === undefined
    ? field?.max : Number(control.max);
  if (Number.isFinite(min)) value = Math.max(min, value);
  if (Number.isFinite(max)) value = Math.min(max, value);
  control.value = String(value);
  setField(path, value);
}

const APPEARANCE = { busy: false, proposal: null, report: null, analysis: null, imageDataUrl: "" };
const IMAGE_BUILD = { busy: false, picked: null, result: null };

function setAppearanceStatus(text, tone = "") {
  const node = $("#appearanceStatus");
  if (!node) return;
  node.textContent = text;
  node.dataset.tone = tone;
}

function renderAppearanceProposal() {
  const box = $("#appearancePatches");
  const preview = $("#appearancePreview");
  const apply = $("#btnAppearanceApply");
  const proposal = APPEARANCE.proposal;
  const analysis = APPEARANCE.analysis;
  if (preview) {
    if (!analysis) { preview.innerHTML = ""; }
    else {
      const caseHex = analysis?.case?.hex || "#888";
      const dialHex = analysis?.dial?.hex || "#333";
      const strapHex = analysis?.strap?.hex || "#333";
      const shape = analysis?.subject?.shape || "unknown";
      const conf = Math.round((Number(analysis?.confidence || 0) * 100));
      preview.innerHTML = `<div class="appearance-swatches" style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:8px 0;">
        <span style="display:inline-flex;align-items:center;gap:6px;"><i style="width:18px;height:18px;border-radius:4px;border:1px solid #555;background:${esc(caseHex)};display:inline-block"></i><small>case ${esc(caseHex)}</small></span>
        <span style="display:inline-flex;align-items:center;gap:6px;"><i style="width:18px;height:18px;border-radius:4px;border:1px solid #555;background:${esc(dialHex)};display:inline-block"></i><small>dial ${esc(dialHex)}</small></span>
        <span style="display:inline-flex;align-items:center;gap:6px;"><i style="width:18px;height:18px;border-radius:4px;border:1px solid #555;background:${esc(strapHex)};display:inline-block"></i><small>strap ${esc(strapHex)}</small></span>
        <small>shape: ${esc(shape)} · confidence ${conf}%</small>
      </div>`;
    }
  }
  if (!box) return;
  const patches = proposal?.patches || [];
  if (!patches.length) {
    box.innerHTML = analysis ? `<div class="empty-note">No appearance patches proposed. The reference may be ambiguous.</div>` : "";
    if (apply) apply.disabled = true;
    return;
  }
  box.innerHTML = patches.map((patch) => {
    const id = esc(String(patch.id || ""));
    const changed = patch.changed === false ? " (already matches)" : "";
    const conf = Math.round(Number(patch.confidence || 0) * 100);
    const value = String(patch.value ?? "");
    const swatch = /^#[0-9a-f]{6}$/i.test(value)
      ? `<i style="width:14px;height:14px;border-radius:3px;border:1px solid #555;background:${esc(value)};display:inline-block;vertical-align:middle;margin-right:6px"></i>`
      : "";
    return `<label class="intel-check" style="display:flex;gap:8px;align-items:flex-start;margin:6px 0;">
      <input type="checkbox" data-appearance-patch="${id}" ${patch.changed === false ? "" : "checked"}>
      <span><b>${esc(String(patch.path || ""))}</b> → ${swatch}<code>${esc(value)}</code>${changed}<br><small>${esc(String(patch.evidence || ""))} · ${conf}% ${esc(String(patch.accuracy_status || ""))}</small></span>
    </label>`;
  }).join("");
  if (apply) apply.disabled = false;
}


async function downscaleDataUrl(dataUrl, maxSide = 1024, quality = 0.86) {
  // Keep request bodies small; the analyser only needs visible colour/silhouette.
  const img = await new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("Could not load image for downscale"));
    image.src = dataUrl;
  });
  const w = img.naturalWidth || img.width || 1;
  const h = img.naturalHeight || img.height || 1;
  const scale = Math.min(1, maxSide / Math.max(w, h));
  if (scale >= 1) return dataUrl;
  const tw = Math.max(1, Math.round(w * scale));
  const th = Math.max(1, Math.round(h * scale));
  const canvas = document.createElement("canvas");
  canvas.width = tw;
  canvas.height = th;
  const ctx = canvas.getContext("2d");
  if (!ctx) return dataUrl;
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, tw, th);
  ctx.drawImage(img, 0, 0, tw, th);
  return canvas.toDataURL("image/jpeg", quality);
}

async function pickAppearanceImageDataUrl() {
  // Prefer the selected stored reference, then first reference with an asset.
  const refs = REFERENCE.items || [];
  const selected = refs.find((r) => r.id === REFERENCE.selected && r.asset_id)
    || refs.find((r) => r.asset_id);
  if (selected?.id) {
    try {
      const response = await fetch(referenceAssetUrl(selected.id), {
        headers: { "X-WatchCAD-Session": currentSession() },
      });
      if (response.ok) {
        const blob = await response.blob();
        const raw = await readFileAsDataUrl(blob);
        return { dataUrl: await downscaleDataUrl(raw), referenceId: selected.id, name: selected.title || "reference" };
      }
    } catch (_) { /* fall through to upload */ }
  }
  // Fall back to file picker.
  const file = await new Promise((resolve) => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "image/*";
    input.onchange = () => resolve(input.files?.[0] || null);
    input.click();
  });
  if (!file) return null;
  const raw = await readFileAsDataUrl(file);
  return { dataUrl: await downscaleDataUrl(raw), referenceId: "", name: file.name || "upload" };
}

async function analyseAppearanceReference() {
  if (APPEARANCE.busy) return;
  APPEARANCE.busy = true;
  setAppearanceStatus("Loading reference image…");
  try {
    const picked = await pickAppearanceImageDataUrl();
    if (!picked) { setAppearanceStatus("No reference image selected."); return; }
    APPEARANCE.imageDataUrl = picked.dataUrl;
    setAppearanceStatus(`Analysing ${picked.name}…`);
    const body = {
      image_data_url: picked.dataUrl,
      reference_id: picked.referenceId || "",
      use_llm: Boolean($("#appearanceUseLlm")?.checked),
    };
    const data = await api("/api/appearance/analyse", body);
    APPEARANCE.analysis = data.analysis || null;
    APPEARANCE.proposal = data.proposal || null;
    APPEARANCE.report = data.report || null;
    renderAppearanceProposal();
    const n = (APPEARANCE.proposal?.patches || []).length;
    const llm = data.llm?.available ? " Vision model observations included." : (body.use_llm && data.llm?.error ? ` Vision model unavailable: ${data.llm.error}` : "");
    setAppearanceStatus(`Found ${n} reviewable appearance patch${n === 1 ? "" : "es"}.${llm}`);
  } catch (error) {
    console.error(error);
    setAppearanceStatus(`Appearance analysis failed: ${error.message || error}`, "error");
  } finally {
    APPEARANCE.busy = false;
  }
}

async function applyAppearanceProposal() {
  if (APPEARANCE.busy) return;
  const proposal = APPEARANCE.proposal;
  if (!proposal) { toast("analyse a reference first", true); return; }
  const accepted = [...document.querySelectorAll("[data-appearance-patch]:checked")]
    .map((node) => node.dataset.appearancePatch).filter(Boolean);
  if (!accepted.length) { toast("select at least one appearance patch", true); return; }
  APPEARANCE.busy = true;
  setAppearanceStatus("Applying selected appearance patches…");
  try {
    const data = await api("/api/appearance/apply", {
      report_id: APPEARANCE.report?.id || "",
      proposal,
      accepted_ids: accepted,
      expected_revision: REVISION,
      label: "Apply reference appearance",
    });
    applyState(data);
    setAppearanceStatus(`Applied ${accepted.length} appearance patch${accepted.length === 1 ? "" : "es"}. You can undo from History.`);
    toast("reference appearance applied");
  } catch (error) {
    console.error(error);
    setAppearanceStatus(`Apply failed: ${error.message || error}`, "error");
    toast(error.message || "appearance apply failed", true);
  } finally {
    APPEARANCE.busy = false;
  }
}

async function convertReferenceImage() {
  if (IMAGE_BUILD.busy) return;
  IMAGE_BUILD.busy = true;
  const apply = $("#btnImageBuildApply");
  if (apply) apply.disabled = true;
  setImageBuildStatus("Loading reference image…");
  try {
    const picked = await pickAppearanceImageDataUrl();
    if (!picked) { setImageBuildStatus("No reference image selected."); return; }
    IMAGE_BUILD.picked = picked;
    setImageBuildStatus(`Measuring ${picked.name}…`);
    const data = await api("/api/image-build", {
      image_data_url: picked.dataUrl,
      reference_id: picked.referenceId || "",
      name: picked.name || "Image reconstruction",
      diameter_mm: 40,
      max_parts: 24,
    });
    IMAGE_BUILD.result = data;
    renderImageBuildSummary(data);
    if (apply) apply.disabled = false;
    const shape = data.outline?.shape || data.analysis?.subject?.shape || "unknown";
    const n = (data.parts || []).length;
    setImageBuildStatus(`Measured a ${shape} case and ${n} relief part${n === 1 ? "" : "s"}. Review, then load the design.`);
  } catch (error) {
    console.error(error);
    setImageBuildStatus(`Image build failed: ${error.message || error}`, "error");
  } finally {
    IMAGE_BUILD.busy = false;
  }
}

async function loadImageBuildDesign() {
  if (IMAGE_BUILD.busy) return;
  const picked = IMAGE_BUILD.picked;
  if (!picked) { toast("convert a reference first", true); return; }
  IMAGE_BUILD.busy = true;
  setImageBuildStatus("Solving and committing the image-built design…");
  try {
    const data = await api("/api/image-build", {
      image_data_url: picked.dataUrl,
      reference_id: picked.referenceId || "",
      name: picked.name || "Image reconstruction",
      diameter_mm: 40,
      max_parts: 24,
      expected_revision: REVISION,
      apply: true,
    });
    if (data.state) applyState(data.state);
    setImageBuildStatus("Image-built design loaded. Undo from History if it does not match.");
    toast("image-built design loaded");
  } catch (error) {
    console.error(error);
    setImageBuildStatus(`Load failed: ${error.message || error}`, "error");
    toast(error.message || "image build apply failed", true);
  } finally {
    IMAGE_BUILD.busy = false;
  }
}

function setImageBuildStatus(text, tone = "") {
  const node = $("#imageBuildStatus");
  if (!node) return;
  node.textContent = text;
  node.dataset.tone = tone;
}

function renderImageBuildSummary(data) {
  const box = $("#imageBuildSummary");
  if (!box) return;
  const analysis = data?.analysis || {};
  const outline = data?.outline || {};
  const parts = data?.parts || [];
  const caseHex = analysis?.case?.hex || "#888";
  const dialHex = analysis?.dial?.hex || "#333";
  const shape = outline?.shape || analysis?.subject?.shape || "unknown";
  const swatches = parts.slice(0, 8).map((part) =>
    `<i title="${esc(part.id)}" style="width:14px;height:14px;border-radius:3px;border:1px solid #555;background:${esc(part.color || "#888")};display:inline-block"></i>`).join("");
  box.innerHTML = `<div class="appearance-swatches" style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:8px 0;">
    <span style="display:inline-flex;align-items:center;gap:6px;"><i style="width:18px;height:18px;border-radius:4px;border:1px solid #555;background:${esc(caseHex)};display:inline-block"></i><small>case ${esc(caseHex)}</small></span>
    <span style="display:inline-flex;align-items:center;gap:6px;"><i style="width:18px;height:18px;border-radius:4px;border:1px solid #555;background:${esc(dialHex)};display:inline-block"></i><small>dial ${esc(dialHex)}</small></span>
    <small>silhouette: ${esc(shape)} · relief parts: ${parts.length}</small>
  </div>${swatches ? `<div style="display:flex;gap:4px;align-items:center;margin-bottom:6px;">${swatches}<small style="margin-left:6px">detected dial regions</small></div>` : ""}
  <div class="empty-note">Measured silhouette and colours are visual evidence only. Width is inferred at 40 mm unless you supply a scale.</div>`;
}

async function describeFromReference() {
  if (!CHAT.attachments.length) {
    const id = REFERENCE.selected || REFERENCE.items[0]?.id || "";
    if (!id) {
      toast("attach a reference image first", true);
      $("#designReference").click();
      return;
    }
    const attached = await attachStoredReferenceToChat(id);
    if (!attached) {
      toast("that stored reference has no readable image", true);
      return;
    }
  }
  sendChat([
    "Use the attached reference image as visual guidance for this design.",
    "Keep every dimension and feasibility claim owned by the solver, and list",
    "which visible details (case shape, dial layout, colours, indices, hands)",
    "you actually used. If the configured model cannot see images, say so",
    "instead of guessing.",
  ].join(" "));
}

async function generateVariations() {
  if (!STATE) return;
  setLoading(true, "generating deterministic alternatives");
  try {
    const data = await api("/api/agent/variants");
    AGENT.variants = data.variants || [];
    renderDesignVariations();
    toast(AGENT.variants.length
      ? `${AGENT.variants.length} alternatives ready; review before applying`
      : "no alternative changes were available for this design");
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

/* ------------------------------------------------------ design library */
const LIBRARY_BASIC = /diameter|thickness|width|length|height|material|finish|colou?r|style|water|crystal|bezel|crown|winding|kind|count|date|lume|index/;

function swatchHex(name) {
  const text = String(name || "").trim();
  if (/^#([0-9a-f]{6}|[0-9a-f]{3})$/i.test(text)) return text;
  const hit = DIAL_SWATCHES.find(([key]) => text.toLowerCase().includes(key));
  return hit ? hit[1] : "#2b3037";
}

/* A gallery thumbnail derived from the solved summary, never a stored image.
   It is a spec preview: colour, bezel, indices and strap family come from the
   real specification the card describes. */
function watchThumbSvg(summary = {}) {
  const dial = swatchHex(summary.dial_color);
  const bezel = String(summary.bezel || "plain");
  const strap = String(summary.strap || "none");
  const indices = String(summary.index_style || "applied batons");
  const bracelet = strap.includes("bracelet") || strap === "steel bracelet";
  const rubber = strap.includes("rubber") || strap.includes("nato");
  const bezelRing = bezel === "dive" ? "#1d2128" : bezel === "coin-edge" ? "#b9bec6" : "#8f959c";
  const ticks = [];
  const count = indices.includes("numerals") ? 12 : 12;
  for (let i = 0; i < count; i += 1) {
    const angle = (i / count) * Math.PI * 2 - Math.PI / 2;
    const inner = i % 3 === 0 ? 27 : 30;
    const x1 = 60 + Math.cos(angle) * inner;
    const y1 = 60 + Math.sin(angle) * inner;
    const x2 = 60 + Math.cos(angle) * 37;
    const y2 = 60 + Math.sin(angle) * 37;
    ticks.push(`<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="#d7dbe2" stroke-width="${i % 3 === 0 ? 2.2 : 1.1}" stroke-linecap="round"/>`);
  }
  const strapTop = bracelet
    ? `<rect x="49" y="0" width="22" height="22" rx="2" fill="#7d838c"/><rect x="52" y="4" width="16" height="3" fill="#5c626b"/>`
    : rubber
      ? `<rect x="50" y="0" width="20" height="20" rx="3" fill="#20242b"/>`
      : "";
  const strapBottom = bracelet
    ? `<rect x="49" y="98" width="22" height="22" rx="2" fill="#7d838c"/><rect x="52" y="101" width="16" height="3" fill="#5c626b"/>`
    : rubber
      ? `<rect x="50" y="100" width="20" height="20" rx="3" fill="#20242b"/>`
      : "";
  return `<svg viewBox="0 0 120 120" role="img" aria-label="Specification preview">
    ${strapTop}${strapBottom}
    <circle cx="60" cy="60" r="46" fill="#20242b" stroke="#9aa0a8" stroke-width="2"/>
    <circle cx="60" cy="60" r="41" fill="none" stroke="${bezelRing}" stroke-width="${bezel === "plain" ? 1.4 : 4}"/>
    <circle cx="60" cy="60" r="35" fill="${dial}" stroke="rgba(255,255,255,.16)" stroke-width="0.8"/>
    ${ticks.join("")}
    <rect x="72" y="56" width="9" height="8" rx="1" fill="#0e1014" stroke="#c9a36a" stroke-width="0.6"/>
    <polygon points="60,60 57,61 60,36 63,61" fill="#e7eaef"/>
    <polygon points="60,60 58,62 80,60 58,58" fill="#e7eaef"/>
    <circle cx="60" cy="60" r="2" fill="#c9a36a"/>
  </svg>`;
}

function librarySpecText(summary = {}) {
  const bits = [];
  if (summary.diameter_mm) bits.push(`Ø ${fmt(summary.diameter_mm, 1)} mm`);
  if (summary.thickness_mm) bits.push(`${fmt(summary.thickness_mm, 1)} mm thick`);
  if (summary.water_resistance_m) bits.push(`${summary.water_resistance_m} m`);
  if (summary.material) bits.push(String(summary.material).replace("316L ", ""));
  if (summary.strap) bits.push(summary.strap);
  return bits;
}

function librarySpecLines(summary = {}) {
  return librarySpecText(summary)
    .map((bit) => `<span>${esc(bit)}</span>`).join("");
}

function formatWhen(stamp) {
  const value = Number(stamp);
  if (!Number.isFinite(value) || !value) return "—";
  try {
    return new Date(value * 1000).toLocaleDateString(undefined,
      { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  } catch { return String(value); }
}

async function loadLibrary(force = false) {
  if (LIBRARY.loading) return;
  if (LIBRARY.loaded && !force) return;
  LIBRARY.loading = true;
  LIBRARY.error = "";
  renderMyDesigns();
  try {
    const [starters, designs] = await Promise.all([
      api("/api/starters"), api("/api/designs"),
    ]);
    LIBRARY.starters = starters.starters || [];
    LIBRARY.benchmarksRaw = starters.benchmarks;
    LIBRARY.benchmarks = Array.isArray(starters.benchmarks) ? starters.benchmarks : [];
    LIBRARY.designs = designs.designs || [];
    LIBRARY.loaded = true;
  } catch (error) {
    LIBRARY.error = error.message;
  } finally {
    LIBRARY.loading = false;
    renderMyDesigns();
  }
}

function visibleLibraryDesigns() {
  const current = currentSession();
  // The server's factory default is a fallback, not a user design.  Keep it
  // visible only when it is the session currently open.
  return LIBRARY.designs.filter((design) =>
    String(design.session_id || "") !== "default"
    || String(design.session_id || "") === current);
}

function renderMyDesigns() {
  const startersBox = $("#starterGallery");
  const benchmarkBox = $("#benchmarkGallery");
  const grid = $("#designGrid");
  if (!startersBox || !grid) return;
  const inLibrary = document.body?.dataset?.workspace === "mydesigns";
  if (!LIBRARY.loaded && !LIBRARY.loading && inLibrary) loadLibrary();
  const designs = visibleLibraryDesigns();
  const starterCard = (starter) => `<article class="starter-card ${starter.default ? "is-default" : ""}">
      ${starter.default ? `<span class="default-flag">default</span>` : ""}
      <div class="starter-art">${watchThumbSvg(starter.summary)}</div>
      <div class="starter-body">
        <span class="starter-tagline">${esc(starter.tagline || "starter")}</span>
        <h3>${esc(starter.name)}</h3>
        <p>${esc(starter.description || "")}</p>
        <div class="starter-tags">${(starter.tags || []).map((tag) => `<span>${esc(tag)}</span>`).join("")}</div>
        <div class="starter-spec">${librarySpecLines(starter.summary)}</div>
        <div class="starter-actions">
          <button class="btn primary small" data-library-create="${esc(starter.id)}">Start design</button>
          <button class="btn small" data-library-brief="${esc(starter.id)}" title="Send this starter brief to the assistant">Brief</button>
        </div>
      </div>
    </article>`;

  const count = $("#designCount");
  if (count) {
    count.textContent = LIBRARY.loaded
      ? `${designs.length} saved design${designs.length === 1 ? "" : "s"}`
      : LIBRARY.loading ? "loading…" : "";
  }
  const undo = $("#btnLibraryUndo");
  if (undo) {
    const target = String(LIBRARY.previousSession || "");
    undo.hidden = !target || target === currentSession();
    undo.title = target
      ? `Return to ${LIBRARY.designs.find((row) => row.session_id === target)?.name || target}`
      : "No previous design to return to";
  }

  const retry = `<button class="btn small" data-library-retry="1" type="button">Retry load</button>`;
  if (!LIBRARY.loaded && !LIBRARY.loading) {
    startersBox.innerHTML = `<div class="empty-note">Open this workspace to load the starters.</div>`;
    if (benchmarkBox) benchmarkBox.innerHTML = "";
  } else if (LIBRARY.loading && !LIBRARY.loaded) {
    startersBox.innerHTML = `<div class="empty-note">Loading starters…</div>`;
    if (benchmarkBox) benchmarkBox.innerHTML = `<div class="empty-note">Loading benchmarks…</div>`;
  } else if (LIBRARY.error) {
    startersBox.innerHTML = `<div class="empty-note">Starters unavailable: ${esc(LIBRARY.error)}. If you just updated the code, restart the WatchCAD server. ${retry}</div>`;
    if (benchmarkBox) benchmarkBox.innerHTML = `<div class="empty-note">Benchmarks unavailable because the starter catalogue did not load. ${retry}</div>`;
  } else {
    startersBox.innerHTML = LIBRARY.starters.length
      ? LIBRARY.starters.map(starterCard).join("")
      : `<div class="empty-note">No starters returned by the server. Restart the WatchCAD server and retry. ${retry}</div>`;
    if (benchmarkBox) {
      const stale = LIBRARY.loaded && !Array.isArray(LIBRARY.benchmarksRaw);
      benchmarkBox.innerHTML = LIBRARY.benchmarks.length
        ? LIBRARY.benchmarks.map(starterCard).join("")
        : `<div class="empty-note">${stale
            ? "Benchmarks are missing from the server response. This usually means an old WatchCAD server is still running; restart it, then retry."
            : "No advanced benchmarks available from this server."} ${retry}</div>`;
    }
  }

  if (!LIBRARY.loaded && !LIBRARY.loading) {
    grid.innerHTML = `<div class="empty-note">Open this workspace to load your designs.</div>`;
    return;
  }
  if (LIBRARY.loading && !LIBRARY.loaded) {
    grid.innerHTML = `<div class="empty-note">Loading designs…</div>`;
    return;
  }
  if (!designs.length) {
    grid.innerHTML = `<div class="empty-note">No saved designs yet. Start from a starter above; every edit is saved automatically.</div>`;
    return;
  }
  const current = currentSession();
  grid.innerHTML = designs.map((design) => {
    const id = String(design.session_id || "");
    const validation = design.validation || {};
    const status = validation.status || (validation.ok ? "valid" : "review");
    const label = status === "valid" ? "validated" : "review needed";
    return `<article class="design-card ${id === current ? "current" : ""}" data-design-card="${esc(id)}">
      <div class="design-thumb">${watchThumbSvg(design.summary)}</div>
      <div class="design-body">
        <div class="design-name-row">
          <h3 title="${esc(design.name)}">${esc(design.name || "Untitled")}</h3>
          ${id === current ? `<span class="current-flag">open</span>` : ""}
        </div>
        <div class="design-meta">
          <span>v${esc(design.version || design.revision || 0)}</span>
          <span>${esc(formatWhen(design.updated_at))}</span>
          <span>${esc(librarySpecText(design.summary).join(" · "))}</span>
        </div>
        <div class="design-validation">
          <span class="status-dot ${esc(status)}"></span>
          <span>${esc(label)}</span>
          ${validation.checks_failed ? `<b>· ${validation.checks_failed} failing</b>` : ""}
        </div>
        <div class="design-actions-row">
          <button class="btn small" data-library-open="${esc(id)}">Open</button>
          <button class="btn small" data-library-duplicate="${esc(id)}">Duplicate</button>
          <button class="btn small" data-library-rename="${esc(id)}">Rename</button>
          <button class="btn small" data-library-export="${esc(id)}">Export</button>
          <button class="btn small danger" data-library-delete="${esc(id)}" title="Delete this design">Delete</button>
        </div>
      </div>
    </article>`;
  }).join("");
}

async function applyOpenedDesign(payload, message, previousSession = "") {
  if (!payload?.state) return;
  // The design routes return the session id at the top level; a snapshot does
  // not contain it.  Remember it before applying the state so revision fences
  // reset for the new design and the Undo target is the one we actually left.
  const nextSession = String(payload.session_id
    || payload.state?.session?.session_id || payload.session?.session_id || "");
  const previous = String(previousSession || "");
  if (nextSession) rememberSession(nextSession);
  if (previous && previous !== nextSession) LIBRARY.previousSession = previous;
  CHAT.prevSpec = null;
  CHAT.messages.push({ role: "assistant", lead: message });
  applyState(payload.state, { scene: true });
  renderChat();
  LIBRARY.loaded = false;
  setWorkspace("design");
  await loadLibrary(true);
}

async function newDesign() {
  if (!LIBRARY.loaded) await loadLibrary();
  const starter = LIBRARY.starters.find((row) => row.default) || LIBRARY.starters[0];
  if (starter) return createDesignFromStarter(starter.id);
  setWorkspace("mydesigns");
  toast("choose a starter to begin", true);
}

async function createDesignFromStarter(starterId) {
  if (!starterId || LIBRARY.busy) return;
  const previousSession = currentSession();
  LIBRARY.busy = "create";
  setLoading(true, "creating a design");
  try {
    const payload = await api("/api/designs", { starter: starterId });
    await applyOpenedDesign(payload,
      `Created ${payload.design?.name || "a new design"} from the ${starterId.replaceAll("-", " ")} starter. Every dimension is the canonical spec.`,
      previousSession);
    toast(`created ${payload.design?.name || "design"}`);
  } catch (error) {
    toast(error.message, true);
  } finally {
    LIBRARY.busy = "";
    setLoading(false);
  }
}

async function openDesignById(sessionId) {
  if (!sessionId || LIBRARY.busy) return;
  const previousSession = currentSession();
  LIBRARY.busy = "open";
  setLoading(true, "opening the design");
  try {
    const payload = await api("/api/designs/open", { session_id: sessionId });
    await applyOpenedDesign(payload,
      `Opened ${payload.design?.name || "design"}. The mesh is rebuilt from its specification.`,
      previousSession);
    toast(`opened ${payload.design?.name || "design"}`);
  } catch (error) {
    toast(error.message, true);
  } finally {
    LIBRARY.busy = "";
    setLoading(false);
  }
}

async function undoLibraryOpen() {
  const target = String(LIBRARY.previousSession || "");
  if (!target || target === currentSession() || LIBRARY.busy) return;
  const previousSession = currentSession();
  LIBRARY.busy = "undo-open";
  setLoading(true, "returning to the previous design");
  try {
    const payload = await api("/api/designs/open", { session_id: target });
    await applyOpenedDesign(payload,
      `Returned to ${payload.design?.name || "the previous design"}. The current design remains in the library.`,
      previousSession);
    toast("returned to the previous design");
  } catch (error) {
    LIBRARY.previousSession = "";
    toast(error.message, true);
  } finally {
    LIBRARY.busy = "";
    setLoading(false);
    renderMyDesigns();
  }
}

async function duplicateDesignById(sessionId) {
  if (!sessionId || LIBRARY.busy) return;
  const previousSession = currentSession();
  LIBRARY.busy = "duplicate";
  setLoading(true, "duplicating the design");
  try {
    const payload = await api("/api/designs/duplicate", { session_id: sessionId });
    await applyOpenedDesign(payload,
      `Duplicated the design as ${payload.design?.name || "a copy"}. The copy has its own session and history.`,
      previousSession);
    toast("duplicated design");
  } catch (error) {
    toast(error.message, true);
  } finally {
    LIBRARY.busy = "";
    setLoading(false);
  }
}

async function renameDesignById(sessionId) {
  if (!sessionId || LIBRARY.busy) return;
  const card = LIBRARY.designs.find((row) => row.session_id === sessionId);
  const ask = typeof window.prompt === "function" ? window.prompt : null;
  const name = ask ? ask.call(window, "Design name", card?.name || "Untitled") : null;
  if (name === null || !String(name).trim()) return;
  LIBRARY.busy = "rename";
  try {
    await api("/api/designs/rename", { session_id: sessionId, name: String(name).trim() });
    if (sessionId === currentSession() && STATE?.spec?.data?.meta) {
      STATE.spec.data.meta.name = String(name).trim();
      renderHeader();
    }
    LIBRARY.loaded = false;
    await loadLibrary(true);
    toast("renamed design");
  } catch (error) {
    toast(error.message, true);
  } finally {
    LIBRARY.busy = "";
  }
}

async function deleteDesignById(sessionId) {
  if (!sessionId || LIBRARY.busy) return;
  if (!confirm("Delete this design? Its saved specification and history will be removed. This cannot be undone.")) return;
  LIBRARY.busy = "delete";
  try {
    await api("/api/designs/delete", { session_id: sessionId });
    LIBRARY.loaded = false;
    await loadLibrary(true);
    toast("deleted design");
  } catch (error) {
    toast(error.message, true);
  } finally {
    LIBRARY.busy = "";
  }
}

async function exportDesignById(sessionId) {
  if (!sessionId) return;
  if (sessionId === currentSession()) { saveSpec(); return; }
  await openDesignById(sessionId);
  if (sessionId === currentSession()) saveSpec();
}

/* ------------------------------------------------------- contextual inspector */
function schemaFieldByPath(path) {
  const [group, name] = String(path || "").split(".");
  return (SCHEMA?.groups?.[group] || []).find((field) => field.name === name) || null;
}

function uniqueSchemaFields(paths) {
  const seen = new Set();
  const out = [];
  for (const path of paths || []) {
    if (seen.has(path)) continue;
    const field = schemaFieldByPath(path);
    if (!field) continue;
    seen.add(path);
    out.push(field);
  }
  return out;
}

function inspectorComponent() {
  return componentForDetail(CRITIC.focus)
    || (V.selectedComponent ? componentById(V.selectedComponent) : null);
}

function renderInspector() {
  const holder = $("#contextInspector");
  if (!holder || !STATE || !SCHEMA) return;
  const component = inspectorComponent();
  const spec = STATE.spec.data;
  const provenance = STATE.spec.provenance || {};
  const locks = new Set(STATE.spec.locks || []);
  const focusBox = $("#inspectorFocus");
  const focusName = $("#inspectorFocusName");
  if (focusBox) focusBox.hidden = !component;
  if (focusName) focusName.textContent = component?.label || "—";

  const wholeDesign = [
    "case.diameter_mm", "case.thickness_mm", "case.material", "case.finish",
    "dial.color", "dial.finish", "dial.index_style", "hands.style",
    "strap.material", "movement.kind",
  ];
  const fields = component
    ? uniqueSchemaFields(component.fields)
    : uniqueSchemaFields(wholeDesign);
  const basic = [];
  const advanced = [];
  for (const field of fields) {
    if (field.essential || LIBRARY_BASIC.test(field.name)) basic.push(field);
    else advanced.push(field);
  }
  const render = (list) => list
    .map((field) => renderField(field, spec, provenance, locks)).join("");

  const checks = component ? checksForComponent(component) : [];
  const failing = checks.filter((check) => check.passed === false);
  const checkList = checks.length
    ? `<div class="inspector-group"><h3>Validation <span>${checks.length - failing.length}/${checks.length}</span></h3>
        ${checks.map((check) => `<div class="component-check ${check.passed === false ? "fail" : "pass"}">
          <span>${esc(check.title || check.id)}</span>
          <b>${esc(check.passed === false ? "fail" : (check.verdict || "pass"))}</b>
        </div>`).join("")}</div>`
    : "";

  const description = component?.description
    || "Select a component in the assembly or the viewport to edit only its properties.";

  holder.innerHTML = `<div class="inspector-group">
      <h3>${esc(component?.label || "Whole design")} <span>${fields.length}</span></h3>
      <p class="inspector-empty">${esc(description)}</p>
      ${basic.length ? render(basic) : `<p class="inspector-empty">This component has no directly writable field.</p>`}
    </div>
    ${advanced.length ? `<details class="inspector-advanced">
      <summary>Advanced · ${advanced.length}</summary>
      ${render(advanced)}
    </details>` : ""}
    ${checkList}`;
}

function bindInspector() {
  const holder = $("#contextInspector");
  if (!holder?.addEventListener) return;
  holder.addEventListener("change", onFieldChange);
  holder.addEventListener("click", onFieldStep);
}

/* -------------------------------------------------------- assistant drawer */
function toggleAiDrawer(force) {
  const drawer = $("#aiDrawer");
  if (!drawer) return;
  const open = force === undefined ? !drawer.classList.contains("open") : Boolean(force);
  drawer.classList.toggle("open", open);
  drawer.setAttribute?.("aria-hidden", String(!open));
  const toggle = $("#btnAiToggle");
  toggle?.setAttribute?.("aria-expanded", String(open));
  if (open) {
    try { setTimeout(() => $("#prompt")?.focus?.(), 60); } catch { /* no timers */ }
  }
}

/* ------------------------------------------------------- viewport display */
function setProjectionMode(name) {
  const mode = name === "orthographic" ? "orthographic" : "perspective";
  const api = window.WatchCAD3D;
  if (!api?.setProjection) {
    toast("projection switching needs the 3D viewer", true);
    return;
  }
  api.setProjection(mode);
  const button = $("#btnProjection");
  if (button) {
    button.dataset.projection = mode;
    button.textContent = mode === "orthographic" ? "Ortho" : "Persp";
    button.setAttribute?.("aria-pressed", String(mode === "orthographic"));
  }
}

function toggleMotionMode() {
  const api = window.WatchCAD3D;
  if (!api?.setMotion) {
    toast("mechanism motion needs the 3D viewer", true);
    return;
  }
  const next = !(api.getMotion?.()?.enabled ?? false);
  api.setMotion(next);
  const button = $("#btnMotion");
  if (button) {
    button.dataset.motion = next ? "on" : "off";
    button.setAttribute?.("aria-pressed", String(next));
  }
}

function toggleWireframeMode() {
  const api = window.WatchCAD3D;
  if (!api?.setWireframe) {
    toast("wireframe needs the 3D viewer", true);
    return;
  }
  const next = !(api.getWireframe?.() ?? false);
  api.setWireframe(next);
  const button = $("#btnWireframe");
  if (button) {
    button.dataset.wireframe = next ? "on" : "off";
    button.setAttribute?.("aria-pressed", String(next));
    button.classList.toggle("on", next);
  }
}

async function toggleFullscreen() {
  const stage = document.querySelector(".stage");
  if (!stage) return;
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await stage.requestFullscreen?.();
  } catch {
    toast("fullscreen is unavailable here", true);
  }
  try { setTimeout(ensureViewerSize, 80); } catch { /* no timers */ }
}

function screenshotView() {
  const api = window.WatchCAD3D;
  if (!api?.screenshot) {
    toast("screenshots need the 3D viewer", true);
    return;
  }
  const name = slug(STATE?.spec?.data?.meta?.name || "watchmaker-design");
  const ok = api.screenshot(`${name}.png`);
  toast(ok === false ? "screenshot failed" : "saved a PNG render", ok === false);
}



function metric(value, digits = 2) {
  if (value === null || value === undefined || value === "") return "—";
  return typeof value === "number" ? fmt(value, digits) : String(value);
}

function optMeta(name, result) {
  return (result?.objectives || {})[name] || {
    label: name, unit: "", direction: "min", provenance: "calculated",
  };
}

function optimisationStale(result) {
  const current = STATE?.spec?.data?.derived?.checksum || "";
  return Boolean(result?.baseline_checksum && current
    && result.baseline_checksum !== current);
}

function populateAxes(result) {
  const axes = result?.axes || DESIGN.optimiseAxes || ["weight", "cost"];
  for (const id of ["optimiseAxisX", "optimiseAxisY"]) {
    const select = $(`#${id}`);
    if (!select) continue;
    const names = Object.keys(result?.objectives || {}).length
      ? Object.keys(result.objectives) : ["weight", "cost"];
    const markup = names.map((name) => {
      const meta = optMeta(name, result);
      return `<option value="${esc(name)}">${esc(meta.label || name)}</option>`;
    }).join("");
    if (select.innerHTML !== markup) select.innerHTML = markup;
    const desired = axes[id === "optimiseAxisX" ? 0 : 1]
      || (id === "optimiseAxisX" ? "weight" : "cost");
    select.value = desired === select.value ? desired : (names.includes(desired) ? desired : names[0]);
  }
}

function renderScatter(result, candidates) {
  const svg = $("#optimiseScatter");
  const legend = $("#optimiseLegend");
  if (!svg || !result) return;
  const [xName, yName] = result.axes || DESIGN.optimiseAxes || [];
  if (!xName || !yName) { svg.innerHTML = ""; return; }
  const xMeta = optMeta(xName, result);
  const yMeta = optMeta(yName, result);
  const usable = candidates.filter((item) => Number.isFinite(
    Number(item.objective_values?.[xName])) && Number.isFinite(
    Number(item.objective_values?.[yName])));
  const xValues = usable.map((item) => Number(item.objective_values[xName]));
  const yValues = usable.map((item) => Number(item.objective_values[yName]));
  let xMin = Math.min(...xValues, 0);
  let xMax = Math.max(...xValues, 1);
  let yMin = Math.min(...yValues, 0);
  let yMax = Math.max(...yValues, 1);
  if (xMax - xMin < 1e-9) xMax += 1;
  if (yMax - yMin < 1e-9) yMax += 1;
  const px = (value) => 46 + (Number(value) - xMin) / (xMax - xMin) * 286;
  const py = (value) => 204 - (Number(value) - yMin) / (yMax - yMin) * 156;
  const front = new Set(result.frontier || []);

  const grid = [0, 0.5, 1].map((part) => {
    const gx = 46 + part * 286;
    const gy = 204 - part * 156;
    return `<line x1="${gx}" y1="48" x2="${gx}" y2="204" class="opt-grid"/>
      <line x1="46" y1="${gy}" x2="332" y2="${gy}" class="opt-grid"/>
      <text x="${gx}" y="222" text-anchor="middle" class="opt-tick">${metric(xMin + part * (xMax - xMin), 1)}</text>
      <text x="38" y="${gy + 3}" text-anchor="end" class="opt-tick">${metric(yMin + part * (yMax - yMin), 1)}</text>`;
  }).join("");

  const points = usable.map((item) => {
    const x = px(item.objective_values[xName]);
    const y = py(item.objective_values[yName]);
    const cls = [item.id === "baseline" ? "baseline" : "",
      item.feasible ? (front.has(item.id) ? "frontier" : "dominated") : "infeasible",
      DESIGN.selectedCandidate === item.id ? "selected" : ""].filter(Boolean).join(" ");
    const title = `${item.label}: ${xName} ${metric(item.objective_values[xName])}, ${yName} ${metric(item.objective_values[yName])}`;
    return `<g class="opt-point ${cls}" data-select-candidate="${esc(item.id)}" role="button" tabindex="0">
      <title>${esc(title)}</title>
      <circle cx="${x}" cy="${y}" r="${front.has(item.id) ? 7 : 5}"/>
      ${DESIGN.selectedCandidate === item.id
        ? `<circle class="opt-ring" cx="${x}" cy="${y}" r="11"/>` : ""}
    </g>`;
  }).join("");

  svg.innerHTML = `${grid}
    <line x1="46" y1="204" x2="332" y2="204" class="opt-axis"/>
    <line x1="46" y1="48" x2="46" y2="204" class="opt-axis"/>
    <text x="189" y="244" text-anchor="middle" class="opt-label">${esc(xMeta.label || xName)} (${esc(xMeta.direction === "max" ? "higher better" : "lower better")})</text>
    <text x="12" y="126" text-anchor="middle" transform="rotate(-90 12 126)" class="opt-label">${esc(yMeta.label || yName)} (${esc(yMeta.direction === "max" ? "higher better" : "lower better")})</text>
    ${points}`;
  if (legend) {
    legend.innerHTML = `<span class="opt-key frontier">Pareto frontier</span>
      <span class="opt-key dominated">dominated</span>
      <span class="opt-key baseline">baseline</span>
      <span class="opt-key infeasible">constraint failure</span>`;
  }
}

function renderCandidateDetail(candidate, result) {
  const holder = $("#candidateDetail");
  if (!holder) return;
  if (!candidate) {
    holder.innerHTML = `<div class="empty-note">Select a point or a candidate card to inspect its diff, constraints and verification report.</div>`;
    return;
  }
  const stale = optimisationStale(result);
  const base = result.baseline || {};
  const objectives = (result.axes || []).map((name) => {
    const meta = optMeta(name, result);
    const value = candidate.objective_values?.[name];
    const before = base.objective_values?.[name];
    const delta = Number.isFinite(Number(value)) && Number.isFinite(Number(before))
      ? Number(value) - Number(before) : null;
    return `<tr><td>${esc(meta.label || name)}</td>
      <td>${metric(before)}</td><td><b>${metric(value)}</b></td>
      <td>${delta === null ? "—" : `${delta >= 0 ? "+" : ""}${metric(delta, 3)}`}</td>
      <td>${esc(meta.provenance || "calculated")}</td></tr>`;
  }).join("");
  const diff = (candidate.applied || []).map((change) => `<tr>
      <td><code>${esc(change.path)}</code></td>
      <td>${esc(metric(change.from))}</td><td>${esc(metric(change.to))}</td></tr>`).join("")
    || `<tr><td colspan="3">No field changes.</td></tr>`;
  const constraints = (candidate.constraints || []).map((row) => `<tr>
      <td><span class="fit-badge ${esc(row.status)}">${esc(row.status)}</span></td>
      <td>${esc(row.id)}</td><td>${esc(row.detail)}</td>
      <td>${esc(row.provenance || "")}</td></tr>`).join("");
  const armed = DESIGN.pendingApply === candidate.id;
  const rollback = DESIGN.rollback?.candidateId === candidate.id
    ? DESIGN.rollback : null;
  const canApply = !stale && candidate.feasible && candidate.status === "ok"
    && Boolean(candidate.changes?.length);
  holder.innerHTML = `<div class="candidate-detail-head">
      <h3>${esc(candidate.label || candidate.id)}</h3>
      <span class="provenance ${candidate.feasible ? "calculated" : "failed"}">
        ${candidate.feasible ? "constraints pass" : "constraint failure"}</span>
    </div>
    <p>${esc(candidate.rationale || "")}</p>
    <div class="candidate-detail-grid">
      <div><h4>Objectives vs baseline</h4>
        <table class="mini-table"><thead><tr><th>Axis</th><th>Baseline</th><th>Candidate</th><th>Δ</th><th>Source</th></tr></thead>
        <tbody>${objectives || `<tr><td colspan="5">No axes selected.</td></tr>`}</tbody></table>
      </div>
      <div><h4>Proposed diff</h4>
        <table class="mini-table"><thead><tr><th>Field</th><th>From</th><th>To</th></tr></thead>
        <tbody>${diff}</tbody></table>
      </div>
    </div>
    <h4>Hard constraints</h4>
    <table class="mini-table"><thead><tr><th>Status</th><th>Constraint</th><th>Detail</th><th>Source</th></tr></thead>
      <tbody>${constraints}</tbody></table>
    <p class="provenance">verification: ${metric(candidate.verification?.fail, 0)} failing ·
      ${metric(candidate.verification?.needs_test, 0)} need bench testing ·
      ${metric(candidate.metrics?.stack_margin_mm)} mm stack margin</p>
    <div class="candidate-foot">
      <button class="btn small" data-preview-candidate="${esc(candidate.id)}"
        ${candidate.status !== "ok" ? "disabled" : ""}>Preview in 3D</button>
      <button class="btn small" data-apply-candidate="${esc(candidate.id)}"
        ${canApply ? "" : "disabled"}>${armed ? "Change selection" : "Apply…"}</button>
      ${armed ? `<button class="btn small primary" data-confirm-candidate="${esc(candidate.id)}">Confirm apply</button>
        <button class="btn small" data-cancel-apply="1">Cancel</button>` : ""}
      ${rollback
        ? (rollback.armed
          ? `<button class="btn small primary" data-confirm-rollback="1"
               ${rollback.versionId && !rollback.busy ? "" : "disabled"}>Confirm rollback</button>
             <button class="btn small" data-cancel-rollback="1">Cancel</button>`
          : `<button class="btn small" data-arm-rollback="1"
               ${rollback.versionId ? "" : "disabled"}>Rollback…</button>`)
        : ""}
    </div>
    ${rollback?.armed ? rollbackConfirmationMarkup(rollback) : ""}
    ${rollback?.error ? `<p class="provenance failed">${esc(rollback.error)}</p>` : ""}
    <p class="design-note">Applying writes a new checked version through the validated variant pipeline. Rollback restores the history version that matches the baseline checksum; no candidate is applied or rolled back without confirmation.</p>`;
}

function rollbackConfirmationMarkup(rollback) {
  const rows = (rollback.changes || []).map((change) => `<tr>
      <td><code>${esc(change.path)}</code></td>
      <td>${esc(formatAgentValue(change.from))}</td>
      <td>${esc(formatAgentValue(change.to))}</td></tr>`).join("")
    || `<tr><td colspan="3">No recorded field changes.</td></tr>`;
  return `<div class="rollback-confirm" role="group" aria-label="Confirm candidate rollback">
    <div class="rollback-head"><b>Roll back ${esc(rollback.label || "candidate")}</b>
      <span>version ${esc(rollback.versionId || "unavailable")}</span></div>
    <p>Restore the checked version with checksum <code>${esc(rollback.baseline || "—")}</code>. The applied version was <code>${esc(rollback.applied || "—")}</code>.</p>
    <table class="mini-table"><thead><tr><th>Field</th><th>Before</th><th>After</th></tr></thead>
      <tbody>${rows}</tbody></table>
    <p class="provenance">Restoring commits a new revision; it does not rewrite history.</p>
  </div>`;
}

function renderOptimisation() {
  const holder = $("#candidateList");
  const status = $("#optimiseStatus");
  if (!holder || !status) return;
  const result = DESIGN.optimisation;
  const current = STATE?.spec?.data?.derived?.checksum || "";
  if (!result) {
    holder.innerHTML = "";
    renderScatter(null, []);
    renderCandidateDetail(null, null);
    if (!DESIGN.optimiseBusy) {
      status.textContent = "Not run yet. The current design is the baseline.";
    }
    return;
  }
  populateAxes(result);
  const stale = optimisationStale(result);
  const candidates = result.candidates || [];
  const winner = candidates.find((item) => item.id === result.winner);
  const frontier = new Set(result.frontier || []);
  status.innerHTML = `${stale
    ? "<b>Design changed since this run.</b> Rerun to compare against the current spec. "
    : ""}${candidates.length} candidates · ${metric(result.feasible_count, 0)} feasible ·
    objective <b>${esc(result.objective)}</b> · recommendation <b>${esc(winner?.label || "none")}</b>
    · Pareto front <b>${metric(frontier.size, 0)}</b>
    <br><span class="provenance">seed ${esc(result.reproducibility?.seed || "—")} ·
    finite deterministic probe set · no global-optimality claim · no physical verification</span>`;
  holder.innerHTML = candidates.map((candidate) => {
    const m = candidate.metrics || {};
    const isWinner = candidate.id === result.winner;
    const isFront = frontier.has(candidate.id);
    const disabled = stale || !candidate.feasible || !candidate.changes?.length
      || candidate.status !== "ok";
    return `<article class="candidate ${isWinner ? "winner" : ""} ${isFront ? "frontier" : ""}
        ${candidate.feasible ? "" : "failed"} ${DESIGN.selectedCandidate === candidate.id ? "selected" : ""}"
        data-inspect-candidate="${esc(candidate.id)}">
      <div class="candidate-head">
        <b>${esc(candidate.label || candidate.id)}</b>
        <span class="candidate-rank">#${esc(candidate.rank ?? "—")}${isWinner ? " · best" : ""}${isFront ? " · frontier" : ""}</span>
      </div>
      <p>${esc(candidate.rationale || "")}</p>
      <div class="candidate-metrics">
        <span>mass <b>${metric(m.mass_g)} g</b></span>
        <span>unit cost <b>$${metric(m.estimated_unit_cost_usd)}</b></span>
        <span>material <b>$${metric(m.material_cost_usd)}</b></span>
        <span>parts <b>${metric(m.part_count, 0)}</b></span>
        <span>DFM fails <b>${metric(m.dfm_failures, 0)}</b></span>
        <span>stack margin <b>${metric(m.stack_margin_mm)} mm</b></span>
        <span>checks fail <b>${metric(m.failing_checks, 0)}</b></span>
        <span>needs test <b>${metric(m.needs_test, 0)}</b></span>
      </div>
      <div class="candidate-foot">
        <span class="provenance ${candidate.feasible ? (candidate.measurable ? "calculated" : "estimated") : "failed"}">${candidate.feasible
          ? (candidate.measurable ? "change measured · constraints pass" : "visual change only")
          : "constraint failure"}</span>
        <button class="btn small" data-apply-candidate="${esc(candidate.id)}"
          ${disabled ? "disabled" : ""} title="${stale ? "Rerun after the design changed" : "Review and confirm before applying"}">Apply…</button>
      </div>
      ${candidate.error ? `<p class="provenance failed">${esc(candidate.error)}</p>` : ""}
    </article>`;
  }).join("");
  renderScatter(result, candidates);
  const selected = candidates.find((item) => item.id === DESIGN.selectedCandidate);
  renderCandidateDetail(selected, result);
  renderCandidateCompare();
  renderComparisonDock();
}

async function runOptimisation() {
  if (DESIGN.optimiseBusy) return;
  const objective = $("#optimiseObjective")?.value || "weight";
  const budget = Number($("#optimiseBudget")?.value || 9);
  const x = $("#optimiseAxisX")?.value || DESIGN.optimiseAxes[0] || "weight";
  const y = $("#optimiseAxisY")?.value || DESIGN.optimiseAxes[1] || "cost";
  if (x === y) { toast("scatter axes must be different", true); return; }
  DESIGN.optimiseAxes = [x, y];
  const token = ++DESIGN.optimiseToken;
  DESIGN.optimiseBusy = true;
  DESIGN.pendingApply = null;
  DESIGN.rollback = null;
  const status = $("#optimiseStatus");
  if (status) status.textContent = `Solving and verifying ${budget} candidates…`;
  setLoading(true, "solving optimisation candidates");
  try {
    const result = await api("/api/optimise", { objective, budget, axes: [x, y] });
    if (token !== DESIGN.optimiseToken) return;
    DESIGN.optimisation = result;
    if (!result.candidates?.some((item) => item.id === DESIGN.selectedCandidate)) {
      DESIGN.selectedCandidate = null;
    }
    renderOptimisation();
    const winner = (result.candidates || []).find((item) => item.id === result.winner);
    toast(winner ? `recommendation: ${winner.label}` : "optimisation returned no candidates");
  } catch (error) {
    if (status) status.textContent = `Optimisation failed: ${error.message}`;
    toast(error.message, true);
  } finally {
    DESIGN.optimiseBusy = false;
    setLoading(false);
  }
}

async function previewCandidate(id) {
  const result = DESIGN.optimisation;
  const candidate = (result?.candidates || []).find((item) => item.id === id);
  if (!candidate) { toast("that candidate is no longer available", true); return; }
  if (optimisationStale(result)) {
    toast("rerun optimisation after the design changed", true);
    return;
  }
  const token = ++DESIGN.previewToken;
  setLoading(true, `building 3D preview of ${candidate.label}`);
  try {
    const payload = await api("/api/optimise/preview", {
      changes: candidate.changes || [],
      baseline_checksum: result.baseline_checksum,
      label: candidate.label,
    });
    if (token !== DESIGN.previewToken) return;
    const received = Number(payload.revision || responseRevision(payload) || 0);
    if (received && received !== appliedRevision) {
      toast("the design changed; preview discarded", true);
      return;
    }
    DESIGN.previewId = payload.preview;
    for (const id of ["btnClearPreview", "btnClearPreviewToolbar"]) {
      const button = $(`#${id}`);
      if (button) button.hidden = false;
    }
    viewerEvent("watchcad:model-url", {
      url: `/api/model.glb?preview=${encodeURIComponent(payload.preview)}`,
      session: currentSession(),
      revision: received,
      checksum: String(payload.checksum || ""),
      modification_id: responseHeader(payload, "X-Modification-ID")
        || String(STATE?.modification_id || ""),
      preview: true,
      preview_id: String(payload.preview || ""),
    });
    toast(`previewing ${candidate.label}; the live design is unchanged`);
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

function clearCandidatePreview() {
  DESIGN.previewToken += 1;
  DESIGN.previewId = "";
  for (const id of ["btnClearPreview", "btnClearPreviewToolbar"]) {
    const button = $(`#${id}`);
    if (button) button.hidden = true;
  }
  viewerEvent("watchcad:model-url", { url: "", ...livePreviewMeta() });
}

function armCandidateApply(id) {
  DESIGN.pendingApply = id;
  DESIGN.selectedCandidate = id;
  renderOptimisation();
  toast("review the diff, then confirm the apply");
}

async function applyCandidate(id) {
  const result = DESIGN.optimisation;
  const candidate = (result?.candidates || []).find((item) => item.id === id);
  if (!candidate) { toast("that candidate is no longer available", true); return; }
  const current = STATE?.spec?.data?.derived?.checksum || "";
  if (result.baseline_checksum && current && result.baseline_checksum !== current) {
    toast("the design changed; rerun optimisation before applying", true);
    return;
  }
  if (!candidate.feasible) { toast("candidate failed a hard constraint", true); return; }
  const changes = (candidate.changes || []).map((change) => ({
    path: change.path, to: change.value, from: change.from,
  }));
  if (!changes.length) { toast("this candidate has no changes", true); return; }
  setLoading(true, `applying ${candidate.label}`);
  try {
    const payload = await api("/api/agent/variant", {
      variant: { label: candidate.label, rationale: candidate.rationale, changes },
      mode: "safe",
    });
    applyAgentResult(payload);
    CHAT.messages.push(assistantFromAgent(payload));
    renderChat();
    DESIGN.pendingApply = null;
    DESIGN.selectedCandidate = id;
    clearCandidatePreview();
    renderOptimisation();
    await prepareCandidateRollback(candidate, payload);
    const failed = Number(payload.verification?.fail ?? payload.summary?.fail ?? 0);
    toast(failed
      ? `applied with ${failed} failing check(s); review Rollback before continuing`
      : `applied ${candidate.label} as a new version; Rollback is available`);
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

async function prepareCandidateRollback(candidate, payload) {
  const baseline = String(payload.before_checksum
    || DESIGN.optimisation?.baseline_checksum || "");
  DESIGN.rollback = {
    candidateId: candidate.id,
    label: candidate.label || candidate.id,
    baseline,
    applied: String(payload.after_checksum || ""),
    // ``applied`` is the solver-produced diff and is the only place with the
    // real pre-apply values.  ``changes`` is the requested blueprint and may
    // only carry ``value``/``label``, so it cannot describe a rollback.
    changes: (candidate.applied?.length ? candidate.applied : candidate.changes || [])
      .map((change) => ({
        path: change.path,
        from: change.from,
        to: change.to ?? change.value,
      })),
    versionId: "",
    armed: false,
    busy: false,
    error: "",
  };
  try {
    // The apply already captured its post-apply version.  Find the version in
    // that history whose checksum is the pre-apply baseline; do not take a new
    // snapshot, which would solve the spec again and produce a new checksum.
    const history = await api("/api/agent/history");
    const versions = history.history || [];
    const match = versions.slice().reverse().find((version) =>
      Boolean(baseline) && version.checksum === baseline);
    if (match) DESIGN.rollback.versionId = String(match.id || "");
    else DESIGN.rollback.error = "Baseline version was not found in history; rollback is unavailable.";
  } catch (error) {
    DESIGN.rollback.error = `Rollback lookup failed: ${error.message}`;
  }
  renderOptimisation();
}

function armCandidateRollback() {
  const rollback = DESIGN.rollback;
  if (!rollback?.versionId) {
    toast(rollback?.error || "no baseline version is available", true);
    return;
  }
  rollback.armed = true;
  renderOptimisation();
}

async function confirmCandidateRollback() {
  const rollback = DESIGN.rollback;
  if (!rollback?.versionId || rollback.busy) return;
  rollback.busy = true;
  renderOptimisation();
  setLoading(true, "restoring the baseline version");
  try {
    const state = await api("/api/agent/restore", { id: rollback.versionId });
    applyState(state);
    DESIGN.pendingApply = null;
    DESIGN.rollback = null;
    clearCandidatePreview();
    CHAT.messages.push({ role: "assistant",
      lead: `Rolled back ${rollback.label}. The baseline version was committed as a new revision.` });
    renderChat();
    renderOptimisation();
    toast("rolled back the applied candidate");
  } catch (error) {
    rollback.busy = false;
    rollback.error = `Rollback failed: ${error.message}`;
    renderOptimisation();
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

/* ------------------------------------------------------- studio dialogs */
function hideModal(id) {
  const modal = $(`#${id}`);
  if (modal) modal.hidden = true;
}

function showModal(id) {
  const modal = $(`#${id}`);
  if (modal) modal.hidden = false;
}

function openMovementModal() {
  showModal("movementModal");
  if (!MOVEMENT.catalog) loadMovementCatalog();
  else renderMovement();
}

async function openHistoryModal() {
  showModal("historyModal");
  await loadVersions();
}

function openCompareModal() {
  showModal("compareModal");
  if (!WORKSPACE.compare.size && DESIGN.optimisation?.winner) {
    WORKSPACE.compare.add(DESIGN.optimisation.winner);
  }
  renderCandidateCompare();
}

async function loadVersions() {
  try {
    const data = await api("/api/agent/history");
    WORKSPACE.versions = data.history || [];
    if (STATE?.session?.versions) STATE.session.versions = WORKSPACE.versions;
    renderVersionList();
    renderTimelineDock();
    if (WORKSPACE.historyVersion) await selectVersion(WORKSPACE.historyVersion);
    return WORKSPACE.versions;
  } catch (error) {
    const list = $("#versionList");
    if (list) list.innerHTML = `<div class="empty-note">History unavailable: ${esc(error.message)}</div>`;
    return [];
  }
}

function renderVersionList() {
  const holder = $("#versionList");
  if (!holder) return;
  if (!WORKSPACE.versions.length) {
    holder.innerHTML = `<div class="empty-note">No versions yet. Create a snapshot to capture this design.</div>`;
    return;
  }
  holder.innerHTML = WORKSPACE.versions.slice().reverse().map((version) =>
    `<div class="version-row ${WORKSPACE.historyVersion === version.id ? "selected" : ""}">
      <span class="version-copy"><b>${esc(version.label || `Version ${version.index ?? ""}`)}</b>
        <small>${esc(version.kind || "change")} · ${esc(formatVersionTime(version.at))} · ${esc(String(version.checksum || "").slice(0, 12))}</small></span>
      <span class="version-actions">
        <button class="btn small" data-version-compare="${esc(version.id)}">Compare</button>
        <button class="btn small" data-version-restore="${esc(version.id)}">Restore</button>
      </span>
    </div>`).join("");
  renderVersionCompare();
}

async function selectVersion(id) {
  WORKSPACE.historyVersion = id;
  renderVersionList();
  const holder = $("#versionCompare");
  if (!holder) return;
  holder.innerHTML = `<div class="empty-note">Loading version…</div>`;
  try {
    const version = await api(`/api/agent/version?id=${encodeURIComponent(id)}`);
    renderVersionDiff(version);
  } catch (error) {
    holder.innerHTML = `<div class="empty-note">Cannot load version: ${esc(error.message)}</div>`;
  }
}

function flattenSpec(value, prefix = "", out = {}) {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    out[prefix] = value;
    return out;
  }
  for (const [key, child] of Object.entries(value)) {
    if (key === "derived") continue;
    const path = prefix ? `${prefix}.${key}` : key;
    if (child && typeof child === "object" && !Array.isArray(child)) flattenSpec(child, path, out);
    else out[path] = child;
  }
  return out;
}

function renderVersionDiff(version) {
  const holder = $("#versionCompare");
  if (!holder) return;
  const before = flattenSpec(version.spec || {});
  const after = flattenSpec(STATE?.spec?.data || {});
  const paths = [...new Set([...Object.keys(before), ...Object.keys(after)])].filter((path) =>
    JSON.stringify(before[path]) !== JSON.stringify(after[path])).slice(0, 60);
  const rows = paths.map((path) => `<div class="diff-line">
      <span>${esc(path)}</span><span class="from">${esc(metric(before[path]))}</span>
      <span class="to">${esc(metric(after[path]))}</span></div>`).join("")
    || `<div class="empty-note">This version matches the current writable specification.</div>`;
  holder.innerHTML = `<div class="design-head"><h3>${esc(version.label || `Version ${version.index}`)}</h3>
      <span class="provenance">${esc(version.kind || "change")}</span></div>
    <p class="design-note">Left: saved version · middle: version value · right: current design. Comparing does not change the live specification.</p>
    ${rows}`;
}

function armVersionRestore(id) {
  const version = WORKSPACE.versions.find((item) => item.id === id);
  if (!version) return;
  WORKSPACE.restoreId = id;
  const holder = $("#restoreConfirm");
  if (!holder) return;
  holder.hidden = false;
  holder.innerHTML = `<b>Restore “${esc(version.label || `Version ${version.index}`)}”?</b>
    This commits the saved design as a new revision and increments the version counter. The current design remains in history.
    <div class="modal-actions">
      <button class="btn small primary" data-confirm-restore="${esc(id)}">Confirm restore</button>
      <button class="btn small ghost" data-cancel-restore="1">Cancel</button>
    </div>`;
}

async function createSnapshot() {
  const label = $("#snapshotLabel")?.value?.trim() || "Manual snapshot";
  try {
    const payload = await api("/api/agent/snapshot", { label });
    applyState(payload, { scene: false });
    await loadVersions();
    toast(`snapshot created: ${label}`);
  } catch (error) {
    toast(error.message, true);
  }
}

async function restoreVersion(id) {
  try {
    const payload = await api("/api/agent/restore", { id });
    if (!applyState(payload)) {
      toast("the design changed while restoring; refresh history and try again", true);
      return;
    }
    WORKSPACE.restoreId = null;
    const confirm = $("#restoreConfirm");
    if (confirm) confirm.hidden = true;
    await loadVersions();
    toast("version restored as a new revision; Undo is available");
  } catch (error) {
    toast(error.message, true);
  }
}

function renderCandidateCompare() {
  const holder = $("#candidateCompare");
  if (!holder) return;
  const result = DESIGN.optimisation;
  if (!result) {
    holder.innerHTML = `<div class="empty-note">Run the optimiser first.</div>`;
    return;
  }
  const candidates = result.candidates || [];
  const selected = [...WORKSPACE.compare].filter((id) =>
    id === "baseline" || candidates.some((item) => item.id === id));
  const chosen = comparisonRows();
  const axes = result.axes || [];
  const chooser = [`<label class="movement-check"><input type="checkbox" data-compare-toggle="baseline"
    ${selected.includes("baseline") ? "checked" : ""}> baseline</label>`,
  ...candidates.map((item) => `<label class="movement-check"><input type="checkbox"
    data-compare-toggle="${esc(item.id)}" ${selected.includes(item.id) ? "checked" : ""}> ${esc(item.label || item.id)}</label>`)].join("");
  const table = chosen.length ? `<table class="compare-table">
      <thead><tr><th>Design</th>${axes.map((name) =>
        `<th>${esc(optMeta(name, result).label || name)}</th>`).join("")}<th>Mass</th><th>Cost</th><th>Verdict</th><th>Action</th></tr></thead>
      <tbody>${chosen.map((row) => `<tr>
        <td><b>${esc(row.label || "Baseline")}</b></td>
        ${axes.map((name) => `<td>${metric(row.objective_values?.[name])}</td>`).join("")}
        <td>${metric(row.metrics?.mass_g)} g</td>
        <td>$${metric(row.metrics?.estimated_unit_cost_usd)}</td>
        <td>${row.feasible === false ? "constraint failure" : "constraints pass"}</td>
        <td>${row.id && row.id !== "baseline"
          ? `<button class="btn small" data-preview-candidate="${esc(row.id)}">Preview</button>
             <button class="btn small" data-apply-candidate="${esc(row.id)}">Apply…</button>` : "current design"}</td>
      </tr>`).join("")}</tbody></table>` : `<div class="empty-note">Select at least one design.</div>`;
  holder.innerHTML = `<div class="movement-filter-row">${chooser}</div>${table}
    <p class="design-note">Preview builds a revision-scoped GLB without changing the live design. Applying opens a separate confirmation and a new undoable revision.</p>`;
}

/* ------------------------------------------------------ movement database */
function movementParams() {
  const params = new URLSearchParams();
  const q = $("#movementSearch")?.value?.trim();
  const maker = $("#movementMaker")?.value;
  const type = $("#movementType")?.value;
  if (q) params.set("q", q);
  if (maker) params.set("maker", maker);
  if (type) params.set("type", type);
  for (const [id, key] of [["movementMinDiameter", "min_diameter"],
    ["movementMaxDiameter", "max_diameter"],
    ["movementMaxThickness", "max_thickness"]]) {
    const value = $(`#${id}`)?.value;
    if (value !== "" && value !== undefined) params.set(key, value);
  }
  if ($("#movementUnknown")?.checked) params.set("include_unknown", "1");
  return params;
}

function populateMovementFilters() {
  const maker = $("#movementMaker");
  if (!maker || !MOVEMENT.catalog) return;
  const current = maker.value;
  const makers = MOVEMENT.catalog.makers || [];
  maker.innerHTML = `<option value="">All makers</option>`
    + makers.map((name) => `<option value="${esc(name)}">${esc(name)}</option>`).join("");
  if (makers.includes(current)) maker.value = current;
}

async function loadMovementCatalog() {
  if (MOVEMENT.catalog) { populateMovementFilters(); renderMovement(); return; }
  MOVEMENT.error = "";
  try {
    const data = await api(withSession("/api/movements"));
    MOVEMENT.catalog = data;
    MOVEMENT.list = data.movements || [];
    populateMovementFilters();
    renderMovement();
  } catch (error) {
    MOVEMENT.error = error.message;
    renderMovement();
  }
}

async function loadMovementList() {
  MOVEMENT.error = "";
  try {
    const params = movementParams();
    const data = await api(withSession(`/api/movements?${params.toString()}`));
    MOVEMENT.catalog = data;
    MOVEMENT.list = data.movements || [];
    populateMovementFilters();
    renderMovement();
  } catch (error) {
    MOVEMENT.error = error.message;
    renderMovement();
  }
}

async function loadMovementDetail(id) {
  if (!id) return;
  MOVEMENT.loading = true;
  MOVEMENT.error = "";
  MOVEMENT.proposal = null;
  renderMovement();
  try {
    const data = await api(withSession(`/api/movements/detail?id=${encodeURIComponent(id)}`));
    MOVEMENT.detail = data;
  } catch (error) {
    MOVEMENT.error = error.message;
  } finally {
    MOVEMENT.loading = false;
    renderMovement();
  }
}

function movementValue(value) {
  if (value === null || value === undefined || value === "") return "not published";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") return `${fmt(value, 2)}`;
  return String(value);
}

function fitStatus(status) {
  const key = String(status || "UNKNOWN").toLowerCase();
  return `<span class="fit-status ${esc(key)}">${esc(status)}</span>`;
}

function movementSpecRows(record, provenance) {
  const groups = [
    ["Identity", ["manufacturer", "calibre", "line", "type", "winding",
      "manual_winding", "hacking"]],
    ["Envelope", ["diameter_mm", "case_fitting_diameter_mm", "overall_diameter_mm",
      "thickness_mm", "stack_height_mm"]],
    ["Dial and hands", ["dial.max_diameter_mm", "dial.date_position",
      "hand_fitting.hour_mm", "hand_fitting.minute_mm", "hand_fitting.second_mm"]],
    ["Stem", ["stem.position_height_mm", "stem.diameter_mm",
      "stem.distance_from_centre_mm"]],
    ["Performance", ["frequency_bph", "power_reserve_h", "jewels",
      "accuracy_s_per_day", "lift_angle_deg"]],
    ["Mounting", ["mounting.method", "mounting.caseback"]],
  ];
  const label = (path) => path.split(".").pop().replaceAll("_", " ");
  return groups.map(([title, paths]) => {
    const rows = paths.map((path) => {
      const prov = provenance[path] || { value: getPath(record, path), status: "unknown" };
      const source = prov.source_url
        ? ` <a href="${esc(prov.source_url)}" target="_blank" rel="noreferrer noopener">source</a>` : "";
      return `<tr>
        <th title="${esc(path)}">${esc(label(path))}</th>
        <td>${esc(movementValue(prov.value))}</td>
        <td><span class="prov ${esc(prov.status || "unknown")}">${esc(prov.status || "unknown")}</span>${source}
          ${prov.note ? `<div class="movement-note">${esc(prov.note)}</div>` : ""}</td>
      </tr>`;
    }).join("");
    return `<table class="movement-table"><caption>${esc(title)}</caption><tbody>${rows}</tbody></table>`;
  }).join("");
}

function envelopeSvg(envelope) {
  if (!envelope) return "";
  const caseD = Number(envelope.case_diameter_mm) || 40;
  const moveD = Number(envelope.movement_diameter_mm) || 26;
  const caseT = Number(envelope.case_thickness_mm) || 11;
  const moveT = Number(envelope.movement_thickness_mm) || 4.6;
  const scale = 58 / Math.max(1, caseD / 2);
  const cx = 64, cy = 64;
  const rCase = (caseD / 2) * scale;
  const rMove = (moveD / 2) * scale;
  const sideScale = Math.min(6, 90 / Math.max(caseT, 1));
  const x0 = 150, y0 = 24;
  return `<svg class="envelope-svg" viewBox="0 0 244 130" role="img"
      aria-label="Case and movement envelope preview">
    <title>Case Ø${fmt(caseD)} mm against movement Ø${fmt(moveD)} mm</title>
    <circle cx="${cx}" cy="${cy}" r="${rCase}" fill="none" stroke="#59677a" stroke-width="1.4"/>
    <circle cx="${cx}" cy="${cy}" r="${rMove}" fill="rgba(100,168,232,.14)" stroke="#64a8e8" stroke-width="1.2"/>
    <line x1="${cx - rCase}" y1="${cy}" x2="${cx + rCase}" y2="${cy}" stroke="#59677a" stroke-dasharray="3 3"/>
    <text x="${cx}" y="${cy + rCase + 12}" text-anchor="middle" class="svg-label">top · Ø case / movement</text>
    <rect x="${x0}" y="${y0}" width="${caseT * sideScale}" height="76" fill="none" stroke="#59677a" stroke-width="1.4"/>
    <rect x="${x0}" y="${y0 + 6}" width="${moveT * sideScale}" height="64" fill="rgba(100,168,232,.14)" stroke="#64a8e8" stroke-width="1.2"/>
    <text x="${x0}" y="${y0 + 90}" class="svg-label">section · H case / movement</text>
  </svg>`;
}

function movementDetailHtml() {
  const detail = MOVEMENT.detail;
  if (!detail) return MOVEMENT.loading
    ? `<p class="movement-empty">Loading movement record…</p>`
    : `<p class="movement-empty">Choose a calibre to inspect its published specifications, provenance and fit.</p>`;
  const record = detail.record;
  const fit = detail.compatibility || {};
  const checks = fit.checks || [];
  const envelope = detail.envelope || {};
  const proposal = MOVEMENT.proposal;
  const counts = fit.counts || {};
  const suggested = proposal?.suggested_changes || [];
  const identity = proposal?.variant?.changes || [];
  const missing = detail.missing || [];
  const sources = detail.sources || record.sources_full || [];
  const diffRows = [...identity, ...suggested].map((change) =>
    `<tr><td>${esc(change.path)}</td><td>${esc(movementValue(change.from))}</td>
      <td>${esc(movementValue(change.to))}</td>
      <td>${esc(change.reason || change.note || "")}</td></tr>`).join("");
  return `<section class="movement-record">
    <div class="movement-record-head">
      <div>
        <h3>${esc(record.name)}</h3>
        <p>${esc(record.manufacturer)} · ${esc(record.type)} · ${esc(record.status)} ·
          verified ${esc(record.verified_at)}</p>
      </div>
      <div class="movement-score">${fitStatus(fit.overall)}
        <span>${counts.PASS || 0} pass · ${counts.WARNING || 0} warn ·
          ${counts.FAIL || 0} fail · ${counts.UNKNOWN || 0} unknown</span></div>
    </div>
    ${MOVEMENT.loading ? `<p class="provenance">Refreshing…</p>` : ""}
    ${movementSpecRows(record, detail.provenance || {})}
    <div class="movement-envelope-wrap">
      ${envelopeSvg(envelope)}
      <dl class="movement-envelope">
        <div><dt>Case</dt><dd>Ø${fmt(envelope.case_diameter_mm)} × ${fmt(envelope.case_thickness_mm)} mm</dd></div>
        <div><dt>Case bore</dt><dd>Ø${fmt(envelope.case_bore_mm)} mm</dd></div>
        <div><dt>Movement</dt><dd>Ø${fmt(envelope.movement_diameter_mm)} × ${fmt(envelope.movement_thickness_mm)} mm</dd></div>
        <div><dt>Radial clearance</dt><dd>${envelope.radial_clearance_mm === null ? "unknown" : `${fmt(envelope.radial_clearance_mm, 3)} mm`}</dd></div>
      </dl>
    </div>
    <h4>Compatibility report</h4>
    <div class="fit-list">${checks.map((check) => `<article class="fit-check ${esc(check.status.toLowerCase())}">
      <div class="fit-check-head">${fitStatus(check.status)} <b>${esc(check.label)}</b></div>
      <p>${esc(check.detail)}</p>
      ${check.fix ? `<div class="movement-note">Suggested: ${esc(check.fix.path)} → ${esc(movementValue(check.fix.to))}</div>` : ""}
    </article>`).join("")}</div>
    <p class="movement-assumption">${esc(fit.assumptions?.note || "")}</p>
    <div class="movement-propose">
      <div>
        <h4>Adopt this calibre</h4>
        <p class="movement-note">The proposal is a diff only. Nothing changes until you confirm below; applying runs the solver, mesh builder and verifier.</p>
      </div>
      <button class="btn small primary" data-movement-propose="${esc(record.id)}">Review fit proposal</button>
    </div>
    ${proposal ? `<div class="movement-proposal">
      <div class="movement-proposal-head">
        <b>Spec diff</b>
        <span class="provenance">baseline ${esc(String(proposal.baseline?.checksum || "").slice(0, 12))}</span>
      </div>
      ${diffRows ? `<table class="movement-diff"><thead><tr><th>path</th><th>from</th><th>to</th><th>reason</th></tr></thead><tbody>${diffRows}</tbody></table>`
        : `<p class="movement-note">The identity fields already match this record. No fit correction is suggested.</p>`}
      ${(proposal.notes || []).map((note) => `<p class="movement-note">${esc(note)}</p>`).join("")}
      ${(proposal.locked || []).length ? `<p class="movement-note locked-note">Locked fields are skipped: ${proposal.locked.map((item) => esc(item.path)).join(", ")}</p>` : ""}
      <p class="movement-note">Consequences: ${suggested.length} fit correction(s) would be applied with the movement identity. ${counts.FAIL || 0} check(s) currently fail and ${counts.UNKNOWN || 0} cannot be confirmed from the retained source.</p>
      <div class="movement-proposal-actions">
        <button class="btn small primary" data-movement-apply="fit">Apply movement + fit changes</button>
        <button class="btn small" data-movement-apply="identity">Apply movement identity only</button>
        <button class="btn small ghost" data-movement-cancel>Cancel</button>
      </div>
    </div>` : ""}
    <details class="movement-missing" ${missing.length ? "open" : ""}>
      <summary>${missing.length} unpublished field(s)</summary>
      <ul>${missing.map((item) => `<li><b>${esc(item.path)}</b> — ${esc(item.reason)}</li>`).join("")}</ul>
    </details>
    <h4>Sources</h4>
    <ul class="movement-sources">${sources.map((source) => `<li>
      <a href="${esc(source.url)}" target="_blank" rel="noreferrer noopener">${esc(source.name)}</a>
      <span>${esc(source.publisher)}${source.revision ? ` · ${esc(source.revision)}` : ""}${source.published ? ` · ${esc(source.published)}` : ""} · retrieved ${esc(source.retrieved)}</span>
      ${source.note ? `<small>${esc(source.note)}</small>` : ""}
    </li>`).join("")}</ul>
    <p class="movement-note">${esc(detail.current?.note || "")} Compatibility uses the current design as the baseline; it is not a tolerance stack or a solid-kernel interference check.</p>
  </section>`;
}

function renderMovement() {
  const list = $("#movementList");
  const detail = $("#movementDetail");
  if (!list || !detail) return;
  if (MOVEMENT.error) {
    list.innerHTML = `<p class="movement-empty bad">${esc(MOVEMENT.error)}</p>`;
    detail.innerHTML = "";
    return;
  }
  if (!MOVEMENT.catalog) {
    list.innerHTML = `<p class="movement-empty">Loading the sourced movement catalogue…</p>`;
    detail.innerHTML = "";
    return;
  }
  const items = MOVEMENT.list || [];
  list.innerHTML = items.length ? items.map((item) => {
    const active = MOVEMENT.detail?.record?.id === item.id;
    return `<button class="movement-item ${active ? "active" : ""}" data-movement="${esc(item.id)}">
      <span class="movement-item-name"><b>${esc(item.manufacturer)}</b> ${esc(item.calibre)}</span>
      <span class="movement-item-meta">${esc(item.type)} · Ø${fmt(item.diameter_mm)} × ${fmt(item.thickness_mm)} mm
        · ${item.missing_count} unpublished</span>
      <span class="prov ${esc(item.status)}">${esc(item.status)}</span>
    </button>`;
  }).join("") : `<p class="movement-empty">No records match those filters. Widen the dimensions or include unknown values.</p>`;
  detail.innerHTML = movementDetailHtml();
}

async function proposeMovement() {
  const id = MOVEMENT.detail?.record?.id;
  if (!id) return;
  MOVEMENT.loading = true;
  try {
    MOVEMENT.proposal = await api("/api/movements/propose", { id });
  } catch (error) {
    toast(error.message, true);
  } finally {
    MOVEMENT.loading = false;
    renderMovement();
  }
}

async function applyMovementProposal(scope) {
  const proposal = MOVEMENT.proposal;
  if (!proposal) return;
  const merged = new Map();
  const push = (change) => {
    if (!change?.path) return;
    merged.set(change.path, {
      path: change.path,
      from: change.from,
      to: change.to,
      note: change.reason || change.note || "movement fit",
    });
  };
  (proposal.variant?.changes || []).forEach(push);
  if (scope === "fit") (proposal.suggested_changes || []).forEach(push);
  const changes = [...merged.values()];
  if (!changes.length) { toast("no spec changes are needed for this movement", true); return; }
  const record = proposal.movement;
  const label = scope === "fit"
    ? `Fit ${record.name} with corrections`
    : `Fit ${record.name}`;
  setLoading(true, "applying movement through solver and verifier");
  try {
    const payload = await api("/api/agent/variant", {
      variant: {
        label,
        rationale: `Adopt ${record.manufacturer} ${record.calibre} from the sourced movement database.`,
        changes,
      },
      mode: "safe",
    });
    applyAgentResult(payload);
    CHAT.messages.push(assistantFromAgent(payload));
    renderChat();
    MOVEMENT.proposal = null;
    await loadMovementDetail(record.id);
    const failed = Number(payload.verification?.fail ?? payload.summary?.fail ?? 0);
    toast(failed
      ? `applied as a new design version with ${failed} failing check(s); inspect Checks`
      : "applied as a new design version; use undo to return to the previous version");
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

/* ------------------------------------------------------- AI providers */
function providerById(id) {
  return (DESIGN.providers || []).find((item) => item.id === id) || null;
}

function providerModal() {
  return $("#providerModal");
}

async function openProviders() {
  const modal = providerModal();
  if (modal) modal.hidden = false;
  const status = $("#providerStatus");
  if (status) {
    status.className = "provider-status";
    status.textContent = "Loading provider catalogue…";
  }
  try {
    const data = await api("/api/providers");
    DESIGN.providers = data.providers || [];
    const active = data.active || {};
    DESIGN.providerKey = Boolean(active.session_key);
    const provider = active.provider || data.settings?.provider || "openai-compatible";
    selectProvider(provider, {
      endpoint: data.settings?.url || active.url || "",
      model: data.settings?.model || active.model || "",
      vision: data.settings?.vision_model ?? active.vision_model ?? "",
      keepStatus: false,
    });
    renderProviderSecurity(data.security);
  } catch (error) {
    if (status) {
      status.className = "provider-status bad";
      status.textContent = `Could not load providers: ${error.message}`;
    }
  }
}

function closeProviders() {
  const modal = providerModal();
  if (modal) modal.hidden = true;
  const keyInput = $("#providerKey");
  if (keyInput) keyInput.value = "";
}

function renderProviderSecurity(security) {
  DESIGN.security = security || null;
  const hint = $("#settingsHint");
  if (!hint) return;
  hint.textContent = security?.persisted === false
    ? "Keys stay in server memory for this browser session and are never persisted."
    : "Endpoints and models are non-secret. Use AI provider for session keys.";
}

function renderProviderChoices() {
  const holder = $("#providerChoices");
  if (!holder) return;
  holder.innerHTML = (DESIGN.providers || []).map((provider) => {
    const active = provider.id === DESIGN.provider;
    const keyed = active && DESIGN.providerKey;
    return `<button type="button" class="provider-choice ${active ? "active" : ""}"
      data-provider="${esc(provider.id)}">
      <b>${esc(provider.name || provider.id)}</b>
      <span>${esc(provider.model || "")}</span>
      ${keyed ? '<span class="keyed">key held for this session</span>' : ""}
    </button>`;
  }).join("");
}

function providerDatalist(provider) {
  const list = $("#providerModels");
  if (!list) return;
  list.innerHTML = (provider?.models || []).map((model) =>
    `<option value="${esc(model)}"></option>`).join("");
}

function selectProvider(id, options = {}) {
  const provider = providerById(id) || providerById("openai-compatible") || {
    id, name: id, url: "", model: "", vision_model: "", models: [], capabilities: {},
  };
  DESIGN.provider = provider.id;
  DESIGN.capabilityKey = "";
  renderProviderChoices();
  providerDatalist(provider);
  const endpoint = $("#providerEndpoint");
  const model = $("#providerModel");
  const vision = $("#providerVision");
  if (endpoint) endpoint.value = options.endpoint || provider.url || "";
  if (model) model.value = options.model || provider.model || "";
  if (vision) vision.value = options.vision ?? provider.vision_model ?? "";
  renderProviderCaps(provider.capabilities);
  if (!options.keepStatus) {
    const status = $("#providerStatus");
    if (status) {
      status.className = "provider-status";
      status.textContent = provider.note || "Enter a key to test this provider.";
    }
  }
}

function renderProviderCaps(caps) {
  const holder = $("#providerCaps");
  if (!holder) return;
  const names = ["streaming", "tools", "json", "images"];
  holder.innerHTML = names.map((name) => {
    const entry = (caps || {})[name];
    const on = typeof entry === "object" && entry !== null
      ? Boolean(entry.supported) : Boolean(entry);
    const detail = typeof entry === "object" && entry !== null
      ? (entry.source || "") : "";
    return `<span class="cap ${on ? "on" : ""}" title="${esc(detail)}">${name}</span>`;
  }).join("");
}

function providerPayload() {
  const keyInput = $("#providerKey");
  return {
    provider: DESIGN.provider || "openai-compatible",
    endpoint: $("#providerEndpoint")?.value?.trim() || "",
    model: $("#providerModel")?.value?.trim() || "",
    vision_model: $("#providerVision")?.value?.trim() || "",
    key: keyInput?.value?.trim() || "",
  };
}

function setProviderStatus(text, tone = "") {
  const status = $("#providerStatus");
  if (!status) return;
  status.className = `provider-status ${tone}`.trim();
  status.textContent = text;
}

function applyProviderPayload(data) {
  if (data.providers) DESIGN.providers = data.providers;
  const active = data.active || {};
  DESIGN.providerKey = Boolean(active.session_key ?? data.session_key);
  if (active.provider) DESIGN.provider = active.provider;
  DESIGN.capabilities = data.capabilities || {};
  renderProviderChoices();
  renderProviderCaps(DESIGN.capabilities);
  renderProviderSecurity(data.security);
}

function capabilityKey(payload) {
  return `${payload.provider || ""}|${payload.endpoint || ""}|${payload.model || ""}`;
}

async function testProvider() {
  const payload = providerPayload();
  if (!payload.key && !DESIGN.providerKey) {
    setProviderStatus("Enter an API key before testing.", "bad");
    return;
  }
  setProviderStatus("Testing the endpoint with small live requests…");
  const button = $("#btnProviderTest");
  if (button) button.disabled = true;
  try {
    const result = await api("/api/providers/test", payload);
    if (result.ok) {
      // Remember measured capabilities so the preset flags returned by a later
      // save do not overwrite what the probe actually observed.
      DESIGN.capabilityKey = capabilityKey(payload);
      DESIGN.capabilities = result.capabilities || {};
    }
    renderProviderCaps(result.capabilities || {});
    if (result.ok) {
      setProviderStatus(`Connection works. Endpoint ${result.endpoint} · model ${result.model}.`, "good");
    } else {
      setProviderStatus(`Connection failed: ${result.error || "no detail"}`, "bad");
    }
    return result;
  } catch (error) {
    setProviderStatus(`Connection failed: ${error.message}`, "bad");
    return null;
  } finally {
    if (button) button.disabled = false;
  }
}

async function saveProvider() {
  const payload = providerPayload();
  if (!payload.endpoint) {
    setProviderStatus("Enter an endpoint URL for this provider.", "bad");
    return;
  }
  if (!payload.key && !DESIGN.providerKey) {
    setProviderStatus("Enter an API key to hold for this session.", "bad");
    return;
  }
  setProviderStatus("Saving the non-secret endpoint settings and the session key…");
  try {
    const data = await api("/api/providers/save", payload);
    const measured = DESIGN.capabilities;
    const measuredKey = DESIGN.capabilityKey;
    applyProviderPayload(data);
    if (measuredKey && measuredKey === capabilityKey(payload)) {
      DESIGN.capabilities = measured;
      renderProviderCaps(measured);
    }
    const keyInput = $("#providerKey");
    if (keyInput) keyInput.value = "";
    const useLlm = $("#useLlm");
    const ready = Boolean(data.llm?.key_configured || data.session_key);
    if (useLlm) useLlm.checked = ready;
    if (ready) {
      CHAT.engine = "llm ready";
      renderChat();
    }
    setProviderStatus(
      "Saved. The endpoint and model are persisted; the key lives only in server memory for this session.",
      "good");
    toast("AI provider saved for this session");
  } catch (error) {
    setProviderStatus(`Save failed: ${error.message}`, "bad");
  }
}

async function removeProvider() {
  setProviderStatus("Removing the session key…");
  try {
    const data = await api("/api/providers/remove", {});
    applyProviderPayload(data);
    const keyInput = $("#providerKey");
    if (keyInput) keyInput.value = "";
    const useLlm = $("#useLlm");
    const ready = Boolean(data.llm?.key_configured);
    if (useLlm) useLlm.checked = ready;
    CHAT.engine = ready ? "llm ready" : "local rules";
    renderChat();
    setProviderStatus(
      ready
        ? "Session key removed. The endpoint stays saved; an environment key still provides the model."
        : "Session key removed. The endpoint and model stay saved; chat falls back to the deterministic engine.",
      "good");
    toast("session key removed");
  } catch (error) {
    setProviderStatus(`Remove failed: ${error.message}`, "bad");
  }
}

/* --------------------------------------------------------------- header */
function renderHeader() {
  if (!STATE) return;
  const s = STATE.summary || {};
  const spec = STATE.spec.data;
  const name = spec.meta?.name || "Untitled";
  const chips = [];
  chips.push(`<span class="chip info"><b>${esc(name)}</b>${esc(spec.case.material)}</span>`);
  if (s.fail) chips.push(`<span class="chip bad"><b>${s.fail}</b> failed</span>`);
  else chips.push(`<span class="chip good"><b>0</b> failures</span>`);
  chips.push(`<span class="chip"><b>${s.calculated ?? 0}</b> calculated</span>`);
  chips.push(`<span class="chip"><b>${s.estimated ?? 0}</b> estimated</span>`);
  chips.push(`<span class="chip"><b>${s.needs_test ?? 0}</b> needs test</span>`);
  chips.push(`<span class="chip"><b>${fmt(STATE.scene.mass_g, 1)}</b> g</span>`);
  chips.push(`<span class="chip">${(STATE.scene.triangles || 0).toLocaleString()} tris</span>`);
  const checksum = spec.derived?.checksum || "";
  if (checksum) chips.push(`<span class="chip" title="spec checksum">${esc(checksum.slice(0, 10))}</span>`);
  $("#summaryBar").innerHTML = chips.join("");

  const project = $("#projectName");
  if (project) project.textContent = name;
  const saving = appliedRevision > renderedRevision;
  const save = $("#saveStatus");
  if (save) {
    save.textContent = saving ? "syncing geometry" : "saved";
    save.classList.toggle("dirty", saving);
  }
  const header = $("#headerStatus");
  if (header) {
    header.textContent = `revision ${appliedRevision || state.revision || 0} · version ${spec.meta?.version ?? 1} · ${checksum.slice(0, 12) || "no checksum"}`;
  }
  const undo = $("#btnUndo");
  const redo = $("#btnRedo");
  if (undo) undo.disabled = !Boolean(STATE.session?.can_undo);
  if (redo) redo.disabled = !Boolean(STATE.session?.can_redo);
  const ai = $("#globalAiStatus");
  if (ai) {
    const provider = CHAT.engine || AGENT.engine || "local rules";
    ai.textContent = provider.length > 22 ? `${provider.slice(0, 21)}…` : provider;
    ai.classList.toggle("ready", provider !== "local rules");
    ai.title = provider === "local rules"
      ? "Local deterministic engine is always available"
      : provider;
  }
  const engineering = $("#engineeringToolStatus");
  if (engineering) engineering.textContent = s.fail
    ? `${s.fail} failing check${s.fail === 1 ? "" : "s"} · solver-backed`
    : "all checks pass · solver-backed";
  const designStatus = $("#designToolStatus");
  if (designStatus) designStatus.textContent = `mesh revision ${appliedRevision || state.revision || 0}`;
}

function renderFacts() {
  if (!STATE) return;
  const spec = STATE.spec.data;
  const derived = spec.derived || {};
  const comps = Object.keys(spec.movement.complications || {});
  const stack = derived.stack || {};
  const rows = [
    ["Case", `Ø ${fmt(spec.case.diameter_mm, 1)} × ${fmt(spec.case.thickness_mm, 1)} mm`],
    ["Lug-to-lug", `${fmt(spec.case.lug_to_lug_mm, 1)} mm`],
    ["Lug width", `${fmt(spec.case.lug_width_mm, 1)} mm`],
    ["Water", `${spec.case.water_resistance_m} m`],
    ["Crystal", `${spec.case.crystal}, ${spec.case.crystal_type}`],
    ["Dial", `${spec.dial.color} · ${spec.dial.index_style}`],
    ["Movement", `${spec.movement.kind}${spec.movement.kind === "mechanical" ? ", " + spec.movement.winding : ""}`],
    ["Complications", comps.length ? comps.join(", ") : "none"],
    ["Stack margin", `${fmt(stack.margin_mm, 2)} mm`],
    ["Mass (mesh)", `${fmt(STATE.scene.mass_g, 2)} g`],
    ["Parts", `${STATE.scene.parts}`],
    ["Triangles", `${(STATE.scene.triangles || 0).toLocaleString()}`],
    ["Checksum", (spec.derived?.checksum || "").slice(0, 12)],
  ];
  $("#facts").innerHTML = rows
    .map(([key, value]) => `<dt>${esc(key)}</dt><dd>${esc(value)}</dd>`).join("");

  const report = Array.isArray(STATE.report) ? STATE.report.slice(-7) : [];
  $("#why").innerHTML = report.length
    ? report.map((row) => {
        let value = row.value;
        if (value && typeof value === "object") value = JSON.stringify(value);
        value = String(value ?? "").slice(0, 64);
        return `<div><b>${esc(row.field || "")}</b> ${esc(value)}</div>`;
      }).join("")
    : `<div>No derivation report yet.</div>`;
}

function renderExamples() {
  const holder = $("#examples");
  if (!SCHEMA) return;
  holder.innerHTML = (SCHEMA.ideas || []).map((item) =>
    `<button data-preset="${esc(item.id)}" title="${esc(item.prompt)}">${esc(item.name)}</button>`
  ).join("");
}

/* ----------------------------------------------------------------- agent */
const cloneSpec = (spec) => {
  try { return structuredClone(spec); } catch { return JSON.parse(JSON.stringify(spec)); }
};

function currentMode() {
  const select = $("#autonomy");
  const value = select && select.value;
  return AGENT_MODES.includes(value) ? value : "autonomous";
}

function seedChat() {
  if (CHAT.messages.length || !STATE) return;
  const spec = STATE.spec.data;
  const c = spec.case || {};
  const m = spec.movement || {};
  CHAT.messages.push({
    role: "assistant",
    lead: `Hello. This is currently a **${fmt(c.diameter_mm, 0)} mm `
      + `${c.material || "steel"} ${m.kind || "mechanical"} watch**. `
      + "You can ask me about the design, materials or movements, or ask for a "
      + "specific change. I only modify the watch through validated CAD tools, "
      + "and every change is solved and verified before it is committed.",
    notes: ["The deterministic solver owns every dimension. Nothing is committed unless verification succeeds."],
    suggestions: [
      "Make it 40 mm titanium with a dive bezel",
      "Add a date and a chronograph",
      "Critique this design and suggest alternatives",
      "Fix the failing checks",
    ],
  });
}

function setAgentRunning(on) {
  AGENT.running = Boolean(on);
  const stop = $("#btnStop");
  if (stop) stop.hidden = !AGENT.running;
  const send = $("#btnParse");
  if (send) send.disabled = AGENT.running;
  const mode = $("#autonomy");
  if (mode) mode.disabled = AGENT.running;
  renderAgentStatus();
}

function renderSessionChip() {
  const chip = $("#sessionChip");
  if (!chip) return;
  const id = AGENT.sessionId || currentSession();
  chip.textContent = String(id).replace(/^web-/, "").slice(0, 12);
  chip.title = `Session ${id}: its conversation, history and design memory are isolated`;
}

/* ------------------------------------------------------------ conversations */
function rememberConversation(conversation) {
  try {
    if (!conversation) return;
    if (conversation.id) window.localStorage?.setItem("watchcad.conversation", conversation.id);
    if (conversation.design_session) {
      window.localStorage?.setItem("watchcad.session", conversation.design_session);
    }
  } catch { /* private mode or a non-browser harness */ }
}

function relativeTime(stamp) {
  const seconds = Number(stamp) || 0;
  if (!seconds) return "";
  const delta = Math.max(0, Date.now() / 1000 - seconds);
  if (delta < 60) return "just now";
  if (delta < 3600) return `${Math.round(delta / 60)}m ago`;
  if (delta < 86400) return `${Math.round(delta / 3600)}h ago`;
  return `${Math.round(delta / 86400)}d ago`;
}

async function loadConversations(query = "") {
  try {
    const suffix = query ? `?q=${encodeURIComponent(query)}` : "";
    const data = await api(`/api/conversations${suffix}`);
    CHAT.conversations = data.conversations || [];
    renderConversationList();
  } catch (error) {
    const holder = $("#conversationList");
    if (holder) holder.innerHTML = `<div class="empty-note bad">${esc(error.message)}</div>`;
  }
}

function renderConversationList() {
  const holder = $("#conversationList");
  if (!holder) return;
  const rows = CHAT.conversations || [];
  holder.innerHTML = rows.length ? rows.map((conversation) => {
    const active = conversation.id === CHAT.conversationId;
    const title = conversation.title || "Untitled conversation";
    const count = Number(conversation.message_count || 0);
    return `<div class="conversation-row ${active ? "active" : ""}" data-conversation="${esc(conversation.id)}">
      <button class="conversation-main" data-open-conversation="${esc(conversation.id)}" title="${esc(title)}">
        <span class="conversation-title">${esc(title)}</span>
        <span class="conversation-meta">${count} message${count === 1 ? "" : "s"} · ${esc(relativeTime(conversation.updated_at))}</span>
      </button>
      <button class="conversation-act" data-rename-conversation="${esc(conversation.id)}" title="Rename conversation">✎</button>
      <button class="conversation-act danger" data-delete-conversation="${esc(conversation.id)}" title="Delete conversation">×</button>
    </div>`;
  }).join("") : `<div class="empty-note">No saved conversations yet. Say something to start one.</div>`;
}

function toggleChatHistory() {
  CHAT.historyOpen = !CHAT.historyOpen;
  const box = $("#chatSidebar");
  if (box) box.hidden = !CHAT.historyOpen;
  const button = $("#btnChats");
  if (button) button.classList.toggle("active", CHAT.historyOpen);
  if (CHAT.historyOpen) loadConversations($("#conversationSearch")?.value || "");
}

function timelineFromToolEvents(events) {
  return (events || []).map((event, index) => ({
    seq: index + 1,
    kind: "tool",
    title: event.name,
    status: event.ok ? "ok" : "error",
    iteration: 0,
    detail: (event.result || {}).message || (event.result || {}).error || "",
    data: { tool: event.name, arguments: event.arguments || {} },
  }));
}

function messagesFromRows(rows) {
  return (rows || []).filter((row) => row.role === "user" || row.role === "assistant")
    .map((row) => {
      const data = row.data || {};
      const changes = data.changes || [];
      return {
        id: row.id,
        role: row.role,
        text: row.content || "",
        lead: row.content || "",
        attachments: data.images || [],
        patches: changes.map((change) => ({
          path: change.path, value: change.to, from: change.from,
        })),
        suggestions: data.suggestions || [],
        engine: data.engine || "",
        status: data.status || "",
        bad: ["error", "cancelled", "timeout"].includes(data.status),
        undoable: false,
      };
    });
}

function applyConversationPayload(data) {
  const conversation = data.conversation || {};
  CHAT.conversationId = conversation.id || CHAT.conversationId;
  rememberConversation(conversation);
  if (data.session?.session_id) rememberSession(data.session.session_id);
  if (data.snapshot) applyState(data.snapshot);
  CHAT.messages = messagesFromRows(data.messages);
  if (!CHAT.messages.length) {
    CHAT.messages = [];
    seedChat();
  }
  const lastAssistant = [...CHAT.messages].reverse()
    .find((message) => message.role === "assistant" && message.engine);
  CHAT.engine = lastAssistant?.engine || CHAT.engine || "local rules";
  CHAT.pending = data.pending || null;
  AGENT.pending = CHAT.pending;
  if (data.tool_events) {
    AGENT.events = timelineFromToolEvents(data.tool_events);
  }
  renderChat();
  renderAgent();
  renderConversationList();
}

async function openConversation(conversationId, options = {}) {
  if (AGENT.running) { toast("stop the current run first", true); return; }
  try {
    const data = await api(`/api/conversations/${encodeURIComponent(conversationId)}`);
    applyConversationPayload(data);
    if (CHAT.historyOpen && !options.keepSidebar) toggleChatHistory();
  } catch (error) {
    toast(error.message, true);
  }
}

async function newChat() {
  if (AGENT.running) { toast("stop the current run first", true); return; }
  try {
    const data = await api("/api/conversations", { title: "New conversation" });
    CHAT.messages = [];
    applyConversationPayload(data);
    CHAT.messages = [];
    seedChat();
    renderChat();
    const input = $("#prompt");
    if (input) { input.value = ""; input.focus?.(); }
    await loadConversations();
    toast("started a new conversation");
  } catch (error) {
    toast(error.message, true);
  }
}

async function renameConversation(conversationId) {
  const current = (CHAT.conversations || []).find((row) => row.id === conversationId);
  const title = window.prompt?.("Conversation title", current?.title || "");
  if (title === null || title === undefined || !String(title).trim()) return;
  try {
    await api(`/api/conversations/${encodeURIComponent(conversationId)}/rename`,
      { title: String(title).trim() });
    await loadConversations($("#conversationSearch")?.value || "");
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteConversation(conversationId) {
  const confirmed = window.confirm?.("Delete this conversation? The design stays in its saved session.")
    ?? true;
  if (!confirmed) return;
  try {
    await api(`/api/conversations/${encodeURIComponent(conversationId)}/delete`, {});
    if (conversationId === CHAT.conversationId) {
      CHAT.conversationId = null;
      try { window.localStorage?.removeItem("watchcad.conversation"); } catch { /* ignore */ }
      CHAT.messages = [];
      seedChat();
      renderChat();
    }
    await loadConversations($("#conversationSearch")?.value || "");
    toast("conversation deleted");
  } catch (error) {
    toast(error.message, true);
  }
}

async function initChat() {
  try {
    const settings = await api("/api/settings");
    // A persisted endpoint without a usable credential is not a working model.
    // Auto-enable the model only when the server actually holds a key for this
    // session (or an environment key); otherwise the deterministic engine must
    // stay in charge instead of failing every turn with an HTTP error.
    const keyReady = Boolean(settings.llm?.key_configured || settings.session_key);
    const usable = Boolean(settings.llm?.configured && keyReady);
    if (usable && $("#useLlm")) $("#useLlm").checked = true;
    CHAT.engine = usable ? "llm ready" : "local rules";
  } catch { /* settings are optional */ }
  let saved = "";
  try { saved = window.localStorage?.getItem("watchcad.conversation") || ""; } catch { saved = ""; }
  if (saved) {
    try {
      const data = await api(`/api/conversations/${encodeURIComponent(saved)}`);
      applyConversationPayload(data);
      loadConversations();
      return;
    } catch { /* the saved transcript may have been deleted */ }
  }
  seedChat();
  loadConversations();
}

/* ------------------------------------------------------------ chat actions */
function lastStreamingMessage() {
  for (let i = CHAT.messages.length - 1; i >= 0; i -= 1) {
    if (CHAT.messages[i].streaming) return CHAT.messages[i];
  }
  return null;
}

let chatRenderTimer = 0;
function scheduleChatRender() {
  if (chatRenderTimer) return;
  chatRenderTimer = setTimeout(() => {
    chatRenderTimer = 0;
    renderChat();
  }, 45);
}

function handleChatEvent(event) {
  if (!event || !event.type) return;
  if (event.type === "start") {
    CHAT.runId = event.run_id || CHAT.runId;
    AGENT.sessionId = event.session_id || AGENT.sessionId;
    CHAT.status = "Thinking";
    renderChatStatus();
    return;
  }
  if (event.type === "notice") {
    CHAT.status = event.text || CHAT.status;
    renderChatStatus();
    return;
  }
  if (event.type === "status") {
    CHAT.status = event.text || CHAT.status;
    if (event.detail) CHAT.status += ` — ${event.detail}`;
    renderChatStatus();
    return;
  }
  if (event.type === "delta") {
    const draft = lastStreamingMessage();
    if (draft) {
      draft.lead += event.text || "";
      scheduleChatRender();
    }
    return;
  }
  if (event.type === "timeline" && event.event) {
    const item = event.event;
    if (!AGENT.events.some((known) => known.seq && known.seq === item.seq)) {
      AGENT.events.push(item);
    }
    return;
  }
  if (event.type === "error") {
    const detail = event.error?.message || event.error?.error || event.error || "assistant error";
    AGENT.error = detail;
    CHAT.status = detail;
    const draft = lastStreamingMessage();
    if (draft) {
      draft.bad = true;
      draft.lead = draft.lead || `The assistant could not finish: ${detail}`;
    }
    renderChat();
    return;
  }
  if (event.type === "done") {
    CHAT.status = event.status && event.status !== "complete"
      ? String(event.status).replaceAll("_", " ") : "";
    renderChatStatus();
  }
}

async function streamChatTurn(body, onEvent) {
  const revision = appliedRevision || Number(STATE?.revision || 0);
  if (revision && body.expected_revision === undefined) {
    body = { ...body, expected_revision: revision };
  }
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-WatchCAD-Session": currentSession(),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    let data = {};
    try { data = await response.json(); } catch { /* empty response */ }
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  const type = String(response.headers?.get("content-type") || "");
  let final = null;
  const dispatch = (event) => {
    if (!event || !event.type) return;
    if (event.type === "result") final = event.result || null;
    onEvent(event);
  };
  const canStream = response.body && typeof response.body.getReader === "function"
    && typeof TextDecoder !== "undefined" && type.includes("text/event-stream");
  if (canStream) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let split = buffer.indexOf("\n\n");
      while (split >= 0) {
        parseSseFrame(buffer.slice(0, split), dispatch);
        buffer = buffer.slice(split + 2);
        split = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) parseSseFrame(buffer, dispatch);
  } else if (type.includes("text/event-stream") || !type.includes("application/json")) {
    const text = await response.text();
    for (const frame of String(text).split(/\n\n/)) parseSseFrame(frame, dispatch);
  } else {
    const data = await response.json();
    dispatch({ type: "result", result: data });
    final = data;
  }
  return final;
}

function applyChatResult(payload, before) {
  if (!payload) return;
  if (payload.messages) CHAT.messages = messagesFromRows(payload.messages);
  if (!CHAT.messages.length) { seedChat(); }
  CHAT.engine = payload.engine || CHAT.engine;
  CHAT.pending = payload.pending || null;
  AGENT.pending = CHAT.pending;
  AGENT.result = {
    ...payload,
    response: payload.text || payload.response || "",
    verification_after: payload.verification_after || {},
  };
  AGENT.changes = payload.changes || [];
  AGENT.engine = payload.engine || AGENT.engine;
  AGENT.error = payload.error || null;
  if (payload.timeline) AGENT.events = payload.timeline;
  if (payload.session?.session_id) rememberSession(payload.session.session_id);
  if (payload.snapshot) applyState(payload.snapshot);
  if (payload.conversation) {
    CHAT.conversationId = payload.conversation.id || CHAT.conversationId;
    rememberConversation(payload.conversation);
  }
  if ((payload.changes || []).length && before) CHAT.prevSpec = before;
  renderChat();
  renderAgent();
  loadConversations($("#conversationSearch")?.value || "");
}

async function sendChat(textOverride, options = {}) {
  const regenerate = Boolean(options.regenerate);
  let prompt = String(textOverride ?? $("#prompt").value ?? "").trim();
  const images = CHAT.attachments.slice();
  if (!prompt && !images.length && !regenerate) {
    toast("ask a question or describe a change first", true);
    return;
  }
  if (AGENT.running) { toast("the assistant is already running", true); return; }
  const editId = options.editId !== undefined ? options.editId : CHAT.editId;
  if (!regenerate && editId) {
    const index = CHAT.messages.findIndex((message) => message.id === editId);
    if (index >= 0) CHAT.messages.splice(index);
  }
  if (regenerate) {
    while (CHAT.messages.length && CHAT.messages[CHAT.messages.length - 1].role === "assistant") {
      CHAT.messages.pop();
    }
    const lastUser = [...CHAT.messages].reverse().find((message) => message.role === "user");
    prompt = prompt || lastUser?.text || "";
  } else if (prompt || images.length) {
    CHAT.messages.push({ role: "user", text: prompt || "Please analyse this image.",
                         attachments: images });
  }
  const before = STATE && STATE.spec ? cloneSpec(STATE.spec) : null;
  const draft = { role: "assistant", lead: "", streaming: true };
  CHAT.messages.push(draft);

  CHAT.typing = true;
  CHAT.streaming = true;
  CHAT.status = "Thinking";
  CHAT.editId = "";
  CHAT.attachments = [];
  AGENT.events = [];
  AGENT.result = null;
  AGENT.changes = [];
  AGENT.variants = [];
  AGENT.pending = null;
  AGENT.error = null;
  if ($("#prompt")) $("#prompt").value = "";
  renderChat();
  renderAgent();
  renderAttachments();
  setAgentRunning(true);
  try {
    const payload = await streamChatTurn({
      conversation_id: CHAT.conversationId || "",
      message: prompt,
      images,
      mode: currentMode(),
      use_llm: Boolean($("#useLlm") && $("#useLlm").checked),
      stream: true,
      regenerate,
      edit_message_id: regenerate ? "" : (editId || ""),
      component: CRITIC.focus,
    }, handleChatEvent);
    if (!payload) throw new Error(AGENT.error || "the assistant returned no result");
    applyChatResult(payload, before);
    const applied = Number((payload.changes || []).length);
    if (payload.pending && payload.pending.token) {
      toast("changes are staged for your approval");
    } else if (applied) {
      toast(`applied ${applied} validated change${applied === 1 ? "" : "s"}`);
    }
  } catch (error) {
    const transient = lastStreamingMessage();
    if (transient) {
      transient.streaming = false;
      transient.bad = true;
      transient.lead = transient.lead || `The assistant could not finish: ${error.message}`;
    }
    AGENT.error = error.message;
    CHAT.status = error.message;
    toast(error.message, true);
  } finally {
    for (const message of CHAT.messages) message.streaming = false;
    CHAT.typing = false;
    CHAT.streaming = false;
    if (!AGENT.error) CHAT.status = "";
    setAgentRunning(false);
    renderChat();
    renderAgent();
  }
}

async function regenerateChat() {
  if (!CHAT.conversationId) { toast("send a message before regenerating", true); return; }
  return sendChat("", { regenerate: true });
}

function startEditMessage(index) {
  const message = CHAT.messages[index];
  if (!message || message.role !== "user") return;
  CHAT.editId = message.id || "";
  if (!CHAT.editId) return;
  const input = $("#prompt");
  if (input) {
    input.value = message.text || message.lead || "";
    input.focus?.();
  }
  toast("editing this message — send to replace the turn");
}

async function copyMessage(index) {
  const message = CHAT.messages[index];
  if (!message) return;
  const text = message.text || message.lead || "";
  try {
    if (window.navigator?.clipboard?.writeText) {
      await window.navigator.clipboard.writeText(text);
    } else if (document.createElement) {
      const area = document.createElement("textarea");
      area.value = text;
      document.body?.appendChild?.(area);
      area.select?.();
      document.execCommand?.("copy");
      area.remove?.();
    }
    toast("copied");
  } catch {
    toast("could not copy", true);
  }
}

async function deleteChatMessage(index) {
  const message = CHAT.messages[index];
  if (!message) return;
  if (CHAT.conversationId && message.id) {
    try {
      const data = await api(`/api/conversations/${encodeURIComponent(CHAT.conversationId)}` +
        `/messages/${encodeURIComponent(message.id)}/delete`, {});
      CHAT.messages = messagesFromRows(data.messages);
      renderChat();
      loadConversations($("#conversationSearch")?.value || "");
      return;
    } catch (error) {
      toast(error.message, true);
      return;
    }
  }
  CHAT.messages.splice(index, 1);
  renderChat();
}

async function stopRun() {
  if (CHAT.streaming) {
    try {
      await api("/api/chat/stop", {
        conversation_id: CHAT.conversationId || "",
        run_id: CHAT.runId || "",
      });
      toast("stop requested; nothing unverified will be committed");
    } catch (error) {
      toast(error.message, true);
    }
    return;
  }
  return stopAgent();
}

/* ------------------------------------------------------------ attachments */
function renderAttachments() {
  const strip = $("#attachmentStrip");
  if (!strip) return;
  const images = CHAT.attachments || [];
  strip.hidden = !images.length;
  strip.innerHTML = images.map((url, index) => `<figure class="attachment">
    <img src="${esc(url)}" alt="Attached reference">
    <button data-remove-attachment="${index}" title="Remove attachment">×</button>
  </figure>`).join("");
  renderDesignReferences();
}

function attachImages(event) {
  const files = Array.from(event.target?.files || []);
  if (!files.length) return;
  if (typeof FileReader === "undefined") return;
  for (const file of files) {
    if (CHAT.attachments.length >= 4) break;
    if (Number(file.size || 0) > 1_900_000) {
      toast(`${file.name || "image"} is too large (max 1.9 MB)`, true);
      continue;
    }
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        CHAT.attachments.push(reader.result);
        renderAttachments();
      }
    };
    reader.onerror = () => toast(`could not read ${file.name || "image"}`, true);
    reader.readAsDataURL(file);
  }
  if (event.target) event.target.value = "";
}

/* --------------------------------------------------------------- settings */
async function loadSettings() {
  const box = $("#settingsBox");
  if (!box) return;
  try {
    const data = await api("/api/settings");
    const settings = data.settings || {};
    if ($("#setProvider")) $("#setProvider").value = settings.provider || "";
    if ($("#setUrl")) $("#setUrl").value = settings.url || "";
    if ($("#setModel")) $("#setModel").value = settings.model || "";
    if ($("#setVision")) $("#setVision").value = settings.vision_model || "";
    if ($("#setSearchUrl")) $("#setSearchUrl").value = settings.search_url || "";
    const hint = $("#settingsHint");
    if (hint) {
      const keyReady = Boolean(data.llm?.key_configured || data.session_key);
      if (!data.llm?.configured) {
        hint.textContent = "No model configured — the local CAD engine is active. Use AI provider to add a session key.";
      } else if (!keyReady) {
        hint.textContent = `Endpoint saved (${data.llm.model}) but no key is held for this session. Add one in AI provider, or the local engine stays in charge.`;
      } else {
        hint.textContent = `Model ready: ${data.llm.model}. The key stays in server memory for this browser session.`;
      }
    }
  } catch (error) {
    toast(error.message, true);
  }
}

/* Kept for keyboard shortcuts, the smoke harness and the rail shortcut.  It
   now navigates to the standalone page instead of toggling a drawer box. */
async function toggleSettings() {
  const current = String(document.body?.dataset?.workspace || "");
  if (current === "settings") {
    setWorkspace(WORKSPACE.previous || "design");
    CHAT.settingsOpen = false;
    const box = $("#settingsBox");
    if (box) box.hidden = true;
    return;
  }
  setWorkspace("settings");
  await loadSettings();
}

async function saveSettings() {
  try {
    const settings = {
      provider: $("#setProvider")?.value || "",
      url: $("#setUrl")?.value || "",
      model: $("#setModel")?.value || "",
      vision_model: $("#setVision")?.value || "",
      search_url: $("#setSearchUrl")?.value || "",
    };
    const data = await api("/api/settings", { settings });
    const hint = $("#settingsHint");
    if (hint) {
      const keyReady = Boolean(data.llm?.key_configured || data.session_key);
      hint.textContent = !data.llm?.configured
        ? "Saved. No model endpoint is configured yet."
        : keyReady
          ? `Saved. Model: ${data.llm.model}.`
          : `Saved. Add a key in AI provider to use ${data.llm.model}.`;
    }
    toast("settings saved");
  } catch (error) {
    toast(error.message, true);
  }
}

async function runPrompt(textOverride) {
  const prompt = String(textOverride ?? $("#prompt").value ?? "").trim();
  if (!prompt) { toast("tell the agent what to change first", true); return; }
  if (AGENT.running) { toast("the agent is already running", true); return; }
  const before = STATE && STATE.spec ? cloneSpec(STATE.spec) : null;
  CHAT.messages.push({ role: "user", text: prompt });
  $("#prompt").value = "";
  CHAT.typing = true;
  AGENT.events = [];
  AGENT.result = null;
  AGENT.changes = [];
  AGENT.variants = [];
  AGENT.error = null;
  AGENT.pending = null;
  renderChat();
  renderAgent();
  setAgentRunning(true);
  setLoading(true, "agent inspecting the design");

  try {
    const payload = await streamAgent({
      prompt,
      mode: currentMode(),
      use_llm: Boolean($("#useLlm") && $("#useLlm").checked),
      stream: true,
      component: CRITIC.focus,
    }, handleAgentEvent);
    if (!payload) throw new Error(AGENT.error || "the agent returned no result");
    AGENT.result = payload;
    AGENT.changes = payload.changes || [];
    AGENT.variants = payload.variants || [];
    AGENT.engine = payload.engine || AGENT.engine;
    CHAT.engine = AGENT.engine;
    CHAT.prevSpec = before;
    CHAT.messages.push(assistantFromAgent(payload));
    applyAgentResult(payload);
    const status = payload.status || "complete";
    const applied = Number(payload.applied || 0);
    if (status === "awaiting_approval") {
      toast("changes are ready for your approval");
    } else if (status === "suggested") {
      toast("proposal ready; nothing was applied");
    } else if (applied) {
      toast(`agent applied ${applied} field${applied === 1 ? "" : "s"}`);
    } else {
      toast(`agent finished: ${status.replaceAll("_", " ")}`);
    }
  } catch (error) {
    CHAT.messages.push({
      role: "assistant",
      lead: `The run could not finish: ${error.message}`,
      notes: ["Nothing unverified was committed. Check the execution timeline for the failing step."],
      bad: true,
    });
    AGENT.error = error.message;
    toast(error.message, true);
  } finally {
    CHAT.typing = false;
    setAgentRunning(false);
    renderChat();
    renderAgent();
    setLoading(false);
  }
}

function assistantFromAgent(result) {
  const changes = result.changes || [];
  const applied = Number(result.applied || 0);
  const status = String(result.status || "");
  const notes = [...(result.notes || [])];
  for (const item of result.unresolved || []) {
    if (!notes.includes(`Unresolved: ${item}`)) notes.push(`Unresolved: ${item}`);
  }
  const state = result;
  let lead = String(result.response || result.final_message || "").trim();
  if (!lead) {
    lead = status === "awaiting_approval"
      ? `I prepared ${changes.length} change(s) and stopped for approval.`
      : status === "suggested"
        ? `I prepared ${changes.length} proposal(s) without applying them.`
        : "The agent finished without a written answer.";
  }
  if (result.error) lead = `${lead} ${result.error}`;
  return {
    role: "assistant",
    lead,
    applied,
    engine: result.engine || "rules",
    notes,
    questions: state.questions || [],
    patches: changes.map((change) => ({
      path: change.path, value: change.to, from: change.from,
    })),
    skipped: [],
    undoable: status === "complete" && applied > 0,
  };
}

function parseSseFrame(frame, dispatch) {
  const data = [];
  for (const line of String(frame || "").split(/\r?\n/)) {
    if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
  }
  if (!data.length) return;
  try { dispatch(JSON.parse(data.join("\n"))); } catch { /* partial frame */ }
}

async function streamAgent(body, onEvent) {
  const revision = appliedRevision || Number(STATE?.revision || 0);
  if (revision && body.expected_revision === undefined) {
    body = { ...body, expected_revision: revision };
  }
  const response = await fetch("/api/agent/run", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-WatchCAD-Session": currentSession(),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    let data = {};
    try { data = await response.json(); } catch { /* empty response */ }
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  const type = String(response.headers?.get("content-type") || "");
  let final = null;
  const dispatch = (event) => {
    if (!event || !event.type) return;
    if (event.type === "result") final = event.result || null;
    onEvent(event);
  };
  const canStream = response.body && typeof response.body.getReader === "function"
    && typeof TextDecoder !== "undefined" && type.includes("text/event-stream");
  if (canStream) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let split = buffer.indexOf("\n\n");
      while (split >= 0) {
        parseSseFrame(buffer.slice(0, split), dispatch);
        buffer = buffer.slice(split + 2);
        split = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) parseSseFrame(buffer, dispatch);
  } else if (type.includes("text/event-stream") || !type.includes("application/json")) {
    const text = await response.text();
    for (const frame of String(text).split(/\n\n/)) parseSseFrame(frame, dispatch);
  } else {
    const data = await response.json();
    dispatch({ type: "result", result: data });
    final = data;
  }
  return final;
}

function handleAgentEvent(event) {
  if (event.type === "start") {
    AGENT.runId = event.run_id || AGENT.runId;
    AGENT.sessionId = event.session_id || AGENT.sessionId;
    AGENT.engine = event.mode ? `${event.mode} run` : AGENT.engine;
    renderAgentStatus();
    return;
  }
  if (event.type === "timeline" && event.event) {
    const item = event.event;
    if (!AGENT.events.some((known) => known.seq && known.seq === item.seq)) {
      AGENT.events.push(item);
    }
    renderAgentStatus();
    return;
  }
  if (event.type === "result") {
    AGENT.result = event.result || AGENT.result;
    return;
  }
  if (event.type === "error") {
    AGENT.error = (event.error && (event.error.error || event.error.response)) || "agent error";
  }
}

function applyAgentResult(result) {
  if (result.snapshot) {
    const snapshot = { ...result.snapshot };
    snapshot.session = result.session || snapshot.session;
    applyState(snapshot);
  }
  AGENT.engine = result.engine || AGENT.engine;
  AGENT.pending = result.pending || null;
  if (!AGENT.pending && result.status === "awaiting_approval" && result.pending_token) {
    AGENT.pending = {
      token: result.pending_token,
      request: result.objective || "",
      ops: (result.staged_ops || []).map((op) => ({
        path: op.path, value: op.value,
      })),
    };
  }
  renderAgent();
}

function formatAgentValue(value) {
  if (value && typeof value === "object") {
    try { return JSON.stringify(value); } catch { return String(value); }
  }
  return String(value ?? "—");
}

function renderAgent() {
  renderSessionChip();
  renderAgentStatus();
  renderDesignVariations();
  renderApproval();
}

function renderAgentStatus() {
  const node = $("#agentStatus");
  if (!node) return;
  if (AGENT.running) {
    node.hidden = false;
    node.className = "agent-status running";
    node.innerHTML = `<span class="spinner"></span>Agent running · ${esc(currentMode())} mode`;
    return;
  }
  const result = AGENT.result;
  if (!result && !AGENT.error) { node.hidden = true; node.innerHTML = ""; return; }
  node.hidden = false;
  if (AGENT.error) {
    node.className = "agent-status bad";
    node.innerHTML = `Run failed · ${esc(AGENT.error)}`;
    return;
  }
  const status = String(result.status || "complete");
  const after = result.verification_after || {};
  const changes = (result.changes || []).length;
  const kind = status === "complete" ? "ok"
    : status === "awaiting_approval" || status === "suggested" ? "warn" : "bad";
  const bits = [
    `<b>${esc(status.replaceAll("_", " "))}</b>`,
    `${esc(result.mode || currentMode())} mode`,
    `${esc(result.intent || "modify")} intent`,
    changes ? `${changes} change${changes === 1 ? "" : "s"}` : "no changes",
    `${Number(after.fail || 0)} failing`,
  ];
  node.className = `agent-status ${kind}`;
  node.innerHTML = bits.join(`<span class="sep">·</span>`);
}

function renderApproval() {
  const holder = $("#agentApproval");
  if (!holder) return;
  const pending = AGENT.pending;
  if (!pending || !pending.token) { holder.hidden = true; holder.innerHTML = ""; return; }
  const ops = pending.ops || [];
  holder.hidden = false;
  holder.innerHTML = `<div class="approval-head">Approval required</div>
    <p>${esc(pending.request || "The agent prepared a change for this design.")}</p>
    <div class="agent-diff">${ops.map((op) => `<div class="diff-row">
      <span class="diff-path">${esc(op.path)}</span>
      <span class="diff-arrow">→</span>
      <span class="diff-to">${esc(formatAgentValue(op.value))}</span>
    </div>`).join("")}</div>
    <div class="approval-actions">
      <button class="btn primary small" data-approve="1">Approve and apply</button>
      <button class="btn small" data-reject="1">Reject</button>
    </div>`;
}

async function approveAgent(approve) {
  const token = AGENT.pending && AGENT.pending.token;
  if (!token) { toast("nothing is waiting for approval", true); return; }
  setLoading(true, approve ? "applying the approved change" : "rejecting the change");
  try {
    if (CHAT.pending?.token === token && CHAT.conversationId) {
      const data = await api(approve ? "/api/chat/approve" : "/api/chat/reject", {
        conversation_id: CHAT.conversationId,
        token,
      });
      CHAT.pending = null;
      AGENT.pending = null;
      CHAT.messages = messagesFromRows(data.messages);
      if (data.session?.session_id) rememberSession(data.session.session_id);
      if (data.snapshot) applyState(data.snapshot);
      renderChat();
      renderAgent();
      toast(approve ? "approved and applied" : "change rejected");
      return;
    }
    const state = await api(approve ? "/api/agent/approve" : "/api/agent/reject", { token });
    AGENT.pending = null;
    AGENT.changes = approve
      ? (state.changes || []).map((op) => ({ path: op.path, to: op.value, from: op.from }))
      : [];
    CHAT.messages.push({
      role: "assistant",
      lead: approve
        ? "Approved and applied. The deterministic solver and verifier ran on the staged spec."
        : "Rejected. The live design was not changed.",
    });
    applyState(state);
    renderChat();
    renderAgent();
    toast(approve ? "approved and applied" : "change rejected");
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

async function applyVariant(index) {
  const variant = (AGENT.variants || [])[Number(index)];
  if (!variant) { toast("that alternative is no longer available", true); return; }
  setAgentRunning(true);
  setLoading(true, `applying “${variant.label || "alternative"}”`);
  try {
    const result = await api("/api/agent/variant", {
      variant,
      mode: currentMode(),
    });
    AGENT.result = result;
    AGENT.changes = result.changes || [];
    AGENT.variants = result.variants || AGENT.variants;
    AGENT.pending = result.pending || null;
    CHAT.engine = result.engine || CHAT.engine;
    CHAT.messages.push(assistantFromAgent(result));
    applyAgentResult(result);
    renderChat();
    toast(result.status === "awaiting_approval"
      ? "alternative staged for approval"
      : "alternative applied through the validated tool pipeline");
  } catch (error) {
    toast(error.message, true);
  } finally {
    setAgentRunning(false);
    setLoading(false);
  }
}

async function stopAgent() {
  if (!AGENT.running) return;
  try {
    await api("/api/agent/cancel", { run_id: AGENT.runId || "" });
    toast("stop requested; no unverified change will be committed");
  } catch (error) {
    toast(error.message, true);
  }
}

async function toggleAgentHistory() {
  const box = $("#agentHistory");
  if (!box) return;
  if (!box.hidden) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = `<div class="empty-note">loading history…</div>`;
  try {
    AGENT.history = await api("/api/agent/history");
    renderAgentHistory();
  } catch (error) {
    box.innerHTML = `<div class="empty-note bad">${esc(error.message)}</div>`;
  }
}

function renderAgentHistory() {
  const box = $("#agentHistory");
  if (!box || !AGENT.history) return;
  const data = AGENT.history;
  const versions = data.versions || data.history || [];
  const memory = data.memory || {};
  const rows = versions.length ? versions.slice().reverse().map((version) =>
    `<div class="history-row">
      <span class="history-index">v${esc(version.index)}</span>
      <span class="history-label">${esc(version.label || "")}</span>
      <span class="history-kind">${esc(version.kind || "")}</span>
      <span class="history-check">${esc(String(version.checksum || "").slice(0, 8))}</span>
    </div>`).join("") : `<div class="empty-note">No versions yet.</div>`;
  const constraints = (memory.constraints || []).slice(-5);
  box.innerHTML = `<div class="history-head">Design history
      <button class="btn small" data-history-close="1">Close</button></div>
    ${rows}
    <div class="history-memory">
      <div><b>Intent</b> ${esc(memory.intent || "—")}</div>
      <div><b>Locks</b> ${esc((memory.locked_fields || []).join(", ") || "none")}</div>
      <div><b>Constraints</b> ${esc(constraints.join("; ") || "none")}</div>
    </div>`;
}

async function undoTurn() {
  if (AGENT.running) { toast("stop the agent first", true); return; }
  setLoading(true, "restoring the previous version");
  try {
    let state;
    try {
      state = await api("/api/agent/undo", {});
    } catch (error) {
      if (!CHAT.prevSpec) throw error;
      state = await api("/api/spec", { spec: CHAT.prevSpec });
    }
    CHAT.prevSpec = null;
    for (const message of CHAT.messages) message.undoable = false;
    AGENT.changes = [];
    AGENT.result = null;
    AGENT.variants = [];
    AGENT.pending = null;
    CHAT.messages.push({ role: "assistant", lead: "Reverted. We’re back to the previous design version." });
    applyState(state);
    renderChat();
    renderAgent();
    toast("reverted the last design version");
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

async function redoTurn() {
  if (AGENT.running) { toast("stop the agent first", true); return; }
  setLoading(true, "restoring the next version");
  try {
    const state = await api("/api/agent/redo", {});
    AGENT.changes = [];
    AGENT.result = null;
    CHAT.messages.push({ role: "assistant", lead: "Restored the next design version." });
    applyState(state);
    renderChat();
    renderAgent();
    toast("restored the next version");
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

/* Legacy alias used by the smoke harness and by older chat links. */
async function undoPrompt() {
  return undoTurn();
}

function renderChat() {
  const log = $("#chatLog");
  if (!log) return;
  log.innerHTML = CHAT.messages.map((message, index) => messageHTML(message, index)).join("");
  log.scrollTop = log.scrollHeight;
  updateEngineChip();
  renderChatStatus();
}

function messageActions(message, index) {
  if (message.streaming) return "";
  const actions = [];
  const text = message.text || message.lead || "";
  if (text) actions.push(`<button data-copy-msg="${index}" title="Copy message">Copy</button>`);
  if (message.role === "user" && message.id) {
    actions.push(`<button data-edit-msg="${index}" title="Edit this message">Edit</button>`);
  }
  if (message.role === "assistant" && index === CHAT.messages.length - 1) {
    actions.push(`<button data-regenerate-msg="${index}" title="Regenerate this answer">Regenerate</button>`);
  }
  if (message.id) {
    actions.push(`<button data-delete-msg="${index}" title="Delete message">Delete</button>`);
  }
  return actions.length ? `<div class="msg-actions">${actions.join("")}</div>` : "";
}

function attachmentHTML(urls) {
  if (!urls || !urls.length) return "";
  return `<div class="msg-images">${urls.map((url) =>
    `<img src="${esc(url)}" alt="Attached reference">`).join("")}</div>`;
}

function messageHTML(message, index = 0) {
  const actions = messageActions(message, index);
  if (message.role === "user") {
    return `<div class="msg user">
      <span class="avatar">Y</span>
      <div class="bubble">${attachmentHTML(message.attachments)}
        <div class="lead user-text">${renderMarkdown(message.text || message.lead || "")}</div>
        ${actions}</div></div>`;
  }
  const body = [];
  if (message.lead) {
    body.push(`<div class="lead ${message.bad ? "bad" : ""}">${renderMarkdown(message.lead)}${
      message.streaming ? '<span class="stream-cursor"></span>' : ""}</div>`);
  } else if (message.streaming) {
    body.push(`<div class="typing"><span></span><span></span><span></span></div>`);
  }
  for (const note of message.notes || []) {
    body.push(`<div class="note">${esc(note)}</div>`);
  }
  if (message.status && message.bad) {
    body.push(`<div class="msg-status bad">${esc(String(message.status).replaceAll("_", " "))}</div>`);
  }
  if (message.patches && message.patches.length) {
    body.push(`<div class="chips">${message.patches.slice(0, 10).map((patch) => {
      let value = patch.value;
      if (value && typeof value === "object") value = JSON.stringify(value);
      return `<span>${esc(patch.path)} → ${esc(String(value ?? "").slice(0, 38))}</span>`;
    }).join("")}${message.patches.length > 10 ? `<span>+${message.patches.length - 10} more</span>` : ""}</div>`);
  }
  if (message.questions && message.questions.length) {
    body.push(`<div class="q-title">One thing I need</div>`);
    body.push(`<ul>${message.questions.map((question) => `<li>${esc(question)}</li>`).join("")}</ul>`);
  }
  if (message.suggestions && message.suggestions.length) {
    body.push(`<div class="chips">${message.suggestions.map((suggestion) =>
      `<button data-suggest="${esc(suggestion)}">${esc(suggestion)}</button>`).join("")}</div>`);
  }
  if (message.undoable) {
    body.push(`<button class="undo" data-undo="1">Undo those changes</button>`);
  }
  if (actions) body.push(actions);
  return `<div class="msg assistant"><span class="avatar">W</span>
    <div class="bubble">${body.join("")}</div></div>`;
}

function renderChatStatus() {
  const node = $("#chatStatus");
  if (!node) return;
  const running = CHAT.streaming || CHAT.typing;
  if (running) {
    node.hidden = false;
    node.className = "chat-status running";
    node.innerHTML = `<span class="spinner small"></span>${esc(CHAT.status || "Thinking")}`;
    return;
  }
  if (CHAT.status && AGENT.error) {
    node.hidden = false;
    node.className = "chat-status bad";
    node.textContent = CHAT.status;
    return;
  }
  node.hidden = true;
  node.className = "chat-status";
  node.innerHTML = "";
}

function updateEngineChip() {
  const chip = $("#engineChip");
  if (!chip) return;
  const engine = CHAT.engine || "rules";
  chip.textContent = engine.includes("llm") ? "rules + llm" : "local rules";
  chip.classList.toggle("llm", engine.includes("llm"));
}

/* ----------------------------------------------------------------- spec */
function renderSpec() {
  if (!STATE || !SCHEMA) return;
  const spec = STATE.spec.data;
  const provenance = STATE.spec.provenance || {};
  const locks = new Set(STATE.spec.locks || []);
  const groups = [
    ["case", "Case", true],
    ["dial", "Dial", true],
    ["hands", "Hands", true],
    ["movement", "Movement & complications", true],
    ["quartz", "Quartz module", false],
    ["meta", "Project", false],
  ];
  const html = [];
  for (const [group, label, open] of groups) {
    const fields = SCHEMA.groups[group] || [];
    if (!fields.length) continue;
    html.push(`<details class="group" ${open ? "open" : ""}><summary>${esc(label)}<span class="count">${fields.length}</span></summary><div class="group-body">`);
    for (const field of fields) {
      html.push(renderField(field, spec, provenance, locks));
    }
    html.push(`</div></details>`);
  }
  html.push(renderDerived(spec));
  $("#specForm").innerHTML = html.join("");
}

function renderField(field, spec, provenance, locks) {
  const path = field.path;
  const value = getPath(spec, path);
  const tag = (provenance[path] && provenance[path].tag) || "default";
  const note = provenance[path]?.note || provenance[path]?.source || "";
  const locked = locks.has(path);
  const vanilla = ["meta.version", "meta.created_at"].includes(path);
  const isComp = path === "movement.complications";

  const rawName = path.split(".").slice(-1)[0].replaceAll("_", " ");
  const unitText = field.unit ? String(field.unit) : "";
  // Field names frequently already carry their unit ("diameter_mm"). Avoid the
  // "Diameter Mm Mm" duplication by trimming the unit before re-appending it.
  const name = unitText && rawName.toLowerCase().endsWith(unitText.toLowerCase())
    ? rawName.slice(0, rawName.length - unitText.length).trim()
    : rawName;
  const unit = unitText ? `<span class="unit">${esc(unitText)}</span>` : "";
  const prov = `<span class="prov ${esc(tag)}" title="${esc(note || "no provenance note")}">${esc(tag)}</span>`;
  const lock = vanilla ? "" :
    `<button class="lockbtn ${locked ? "locked" : ""}" data-lock="${esc(path)}"
       title="${locked ? "unlock this field" : "lock this field against prompt patches"}">${locked ? "locked" : "lock"}</button>`;
  let control;
  if (isComp) {
    control = renderComplications(value || {});
  } else if (vanilla) {
    control = `<span class="ro">${esc(value ?? "")}</span>`;
  } else if (field.kind === "bool") {
    control = `<input type="checkbox" data-kind="bool" ${value ? "checked" : ""}>`;
  } else if (field.kind === "enum") {
    const choices = field.choices || [];
    const opts = choices.map((choice) =>
      `<option value="${esc(choice)}" ${choice === value ? "selected" : ""}>${esc(choice)}</option>`);
    if (!choices.includes(value)) {
      opts.unshift(`<option value="${esc(value)}" selected>${esc(value)}</option>`);
    }
    control = `<select data-kind="enum">${opts.join("")}</select>`;
  } else if (field.kind === "num" || field.kind === "int") {
    const span = field.max !== undefined && field.min !== undefined
      ? Math.abs(field.max - field.min) : 0;
    let step;
    if (field.kind === "int") step = span >= 10000 ? 500 : span >= 500 ? 10 : 1;
    else step = span >= 100 ? 1 : span >= 20 ? 0.5 : 0.1;
    const bounds = `${field.min !== undefined ? ` min="${field.min}"` : ""}${field.max !== undefined ? ` max="${field.max}"` : ""}`;
    control = `<div class="number-control">
      <input type="number" class="num" data-kind="${field.kind}" data-number
        step="${step}" value="${Number(value)}"${bounds}>
      <span class="stepper">
        <button type="button" class="step" data-step="1" title="increase" aria-label="increase ${esc(name)}">▲</button>
        <button type="button" class="step" data-step="-1" title="decrease" aria-label="decrease ${esc(name)}">▼</button>
      </span>
    </div>`;
  } else if (field.kind === "dict") {
    control = `<span class="ro">${esc(JSON.stringify(value || {}).slice(0, 80))}</span>`;
  } else {
    const long = path === "meta.notes";
    control = long
      ? `<input type="text" data-kind="str" value="${esc(value ?? "")}">`
      : `<input type="text" data-kind="str" value="${esc(value ?? "")}">`;
  }

  return `<div class="field ${locked ? "locked" : ""} ${vanilla ? "disabled" : ""}"
      data-path="${esc(path)}" data-kind="${esc(field.kind)}">
    <div class="field-head">
      <span class="field-name">${esc(name)} ${unit}</span>
      ${prov}${lock}
    </div>
    <div class="control">${control}</div>
  </div>`;
}

function renderComplications(selected) {
  const modules = SCHEMA.complications || [];
  const cells = modules.map((module) => {
    const on = Object.prototype.hasOwnProperty.call(selected, module.id);
    return `<label class="comp ${on ? "on" : ""}" title="${esc(module.description)}">
      <input type="checkbox" data-comp="${esc(module.id)}" ${on ? "checked" : ""}>
      <span>${esc(module.name)}</span>
      <small>${fmt(module.height_mm, 1)} mm</small>
    </label>`;
  });
  return `<div class="comp-grid">${cells.join("")}</div>`;
}

function renderDerived(spec) {
  const derived = spec.derived || {};
  const stack = derived.stack || {};
  const train = derived.train || {};
  const barrel = derived.barrel || {};
  const torque = derived.torque || {};
  const quartz = derived.quartz_train || {};
  const rows = [];
  if (derived.checksum) rows.push(["checksum", derived.checksum]);
  if (spec.movement.kind === "quartz") {
    rows.push(["battery life", `${fmt(derived.battery_life_years, 1)} years`]);
    rows.push(["pulses/min", `${fmt(quartz.pulses_per_minute, 1)}`]);
    rows.push(["reduction", `${fmt(quartz.seconds_reduction, 2)}:1`]);
  } else {
    rows.push(["stack required", `${fmt(stack.required_case_thickness_mm, 2)} mm`]);
    rows.push(["stack available", `${fmt(stack.available_case_thickness_mm, 2)} mm`]);
    rows.push(["margin", `${fmt(stack.margin_mm, 2)} mm`]);
    rows.push(["meshes", `${(train.stages || []).length}`]);
    rows.push(["barrel→escape", `${fmt(train.total_barrel_to_escape, 1)}:1`]);
    rows.push(["reserve effective", `${fmt(train.effective_power_reserve_h, 1)} h`]);
    rows.push(["barrel bore", `${fmt(barrel.inner_diameter_mm, 2)} mm`]);
    rows.push(["spring", `${fmt(barrel.spring_thickness_mm, 3)} × ${fmt(barrel.spring_length_mm, 0)} mm`]);
    rows.push(["power margin", `${fmt(torque.power_margin, 2)}×`]);
    rows.push(["escape margin", `${fmt(torque.escape_margin, 2)}×`]);
  }
  if (!rows.length) return "";
  return `<details class="group"><summary>Derived — read only<span class="count">${rows.length}</span></summary>
    <div class="group-body"><table class="derived-table">${rows.map(([key, value]) =>
      `<tr><td>${esc(key)}</td><td>${esc(value)}</td></tr>`).join("")}</table></div></details>`;
}

/* --------------------------------------------------------------- fields */
function onFieldStep(event) {
  const button = event.target.closest("[data-step]");
  if (!button) return;
  const row = button.closest(".field");
  const input = row && row.querySelector("[data-number]");
  if (!row || !input) return;
  const step = Math.abs(Number(input.step)) || (row.dataset.kind === "int" ? 1 : 0.1);
  let next = (Number(input.value) || 0) + Number(button.dataset.step) * step;
  if (input.min !== "") next = Math.max(Number(input.min), next);
  if (input.max !== "") next = Math.min(Number(input.max), next);
  if (row.dataset.kind === "int") next = Math.round(next);
  next = Number(next.toFixed(6));
  input.value = String(next);
  setField(row.dataset.path, next);
}

function onFieldChange(event) {
  const row = event.target.closest(".field");
  if (!row) return;
  const path = row.dataset.path;
  if (event.target.matches("[data-comp]")) {
    const selected = {};
    for (const box of $$("[data-comp]", row)) {
      if (box.checked) selected[box.dataset.comp] = {};
    }
    setField(path, selected);
    row.querySelectorAll(".comp").forEach((label) => {
      label.classList.toggle("on", label.querySelector("input").checked);
    });
    return;
  }
  const kind = row.dataset.kind;
  let value;
  if (kind === "bool") value = event.target.checked;
  else if (kind === "num" || kind === "int") {
    value = Number(event.target.value);
    if (!Number.isFinite(value)) { syncFormValues(); return; }
    if (kind === "int") value = Math.round(value);
    if (event.target.min !== "") value = Math.max(Number(event.target.min), value);
    if (event.target.max !== "") value = Math.min(Number(event.target.max), value);
    event.target.value = String(value);
  } else value = event.target.value;
  setField(path, value);
}

async function setField(path, value, force = false) {
  try {
    const state = await api("/api/set", { path, value, force });
    applyState(state, { spec: false });
    if (value && typeof value === "object") toast(`${path} updated`);
    else toast(`${path} = ${value}`);
  } catch (error) {
    toast(error.message, true);
    syncFormValues();
  }
}

function setComponents(payload) {
  TREE.components = Array.isArray(payload?.components) ? payload.components : [];
  TREE.checkOwners = new Map();
  for (const component of TREE.components) {
    for (const check of component.checks || []) TREE.checkOwners.set(check, component);
  }
  TREE.error = "";
  TREE.loading = false;
  renderComponentTree();
}

function checksForComponent(component) {
  const ids = new Set(component?.checks || []);
  return (STATE?.checks || []).filter((check) => ids.has(check.id));
}

function componentDomId(id) {
  return `tree-component-${String(id).replace(/[^a-zA-Z0-9_-]/g, "-")}`;
}

function treeMatches(component) {
  if (!TREE.query) return true;
  const query = TREE.query;
  const haystack = [
    component.id, component.label, component.group, component.description,
    ...(component.aliases || []), ...(component.parts || []),
  ].join(" ").toLowerCase();
  return haystack.includes(query);
}

function setTreeExpanded(expand) {
  if (expand) TREE.expanded = new Set(TREE.components.map((component) => component.id));
  else TREE.expanded = new Set();
  renderComponentTree();
}

function setComponentVisibility(component, visible) {
  const parts = partsForComponent(component);
  for (const part of parts) {
    if (visible) V.hiddenParts.delete(part);
    else V.hiddenParts.add(part);
  }
  V.isolateParts = null;
  emitVisibilityState();
  renderComponentTree();
  renderGroupToggles(V.tree);
  requestRender();
}

function isolateComponent(component) {
  const parts = partsForComponent(component);
  if (V.isolateParts && V.isolateParts.size === parts.length
    && parts.every((part) => V.isolateParts.has(part))) {
    V.isolateParts = null;
  } else {
    V.isolateParts = new Set(parts);
  }
  emitVisibilityState();
  renderComponentTree();
  renderGroupToggles(V.tree);
  requestRender();
}

function lockLabel(component) {
  const locks = new Set(STATE?.spec?.locks || []);
  const fields = component.dimension_fields || [];
  const locked = fields.filter((path) => locks.has(path)).length;
  if (!fields.length) return "";
  return locked ? `${locked}/${fields.length} locked` : "";
}

function renderComponentTree() {
  const holder = $("#componentTree");
  if (!holder) return;
  if (TREE.loading) {
    holder.innerHTML = `<div class="empty-note">Loading the component registry…</div>`;
    return;
  }
  if (!TREE.components.length) {
    holder.innerHTML = `<div class="empty-note">No component registry available.</div>`;
    return;
  }
  const groups = new Map();
  for (const component of TREE.components) {
    if (!treeMatches(component)) continue;
    const group = component.group || "Other";
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(component);
  }
  if (!groups.size) {
    holder.innerHTML = `<div class="empty-note">No components match “${esc(TREE.query)}”.</div>`;
    return;
  }
  let html = "";
  for (const [group, components] of groups.entries()) {
    html += `<div class="tree-group"><div class="tree-row group-row">
      <span class="tree-label">${esc(group)}</span>
      <span class="tree-count">${components.length}</span>
    </div>`;
    for (const component of components) {
      const selected = V.selectedComponent === component.id || CRITIC.focus?.name === component.id;
      const parts = partsForComponent(component);
      const hidden = parts.length && parts.every((part) => V.hiddenParts.has(part));
      const partlyHidden = parts.length && parts.some((part) => V.hiddenParts.has(part)) && !hidden;
      const isolated = V.isolateParts && parts.length
        && parts.every((part) => V.isolateParts.has(part));
      const checks = checksForComponent(component);
      const failed = checks.filter((check) => check.passed === false).length;
      const expanded = TREE.expanded.has(component.id) || Boolean(TREE.query);
      const state = hidden ? "off" : partlyHidden || (V.isolateParts && !isolated) ? "dim" : "";
      const lockText = lockLabel(component);
      const lockFields = component.dimension_fields?.length
        ? component.dimension_fields : component.fields || [];
      const lockButton = lockFields.length
        ? `<button class="tree-action tree-lock ${lockText.startsWith(lockFields.length) ? "active" : ""}" data-tree-lock="${esc(component.id)}" title="${lockText || `Lock ${component.label} dimensions`}" aria-label="${lockText || `Lock ${component.label} dimensions`}">🔒</button>`
        : "";
      html += `<div class="tree-row component-row ${selected ? "selected" : ""} ${state}">
        <button class="tree-toggle" data-tree-expand="${esc(component.id)}" aria-label="${expanded ? "Collapse" : "Expand"} ${esc(component.label)}">${expanded ? "−" : "+"}</button>
        <button class="tree-action ${hidden ? "" : "active"}" data-tree-visibility="${esc(component.id)}" title="${hidden ? "Show component" : "Hide component"}" aria-label="${hidden ? "Show" : "Hide"} ${esc(component.label)}">●</button>
        <button class="tree-action ${isolated ? "active" : ""}" data-tree-isolate="${esc(component.id)}" title="Isolate this component" aria-label="Isolate ${esc(component.label)}">◎</button>
        <button class="tree-label" data-tree-select="${esc(component.id)}" id="${componentDomId(component.id)}">${esc(component.label)}</button>
        ${failed ? `<span class="tree-count" title="${failed} failing check(s)">${failed}!</span>` : ""}
        ${lockButton}
      </div>`;
      if (expanded) {
        for (const part of parts) {
          const partHidden = V.hiddenParts.has(part);
          const partIsolated = V.isolateParts && V.isolateParts.has(part);
          html += `<div class="tree-row part-row ${partHidden ? "off" : (V.isolateParts && !partIsolated ? "dim" : "")}">
            <span class="tree-toggle" aria-hidden="true">•</span>
            <button class="tree-action ${partHidden ? "" : "active"}" data-tree-part-visibility="${esc(part)}" title="${partHidden ? "Show part" : "Hide part"}">●</button>
            <button class="tree-label" data-tree-part="${esc(part)}" title="Select ${esc(part)}">${esc(part)}</button>
          </div>`;
        }
      }
    }
    html += `</div>`;
  }
  holder.innerHTML = html;
  const status = $("#componentTreeStatus");
  if (status) {
    if (TREE.query) status.textContent = `${groups.size} group(s) match “${TREE.query}”.`;
    else status.textContent = "Select a component to focus the assistant and highlight its parts.";
  }
}

function selectComponent(id) {
  const component = componentById(id);
  if (!component) return;
  TREE.selected = id;
  const parts = partsForComponent(component);
  for (const part of parts) V.hiddenParts.delete(part);
  emitVisibilityState();
  setComponentFocus({ id: component.id, name: component.label, component: component.id });
  renderComponentTree();
  requestRender();
}

function selectPartByName(name) {
  const index = (V.mesh?.ranges || []).findIndex((range) => range.name === name);
  const range = index >= 0 ? V.mesh.ranges[index] : null;
  if (range && !isRangeVisible(range)) return;
  if (index >= 0) {
    V.selected = index;
    V.hover = index;
    updatePartHud();
    updateViewerCursor();
    viewerEvent("watchcad:select-part", {
      name: range.name, role: range.role, group: range.group,
    });
  } else {
    setComponentFocus({ name });
  }
  requestRender(false);
}

async function toggleComponentLock(id) {
  const component = componentById(id);
  const fields = component?.dimension_fields?.length
    ? component.dimension_fields : component?.fields || [];
  if (!component || !fields.length) {
    toast("this component has no writable dimension to lock", true);
    return;
  }
  const locks = new Set(STATE?.spec?.locks || []);
  const target = !fields.every((path) => locks.has(path));
  try {
    for (const path of fields) {
      const state = await api("/api/lock", { path, locked: target });
      applyState(state, { scene: false });
    }
    toast(`${component.label}: ${target ? "locked" : "unlocked"} ${fields.length} field(s)`);
  } catch (error) {
    toast(error.message, true);
  }
}

function syncFormValues() {
  if (!STATE) return;
  const spec = STATE.spec.data;
  const locks = new Set(STATE.spec.locks || []);
  for (const row of $$("#specForm .field")) {
    const path = row.dataset.path;
    const kind = row.dataset.kind;
    const value = getPath(spec, path);
    row.classList.toggle("locked", locks.has(path));
    const lockButton = row.querySelector("[data-lock]");
    if (lockButton) {
      lockButton.classList.toggle("locked", locks.has(path));
      lockButton.textContent = locks.has(path) ? "locked" : "lock";
    }
    if (row.contains(document.activeElement)) continue;
    if (path === "movement.complications") {
      for (const box of $$("[data-comp]", row)) {
        const on = Boolean(value && Object.prototype.hasOwnProperty.call(value, box.dataset.comp));
        box.checked = on;
        box.closest(".comp").classList.toggle("on", on);
      }
      continue;
    }
    if (kind === "bool") {
      const box = row.querySelector("input[type=checkbox]");
      if (box) box.checked = Boolean(value);
    } else if (kind === "enum") {
      const select = row.querySelector("select");
      if (select) select.value = value;
    } else if (kind === "num" || kind === "int") {
      const number = row.querySelector("[data-number]");
      if (number) number.value = value;
    } else if (kind === "str") {
      const input = row.querySelector("input");
      if (input) input.value = value ?? "";
    }
  }
}

async function toggleLock(path) {
  const locks = new Set(STATE.spec.locks || []);
  try {
    const state = await api("/api/lock", { path, locked: !locks.has(path) });
    applyState(state);
    toast(locks.has(path) ? `${path} unlocked` : `${path} locked; prompt patches will respect it`);
  } catch (error) {
    toast(error.message, true);
  }
}

/* --------------------------------------------------------------- checks */
function renderChecks() {
  if (!STATE) return;
  const checks = STATE.checks || [];
  const summary = STATE.summary || {};
  const chips = [
    `<span class="chip ${summary.fail ? "bad" : "good"}"><b>${summary.fail || 0}</b> failed</span>`,
    `<span class="chip info"><b>${summary.calculated || 0}</b> calculated</span>`,
    `<span class="chip warn"><b>${summary.estimated || 0}</b> estimated</span>`,
    `<span class="chip"><b>${summary.needs_test || 0}</b> needs test</span>`,
  ];
  $("#checkSummary").innerHTML = chips.join("");
  $("#checkCount").textContent = summary.fail ? `${summary.fail}!` : `${checks.length}`;

  const layers = ["all", ...new Set(checks.map((check) => check.layer))];
  $("#checkFilters").innerHTML = layers.map((layer) => {
    const count = layer === "all" ? checks.length : checks.filter((c) => c.layer === layer).length;
    return `<button data-filter="${esc(layer)}" class="${checkFilter === layer ? "active" : ""}">${esc(layer)} ${count}</button>`;
  }).join("");

  const visible = checks.filter((check) => checkFilter === "all" || check.layer === checkFilter);
  $("#checkList").innerHTML = visible.map((check) => {
    const verdict = check.passed === false ? "fail" : check.verdict;
    const index = checks.indexOf(check);
    const fix = check.fix && check.fix.path
      ? `<button class="btn small" data-fix="${index}">Apply fix</button>`
      : (check.fix && check.fix.message
        ? `<button class="btn small" data-message="${index}">What to change</button>` : "");
    return `<div class="check ${esc(verdict)}">
      <div class="check-head">
        <span class="check-title">${esc(check.title)}</span>
        <span class="verdict">${esc(verdict)}</span>
      </div>
      <div class="check-detail">${esc(check.detail)}</div>
      <div class="check-foot"><span class="check-id">${esc(check.id)}</span>${fix}</div>
    </div>`;
  }).join("") || `<div class="empty-note">No checks in this layer.</div>`;
}

async function applyFix(index) {
  const check = (STATE.checks || [])[Number(index)];
  if (!check || !check.fix || !check.fix.path) return;
  toast(`setting ${check.fix.path} = ${check.fix.value}`);
  await setField(check.fix.path, check.fix.value);
}

/* ------------------------------------------------------------ bottom dock */
function verdictParts(check) {
  if (check.passed === false) return { label: "FAIL", tone: "fail", confidence: "failed" };
  if (check.verdict === "estimated") return { label: "PASS", tone: "warning", confidence: "estimated" };
  if (check.verdict === "needs_test") return { label: "NEEDS TEST", tone: "warning", confidence: "needs test" };
  return { label: "PASS", tone: "pass", confidence: check.verdict || "calculated" };
}

function renderVerificationDock() {
  const holder = $("#verificationDock");
  if (!holder || !STATE) return;
  const checks = STATE.checks || [];
  const summary = STATE.summary || {};
  const failing = checks.filter((check) => check.passed === false);
  const chips = `<span class="chip ${failing.length ? "bad" : "good"}"><b>${failing.length}</b> failing</span>
    <span class="chip warn"><b>${summary.needs_test || 0}</b> need bench test</span>
    <span class="chip info"><b>${summary.estimated || 0}</b> estimated</span>`;
  const rows = checks.map((check, index) => {
    const verdict = verdictParts(check);
    const owner = TREE.checkOwners.get(check.id)?.label || check.layer || "Whole design";
    const action = check.fix?.path
      ? `<button class="btn small" data-fix="${index}">Apply corrective action</button>`
      : check.fix?.message
        ? `<button class="btn small" data-message="${index}">Show guidance</button>`
        : "No automatic correction";
    return `<article class="verification-row ${verdict.tone}">
      <div class="verification-head"><b>${esc(check.title || check.id)}</b>
        <span class="verdict-label ${verdict.tone}">${esc(verdict.label)}</span></div>
      <div class="verification-fields">
        <span>Confidence</span><b>${esc(verdict.confidence)}</b>
        <span>Component</span><b>${esc(owner)}</b>
        <span>Reported</span><b>${esc(check.detail || "—")}</b>
        <span>Constraint</span><b>${esc(check.fix?.message || "No automatic fix; see the calculation basis")}</b>
        <span>Basis</span><b>${esc(check.layer || "spec")} · ${esc(check.id)} · ${esc(check.verdict || "calculated")}</b>
        <span>Corrective action</span><b>${action}</b>
      </div>
    </article>`;
  }).join("");
  holder.innerHTML = `<div class="dock-summary">${chips}</div>
    <div class="verification-grid">${rows || `<div class="empty-note">No verification checks are available.</div>`}</div>`;
}

/* ------------------------------------------------------- references */
const REFERENCE_VIEW_FALLBACK = ["front", "rear", "left", "right", "top",
  "bottom", "side", "movement", "perspective", "close_up", "macro", "section",
  "custom", "other"];
const REFERENCE_PROJECTION_FALLBACK = ["orthographic", "perspective", "unknown"];
const REFERENCE_KIND_FALLBACK = ["image", "technical_drawing", "dimensioned_pdf",
  "3d_scan", "reference_render", "measurement_sheet", "other"];
const MEASUREMENT_STATUS_FALLBACK = ["measured", "image_extracted", "documented",
  "inferred", "assumed", "unknown"];
const MEASUREMENT_PROVENANCE_FALLBACK = ["direct_measurement", "calibrated_image",
  "manufacturer_document", "geometric_inference", "default_assumption", "unknown"];

function referenceLabel(value) {
  return String(value ?? "").replaceAll("_", " ")
    .replace(/\b[a-z]/g, (letter) => letter.toUpperCase());
}

function referenceOptions(values, current, labels = null) {
  return (values && values.length ? values : [])
    .map((value) => {
      const label = labels?.[value] || referenceLabel(value);
      return `<option value="${esc(value)}"${value === current ? " selected" : ""}>${esc(label)}</option>`;
    })
    .join("");
}

const PROVENANCE_LABELS = {
  direct_measurement: "Direct",
  calibrated_image: "Calibrated image",
  manufacturer_document: "Document",
  geometric_inference: "Inference",
  default_assumption: "Assumption",
  unknown: "Unknown",
};

function referenceAssetUrl(id) {
  return withSession(`/api/references/asset?id=${encodeURIComponent(id)}`);
}

function populateMeasurementTargets() {
  const list = $("#measurementTargets");
  if (list && SCHEMA?.groups && list.dataset.populated !== "1") {
    const options = [];
    for (const fields of Object.values(SCHEMA.groups || {})) {
      for (const field of fields || []) {
        if (field.kind === "num" && field.unit === "mm" && field.path) {
          options.push(`<option value="${esc(field.path)}">${esc(field.path)}</option>`);
        }
      }
    }
    list.innerHTML = options.join("");
    list.dataset.populated = "1";
  }
  const components = $("#referenceComponents");
  if (components && components.dataset.populated !== "1" && TREE.components.length) {
    components.innerHTML = TREE.components
      .map((component) => `<option value="${esc(component.id)}">${esc(component.label || component.id)}</option>`)
      .join("");
    components.dataset.populated = "1";
  }
}

function renderReferences() {
  populateMeasurementTargets();
  const count = $("#referenceCount");
  if (count) count.textContent = REFERENCE.items.length ? String(REFERENCE.items.length) : "";
  renderReferenceList();
  renderReferenceDetail();
}

function renderReferenceList() {
  const holder = $("#referenceList");
  if (!holder) return;
  if (REFERENCE.loading && !REFERENCE.items.length) {
    holder.innerHTML = `<div class="empty-note">Loading references…</div>`;
    return;
  }
  if (REFERENCE.error && !REFERENCE.items.length) {
    holder.innerHTML = `<div class="empty-note ref-error">${esc(REFERENCE.error)}</div>`;
    return;
  }
  if (!REFERENCE.items.length) {
    holder.innerHTML = `<div class="ref-empty"><b>No references yet</b>
      <span>Add a photograph, scan or dimensioned drawing to begin the evidence record.</span></div>`;
    return;
  }
  holder.innerHTML = REFERENCE.items.map((reference) => {
    const selected = reference.id === REFERENCE.selected;
    const measurements = (reference.measurement_ids || []).length;
    const thumb = reference.asset_id
      ? `<img class="ref-thumb" src="${esc(referenceAssetUrl(reference.id))}" alt="" loading="lazy">`
      : `<span class="ref-thumb ref-thumb-empty">no raster</span>`;
    return `<button type="button" class="ref-item${selected ? " active" : ""}"
        data-reference-open="${esc(reference.id)}" aria-pressed="${selected}">
      ${thumb}
      <span class="ref-item-copy">
        <b>${esc(reference.title || "Untitled reference")}</b>
        <small>${esc(referenceLabel(reference.view))} · ${esc(referenceLabel(reference.projection))}</small>
        <small>${esc(referenceLabel(reference.kind))} · ${measurements} measurement${measurements === 1 ? "" : "s"}</small>
      </span>
      ${reference.is_orthographic ? `<span class="ref-tag">ortho</span>` : ""}
    </button>`;
  }).join("");
}

function measurementInterval(item) {
  if (Array.isArray(item.interval) && item.interval.length === 2) return item.interval;
  const value = item.value === null || item.value === undefined || item.value === ""
    ? NaN : Number(item.value);
  if (!Number.isFinite(value)) return null;
  const uncertainty = item.uncertainty || {};
  const plus = uncertainty.plus_minus_mm === null || uncertainty.plus_minus_mm === undefined
    ? NaN : Math.abs(Number(uncertainty.plus_minus_mm));
  if (Number.isFinite(plus)) return [value - plus, value + plus];
  const rawLower = uncertainty.lower_mm;
  const rawUpper = uncertainty.upper_mm;
  const lower = rawLower === null || rawLower === undefined ? NaN : Number(rawLower);
  const upper = rawUpper === null || rawUpper === undefined ? NaN : Number(rawUpper);
  if (Number.isFinite(lower) && Number.isFinite(upper)) return [value + lower, value + upper];
  return null;
}

function referenceMeasurementRow(item) {
  const interval = measurementInterval(item);
  const proposal = REFERENCE.proposals[item.id] || {};
  const value = item.value === null || item.value === undefined
    ? "unknown" : `${metric(item.value, 3)} ${esc(item.unit || "mm")}`;
  const uncertainty = interval
    ? `[${metric(interval[0], 3)}, ${metric(interval[1], 3)}] mm` : "—";
  const eligible = proposal.eligible_for_spec_review
    ? `<span class="ref-flag good">review eligible</span>`
    : `<span class="ref-flag">review only</span>`;
  return `<div class="ref-measure">
    <div class="ref-measure-head">
      <b>${esc(item.target || "untyped target")}</b>
      <span class="ref-status ${esc(item.status || "")}">${esc(referenceLabel(item.status))}</span>
    </div>
    <div class="ref-measure-grid">
      <span>Value</span><b>${value}</b>
      <span>Interval</span><b>${uncertainty}</b>
      <span>Confidence</span><b>${metric((item.confidence || 0) * 100, 0)}%</b>
      <span>Provenance</span><b>${esc(item.provenance?.class || "—")}</b>
      <span>Method</span><b>${esc(item.method || "—")}</b>
    </div>
    <div class="ref-measure-foot">${eligible}
      <span>${esc(proposal.reason || item.note || "Review before applying.")}</span></div>
  </div>`;
}

function renderReferenceCompare() {
  const report = REFERENCE.compare;
  if (REFERENCE.busy === "compare") {
    return `<div class="empty-note">Comparing the reference silhouette with the current solved mesh…</div>`;
  }
  if (!report) {
    return `<div class="empty-note">No comparison yet. The report is a read-only diagnostic and never mutates the spec.</div>`;
  }
  const silhouette = report.silhouette || {};
  const residuals = report.measurements || {};
  const rows = (residuals.rows || []).map((row) => `<tr>
      <td>${esc(row.target || "—")}</td>
      <td>${row.value === null || row.value === undefined ? "unknown" : `${metric(row.value, 3)} mm`}</td>
      <td>${row.current === null || row.current === undefined ? "—" : `${metric(row.current, 3)} mm`}</td>
      <td>${row.deviation === null || row.deviation === undefined ? "—" : `${metric(row.deviation * 100, 2)}%`}</td>
      <td>${row.eligible_for_spec_review ? "eligible" : esc(row.reason || "not eligible")}</td>
    </tr>`).join("");
  const currentChecksum = STATE?.spec?.data?.derived?.checksum || "";
  const stale = Boolean(report.checksum && currentChecksum
    && report.checksum !== currentChecksum);
  const scale = report.scale
    ? `<p class="ref-note"><b>Scale advisory:</b> ${metric(report.scale.scale_mm_per_px, 5)} mm/px ·
        reference span ${metric(report.scale.reference_span_px, 1)} px ≈
        ${metric(report.scale.reference_span_mm_advisory, 2)} mm ·
        ${report.scale.linear_scale_valid ? "linear scale valid" : "approximate only"}.
        ${esc(report.scale.note || "")}</p>`
    : "";
  return `<div class="ref-compare ${report.engineering_valid ? "valid" : "advisory"}">
    <div class="ref-compare-head">
      <b>${report.engineering_valid ? "Engineering-valid orthographic comparison" : "Advisory comparison — not an engineering measurement"}</b>
      <span class="provenance">${esc(report.projection || "unknown")} · ${esc(report.view || "view")}</span>
      ${stale ? `<span class="ref-flag">design changed — rerun comparison</span>` : ""}
    </div>
    <div class="ref-stats">
      <div><b>${metric((silhouette.edge_iou || 0) * 100, 1)}%</b><span>edge IoU</span></div>
      <div><b>${metric((silhouette.model_boundary_coverage || 0) * 100, 1)}%</b><span>model covered</span></div>
      <div><b>${metric((silhouette.reference_edge_coverage || 0) * 100, 1)}%</b><span>reference covered</span></div>
      <div><b>${metric(report.diagnostic_score, 3)}</b><span>diagnostic</span></div>
    </div>
    ${scale}
    ${rows ? `<table class="ref-table"><thead><tr><th>Target</th><th>Measured</th><th>Current</th><th>Deviation</th><th>Review</th></tr></thead><tbody>${rows}</tbody></table>`
      : `<div class="empty-note">No measurements are attached to this session yet.</div>`}
    <div class="ref-measure-foot">
      <span class="ref-flag ${report.can_mutate_spec ? "good" : ""}">${report.can_mutate_spec ? "can apply" : "read-only"}</span>
      <span>Mean eligible deviation ${residuals.mean_eligible_deviation === null || residuals.mean_eligible_deviation === undefined ? "—" : `${metric(residuals.mean_eligible_deviation * 100, 2)}%`} ·
        ${residuals.eligible_count || 0} eligible · ${residuals.unknown_count || 0} unknown</span>
    </div>
    ${(report.limitations || []).length ? `<ul class="ref-limits">${report.limitations.map((item) => `<li>${esc(item)}</li>`).join("")}</ul>` : ""}
  </div>`;
}

function renderReferenceReview() {
  if (REFERENCE.busy === "proposal" || REFERENCE.busy === "refine") {
    return `<div class="empty-note">${REFERENCE.busy === "refine"
      ? "Running the bounded, deterministic refinement…"
      : "Building an explicit spec diff from the recorded measurements…"}</div>`;
  }
  const report = REFERENCE.review;
  if (!report) {
    return `<div class="empty-note">No proposal yet. Compare first, then build a review-only diff. Refinement is bounded and never writes the spec.</div>`;
  }
  const currentChecksum = STATE?.spec?.data?.derived?.checksum || "";
  const baseline = String(report.baseline?.checksum || report.checksum || "");
  const stale = Boolean(baseline && currentChecksum && baseline !== currentChecksum);
  const ops = (report.ops || report.diff || []).map((op) => `<tr>
      <td><code>${esc(op.path || op.target || "—")}</code></td>
      <td>${esc(metric(op.from))}</td>
      <td><b>${esc(metric(op.to ?? op.value))}</b></td>
      <td>${esc(op.measurement_id || "reviewed evidence")}</td></tr>`).join("")
    || `<tr><td colspan="4">No applicable operations.</td></tr>`;
  const blocked = [...(report.blocked || []), ...(report.not_applied || [])]
    .map((item) => `<li>${esc(item.target || item.path || "item")} — ${esc(item.reason || "not applied")}</li>`).join("");
  const refinement = report.kind === "refinement"
    ? `<div class="ref-stats">
        <div><b>${metric((report.baseline?.score ?? 0) * 100, 2)}%</b><span>baseline deviation</span></div>
        <div><b>${metric((report.best?.score ?? 0) * 100, 2)}%</b><span>best deviation</span></div>
        <div><b>${metric((report.best?.improvement ?? 0) * 100, 2)}%</b><span>improvement</span></div>
        <div><b>${metric(report.iterations, 0)}/${metric(report.max_iterations, 0)}</b><span>iterations</span></div>
      </div>`
    : "";
  const canCommit = Boolean((report.ops || []).length) && !stale;
  return `<div class="ref-review ${stale ? "stale" : ""}">
    <div class="ref-compare-head">
      <b>${esc(report.label || report.kind || "Review proposal")}</b>
      <span class="provenance">${esc(report.id || "")} · rev ${esc(metric(report.revision, 0))}</span>
    </div>
    ${refinement}
    ${stale ? `<p class="ref-note ref-error">The design changed since this report was generated. Build a fresh proposal before committing.</p>` : ""}
    <table class="ref-table"><thead><tr><th>Field</th><th>Before</th><th>After</th><th>Evidence</th></tr></thead><tbody>${ops}</tbody></table>
    ${blocked ? `<div class="ref-limits-block"><b>Not applied</b><ul class="ref-limits">${blocked}</ul></div>` : ""}
    <p class="ref-note">This report is review-only. Commit requires your explicit checkbox and a matching revision; pixels never write the spec silently.</p>
    <label class="ref-review-check"><input type="checkbox" data-reference-review-check ${REFERENCE.reviewed ? "checked" : ""}>
      I reviewed the before/after diff above</label>
    <button class="btn small primary" type="button" data-reference-commit="${esc(report.id || "")}"
      ${canCommit && REFERENCE.reviewed && !REFERENCE.busy ? "" : "disabled"}>Commit reviewed changes</button>
  </div>`;
}

function renderReferenceDetail() {
  const holder = $("#referenceDetail");
  if (!holder) return;
  if (!REFERENCE.selected) { holder.innerHTML = ""; return; }
  if (REFERENCE.detailLoading && (!REFERENCE.detail || REFERENCE.detail.id !== REFERENCE.selected)) {
    holder.innerHTML = `<div class="empty-note">Loading reference…</div>`;
    return;
  }
  if (REFERENCE.detailError) {
    holder.innerHTML = `<div class="empty-note ref-error">${esc(REFERENCE.detailError)}</div>`;
    return;
  }
  const reference = REFERENCE.detail;
  if (!reference || reference.id !== REFERENCE.selected) { holder.innerHTML = ""; return; }
  const views = REFERENCE.views.length ? REFERENCE.views : REFERENCE_VIEW_FALLBACK;
  const projections = REFERENCE.projections.length ? REFERENCE.projections : REFERENCE_PROJECTION_FALLBACK;
  const kinds = REFERENCE.kinds.length ? REFERENCE.kinds : REFERENCE_KIND_FALLBACK;
  const calibrations = reference.calibrations || [];
  const measurements = reference.measurements || [];
  const preview = reference.asset_id
    ? `<img class="ref-preview-img" src="${esc(referenceAssetUrl(reference.id))}" alt="Reference ${esc(reference.title || "")}">`
    : `<div class="ref-preview-empty">No raster attached to this record.</div>`;
  const calibrationRows = calibrations.map((item) => {
    const isHomography = item.type === "homography";
    const detail = isHomography
      ? `<span>Type</span><b>four-point homography</b>
         <span>Fit RMS</span><b>${metric(item.rms_error, 3)} px</b>
         <span>Plane</span><b>${esc(item.plane_units || "mm")} → ${esc(item.image_units || "px")}</b>`
      : `<span>Scale</span><b>${metric(item.scale_mm_per_px, 6)} mm/px</b>
         <span>±</span><b>${metric(item.uncertainty_mm_per_px, 6)} mm/px</b>
         <span>Projection</span><b>${esc(referenceLabel(item.projection || reference.projection))}</b>`;
    return `<div class="ref-cal">
      <div class="ref-cal-head"><b>${esc(item.type || "calibration")}</b>
        <span class="ref-flag ${!isHomography && item.linear_scale_valid ? "good" : ""}">${isHomography ? "projective" : item.linear_scale_valid ? "linear" : "approximate"}</span></div>
      <div class="ref-measure-grid">
        ${detail}
        <span>Confidence</span><b>${metric((item.confidence || 0) * 100, 0)}%</b>
        <span>Method</span><b>${esc(item.method || "—")}</b>
      </div>
      ${item.notes ? `<p class="ref-note">${esc(item.notes)}</p>` : ""}
    </div>`;
  }).join("");
  holder.innerHTML = `
    <div class="ref-preview">
      ${preview}
      <div class="ref-preview-meta">
        <span class="provenance ${reference.is_orthographic ? "verified" : "estimated"}">${reference.is_orthographic ? "orthographic" : "not orthographic"}</span>
        <span>Engineering confidence <b>${metric((reference.engineering_confidence || 0) * 100, 0)}%</b></span>
        <span>${measurements.length} measurement${measurements.length === 1 ? "" : "s"} · ${calibrations.length} calibration${calibrations.length === 1 ? "" : "s"}</span>
      </div>
    </div>

    <form class="ref-form" data-reference-form="meta" data-reference-id="${esc(reference.id)}">
      <label class="ref-field wide">Title <input name="title" value="${esc(reference.title || "")}"></label>
      <label class="ref-field">View <select name="view">${referenceOptions(views, reference.view)}</select></label>
      <label class="ref-field">Projection <select name="projection">${referenceOptions(projections, reference.projection)}</select></label>
      <label class="ref-field">Kind <select name="kind">${referenceOptions(kinds, reference.kind)}</select></label>
      <label class="ref-field wide">Components
        <select name="components" multiple size="4" aria-label="Components shown in this reference">${componentOptions(reference.components || [], true)}</select>
        <small class="ref-field-help">Select from the live component tree. Leave empty for an unassigned reference.</small>
      </label>
      <div class="ref-form-actions">
        <button class="btn small primary" type="submit">Save metadata</button>
        <button class="btn small danger" type="button" data-reference-delete="${esc(reference.id)}">Delete record</button>
      </div>
    </form>

    <section class="ref-section">
      <div class="ref-section-head"><h3>Scale calibration</h3><span>${calibrations.length} stored</span></div>
      <p class="ref-note">A known span (for example the case diameter) over its pixel span. Perspective and unknown projections are stored as approximate and never promoted to orthographic metrology.</p>
      <form class="ref-form" data-reference-form="calibrate" data-reference-id="${esc(reference.id)}">
        <label class="ref-field">Known length <input name="known_length_mm" type="number" step="0.01" min="0" placeholder="42"></label>
        <label class="ref-field">Pixel span <input name="pixel_length" type="number" step="0.1" min="0" placeholder="820"></label>
        <label class="ref-field">Known ± mm <input name="known_uncertainty_mm" type="number" step="0.01" min="0" value="0"></label>
        <label class="ref-field">Pixel ± px <input name="pixel_uncertainty_px" type="number" step="0.1" min="0" value="0.5"></label>
        <div class="ref-form-actions"><button class="btn small" type="submit">Record calibration</button></div>
      </form>
      <form class="ref-form" data-reference-form="homography" data-reference-id="${esc(reference.id)}">
        <label class="ref-field wide">Four-point homography <small class="ref-field-help">Four known plane points (mm) and their image pixels, in the same order. A projective transform stays advisory.</small></label>
        <label class="ref-field">Plane 1 x,y <input name="p0" value="0,0" required></label>
        <label class="ref-field">Image 1 x,y <input name="i0" placeholder="120,140" required></label>
        <label class="ref-field">Plane 2 x,y <input name="p1" value="1,0" required></label>
        <label class="ref-field">Image 2 x,y <input name="i1" placeholder="820,140" required></label>
        <label class="ref-field">Plane 3 x,y <input name="p2" value="1,1" required></label>
        <label class="ref-field">Image 3 x,y <input name="i2" placeholder="820,740" required></label>
        <label class="ref-field">Plane 4 x,y <input name="p3" value="0,1" required></label>
        <label class="ref-field">Image 4 x,y <input name="i3" placeholder="120,740" required></label>
        <label class="ref-field">Confidence <input name="confidence" type="number" step="0.01" min="0" max="1" value="0.6"></label>
        <div class="ref-form-actions"><button class="btn small" type="submit">Record homography</button></div>
      </form>
      <div class="ref-cal-list">${calibrationRows || `<div class="empty-note">No calibration recorded.</div>`}</div>
    </section>

    <section class="ref-section">
      <div class="ref-section-head"><h3>Measurements</h3><span>${measurements.length}</span></div>
      <p class="ref-note">Target a canonical millimetre field such as <code>case.diameter_mm</code>. Image-extracted and assumed values stay review-only; they never apply automatically.</p>
      <form class="ref-form" data-reference-form="measure" data-reference-id="${esc(reference.id)}">
        <label class="ref-field wide">Target <input name="target" list="measurementTargets" placeholder="case.diameter_mm" required></label>
        <label class="ref-field">Value <input name="value" type="number" step="0.001"></label>
        <label class="ref-field">Status <select name="status">${referenceOptions(MEASUREMENT_STATUS_FALLBACK, "measured")}</select></label>
        <label class="ref-field">± mm <input name="plus_minus_mm" type="number" step="0.001" min="0"></label>
        <label class="ref-field">Confidence <input name="confidence" type="number" step="0.01" min="0" max="1" value="0.8" title="Declared confidence, 0–1; evidence caps are enforced by the backend"></label>
        <label class="ref-field">Provenance <select name="provenance">${referenceOptions(MEASUREMENT_PROVENANCE_FALLBACK, "direct_measurement", PROVENANCE_LABELS)}</select></label>
        <label class="ref-field">Component <select name="component">${componentOptions(measurements[0]?.component || "")}</select></label>
        <label class="ref-field wide">Note <input name="note" placeholder="optional provenance note"></label>
        <div class="ref-form-actions"><button class="btn small" type="submit">Record measurement</button></div>
      </form>
      <div class="ref-measure-list">${measurements.map(referenceMeasurementRow).join("") || `<div class="empty-note">No measurements recorded.</div>`}</div>
    </section>

    <section class="ref-section">
      <div class="ref-section-head"><h3>Model comparison</h3><span>read-only</span></div>
      <p class="ref-note">Projects the solved mesh and the reference silhouette into the same view. Bounding-box normalisation and a single mirror are the only alignment; treat the result as a discrepancy review, not metrology.</p>
      <div class="ref-form-actions">
        <button class="btn small primary" type="button" data-reference-compare="${esc(reference.id)}"
          ${REFERENCE.busy === "compare" ? "disabled" : ""}>${REFERENCE.busy === "compare" ? "Comparing…" : "Compare to current model"}</button>
        <button class="btn small" type="button" data-reference-review="proposal" data-reference-id="${esc(reference.id)}"
          ${REFERENCE.busy ? "disabled" : ""}>${REFERENCE.busy === "proposal" ? "Building…" : "Build review proposal"}</button>
        <button class="btn small" type="button" data-reference-review="refine" data-reference-id="${esc(reference.id)}"
          ${REFERENCE.busy ? "disabled" : ""} title="Bounded deterministic refinement; still requires explicit review">${REFERENCE.busy === "refine" ? "Refining…" : "Refine within budget"}</button>
      </div>
      <div class="ref-compare-holder">${renderReferenceCompare()}</div>
    </section>

    <section class="ref-section">
      <div class="ref-section-head"><h3>Proposal review</h3><span>explicit commit only</span></div>
      <div class="ref-review-holder">${renderReferenceReview()}</div>
    </section>`;
}

async function loadReferences(force = false) {
  if (REFERENCE.loading) return;
  if (REFERENCE.loaded && !force) { renderReferences(); return; }
  REFERENCE.loading = true;
  REFERENCE.error = "";
  renderReferences();
  try {
    const data = await api(withSession("/api/references"));
    REFERENCE.items = data.references || [];
    REFERENCE.views = data.views || [];
    REFERENCE.projections = data.projections || [];
    REFERENCE.kinds = data.kinds || [];
    REFERENCE.loaded = true;
    if (!REFERENCE.items.some((item) => item.id === REFERENCE.selected)) {
      REFERENCE.selected = REFERENCE.items[0]?.id || "";
      REFERENCE.detail = null;
      REFERENCE.proposals = {};
    }
  } catch (error) {
    REFERENCE.error = error.message;
  } finally {
    REFERENCE.loading = false;
  }
  renderReferences();
  renderDesignReferences();
  if (REFERENCE.selected) await openReference(REFERENCE.selected);
}

async function openReference(id) {
  if (!id) return;
  REFERENCE.selected = id;
  REFERENCE.detailLoading = true;
  REFERENCE.detailError = "";
  REFERENCE.compare = null;
  REFERENCE.proposals = {};
  REFERENCE.review = null;
  REFERENCE.reviewed = false;
  renderReferences();
  try {
    const [data, evidence] = await Promise.all([
      api(withSession(`/api/references/detail?id=${encodeURIComponent(id)}`)),
      api(withSession(`/api/measurements?reference_id=${encodeURIComponent(id)}`))
        .catch(() => ({ proposals: [] })),
    ]);
    if (REFERENCE.selected === id) {
      REFERENCE.detail = data;
      REFERENCE.proposals = Object.fromEntries(
        (evidence?.proposals || []).map((item) => [item.measurement_id, item]));
    }
  } catch (error) {
    if (REFERENCE.selected === id) REFERENCE.detailError = error.message;
  } finally {
    if (REFERENCE.selected === id) REFERENCE.detailLoading = false;
    renderReferences();
  }
}

async function refreshReference(id) {
  try {
    const list = await api(withSession("/api/references"));
    REFERENCE.items = list.references || [];
    REFERENCE.views = list.views || REFERENCE.views;
    REFERENCE.projections = list.projections || REFERENCE.projections;
    REFERENCE.kinds = list.kinds || REFERENCE.kinds;
    REFERENCE.loaded = true;
    const [detail, evidence] = await Promise.all([
      api(withSession(`/api/references/detail?id=${encodeURIComponent(id)}`)),
      api(withSession(`/api/measurements?reference_id=${encodeURIComponent(id)}`))
        .catch(() => ({ proposals: [] })),
    ]);
    REFERENCE.detail = detail;
    REFERENCE.proposals = Object.fromEntries(
      (evidence?.proposals || []).map((item) => [item.measurement_id, item]));
    REFERENCE.detailError = "";
    REFERENCE.selected = id;
  } catch (error) {
    REFERENCE.detailError = error.message;
  }
  renderReferences();
  renderDesignReferences();
}

function ensureReferences() {
  renderReferences();
  if (!document.body) return;
  if (!REFERENCE.loaded && !REFERENCE.loading) loadReferences();
}

/* ------------------------------------------- reverse engineering workbench */
const RE_IMPLEMENTED_STAGES = new Set([
  "project", "references", "metrology", "features", "geometry",
  "components", "mechanics", "validation", "commit",
]);

function reverseValue(value) {
  if (value === null || value === undefined || value === "") return "unknown";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function reverseFormValue(form, name) {
  const field = form?.querySelector?.(`[name="${name}"]`);
  return String(field?.value || "").trim();
}

function renderReverseStatus() {
  const status = $("#reverseToolStatus");
  const projectStatus = $("#reverseProjectStatus");
  if (status) {
    status.textContent = RE.error || RE.busy
      || (RE.loaded
        ? `${RE.commits.filter((item) => item.kind === "re_commit"
          || item.kind === "re_geometry_commit").length} reviewed commit(s) · explicit approval only`
        : "Evidence only · project not loaded");
    status.classList.toggle("bad", Boolean(RE.error));
  }
  if (projectStatus) {
    const counts = RE.workflow?.evidence_counts;
    projectStatus.textContent = RE.error || RE.busy
      || (counts
        ? `${counts.assets} asset(s) · ${counts.measurements} measurement(s)`
        : "");
    projectStatus.classList.toggle("bad", Boolean(RE.error));
  }
}

function renderReverse() {
  renderReverseWorkflow();
  renderReverseProjectForm();
  renderReverseEvidence();
  renderReverseDisagreements();
  renderReverseCanonical();
  renderReverseFeatures();
  renderReverseGeometry();
  renderReverseMechanics();
  renderReverseValidation();
  renderReverseStatus();
}

function reverseStageLabel(status) {
  const labels = {
    not_started: "Not started",
    in_progress: "In progress",
    complete: "Complete",
    blocked: "Blocked",
  };
  return labels[status] || "Unknown";
}

function reverseStageClass(status) {
  const classes = {
    not_started: "dim", in_progress: "info", complete: "good", blocked: "bad",
  };
  return classes[status] || "dim";
}

function renderReverseWorkflow() {
  const holder = $("#reverseWorkflow");
  if (!holder) return;
  if (!RE.workflow) {
    holder.innerHTML = `<div class="empty-note">${
      esc(RE.error || (RE.loading ? "Loading workflow…" : "No project loaded."))}</div>`;
    return;
  }
  const cards = (RE.workflow.stages || []).map((stage) => {
    const implemented = (RE.workflow.implemented || []).includes(stage.id);
    const note = stage.note || (implemented ? "" : "Planned for a later phase.");
    return `<article class="reverse-stage${stage.current ? " current" : ""}"${
      stage.current ? ' aria-current="step"' : ""}>
      <div class="reverse-stage-head">
        <b>${esc(stage.label)}</b>
        <span class="chip ${reverseStageClass(stage.status)}">${esc(reverseStageLabel(stage.status))}</span>
      </div>
      <p>${esc(note || "Available in the shared evidence system.")}</p>
    </article>`;
  }).join("");
  holder.innerHTML = `<ol class="reverse-stage-list">${cards}</ol>`;
}

function populateReverseProjectForm() {
  const project = RE.project || {};
  const title = $("#reverseProjectTitle");
  if (title) title.value = String(project.title || "");
  const scope = $("#reverseProjectScope");
  if (scope) scope.value = String(project.subject_scope || "combined");
  const subject = $("#reversePhysicalSubject");
  if (subject) subject.value = String(project.physical_subject || "");
  const goal = $("#reverseProjectGoal");
  if (goal) goal.value = String(project.goal || "");

  const stage = $("#reverseProjectStage");
  if (stage) {
    const stages = RE.workflow?.stages || [];
    stage.innerHTML = stages.map((item) => {
      const implemented = RE_IMPLEMENTED_STAGES.has(item.id);
      const selected = item.id === (project.stage || RE.workflow?.current || "project");
      return `<option value="${esc(item.id)}"${selected ? " selected" : ""}${
        implemented ? "" : " disabled"}>${esc(item.label)}${
        implemented ? "" : " · later phase"}</option>`;
    }).join("") || `<option value="project">Project</option>`;
  }

  const components = $("#reverseAssetComponents");
  if (components) {
    const selected = new Set();
    if (typeof components.selectedOptions !== "undefined") {
      for (const option of components.selectedOptions) selected.add(option.value);
    }
    const choices = (RE.components.length ? RE.components : (TREE.components || []))
      .map((component) => ({
        id: String(component.id || ""),
        label: String(component.label || component.id || ""),
      })).filter((item) => item.id);
    components.innerHTML = choices.map((item) =>
      `<option value="${esc(item.id)}"${selected.has(item.id) ? " selected" : ""}>${
        esc(item.label)}</option>`).join("")
      || `<option value="" disabled>No components loaded</option>`;
  }
}

function renderReverseProjectForm() {
  // Values are populated only on load so a render never overwrites typing.
  renderReverseStatus();
}

function renderReverseEvidence() {
  const holder = $("#reverseEvidenceSummary");
  if (!holder) return;
  if (!RE.evidence) {
    holder.innerHTML = `<div class="empty-note">${
      esc(RE.error || (RE.loading ? "Loading evidence…" : "No project loaded."))}</div>`;
    return;
  }
  const evidence = RE.evidence;
  const counts = RE.workflow?.evidence_counts || {};
  const referencesByAsset = new Map((evidence.references || [])
    .filter((item) => item.asset_id).map((item) => [item.asset_id, item]));
  const media = (RE.media || []).slice(0, 6).map((report) => {
    const frames = Array.isArray(report.frames) ? report.frames : [];
    const stamps = frames.map((item) => {
      const value = Number(item.timestamp_s);
      return Number.isFinite(value) ? `${value.toFixed(2)}s` : reverseValue(item.timestamp_s);
    }).join(", ");
    const text = report.text || {};
    const mediaKind = report.media_kind || report.kind || "media";
    const imageCount = report.image_extracted ? (frames.length || 1) : 0;
    const textFact = mediaKind === "pdf"
      ? `<dt>Text</dt><dd>${esc(text.status || "unknown")} · ${esc(reverseValue(text.char_count))} char(s)</dd>`
      : "";
    return `<article class="reverse-asset">
      <div class="reverse-asset-head">
        <b title="${esc(report.filename || "")}">${esc(report.filename || "media")}</b>
        <span class="chip info">${esc(mediaKind)}</span>
        <span class="chip ${report.image_extracted ? "good" : "warn"}">${esc(
          report.image_extracted ? `${imageCount} image(s)` : "no image")}</span>
      </div>
      <dl class="facts">
        <dt>Source</dt><dd>${esc(report.filename || "media")}</dd>
        <dt>Frames</dt><dd>${frames.length}</dd>
        <dt>Timestamps</dt><dd>${esc(stamps || "n/a")}</dd>
        ${textFact}
        <dt>Confidence cap</dt><dd>${esc(reverseValue(report.confidence_cap))}</dd>
      </dl>
    </article>`;
  }).join("");
  const assets = (evidence.assets || []).map((asset) => {
    const meta = asset.metadata || {};
    const reference = referencesByAsset.get(asset.id);
    const transform = meta.transform_known
      ? (Array.isArray(meta.transform) ? "4×4 matrix stored" : "explicit")
      : "unknown";
    const hierarchy = Array.isArray(meta.hierarchy) ? meta.hierarchy.length : 0;
    const components = (meta.components || []).join(", ") || "unassigned";
    return `<article class="reverse-asset">
      <div class="reverse-asset-head">
        <b title="${esc(asset.filename || "")}">${esc(asset.filename || "unnamed asset")}</b>
        <span class="chip info">${esc(meta.kind || "other")}</span>
        <span class="chip">${esc(meta.geometry_role || "unknown role")}</span>
      </div>
      <dl class="facts">
        <dt>Units</dt><dd>${esc(reverseValue(meta.units))}</dd>
        <dt>Frame</dt><dd>${esc(reverseValue(meta.coordinate_system))}</dd>
        <dt>Transform</dt><dd>${esc(transform)}</dd>
        <dt>Hierarchy</dt><dd>${hierarchy} node(s)</dd>
        <dt>Components</dt><dd>${esc(components)}</dd>
        <dt>Source</dt><dd>${esc(reverseValue(meta.source || asset.source))}</dd>
        <dt>Parametric</dt><dd>${meta.parametric ? "yes" : "no"}</dd>
        <dt>Manufacturing ready</dt><dd>${meta.manufacturing_ready ? "yes" : "no"}</dd>
      </dl>
      <form class="reverse-inline-form" data-re-asset-form data-re-asset-id="${esc(asset.id)}">
        <label>Units <input name="units" maxlength="40" value="${esc(reverseValue(meta.units) === "unknown" ? "" : meta.units)}"></label>
        <label>Frame <input name="coordinate_system" maxlength="80" value="${esc(reverseValue(meta.coordinate_system) === "unknown" ? "" : meta.coordinate_system)}"></label>
        <label>Source <input name="source" maxlength="240" value="${esc(meta.source || "")}"></label>
        <button class="btn small ghost" type="button" data-re-save-asset="${esc(asset.id)}">Save provenance</button>
      </form>
      ${reference ? `<button class="btn small ghost" type="button" data-re-open-reference="${esc(reference.id)}">Open calibration & metrology</button>` : ""}
    </article>`;
  }).join("");

  holder.innerHTML = `<div class="reverse-counts">
      <span class="chip">${Number(counts.assets || 0)} asset(s)</span>
      <span class="chip">${Number(counts.references || 0)} reference(s)</span>
      <span class="chip">${Number(counts.calibrations || 0)} calibration(s)</span>
      <span class="chip">${Number(counts.measurements || 0)} measurement(s)</span>
    </div>
    ${media}
    ${assets || `<div class="empty-note">No assets ingested yet. Photographs, drawings, PDFs and scanned meshes are stored as evidence, never as canonical geometry.</div>`}`;
}

function renderReverseDisagreements() {
  const holder = $("#reverseDisagreements");
  if (!holder) return;
  if (!RE.disagreements) {
    holder.innerHTML = `<div class="empty-note">${
      esc(RE.error || (RE.loading ? "Loading measurements…" : "No project loaded."))}</div>`;
    return;
  }
  const disagreements = RE.disagreements.disagreements || [];
  if (!disagreements.length) {
    holder.innerHTML = `<div class="empty-note">No unresolved measurement conflicts. ${
      Number(RE.workflow?.evidence_counts?.measurements || 0)
        ? "All recorded values agree within their evidence classes."
        : "Add a calibration or measurement in the existing metrology tools."}</div>`;
    return;
  }
  holder.innerHTML = disagreements.map((item) => {
    const rows = (item.measurements || []).map((row) => {
      const uncertainty = row.uncertainty || {};
      const bounds = uncertainty.lower_mm !== undefined || uncertainty.upper_mm !== undefined
        ? `${reverseValue(uncertainty.lower_mm)} … ${reverseValue(uncertainty.upper_mm)} mm`
        : reverseValue(uncertainty.plus_minus_mm) === "unknown"
          ? "unknown" : `±${reverseValue(uncertainty.plus_minus_mm)} mm`;
      return `<div class="reverse-measurement">
        <div class="reverse-measurement-head">
          <b>${esc(reverseValue(row.value))} ${esc(row.unit || "mm")}</b>
          <span class="chip ${row.status === "measured" ? "good" : "warn"}">${esc(row.status || "unknown")}</span>
        </div>
        <div class="reverse-measurement-meta">
          ${esc(row.method || "method unknown")} · ${esc(reverseValue(row.component) === "unknown" ? "component unknown" : row.component)} ·
          confidence ${esc(reverseValue(row.confidence))} · ${esc(bounds)}<br>
          reference ${esc(reverseValue(row.reference_id))}
        </div>
      </div>`;
    }).join("");
    return `<article class="reverse-disagreement">
      <div class="reverse-stage-head">
        <b>${esc(item.target)}</b>
        <span class="chip bad">Unresolved</span>
      </div>
      <p class="reverse-hint">${esc((item.reasons || []).join(" · "))}. No value is selected or averaged.</p>
      ${rows}
      <form class="reverse-inline-form" data-re-measurement-form>
        <label>Measurement
          <select name="measurement_id">
            ${(item.measurements || []).map((row, index) => `<option value="${esc(row.id)}">${esc(`${reverseValue(row.value)} ${row.unit || "mm"} · ${row.status || "unknown"} (#${index + 1})`)}</option>`).join("")}
          </select>
        </label>
        <label>Corrected value <input name="value" type="number" step="any" placeholder="${esc(reverseValue(item.min_value))}"></label>
        <label>Method <input name="method" maxlength="240" placeholder="Calliper reading, corrected"></label>
        <label>Status
          <select name="status">
            <option value="">keep current status</option>
            ${["measured", "image_extracted", "documented", "inferred", "unknown"]
              .map((value) => `<option value="${value}">${value}</option>`).join("")}
          </select>
        </label>
        <label class="reverse-check"><input name="retire_value" type="checkbox"> retire this observation (status unknown)</label>
        <label>Correction note <input name="note" maxlength="400" placeholder="Why this record was corrected or superseded"></label>
        <button class="btn small ghost" type="button" data-re-correct-measurement="${esc(item.measurements?.[0]?.id || "")}">Apply correction</button>
      </form>
    </article>`;
  }).join("");
}

function renderReverseCanonical() {
  const holder = $("#reverseCanonical");
  if (!holder) return;
  const canonical = RE.canonical;
  if (!canonical) {
    holder.innerHTML = `<div class="empty-note">${
      esc(RE.error || (RE.loading ? "Loading binding…" : "No project loaded."))}</div>`;
    return;
  }
  const scopes = Object.entries(canonical.component_scope || {});
  const values = Object.entries(canonical.current_values || {});
  holder.innerHTML = `<dl class="facts">
      <dt>Session</dt><dd>${esc(canonical.design_session || "unknown")}</dd>
      <dt>Project</dt><dd>${esc(canonical.project_id || "none")}</dd>
      <dt>Revision</dt><dd>${esc(reverseValue(canonical.revision))}</dd>
      <dt>Checksum</dt><dd>${esc(canonical.checksum || "unknown")}</dd>
      <dt>Components</dt><dd>${scopes.length} in scope</dd>
      <dt>Mutated</dt><dd>${canonical.canonical_mutation_performed ? "yes" : "no"}</dd>
    </dl>
    <p class="reverse-hint">${esc(canonical.note || "")}</p>
    <details class="reverse-values">
      <summary>${values.length} canonical field(s) visible</summary>
      <dl class="facts">${values.slice(0, 20).map(([path, value]) =>
        `<dt>${esc(path)}</dt><dd>${esc(reverseValue(value))}</dd>`).join("")}</dl>
    </details>`;
}

function reverseStatusChip(status) {
  const text = reverseValue(status);
  const cls = ["pass", "complete", "succeeded", "validated", "user_confirmed",
    "accepted", "corrected", "observed", "measured"]
    .includes(String(status)) ? "good"
    : ["pending", "needs_review", "queued", "running", "in_progress", "estimated",
      "inferred", "reviewed"].includes(String(status)) ? "info"
      : ["blocked", "failed", "rejected", "unknown", "cancelled"].includes(String(status))
        ? "bad" : "";
  return `<span class="chip ${cls}">${esc(text)}</span>`;
}

function reverseOptions(items, selected = "", empty = "None available") {
  const rows = (items || []).map((item) => ({
    value: String(item.value ?? ""),
    label: String(item.label ?? item.value ?? ""),
  }));
  if (!rows.length) return `<option value="">${esc(empty)}</option>`;
  const chosen = String(selected || "");
  return rows.map((item) => `<option value="${esc(item.value)}"${
    item.value === chosen ? " selected" : ""}>${esc(item.label)}</option>`).join("");
}

function reverseSetOptions(id, items, selected, empty) {
  const node = $(`#${id}`);
  if (!node) return;
  node.innerHTML = reverseOptions(items, selected, empty);
}

function reverseSelected(id, fallback = "") {
  const node = $(`#${id}`);
  const value = String(node?.value || "");
  if (value) return value;
  const option = node?.options?.[0];
  return String(option?.value || fallback);
}

function reverseSelectedValues(id) {
  const node = $(`#${id}`);
  if (!node?.selectedOptions) return [];
  return [...node.selectedOptions]
    .map((option) => String(option.value || ""))
    .filter(Boolean);
}

function reverseChecked(id) {
  return Boolean($(`#${id}`)?.checked);
}

function reverseInput(id, fallback = "") {
  return String($(`#${id}`)?.value || "").trim() || fallback;
}

function reverseJsonInput(id, label) {
  const raw = String($(`#${id}`)?.value || "").trim();
  if (!raw) return [];
  let parsed;
  try { parsed = JSON.parse(raw); } catch {
    throw new Error(`${label} must be valid JSON`);
  }
  if (!Array.isArray(parsed)) throw new Error(`${label} must be a JSON array`);
  return parsed;
}

function reverseReferenceOptions() {
  return (RE.evidence?.references || []).map((item, index) => ({
    value: String(item.id || ""),
    label: `${item.title || `reference ${index + 1}`} · ${item.view || "unknown view"}`,
  })).filter((item) => item.value);
}

function reverseComponentOptions() {
  const rows = (RE.components.length ? RE.components : (TREE.components || []));
  return rows.map((item) => ({
    value: String(item.id || ""),
    label: String(item.label || item.id || ""),
  })).filter((item) => item.value);
}

function reverseMeasurementOptions() {
  return (RE.evidence?.measurements || []).map((item, index) => ({
    value: String(item.id || ""),
    label: `${item.target || "target"} · ${reverseValue(item.value)} ${item.unit || "mm"} (${
      item.status || "unknown"})${item.id ? "" : ` #${index + 1}`}`,
  })).filter((item) => item.value);
}

function reverseLatest(kind, from = RE.plans) {
  const rows = (from || []).filter((item) => item?.kind === kind);
  rows.sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
  return rows[0] || null;
}

function reverseDetailRows(rows) {
  return (rows || []).map((item) => {
    const key = String(item.path || item.target || item.code || item.label || "item");
    const value = reverseValue(item.proposed ?? item.to ?? item.value
      ?? item.status ?? item.current ?? item.reason ?? item.count);
    return `<div class="reverse-detail-row"><b>${esc(key)}</b><span>${esc(value)}</span></div>`;
  }).join("");
}

function renderReverseFeatures() {
  reverseSetOptions("reverseFeatureReference", reverseReferenceOptions(),
    reverseSelected("reverseFeatureReference"), "No reference raster ingested");
  reverseSetOptions("reverseVisionAdapter", (RE.adapters || []).map((item) => ({
    value: item.name, label: `${item.name} · ${item.description || ""}`,
  })), reverseSelected("reverseVisionAdapter", "deterministic"), "No adapter");

  const holder = $("#reverseFeatureSummary");
  if (holder) {
    const report = reverseLatest("feature", RE.evidence?.feature_reports);
    holder.innerHTML = report
      ? `<div class="reverse-report-card">
          <b>Deterministic feature report</b>
          ${reverseDetailRows([
            { label: "features", value: (report.features || []).length },
            { label: "accuracy", value: report.accuracy_status },
            { label: "source", value: (report.source_references || []).join(", ") || "none" },
          ])}
          <p class="reverse-hint">${esc((report.limitations || []).slice(0, 2).join(" · "))}</p>
        </div>`
      : `<div class="empty-note">No feature report yet. Extraction reuses the shared deterministic analyser.</div>`;
  }

  const proposals = $("#reverseProposals");
  if (proposals) {
    const reports = (RE.proposals || []).slice().reverse();
    proposals.innerHTML = reports.length ? reports.map((report) => {
      const items = (report.proposals || []).map((item, index) => {
        // A human review updates the stored report itself; keep that decision
        // visible on every proposal card instead of showing a stale item chip.
        const reviewed = String(report.review?.status || "needs_review") !== "needs_review";
        const review = reviewed ? (report.review || {}) : (item.review || {});
        const label = reviewed ? (report.label || item.label) : item.label;
        const reason = reviewed ? (report.reason || item.reason) : item.reason;
        const confidence = reviewed ? report.confidence : item.confidence;
        return `<article class="reverse-report-card">
          <div class="reverse-stage-head">
            <b>${esc(label || `proposal ${index + 1}`)}</b>
            ${reverseStatusChip(review.status || "needs_review")}
          </div>
          <div class="reverse-detail-row"><b>confidence</b><span>${esc(
            `${reverseValue(confidence)} / cap ${reverseValue(item.confidence_cap)}`)}</span></div>
          <p class="reverse-hint">${esc(reason || "")} ${esc(
            reviewed ? "human-reviewed report" : item.expected_effect || "")}</p>
          <div class="reverse-detail-row"><b>source</b><span>${esc(
            (item.source_references || item.source_images || []).join(", ") || "none")}</span></div>
          <form class="reverse-inline-form" data-re-vision-form
                data-re-vision-report="${esc(report.id || "")}"
                data-re-vision-id="${esc(item.id || "")}">
            <label>Corrected label <input name="label" maxlength="160" value="${esc(label || "")}"></label>
            <label>Corrected reason <input name="reason" maxlength="400" value="${esc(reason || "")}"></label>
            <label>Decision
              <select name="decision">
                ${["accept", "correct", "reject"].map((value) =>
                  `<option value="${value}"${
                    value === (review.decision || "accept") ? " selected" : ""}>${value}</option>`).join("")}
              </select>
            </label>
            <label>Reviewer <input name="reviewer" maxlength="120" value="bench operator"></label>
            <label>Review note <input name="note" maxlength="400" placeholder="What was checked in the reference"></label>
            <button class="btn small ghost" type="button"
              data-re-vision-review="${esc(item.id || "")}">Save review</button>
          </form>
        </article>`;
      }).join("");
      return `<details class="reverse-subpanel"${reports.length === 1 ? " open" : ""}>
        <summary>${esc(report.adapter || "adapter")} · ${esc(
          `${(report.proposals || []).length} proposal(s)`)} · ${esc(report.id || "")}</summary>
        ${items || `<div class="empty-note">No proposals from this adapter.</div>`}
      </details>`;
    }).join("") : `<div class="empty-note">No vision proposals yet. Proposals are advisory and never identify a watch exactly.</div>`;
  }

  const jobs = $("#reverseJobs");
  if (jobs) {
    const rows = (RE.jobs || []).slice().reverse();
    jobs.innerHTML = rows.length ? rows.map((job) => `<article class="reverse-report-card">
      <div class="reverse-stage-head">
        <b>${esc(job.kind || "job")} · ${esc(job.id || "")}</b>
        ${reverseStatusChip(job.status)}
      </div>
      <div class="reverse-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100"
           aria-valuenow="${Math.round(Number(job.progress || 0) * 100)}">
        <span style="width:${Math.round(Number(job.progress || 0) * 100)}%"></span>
      </div>
      <div class="reverse-detail-row"><b>stage</b><span>${esc(job.stage || "unknown")}</span></div>
      <div class="reverse-detail-row"><b>message</b><span>${esc(job.message || "")}</span></div>
      ${job.error ? `<p class="reverse-error">${esc(job.error)}</p>` : ""}
      ${job.result && Object.keys(job.result).length
        ? `<div class="reverse-detail-row"><b>result</b><span>${esc(JSON.stringify(job.result))}</span></div>` : ""}
      ${job.cancellable ? `<button class="btn small ghost" type="button"
        data-re-job-cancel="${esc(job.id)}">Cancel job</button>` : ""}
    </article>`).join("") : `<div class="empty-note">No background jobs in this session.</div>`;
  }
}

function renderReverseGeometry() {
  reverseSetOptions("reverseCompareReference", reverseReferenceOptions(),
    reverseSelected("reverseCompareReference"), "No reference raster ingested");
  reverseSetOptions("reverseGeometryComponent", reverseComponentOptions(),
    reverseSelected("reverseGeometryComponent", "case"), "No components loaded");
  const aligned = (RE.plans || []).filter((item) => item.kind === "re_alignment")
    .map((item) => ({ value: item.id, label: `${item.view_count || 0} view(s) · ${item.id}` }));
  reverseSetOptions("reversePlanAlignment", aligned, "", "No alignment recorded");
  const measurements = reverseMeasurementOptions();
  const measurementSelect = $("#reversePlanMeasurements");
  if (measurementSelect) {
    const selected = new Set();
    if (measurementSelect.selectedOptions) {
      for (const option of measurementSelect.selectedOptions) selected.add(option.value);
    }
    measurementSelect.innerHTML = measurements.length
      ? measurements.map((item) => `<option value="${esc(item.value)}"${
        selected.has(item.value) ? " selected" : ""}>${esc(item.label)}</option>`).join("")
      : `<option value="" disabled>No measurements recorded</option>`;
  }

  const holder = $("#reverseGeometryReports");
  if (holder) {
    const rows = [
      reverseLatest("re_alignment", RE.plans),
      reverseLatest("reference_comparison", RE.comparisons),
      reverseLatest("refinement", RE.comparisons),
    ].filter(Boolean);
    holder.innerHTML = rows.length ? rows.map((row) => {
      const summary = row.kind === "re_alignment"
        ? `${row.resolved_count || 0}/${row.view_count || 0} view(s) resolved · residual ${
          reverseValue(row.mean_residual_px)} px${row.multi_view ? " · multi-view" : ""}`
        : row.kind === "reference_comparison"
          ? `coarse silhouette diagnostic · checksum ${esc(row.checksum || "")}`
          : `${(row.diff || []).length} bounded candidate diff(s)`;
      return `<article class="reverse-report-card">
        <div class="reverse-stage-head"><b>${esc(row.kind)}</b>${reverseStatusChip(
          row.kind === "re_alignment" && row.resolved_count === row.view_count
            ? "pass" : "pending")}</div>
        <p class="reverse-hint">${esc(summary)}</p>
        ${row.diff ? `<div class="reverse-detail-list">${reverseDetailRows(row.diff)}</div>` : ""}
      </article>`;
    }).join("") : `<div class="empty-note">No alignment, comparison or refinement report yet.</div>`;
  }

  const plans = (RE.plans || []).filter((item) => item.kind === "re_geometry_plan");
  reverseSetOptions("reversePlanSelect", plans.map((item) => ({
    value: item.id,
    label: `${item.strategy || "unknown"} · ${(item.ops || []).length} op(s)${
      item.approved ? " · approved" : ""}`,
  })), RE.selection.plan || "", "No bounded plan recorded");
  const plan = plans.find((item) => item.id === (reverseSelected("reversePlanSelect")
    || RE.selection.plan));
  const diff = $("#reversePlanDiff");
  if (diff) {
    diff.innerHTML = plan ? `<article class="reverse-report-card">
      <div class="reverse-stage-head">
        <b>${esc(plan.id)}</b>${reverseStatusChip(plan.approved ? "approved" : "needs_review")}
      </div>
      ${reverseDetailRows([
        { label: "strategy", value: plan.strategy },
        { label: "baseline", value: plan.baseline?.checksum },
        { label: "max ops", value: plan.limits?.max_ops },
        { label: "max relative change", value: plan.limits?.max_relative_change },
      ])}
      <div class="reverse-detail-list">${
        reverseDetailRows(plan.diff || plan.mesh_steps || [])}</div>
      ${(plan.skipped || []).length
        ? `<p class="reverse-hint">${esc(plan.skipped.map((item) =>
          `${item.target || item.path}: ${item.reason}`).join(" · "))}</p>` : ""}
      ${plan.review?.note ? `<p class="reverse-hint">${esc(
        `${plan.review.reviewer}: ${plan.review.note}`)}</p>` : ""}
      <p class="reverse-hint">${esc((plan.limitations || []).join(" · "))}</p>
    </article>` : `<div class="empty-note">Plans are bounded to the declared op and change limits; apply requires explicit review.</div>`;
  }
}

function reverseMechanismRecords(graph, kind) {
  if (!graph) return [];
  const rows = kind === "relation" ? (graph.relations || []) : (graph.components || []);
  return rows.map((item) => ({
    value: item.id || item.component_id || "",
    label: `${item.label || item.type || item.component_id || item.id}${
      item.class ? ` · ${item.class}` : ""}${item.type ? ` · ${item.type}` : ""}`,
  })).filter((item) => item.value);
}

function renderReverseMechanics() {
  const graphs = (RE.mechanisms || []).filter((item) => item.kind === "re_mechanism");
  graphs.sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
  const holder = $("#reverseMechanisms");
  if (holder) {
    holder.innerHTML = graphs.length ? graphs.map((graph) => `<article class="reverse-report-card">
      <div class="reverse-stage-head"><b>${esc(graph.id)}</b>${reverseStatusChip(
        graph.reviewed ? "reviewed" : "pending")}</div>
      ${reverseDetailRows([
        { label: "components", value: (graph.components || []).length },
        { label: "observed constraints", value: graph.observed_count },
        { label: "hypotheses", value: graph.hypothesis_count },
        { label: "relation classes", value: Object.entries(graph.relation_counts || {})
          .filter(([, count]) => count).map(([kind, count]) => `${kind}: ${count}`).join(", ") },
      ])}
      <p class="reverse-hint">${esc((graph.limitations || []).slice(0, 2).join(" · "))}</p>
    </article>`).join("") : `<div class="empty-note">No mechanism graph recorded. Component class must be declared, never guessed from a silhouette.</div>`;
  }
  reverseSetOptions("reverseMechanismGraph", graphs.map((item) => ({
    value: item.id, label: `${item.id} · ${(item.components || []).length} component(s)`,
  })), RE.selection.mechanism || "", "No mechanism graph recorded");
  const graph = graphs.find((item) => item.id === (reverseSelected("reverseMechanismGraph")
    || RE.selection.mechanism));
  const type = reverseSelected("reverseMechanismTargetType", "component");
  reverseSetOptions("reverseMechanismTarget", reverseMechanismRecords(graph, type), "",
    type === "relation" ? "No constraints in this graph" : "No components in this graph");
}

function renderReverseValidation() {
  const holder = $("#reverseValidationStages");
  if (holder) {
    const reports = (RE.validations || []).filter((item) => item.kind === "re_validation");
    const latest = reports.slice().sort((a, b) =>
      Number(b.created_at || 0) - Number(a.created_at || 0))[0];
    holder.innerHTML = latest ? `<article class="reverse-report-card">
      <div class="reverse-stage-head">
        <b>${esc(latest.id)}</b>${reverseStatusChip(latest.status)}
      </div>
      ${reverseDetailRows([
        { label: "checksum", value: latest.checksum },
        { label: "revision", value: latest.revision },
        { label: "final commit", value: latest.final_commit_allowed },
        { label: "blocked", value: (latest.blocked_codes || []).join(", ") || "none" },
        { label: "pending", value: (latest.pending_codes || []).join(", ") || "none" },
      ])}
      <div class="reverse-detail-list">${(latest.stages || []).map((stage) =>
        `<div class="reverse-detail-row"><b>${esc(stage.label || stage.code)}</b>${
          reverseStatusChip(stage.status)}</div>`).join("")}</div>
      <p class="reverse-hint">${esc((latest.limits || []).slice(0, 2).join(" · "))}</p>
    </article>` : `<div class="empty-note">Validation aggregates real session evidence; hidden parts and manufacturing readiness are never claimed.</div>`;
  }
  const validations = (RE.validations || []).filter((item) => item.kind === "re_validation");
  const authorizations = (RE.validations || []).filter((item) => item.kind === "re_review");
  const plans = (RE.plans || []).filter((item) => item.kind === "re_geometry_plan"
    && item.approved);
  reverseSetOptions("reverseValidationSelect", validations.map((item) => ({
    value: item.id, label: `${item.status} · ${item.checksum}`,
  })), RE.selection.validation || "", "Run validation first");
  reverseSetOptions("reverseAuthorizationSelect", authorizations.map((item) => ({
    value: item.id, label: `${item.review?.reviewer || "user"} · ${item.id}`,
  })), RE.selection.authorization || "", "Authorization required");
  reverseSetOptions("reverseFinalPlanSelect", plans.map((item) => ({
    value: item.id, label: `${item.strategy} · ${item.id}`,
  })), "", "Approved plan required");
  reverseSetOptions("reverseCommitSelect", (RE.commits || [])
    .filter((item) => item.kind === "re_geometry_commit" || item.kind === "re_commit")
    .map((item) => ({ value: item.id, label: `${item.kind} · ${item.id}` })), "",
  "No reviewed commit to revert");
}

function scheduleReverseJobPolling() {
  if (RE.jobTimer) { clearTimeout(RE.jobTimer); RE.jobTimer = 0; }
  if (String(document.body?.dataset?.workspace || "") !== "reverse") return;
  if (!RE.jobs.some((job) => ["queued", "running"].includes(job.status))) return;
  RE.jobTimer = setTimeout(async () => {
    RE.jobTimer = 0;
    if (String(document.body?.dataset?.workspace || "") !== "reverse") return;
    try {
      const data = await api("/api/re/jobs");
      RE.jobs = Array.isArray(data.jobs) ? data.jobs : [];
      renderReverseFeatures();
      scheduleReverseJobPolling();
    } catch { /* a transient poll failure must not break the workbench */ }
  }, 700);
}

async function loadReverseProject(force = false) {
  if (!STATE) return;
  if (RE.loading) return;
  if (RE.loaded && !force) return;
  const session = AGENT.sessionId || currentSession();
  RE.loading = true;
  RE.error = "";
  renderReverseStatus();
  try {
    const [data, jobData, adapterData, proposalData, planData, comparisonData,
      commitData, mechanismData, schemaData, validationData] = await Promise.all([
        api("/api/re/project"),
        api("/api/re/jobs"),
        api("/api/re/vision/adapters"),
        api("/api/re/vision/proposals"),
        api("/api/re/geometry/plans"),
        api("/api/reconstruction/reports"),
        api("/api/re/commits"),
        api("/api/re/mechanisms"),
        api("/api/re/mechanism/schema"),
        api("/api/re/validation"),
      ]);
    if ((AGENT.sessionId || currentSession()) !== session) return;
    RE.project = data.project || null;
    RE.workflow = data.workflow || null;
    RE.evidence = data.evidence || null;
    RE.disagreements = data.disagreements || null;
    RE.canonical = data.canonical || null;
    RE.media = Array.isArray(data.media_ingests) ? data.media_ingests : [];
    RE.components = Array.isArray(data.components) ? data.components : [];
    RE.jobs = Array.isArray(jobData.jobs) ? jobData.jobs : [];
    RE.adapters = Array.isArray(adapterData.adapters) ? adapterData.adapters : [];
    RE.proposals = Array.isArray(proposalData.proposals) ? proposalData.proposals : [];
    RE.plans = Array.isArray(planData.plans) ? planData.plans : [];
    RE.comparisons = Array.isArray(comparisonData.reports) ? comparisonData.reports : [];
    RE.commits = Array.isArray(commitData.commits) ? commitData.commits : [];
    RE.mechanisms = Array.isArray(mechanismData.mechanisms) ? mechanismData.mechanisms : [];
    RE.mechanismSchema = schemaData || null;
    RE.validations = Array.isArray(validationData.reports) ? validationData.reports : [];
    RE.loaded = true;
    populateReverseProjectForm();
    scheduleReverseJobPolling();
  } catch (error) {
    RE.error = error.message;
    RE.loaded = false;
    toast(`reverse-engineering project failed: ${error.message}`, true);
  } finally {
    RE.loading = false;
    renderReverse();
  }
}

function reverseProjectFields() {
  return {
    title: $("#reverseProjectTitle")?.value || "Untitled reconstruction",
    subject_scope: $("#reverseProjectScope")?.value || "combined",
    physical_subject: $("#reversePhysicalSubject")?.value || "",
    goal: $("#reverseProjectGoal")?.value || "",
    stage: $("#reverseProjectStage")?.value || "project",
  };
}

async function createReverseProject() {
  if (RE.busy) return;
  if (RE.project) {
    toast("one reverse-engineering project is bound to this design session");
    return;
  }
  RE.busy = "creating project";
  renderReverse();
  try {
    const payload = await api("/api/re/projects", reverseProjectFields());
    toast(payload.created ? "reverse-engineering project created" : "project already exists");
  } catch (error) {
    toast(`cannot create project: ${error.message}`, true);
  } finally {
    RE.busy = "";
    await loadReverseProject(true);
  }
}

async function saveReverseProject() {
  if (RE.busy) return;
  const fields = reverseProjectFields();
  RE.busy = "saving project";
  renderReverse();
  try {
    if (RE.project?.id) {
      const patch = { ...fields };
      // Saving an implemented stage is an explicit human action; it never
      // auto-completes a later phase.
      if (RE_IMPLEMENTED_STAGES.has(patch.stage)) {
        patch.stage_status = { [patch.stage]: "in_progress" };
      }
      await api("/api/re/projects/update", { id: RE.project.id, patch });
      toast("project metadata saved");
    } else {
      const payload = await api("/api/re/projects", fields);
      toast(payload.created ? "reverse-engineering project created" : "project already exists");
    }
  } catch (error) {
    toast(`cannot save project: ${error.message}`, true);
  } finally {
    RE.busy = "";
    await loadReverseProject(true);
  }
}

function reverseAssetProvenance() {
  const select = $("#reverseAssetComponents");
  const components = [];
  if (select?.selectedOptions) {
    for (const option of select.selectedOptions) {
      if (option.value) components.push(option.value);
    }
  }
  return {
    source: $("#reverseAssetSource")?.value || "",
    units: $("#reverseAssetUnits")?.value || "unknown",
    coordinate_system: $("#reverseAssetCoordinateSystem")?.value || "unknown",
    components,
  };
}

async function ingestReverseAsset(file) {
  if (!file || RE.busy) return false;
  if (file.size > 2 * 1024 * 1024) {
    toast("evidence asset must be under 2 MB", true);
    return false;
  }
  const provenance = reverseAssetProvenance();
  const filename = String(file.name || "asset");
  RE.busy = `ingesting ${filename}`;
  renderReverse();
  try {
    const asset = await readFileAsDataUrl(file);
    const payload = await api("/api/re/assets", {
      filename,
      asset,
      source: provenance.source,
      units: provenance.units,
      coordinate_system: provenance.coordinate_system,
      components: provenance.components,
      reference: {
        title: filename.replace(/\.[^.]+$/, ""),
        view: "other",
        projection: "unknown",
        source: provenance.source,
        components: provenance.components,
      },
    });
    toast(`stored ${filename} as ${payload.metadata?.geometry_role || "evidence"}`);
    await loadReverseProject(true);
    return true;
  } catch (error) {
    toast(`asset ingestion failed: ${error.message}`, true);
    return false;
  } finally {
    RE.busy = "";
    renderReverse();
  }
}

async function ingestReverseMedia(file) {
  if (!file || RE.busy) return false;
  if (file.size > 2 * 1024 * 1024) {
    toast("media evidence must be under 2 MB", true);
    return false;
  }
  const filename = String(file.name || "media");
  const lower = filename.toLowerCase();
  const kind = file.type === "application/pdf" || lower.endsWith(".pdf")
    ? "pdf"
    : String(file.type || "").startsWith("video/") ? "video" : "image";
  RE.busy = `ingesting ${filename}`;
  renderReverse();
  try {
    const dataUrl = await readFileAsDataUrl(file);
    const payload = await api("/api/media/ingest", {
      filename,
      data_url: dataUrl,
      kind,
    });
    const provenance = payload.provenance || {};
    const frames = Number(provenance.frame_count || 0);
    toast(kind === "video"
      ? `stored ${filename} · ${frames} frame(s) extracted`
      : `stored ${filename} as ${kind} evidence`);
    await loadReverseProject(true);
    return true;
  } catch (error) {
    toast(`media ingestion failed: ${error.message}`, true);
    return false;
  } finally {
    RE.busy = "";
    renderReverse();
  }
}

async function saveReverseAssetMetadata(id, form) {
  if (!id || !form || RE.busy) return;
  RE.busy = "saving asset provenance";
  renderReverse();
  try {
    await api("/api/re/assets/update", {
      id,
      patch: {
        units: reverseFormValue(form, "units") || "unknown",
        coordinate_system: reverseFormValue(form, "coordinate_system") || "unknown",
        source: reverseFormValue(form, "source"),
      },
    });
    toast("asset provenance saved");
    await loadReverseProject(true);
  } catch (error) {
    toast(`cannot save asset provenance: ${error.message}`, true);
  } finally {
    RE.busy = "";
    renderReverse();
  }
}

async function correctReverseMeasurement(id, form) {
  if (!id || !form || RE.busy) return;
  const measurementId = reverseFormValue(form, "measurement_id") || id;
  const raw = reverseFormValue(form, "value");
  const value = Number(raw);
  if (raw && !Number.isFinite(value)) {
    toast("enter a finite corrected value", true);
    return;
  }
  const status = reverseFormValue(form, "status");
  const method = reverseFormValue(form, "method");
  const note = reverseFormValue(form, "note");
  const retire = Boolean(form.querySelector('[name="retire_value"]')?.checked);
  if (retire && !note) {
    toast("retiring an observation requires a documented reason", true);
    return;
  }
  if (!raw && !status && !method && !note && !retire) {
    toast("provide a corrected value, status, method or note", true);
    return;
  }
  RE.busy = "correcting measurement";
  renderReverse();
  try {
    const patch = {};
    if (retire) { patch.value = null; patch.status = "unknown"; }
    else if (raw) patch.value = value;
    if (method) patch.method = method;
    if (status && !retire) patch.status = status;
    if (note) patch.note = note;
    await api("/api/re/measurements/update", { id: measurementId, patch });
    toast("measurement correction saved — every disagreement stays inspectable");
    await loadReverseProject(true);
  } catch (error) {
    toast(`cannot correct measurement: ${error.message}`, true);
  } finally {
    RE.busy = "";
    renderReverse();
  }
}

async function runReverseAction(label, path, body = {}, options = {}) {
  if (RE.busy) return null;
  if (options.confirm && typeof confirm === "function"
      && !confirm(options.confirm)) return null;
  RE.busy = label;
  renderReverseStatus();
  try {
    const payload = typeof body === "function" ? body() : body;
    const data = await api(path, payload);
    if (options.canonical && !applyState(data)) {
      throw new Error("the revised design could not be applied locally");
    }
    toast(options.success || `${label} completed`);
    await loadReverseProject(true);
    if (options.canonical && typeof loadVersions === "function") loadVersions();
    return data;
  } catch (error) {
    toast(`${label} failed: ${error.message}`, true);
    return null;
  } finally {
    RE.busy = "";
    renderReverse();
  }
}

async function extractReverseFeatures() {
  const reference_id = reverseSelected("reverseFeatureReference");
  if (!reference_id) {
    toast("ingest a decodable reference before extracting features", true);
    return;
  }
  await runReverseAction("extracting features", "/api/re/features/extract",
    { reference_id }, { success: "deterministic feature report saved" });
}

async function proposeReverseVision() {
  const reference_id = reverseSelected("reverseFeatureReference");
  if (!reference_id) {
    toast("ingest a decodable reference before proposing annotations", true);
    return;
  }
  const adapter = reverseSelected("reverseVisionAdapter", "deterministic");
  await runReverseAction("proposing annotations", "/api/re/vision/propose",
    { reference_id, adapter }, {
      success: `${adapter} proposals saved as review-only evidence`,
    });
}

async function reviewReverseVision(form) {
  const reportId = String(form?.dataset?.reVisionReport || "");
  if (!reportId || !form || RE.busy) return;
  await runReverseAction("saving proposal review", "/api/re/vision/review", {
    id: reportId,
    patch: {
      decision: reverseFormValue(form, "decision") || "accept",
      label: reverseFormValue(form, "label"),
      reason: reverseFormValue(form, "reason"),
      reviewer: reverseFormValue(form, "reviewer") || "user",
      note: reverseFormValue(form, "note"),
    },
  }, { success: "proposal review recorded" });
}

async function startReverseJob(kind) {
  const reference_id = reverseSelected("reverseFeatureReference");
  if (!reference_id) {
    toast("select a decodable reference before starting a job", true);
    return;
  }
  const adapter = reverseSelected("reverseVisionAdapter", "deterministic");
  const payload = { reference_id };
  if (kind === "vision_proposal") payload.adapter = adapter;
  await runReverseAction(`starting ${kind} job`, "/api/re/jobs/start",
    { kind, payload }, { success: `${kind} job started` });
}

async function cancelReverseJob(id) {
  if (!id) return;
  await runReverseAction("cancelling job", "/api/re/jobs/cancel", { id },
    { success: "cancellation requested" });
}

async function alignReverseViews() {
  const views = reverseJsonInput("reverseAlignmentViews", "alignment views");
  if (!views.length) {
    toast("provide at least one alignment view", true);
    return;
  }
  await runReverseAction("aligning views", "/api/re/geometry/align", { views },
    { success: "explicit multi-view alignment recorded" });
}

async function compareReverseGeometry() {
  const reference_id = reverseSelected("reverseCompareReference");
  if (!reference_id) {
    toast("ingest a reference raster before comparing silhouettes", true);
    return;
  }
  const component = reverseSelected("reverseGeometryComponent", "case");
  await runReverseAction("comparing silhouettes", "/api/re/geometry/compare",
    { reference_id, component }, {
      success: "coarse silhouette diagnostic saved (not metrology)",
    });
}

async function planReverseGeometry() {
  const strategy = reverseSelected("reversePlanStrategy", "parametric");
  const alignment_id = reverseSelected("reversePlanAlignment");
  const measurement_ids = reverseSelectedValues("reversePlanMeasurements");
  const component = reverseSelected("reverseGeometryComponent", "case");
  await runReverseAction("building bounded plan", "/api/re/geometry/plan", {
    strategy, alignment_id: alignment_id || undefined,
    measurement_ids, component,
  }, { success: "bounded reconstruction plan saved for review" });
}

async function refineReverseGeometry() {
  const measurement_ids = reverseSelectedValues("reversePlanMeasurements");
  await runReverseAction("refining candidates", "/api/re/geometry/refine",
    { measurement_ids }, { success: "bounded refinement recorded" });
}

async function approveReversePlan() {
  const id = reverseSelected("reversePlanSelect", RE.selection.plan);
  if (!id) { toast("create a bounded plan before approving it", true); return; }
  const note = reverseInput("reversePlanNote");
  if (note.length < 8) {
    toast("a review note of at least 8 characters is required", true);
    return;
  }
  await runReverseAction("approving plan", "/api/re/geometry/approve", {
    id,
    patch: {
      reviewed: true,
      approved: true,
      reviewer: reverseInput("reversePlanReviewer", "user"),
      note,
    },
  }, { success: "plan approval stored with reviewer and note" });
}

async function applyReversePlan() {
  const id = reverseSelected("reversePlanSelect", RE.selection.plan);
  if (!id) { toast("select a bounded plan to apply", true); return; }
  const plan = (RE.plans || []).find((item) => item.id === id);
  if (!plan?.approved) {
    toast("the plan must be explicitly reviewed and approved first", true);
    return;
  }
  await runReverseAction("applying approved plan", "/api/re/geometry/apply", {
    id, reviewed: true, approved: true, label: "Reviewed RE geometry",
  }, {
    canonical: true,
    success: "approved bounded plan applied as a new revision",
    confirm: "Apply this reviewed bounded plan to the canonical design? This creates a new revision and can be rolled back.",
  });
}

async function buildReverseMechanism() {
  const components = reverseJsonInput("reverseMechanismComponents", "components");
  const relations = reverseJsonInput("reverseMechanismRelations", "constraints");
  await runReverseAction("building mechanism graph", "/api/re/mechanism/build",
    { components, relations }, {
      success: "declared mechanism graph saved with observed/hypothesised links",
    });
}

async function reviewReverseMechanism() {
  const id = reverseSelected("reverseMechanismGraph", RE.selection.mechanism);
  const target = reverseSelected("reverseMechanismTarget");
  if (!id || !target) {
    toast("select a graph and a component or constraint to review", true);
    return;
  }
  const type = reverseSelected("reverseMechanismTargetType", "component");
  const note = reverseInput("reverseMechanismNote");
  if (note.length < 8) {
    toast("a review note of at least 8 characters is required", true);
    return;
  }
  const decision = reverseSelected("reverseMechanismDecision", "accept");
  const update = {
    decision,
    note,
    reviewer: reverseInput("reverseMechanismReviewer", "user"),
  };
  if (type === "relation" && decision !== "reject") {
    update.observed = reverseChecked("reverseMechanismObserved");
  }
  const patch = { note: update.note, reviewer: update.reviewer };
  if (type === "relation") patch.relations = { [target]: update };
  else patch.components = { [target]: update };
  await runReverseAction("saving mechanism review", "/api/re/mechanism/review",
    { id, patch }, { success: "mechanism review recorded" });
}

async function runReverseValidation() {
  await runReverseAction("running validation", "/api/re/validation/run", {},
    { success: "validation report saved" });
}

async function reviewReverseValidation() {
  const id = reverseSelected("reverseValidationSelect", RE.selection.validation);
  if (!id) { toast("run validation before authorizing a commit", true); return; }
  const note = reverseInput("reverseAuthorizationNote");
  if (note.length < 12) {
    toast("an authorization note of at least 12 characters is required", true);
    return;
  }
  if (!reverseChecked("reverseValidationReviewed")
      || !reverseChecked("reverseValidationApproved")) {
    toast("both reviewed and approved must be checked explicitly", true);
    return;
  }
  await runReverseAction("authorizing final commit", "/api/re/validation/review", {
    id,
    patch: {
      reviewed: true,
      approved: true,
      reviewer: reverseInput("reverseValidationReviewer", "user"),
      note,
    },
  }, { success: "final commit authorization stored" });
}

async function commitReverseFinal() {
  const id = reverseSelected("reverseAuthorizationSelect", RE.selection.authorization);
  const plan_id = reverseSelected("reverseFinalPlanSelect");
  const note = reverseInput("reverseFinalNote");
  if (!id || !plan_id) {
    toast("a validation authorization and an approved plan are required", true);
    return;
  }
  if (note.length < 12) {
    toast("a final commit note of at least 12 characters is required", true);
    return;
  }
  if (!reverseChecked("reverseFinalReviewed") || !reverseChecked("reverseFinalApproved")) {
    toast("both reviewed and approved must be checked explicitly", true);
    return;
  }
  await runReverseAction("committing canonical design", "/api/re/commit/final", {
    id, plan_id, note, reviewed: true, approved: true, label: note,
  }, {
    canonical: true,
    success: "final reverse-engineering commit applied",
    confirm: "Commit this reviewed reconstruction to the canonical design? The pre-commit version is saved for rollback.",
  });
}

async function rollbackReverseCommit() {
  const id = reverseSelected("reverseCommitSelect");
  const note = reverseInput("reverseRollbackNote");
  if (!id) { toast("select a commit to roll back", true); return; }
  if (note.length < 8) {
    toast("a rollback note of at least 8 characters is required", true);
    return;
  }
  if (!reverseChecked("reverseRollbackApproved")) {
    toast("rollback approval must be checked explicitly", true);
    return;
  }
  await runReverseAction("rolling back commit", "/api/re/rollback", {
    id, note, approved: true,
  }, {
    canonical: true,
    success: "commit rolled back to its exact pre-commit version",
    confirm: "Roll this commit back to its saved pre-commit version? This creates a new undoable revision.",
  });
}

async function openReverseReference(id) {
  if (!id) return;
  setWorkspace("engineering");
  switchTab("references");
  if (!REFERENCE.loaded) await loadReferences(true);
  await openReference(id);
}

function exportReverseEvidence() {
  if (!RE.loaded || !RE.evidence) {
    toast("load the reverse-engineering project before exporting", true);
    return;
  }
  if (typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
    toast("this browser cannot download files", true);
    return;
  }
  const payload = {
    exported_at: new Date().toISOString(),
    session_id: RE.canonical?.design_session || AGENT.sessionId || currentSession(),
    project: RE.project,
    workflow: RE.workflow,
    evidence: RE.evidence,
    disagreements: RE.disagreements,
    canonical_binding: RE.canonical,
    note: "Evidence snapshot. The canonical spec was not mutated by this export.",
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], {
    type: "application/json",
  });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = `reverse-${slug(payload.session_id)}.json`;
  link.click();
  URL.revokeObjectURL(link.href);
  toast("evidence snapshot exported");
}

function referenceFormValues(form) {
  const values = {};
  for (const field of form.querySelectorAll("input[name], select[name], textarea[name]")) {
    if (field.multiple) {
      values[field.name] = [...field.querySelectorAll("option:checked")]
        .map((option) => option.value);
    } else values[field.name] = field.value;
  }
  if (form.querySelector('[data-reference-review-check]')) {
    values.reviewed = Boolean(form.querySelector('[data-reference-review-check]').checked);
  }
  return values;
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    if (typeof FileReader !== "function") { reject(new Error("this browser cannot read local files")); return; }
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("could not read that file"));
    reader.onload = () => resolve(String(reader.result || ""));
    reader.readAsDataURL(file);
  });
}

async function uploadReferenceFile(file, options = {}) {
  if (!file) return false;
  if (file.size > 3 * 1024 * 1024) { toast("reference must be under 3 MB", true); return false; }
  REFERENCE.busy = options.replaceId ? "replace" : "upload";
  try {
    const dataUrl = await readFileAsDataUrl(file);
    const filename = String(file.name || "reference");
    const title = filename.replace(/\.[^.]+$/, "");
    if (options.replaceId) {
      const question = `Replace the image on “${REFERENCE.items.find((item) => item.id === options.replaceId)?.title || "this reference"}”? The metadata, calibrations and measurements are kept.`;
      if (typeof confirm === "function" && !confirm(question)) return false;
      await api("/api/references/update", {
        id: options.replaceId, asset: dataUrl, filename,
      });
      REFERENCE.selected = options.replaceId;
      toast("reference image replaced");
    } else {
      const payload = await api("/api/references", {
        title,
        asset: dataUrl,
        filename,
        view: options.view || "perspective",
        projection: options.projection || "unknown",
        kind: options.kind || "image",
      });
      REFERENCE.selected = payload.reference?.id || "";
      toast("reference attached — type its view and projection");
      if (options.attach) {
        CHAT.attachments.push(dataUrl);
        renderAttachments();
      }
    }
    REFERENCE.loaded = false;
    await loadReferences(true);
    return true;
  } catch (error) {
    toast(`reference ${options.replaceId ? "replacement" : "upload"} failed: ${error.message}`, true);
    return false;
  } finally {
    REFERENCE.busy = "";
    REFERENCE.replaceTarget = "";
  }
}

async function uploadDesignReferenceFiles(files) {
  const list = [...(files || [])].slice(0, 4);
  if (!list.length) return;
  const replaceId = REFERENCE.replaceTarget || "";
  for (const file of list) {
    const uploaded = await uploadReferenceFile(file, { attach: !replaceId, replaceId });
    if (replaceId) break;
    if (!uploaded) break;
  }
  renderDesignReferences();
}

async function attachStoredReferenceToChat(id) {
  try {
    const response = await fetch(referenceAssetUrl(id), {
      headers: { "X-WatchCAD-Session": currentSession() },
    });
    if (!response.ok) return false;
    const blob = await response.blob();
    const dataUrl = await readFileAsDataUrl(blob);
    if (!CHAT.attachments.includes(dataUrl)) CHAT.attachments.push(dataUrl);
    renderAttachments();
    return true;
  } catch { return false; }
}

function componentOptions(selected, multiple = false) {
  const selectedIds = multiple
    ? new Set(Array.isArray(selected) ? selected.map(String) : [])
    : new Set(selected ? [String(selected)] : []);
  const choices = (TREE.components || []).map((component) => {
    const id = String(component.id || "");
    return `<option value="${esc(id)}"${selectedIds.has(id) ? " selected" : ""}>${esc(component.label || id)}</option>`;
  }).join("");
  if (multiple) {
    return choices || `<option value="" disabled>No components loaded</option>`;
  }
  return `<option value=""${selectedIds.has("") ? " selected" : ""}>Unassigned</option>${choices}`;
}

async function onReferenceSubmit(event) {
  const form = event.target.closest("[data-reference-form]");
  if (!form) return;
  event.preventDefault();
  const mode = form.dataset.referenceForm;
  const id = form.dataset.referenceId;
  const values = referenceFormValues(form);
  const reference = REFERENCE.detail;
  if (!id || !reference || reference.id !== id) return;
  if (REFERENCE.busy) return;
  try {
    if (mode === "meta") {
      REFERENCE.busy = "meta";
      const components = (Array.isArray(values.components) ? values.components : [])
        .map((item) => String(item).trim()).filter(Boolean);
      await api("/api/references/update", {
        id,
        patch: {
          title: values.title || "Untitled reference",
          view: values.view,
          projection: values.projection,
          kind: values.kind,
          components,
        },
      });
      toast("reference metadata saved");
    } else if (mode === "homography") {
      const parsePoint = (raw) => {
        const parts = String(raw ?? "").split(",").map((part) => Number(part.trim()));
        if (parts.length !== 2 || parts.some((part) => !Number.isFinite(part))) {
          throw new Error("each point must be two numbers: x,y");
        }
        return parts;
      };
      const planePoints = [0, 1, 2, 3].map((index) => parsePoint(values[`p${index}`]));
      const imagePoints = [0, 1, 2, 3].map((index) => parsePoint(values[`i${index}`]));
      REFERENCE.busy = "homography";
      await api("/api/calibrations/homography", {
        reference_id: id,
        plane_points: planePoints,
        image_points: imagePoints,
        confidence: Number(values.confidence || 0),
      });
      toast("four-point calibration recorded");
    } else if (mode === "calibrate") {
      const known = Number(values.known_length_mm);
      const pixels = Number(values.pixel_length);
      if (!(known > 0) || !(pixels > 0)) {
        toast("enter a positive known length and pixel span", true);
        return;
      }
      REFERENCE.busy = "calibrate";
      await api("/api/calibrations/scale", {
        reference_id: id,
        projection: reference.projection,
        view: reference.view,
        known_length_mm: known,
        pixel_length: pixels,
        known_uncertainty_mm: Number(values.known_uncertainty_mm || 0),
        pixel_uncertainty_px: Number(values.pixel_uncertainty_px || 0.5),
      });
      toast("calibration recorded");
    } else if (mode === "measure") {
      if (!String(values.target || "").trim()) { toast("a target field is required", true); return; }
      const raw = String(values.value ?? "").trim();
      const value = raw === "" ? null : Number(raw);
      if (value !== null && !Number.isFinite(value)) { toast("measurement value must be numeric", true); return; }
      const plusRaw = String(values.plus_minus_mm ?? "").trim();
      const plus = plusRaw === "" ? null : Math.abs(Number(plusRaw));
      if (plus !== null && !Number.isFinite(plus)) { toast("uncertainty must be numeric", true); return; }
      if (["image_extracted", "inferred"].includes(values.status) && plus === null) {
        toast("image-extracted and inferred evidence require an uncertainty interval", true);
        return;
      }
      const uncertainty = plus === null ? undefined : {
        lower_mm: -plus, upper_mm: plus, plus_minus_mm: plus, coverage: "declared",
      };
      const confidence = Number(values.confidence);
      if (!Number.isFinite(confidence) || confidence < 0 || confidence > 1) {
        toast("confidence must be between 0 and 1", true);
        return;
      }
      REFERENCE.busy = "measure";
      const result = await api("/api/measurements/manual", {
        target: String(values.target).trim(),
        value,
        status: values.status,
        reference_id: id,
        component: values.component || "",
        confidence,
        uncertainty,
        provenance: values.provenance ? { class: values.provenance } : undefined,
        note: values.note || "",
        method: "reference workbench entry",
      });
      const proposal = result.spec_proposal;
      toast(proposal?.requires_human_review
        ? `measurement recorded · ${proposal.eligible_for_spec_review ? "eligible for spec review" : "review-only"}`
        : "measurement recorded");
    }
    await refreshReference(id);
  } catch (error) {
    toast(`${mode} failed: ${error.message}`, true);
  } finally {
    REFERENCE.busy = "";
    renderReferenceDetail();
  }
}

async function compareReferenceToModel(id) {
  if (!id || REFERENCE.busy) return;
  const reference = REFERENCE.detail;
  REFERENCE.busy = "compare";
  REFERENCE.compare = null;
  REFERENCE.review = null;
  REFERENCE.reviewed = false;
  renderReferenceDetail();
  try {
    const calibration = (reference?.calibrations || []).slice(-1)[0];
    const data = await api("/api/reconstruction/compare", {
      reference_id: id,
      view: reference?.view || "",
      component: (reference?.components || [])[0] || "",
      calibration_id: calibration?.id || undefined,
    });
    REFERENCE.compare = data.report || null;
    toast("comparison complete — advisory diagnostic only");
  } catch (error) {
    toast(`comparison failed: ${error.message}`, true);
  } finally {
    REFERENCE.busy = "";
    renderReferenceDetail();
  }
}

async function buildReferenceReview(id, mode) {
  if (!id || REFERENCE.busy) return;
  const reference = REFERENCE.detail;
  if (!reference || reference.id !== id) return;
  const measurementIds = (reference.measurements || [])
    .map((item) => item.id).filter(Boolean);
  REFERENCE.busy = mode;
  REFERENCE.review = null;
  REFERENCE.reviewed = false;
  renderReferenceDetail();
  try {
    const body = { measurement_ids: measurementIds };
    if (mode === "refine") body.max_iterations = 2;
    const data = await api(`/api/reconstruction/${mode === "refine" ? "refine" : "proposal"}`, body);
    REFERENCE.review = data.proposal || data.refinement || data.report || null;
    toast(mode === "refine"
      ? "bounded refinement ready — review before applying"
      : "review-only proposal ready");
  } catch (error) {
    toast(`${mode} failed: ${error.message}`, true);
  } finally {
    REFERENCE.busy = "";
    renderReferenceDetail();
  }
}

async function commitReferenceReview(id) {
  const report = REFERENCE.review;
  if (!report || !REFERENCE.reviewed || REFERENCE.busy) return;
  if (report.id && id && report.id !== id) return;
  const question = "Commit this reviewed evidence diff? The design will get a new solved and verified revision; you can undo it from History.";
  if (typeof confirm === "function" && !confirm(question)) return;
  REFERENCE.busy = "commit";
  renderReferenceDetail();
  try {
    const data = await api("/api/reconstruction/commit", {
      proposal_id: report.id,
      reviewed: true,
      approved: true,
      label: "Reviewed reference reconstruction",
    });
    if (!applyState(data)) throw new Error("the committed state was not applied");
    REFERENCE.compare = null;
    REFERENCE.review = null;
    REFERENCE.reviewed = false;
    toast("reviewed reconstruction committed as a new revision");
    await refreshReference(id);
  } catch (error) {
    toast(`commit failed: ${error.message}`, true);
  } finally {
    REFERENCE.busy = "";
    renderReferenceDetail();
  }
}

async function deleteReferenceRecord(id) {
  if (!id) return;
  const question = "Delete this reference record? Stored calibrations and measurements remain in the session.";
  if (typeof confirm === "function" && !confirm(question)) return;
  try {
    await api("/api/references/delete", { id });
    REFERENCE.items = REFERENCE.items.filter((item) => item.id !== id);
    if (REFERENCE.selected === id) {
      REFERENCE.selected = REFERENCE.items[0]?.id || "";
      REFERENCE.detail = null;
      REFERENCE.compare = null;
      REFERENCE.review = null;
      REFERENCE.reviewed = false;
      REFERENCE.proposals = {};
    }
    toast("reference record deleted");
    if (REFERENCE.selected) await openReference(REFERENCE.selected);
    else renderReferences();
    renderDesignReferences();
  } catch (error) {
    toast(`delete failed: ${error.message}`, true);
  }
}

function onReferenceClick(event) {
  const open = event.target.closest("[data-reference-open]");
  if (open) { openReference(open.dataset.referenceOpen); return; }
  const remove = event.target.closest("[data-reference-delete]");
  if (remove) { deleteReferenceRecord(remove.dataset.referenceDelete); return; }
  const compare = event.target.closest("[data-reference-compare]");
  if (compare) { compareReferenceToModel(compare.dataset.referenceCompare); return; }
  const review = event.target.closest("[data-reference-review]");
  if (review) { buildReferenceReview(review.dataset.referenceId, review.dataset.referenceReview); return; }
  const commit = event.target.closest("[data-reference-commit]");
  if (commit) { commitReferenceReview(commit.dataset.referenceCommit); return; }
}

function formatVersionTime(stamp) {
  const value = Number(stamp);
  if (!Number.isFinite(value) || !value) return "—";
  try { return new Date(value * 1000).toLocaleString(); } catch { return String(value); }
}

function renderTimelineDock() {
  const holder = $("#timelineDock");
  if (!holder) return;
  const versions = (STATE?.session?.versions || WORKSPACE.versions || []).slice(-8).reverse();
  holder.innerHTML = versions.length
    ? versions.map((version) => `<div class="dock-row">
        <span><b>${esc(version.label || `Version ${version.index ?? ""}`)}</b>
          <small>${esc(version.kind || "change")} · ${esc(formatVersionTime(version.at))} · ${esc(String(version.checksum || "").slice(0, 10))}</small></span>
        <span class="dock-actions"><button class="btn small" data-tool="history">Review</button></span>
      </div>`).join("")
    : `<div class="empty-note">No saved versions yet. Create a snapshot from History.</div>`;
}

function comparisonRows() {
  const result = DESIGN.optimisation;
  if (!result) return [];
  const ids = [...WORKSPACE.compare];
  if (!ids.length && result.winner) ids.push(result.winner);
  if (!ids.length) ids.push("baseline");
  return ids.map((id) => id === "baseline"
    ? result.baseline : (result.candidates || []).find((item) => item.id === id)).filter(Boolean);
}

function renderComparisonDock() {
  const holder = $("#comparisonDock");
  if (!holder) return;
  const result = DESIGN.optimisation;
  if (!result) {
    holder.innerHTML = `<div class="empty-note">Run the optimiser to compare real solved candidates against the baseline.</div>`;
    return;
  }
  const axes = result.axes || [];
  const rows = comparisonRows();
  const body = rows.map((row) => `<tr>
      <td><b>${esc(row.label || "Baseline")}</b></td>
      ${axes.map((name) => `<td>${metric(row.objective_values?.[name])}</td>`).join("")}
      <td>${metric(row.metrics?.mass_g)} g</td>
      <td>${metric(row.verification?.fail ?? row.failing_checks, 0)}</td>
      <td>${row.feasible === false ? "constraint failure" : "constraints pass"}</td>
    </tr>`).join("");
  holder.innerHTML = `<table class="compare-table">
      <thead><tr><th>Design</th>${axes.map((name) =>
        `<th>${esc(optMeta(name, result).label || name)}</th>`).join("")}<th>Mass</th><th>Fails</th><th>Status</th></tr></thead>
      <tbody>${body}</tbody>
    </table>
    <div class="dock-row"><span>Preview and apply actions remain explicit.</span>
      <span class="dock-actions"><button class="btn small" data-tool="compare-candidates">Compare candidates</button></span></div>`;
}

function setDock(name, collapsed = WORKSPACE.dockCollapsed) {
  if (["verification", "timeline", "comparison"].includes(name)) WORKSPACE.dock = name;
  WORKSPACE.dockCollapsed = Boolean(collapsed);
  const dock = $("#bottomDock");
  if (dock) dock.classList.toggle("collapsed", WORKSPACE.dockCollapsed);
  $$("#dockTabs button").forEach((button) =>
    button.classList.toggle("active", button.dataset.dock === WORKSPACE.dock));
  for (const [key, id] of [["verification", "verificationDock"],
    ["timeline", "timelineDock"], ["comparison", "comparisonDock"]]) {
    const panel = $(`#${id}`);
    if (panel) panel.classList.toggle("active", key === WORKSPACE.dock);
  }
  try { window.localStorage?.setItem("watchcad.dock", WORKSPACE.dock); } catch { /* ignore */ }
  if (WORKSPACE.dockCollapsed) ensureViewerSize();
  requestRender();
}

function restoreDock() {
  let saved = "";
  try { saved = window.localStorage?.getItem("watchcad.dock") || ""; } catch { /* ignore */ }
  setDock(saved || "verification", false);
}

/* --------------------------------------------------------------- critic */
function componentLabel(value) {
  if (!value) return "Whole design";
  if (typeof value === "string") return value;
  return value.label || value.name || value.component || value.id || "Selected component";
}

function componentSelection(value) {
  if (!value) return null;
  if (typeof value === "string") return { name: value };
  const selection = {};
  for (const key of ["name", "role", "group", "component", "id"]) {
    if (value[key]) selection[key] = value[key];
  }
  return Object.keys(selection).length ? selection : null;
}

function componentQuery(detail) {
  if (!detail) return "";
  if (typeof detail === "string") return detail;
  return detail.name || detail.component || detail.id || "";
}

function componentById(id) {
  return TREE.components.find((component) => component.id === id) || null;
}

function componentForDetail(detail) {
  if (!detail) return null;
  const id = detail.id || detail.component;
  if (id) {
    const exact = componentById(id);
    if (exact) return exact;
  }
  const name = String(detail.name || detail.part || "").toLowerCase();
  if (!name) return null;
  return TREE.components.find((component) =>
    (component.parts || []).some((part) => String(part).toLowerCase() === name)
    || (component.aliases || []).some((alias) => String(alias).toLowerCase() === name)) || null;
}

function partsForComponent(component) {
  const names = new Set(Object.values(V.tree || {}).flat());
  const parts = Array.isArray(component?.parts) ? component.parts.slice() : [];
  return names.size ? parts.filter((name) => names.has(name)) : parts;
}

function setPartHighlight(names) {
  V.highlightParts = new Set(names || []);
  emitVisibilityState();
  requestRender();
}

async function setComponentFocus(detail) {
  CRITIC.focus = componentSelection(detail);
  const component = componentForDetail(detail);
  V.selectedComponent = component ? component.id : null;
  setPartHighlight(component ? partsForComponent(component) : []);
  renderFocusChip();
  renderComponentTree();
  renderInspector();
  if (!CRITIC.focus) {
    CRITIC.context = null;
    CRITIC.report = null;
    CRITIC.error = "";
    renderCritic();
    return;
  }
  await refreshCritic();
}

async function refreshCritic() {
  const query = componentQuery(CRITIC.focus);
  const suffix = query ? `?component=${encodeURIComponent(query)}` : "";
  CRITIC.loading = true;
  CRITIC.error = "";
  renderCritic();
  try {
    const [context, report] = await Promise.all([
      query ? api(`/api/component/context${suffix}`) : Promise.resolve(null),
      api(`/api/critic${suffix}`),
    ]);
    CRITIC.context = context;
    CRITIC.report = report;
  } catch (error) {
    CRITIC.error = error.message;
  } finally {
    CRITIC.loading = false;
    renderCritic();
    renderInspector();
  }
}

function renderFocusChip() {
  const chip = $("#focusChip");
  const assistant = $("#assistantFocus");
  const focus = CRITIC.focus;
  const label = componentLabel(focus);
  if (chip) {
    chip.hidden = !focus;
    const name = $("#focusName");
    if (name) name.textContent = label;
  }
  if (assistant) {
    assistant.hidden = !focus;
    const name = $("#assistantFocusName");
    if (name) name.textContent = label;
  }
}

function renderCritic() {
  const summary = $("#criticSummary");
  const focusBox = $("#criticFocus");
  const axesBox = $("#criticAxes");
  const notesBox = $("#criticNotes");
  if (!summary || !focusBox || !axesBox || !notesBox) return;

  if (CRITIC.loading && !CRITIC.report) {
    summary.innerHTML = `<div class="empty-note">Running the deterministic critic…</div>`;
    focusBox.innerHTML = "";
    axesBox.innerHTML = "";
    notesBox.innerHTML = "";
    return;
  }
  if (CRITIC.error) {
    summary.innerHTML = `<div class="critic-error">Critic unavailable: ${esc(CRITIC.error)}</div>`;
    focusBox.innerHTML = "";
    axesBox.innerHTML = "";
    notesBox.innerHTML = "";
    return;
  }
  const report = CRITIC.report;
  if (!report) {
    summary.innerHTML = `<div class="empty-note">Select a part in the 3-D viewer or open the
      Critic tab to run the deterministic five-axis report.</div>`;
    focusBox.innerHTML = "";
    axesBox.innerHTML = "";
    notesBox.innerHTML = "";
    return;
  }

  const overall = report.overall || {};
  summary.innerHTML = `<div class="critic-score">
      <div class="critic-number ${esc(overall.band || "")}">${esc(overall.score ?? "—")}</div>
      <div class="critic-score-copy">
        <b>${esc(overall.band || "unrated")}</b>
        <span>${esc(overall.summary || "")}</span>
        <small>${esc(overall.note || "")}</small>
      </div>
    </div>`;

  const context = CRITIC.context;
  if (context) {
    const fields = (context.fields || []).map((field) => {
      const unit = field.unit ? ` ${esc(field.unit)}` : "";
      const lock = field.locked ? `<span class="critic-lock">locked</span>` : "";
      return `<div class="component-field">
        <span class="cf-path">${esc(field.path)}</span>
        <b>${esc(field.value ?? "—")}${unit}</b>${lock}
      </div>`;
    }).join("") || `<div class="empty-note">This component has no independent writable field.</div>`;
    const checks = (context.checks || []).map((check) => {
      const verdict = check.passed === false ? "fail" : (check.verdict || "calculated");
      return `<div class="component-check ${esc(verdict)}">
        <span>${esc(check.title || check.id)}</span>
        <b>${esc(verdict)}</b>
      </div>`;
    }).join("");
    const parts = (context.parts || []).map((part) =>
      `<span class="chip">${esc(part.name)}${part.count > 1 ? ` ×${part.count}` : ""}</span>`).join("");
    const notes = (context.notes || []).map((note) =>
      `<div class="component-note">${esc(note)}</div>`).join("");
    focusBox.innerHTML = `<div class="component-head">
        <div>
          <span class="eyebrow">Selected component</span>
          <h3>${esc(context.component?.label || componentLabel(CRITIC.focus))}</h3>
        </div>
        <span class="prov">${context.writable ? "editable focus" : "read-only"}</span>
      </div>
      <p class="component-desc">${esc(context.component?.description || "")}</p>
      <div class="component-fields">${fields}</div>
      ${checks ? `<div class="component-checks">${checks}</div>` : ""}
      ${parts ? `<div class="component-parts">${parts}</div>` : ""}
      ${notes}`;
  } else {
    focusBox.innerHTML = `<div class="component-head">
        <div><span class="eyebrow">Selected component</span><h3>Whole design</h3></div>
      </div>
      <p class="component-desc">No component is selected, so conversational edits are
      allowed across the whole writable specification. Select a part in the 3-D viewer
      to scope the next edit to that component.</p>`;
  }

  axesBox.innerHTML = (report.axes || []).map((axis, axisIndex) => {
    const score = Number(axis.score || 0);
    const metrics = (axis.metrics || []).map((metric) => {
      const unit = metric.unit ? ` ${esc(metric.unit)}` : "";
      return `<div class="metric ${esc(metric.provenance || "calculated")}">
        <span>${esc(metric.label)}</span>
        <b>${esc(metric.value ?? "—")}${unit}</b>
        <em>${esc(metric.provenance || "calculated")}</em>
      </div>`;
    }).join("");
    const findings = (axis.findings || []).map((finding) => {
      const focus = finding.in_focus ? " in-focus" : "";
      const owner = finding.component ? `<span class="finding-owner">${esc(finding.component)}</span>` : "";
      return `<li class="finding ${esc(finding.kind || "note")}${focus}">
        <span>${esc(finding.text || "")}</span>
        <span class="finding-meta">${owner}<em>${esc(finding.confidence || "calculated")}</em></span>
      </li>`;
    }).join("");
    const fixes = (axis.fixes || []).map((fix, fixIndex) => {
      const current = fix.current === null || fix.current === undefined
        ? "" : ` <small>(now ${esc(fix.current)})</small>`;
      return `<button class="btn small critic-fix${fix.in_focus ? " in-focus" : ""}"
        data-critic-fix="${axisIndex}:${fixIndex}"
        title="${esc(fix.reason || "")}">
        ${esc(fix.label || `Set ${fix.path}`)}${current}
      </button>`;
    }).join("");
    return `<section class="critic-axis">
      <div class="axis-head">
        <div>
          <h4>${esc(axis.label || axis.id)}</h4>
          <span class="prov">${esc(axis.confidence || "calculated")}</span>
        </div>
        <div class="axis-score ${esc(axis.band || "")}"><b>${esc(axis.score)}</b><span>${esc(axis.band || "")}</span></div>
      </div>
      <div class="score-bar"><i style="width:${Math.max(0, Math.min(100, score))}%"></i></div>
      <p class="axis-summary">${esc(axis.summary || "")}</p>
      ${findings ? `<ul class="findings">${findings}</ul>` : ""}
      ${metrics ? `<details class="axis-metrics"><summary>Metrics (${(axis.metrics || []).length})</summary>${metrics}</details>` : ""}
      ${fixes ? `<div class="axis-fixes">${fixes}</div>` : ""}
    </section>`;
  }).join("");

  const notes = (report.notes || []).map((note) => `<li>${esc(note)}</li>`).join("");
  notesBox.innerHTML = `<h4>How to read this report</h4><ul>${notes}</ul>`;
}

async function applyCriticFix(axisIndex, fixIndex) {
  const axis = CRITIC.report?.axes?.[Number(axisIndex)];
  const fix = axis?.fixes?.[Number(fixIndex)];
  if (!fix) return;
  if (fix.confidence === "estimated") {
    toast(`applying estimated fix: ${fix.path} = ${fix.value}`);
  } else {
    toast(`applying calculated fix: ${fix.path} = ${fix.value}`);
  }
  await setField(fix.path, fix.value);
  await refreshCritic();
}

/* -------------------------------------------------------------- package */
function renderPackage() {
  const holder = $("#packageBody");
  const build = STATE && STATE.build;
  if (!build) {
    holder.innerHTML = `<div class="build-empty">
      <p>Build the production package from the current spec: <b>STEP-ready meshes</b> (STL,
      OBJ, glTF), drawings (SVG, DXF, PDF), BOM, assembly sheet, test plan, DFM report,
      verification report and a checksummed manifest.</p>
      <p>STEP is reported honestly: the zero-dependency kernel writes triangle meshes and
      <code>step_status.json</code> says why a B-rep file is not present.</p>
      <button class="btn primary" data-build="1">Build package</button>
    </div>`;
    return;
  }
  const summary = build.summary || {};
  const bad = (summary.fail || 0) > 0;
  const stats = `<div class="build-stats">
    <div><b>${(build.files || []).length}</b><span>files</span></div>
    <div><b>${(build.geometry?.parts || 0)}</b><span>parts</span></div>
    <div><b>${((build.geometry?.triangles || 0) / 1000).toFixed(0)}k</b><span>triangles</span></div>
  </div>`;
  const banner = `<div class="build-banner ${bad ? "bad" : ""}">
    ${bad ? `${summary.fail} verification failure(s) are recorded in the package.` : "Package generated with no failing checks."}
    ${build.reused ? " Existing build reused (same checksum)." : ""}
  </div>`;
  const step = build.manifest?.step || {};
  const stepNote = step.status === "unavailable"
    ? `<div class="step-note">STEP unavailable: ${esc(step.reason || "no B-rep backend")}. ${esc(step.consequence || "")}</div>`
    : "";

  const byDir = new Map();
  const sizes = new Map((build.manifest?.files || []).map((file) => [file.path, file.bytes]));
  for (const path of build.files || []) {
    const parts = path.split("/");
    const dir = parts.length > 1 ? parts[0] : "package";
    if (!byDir.has(dir)) byDir.set(dir, []);
    byDir.get(dir).push(path);
  }
  const groups = [...byDir.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([dir, files]) => {
    const rows = files.sort().map((path) => {
      const name = path.split("/").slice(1).join("/") || path;
      const bytes = sizes.get(path);
      const size = bytes > 1024 * 1024 ? `${(bytes / 1048576).toFixed(1)} MB`
        : bytes > 1024 ? `${(bytes / 1024).toFixed(0)} kB` : `${bytes || 0} B`;
      return `<div class="file-row">
        <a href="${esc(withSession(`/api/download/file?path=${encodeURIComponent(path)}`))}" download>${esc(name)}</a>
        <span>${size}</span></div>`;
    }).join("");
    return `<div class="file-group"><h3>${esc(dir)}</h3>${rows}</div>`;
  }).join("");

  holder.innerHTML = `${banner}${stats}
    <div style="display:flex;gap:6px;flex-wrap:wrap">
      <a class="btn primary" href="${esc(withSession("/api/download/zip"))}" download>Download package.zip</a>
      <button class="btn" data-build="1">Build again</button>
    </div>
    <div style="margin-top:9px;font:10px var(--mono);color:var(--dim);word-break:break-all">
      ${esc(build.root || "")}
    </div>
    ${stepNote}${groups}
    <div class="empty-note">Every file carries a sha256 in manifest.json.</div>`;
}

async function buildPackage() {
  setLoading(true, "building the package");
  try {
    const state = await api("/api/build", { per_part: true });
    applyState(state, { scene: false });
    switchTab("package");
    toast(`package built: ${(state.build?.files || []).length} files`);
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

/* ---------------------------------------------------------------- files */
function saveSpec() {
  if (!STATE) return;
  const blob = new Blob([JSON.stringify(STATE.spec, null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = `${slug(STATE.spec.data.meta.name)}.json`;
  link.click();
  URL.revokeObjectURL(link.href);
}

async function loadSpecFile(event) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  try {
    const text = await file.text();
    const parsed = JSON.parse(text);
    setLoading(true, "loading the spec");
    const state = await api("/api/spec", { spec: parsed });
    CHAT.prevSpec = null;
    CHAT.messages.push({ role: "assistant", lead: `Loaded ${file.name}. The spec and the mesh are in sync.` });
    applyState(state, { scene: true });
    renderChat();
    toast(`loaded ${file.name}`);
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
    event.target.value = "";
  }
}

async function resetSpec() {
  if (!confirm("Start a new spec? Unsaved changes in this session will be lost.")) return;
  setLoading(true, "resetting");
  try {
    const state = await api("/api/reset", { name: "Untitled" });
    CHAT.prevSpec = null;
    CHAT.messages.push({ role: "assistant", lead: "Fresh spec. What kind of watch are we making?" });
    applyState(state, { scene: true });
    renderChat();
    toast("new spec");
  } catch (error) {
    toast(error.message, true);
  } finally {
    setLoading(false);
  }
}

/* -------------------------------------------------------------- actions */
function panelPreference(side) {
  try {
    return window.localStorage?.getItem(`watchcad.panel.${side}`) || null;
  } catch {
    return null;
  }
}

function setPanelClosed(side, closed) {
  const panel = $(side === "left" ? "#leftPanel" : "#rightPanel");
  const rail = $(side === "left" ? "#railSpecs" : "#railCopilot");
  const layout = $("#layout");
  if (!panel || !layout) return;
  const clipped = Boolean(closed);
  panel.classList.toggle("panel-collapsed", clipped);
  panel.setAttribute?.("aria-hidden", String(clipped));
  if ("inert" in panel) panel.inert = clipped;
  if (rail) {
    // The rail stays visible in both states: it opens a closed sidebar and
    // closes an open one. Its position tracks the panel edge via CSS.
    rail.hidden = false;
    rail.dataset.state = clipped ? "closed" : "open";
    rail.setAttribute?.("aria-expanded", String(!clipped));
    rail.title = clipped
      ? `Show ${side === "left" ? "the specs" : "the AI agent"} sidebar`
      : `Hide ${side === "left" ? "the specs" : "the AI agent"} sidebar`;
  }
  layout.classList.toggle(`hide-${side}`, clipped);
  try {
    window.localStorage?.setItem(`watchcad.panel.${side}`, clipped ? "closed" : "open");
  } catch { /* private mode or a non-browser harness */ }
  ensureViewerSize();
  requestRender();
}

function restorePanels() {
  setPanelClosed("left", panelPreference("left") === "closed");
  setPanelClosed("right", panelPreference("right") === "closed");
}

function onGlobalKeydown(event) {
  if (!event || event.defaultPrevented) return;
  const editable = typeof event.target?.closest === "function"
    ? event.target.closest("input, textarea, select, [contenteditable='true']") : null;
  const key = String(event.key || "");
  const mod = Boolean(event.ctrlKey || event.metaKey);

  if (key === "Escape") {
    for (const id of ["movementModal", "historyModal", "compareModal"]) {
      if ($(`#${id}`)?.hidden === false) {
        hideModal(id);
        event.preventDefault();
        return;
      }
    }
    if (CHAT.settingsOpen) { toggleSettings(); event.preventDefault(); return; }
    if ($("#chatSidebar")?.hidden === false) { toggleChatHistory(); event.preventDefault(); return; }
    if (CRITIC.focus || V.selected !== null) {
      clearPartSelection();
      event.preventDefault();
    }
    return;
  }
  // Activate the focused viewport control explicitly.  Relying only on the
  // button's native Enter/Space default leaves keyboard users at the mercy of
  // automation engines that suppress default actions for synthetic keys.
  const viewButton = (key === "Enter" || key === " ")
    ? event.target?.closest?.("#viewportToolbar [data-view], #viewportToolbar [data-motion]") : null;
  if (viewButton && !viewButton.disabled) {
    event.preventDefault();
    viewButton.click();
    return;
  }
  if (editable) return;

  if (mod && key.toLowerCase() === "z") {
    event.preventDefault();
    if (event.shiftKey) redoTurn(); else undoTurn();
    return;
  }
  if (mod && key.toLowerCase() === "y") {
    event.preventDefault();
    redoTurn();
    return;
  }
  if (mod || event.altKey) return;

  if (key === "/") {
    event.preventDefault();
    const search = $("#componentSearch");
    setPanelClosed("left", false);
    search?.focus?.();
    return;
  }
  if (["1", "2", "3", "4", "5", "6"].includes(key)) {
    event.preventDefault();
    setWorkspace(WORKSPACES[Number(key) - 1]);
    return;
  }
  if (key.toLowerCase() === "n") {
    event.preventDefault();
    toggleNav();
    return;
  }
  if (key.toLowerCase() === "h") {
    event.preventDefault();
    openHistoryModal();
    return;
  }
  if (key === "+" || key === "=") {
    event.preventDefault();
    zoomBy(0.8);
    return;
  }
  if (key === "-" || key === "_") {
    event.preventDefault();
    zoomBy(1.25);
  }
}

function onGlobalClick(event) {
  if (!event?.target?.closest) return;
  // Scope this to buttons: <body> carries data-workspace, so a bare
  // [data-workspace] match would hijack every click in the document.
  const workspace = event.target.closest("button[data-workspace]");
  if (workspace) { setWorkspace(workspace.dataset.workspace); return; }

  if (event.target.closest("#btnAiToggle")) { toggleAiDrawer(); return; }
  if (event.target.closest("#btnAiClose")) { toggleAiDrawer(false); return; }

  const projection = event.target.closest("[data-projection]");
  if (projection) {
    setProjectionMode(projection.dataset.projection === "orthographic"
      ? "perspective" : "orthographic");
    return;
  }
  const wireframe = event.target.closest("[data-wireframe]");
  if (wireframe) { toggleWireframeMode(); return; }
  const motion = event.target.closest("[data-motion]");
  if (motion) { toggleMotionMode(); return; }
  if (event.target.closest("[data-fullscreen]")) { toggleFullscreen(); return; }
  if (event.target.closest("[data-screenshot]")) { screenshotView(); return; }

  const retryLibrary = event.target.closest("[data-library-retry]");
  if (retryLibrary) { LIBRARY.loaded = false; LIBRARY.error = ""; loadLibrary(true); return; }

  const createDesign = event.target.closest("[data-library-create]");
  if (createDesign) { createDesignFromStarter(createDesign.dataset.libraryCreate); return; }
  const briefDesign = event.target.closest("[data-library-brief]");
  if (briefDesign) {
    const starter = [...LIBRARY.starters, ...LIBRARY.benchmarks]
      .find((row) => row.id === briefDesign.dataset.libraryBrief);
    if (starter?.prompt) { setWorkspace("design"); toggleAiDrawer(true); sendChat(starter.prompt); }
    return;
  }
  const openDesign = event.target.closest("[data-library-open]");
  if (openDesign) { openDesignById(openDesign.dataset.libraryOpen); return; }
  const duplicateDesign = event.target.closest("[data-library-duplicate]");
  if (duplicateDesign) { duplicateDesignById(duplicateDesign.dataset.libraryDuplicate); return; }
  const renameDesign = event.target.closest("[data-library-rename]");
  if (renameDesign) { renameDesignById(renameDesign.dataset.libraryRename); return; }
  const exportDesign = event.target.closest("[data-library-export]");
  if (exportDesign) { exportDesignById(exportDesign.dataset.libraryExport); return; }
  const deleteDesign = event.target.closest("[data-library-delete]");
  if (deleteDesign) { deleteDesignById(deleteDesign.dataset.libraryDelete); return; }

  const designOpenReference = event.target.closest("[data-design-open-reference]");
  if (designOpenReference) {
    const id = designOpenReference.dataset.designOpenReference;
    setWorkspace("engineering");
    switchTab("references");
    ensureReferences();
    openReference(id);
    return;
  }
  const designReplaceReference = event.target.closest("[data-design-replace-reference]");
  if (designReplaceReference) {
    REFERENCE.replaceTarget = designReplaceReference.dataset.designReplaceReference;
    $("#designReference")?.click?.();
    return;
  }
  const designDeleteReference = event.target.closest("[data-design-delete-reference]");
  if (designDeleteReference) { deleteReferenceRecord(designDeleteReference.dataset.designDeleteReference); return; }

  const reReference = event.target.closest("[data-re-open-reference]");
  if (reReference) { openReverseReference(reReference.dataset.reOpenReference); return; }
  const reAssetSave = event.target.closest("[data-re-save-asset]");
  if (reAssetSave) { saveReverseAssetMetadata(reAssetSave.dataset.reSaveAsset, reAssetSave.closest("form")); return; }
  const reMeasurement = event.target.closest("[data-re-correct-measurement]");
  if (reMeasurement) {
    correctReverseMeasurement(reMeasurement.dataset.reCorrectMeasurement,
      reMeasurement.closest("form"));
    return;
  }
  const reVisionReview = event.target.closest("[data-re-vision-review]");
  if (reVisionReview) {
    reviewReverseVision(reVisionReview.closest("form"));
    return;
  }
  const reJobCancel = event.target.closest("[data-re-job-cancel]");
  if (reJobCancel) { cancelReverseJob(reJobCancel.dataset.reJobCancel); return; }

  const tool = event.target.closest("[data-tool]");
  if (tool) {
    const action = tool.dataset.tool;
    if (action === "history") openHistoryModal();
    else if (action === "movement-dialog") openMovementModal();
    else if (action === "compare-candidates") openCompareModal();
    else if (action === "optimise") runOptimisation();
    else if (action === "clear-preview") clearCandidatePreview();
    else if (action === "variations") generateVariations();
    else if (action === "add-reference") $("#designReference")?.click?.();
    return;
  }
  const engAction = event.target.closest("[data-engineering-action]");
  if (engAction) { runEngineeringAction(engAction.dataset.engineeringAction); return; }
  const assemblyPart = event.target.closest("[data-assembly-part]");
  if (assemblyPart) {
    ENGINEERING.selectedPart = assemblyPart.dataset.assemblyPart;
    selectPartByName(ENGINEERING.selectedPart);
    renderAssembly();
    return;
  }
  const highlight = event.target.closest("[data-engineering-highlight]");
  if (highlight) { highlightIssueParts(highlight.dataset.engineeringHighlight); return; }
  if (event.target.closest("[data-close-movement]")) { hideModal("movementModal"); return; }
  if (event.target.closest("[data-close-history]")) { hideModal("historyModal"); return; }
  if (event.target.closest("[data-close-compare]")) { hideModal("compareModal"); return; }
  const dockTab = event.target.closest("[data-dock]");
  if (dockTab) { setDock(dockTab.dataset.dock); return; }
  if (event.target.closest("[data-dock-toggle]")) {
    setDock(WORKSPACE.dock, !WORKSPACE.dockCollapsed);
    return;
  }

  const treeExpand = event.target.closest("[data-tree-expand]");
  if (treeExpand) {
    const id = treeExpand.dataset.treeExpand;
    if (TREE.expanded.has(id)) TREE.expanded.delete(id); else TREE.expanded.add(id);
    renderComponentTree();
    return;
  }
  const treeSelect = event.target.closest("[data-tree-select]");
  if (treeSelect) { selectComponent(treeSelect.dataset.treeSelect); return; }
  const treePart = event.target.closest("[data-tree-part]");
  if (treePart) { selectPartByName(treePart.dataset.treePart); return; }
  const treeVisibility = event.target.closest("[data-tree-visibility]");
  if (treeVisibility) {
    const component = componentById(treeVisibility.dataset.treeVisibility);
    const parts = partsForComponent(component);
    const hidden = parts.length && parts.every((part) => V.hiddenParts.has(part));
    setComponentVisibility(component, hidden);
    return;
  }
  const treePartVisibility = event.target.closest("[data-tree-part-visibility]");
  if (treePartVisibility) {
    const part = treePartVisibility.dataset.treePartVisibility;
    if (V.hiddenParts.has(part)) V.hiddenParts.delete(part); else V.hiddenParts.add(part);
    emitVisibilityState();
    renderComponentTree();
    requestRender();
    return;
  }
  const treeIsolate = event.target.closest("[data-tree-isolate]");
  if (treeIsolate) { isolateComponent(componentById(treeIsolate.dataset.treeIsolate)); return; }
  const treeLock = event.target.closest("[data-tree-lock]");
  if (treeLock) { toggleComponentLock(treeLock.dataset.treeLock); return; }

  const versionCompare = event.target.closest("[data-version-compare]");
  if (versionCompare) { selectVersion(versionCompare.dataset.versionCompare); return; }
  const versionRestore = event.target.closest("[data-version-restore]");
  if (versionRestore) { armVersionRestore(versionRestore.dataset.versionRestore); return; }
  const confirmRestore = event.target.closest("[data-confirm-restore]");
  if (confirmRestore) { restoreVersion(confirmRestore.dataset.confirmRestore); return; }
  if (event.target.closest("[data-cancel-restore]")) {
    WORKSPACE.restoreId = null;
    const confirm = $("#restoreConfirm");
    if (confirm) confirm.hidden = true;
    return;
  }
  const compareToggle = event.target.closest("[data-compare-toggle]");
  if (compareToggle) {
    const id = compareToggle.dataset.compareToggle;
    if (WORKSPACE.compare.has(id)) WORKSPACE.compare.delete(id); else WORKSPACE.compare.add(id);
    renderCandidateCompare();
    renderComparisonDock();
    return;
  }

  const dialSwatch = event.target.closest("[data-dial-color]");
  if (dialSwatch) { setField("dial.color", dialSwatch.dataset.dialColor); return; }
  const confirmCandidate = event.target.closest("[data-confirm-candidate]");
  if (confirmCandidate) { applyCandidate(confirmCandidate.dataset.confirmCandidate); return; }
  if (event.target.closest("[data-cancel-apply]")) {
    DESIGN.pendingApply = null;
    renderOptimisation();
    return;
  }
  if (event.target.closest("[data-clear-preview]")) { clearCandidatePreview(); return; }
  if (event.target.closest("[data-arm-rollback]")) { armCandidateRollback(); return; }
  if (event.target.closest("[data-cancel-rollback]")) {
    if (DESIGN.rollback) DESIGN.rollback.armed = false;
    renderOptimisation();
    return;
  }
  if (event.target.closest("[data-confirm-rollback]")) { confirmCandidateRollback(); return; }
  const candidate = event.target.closest("[data-apply-candidate]");
  if (candidate) { armCandidateApply(candidate.dataset.applyCandidate); return; }
  const previewCandidateButton = event.target.closest("[data-preview-candidate]");
  if (previewCandidateButton) {
    previewCandidate(previewCandidateButton.dataset.previewCandidate);
    return;
  }
  const inspected = event.target.closest("[data-select-candidate]")
    || event.target.closest("[data-inspect-candidate]");
  if (inspected) {
    DESIGN.selectedCandidate = inspected.dataset.selectCandidate
      || inspected.dataset.inspectCandidate;
    renderOptimisation();
    return;
  }
  const movement = event.target.closest("[data-movement]");
  if (movement) { loadMovementDetail(movement.dataset.movement); return; }
  const movementPropose = event.target.closest("[data-movement-propose]");
  if (movementPropose) { proposeMovement(); return; }
  const movementApply = event.target.closest("[data-movement-apply]");
  if (movementApply) { applyMovementProposal(movementApply.dataset.movementApply); return; }
  if (event.target.closest("[data-movement-cancel]")) {
    MOVEMENT.proposal = null;
    renderMovement();
    return;
  }
  const provider = event.target.closest("[data-provider]");
  if (provider) { selectProvider(provider.dataset.provider); return; }
  if (event.target.closest("[data-close-provider]")) { closeProviders(); return; }
  const clearPart = event.target.closest("[data-part-clear]");
  if (clearPart) { clearPartSelection(); return; }
  const focusClear = event.target.closest("[data-focus-clear]");
  if (focusClear) { clearPartSelection(); return; }
  const criticFix = event.target.closest("[data-critic-fix]");
  if (criticFix) {
    const [axisIndex, fixIndex] = String(criticFix.dataset.criticFix || "").split(":");
    applyCriticFix(axisIndex, fixIndex);
    return;
  }
  const panelToggle = event.target.closest("[data-panel-toggle]");
  if (panelToggle) {
    const side = panelToggle.dataset.panelToggle;
    const panel = $(side === "left" ? "#leftPanel" : "#rightPanel");
    if (panel) setPanelClosed(side, !panel.classList.contains("panel-collapsed"));
    return;
  }
  const closer = event.target.closest("[data-close]");
  if (closer) { setPanelClosed(closer.dataset.close, true); return; }
  const opener = event.target.closest("[data-open]");
  if (opener) { setPanelClosed(opener.dataset.open, false); return; }
  const tab = event.target.closest("[data-tab]");
  if (tab) { switchTab(tab.dataset.tab); return; }
  const zoom = event.target.closest("[data-zoom]");
  if (zoom) { zoomBy(zoom.dataset.zoom === "in" ? 0.8 : 1.25); return; }
  const view = event.target.closest("[data-view]");
  if (view) { setView(view.dataset.view); return; }
  const openConversationButton = event.target.closest("[data-open-conversation]");
  if (openConversationButton) {
    openConversation(openConversationButton.dataset.openConversation);
    return;
  }
  const renameConversationButton = event.target.closest("[data-rename-conversation]");
  if (renameConversationButton) {
    renameConversation(renameConversationButton.dataset.renameConversation);
    return;
  }
  const deleteConversationButton = event.target.closest("[data-delete-conversation]");
  if (deleteConversationButton) {
    deleteConversation(deleteConversationButton.dataset.deleteConversation);
    return;
  }
  const removeAttachment = event.target.closest("[data-remove-attachment]");
  if (removeAttachment) {
    CHAT.attachments.splice(Number(removeAttachment.dataset.removeAttachment), 1);
    renderAttachments();
    return;
  }
  const copyMessageButton = event.target.closest("[data-copy-msg]");
  if (copyMessageButton) { copyMessage(Number(copyMessageButton.dataset.copyMsg)); return; }
  const editMessageButton = event.target.closest("[data-edit-msg]");
  if (editMessageButton) { startEditMessage(Number(editMessageButton.dataset.editMsg)); return; }
  const regenerateMessageButton = event.target.closest("[data-regenerate-msg]");
  if (regenerateMessageButton) { regenerateChat(); return; }
  const deleteMessageButton = event.target.closest("[data-delete-msg]");
  if (deleteMessageButton) { deleteChatMessage(Number(deleteMessageButton.dataset.deleteMsg)); return; }
  const suggest = event.target.closest("[data-suggest]");
  if (suggest) { sendChat(suggest.dataset.suggest); return; }
  const undo = event.target.closest("[data-undo]");
  if (undo) { undoPrompt(); return; }
  const variant = event.target.closest("[data-variant]");
  if (variant) { applyVariant(variant.dataset.variant); return; }
  const approve = event.target.closest("[data-approve]");
  if (approve) { approveAgent(true); return; }
  const reject = event.target.closest("[data-reject]");
  if (reject) { approveAgent(false); return; }
  const historyClose = event.target.closest("[data-history-close]");
  if (historyClose) { const box = $("#agentHistory"); if (box) box.hidden = true; return; }
  const lock = event.target.closest("[data-lock]");
  if (lock) { toggleLock(lock.dataset.lock); return; }
  const filter = event.target.closest("[data-filter]");
  if (filter) { checkFilter = filter.dataset.filter; renderChecks(); return; }
  const fix = event.target.closest("[data-fix]");
  if (fix) { applyFix(fix.dataset.fix); return; }
  const message = event.target.closest("[data-message]");
  if (message) {
    const check = (STATE.checks || [])[Number(message.dataset.message)];
    if (check?.fix?.message) toast(check.fix.message);
    return;
  }
  const build = event.target.closest("[data-build]");
  if (build) { buildPackage(); return; }
  const group = event.target.closest("[data-group]");
  if (group) {
    const name = group.dataset.group;
    if (V.isolate && !V.isolate.has(name)) {
      V.isolate = null;
      V.hidden.delete(name);
    } else if (V.hidden.has(name)) {
      V.hidden.delete(name);
    } else {
      V.hidden.add(name);
    }
    renderGroupToggles(V.tree);
    keepSelectionVisible();
    updateLayerInfo();
    emitVisibilityState();
    requestRender();
  }
}

function switchTab(name) {
  activeTab = name;
  $$(".tabs button").forEach((button) =>
    button.classList.toggle("active", button.dataset.tab === name));
  $$(".tab-panel").forEach((panel) =>
    panel.classList.toggle("active", panel.id === `tab-${name}`));
  if (name === "critic" && !CRITIC.report && !CRITIC.loading) refreshCritic();
  if (name === "references") ensureReferences();
  if (name === "movement" && !MOVEMENT.catalog) loadMovementCatalog();
  if (ENGINEERING_VIEWS.includes(name)) {
    // Paint whatever is already cached, then refresh only the missing reports.
    renderEngineeringViews();
    loadEngineeringViews(name);
  }
}

/* --------------------------------------------------------------- viewer */
/* The Three.js module is a separate ES module.  app.js talks to it only
   through events, so the 2D renderer remains a complete fallback when WebGL
   or module support is missing. */
function viewerEvent(name, detail) {
  try {
    if (typeof CustomEvent === "function" && window?.dispatchEvent) {
      window.dispatchEvent(new CustomEvent(name, { detail }));
    }
  } catch { /* non-browser harness */ }
}

function emitVisibilityState() {
  viewerEvent("watchcad:visibility", {
    hidden: [...V.hidden],
    isolate: V.isolate ? [...V.isolate] : null,
    parts_hidden: [...V.hiddenParts],
    parts_isolate: V.isolateParts ? [...V.isolateParts] : null,
    highlight: [...V.highlightParts],
  });
}

function bindViewerBridge() {
  if (typeof window?.addEventListener !== "function") return;
  window.addEventListener("watchcad:select-part", (event) => {
    const detail = event.detail;
    if (!detail || !detail.name) {
      setComponentFocus(null);
      if (V.selected !== null) clearPartSelection();
      return;
    }
    setComponentFocus(detail);
    const index = (V.mesh?.ranges || []).findIndex((range) => range.name === detail.name);
    if (index >= 0) {
      V.selected = index;
      updatePartHud();
      updateViewerCursor();
      requestRender(false);
      return;
    }
    const hud = $("#partHud");
    const name = $("#partName");
    const meta = $("#partMeta");
    if (name) name.textContent = detail.name;
    if (meta) meta.textContent = `${detail.role || "part"} · ${detail.group || "Parts"}`;
    if (hud) hud.hidden = false;
  });
  window.addEventListener("watchcad:viewer-error", (event) => {
    const message = event.detail?.message;
    if (message) toast(`3D view unavailable: ${message}`, true);
    requestRender();
  });
  window.addEventListener("watchcad:viewer-model", (event) => {
    renderedRevision = Number(event.detail?.revision || 0) || renderedRevision;
    // A rebuilt GLB resets the module's local explode/visibility state, so
    // replay the app's authoritative viewer state.
    emitVisibilityState();
    viewerEvent("watchcad:explode", { value: V.explode });
    renderHeader();
  });
  window.addEventListener("watchcad:viewer-stale", (event) => {
    const detail = event.detail || {};
    setStatusText(`stale model ignored (revision ${detail.received || "?"})`);
  });
}

function setStatusText(text) {
  const node = $("#viewerInfo");
  if (node) node.textContent = text;
}

const V = {
  yaw: -1.10,
  pitch: 1.02,
  dist: 90,
  panX: 0,
  panY: 0,
  radius: 25,
  focus: [0, 0, 0],
  focusRadius: 25,
  explode: 0,
  layerGap: 2,
  isolate: null,
  isolateParts: null,
  tree: {},
  ready: false,
  hidden: new Set(),
  hiddenParts: new Set(),
  gearsAutoHidden: new Set(),
  highlightParts: new Set(),
  selectedComponent: null,
  selected: null,
  hover: null,
  hoverTimer: 0,
  dragging: null,
  lastX: 0,
  lastY: 0,
  downX: 0,
  downY: 0,
  moved: false,
  fast: false,
  canvas: null,
  ctx: null,
  mesh: null,
  projection: null,
  pending: false,
};

function setupViewer() {
  const canvas = $("#viewer");
  const ctx = canvas.getContext("2d");
  V.canvas = canvas;
  V.ctx = ctx;

  canvas.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 && event.button !== 1 && event.button !== 2) return;
    canvas.setPointerCapture(event.pointerId);
    V.dragging = event.button === 0 && !event.shiftKey ? "orbit" : "pan";
    V.lastX = event.clientX;
    V.lastY = event.clientY;
    V.downX = event.clientX;
    V.downY = event.clientY;
    V.moved = false;
    V.hover = null;
    updateViewerCursor();
    canvas.classList.add("dragging");
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!V.dragging) {
      scheduleHover(event.clientX, event.clientY);
      return;
    }
    const dx = event.clientX - V.lastX;
    const dy = event.clientY - V.lastY;
    if (Math.hypot(event.clientX - V.downX, event.clientY - V.downY) > 3) V.moved = true;
    V.lastX = event.clientX;
    V.lastY = event.clientY;
    if (V.dragging === "orbit") {
      V.yaw -= dx * 0.008;
      V.pitch = Math.max(-1.45, Math.min(1.553, V.pitch + dy * 0.008));
    } else {
      V.panX += dx;
      V.panY += dy;
    }
    requestRender(true);
  });
  const endDrag = (event, allowPick) => {
    if (!V.dragging) return;
    const wasOrbit = V.dragging === "orbit";
    const clicked = allowPick && wasOrbit && !V.moved && event.button === 0;
    V.dragging = null;
    canvas.classList.remove("dragging");
    if (canvas.hasPointerCapture?.(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
    updateViewerCursor();
    if (clicked) selectPartAt(event.clientX, event.clientY);
    else requestRender(false);
  };
  canvas.addEventListener("pointerup", (event) => endDrag(event, true));
  canvas.addEventListener("pointercancel", (event) => endDrag(event, false));
  canvas.addEventListener("pointerleave", () => {
    if (V.dragging) return;
    clearTimeout(V.hoverTimer);
    if (V.hover !== null) { V.hover = null; updateViewerCursor(); requestRender(); }
  });
  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    const rect = canvas.getBoundingClientRect();
    zoomAt(event.clientX - rect.left, event.clientY - rect.top,
      Math.exp(event.deltaY * 0.0012), rect);
  }, { passive: false });
  canvas.addEventListener("contextmenu", (event) => event.preventDefault());
  canvas.addEventListener("dblclick", () => setView("three"));
  window.addEventListener("resize", () => { ensureViewerSize(); requestRender(); });
  window.addEventListener("hashchange", setViewFromHash);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && V.selected !== null) clearPartSelection();
  });
  if (window.ResizeObserver) {
    new ResizeObserver(() => { ensureViewerSize(); requestRender(); }).observe(canvas.parentElement);
  }
}

function ensureViewerSize() {
  const canvas = V.canvas;
  if (!canvas) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.max(1, Math.floor(canvas.clientWidth * dpr));
  const h = Math.max(1, Math.floor(canvas.clientHeight * dpr));
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
}

function zoomAt(sx, sy, factor, rect) {
  rect = rect || V.canvas.getBoundingClientRect();
  const old = V.dist || 90;
  const radius = V.focusRadius || V.radius || 20;
  const min = Math.max(0.25, radius * 0.06);
  const max = Math.max(min * 20, radius * 40);
  const next = Math.max(min, Math.min(max, old * factor));
  const k = next / old;
  const offsetX = sx - (rect.width / 2 + V.panX);
  const offsetY = sy - (rect.height / 2 + V.panY);
  if (Number.isFinite(k) && k > 0 && k !== 1) {
    // Keep the model point under the cursor fixed while the distance changes.
    V.panX += offsetX * (1 - 1 / k);
    V.panY += offsetY * (1 - 1 / k);
  }
  V.dist = next;
  requestRender();
}

function zoomBy(factor) {
  viewerEvent("watchcad:zoom", { factor });
  if (!V.canvas) return;
  const rect = V.canvas.getBoundingClientRect();
  zoomAt(rect.width / 2, rect.height / 2, factor, rect);
}

function isVisible(group) {
  if (V.hidden.has(group)) return false;
  return !V.isolate || V.isolate.has(group);
}

function isRangeVisible(range) {
  if (!range || !isVisible(range.group)) return false;
  if (V.hiddenParts.has(range.name)) return false;
  if (V.isolateParts && !V.isolateParts.has(range.name)) return false;
  return true;
}

function visibleBounds() {
  const mesh = V.mesh;
  if (!mesh) return null;
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  let any = false;
  for (const range of mesh.ranges) {
    if (!isRangeVisible(range) || !range.box) continue;
    const box = range.box;
    const shift = (mesh.bandZ[range.band] - mesh.midBand) * V.explode * mesh.layerGap;
    min[0] = Math.min(min[0], box[0]); max[0] = Math.max(max[0], box[1]);
    min[1] = Math.min(min[1], box[2]); max[1] = Math.max(max[1], box[3]);
    min[2] = Math.min(min[2], box[4] + shift); max[2] = Math.max(max[2], box[5] + shift);
    any = true;
  }
  return any ? { min, max } : null;
}

function fitView() {
  const bounds = visibleBounds();
  if (!bounds) return;
  V.focus = [0, 1, 2].map((i) => (bounds.min[i] + bounds.max[i]) / 2);
  const size = [0, 1, 2].map((i) => Math.max(0.5, bounds.max[i] - bounds.min[i]));
  V.focusRadius = Math.max(2, Math.hypot(size[0], size[1], size[2]) / 2);
  V.dist = V.focusRadius * 3.2;
  V.panX = 0;
  V.panY = 0;
}

function setExplodeValue(percent, fit = true) {
  const value = Math.max(0, Math.min(250, Number(percent) || 0));
  V.explode = value / 100;
  const input = $("#explode");
  const rounded = Math.round(value);
  if (input && Number(input.value) !== rounded) input.value = String(rounded);
  const label = $("#explodeValue");
  if (label) label.textContent = `${rounded}%`;
  if (fit) fitView();
  updateLayerInfo();
  viewerEvent("watchcad:explode", { value: V.explode });
  requestRender();
}

function updateLayerInfo() {
  const mesh = V.mesh;
  const info = $("#layerInfo");
  if (!mesh || !info) return;
  const bands = new Set();
  let parts = 0;
  for (const range of mesh.ranges) {
    if (!isRangeVisible(range)) continue;
    bands.add(range.band);
    parts += 1;
  }
  info.textContent = `${bands.size}/${mesh.bandCount} layers · ${parts} parts`;
}

function requestRender(fast = false) {
  if (fast) V.fast = true;
  if (V.pending) return;
  V.pending = true;
  requestAnimationFrame(() => {
    V.pending = false;
    render3d();
  });
}

async function loadScene(initial = false) {
  const token = ++sceneToken;
  const signature = sceneSignature(STATE);
  const requestedRevision = appliedRevision || Number(STATE?.revision || 0);
  try {
    if (initial) setLoading(true, "loading the mesh");
    const payload = await api(revisionedUrl("/api/scene", requestedRevision));
    if (token !== sceneToken) return;
    const received = Number(payload.revision || responseRevision(payload) || 0);
    if (requestedRevision && received && received !== requestedRevision) return;
    lastSceneSig = signature;
    pendingSceneSig = signature;
    prepareMesh(payload);
    renderGroupToggles(payload.tree || {});
    viewerEvent("watchcad:scene-changed", {
      session: String(payload.session_id || currentSession()),
      revision: received || requestedRevision,
      checksum: String(payload.checksum || sceneSignature(STATE) || ""),
      modification_id: String(payload.modification_id
        || responseHeader(payload, "X-Modification-ID")
        || STATE?.modification_id || ""),
      preview: Boolean(payload.preview),
      preview_id: String(payload.preview_id || ""),
    });
    requestRender();
  } catch (error) {
    if (token === sceneToken) pendingSceneSig = "";
    toast(`mesh load failed: ${error.message}`, true);
  } finally {
    if (initial) setLoading(false);
  }
}

function sceneSignature(state) {
  if (!state) return "";
  return `${state.spec?.data?.derived?.checksum || ""}|${state.scene?.triangles || 0}`;
}

function scheduleScene() {
  const signature = sceneSignature(STATE);
  if (signature === pendingSceneSig) return;
  pendingSceneSig = signature;
  clearTimeout(sceneTimer);
  sceneTimer = setTimeout(() => loadScene(false), 260);
}

function prepareMesh(payload) {
  const bounds = payload.bounds || {};
  const min = bounds.min || [0, 0, 0];
  const max = bounds.max || [0, 0, 0];
  const center = [0, 1, 2].map((i) => ((min[i] || 0) + (max[i] || 0)) / 2);
  const size = [0, 1, 2].map((i) => (max[i] || 0) - (min[i] || 0));
  V.radius = Math.max(...size) / 2 || 20;
  V.tree = payload.tree || {};
  const previousSelection = V.selected !== null && V.mesh?.ranges?.[V.selected]?.name;

  const groupOf = {};
  for (const [group, names] of Object.entries(V.tree)) {
    for (const name of names) groupOf[name] = group;
  }
  const roleGroup = {
    case: "Case", dial: "Dial", hand: "Hands", movement: "Movement",
    complication: "Complications", crystal: "Crystal", gasket: "Case",
  };

  const valid = (payload.parts || []).filter((part) =>
    (part.verts || []).length >= 9 && (part.faces || []).length >= 3);
  const partZ = valid.map((part) => {
    const box = part.bounds;
    if (box && box.min && box.max) return (box.min[2] + box.max[2]) / 2 - center[2];
    let low = Infinity, high = -Infinity;
    for (let i = 2; i < part.verts.length; i += 3) {
      low = Math.min(low, part.verts[i]);
      high = Math.max(high, part.verts[i]);
    }
    return ((low + high) / 2 - center[2]) || 0;
  });

  // Cluster part centres into horizontal layers. Each layer moves as one rigid band.
  const unique = [...new Set(partZ.map((z) => Math.round(z * 1000) / 1000))].sort((a, b) => a - b);
  const bands = [];
  for (const z of unique) {
    const last = bands[bands.length - 1];
    if (last && Math.abs(z - last.center) <= 0.08) {
      last.sum += z; last.n += 1; last.center = last.sum / last.n;
    } else {
      bands.push({ center: z, sum: z, n: 1 });
    }
  }
  const bandIndexFor = (z) => {
    let best = 0, distance = Infinity;
    bands.forEach((band, index) => {
      const delta = Math.abs(band.center - z);
      if (delta < distance) { distance = delta; best = index; }
    });
    return best;
  };
  const bandZ = new Float32Array(bands.map((band) => band.center));
  const midBand = bands.length ? (bands[0].center + bands[bands.length - 1].center) / 2 : 0;

  const positions = [];
  const indices = [];
  const vertBandList = [];
  const triBandList = [];
  const triRangeList = [];
  const ranges = [];
  let vertexBase = 0;
  let triangleBase = 0;

  for (let p = 0; p < valid.length; p += 1) {
    const part = valid[p];
    const verts = part.verts;
    const faces = part.faces;
    const group = groupOf[part.name] || roleGroup[part.role] || "Other";
    const band = bandIndexFor(partZ[p]);
    const rangeIndex = ranges.length;
    const start = triangleBase;
    let xmin = Infinity, xmax = -Infinity;
    let ymin = Infinity, ymax = -Infinity;
    let zmin = Infinity, zmax = -Infinity;
    for (let i = 0; i < verts.length; i += 3) {
      const x = verts[i] - center[0];
      const y = verts[i + 1] - center[1];
      const z = verts[i + 2] - center[2];
      positions.push(x, y, z);
      vertBandList.push(band);
      xmin = Math.min(xmin, x); xmax = Math.max(xmax, x);
      ymin = Math.min(ymin, y); ymax = Math.max(ymax, y);
      zmin = Math.min(zmin, z); zmax = Math.max(zmax, z);
    }
    const base = vertexBase / 3;
    for (const index of faces) indices.push(index + base);
    const count = faces.length / 3;
    for (let t = 0; t < count; t += 1) {
      triBandList.push(band);
      triRangeList.push(rangeIndex);
    }
    triangleBase += count;
    vertexBase += verts.length;
    ranges.push({
      index: rangeIndex, start, count, group, name: part.name, role: part.role, band,
      box: [xmin, xmax, ymin, ymax, zmin, zmax],
    });
  }

  const pos = new Float32Array(positions);
  const tris = new Uint32Array(indices);
  const triangles = tris.length / 3;
  const colors = new Array(triangles);
  const hoverColors = new Array(triangles);
  const selectedColors = new Array(triangles);
  const highlightColors = new Array(triangles);
  const alphas = new Float32Array(triangles);
  const centroids = new Float32Array(triangles * 3);
  const normals = new Float32Array(triangles * 3);
  const depths = new Float32Array(triangles);
  const lightA = normalize([0.45, -0.62, 0.86]);
  const lightB = normalize([-0.6, 0.55, 0.35]);

  for (const range of ranges) {
    const base = hexColor(partColor(payload, range.name));
    for (let t = range.start; t < range.start + range.count; t += 1) {
      const i0 = tris[t * 3] * 3;
      const i1 = tris[t * 3 + 1] * 3;
      const i2 = tris[t * 3 + 2] * 3;
      const ax = pos[i0], ay = pos[i0 + 1], az = pos[i0 + 2];
      const bx = pos[i1], by = pos[i1 + 1], bz = pos[i1 + 2];
      const cx = pos[i2], cy = pos[i2 + 1], cz = pos[i2 + 2];
      let nx = (by - ay) * (cz - az) - (bz - az) * (cy - ay);
      let ny = (bz - az) * (cx - ax) - (bx - ax) * (cz - az);
      let nz = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
      const length = Math.hypot(nx, ny, nz) || 1;
      nx /= length; ny /= length; nz /= length;
      normals[t * 3] = nx; normals[t * 3 + 1] = ny; normals[t * 3 + 2] = nz;
      centroids[t * 3] = (ax + bx + cx) / 3;
      centroids[t * 3 + 1] = (ay + by + cy) / 3;
      centroids[t * 3 + 2] = (az + bz + cz) / 3;
      const lamA = Math.abs(nx * lightA[0] + ny * lightA[1] + nz * lightA[2]);
      const lamB = Math.abs(nx * lightB[0] + ny * lightB[1] + nz * lightB[2]);
      let shade = 0.30 + 0.62 * lamA + 0.18 * lamB;
      shade = Math.max(0.22, Math.min(1.18, shade));
      const rgb = base.map((channel, index) => {
        let value = channel * shade;
        if (index === 2) value = Math.min(255, value + 6);
        return Math.max(0, Math.min(255, Math.round(value)));
      });
      colors[t] = `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`;
      hoverColors[t] = tintRgb(rgb, [232, 184, 94], 0.22);
      highlightColors[t] = tintRgb(rgb, [185, 210, 240], 0.30);
      selectedColors[t] = tintRgb(rgb, [240, 192, 106], 0.46);
      alphas[t] = 1;
    }
  }

  const bandCount = Math.max(1, bands.length);
  const layerGap = Math.min(6, Math.max(0.8, (V.radius * 1.8) / Math.max(1, bandCount - 1)));
  V.mesh = {
    pos, tris, triangles, ranges, colors, hoverColors, selectedColors, highlightColors, alphas,
    centroids, normals, depths,
    vertBand: new Uint16Array(vertBandList), triBand: new Uint16Array(triBandList),
    triRange: new Uint16Array(triRangeList),
    bandZ, midBand, bandCount, layerGap,
    partCount: ranges.length, mass: payload.mass_g || 0,
  };
  const restored = previousSelection
    ? ranges.findIndex((range) => range.name === previousSelection)
    : -1;
  V.selected = restored >= 0 ? restored : null;
  V.hover = null;
  V.projection = null;
  updatePartHud();
  const info = $("#viewerInfo");
  if (info) {
    info.textContent = `${ranges.length} parts · ${triangles.toLocaleString()} triangles · ${fmt(payload.mass_g, 1)} g · ${bandCount} layers · 1 unit = 1 mm`;
  }
  if (!V.ready) {
    V.ready = true;
    fitView();
  }
  setExplodeValue(Math.round(V.explode * 100), false);
  updateLayerInfo();
}

function partColor(payload, name) {
  const part = (payload.parts || []).find((item) => item.name === name);
  return part?.color || "#b9c2cc";
}

function renderGroupToggles(tree) {
  const holder = $("#groupToggles");
  const groups = Object.keys(tree || {});
  if (!groups.length) { holder.innerHTML = ""; return; }
  holder.innerHTML = groups.map((group) => {
    const hidden = V.hidden.has(group);
    const excluded = V.isolate && !V.isolate.has(group);
    const state = hidden ? "off" : excluded ? "dim" : "";
    return `<button data-group="${esc(group)}" class="${state}"
      title="${excluded ? "hidden by the current view" : hidden ? "hidden" : "visible"}">${esc(group)}</button>`;
  }).join("");
}

function setViewFromHash() {
  if (!window.location) return;
  const name = String(window.location.hash || "").replace("#", "").toLowerCase();
  if (["three", "dial", "crown", "gears", "layers",
    "front", "rear", "left", "right", "top", "bottom", "section", "exploded"].includes(name)) setView(name);
}

function setView(name) {
  V.isolate = null;
  // The automatic rotor is the outermost caseback layer and hides most of the
  // gear train.  Stand it aside only for the dedicated movement view, and put
  // back exactly what that view removed when switching away.
  if (V.gearsAutoHidden?.size) {
    for (const part of V.gearsAutoHidden) V.hiddenParts.delete(part);
    V.gearsAutoHidden.clear();
  }
  if (name === "dial" || name === "front") {
    V.yaw = -Math.PI / 2; V.pitch = 1.535;
  } else if (name === "rear") {
    V.yaw = -Math.PI / 2; V.pitch = -1.45;
  } else if (name === "left") {
    V.yaw = Math.PI; V.pitch = 0.001;
  } else if (name === "right") {
    V.yaw = 0; V.pitch = 0.001;
  } else if (name === "top") {
    V.yaw = Math.PI / 2; V.pitch = 0.001;
  } else if (name === "bottom") {
    V.yaw = -Math.PI / 2; V.pitch = 0.001;
  } else if (name === "crown") {
    V.yaw = 0; V.pitch = 0.16;
  } else if (name === "gears") {
    V.isolate = new Set(["Movement", "Complications"]);
    for (const part of (V.mesh?.ranges || []).map((range) => range.name)) {
      if (part === "rotor" || part === "rotor_hub") {
        if (!V.hiddenParts.has(part)) V.gearsAutoHidden.add(part);
        V.hiddenParts.add(part);
      }
    }
    // Look at the caseback side of the movement: the mainplate is now the
    // dial-side foundation, so a view from below is what actually exposes the
    // wheel train and the bridges that carry it.
    V.yaw = -0.95;
    V.pitch = -1.08;
    setExplodeValue(Math.max(V.explode * 100, 85), false);
  } else if (name === "layers") {
    V.yaw = -Math.PI / 2;
    V.pitch = 0.10;
    setExplodeValue(100, false);
  } else if (name === "section") {
    V.yaw = -Math.PI / 2;
    V.pitch = 0.02;
  } else if (name === "exploded") {
    V.yaw = -1.10;
    V.pitch = 0.32;
    setExplodeValue(100, false);
  } else if (name === "reset") {
    // Fit only: keep the current orientation.
  } else {
    V.yaw = -1.10; V.pitch = 1.02;
  }
  fitView();
  renderGroupToggles(V.tree);
  keepSelectionVisible();
  updateLayerInfo();
  viewerEvent("watchcad:view", { name });
  if (["front", "rear", "section", "exploded"].includes(name)) {
    // Assembly reports keep the descriptor under `assembly`; older cached
    // reports may expose the manifest array at the top level.
    const views = (INTEL.assembly?.assembly?.views || INTEL.assembly?.views || []);
    const manifest = views.find((view) => view.id === name) || { id: name };
    viewerEvent("watchcad:assembly-view", { view: manifest });
  }
  emitVisibilityState();
  viewerEvent("watchcad:explode", { value: V.explode });
  requestRender();
}

function render3d() {
  const mesh = V.mesh;
  const canvas = V.canvas;
  const ctx = V.ctx;
  if (!mesh || !canvas || !ctx) return;
  // The Three.js module owns the visible canvas when WebGL is active; skip the
  // software raster pass so both renderers do not compete for the CPU.
  if (document.body?.classList?.contains("webgl3d")) { V.ready = true; return; }
  ensureViewerSize();
  const dpr = canvas.width / Math.max(1, canvas.clientWidth);
  const width = canvas.width / dpr;
  const height = canvas.height / dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const cp = Math.cos(V.pitch);
  const sp = Math.sin(V.pitch);
  const cy = Math.cos(V.yaw);
  const sy = Math.sin(V.yaw);
  const cam = [V.dist * cp * cy, V.dist * cp * sy, V.dist * sp];
  const forward = normalize([-cam[0], -cam[1], -cam[2]]);
  let right = [-sy, cy, 0];
  right = normalize(right);
  const up = normalize([
    right[1] * forward[2] - right[2] * forward[1],
    right[2] * forward[0] - right[0] * forward[2],
    right[0] * forward[1] - right[1] * forward[0],
  ]);
  // screen-up must follow the camera, not the world Z at steep pitch
  const screenUp = [-up[0], -up[1], -up[2]];
  const focus = V.focus || [0, 0, 0];
  const bandShift = new Float32Array(mesh.bandCount);
  for (let i = 0; i < mesh.bandCount; i += 1) {
    bandShift[i] = (mesh.bandZ[i] - mesh.midBand) * V.explode * mesh.layerGap;
  }

  const focal = Math.min(width, height) * 1.22;
  const cx = width / 2 + V.panX;
  const cyScreen = height / 2 + V.panY;
  const pos = mesh.pos;
  const vertexCount = pos.length / 3;
  const screen = new Float32Array(vertexCount * 2);
  const vertexDepth = new Float32Array(vertexCount);

  for (let v = 0; v < vertexCount; v += 1) {
    const x = pos[v * 3] - focus[0];
    const y = pos[v * 3 + 1] - focus[1];
    const z = pos[v * 3 + 2] - focus[2] + bandShift[mesh.vertBand[v]];
    const px = x - cam[0], py = y - cam[1], pz = z - cam[2];
    const depth = px * forward[0] + py * forward[1] + pz * forward[2];
    const rx = px * right[0] + py * right[1] + pz * right[2];
    const uy = px * screenUp[0] + py * screenUp[1] + pz * screenUp[2];
    const safe = Math.max(0.15, depth);
    screen[v * 2] = cx + rx * focal / safe;
    screen[v * 2 + 1] = cyScreen + uy * focal / safe;
    vertexDepth[v] = depth;
  }
  V.projection = { screen, vertexDepth, width, height, bandShift, cam, focus };

  const order = [];
  const tris = mesh.tris;
  const normal = mesh.normals;
  for (const range of mesh.ranges) {
    if (!isRangeVisible(range)) continue;
    const shift = bandShift[range.band];
    for (let t = range.start; t < range.start + range.count; t += 1) {
      // backface cull: outward normal must point toward the camera
      const nx = normal[t * 3], ny = normal[t * 3 + 1], nz = normal[t * 3 + 2];
      const dx = cam[0] - (mesh.centroids[t * 3] - focus[0]);
      const dy = cam[1] - (mesh.centroids[t * 3 + 1] - focus[1]);
      const dz = cam[2] - (mesh.centroids[t * 3 + 2] - focus[2] + shift);
      if (nx * dx + ny * dy + nz * dz <= 0.0 && mesh.alphas[t] === 1) continue;
      const i0 = tris[t * 3], i1 = tris[t * 3 + 1], i2 = tris[t * 3 + 2];
      mesh.depths[t] = (vertexDepth[i0] + vertexDepth[i1] + vertexDepth[i2]) / 3;
      order.push(t);
    }
  }
  order.sort((a, b) => mesh.depths[b] - mesh.depths[a]);

  let alpha = 1;
  ctx.globalAlpha = 1;
  ctx.lineJoin = "round";
  for (const t of order) {
    const a = mesh.alphas[t];
    if (a !== alpha) { ctx.globalAlpha = a; alpha = a; }
    const i0 = tris[t * 3] * 2, i1 = tris[t * 3 + 1] * 2, i2 = tris[t * 3 + 2] * 2;
    if (vertexDepth[tris[t * 3]] <= 0.2 || vertexDepth[tris[t * 3 + 1]] <= 0.2
      || vertexDepth[tris[t * 3 + 2]] <= 0.2) continue;
    ctx.beginPath();
    ctx.moveTo(screen[i0], screen[i0 + 1]);
    ctx.lineTo(screen[i1], screen[i1 + 1]);
    ctx.lineTo(screen[i2], screen[i2 + 1]);
    ctx.closePath();
    const part = mesh.triRange[t];
    const selected = V.selected !== null && part === V.selected;
    const hovered = !selected && V.hover !== null && part === V.hover;
    const range = mesh.ranges[part];
    const highlighted = !selected && !hovered && range
      && V.highlightParts.has(range.name);
    const color = selected ? mesh.selectedColors[t]
      : hovered ? mesh.hoverColors[t]
        : highlighted ? mesh.highlightColors[t] : mesh.colors[t];
    ctx.fillStyle = color;
    ctx.fill();
    if (selected) {
      ctx.strokeStyle = "#f0c06a";
      ctx.lineWidth = 1.05;
      ctx.stroke();
    } else if (hovered) {
      ctx.strokeStyle = "#d9a441";
      ctx.lineWidth = 0.8;
      ctx.stroke();
    } else if (!V.fast) {
      ctx.strokeStyle = color;
      ctx.lineWidth = 0.55;
      ctx.stroke();
    }
  }
  ctx.globalAlpha = 1;
  V.fast = false;
}

function pointInTriangle(px, py, ax, ay, bx, by, cx, cy) {
  const d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by);
  const d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy);
  const d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay);
  const hasNegative = d1 < 0 || d2 < 0 || d3 < 0;
  const hasPositive = d1 > 0 || d2 > 0 || d3 > 0;
  return !(hasNegative && hasPositive);
}

function pickAt(clientX, clientY) {
  const mesh = V.mesh;
  const projection = V.projection;
  const canvas = V.canvas;
  if (!mesh || !projection || !canvas) return null;
  const rect = canvas.getBoundingClientRect();
  const x = clientX - rect.left;
  const y = clientY - rect.top;
  if (x < 0 || y < 0 || x > rect.width || y > rect.height) return null;
  const screen = projection.screen;
  const vertexDepth = projection.vertexDepth;
  const tris = mesh.tris;
  const normals = mesh.normals;
  const centroids = mesh.centroids;
  const cam = projection.cam;
  const focus = projection.focus;
  let best = null;
  let bestDepth = Infinity;

  for (const range of mesh.ranges) {
    if (!isRangeVisible(range)) continue;
    const shift = projection.bandShift[range.band];
    for (let t = range.start; t < range.start + range.count; t += 1) {
      const i0 = tris[t * 3], i1 = tris[t * 3 + 1], i2 = tris[t * 3 + 2];
      const d0 = vertexDepth[i0], d1 = vertexDepth[i1], d2 = vertexDepth[i2];
      if (d0 <= 0.2 || d1 <= 0.2 || d2 <= 0.2) continue;
      const nx = normals[t * 3], ny = normals[t * 3 + 1], nz = normals[t * 3 + 2];
      const dx = cam[0] - (centroids[t * 3] - focus[0]);
      const dy = cam[1] - (centroids[t * 3 + 1] - focus[1]);
      const dz = cam[2] - (centroids[t * 3 + 2] - focus[2] + shift);
      if (nx * dx + ny * dy + nz * dz <= 0) continue;
      const ax = screen[i0 * 2], ay = screen[i0 * 2 + 1];
      const bx = screen[i1 * 2], by = screen[i1 * 2 + 1];
      const cx = screen[i2 * 2], cy = screen[i2 * 2 + 1];
      if (x < Math.min(ax, bx, cx) || x > Math.max(ax, bx, cx)
        || y < Math.min(ay, by, cy) || y > Math.max(ay, by, cy)) continue;
      if (!pointInTriangle(x, y, ax, ay, bx, by, cx, cy)) continue;
      const depth = (d0 + d1 + d2) / 3;
      if (depth < bestDepth) {
        bestDepth = depth;
        best = { index: range.index, name: range.name, group: range.group, role: range.role, depth };
      }
    }
  }
  return best;
}

function updatePartHud() {
  const hud = $("#partHud");
  if (!hud) return;
  const range = V.selected !== null ? V.mesh?.ranges?.[V.selected] : null;
  if (!range) { hud.hidden = true; return; }
  const name = $("#partName");
  const meta = $("#partMeta");
  if (name) name.textContent = range.name;
  if (meta) {
    const box = range.box;
    const size = [box[1] - box[0], box[3] - box[2], box[5] - box[4]].map((value) => fmt(value, 1));
    meta.textContent = `${range.group} · ${size[0]} × ${size[1]} × ${size[2]} mm`;
  }
  hud.hidden = false;
}

function updateViewerCursor() {
  const canvas = V.canvas;
  if (!canvas) return;
  if (V.dragging) canvas.style.cursor = V.dragging === "pan" ? "move" : "grabbing";
  else canvas.style.cursor = V.hover !== null ? "pointer" : "grab";
}

function clearPartSelection() {
  if (V.selected === null) {
    setComponentFocus(null);
    return;
  }
  V.selected = null;
  updatePartHud();
  updateViewerCursor();
  viewerEvent("watchcad:select-part", null);
  requestRender(false);
}

function keepSelectionVisible() {
  if (V.selected === null) return;
  const range = V.mesh?.ranges?.[V.selected];
  if (range && isRangeVisible(range)) return;
  V.selected = null;
  updatePartHud();
  updateViewerCursor();
}

function selectPartAt(clientX, clientY) {
  const hit = pickAt(clientX, clientY);
  if (!hit) {
    if (V.selected !== null) clearPartSelection();
    else requestRender(false);
    return;
  }
  V.selected = hit.index;
  V.hover = hit.index;
  updatePartHud();
  updateViewerCursor();
  viewerEvent("watchcad:select-part", {
    name: hit.name, role: hit.role, group: hit.group,
  });
  requestRender(false);
}

function scheduleHover(clientX, clientY) {
  clearTimeout(V.hoverTimer);
  V.hoverTimer = setTimeout(() => {
    const hit = pickAt(clientX, clientY);
    const next = hit ? hit.index : null;
    if (next !== V.hover) {
      V.hover = next;
      updateViewerCursor();
      requestRender(false);
    }
  }, 45);
}

function tintRgb(rgb, target, amount) {
  const mix = (channel, index) => Math.round(channel + (target[index] - channel) * amount);
  return `rgb(${mix(rgb[0], 0)},${mix(rgb[1], 1)},${mix(rgb[2], 2)})`;
}

function hexColor(text) {
  const value = String(text || "#b9c2cc").replace("#", "");
  const full = value.length === 3 ? value.split("").map((c) => c + c).join("") : value;
  const number = parseInt(full.slice(0, 6), 16) || 0xb9c2cc;
  return [(number >> 16) & 255, (number >> 8) & 255, number & 255];
}

function normalize(vector) {
  const length = Math.hypot(vector[0], vector[1], vector[2]) || 1;
  return [vector[0] / length, vector[1] / length, vector[2] / length];
}

/* Read-only inspection hook for smoke tests and browser automation.
   Classic-script `const`/`let` bindings are not window properties, so expose
   getters here rather than duplicating state on the global object. */
try {
  Object.defineProperty(window, "WatchCAD", {
    value: Object.freeze({
      get ready() { return Boolean(STATE && V && V.mesh); },
      get STATE() { return STATE; },
      get SCHEMA() { return SCHEMA; },
      get CHAT() { return CHAT; },
      get AGENT() { return AGENT; },
      get DESIGN() { return DESIGN; },
      get LIBRARY() { return LIBRARY; },
      get ENGINEERING() { return ENGINEERING; },
      get REFERENCE() { return REFERENCE; },
      get INTEL() { return INTEL; },
      // Read-only evidence diagnostics; mutations go through explicit API calls.
      get RE() { return RE; },
      get V() { return V; },
      // Deterministic reset used by browser integration tests and automation.
      setStarter: (starterId) => createDesignFromStarter(starterId),
      modes: AGENT_MODES.slice(),
    }),
  });
  window.setStarter = (starterId) => createDesignFromStarter(starterId);
} catch { /* non-browser harnesses run app.js in a bare VM context */ }

boot();
