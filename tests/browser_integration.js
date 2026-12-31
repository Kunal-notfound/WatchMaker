/* Real-browser integration tests for the WatchCAD Three.js viewer.

   Unlike tests/ui_smoke.js, this suite loads web/index.html in headless Firefox
   and executes the actual viewer3d.js module with real GLB fetches.  Firefox's
   WebDriver BiDi endpoint is driven directly with Node's built-in WebSocket,
   so no npm packages, geckodriver or fake viewer are involved.

       node tests/browser_integration.js

   Override WATCHCAD_FIREFOX, WATCHCAD_BROWSER_TIMEOUT or WATCHCAD_KEEP_OPEN=1
   for local debugging. */
const { spawn } = require("child_process");
const fs = require("fs");
const net = require("net");
const os = require("os");
const path = require("path");
const { createServer } = require("http");

const ROOT = path.resolve(__dirname, "..");
const FIREFOX = process.env.WATCHCAD_FIREFOX || "/usr/bin/firefox";
const DEFAULT_TIMEOUT = Number(process.env.WATCHCAD_BROWSER_TIMEOUT || 30000);
const WATCHED_EVENTS = [
  "watchcad:scene-changed", "watchcad:model-url", "watchcad:session-changed",
  "watchcad:viewer-model", "watchcad:viewer-stale", "watchcad:viewer-error",
  "watchcad:motion",
];

const failures = [];
const check = (condition, message) => {
  if (condition) console.log(`  ok   ${message}`);
  else { failures.push(message); console.log(`  FAIL ${message}`); }
};
const section = (name) => console.log(`\n${name}`);
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function freePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.once("error", reject);
    probe.listen(0, "127.0.0.1", () => {
      const { port } = probe.address();
      probe.close(() => resolve(port));
    });
  });
}

async function waitForHttp(url, timeout = 20000) {
  const started = Date.now();
  while (Date.now() - started < timeout) {
    try {
      const response = await fetch(url);
      if (response.ok || response.status === 404) return true;
    } catch { /* server not up yet */ }
    await delay(120);
  }
  throw new Error(`timed out waiting for ${url}`);
}

function tailStream(stream, label) {
  let text = "";
  stream.on("data", (chunk) => {
    text = (text + String(chunk)).slice(-8000);
    stream.__text = text;
  });
  return stream;
}

async function connectWebSocket(url, timeout = 20000) {
  const started = Date.now();
  let lastError;
  while (Date.now() - started < timeout) {
    try {
      return await new Promise((resolve, reject) => {
        const socket = new WebSocket(url);
        socket.onopen = () => resolve(socket);
        socket.onerror = () => reject(new Error(`cannot connect to ${url}`));
      });
    } catch (error) {
      lastError = error;
      await delay(150);
    }
  }
  throw lastError || new Error(`cannot connect to ${url}`);
}

class Bidi {
  constructor(socket) {
    this.socket = socket;
    this.nextId = 1;
    this.pending = new Map();
    socket.onmessage = (event) => {
      const message = JSON.parse(event.data);
      const entry = this.pending.get(message.id);
      if (!entry) return;
      this.pending.delete(message.id);
      clearTimeout(entry.timer);
      if (message.type === "success") entry.resolve(message);
      else entry.reject(new Error(`${message.error}: ${message.message}`));
    };
    socket.onclose = () => {
      for (const entry of this.pending.values()) {
        clearTimeout(entry.timer);
        entry.reject(new Error("WebDriver BiDi connection closed"));
      }
      this.pending.clear();
    };
  }

  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`BiDi command timed out: ${method}`));
      }, 60000);
      this.pending.set(id, { resolve, reject, timer });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }

  async session() {
    const created = await this.send("session.new", { capabilities: {} });
    this.sessionId = created.result.sessionId;
    const tree = await this.send("browsingContext.getTree", {});
    this.context = tree.result.contexts[0].context;
    return this.context;
  }

  async end() {
    if (!this.sessionId) return;
    try { await this.send("session.end", { sessionId: this.sessionId }); }
    catch { /* browser may already be gone */ }
    this.sessionId = "";
  }
}

(async () => {
  let server;
  let firefox;
  let bidi;
  let scratch;
  let context;

  const evaluate = async (expression, awaitPromise = false) => {
    const response = await bidi.send("script.evaluate", {
      expression,
      target: { context },
      awaitPromise,
      resultOwnership: "root",
    });
    if (response.result.type === "exception") {
      const details = response.result.exceptionDetails || {};
      throw new Error(details.text || details.exception?.description
        || "browser evaluation failed");
    }
    return response.result.result?.value;
  };
  const evalJson = async (expression, awaitPromise = false) => {
    const raw = await evaluate(expression, awaitPromise);
    return raw === undefined || raw === null ? null : JSON.parse(raw);
  };
  const waitForBoolean = async (predicate, label, timeout = DEFAULT_TIMEOUT) => {
    const expression = `new Promise((resolve, reject) => {
      const started = Date.now();
      const tick = () => {
        let ok = false;
        try { ok = Boolean(${predicate}); } catch { ok = false; }
        if (ok) return resolve("true");
        if (Date.now() - started > ${timeout}) {
          return reject(new Error(${JSON.stringify(`timed out waiting for ${label}`)}));
        }
        setTimeout(tick, 50);
      };
      tick();
    })`;
    await evaluate(expression, true);
  };
  const model = () => evalJson("JSON.stringify(window.WatchCAD3D.modelSnapshot())");
  const resources = () => evalJson("JSON.stringify(window.WatchCAD3D.resourceStats())");
  const appState = () => evalJson(`JSON.stringify({
    revision: window.WatchCAD.STATE.revision,
    checksum: window.WatchCAD.STATE.spec.data.derived.checksum,
    session: window.WatchCAD.AGENT.sessionId,
  })`);
  const waitForModel = async (predicate, label, timeout = DEFAULT_TIMEOUT) => {
    await waitForBoolean(
      `(() => { const m = window.WatchCAD3D?.modelSnapshot?.(); return m && (${predicate}); })()`,
      label, timeout);
    return model();
  };
  const events = () => evalJson("JSON.stringify(window.__wcEvents || [])");
  const clearEvents = async () => {
    await evaluate("window.__wcEvents = []; 'ok'");
  };
  const waitForEvent = async (type, timeout = DEFAULT_TIMEOUT) => {
    await waitForBoolean(
      `Boolean((window.__wcEvents || []).find((entry) => entry.type === ${JSON.stringify(type)}))`,
      `event ${type}`, timeout);
    return events();
  };
  const changeField = async (field, value) => {
    await evaluate(`window.setField(${JSON.stringify(field)}, ${JSON.stringify(value)})`, true);
    return waitForModel(
      `m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
      `set ${field}=${value}`);
  };
  const part = (snapshot, name) =>
    (snapshot?.parts || []).find((item) => item.name === name);
  const near = (actual, expected, epsilon = 1e-4) =>
    Number.isFinite(actual) && Number.isFinite(expected)
    && Math.abs(actual - expected) <= epsilon;
  const vectorNear = (actual, expected, epsilon = 1e-4) =>
    Array.isArray(actual) && Array.isArray(expected) && actual.length === expected.length
    && actual.every((value, index) => near(value, expected[index], epsilon));
  const meshState = (name) => evalJson(`JSON.stringify((() => {
    const mesh = window.WatchCAD3D.scene.getObjectByName(${JSON.stringify(name)});
    if (!mesh) return null;
    return {
      visible: Boolean(mesh.visible),
      emissive: mesh.material?.emissive?.getHexString?.() || "",
      color: mesh.material?.color?.getHexString?.() || "",
    };
  })())`);
  // Read the live WebGL default framebuffer as numeric statistics only.  No
  // screenshots, canvas.toDataURL() or image attachments are produced.  The
  // viewer renders synchronously immediately before the read so the sample is
  // from the current assembly view rather than a stale composited layer.
  const pixelSummary = () => evalJson(`JSON.stringify((() => {
    const canvas = document.getElementById("viewer3d");
    const gl = canvas?.getContext("webgl2") || canvas?.getContext("webgl");
    if (!gl) return null;
    const previousError = gl.getError();
    window.WatchCAD3D.setAssemblyView(window.WatchCAD3D.assemblyViewState());
    const width = canvas.width;
    const height = canvas.height;
    const x0 = Math.floor(width * 0.15);
    const y0 = Math.floor(height * 0.15);
    const sampleWidth = Math.max(1, Math.floor(width * 0.70));
    const sampleHeight = Math.max(1, Math.floor(height * 0.70));
    const pixels = new Uint8Array(sampleWidth * sampleHeight * 4);
    gl.readPixels(x0, y0, sampleWidth, sampleHeight, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    const error = gl.getError();
    let opaque = 0;
    let lit = 0;
    let greenish = 0;
    let goldish = 0;
    let hash = 2166136261;
    const buckets = new Set();
    for (let index = 0; index < pixels.length; index += 44) {
      const r = pixels[index];
      const g = pixels[index + 1];
      const b = pixels[index + 2];
      const a = pixels[index + 3];
      if (a <= 8) continue;
      opaque += 1;
      if (r + g + b > 90) lit += 1;
      if (g > r && g > b * 1.05 && g > 30) greenish += 1;
      if (r > b && r > 45) goldish += 1;
      buckets.add(((r >> 5) << 6) | ((g >> 5) << 3) | (b >> 5));
      hash = Math.imul(hash ^ (r | (g << 8) | (b << 16) | (a << 24)), 16777619);
    }
    return {
      width, height, sampleWidth, sampleHeight, previousError, glError: error,
      opaque, lit, greenish, goldish, colourBuckets: buckets.size,
      hash: hash >>> 0,
    };
  })())`);
  const clickSelector = async (selector, label = selector) => {
    const clicked = await evaluate(`(() => {
      const node = document.querySelector(${JSON.stringify(selector)});
      if (!node) return false;
      node.click();
      return true;
    })()`);
    check(clicked === true, `clicked ${label}`);
    return clicked === true;
  };
  const pressKey = async (value) => {
    await bidi.send("input.performActions", {
      context,
      actions: [{
        type: "key", id: "keyboard",
        actions: [{ type: "keyDown", value }, { type: "keyUp", value }],
      }],
    });
    await bidi.send("input.releaseActions", { context });
  };
  const probeWheel = (deltaY) => evalJson(`JSON.stringify((() => {
    const canvas = document.getElementById("viewer3d");
    const rect = canvas.getBoundingClientRect();
    // Firefox exposes WheelEvent client coordinates as integers, so sample the
    // same rounded pointer that the viewer's real event handler will receive.
    const x = Math.round(rect.left + rect.width * 0.72);
    const y = Math.round(rect.top + rect.height * 0.38);
    const beforeCamera = window.WatchCAD3D.cameraState();
    const world = window.WatchCAD3D.pointerPoint(x, y);
    const beforeProjected = world ? window.WatchCAD3D.projectPoint(world) : null;
    const event = new WheelEvent("wheel", {
      deltaY: ${deltaY}, deltaMode: 0,
      clientX: x, clientY: y, bubbles: true, cancelable: true,
    });
    const notCancelled = canvas.dispatchEvent(event);
    const afterCamera = window.WatchCAD3D.cameraState();
    const afterWorld = window.WatchCAD3D.pointerPoint(x, y);
    const afterProjected = world ? window.WatchCAD3D.projectPoint(world) : null;
    return {
      x, y, notCancelled, defaultPrevented: event.defaultPrevented,
      wheelZoom: window.WatchCAD3D.wheelZoom,
      beforeCamera, afterCamera, world, afterWorld,
      beforeProjected, afterProjected,
    };
  })())`);

  try {
    scratch = fs.mkdtempSync(path.join("/tmp/opencode", "watchcad-browser-"));
    const serverPort = await freePort();
    const browserPort = await freePort();
    server = spawn("python3", ["-m", "watchcad", "serve",
      "--host", "127.0.0.1", "--port", String(serverPort)], {
      cwd: ROOT,
      env: { ...process.env, WATCHCAD_DB: path.join(scratch, "browser.sqlite3") },
      stdio: ["ignore", "pipe", "pipe"],
    });
    tailStream(server.stdout, "server");
    tailStream(server.stderr, "server");
    await waitForHttp(`http://127.0.0.1:${serverPort}/api/state`);

    fs.writeFileSync(path.join(scratch, "user.js"), [
      'user_pref("webgl.force-enabled", true);',
      'user_pref("webgl.disabled", false);',
      'user_pref("webgl.enable-webgl2", true);',
      'user_pref("gfx.webrender.all", true);',
      'user_pref("layers.acceleration.disabled", true);',
    ].join("\n"));
    firefox = spawn(FIREFOX, ["--no-remote",
      "--remote-debugging-port", String(browserPort),
      "--profile", scratch, "about:blank"], {
      cwd: ROOT,
      env: { ...process.env, MOZ_HEADLESS: "1" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    tailStream(firefox.stdout, "firefox");
    tailStream(firefox.stderr, "firefox");
    await waitForHttp(`http://127.0.0.1:${browserPort}/`);

    const socket = await connectWebSocket(`ws://127.0.0.1:${browserPort}/session`);
    bidi = new Bidi(socket);
    context = await bidi.session();
    const base = `http://127.0.0.1:${serverPort}`;
    await bidi.send("browsingContext.navigate",
      { context, url: `${base}/index.html`, wait: "complete" });

    section("real Three.js viewer boot");
    await waitForBoolean(
      "Boolean(window.WatchCAD?.ready && window.WatchCAD3D?.available)",
      "app and 3D viewer boot", DEFAULT_TIMEOUT);
    const capabilities = await evalJson(`JSON.stringify({
      available: window.WatchCAD3D.available,
      sceneType: window.WatchCAD3D.scene?.type || "",
      webgl2: Boolean(document.getElementById("viewer3d")?.getContext("webgl2")),
      vendor: window.WatchCAD3D.scene ? "three" : "",
    })`);
    check(capabilities.available && capabilities.sceneType === "Scene",
      "actual Three.js module is running, not the fake smoke viewer");
    check(capabilities.webgl2, "headless Firefox exposes a real WebGL 2 context");

    const initial = await waitForModel(
      "m.ready && m.revision > 0 && m.parts.length > 0 && m.activeLoads === 0",
      "initial GLB load");
    check(initial.parts.length > 20, `real GLB produced ${initial.parts.length} meshes`);
    check(initial.embeddedIdentity.revision === initial.revision
      && initial.embeddedIdentity.session === initial.session
      && initial.embeddedIdentity.checksum === initial.checksum,
    "GLB asset extras match the installed model identity");
    await evaluate(`(() => {
      window.__wcEvents = [];
      for (const type of ${JSON.stringify(WATCHED_EVENTS)}) {
        window.addEventListener(type, (event) => {
          let detail = null;
          try { detail = event.detail == null ? null : JSON.parse(JSON.stringify(event.detail)); }
          catch { detail = null; }
          window.__wcEvents.push({ type, detail, at: Date.now() });
        });
      }
      return "ok";
    })()`);

    section("1. case diameter changes real geometry");
    const diameterBefore = await model();
    const diameterAfter = await changeField("case.diameter_mm", 43.5);
    const caseBefore = part(diameterBefore, "case_mid");
    const caseAfter = part(diameterAfter, "case_mid");
    check(diameterAfter.revision > diameterBefore.revision
      && diameterAfter.checksum !== diameterBefore.checksum,
    "diameter edit installs a newer committed revision");
    check(Boolean(caseBefore && caseAfter)
      && Math.abs(caseAfter.bounds.size[0] - caseBefore.bounds.size[0]) > 0.5,
    "case_mid bounds follow the new diameter");
    check(caseAfter.fingerprint !== caseBefore.fingerprint,
      "case_mid vertex data changes in the loaded GLB");

    section("2. case thickness moves the bezel mesh");
    const bezelBefore = await model();
    // The default study is Vantara, whose tall triple-axis tourbillon needs a
    // deeper case.  22 mm remains mechanically viable while moving the bezel.
    const bezelAfter = await changeField("case.thickness_mm", 22.0);
    const oldBezel = part(bezelBefore, "bezel");
    const newBezel = part(bezelAfter, "bezel");
    check(Boolean(oldBezel && newBezel)
      && Math.abs(newBezel.bounds.max[2] - oldBezel.bounds.max[2]) > 0.01,
    `bezel Z bounds move with case.thickness_mm (${JSON.stringify(oldBezel?.bounds?.max)} → ${JSON.stringify(newBezel?.bounds?.max)}; checksum ${bezelBefore.checksum} → ${bezelAfter.checksum})`);

    section("3. dial colour changes the actual GLB material");
    const dialBefore = await model();
    const dialAfter = await changeField("dial.color", "blue");
    check(part(dialBefore, "dial")?.color !== part(dialAfter, "dial")?.color,
      `dial material colour changes from ${part(dialBefore, "dial")?.color} to ${part(dialAfter, "dial")?.color}`);

    section("4. hand style changes hand meshes");
    const handsBefore = await model();
    const handsAfter = await changeField("hands.style", "dauphine");
    const hourBefore = part(handsBefore, "hour_hand");
    const hourAfter = part(handsAfter, "hour_hand");
    check(Boolean(hourBefore && hourAfter)
      && (hourBefore.fingerprint !== hourAfter.fingerprint
        || hourBefore.vertices !== hourAfter.vertices),
    "hour_hand geometry changes with hands.style");

    section("5. rapid edits coalesce to the newest revision");
    const setupDelay = await evaluate(`(() => {
      const realFetch = window.fetch.bind(window);
      window.__wcRestoreFetch = () => { window.fetch = realFetch; window.__wcDelay = 0; };
      window.__wcDelay = 0;
      window.fetch = (input, init) => {
        const url = typeof input === "string" ? input : (input?.url || "");
        if (url.includes("/api/model.glb") && window.__wcDelay > 0) {
          const ms = window.__wcDelay;
          window.__wcDelay = 0;
          return new Promise((resolve) => setTimeout(() => resolve(realFetch(input, init)), ms));
        }
        return realFetch(input, init);
      };
      window.__wcDelay = 1200;
      return "ok";
    })()`);
    check(setupDelay === "ok", "instrumented the first real GLB request with a delay");
    try {
      await clearEvents();
      await evaluate('window.setField("case.diameter_mm", 41)', true);
      const firstRevision = await evalJson("JSON.stringify(window.WatchCAD.STATE.revision)");
      await waitForModel(
        `m.activeLoads === 1 && m.revision < ${firstRevision}`,
        "first GLB request still in flight");
      await evaluate('window.setField("case.diameter_mm", 45)', true);
      const newestRevision = await evalJson("JSON.stringify(window.WatchCAD.STATE.revision)");
      const finalRapid = await waitForModel(
        `m.revision === ${newestRevision} && m.activeLoads === 0 && m.pendingLoads === 0`,
        "newest GLB installed");
      const rapidModelEvents = (await events()).filter(
        (entry) => entry.type === "watchcad:viewer-model");
      check(newestRevision > firstRevision, "both rapid edits committed distinct revisions");
      check(finalRapid.revision === newestRevision
        && finalRapid.expected.revision === newestRevision,
      "only the newest requested revision is installed");
      // Duplicate acknowledgements of the newest revision are harmless; what
      // must never happen is the superseded request installing its geometry.
      check(rapidModelEvents.length >= 1
        && rapidModelEvents.every(
          (entry) => entry.detail.revision === newestRevision),
      "the superseded request never acknowledges a model");
    } finally {
      await evaluate("window.__wcRestoreFetch()");
    }

    section("6. switching sessions with different generations");
    await evaluate("window.newChat()", true);
    const sessionOne = await waitForModel(
      `m.ready && m.session === window.WatchCAD.AGENT.sessionId
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum`,
      "first conversation session");
    const firstSession = await evalJson(`JSON.stringify({
      id: window.WatchCAD.CHAT.conversationId,
      session: window.WatchCAD.AGENT.sessionId,
      checksum: window.WatchCAD.STATE.spec.data.derived.checksum,
    })`);
    const colouredSession = await changeField("dial.color", "green");
    await evaluate("window.newChat()", true);
    await waitForModel(
      `m.ready && m.session === window.WatchCAD.AGENT.sessionId
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum`,
      "second conversation session");
    const secondSession = await changeField("case.material", "titanium");
    check(secondSession.generation > colouredSession.generation,
      `second session advanced generation to ${secondSession.generation}`);
    await clearEvents();
    await evaluate(`window.openConversation(${JSON.stringify(firstSession.id)})`, true);
    const returned = await waitForModel(
      `m.session === ${JSON.stringify(firstSession.session)}
       && m.checksum === ${JSON.stringify(colouredSession.checksum)}
       && m.activeLoads === 0`,
      "return to the first session");
    const sessionEvents = (await events()).filter(
      (entry) => entry.type === "watchcad:session-changed");
    check(returned.checksum === colouredSession.checksum,
      "returning to an existing session loads its own design");
    check(returned.generation < secondSession.generation,
      `a lower generation (${returned.generation} < ${secondSession.generation}) from another session is accepted`);
    check(sessionEvents.length > 0, "session switch invalidates viewer state via an event");

    section("7. live design to optimisation preview");
    await evaluate("window.runOptimisation()", true);
    await waitForBoolean(
      "Boolean(window.WatchCAD.DESIGN.optimisation?.candidates?.length)",
      "optimisation candidates");
    const candidate = await evalJson(`JSON.stringify(
      window.WatchCAD.DESIGN.optimisation.candidates
        .find((item) => item.status === "ok" && item.changes?.length) || null)`);
    check(Boolean(candidate), "optimisation produced a previewable candidate");
    if (candidate) {
      const liveBeforePreview = await model();
      await clearEvents();
      await evaluate(`window.previewCandidate(${JSON.stringify(candidate.id)})`, true);
      const preview = await waitForModel(
        `m.preview === true
         && m.previewId === window.WatchCAD.DESIGN.previewId
         && m.revision === ${liveBeforePreview.revision}`,
        "optimisation preview model");
      const previewUrlEvent = (await events()).find(
        (entry) => entry.type === "watchcad:model-url"
          && String(entry.detail?.url || "").includes("preview="));
      check(preview.checksum !== liveBeforePreview.checksum
        && preview.checksum === previewUrlEvent?.detail?.checksum,
      "preview has its own checksum and keeps the base revision");
      check(preview.embeddedIdentity.preview === true
        && preview.embeddedIdentity.previewId === preview.previewId,
      "preview GLB is isolated by its preview token");

      section("8. clearing the preview restores the live model");
      await evaluate("window.clearCandidatePreview()");
      const restored = await waitForModel(
        `m.preview === false && m.previewId === ""
         && m.checksum === ${JSON.stringify(liveBeforePreview.checksum)}
         && m.revision === ${liveBeforePreview.revision}`,
        "live model after clearing preview");
      check(JSON.stringify(restored.parts) === JSON.stringify(liveBeforePreview.parts),
        "clearing the preview reloads the original live geometry");
    }

    section("9. failed GLB request preserves the last good model");
    await evaluate(`(() => {
      const realFetch = window.fetch.bind(window);
      window.__wcFailRestore = () => { window.fetch = realFetch; };
      window.__wcFailOnce = true;
      window.fetch = (input, init) => {
        const url = typeof input === "string" ? input : (input?.url || "");
        if (url.includes("/api/model.glb") && window.__wcFailOnce) {
          window.__wcFailOnce = false;
          return Promise.resolve(new Response("", { status: 503 }));
        }
        return realFetch(input, init);
      };
      return "ok";
    })()`);
    try {
      const failedBefore = await model();
      await clearEvents();
      await evaluate('window.setField("case.diameter_mm", 41)', true);
      await waitForEvent("watchcad:viewer-error");
      await delay(250);
      const failedAfter = await model();
      const afterEvents = await events();
      check(failedAfter.revision === failedBefore.revision
        && failedAfter.checksum === failedBefore.checksum,
      "a failed newer load keeps the previous valid identity visible");
      check(JSON.stringify(failedAfter.parts) === JSON.stringify(failedBefore.parts),
      "previous geometry remains installed after the failed GLB request");
      check(afterEvents.some((entry) => entry.type === "watchcad:viewer-error")
        && !afterEvents.some((entry) => entry.type === "watchcad:viewer-model"),
      "failure is reported as an error, never as a current model");
      const failedAppState = await appState();
      check(failedAppState.revision > failedAfter.revision,
      "the committed design revision is newer than the acknowledged model");
    } finally {
      await evaluate("window.__wcFailRestore()");
      await evaluate("window.WatchCAD3D.load()");
      await waitForModel(
        `m.revision === window.WatchCAD.STATE.revision && m.activeLoads === 0`,
        "resync after failed GLB");
    }

    section("10. undo and redo restore rendered geometry");
    // Undo commits a new revision (and a new meta.version), so checksums are
    // not expected to match the older snapshot.  The geometry fingerprint is
    // the invariant that proves the restored design reached the viewport.
    const undoOne = await changeField("dial.color", "blue");
    const beforeUndo = await changeField("hands.style", "leaf");
    const undoFingerprint = part(undoOne, "hour_hand")?.fingerprint;
    const redoFingerprint = part(beforeUndo, "hour_hand")?.fingerprint;
    check(Boolean(undoFingerprint && redoFingerprint)
      && undoFingerprint !== redoFingerprint,
    "the two edits produced distinct rendered hand geometry");
    await clearEvents();
    await evaluate("window.undoTurn()", true);
    const undone = await waitForModel(
      `m.parts.find((item) => item.name === 'hour_hand')?.fingerprint
         === ${JSON.stringify(undoFingerprint)} && m.activeLoads === 0`,
      "undo restores the previous design");
    check(undone.revision > beforeUndo.revision,
      "undo is installed as a new committed model revision");
    await evaluate("window.redoTurn()", true);
    const redone = await waitForModel(
      `m.parts.find((item) => item.name === 'hour_hand')?.fingerprint
         === ${JSON.stringify(redoFingerprint)} && m.activeLoads === 0`,
      "redo restores the newer design");
    check(redone.revision > undone.revision,
      "redo is installed as a new committed model revision");

    section("11. real wheel zoom is pointer-anchored");
    const projectedNear = (projected, probe, epsilon = 1.5) =>
      Boolean(projected) && near(projected.x, probe.x, epsilon)
      && near(projected.y, probe.y, epsilon);
    const zoomIn = await probeWheel(-180);
    check(zoomIn.wheelZoom === "pointer" && zoomIn.defaultPrevented === true
      && zoomIn.notCancelled === false,
    "a real wheel event is consumed by the pointer-zoom handler");
    check(Boolean(zoomIn.world && zoomIn.afterWorld
      && zoomIn.beforeCamera && zoomIn.afterCamera),
    "camera and pointer projection hooks expose the live WebGL camera");
    check(zoomIn.afterCamera.distance < zoomIn.beforeCamera.distance,
      `wheel up zooms in (${zoomIn.beforeCamera.distance.toFixed(3)} → ${zoomIn.afterCamera.distance.toFixed(3)})`);

    const normalized = (vector) => {
      const length = Math.hypot(...vector) || 1;
      return vector.map((value) => value / length);
    };
    const beforeOffset = zoomIn.beforeCamera.position
      .map((value, index) => value - zoomIn.beforeCamera.target[index]);
    const afterOffset = zoomIn.afterCamera.position
      .map((value, index) => value - zoomIn.afterCamera.target[index]);
    const zoomInTargetShift = zoomIn.afterCamera.target
      .map((value, index) => value - zoomIn.beforeCamera.target[index]);
    check(Math.hypot(...zoomInTargetShift) > 1e-3,
      "off-centre zoom moves the orbit target instead of orbiting around it");
    check(vectorNear(normalized(beforeOffset), normalized(afterOffset), 1e-6),
      "zoom changes distance without changing the camera orbit direction");
    check(vectorNear(zoomIn.world, zoomIn.afterWorld, 1e-3),
      "the world point under the pointer is unchanged by zoom");
    check(projectedNear(zoomIn.beforeProjected, zoomIn)
      && projectedNear(zoomIn.afterProjected, zoomIn),
    "the anchored point stays under the pointer on screen");

    const zoomOut = await probeWheel(180);
    check(zoomOut.afterCamera.distance > zoomOut.beforeCamera.distance,
      `wheel down zooms out (${zoomOut.beforeCamera.distance.toFixed(3)} → ${zoomOut.afterCamera.distance.toFixed(3)})`);
    check(vectorNear(zoomOut.world, zoomOut.afterWorld, 1e-3)
      && projectedNear(zoomOut.afterProjected, zoomOut),
    "the second zoom gesture remains anchored at the same pointer");
    check(near(zoomOut.afterCamera.distance, zoomIn.beforeCamera.distance, 1e-3)
      && vectorNear(zoomOut.afterCamera.target, zoomIn.beforeCamera.target, 1e-3),
    "an equal zoom out restores the original distance and orbit target");

    section("12. component tree drives real part visibility and highlight");
    await evaluate("window.WatchCAD3D.clearSelection()");
    const baseHand = await meshState("hour_hand");
    check(Boolean(baseHand), "the real GLB exposes hour_hand as a named mesh");
    await clickSelector("#btnExpandTree", "expand component tree");
    await waitForBoolean(
      `Boolean(document.querySelector('[data-tree-part-visibility="hour_hand"]'))`,
      "expanded hands parts");

    await clickSelector('[data-tree-part-visibility="hour_hand"]', "hide hour_hand");
    await waitForBoolean(`(() => {
      const m = window.WatchCAD3D.modelSnapshot();
      return m.visibility.partsHidden.includes("hour_hand")
        && m.parts.find((item) => item.name === "hour_hand")?.visible === false;
    })()`, "hidden hour_hand reaches the viewer");
    const hiddenHand = await meshState("hour_hand");
    check((await model()).visibility.partsHidden.includes("hour_hand")
      && hiddenHand?.visible === false,
    "part-level hide removes the actual Three.js mesh from the scene");

    await clickSelector('[data-tree-part-visibility="hour_hand"]', "show hour_hand");
    await waitForBoolean(`(() => {
      const m = window.WatchCAD3D.modelSnapshot();
      return !m.visibility.partsHidden.includes("hour_hand")
        && m.parts.find((item) => item.name === "hour_hand")?.visible === true;
    })()`, "shown hour_hand reaches the viewer");

    await clickSelector('[data-tree-select="hands"]', "select Hands component");
    await waitForBoolean(
      `window.WatchCAD3D.modelSnapshot().visibility.highlight.includes("hour_hand")`,
      "component highlight reaches the viewer");
    const focusChip = await evalJson(`JSON.stringify({
      hidden: document.getElementById("assistantFocus").hidden,
      name: document.getElementById("assistantFocusName").textContent,
    })`);
    const highlightedHand = await meshState("hour_hand");
    check(focusChip.hidden === false && focusChip.name === "Hands",
      "tree selection scopes the assistant to the selected component");
    check(highlightedHand.emissive && highlightedHand.emissive !== baseHand.emissive,
      `component highlight changes the real mesh material (${baseHand.emissive} → ${highlightedHand.emissive})`);

    await clickSelector('[data-tree-part-visibility="hour_hand"]',
      "hide highlighted hour_hand");
    await waitForBoolean(`(() => {
      const m = window.WatchCAD3D.modelSnapshot();
      return m.visibility.partsHidden.includes("hour_hand") && m.activeLoads === 0;
    })()`, "highlighted part hidden before reload");
    const currentDialColour = await evalJson(
      `JSON.stringify(window.WatchCAD.STATE.spec.data.dial.color)`);
    const replayColour = currentDialColour === "silver" ? "burgundy" : "silver";
    await changeField("dial.color", replayColour);
    const replayed = await waitForModel(`m.revision === window.WatchCAD.STATE.revision
      && m.visibility.partsHidden.includes("hour_hand")
      && m.visibility.highlight.includes("hour_hand")
      && m.activeLoads === 0`, "visibility replay after GLB replacement");
    const replayMesh = await meshState("hour_hand");
    check(replayed.visibility.partsHidden.includes("hour_hand")
      && replayMesh.visible === false
      && replayMesh.emissive === highlightedHand.emissive,
    "part visibility and highlight survive a real model replacement");

    await clickSelector('[data-tree-isolate="hands"]', "isolate Hands component");
    await waitForBoolean(`(() => {
      const m = window.WatchCAD3D.modelSnapshot();
      return m.visibility.partsIsolate
        && m.visibility.partsIsolate.includes("hour_hand")
        && m.parts.find((item) => item.name === "dial")?.visible === false;
    })()`, "component isolation reaches the viewer");
    const isolated = await model();
    check(isolated.visibility.partsIsolate.includes("hour_hand")
      && part(isolated, "dial")?.visible === false,
    "isolation keeps owned parts visible and hides the rest of the real scene");
    await clickSelector('[data-tree-isolate="hands"]', "clear Hands isolation");
    await waitForBoolean(`(() => {
      const m = window.WatchCAD3D.modelSnapshot();
      return m.visibility.partsIsolate === null
        && m.parts.find((item) => item.name === "dial")?.visible === true;
    })()`, "component isolation clears");

    await clickSelector('[data-tree-part-visibility="hour_hand"]', "show hour_hand again");
    await waitForBoolean(
      `window.WatchCAD3D.modelSnapshot().visibility.partsHidden.length === 0`,
      "hidden parts cleared");
    await evaluate("window.setComponentFocus(null)");
    await waitForBoolean(
      `window.WatchCAD3D.modelSnapshot().visibility.highlight.length === 0`,
      "component highlight cleared");
    const clearedHand = await meshState("hour_hand");
    check(clearedHand.visible === true && clearedHand.emissive === baseHand.emissive,
      "clearing the scope restores the original mesh state");

    section("13. engineering workbench reads real engineering APIs");
    await evaluate(`window.setWorkspace("engineering"); window.switchTab("assembly"); "ok"`);
    await waitForBoolean(
      "Boolean(window.WatchCAD.ENGINEERING.assembly?.parts?.length)",
      "assembly report loaded from /api/engineering/assembly");
    const assemblyReport = await evalJson(
      "JSON.stringify(window.WatchCAD.ENGINEERING.assembly)");
    check(assemblyReport.part_count > 0
      && assemblyReport.parts.some((part) => part.functional_parent && part.bounds_mm.size),
    "assembly report exposes real parts, grouping hints and mesh bounds");
    const firstPart = assemblyReport.parts[0].name;
    await waitForBoolean(
      `Boolean(document.querySelector('[data-assembly-part=${JSON.stringify(firstPart)}]'))`,
      "assembly part list rendered");
    const clickedPart = await evaluate(`(() => {
      const node = document.querySelector('[data-assembly-part=${JSON.stringify(firstPart)}]');
      if (!node) return false;
      node.click();
      return true;
    })()`);
    check(clickedPart === true, `clicked assembly part ${firstPart}`);
    await waitForBoolean(
      `document.getElementById("assemblyBody").innerHTML.includes("Functional parent")`,
      "selected assembly part shows engineering properties");
    await evaluate(`window.switchTab("clearance"); "ok"`);
    await waitForBoolean(
      `Boolean(window.WatchCAD.ENGINEERING.interference
        && window.WatchCAD.ENGINEERING.swept
        && window.WatchCAD.ENGINEERING.tolerances)`,
      "interference, swept and tolerance reports loaded");
    const diagnostics = await evalJson(`JSON.stringify({
      interference: window.WatchCAD.ENGINEERING.interference,
      swept: window.WatchCAD.ENGINEERING.swept,
      html: document.getElementById("clearanceBody").innerHTML,
    })`);
    check(["pass", "review", "unknown"].includes(diagnostics.interference.summary.status)
      && diagnostics.interference.provenance === "calculated_sample",
    "clearance status comes from the sampled backend report");
    check(diagnostics.html.includes("Sampled diagnostics")
      && diagnostics.html.includes("Tolerance entry")
      && diagnostics.html.includes("no solid-kernel boolean"),
    "clearance view states sampled provenance and exposes tolerance entry");
    await waitForBoolean(
      "Boolean(window.WatchCAD.ENGINEERING.readiness)",
      "readiness derived from backend evidence");
    const readiness = await evalJson(
      "JSON.stringify(window.WatchCAD.ENGINEERING.readiness)");
    check(readiness.stages.length === 6
      && readiness.stages[5].status !== "met"
      && readiness.stages[5].manual_required === true,
    "readiness has six gates and never auto-completes prototype approval");
    await evaluate(`window.setWorkspace("design"); "ok"`);

    section("14. persisted references drive compare, review, commit and upkeep");
    // Section 2 deliberately moved the case outside the Vantara complication
    // stack.  Restore a buildable thickness before measurement refinement so
    // the review/commit path tests evidence handling, not a known stack fail.
    await changeField("case.thickness_mm", 19);
    const referenceBaseline = await evalJson(
      `JSON.stringify(window.WatchCAD.REFERENCE.items.length)`);
    const uploadPgm = async (filename, pattern) => {
      const uploaded = await evaluate(`(() => {
        const width = 32, height = 32;
        const header = new TextEncoder().encode("P5\\n32 32\\n255\\n");
        const bytes = new Uint8Array(header.length + width * height);
        bytes.set(header);
        const pattern = ${JSON.stringify(pattern)};
        for (let y = 0; y < height; y += 1) {
          for (let x = 0; x < width; x += 1) {
            const value = pattern === "circle"
              ? (Math.abs(Math.hypot(x - 15.5, y - 15.5) - 11) <= 1 ? 255 : 0)
              : ((x % 4 === 0 || y % 4 === 0) ? 128 : 64);
            bytes[header.length + y * width + x] = value;
          }
        }
        const input = document.getElementById("designReference");
        if (!input) return false;
        const transfer = new DataTransfer();
        transfer.items.add(new File(
          [bytes], ${JSON.stringify(filename)}, { type: "image/x-pgm" }));
        input.files = transfer.files;
        input.dispatchEvent(new Event("change", { bubbles: true }));
        return true;
      })()`);
      check(uploaded === true, `selected ${filename} on #designReference`);
    };
    const submitReferenceForm = async (mode, id, values) => {
      const submitted = await evaluate(`(() => {
        const form = document.querySelector(
          '[data-reference-form=${JSON.stringify(mode)}][data-reference-id=${JSON.stringify(id)}]');
        if (!form) return false;
        const values = ${JSON.stringify(values)};
        for (const [name, value] of Object.entries(values)) {
          const field = form.querySelector('[name="' + name + '"]');
          if (!field) return false;
          if (field.multiple && Array.isArray(value)) {
            for (const option of field.options) option.selected = value.includes(option.value);
          } else if (field.type === "checkbox") field.checked = Boolean(value);
          else field.value = String(value);
          field.dispatchEvent(new Event("change", { bubbles: true }));
        }
        form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
        return true;
      })()`);
      check(submitted === true, `submitted the ${mode} reference form`);
    };
    const referenceState = () => evalJson(`JSON.stringify({
      count: window.WatchCAD.REFERENCE.items.length,
      selected: window.WatchCAD.REFERENCE.selected,
      busy: window.WatchCAD.REFERENCE.busy,
      replaceTarget: window.WatchCAD.REFERENCE.replaceTarget || "",
      detail: window.WatchCAD.REFERENCE.detail ? {
        id: window.WatchCAD.REFERENCE.detail.id,
        asset_id: window.WatchCAD.REFERENCE.detail.asset_id,
        title: window.WatchCAD.REFERENCE.detail.title,
        view: window.WatchCAD.REFERENCE.detail.view,
        projection: window.WatchCAD.REFERENCE.detail.projection,
        kind: window.WatchCAD.REFERENCE.detail.kind,
        components: window.WatchCAD.REFERENCE.detail.components || [],
        calibrations: (window.WatchCAD.REFERENCE.detail.calibrations || []).map((item) => item.id),
        measurements: (window.WatchCAD.REFERENCE.detail.measurements || []).map((item) => ({
          id: item.id, target: item.target, value: item.value,
        })),
      } : null,
      proposals: window.WatchCAD.REFERENCE.proposals || {},
      compare: window.WatchCAD.REFERENCE.compare ? {
        id: window.WatchCAD.REFERENCE.compare.id,
        engineering_valid: window.WatchCAD.REFERENCE.compare.engineering_valid,
        checksum: window.WatchCAD.REFERENCE.compare.checksum,
        silhouette: window.WatchCAD.REFERENCE.compare.silhouette,
      } : null,
      review: window.WatchCAD.REFERENCE.review ? {
        id: window.WatchCAD.REFERENCE.review.id,
        kind: window.WatchCAD.REFERENCE.review.kind,
        ops: window.WatchCAD.REFERENCE.review.ops || [],
        can_mutate_spec: window.WatchCAD.REFERENCE.review.can_mutate_spec,
      } : null,
      reviewed: window.WatchCAD.REFERENCE.reviewed,
      revision: window.WatchCAD.STATE.revision,
      checksum: window.WatchCAD.STATE.spec.data.derived.checksum,
      diameter: window.WatchCAD.STATE.spec.data.case.diameter_mm,
    })`);

    await uploadPgm("front.pgm", "circle");
    await waitForBoolean(
      `window.WatchCAD.REFERENCE.items.length === ${referenceBaseline + 1}
       && Boolean(window.WatchCAD.REFERENCE.detail)
       && window.WatchCAD.REFERENCE.busy === ""`,
      "persisted reference upload and detail");
    const uploadedState = await referenceState();
    const referenceId = uploadedState.selected;
    check(Boolean(referenceId && uploadedState.detail?.id === referenceId
      && uploadedState.detail.asset_id),
    "the uploaded reference is a stored record with its own raster asset");
    check((await evalJson(
      `JSON.stringify(window.WatchCAD.CHAT.attachments.some((item) => item.startsWith("data:image/x-pgm;base64,")))`)) === true,
    "the same stored upload remains attached to the chat evidence");
    await waitForBoolean(`(() => {
      const image = document.querySelector("#designRefStrip img");
      return Boolean(image && String(image.getAttribute("src") || "")
        .includes("/api/references/asset?id="));
    })()`, "Design Studio thumbnail points at the stored asset");
    const assetBytes = async (id) => evalJson(`(async () => {
      const response = await fetch(${JSON.stringify("/api/references/asset?id=" + id)}, {
        headers: { "X-WatchCAD-Session": localStorage.getItem("watchcad.session") },
      });
      if (!response.ok) return "[]";
      return JSON.stringify(Array.from(new Uint8Array(await response.arrayBuffer())));
    })()`, true);
    const initialBytes = await assetBytes(referenceId);
    const initialHeader = new TextDecoder().decode(
      Uint8Array.from(initialBytes.slice(0, 13)));
    check(initialHeader === "P5\n32 32\n255\n",
      `the thumbnail endpoint serves the actual uploaded PGM raster (${JSON.stringify(initialHeader)}, ${initialBytes.length} bytes)`);

    await submitReferenceForm("meta", referenceId, {
      title: "Typed case front", view: "front", projection: "orthographic",
      kind: "image", components: ["case"],
    });
    await waitForBoolean(
      `(() => { const detail = window.WatchCAD.REFERENCE.detail;
        return Boolean(detail && detail.view === "front"
          && detail.projection === "orthographic"
          && (detail.components || []).includes("case")); })()`,
      "structured reference metadata and component assignment");
    const typedState = await referenceState();
    check(typedState.detail.title === "Typed case front"
      && typedState.detail.components.includes("case"),
    "metadata save persists the typed view and component in the shared record");

    await submitReferenceForm("calibrate", referenceId, {
      known_length_mm: "42", pixel_length: "420",
      known_uncertainty_mm: "0.2", pixel_uncertainty_px: "0.5",
    });
    await waitForBoolean(
      `window.WatchCAD.REFERENCE.detail?.calibrations?.length === 1`,
      "scale calibration form");
    await submitReferenceForm("homography", referenceId, {
      p0: "0,0", i0: "5,3", p1: "42,0", i1: "47,3",
      p2: "42,20", i2: "47,23", p3: "0,20", i3: "5,23",
      confidence: "0.75",
    });
    await waitForBoolean(
      `window.WatchCAD.REFERENCE.detail?.calibrations?.length === 2`,
      "four-point homography form");
    const calibratedState = await referenceState();
    check(calibratedState.detail.calibrations.length === 2,
      "both calibration records are linked to the reference detail");

    await submitReferenceForm("measure", referenceId, {
      target: "case.diameter_mm", value: "42", status: "measured",
      plus_minus_mm: "0.4", confidence: "0.95",
      provenance: "direct_measurement", component: "case",
      note: "synthetic reference workbench evidence",
    });
    await waitForBoolean(
      `window.WatchCAD.REFERENCE.detail?.measurements?.length === 1
       && window.WatchCAD.REFERENCE.busy === ""`,
      "provenance-rich measurement form");
    const measuredState = await referenceState();
    check(measuredState.detail.measurements[0].target === "case.diameter_mm"
      && measuredState.detail.measurements[0].value === 42,
    "the measurement is stored against the canonical millimetre field");
    check(Object.values(measuredState.proposals).some(
      (item) => item.eligible_for_spec_review === true),
    "direct evidence with a declared interval is review-eligible, not silently applied");

    await clickSelector('[data-reference-compare="' + referenceId + '"]',
      "compare stored reference to the current model");
    await waitForBoolean(
      `Boolean(window.WatchCAD.REFERENCE.compare) && window.WatchCAD.REFERENCE.busy === ""`,
      "real silhouette comparison");
    const comparedState = await referenceState();
    check(comparedState.compare.engineering_valid === true
      && comparedState.compare.checksum === measuredState.checksum,
    "typed orthographic comparison is marked engineering-valid at the current revision");
    check(comparedState.compare.silhouette.reference_components > 0
      && comparedState.compare.silhouette.model_part_count > 0
      && comparedState.compare.silhouette.model_triangle_count > 0,
    `comparison uses both the stored raster and the solved mesh (${JSON.stringify(comparedState.compare.silhouette)})`);

    await clickSelector('[data-reference-review="proposal"]', "build review proposal");
    await waitForBoolean(
      `window.WatchCAD.REFERENCE.review?.kind === "spec_proposal"
       && window.WatchCAD.REFERENCE.busy === ""`,
      "review-only proposal");
    const proposalState = await referenceState();
    const proposalId = proposalState.review.id;
    check(proposalState.review.ops.length > 0
      && proposalState.review.ops[0].path === "case.diameter_mm"
      && proposalState.review.can_mutate_spec === false,
    "proposal contains an explicit before/after diff but cannot mutate the spec");
    check((await evalJson(
      `JSON.stringify(document.querySelector(".ref-review-holder").innerHTML)`))
      .includes("case.diameter_mm"),
    "the before/after proposal is rendered in the review panel");

    await clickSelector('[data-reference-review="refine"]', "refine within budget");
    await waitForBoolean(
      `window.WatchCAD.REFERENCE.review?.kind === "refinement"
       && window.WatchCAD.REFERENCE.busy === ""`,
      "bounded refinement report");
    const refinementState = await referenceState();
    check(refinementState.review.ops.length > 0
      && refinementState.review.can_mutate_spec === false
      && refinementState.review.id !== proposalId,
    "refinement is a separate bounded, review-only report");
    check((await evalJson(
      `JSON.stringify(document.querySelector(".ref-review-holder").innerHTML)`))
      .includes("review-only"),
    "the refinement panel still states that commit requires explicit review");

    const reviewed = await evaluate(`(() => {
      const box = document.querySelector("[data-reference-review-check]");
      if (!box) return false;
      box.checked = true;
      box.dispatchEvent(new Event("change", { bubbles: true }));
      const button = document.querySelector("[data-reference-commit]");
      return Boolean(button && !button.disabled && window.WatchCAD.REFERENCE.reviewed);
    })()`);
    check(reviewed === true,
      "review checkbox enables the explicit commit button");
    const beforeCommit = await referenceState();
    await evaluate(`(() => {
      window.__wcOriginalConfirm = window.confirm;
      window.confirm = () => false;
      return "ok";
    })()`);
    try {
      await clickSelector("[data-reference-commit]", "decline commit confirmation");
      await delay(200);
      const declined = await referenceState();
      check(declined.revision === beforeCommit.revision
        && declined.diameter === beforeCommit.diameter
        && Boolean(declined.review),
      "declining confirmation leaves the reviewed design unchanged");
      await evaluate(`window.confirm = () => true; "ok"`);
      await clickSelector("[data-reference-commit]", "approve reviewed commit");
      await waitForBoolean(
        `window.WatchCAD.STATE.spec.data.case.diameter_mm === 42
         && window.WatchCAD.STATE.revision > ${beforeCommit.revision}
         && window.WatchCAD.REFERENCE.review === null`,
        "explicit reviewed commit installs a new revision");
      const committed = await referenceState();
      check(committed.diameter === 42 && committed.revision > beforeCommit.revision,
        "the reviewed measurement reaches the canonical spec only after approval");
    } finally {
      await evaluate(`(() => {
        window.confirm = window.__wcOriginalConfirm || (() => false);
        return "ok";
      })()`);
    }

    const replacementClicked = await evaluate(`(() => {
      const button = document.querySelector(
        '[data-design-replace-reference="${referenceId}"]');
      if (!button) return false;
      button.click();
      return window.WatchCAD.REFERENCE.replaceTarget === ${JSON.stringify(referenceId)};
    })()`);
    check(replacementClicked === true,
      "Design Studio Replace targets the stored reference record");
    await evaluate(`window.confirm = () => true; "ok"`);
    try {
      await uploadPgm("front-replacement.pgm", "grid");
      await waitForBoolean(
        `window.WatchCAD.REFERENCE.items.length === ${referenceBaseline + 1}
         && window.WatchCAD.REFERENCE.busy === ""
         && (window.WatchCAD.REFERENCE.replaceTarget || "") === ""`,
        "reference raster replacement");
      const replacementState = await referenceState();
      check(Boolean(replacementState.detail)
        && replacementState.detail.id === referenceId
        && replacementState.detail.asset_id !== typedState.detail.asset_id,
      "replacement changes the asset while keeping the reference identity");
      const replacementBytes = await assetBytes(referenceId);
      check(replacementBytes.some((value) => value === 128)
        && replacementBytes.some((value) => value === 64),
      "the asset endpoint serves the replacement raster bytes");

      await clickSelector('[data-design-delete-reference="' + referenceId + '"]',
        "delete replaced reference");
      await waitForBoolean(
        `window.WatchCAD.REFERENCE.items.length === ${referenceBaseline}
         && window.WatchCAD.REFERENCE.selected === ""`,
        "reference record deletion");
      const deletedState = await referenceState();
      check(deletedState.detail === null
        && deletedState.review === null,
      "deleting the reference clears its detail and review state");
    } finally {
      await evaluate(`(() => {
        window.confirm = window.__wcOriginalConfirm || (() => false);
        return "ok";
      })()`);
    }

    section("15. faceted case and bracelet controls build real GLB geometry");
    await evaluate(`window.setWorkspace("design"); "ok"`);
    const profileChanged = await evaluate(`(() => {
      const select = document.getElementById("designCaseProfile");
      if (!select) return false;
      select.value = "faceted";
      select.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`);
    check(profileChanged === true, "Design Studio exposes the case profile control");
    await waitForBoolean(
      `window.WatchCAD.STATE.spec.data.case.profile === "faceted"
       && document.getElementById("designFacetCount").disabled === false`,
    "faceted profile enables the facet-count input");
    const beforeFacets = await appState();
    const facetChanged = await evaluate(`(() => {
      const input = document.getElementById("designFacetCount");
      if (!input) return false;
      input.value = "12";
      input.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`);
    check(facetChanged === true, "Design Studio exposes the numeric facet-count input");
    await waitForBoolean(
      `window.WatchCAD.STATE.spec.data.case.facet_count === 12
       && window.WatchCAD.STATE.revision > ${beforeFacets.revision}`,
    "numeric UI input writes case.facet_count through /api/set");
    const facetedModel = await waitForModel(
      `m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
    "faceted GLB installation");
    // The GLB splits vertices at UV/normal seams, so the exported counts are
    // higher than the backend mesh's raw radial-segment counts.  The real
    // assertion is that the exported case and bezel retain the lowered radial
    // tessellation instead of the dense round revolution.
    check(part(facetedModel, "case_mid")?.vertices > 0
      && part(facetedModel, "case_mid").vertices % 12 === 0
      && part(facetedModel, "bezel")?.vertices % 12 === 0
      && part(facetedModel, "case_mid").vertices < 300,
    `real faceted GLB keeps reduced mesh vertex counts (${part(facetedModel, "case_mid")?.vertices} case / ${part(facetedModel, "bezel")?.vertices} bezel)`);
    const roundChanged = await evaluate(`(() => {
      const select = document.getElementById("designCaseProfile");
      if (!select) return false;
      select.value = "round";
      select.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`);
    check(roundChanged === true, "round profile can be restored from the same control");
    await waitForBoolean(
      `window.WatchCAD.STATE.spec.data.case.profile === "round"
       && document.getElementById("designFacetCount").disabled === true`,
    "round profile disables the facet-count input");
    const roundModel = await waitForModel(
      `m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
    "round GLB installation");
    check(part(roundModel, "case_mid")?.vertices > 500
      && part(roundModel, "case_mid")?.vertices !== part(facetedModel, "case_mid")?.vertices,
    `round GLB restores the dense revolution (${part(roundModel, "case_mid")?.vertices} vertices)`);

    // The starter already uses a steel bracelet.  Move through a different
    // real value first so every control change is observable, and so a stale
    // response cannot be mistaken for the state we are waiting for.
    const setBracelet = async (material, label) => {
      const changed = await evaluate(`(() => {
        const select = document.getElementById("designStrapMaterial");
        if (!select) return false;
        select.value = ${JSON.stringify(material)};
        select.dispatchEvent(new Event("change", { bubbles: true }));
        return true;
      })()`);
      check(changed === true, label);
      await waitForBoolean(
        `window.WatchCAD.STATE.spec.data.strap.material === ${JSON.stringify(material)}
         && document.getElementById("designStrapMaterial").value === ${JSON.stringify(material)}`,
      `${material} selected through the Design Studio control`);
    };
    await setBracelet("rubber", "Design Studio exposes the bracelet material control");
    const rubberModel = await waitForModel(
      `window.WatchCAD.STATE.spec.data.strap.material === "rubber"
       && m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
    "rubber strap GLB installation");
    check(!(rubberModel.parts || []).some((item) =>
      /^end_link(?:_\d+)?$/.test(item.name)),
    "non-steel straps do not fabricate end-link meshes");
    await setBracelet("steel bracelet", "bracelet material can be switched back to steel");
    const steelModel = await waitForModel(
      `window.WatchCAD.STATE.spec.data.strap.material === "steel bracelet"
       && m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
    "steel bracelet GLB installation");
    // GLTFLoader.createUniqueName() gives the second identically named node a
    // `_1` suffix; both are still the real backend end_link meshes.
    const steelEndLinks = (steelModel.parts || []).filter((item) =>
      /^end_link(?:_\d+)?$/.test(item.name));
    check(steelEndLinks.length === 2
      && steelEndLinks.every((item) => item.vertices > 16 && item.fingerprint),
    `steel bracelet installs two real end-link meshes (${steelEndLinks.map((item) => item.vertices).join("/")} vertices)`);
    check(steelEndLinks.some((item) => item.bounds.min[1] > 8)
      && steelEndLinks.some((item) => item.bounds.max[1] < -8),
    "end links sit at opposite spring-bar ends of the wrist arc");
    const widthChanged = await evaluate(`(() => {
      const input = document.getElementById("designStrapWidth");
      if (!input) return false;
      input.value = "21";
      input.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`);
    check(widthChanged === true, "Design Studio exposes the numeric strap-width input");
    await waitForBoolean(
      `window.WatchCAD.STATE.spec.data.strap.width_mm === 21
       && document.getElementById("designStrapWidth").value === "21"`,
    "numeric strap-width input writes through /api/set");
    const widthState = await appState();
    await waitForModel(
      `m.revision === ${widthState.revision}
       && m.checksum === ${JSON.stringify(widthState.checksum)}
       && m.activeLoads === 0`,
    "strap-width GLB installation");
    await setBracelet("leather", "bracelet material can be switched to leather");
    const leatherState = await appState();
    const leatherModel = await waitForModel(
      `m.revision === ${leatherState.revision}
       && m.checksum === ${JSON.stringify(leatherState.checksum)}
       && m.activeLoads === 0`,
    "leather strap GLB installation");
    check(!(leatherModel.parts || []).some((item) =>
      /^end_link(?:_\d+)?$/.test(item.name)),
    "switching away from steel removes the real end-link meshes");

    section("16. optimisation rollback is explicit and checksum-fenced");
    await evaluate("window.runOptimisation()", true);
    await waitForBoolean(
      `!window.WatchCAD.DESIGN.optimiseBusy
       && window.WatchCAD.DESIGN.optimisation?.baseline_checksum
          === window.WatchCAD.STATE.spec.data.derived.checksum
       && Boolean(window.WatchCAD.DESIGN.optimisation?.candidates?.length)`,
    "fresh optimisation after the design edits");
    const rollbackCandidate = await evalJson(`JSON.stringify(
      window.WatchCAD.DESIGN.optimisation.candidates
        .find((item) => item.status === "ok" && item.changes?.length) || null)`);
    check(Boolean(rollbackCandidate), "optimisation produced an applicable candidate");
    if (rollbackCandidate) {
      const baselineState = await appState();
      await evaluate(`window.armCandidateApply(${JSON.stringify(rollbackCandidate.id)})`, true);
      await evaluate(`window.applyCandidate(${JSON.stringify(rollbackCandidate.id)})`, true);
      await waitForBoolean(
        `Boolean(window.WatchCAD.DESIGN.rollback?.versionId)
         && window.WatchCAD.DESIGN.rollback.candidateId === ${JSON.stringify(rollbackCandidate.id)}`,
      "post-apply history lookup for the baseline checksum");
      const armedRollback = await evalJson(`JSON.stringify({
        baseline: window.WatchCAD.DESIGN.rollback.baseline,
        applied: window.WatchCAD.DESIGN.rollback.applied,
        versionId: window.WatchCAD.DESIGN.rollback.versionId,
        revision: window.WatchCAD.STATE.revision,
        changes: window.WatchCAD.DESIGN.rollback.changes,
      })`);
      check(armedRollback.baseline === baselineState.checksum
        && Boolean(armedRollback.versionId)
        && armedRollback.revision > baselineState.revision,
      `rollback targets the baseline history version ${armedRollback.versionId}`);
      await waitForModel(
        `m.revision === window.WatchCAD.STATE.revision && m.activeLoads === 0`,
      "applied candidate reaches the viewport");

      await clickSelector("[data-arm-rollback]", "arm candidate rollback");
      const confirmMarkup = await evalJson(
        `JSON.stringify(document.getElementById("candidateDetail").innerHTML)`);
      check(confirmMarkup.includes("Confirm rollback")
        && armedRollback.changes.length > 0
        && armedRollback.changes.every((change) =>
          confirmMarkup.includes(String(change.path))
          && confirmMarkup.includes(String(change.from))
          && confirmMarkup.includes(String(change.to)))
        && confirmMarkup.includes(armedRollback.baseline)
        && confirmMarkup.includes(armedRollback.applied),
      "rollback confirmation shows before/after paths and checksums");
      await clickSelector("[data-cancel-rollback]", "cancel the first rollback");
      const cancelled = await evalJson(`JSON.stringify({
        armed: window.WatchCAD.DESIGN.rollback?.armed,
        revision: window.WatchCAD.STATE.revision,
      })`);
      check(cancelled.armed === false && cancelled.revision === armedRollback.revision,
      "cancelling rollback leaves the applied design untouched");

      await clickSelector("[data-arm-rollback]", "arm the confirmed rollback");
      await clickSelector("[data-confirm-rollback]", "confirm candidate rollback");
      await waitForBoolean(
        `window.WatchCAD.DESIGN.rollback === null
         && window.WatchCAD.STATE.revision > ${armedRollback.revision}`,
      "confirmed rollback commits a newer revision");
      const restoredFields = await evalJson(`JSON.stringify((() => {
        const spec = window.WatchCAD.STATE.spec.data;
        const get = (path) => path.split(".").reduce((value, key) => value?.[key], spec);
        return ${JSON.stringify(armedRollback.changes)}.map((change) => ({
          path: change.path, expected: change.from, actual: get(change.path),
        }));
      })())`);
      check(restoredFields.length > 0 && restoredFields.every((row) =>
        JSON.stringify(row.actual) === JSON.stringify(row.expected)),
      "rollback restores the candidate's writable baseline fields");
      const restoredState = await appState();
      check(restoredState.checksum !== armedRollback.baseline,
      "restore re-solves and increments meta.version instead of claiming the old checksum");
      await waitForModel(
        `m.revision === window.WatchCAD.STATE.revision
         && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
         && m.activeLoads === 0`,
      "rolled-back geometry reaches the real viewport");
    }

    section("17. library undo reopens the previous persisted session");
    const libraryHook = await evalJson(`JSON.stringify({
      exposed: Boolean(window.WatchCAD.LIBRARY),
      session: window.WatchCAD.AGENT.sessionId,
      checksum: window.WatchCAD.STATE.spec.data.derived.checksum,
    })`);
    check(libraryHook.exposed === true, "read-only LIBRARY hook is available to automation");
    const sessionBeforeCreate = libraryHook.session;
    await clickSelector("#btnNewDesignTop", "create a design from the library");
    await waitForBoolean(
      `window.WatchCAD.AGENT.sessionId !== ${JSON.stringify(sessionBeforeCreate)}
       && window.WatchCAD.LIBRARY.previousSession === ${JSON.stringify(sessionBeforeCreate)}`,
    "creating a design remembers the previous session");
    const undoButtonState = await evalJson(`JSON.stringify({
      hidden: document.getElementById("btnLibraryUndo").hidden,
      target: window.WatchCAD.LIBRARY.previousSession,
    })`);
    check(undoButtonState.hidden === false, "library Undo is visible after opening another design");
    await waitForBoolean(
      `window.WatchCAD.LIBRARY.busy === "" && window.WatchCAD.LIBRARY.loading === false`,
    "design creation finishes before the undo action");
    await clickSelector("#btnLibraryUndo", "undo the library open");
    await waitForBoolean(
      `window.WatchCAD.AGENT.sessionId === ${JSON.stringify(sessionBeforeCreate)}
       && window.WatchCAD.STATE.spec.data.derived.checksum === ${JSON.stringify(libraryHook.checksum)}`,
    "library undo reopens the previous design session and checksum");
    await waitForBoolean(
      `window.WatchCAD.LIBRARY.busy === "" && window.WatchCAD.LIBRARY.loading === false`,
    "library undo finishes before its state is inspected");
    const undoneLibrary = await evalJson(`JSON.stringify({
      session: window.WatchCAD.AGENT.sessionId,
      previous: window.WatchCAD.LIBRARY.previousSession,
      hidden: document.getElementById("btnLibraryUndo").hidden,
    })`);
    check(undoneLibrary.session === sessionBeforeCreate
      && undoneLibrary.previous !== sessionBeforeCreate
      && undoneLibrary.hidden === false,
    "library undo swaps the return target so the action can be repeated");

    section("17b. advanced benchmark gallery creates the Chiron automaton");
    await evaluate(`window.setWorkspace("mydesigns"); "ok"`);
    await waitForBoolean(
      `document.querySelectorAll("#benchmarkGallery .starter-card").length === 3
       && Boolean(document.querySelector(
         '#benchmarkGallery [data-library-create="bugatti-chiron-tourbillon"]'))`,
      "benchmark gallery lists the three advanced benchmarks", 20000);
    const benchmarkIds = await evalJson(`JSON.stringify(
      [...document.querySelectorAll("#benchmarkGallery [data-library-create]")]
        .map((node) => node.dataset.libraryCreate))`);
    check(JSON.stringify(benchmarkIds) === JSON.stringify([
      "original-w16-automaton", "original-celestial-orrery",
      "bugatti-chiron-tourbillon",
    ]), "benchmark gallery exposes each registered benchmark as its own card");
    const chironStartSession = await evalJson(
      `JSON.stringify(window.WatchCAD.AGENT.sessionId)`);
    await clickSelector(
      '#benchmarkGallery [data-library-create="bugatti-chiron-tourbillon"]',
      "create the Chiron benchmark from My Designs");
    await waitForBoolean(
      `window.WatchCAD.AGENT.sessionId !== ${JSON.stringify(chironStartSession)}
       && window.WatchCAD.LIBRARY.busy === ""
       && window.WatchCAD3D.activeLoads === 0
       && String(window.WatchCAD.STATE.spec.data.meta.name).includes("Chiron")`,
      "Chiron design commits and its GLB loads", 120000);
    const chironModel = await waitForModel(
      `m.ready && m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
      "Chiron benchmark reaches the real viewport", 120000);
    const chironFacts = await evalJson(`JSON.stringify((() => {
      const data = window.WatchCAD.STATE.spec.data;
      const rows = Object.values(data.custom?.features || {});
      return {
        name: data.meta.name,
        diameter: data.case.diameter_mm,
        features: rows.length,
        springs: rows.filter((row) => row.kind === "spring").length,
        seats: rows.filter((row) => row.kind === "tube").length,
        complications: Object.keys(data.movement.complications || {}),
      };
    })())`);
    check(chironFacts.name.includes("Chiron") && chironFacts.diameter === 55,
      "the benchmark opens the 55 mm Chiron specification");
    check(chironFacts.features === 8 && chironFacts.springs === 4
      && chironFacts.seats === 4,
    "four editable B-rep springs and four seats are authored in the canonical spec");
    check(chironFacts.complications.includes("w16-automaton"),
      "the Chiron design carries its independent W16 automaton");
    const chironPartNames = (chironModel.parts || []).map((entry) => entry.name);
    check(chironModel.ready && chironPartNames.length >= 290,
      `Chiron GLB exposes the full assembly (${chironPartNames.length} parts)`);
    check(chironPartNames.includes("chiron_suspension_spring_fl")
      && chironPartNames.includes("chiron_suspension_spring_rr"),
    "the rendered scene includes the authored suspension springs");
    const chironSpringVertices = (chironModel.parts || [])
      .filter((entry) => entry.name.startsWith("chiron_suspension_spring"))
      .reduce((sum, entry) => sum + entry.vertices, 0);
    check(chironSpringVertices > 0 && chironSpringVertices < 60000,
      `helical springs stay interactive (${chironSpringVertices} preview vertices)`);
    await clickSelector("#btnLibraryUndo",
      "return from the benchmark to the previous design");
    await waitForBoolean(
      `window.WatchCAD.AGENT.sessionId === ${JSON.stringify(chironStartSession)}
       && window.WatchCAD.STATE.spec.data.derived.checksum === ${JSON.stringify(libraryHook.checksum)}
       && window.WatchCAD.LIBRARY.busy === ""
       && window.WatchCAD3D.activeLoads === 0`,
      "benchmark check returns to the previous persisted design", 120000);

    section("18. responsive shell and keyboard focus remain usable");
    const originalViewport = await evalJson(
      `JSON.stringify({ width: innerWidth, height: innerHeight })`);
    const responsiveSizes = [
      [1920, 1080], [1366, 768], [1024, 768], [820, 900], [390, 844],
    ];
    for (const [width, height] of responsiveSizes) {
      await bidi.send("browsingContext.setViewport", {
        context, viewport: { width, height },
      });
      await waitForBoolean(`(() => {
        const canvas = document.getElementById("viewer3d");
        const stage = document.querySelector(".stage");
        return canvas && stage && canvas.clientWidth > 100 && canvas.clientHeight > 100
          && Math.abs(canvas.clientWidth - stage.clientWidth) <= 2;
      })()`, `viewer resized to ${width}x${height}`);
      const layout = await evalJson(`JSON.stringify({
        width: innerWidth, height: innerHeight,
        scrollWidth: document.documentElement.scrollWidth,
        canvasWidth: document.getElementById("viewer3d").clientWidth,
        canvasHeight: document.getElementById("viewer3d").clientHeight,
        toolbarButtons: [...document.querySelectorAll("#viewportToolbar button")]
          .filter((button) => button.getClientRects().length > 0).length,
        toolbarTotal: document.querySelectorAll("#viewportToolbar button").length,
        toolbarOverflow: getComputedStyle(document.getElementById("viewportToolbar")).overflowX,
      })`);
      check(layout.width === width && layout.height === height
        && layout.scrollWidth <= width + 1
        && layout.canvasWidth > 100 && layout.canvasHeight > 100,
      `${width}x${height}: no horizontal overflow and a live canvas`);
      check(layout.toolbarButtons === layout.toolbarTotal,
        `${width}x${height}: all ${layout.toolbarTotal} viewport controls remain rendered`);
      if (width <= 820) {
        check(layout.toolbarOverflow === "auto",
          `${width}x${height}: compact toolbar scrolls instead of hiding controls`);
      }
    }
    await bidi.send("browsingContext.setViewport", {
      context,
      viewport: { width: originalViewport.width, height: originalViewport.height },
    });
    await waitForBoolean(`Math.abs(innerWidth - ${originalViewport.width}) <= 1`,
      "original viewport restored");

    await evaluate(`(() => {
      document.getElementById("designCaseProfile").focus();
      return "ok";
    })()`);
    await pressKey("\uE004");
    const focusState = await evalJson(`JSON.stringify((() => {
      const active = document.activeElement;
      return {
        id: active?.id || "", tag: active?.tagName || "",
        focusVisible: Boolean(active?.matches?.(":focus-visible")),
        boxShadow: active ? getComputedStyle(active).boxShadow : "",
        outline: active ? getComputedStyle(active).outline : "",
      };
    })())`);
    // Headless Firefox can report :focus-visible=false for programmatic focus
    // followed by a synthetic Tab; assert an actually rendered indicator
    // (gold ring or UA outline) instead of relying on that heuristic.
    const visibleIndicator = focusState.boxShadow.includes("201, 163, 106")
      || /\d+px/.test(focusState.outline);
    check(focusState.id !== "designCaseProfile"
      && focusState.tag !== "BODY" && visibleIndicator,
    `Tab moves focus and shows a visible focus indicator (${focusState.id || focusState.tag})`);
    await evaluate(`document.activeElement?.blur?.(); "ok"`);
    const navBefore = await evalJson(
      `JSON.stringify(document.body.classList.contains("nav-collapsed"))`);
    await pressKey("n");
    await waitForBoolean(
      `document.body.classList.contains("nav-collapsed") === ${!navBefore}`,
    "n shortcut toggles the navigation rail");
    const navStored = await evalJson(
      `JSON.stringify(localStorage.getItem("watchcad.nav.collapsed"))`);
    check(navStored === (!navBefore ? "1" : ""), "rail collapse state is persisted");
    await pressKey("n");
    await waitForBoolean(
      `document.body.classList.contains("nav-collapsed") === ${navBefore}`,
    "n shortcut restores the navigation rail");
    await pressKey("5");
    await waitForBoolean(
      `document.body.dataset.workspace === "settings"`,
    "5 shortcut opens Settings");
    await pressKey("\uE00C");
    await waitForBoolean(
      `document.body.dataset.workspace === "design"`,
    "Escape returns from Settings to the prior workspace");
    await evaluate(`(() => {
      window.WatchCAD3D.setView("three");
      document.querySelector('#viewportToolbar [data-view="front"]').focus();
      return "ok";
    })()`);
    await waitForBoolean(
      `document.activeElement?.dataset?.view === "front"`,
    "front-view control holds keyboard focus before Enter");
    const cameraBefore = await evalJson(
      `JSON.stringify(window.WatchCAD3D.cameraState().position)`);
    await pressKey("\uE007");
    await waitForBoolean(
      `Math.abs(window.WatchCAD.V.yaw + Math.PI / 2) < 0.01`,
    "Enter activates the focused viewport control", 5000);
    await waitForBoolean(
      `JSON.stringify(window.WatchCAD3D.cameraState().position)
       !== ${JSON.stringify(JSON.stringify(cameraBefore))}`,
    "keyboard-activated view reaches the real 3D camera", 5000);
    const cameraAfter = await evalJson(
      `JSON.stringify(window.WatchCAD3D.cameraState().position)`);
    check(cameraAfter !== cameraBefore,
    "Enter on a focused viewport control changes the real 3D camera");

    section("19. reverse-engineering workspace groups real evidence without canonical mutation");
    await evaluate(`document.activeElement?.blur?.(); "ok"`);
    const reBaseline = await appState();
    await pressKey("6");
    await waitForBoolean(
      `document.body.dataset.workspace === "reverse"
       && document.getElementById("workspaceLabel").textContent === "Reverse Engineering"`,
    "6 shortcut opens the sixth workspace");
    const reverseVisibility = await evalJson(`JSON.stringify({
      left: getComputedStyle(document.getElementById("reversePanel")).display !== "none",
      right: getComputedStyle(document.getElementById("reverseInspector")).display !== "none",
      context: getComputedStyle(document.querySelector('[data-context="reverse"]')).display !== "none",
      designHidden: getComputedStyle(document.getElementById("designPanel")).display === "none",
    })`);
    check(reverseVisibility.left && reverseVisibility.right
      && reverseVisibility.context && reverseVisibility.designHidden,
    "reverse workspace shows its own panels and actions");
    await waitForBoolean(
      `window.WatchCAD.RE.loaded === true && Boolean(window.WatchCAD.RE.workflow)`,
    "reverse project loads from /api/re/project");
    const stageOptions = await evalJson(`JSON.stringify(
      [...document.getElementById("reverseProjectStage").options]
        .map((option) => ({ value: option.value, disabled: option.disabled })))`);
    check(stageOptions.length === 9
      && stageOptions.every((option) => option.disabled === false),
    "all nine workflow stages are implemented and selectable");

    const projectFormSet = await evaluate(`(() => {
      const set = (id, value) => {
        const node = document.getElementById(id);
        if (!node) return false;
        node.value = value;
        return true;
      };
      return set("reverseProjectTitle", "Bench watch RE")
        && set("reverseProjectScope", "combined")
        && set("reversePhysicalSubject", "unbranded mechanical watch")
        && set("reverseProjectGoal", "reconstruct exterior and movement from evidence")
        && set("reverseProjectStage", "metrology");
    })()`);
    check(projectFormSet === true, "project form exposes title, scope, subject, goal and stage");
    await clickSelector("#btnReverseSaveProject", "save reverse project");
    await waitForBoolean(
      `window.WatchCAD.RE.project?.title === "Bench watch RE"
       && window.WatchCAD.RE.project?.stage === "metrology"
       && window.WatchCAD.RE.project?.stage_status?.metrology === "in_progress"`,
    "project metadata and explicit stage status persist");

    const assetPrepared = await evaluate(`(() => {
      const set = (id, value) => {
        const node = document.getElementById(id);
        if (!node) return false;
        node.value = value;
        return true;
      };
      const select = document.getElementById("reverseAssetComponents");
      const component = [...(select?.options || [])].find((item) => item.value === "movement");
      if (!component) return false;
      component.selected = true;
      if (!set("reverseAssetSource", "structured-light scan")
        || !set("reverseAssetUnits", "mm")
        || !set("reverseAssetCoordinateSystem", "scanner-local")) return false;
      const bytes = new TextEncoder().encode("v 0 0 0\\n");
      const transfer = new DataTransfer();
      transfer.items.add(new File([bytes], "bench-scan.obj", {
        type: "application/octet-stream",
      }));
      const input = document.getElementById("reverseAssetUpload");
      if (!input) return false;
      input.files = transfer.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`);
    check(assetPrepared === true, "asset form exposes provenance and component assignment");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.evidence?.assets || [])
        .some((asset) => asset.filename === "bench-scan.obj");
    })()`, "mesh asset ingested through the real reverse API");
    const reAsset = await evalJson(`JSON.stringify(
      (window.WatchCAD.RE.evidence.assets || [])
        .find((asset) => asset.filename === "bench-scan.obj"))`);
    check(reAsset?.metadata?.geometry_role === "imported_mesh"
      && reAsset.metadata.units === "mm"
      && reAsset.metadata.coordinate_system === "scanner-local"
      && reAsset.metadata.components.includes("movement")
      && reAsset.metadata.parametric === false
      && reAsset.metadata.manufacturing_ready === false,
    "imported mesh keeps units, hierarchy scope and honest geometry role");
    const reAssetBytes = await evalJson(`(async () => {
      const response = await fetch("/api/re/asset-bytes?id="
        + ${JSON.stringify(reAsset.id)}, {
        headers: { "X-WatchCAD-Session": localStorage.getItem("watchcad.session") },
      });
      if (!response.ok) return JSON.stringify("");
      return JSON.stringify(new TextDecoder().decode(await response.arrayBuffer()));
    })()`, true);
    check(reAssetBytes === "v 0 0 0\n",
      "stored asset bytes are preserved by the reverse asset endpoint");
    await waitForBoolean(
      `Boolean(document.querySelector("[data-re-open-reference]"))`,
    "ingested asset exposes the shared calibration workbench");
    await clickSelector("[data-re-open-reference]", "open shared metrology reference");
    await waitForBoolean(
      `document.body.dataset.workspace === "engineering"
       && document.querySelector('.tabs button[data-tab="references"]')?.classList.contains("active")`,
    "evidence reuses the existing engineering reference tools");
    await evaluate(`window.setWorkspace("reverse"); "ok"`);
    await waitForBoolean(`window.WatchCAD.RE.loaded === true`, "reverse workspace restored");

    const reReferenceId = await evalJson(`JSON.stringify(
      (window.WatchCAD.RE.evidence.references || [])
        .find((item) => item.asset_id === ${JSON.stringify(reAsset.id)})?.id || "")`);
    check(Boolean(reReferenceId), "ingestion created a shared reference record");
    const measurementsCreated = await evaluate(`(async () => {
      const rows = [
        { value: 40.0, status: "measured", method: "calliper" },
        { value: 40.7, status: "image_extracted", method: "calibrated photo",
          uncertainty: { plus_minus_mm: 0.4 } },
      ];
      for (const row of rows) {
        const response = await fetch("/api/measurements/manual", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-WatchCAD-Session": localStorage.getItem("watchcad.session"),
          },
          body: JSON.stringify({
            target: "case.diameter_mm", component: "case",
            confidence: 0.8, reference_id: ${JSON.stringify(reReferenceId)}, ...row,
          }),
        });
        if (!response.ok) return false;
      }
      return true;
    })()`, true);
    check(measurementsCreated === true, "two conflicting real measurements were stored");
    await clickSelector("#btnReverseRefresh", "refresh reverse evidence");
    await waitForBoolean(
      `window.WatchCAD.RE.busy === ""
       && (window.WatchCAD.RE.disagreements?.count || 0) >= 1`,
    "measurement disagreement is read from the backend");
    const disagreementHtml = await evalJson(
      `JSON.stringify(document.getElementById("reverseDisagreements").innerHTML)`);
    check(disagreementHtml.includes("No value is selected or averaged")
      && disagreementHtml.includes("measured")
      && disagreementHtml.includes("image_extracted"),
    "conflicting values are displayed together without selecting one");
    const correctionClicked = await evaluate(`(() => {
      const button = document.querySelector("[data-re-correct-measurement]");
      const form = button?.closest("form");
      if (!button || !form) return false;
      form.querySelector('[name="value"]').value = "40.1";
      form.querySelector('[name="method"]').value = "corrected calliper";
      button.click();
      return true;
    })()`);
    check(correctionClicked === true, "measurement correction form is rendered");
    await waitForBoolean(
      `window.WatchCAD.RE.busy === "" && window.WatchCAD.RE.loaded === true
       && (window.WatchCAD.RE.evidence.measurements || [])
         .some((item) => item.method === "corrected calliper")`,
    "human correction persists without resolving the disagreement silently");
    const reFinal = await appState();
    check(reFinal.revision === reBaseline.revision
      && reFinal.checksum === reBaseline.checksum,
    "reverse engineering workflow does not mutate the canonical design");

    const exported = await evalJson(`(async () => {
      const create = URL.createObjectURL;
      const revoke = URL.revokeObjectURL;
      const anchorClick = HTMLAnchorElement.prototype.click;
      try {
        let captured = null;
        URL.createObjectURL = (blob) => { captured = blob; return "blob:reverse-test"; };
        URL.revokeObjectURL = () => {};
        HTMLAnchorElement.prototype.click = function () {};
        document.getElementById("btnReverseExport").click();
        return JSON.stringify(JSON.parse(await captured.text()));
      } finally {
        URL.createObjectURL = create;
        URL.revokeObjectURL = revoke;
        HTMLAnchorElement.prototype.click = anchorClick;
      }
    })()`, true);
    check(Boolean(exported?.project?.id)
        && exported.project.session_id === reBaseline.session,
    "evidence export includes the real project record for this session");
    check(exported?.evidence?.assets?.length >= 1
      && exported?.canonical_binding?.canonical_mutation_performed === false,
    "evidence export includes real assets and reports no canonical mutation");

    section("20. phase 2 features, vision proposals and jobs use real evidence");
    let retiredCount = 0;
    for (let attempt = 0; attempt < 5; attempt += 1) {
      const conflicts = await evalJson(
        `JSON.stringify(window.WatchCAD.RE.disagreements?.count || 0)`);
      if (!conflicts) break;
      const retired = await evaluate(`(() => {
        const form = document.querySelector("[data-re-measurement-form]");
        const select = form?.querySelector('[name="measurement_id"]');
        const options = [...(select?.options || [])]
          .filter((option) => !option.textContent.includes("unknown"));
        if (!form || !options.length) return false;
        select.value = options[options.length - 1].value;
        const retire = form.querySelector('[name="retire_value"]');
        if (!retire) return false;
        retire.checked = true;
        form.querySelector('[name="note"]').value =
          "superseded after explicit calliper review";
        form.querySelector("[data-re-correct-measurement]").click();
        return true;
      })()`);
      check(retired === true, "measurement form can explicitly retire a value");
      await waitForBoolean(
        `window.WatchCAD.RE.busy === ""`,
      "retired measurement correction is persisted");
      retiredCount += 1;
    }
    check(retiredCount >= 1, "conflicting observations were resolved by explicit review");
    await waitForBoolean(
      `window.WatchCAD.RE.busy === ""
       && (window.WatchCAD.RE.disagreements?.count || 0) === 0`,
    "human-reviewed measurement resolution removes unresolved conflicts");
    const pngPrepared = await evaluate(`(() => {
      const set = (id, value) => {
        const node = document.getElementById(id);
        if (!node) return false;
        node.value = value;
        return true;
      };
      const components = document.getElementById("reverseAssetComponents");
      const component = [...(components?.options || [])].find((item) => item.value === "case");
      if (!component) return false;
      component.selected = true;
      if (!set("reverseAssetSource", "bench photograph")
        || !set("reverseAssetUnits", "mm")
        || !set("reverseAssetCoordinateSystem", "camera-local")) return false;
      const canvas = document.createElement("canvas");
      canvas.width = 64;
      canvas.height = 64;
      const ctx = canvas.getContext("2d");
      if (!ctx) return false;
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, 64, 64);
      ctx.strokeStyle = "#000000";
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(32, 32, 20, 0, Math.PI * 2);
      ctx.stroke();
      const dataUrl = canvas.toDataURL("image/png");
      const binary = atob(dataUrl.split(",")[1]);
      const bytes = new Uint8Array(binary.length);
      for (let index = 0; index < binary.length; index += 1) {
        bytes[index] = binary.charCodeAt(index);
      }
      const transfer = new DataTransfer();
      transfer.items.add(new File([bytes], "bench-front.png", { type: "image/png" }));
      const input = document.getElementById("reverseAssetUpload");
      if (!input) return false;
      input.files = transfer.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`);
    check(pngPrepared === true, "a decodable reference image is ingested through the UI");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.evidence?.assets || [])
        .some((asset) => asset.filename === "bench-front.png");
    })()`, "PNG asset is stored as session evidence");
    const pngRefId = await evalJson(`JSON.stringify((() => {
      const re = window.WatchCAD.RE;
      const asset = (re.evidence.assets || [])
        .find((item) => item.filename === "bench-front.png");
      return (re.evidence.references || [])
        .find((item) => item.asset_id === asset?.id)?.id || "";
    })())`);
    check(Boolean(pngRefId), "PNG ingestion creates a shared decodable reference");
    const mediaPrepared = await evaluate(`(async () => {
      const asset = (window.WatchCAD.RE.evidence.assets || [])
        .find((item) => item.filename === "bench-front.png");
      if (!asset) return false;
      const response = await fetch("/api/re/asset-bytes?id="
        + encodeURIComponent(asset.id), {
        headers: { "X-WatchCAD-Session": localStorage.getItem("watchcad.session") },
      });
      if (!response.ok) return false;
      const transfer = new DataTransfer();
      transfer.items.add(new File([await response.blob()], "bench-front.png", {
        type: "image/png",
      }));
      const input = document.getElementById("reverseMediaUpload");
      if (!input) return false;
      input.files = transfer.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`, true);
    check(mediaPrepared === true, "media control accepts a real reference image");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.media || []).some((item) =>
        item.filename === "bench-front.png" && item.media_kind === "image");
    })()`, "media ingestion persists session evidence");
    const mediaHtml = await evalJson(
      `JSON.stringify(document.getElementById("reverseEvidenceSummary").innerHTML)`);
    check(mediaHtml.includes("bench-front.png") && mediaHtml.includes("1 image(s)"),
      "media evidence shows the source name and extracted image count");
    const mediaReport = await evalJson(`JSON.stringify(
      (window.WatchCAD.RE.media || []).find((item) =>
        item.filename === "bench-front.png"))`);
    check(mediaReport?.can_mutate_spec === false
      && mediaReport?.frames?.length === 0
      && Number(mediaReport?.confidence_cap) <= 0.85,
      "media provenance is bounded and cannot mutate the canonical spec");
    const phase2Selects = await evaluate(`(() => {
      const feature = document.getElementById("reverseFeatureReference");
      const compare = document.getElementById("reverseCompareReference");
      const adapter = document.getElementById("reverseVisionAdapter");
      if (!feature || !compare || !adapter) return false;
      feature.value = ${JSON.stringify(pngRefId)};
      compare.value = ${JSON.stringify(pngRefId)};
      adapter.value = "deterministic";
      return feature.value && compare.value && adapter.value === "deterministic";
    })()`);
    check(phase2Selects === true, "phase 2 selects expose the decodable reference and adapter");
    await clickSelector("#btnReverseFeatures", "extract deterministic features");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.evidence?.feature_reports || []).length >= 1;
    })()`, "feature extraction persists a real analyser report");
    const featureReport = await evalJson(`JSON.stringify(
      (window.WatchCAD.RE.evidence.feature_reports || []).slice(-1)[0])`);
    check(featureReport?.accuracy_status === "inferred"
      && featureReport.can_mutate_spec === false
      && (featureReport.source_references || []).includes(pngRefId)
      && (featureReport.limitations || []).length > 0,
    "feature report keeps provenance, uncertainty limits and no mutation rights");
    await clickSelector("#btnReverseVisionPropose", "propose vision annotations");
    await waitForBoolean(
      `window.WatchCAD.RE.busy === "" && (window.WatchCAD.RE.proposals || []).length >= 1`,
    "replaceable vision adapter stores advisory proposals");
    const proposalReport = await evalJson(`JSON.stringify(
      (window.WatchCAD.RE.proposals || []).slice(-1)[0])`);
    const firstProposal = proposalReport?.proposals?.[0] || {};
    check(Number(firstProposal.confidence) <= Number(firstProposal.confidence_cap)
      && firstProposal.accuracy_status === "inferred"
      && (firstProposal.reason || "").includes("does not name a part"),
    "vision proposal carries a capped confidence and no exact identification claim");
    const visionReviewed = await evaluate(`(() => {
      const button = document.querySelector("[data-re-vision-review]");
      const form = button?.closest("form");
      if (!button || !form) return false;
      form.querySelector('[name="label"]').value = "edge-like case rim";
      form.querySelector('[name="reason"]').value = "visible rim edge in the bench photo";
      form.querySelector('[name="note"]').value = "checked against the stored raster";
      button.click();
      return true;
    })()`);
    check(visionReviewed === true, "vision proposal review form is rendered");
    await waitForBoolean(`(() => {
      const reports = window.WatchCAD.RE.proposals || [];
      return window.WatchCAD.RE.busy === "" && reports.some((report) =>
        report.review?.status === "accepted"
        && report.accuracy_status === "user_confirmed"
        && report.label === "edge-like case rim");
    })()`, "human correction updates the stored report to user-confirmed");
    await clickSelector("#btnReverseFeatureJob", "start feature job");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.jobs || []).some((job) =>
        job.kind === "feature_extraction" && job.status === "succeeded");
    })()`, "feature job reaches a persisted terminal state");
    await clickSelector("#btnReverseVisionJob", "start vision job");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.jobs || []).some((job) =>
        job.kind === "vision_proposal"
        && ["running", "succeeded"].includes(job.status));
    })()`, "vision job exposes live progress state");
    const jobHtml = await evalJson(
      `JSON.stringify(document.getElementById("reverseJobs").innerHTML)`);
    check(jobHtml.includes("reverse-progress")
      && jobHtml.includes("feature_extraction"),
    "job UI renders progress and real job records");
    const phase2State = await appState();
    check(phase2State.revision === reBaseline.revision
      && phase2State.checksum === reBaseline.checksum,
    "phase 2 proposals and jobs do not mutate the canonical design");

    section("21. phase 3 plans are bounded, approved, applied and rolled back");
    await evaluate(`window.confirm = () => true; "ok"`);
    const alignmentViews = await evaluate(`(() => {
      const node = document.getElementById("reverseAlignmentViews");
      if (!node) return false;
      node.value = JSON.stringify([
        { id: "front", projection: "orthographic",
          anchors: [{ id: "top", point_px: [0, 0] }, { id: "side", point_px: [10, 0] }] },
        { id: "rear", projection: "orthographic",
          anchors: [{ id: "top", point_px: [0, 0] }, { id: "side", point_px: [12, 0] }] },
      ]);
      return true;
    })()`);
    check(alignmentViews === true, "alignment form declares explicit multi-view anchors");
    await clickSelector("#btnReverseAlignment", "align declared views");
    await waitForBoolean(
      `window.WatchCAD.RE.busy === ""
       && (window.WatchCAD.RE.plans || []).some((item) => item.kind === "re_alignment")`,
    "multi-view alignment report is stored");
    await clickSelector("#btnReverseCompare", "compare reference silhouette");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.comparisons || [])
        .some((item) => item.kind === "reference_comparison");
    })()`, "coarse silhouette comparison is stored");
    const comparison = await evalJson(`JSON.stringify(
      (window.WatchCAD.RE.comparisons || []).find((item) =>
        item.kind === "reference_comparison"))`);
    check(Boolean(comparison?.checksum), "comparison report carries a source checksum");
    // The surviving diameter measurement is outside this movement's fit
    // envelope.  Add one compatible thickness measurement so the bounded apply
    // tests approval mechanics rather than an intentional fit rejection.
    const thicknessMeasurement = await evaluate(`(async () => {
      const response = await fetch("/api/measurements/manual", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-WatchCAD-Session": localStorage.getItem("watchcad.session"),
        },
        body: JSON.stringify({
          target: "case.thickness_mm", component: "case", value: 19.5,
          status: "measured", method: "calliper", confidence: 0.9,
          uncertainty: { plus_minus_mm: 0.2 },
          provenance: { class: "direct_measurement" },
          reference_id: ${JSON.stringify(pngRefId)},
          note: "compatible thickness for the bounded apply test",
        }),
      });
      return response.ok;
    })()`, true);
    check(thicknessMeasurement === true, "compatible thickness measurement is stored");
    await clickSelector("#btnReverseRefresh", "refresh reverse evidence after measurement");
    await waitForBoolean(`(() => {
      const options = [...(document.getElementById("reversePlanMeasurements")?.options || [])];
      return window.WatchCAD.RE.busy === ""
        && options.some((item) => item.textContent.includes("case.thickness_mm"));
    })()`, "new measurement is available to the bounded plan");
    const planPrepared = await evaluate(`(() => {
      const select = document.getElementById("reversePlanMeasurements");
      const options = [...(select?.options || [])];
      const thickness = options.filter((option) =>
        option.textContent.includes("case.thickness_mm"));
      const measured = thickness.find((option) =>
        option.textContent.includes("measured"))
        || thickness.find((option) => !option.textContent.includes("unknown"))
        || thickness[0];
      if (!measured) return false;
      options.forEach((option) => { option.selected = false; });
      measured.selected = true;
      const alignment = document.getElementById("reversePlanAlignment");
      if ([...(alignment?.options || [])].some((option) => option.value)) {
        alignment.value = [...alignment.options]
          .find((option) => option.value).value;
      }
      document.getElementById("reversePlanStrategy").value = "parametric";
      document.getElementById("reverseGeometryComponent").value = "case";
      return true;
    })()`);
    check(planPrepared === true, "bounded plan form selects a real measurement and alignment");
    await clickSelector("#btnReversePlan", "build bounded reconstruction plan");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.plans || []).some((item) =>
        item.kind === "re_geometry_plan" && (item.ops || []).length >= 1);
    })()`, "bounded parametric plan is stored");
    const plan = await evalJson(`JSON.stringify((() => {
      const plans = (window.WatchCAD.RE.plans || []).filter((item) =>
        item.kind === "re_geometry_plan");
      return plans[plans.length - 1] || null;
    })())`);
    check(plan?.limits?.max_ops <= 8
      && plan?.limits?.max_relative_change <= 0.151
      && plan.can_mutate_spec === false
      && plan.reviewed !== true,
    "plan declares bounded limits and is not an implicit commit");
    const approvalPrepared = await evaluate(`(() => {
      const select = document.getElementById("reversePlanSelect");
      const option = [...(select?.options || [])]
        .find((item) => item.value === ${JSON.stringify(plan.id)});
      if (!option) return false;
      select.value = option.value;
      document.getElementById("reversePlanNote").value =
        "Checked calliper value against the stored raster";
      return true;
    })()`);
    check(approvalPrepared === true, "plan select exposes the generated plan");
    await clickSelector("#btnReversePlanApprove", "approve bounded plan");
    await waitForBoolean(`(() => {
      const id = ${JSON.stringify(plan.id)};
      return window.WatchCAD.RE.busy === ""
        && (window.WatchCAD.RE.plans || []).some((item) =>
          item.id === id && item.reviewed && item.approved);
    })()`, "explicit plan approval is persisted with reviewer and note");
    const approvedState = await appState();
    check(approvedState.revision === reBaseline.revision
      && approvedState.checksum === reBaseline.checksum,
    "approval alone still does not mutate the canonical design");
    await clickSelector("#btnReversePlanApply", "apply approved plan");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      const state = window.WatchCAD.STATE;
      return re.busy === "" && state.revision > ${reBaseline.revision}
        && state.spec.data.derived.checksum !== ${JSON.stringify(reBaseline.checksum)}
        && (re.commits || []).some((item) => item.kind === "re_geometry_commit");
    })()`, "approved plan apply creates a new canonical revision");
    const geometryCommit = await evalJson(`JSON.stringify((() => {
      const rows = (window.WatchCAD.RE.commits || [])
        .filter((item) => item.kind === "re_geometry_commit");
      return rows[rows.length - 1] || null;
    })())`);
    check(geometryCommit?.before_checksum === reBaseline.checksum
      && geometryCommit.after_revision > geometryCommit.before_revision
      && (geometryCommit.applied || []).length >= 1,
    "geometry commit records before/after checksums and applied ops");
    const rollbackPrepared = await evaluate(`(() => {
      const select = document.getElementById("reverseCommitSelect");
      const option = [...(select?.options || [])]
        .find((item) => item.value === ${JSON.stringify(geometryCommit.id)});
      if (!option) return false;
      select.value = option.value;
      document.getElementById("reverseRollbackNote").value =
        "restore the saved pre-commit version";
      document.getElementById("reverseRollbackApproved").checked = true;
      return true;
    })()`);
    check(rollbackPrepared === true, "rollback form exposes the applied commit");
    await clickSelector("#btnReverseRollback", "roll back geometry commit");
    await waitForBoolean(`(() => {
      const state = window.WatchCAD.STATE;
      const re = window.WatchCAD.RE;
      return re.busy === ""
        && state.spec.data.derived.checksum === ${JSON.stringify(reBaseline.checksum)}
        && (re.commits || []).some((item) => item.kind === "re_rollback"
          && item.checksum_restored === true);
    })()`, "rollback restores the exact pre-commit checksum");
    const rolledBackVersion = await evalJson(`JSON.stringify((() => {
      const state = window.WatchCAD.STATE;
      return { revision: state.revision,
        checksum: state.spec.data.derived.checksum };
    })())`);
    check(rolledBackVersion.revision > geometryCommit.after_revision
      && rolledBackVersion.checksum === reBaseline.checksum,
    "rollback creates a new revision without re-solving the pre-commit spec");

    section("22. phase 4/5 graph review, validation, final commit and rollback");
    const mechanismPrepared = await evaluate(`(() => {
      const components = [
        { component_id: "case_shell", label: "Case shell", class: "structural",
          canonical_component: "case",
          dimensions: { "case.diameter_mm": 40.1 },
          evidence: [${JSON.stringify(pngRefId)}], accuracy_status: "inferred" },
        { component_id: "train_wheel", label: "Train wheel", class: "rotating",
          evidence: [${JSON.stringify(pngRefId)}], accuracy_status: "inferred" },
      ];
      const relations = [
        { id: "wheel_support", type: "shaft", source: "case_shell",
          target: "train_wheel", axis: [0, 0, 1],
          evidence: [${JSON.stringify(pngRefId)}], accuracy_status: "inferred" },
      ];
      const componentInput = document.getElementById("reverseMechanismComponents");
      const relationInput = document.getElementById("reverseMechanismRelations");
      if (!componentInput || !relationInput) return false;
      componentInput.value = JSON.stringify(components);
      relationInput.value = JSON.stringify(relations);
      return true;
    })()`);
    check(mechanismPrepared === true, "mechanism form declares components and a constraint");
    await clickSelector("#btnReverseMechanismBuild", "build mechanism graph");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.mechanisms || []).some((item) =>
        item.kind === "re_mechanism" && (item.components || []).length === 2);
    })()`, "declared mechanism graph is persisted");
    const mechanismGraph = await evalJson(`JSON.stringify((() => {
      const rows = (window.WatchCAD.RE.mechanisms || [])
        .filter((item) => item.kind === "re_mechanism");
      return rows[rows.length - 1] || null;
    })())`);
    check(mechanismGraph?.hypothesis_count === 1
      && mechanismGraph.observed_count === 0
      && mechanismGraph.can_mutate_spec === false,
    "unobserved shaft stays a visible hypothesis and cannot mutate the spec");
    const mechanismReviewPrepared = await evaluate(`(() => {
      const graph = document.getElementById("reverseMechanismGraph");
      const type = document.getElementById("reverseMechanismTargetType");
      const target = document.getElementById("reverseMechanismTarget");
      if (!graph || !type || !target) return false;
      graph.value = ${JSON.stringify(mechanismGraph.id)};
      type.value = "relation";
      type.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`);
    check(mechanismReviewPrepared === true, "mechanism graph select exposes the new graph");
    await waitForBoolean(`(() => {
      const target = document.getElementById("reverseMechanismTarget");
      return [...(target?.options || [])]
        .some((option) => option.value === "wheel_support");
    })()`, "constraint review target is populated");
    const constraintReviewed = await evaluate(`(() => {
      const graph = document.getElementById("reverseMechanismGraph");
      const type = document.getElementById("reverseMechanismTargetType");
      const target = document.getElementById("reverseMechanismTarget");
      graph.value = ${JSON.stringify(mechanismGraph.id)};
      type.value = "relation";
      target.value = "wheel_support";
      document.getElementById("reverseMechanismDecision").value = "accept";
      document.getElementById("reverseMechanismObserved").checked = true;
      document.getElementById("reverseMechanismReviewer").value = "bench operator";
      document.getElementById("reverseMechanismNote").value =
        "observed pin in the reference raster";
      document.getElementById("btnReverseMechanismReview").click();
      return true;
    })()`);
    check(constraintReviewed === true, "constraint review form accepts a declared observation");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.mechanisms || []).some((item) =>
        item.kind === "re_mechanism_review" && item.approved === true);
    })()`, "mechanism review is approved and recorded");
    await clickSelector("#btnReverseValidationRun", "run validation");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.validations || []).some((item) =>
        item.kind === "re_validation"
        && item.checksum === window.WatchCAD.STATE.spec.data.derived.checksum);
    })()`, "validation aggregates the current session evidence");
    const validation = await evalJson(`JSON.stringify((() => {
      const rows = (window.WatchCAD.RE.validations || [])
        .filter((item) => item.kind === "re_validation");
      return rows[rows.length - 1] || null;
    })())`);
    check(validation?.final_commit_allowed === true
      && validation.blocked_codes.length === 0
      && validation.required_pending_codes.length === 0,
    "validation allows a final commit when all required stages are satisfied");
    const authorizationPrepared = await evaluate(`(() => {
      const select = document.getElementById("reverseValidationSelect");
      const option = [...(select?.options || [])]
        .find((item) => item.value === ${JSON.stringify(validation.id)});
      if (!option) return false;
      select.value = option.value;
      document.getElementById("reverseValidationReviewer").value = "bench operator";
      document.getElementById("reverseAuthorizationNote").value =
        "reviewed all evidence, constraints and bounded plan";
      document.getElementById("reverseValidationReviewed").checked = true;
      document.getElementById("reverseValidationApproved").checked = true;
      return true;
    })()`);
    check(authorizationPrepared === true, "validation authorization form is rendered");
    await clickSelector("#btnReverseValidationReview", "authorize final commit");
    await waitForBoolean(`(() => {
      const re = window.WatchCAD.RE;
      return re.busy === "" && (re.validations || []).some((item) =>
        item.kind === "re_review" && item.final_commit_authorized === true);
    })()`, "explicit final-commit authorization is stored");
    const authorization = await evalJson(`JSON.stringify((() => {
      const rows = (window.WatchCAD.RE.validations || [])
        .filter((item) => item.kind === "re_review");
      return rows[rows.length - 1] || null;
    })())`);
    const finalPrepared = await evaluate(`(() => {
      const auth = document.getElementById("reverseAuthorizationSelect");
      const plan = document.getElementById("reverseFinalPlanSelect");
      if (![...(auth?.options || [])].some((item) =>
        item.value === ${JSON.stringify(authorization.id)})) return false;
      if (![...(plan?.options || [])].some((item) =>
        item.value === ${JSON.stringify(plan.id)})) return false;
      auth.value = ${JSON.stringify(authorization.id)};
      plan.value = ${JSON.stringify(plan.id)};
      document.getElementById("reverseFinalNote").value =
        "final reviewed reverse-engineering commit";
      document.getElementById("reverseFinalReviewed").checked = true;
      document.getElementById("reverseFinalApproved").checked = true;
      return true;
    })()`);
    check(finalPrepared === true, "final commit form requires authorization and a plan");
    await clickSelector("#btnReverseFinalCommit", "commit canonical design");
    await waitForBoolean(`(() => {
      const state = window.WatchCAD.STATE;
      const re = window.WatchCAD.RE;
      return re.busy === "" && state.revision > ${rolledBackVersion.revision}
        && (re.commits || []).some((item) => item.kind === "re_commit");
    })()`, "final commit creates a new canonical revision");
    const finalCommit = await evalJson(`JSON.stringify((() => {
      const rows = (window.WatchCAD.RE.commits || [])
        .filter((item) => item.kind === "re_commit");
      return rows[rows.length - 1] || null;
    })())`);
    check(finalCommit?.before_checksum === reBaseline.checksum
      && finalCommit.after_checksum !== reBaseline.checksum
      && finalCommit.can_mutate_spec === true,
    "final commit records the reviewed mutation it authorized");
    const finalRollbackPrepared = await evaluate(`(() => {
      const select = document.getElementById("reverseCommitSelect");
      if (![...(select?.options || [])].some((item) =>
        item.value === ${JSON.stringify(finalCommit.id)})) return false;
      select.value = ${JSON.stringify(finalCommit.id)};
      document.getElementById("reverseRollbackNote").value =
        "return to the baseline after the final commit test";
      document.getElementById("reverseRollbackApproved").checked = true;
      return true;
    })()`);
    check(finalRollbackPrepared === true, "final commit is available for rollback");
    await clickSelector("#btnReverseRollback", "roll back final commit");
    await waitForBoolean(`(() => {
      const state = window.WatchCAD.STATE;
      const re = window.WatchCAD.RE;
      return re.busy === ""
        && state.spec.data.derived.checksum === ${JSON.stringify(reBaseline.checksum)}
        && (re.commits || []).some((item) => item.kind === "re_rollback"
          && item.commit_id === ${JSON.stringify(finalCommit.id)}
          && item.checksum_restored === true);
    })()`, "final commit rollback restores the exact baseline checksum");
    await waitForModel(
      `m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
    "viewer catches up with the rolled-back canonical state");
    await evaluate(`window.confirm = window.__wcOriginalConfirm || (() => false); "ok"`);
    await evaluate(`window.setWorkspace("design"); "ok"`);

    section("23. Design Studio research keeps evidence visible and applies only approved fields");
    // Move one documented field away from the published value so the approval
    // path has a real, checkable canonical difference.
    await changeField("case.diameter_mm", 45);
    const intelBaseline = await appState();
    const intelPrepared = await evaluate(`(() => {
      const input = document.getElementById("intelQuery");
      if (!input) return false;
      input.value = "Opera Vantara";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      return true;
    })()`);
    check(intelPrepared === true, "Design Studio exposes a watch-name research field");
    await clickSelector("#btnIntelResearch", "research the named watch");
    await waitForBoolean(
      `window.WatchCAD.INTEL.busy === false
       && window.WatchCAD.INTEL.research?.resolved?.model_id === "jacob-opera-vantara"
       && window.WatchCAD.INTEL.assembly?.kind === "assembly_intelligence"`,
    "research and assembly reports load into Design Studio");
    const intelResearch = await evalJson(`JSON.stringify({
      identity: window.WatchCAD.INTEL.research.identity_status,
      conflicts: (window.WatchCAD.INTEL.research.conflicts || []).map((row) => row.path),
      hypotheses: (window.WatchCAD.INTEL.assembly.hypotheses || {}).hypotheses || [],
      kinematics: window.WatchCAD.INTEL.assembly.kinematics?.status,
      blocked: window.WatchCAD.INTEL.assembly.validation?.blocked || [],
      ops: (window.WatchCAD.INTEL.assembly.spec_ops || [])
        .filter((row) => row.review_required).map((row) => row.path),
      reportId: window.WatchCAD.INTEL.reportId,
    })`);
    check(intelResearch.identity === "documented"
      && intelResearch.conflicts.includes("case.material")
      && intelResearch.conflicts.includes("movement.calibre_id"),
    "research shows unresolved source conflicts instead of selecting a value");
    check(intelResearch.hypotheses.length > 0
      && intelResearch.hypotheses.every((row) => row.confirmed === false
        && row.can_mutate_spec === false),
    "synthesised hidden mechanisms stay explicitly unconfirmed");
    check(intelResearch.kinematics === "pass" && intelResearch.blocked.length === 0
      && intelResearch.ops.includes("case.diameter_mm"),
    "assembly kinematics close and expose the documented diameter edit");
    const intelFindings = await evalJson(
      `JSON.stringify(document.getElementById("intelFindings").innerHTML)`);
    check(intelFindings.includes("mechanism hypothesis")
      && intelFindings.includes("conflict")
      && intelFindings.includes("Kinematics pass"),
    "findings show hypotheses, conflicts and kinematic status in the studio");
    check(await evalJson(
      `JSON.stringify(document.getElementById("intelApply").hidden)`) === false,
    "review controls appear when a documented field differs");

    const firstIntelReport = intelResearch.reportId;
    await clickSelector("#btnIntelSynthesise", "synthesise the mechanism again");
    await waitForBoolean(
      `window.WatchCAD.INTEL.busy === false
       && Boolean(window.WatchCAD.INTEL.reportId)
       && window.WatchCAD.INTEL.reportId !== ${JSON.stringify(firstIntelReport)}`,
    "synthesis creates a fresh persisted assembly report");

    await clickSelector("#btnIntelReports", "load stored intelligence reports");
    await waitForBoolean(
      `window.WatchCAD.INTEL.busy === false
       && (window.WatchCAD.INTEL.reports || []).some((row) => row.kind === "watch_research")
       && (window.WatchCAD.INTEL.reports || []).some((row) => row.kind === "assembly_intelligence")`,
    "research and assembly reports are listed from the store");

    await clickSelector("#btnIntelApply", "attempt apply without approval");
    await waitForBoolean(
      `window.WatchCAD.INTEL.busy === false
       && String(window.WatchCAD.INTEL.error).includes("approved")`,
    "apply refuses an unapproved change");
    check((await appState()).checksum === intelBaseline.checksum,
    "unapproved apply leaves the canonical checksum untouched");

    const intelApproved = await evaluate(`(() => {
      const check = document.getElementById("intelApproved");
      const note = document.getElementById("intelNote");
      if (!check || !note) return false;
      check.checked = true;
      note.value = "sourced diameter reviewed against published evidence";
      return true;
    })()`);
    check(intelApproved === true, "approval form exposes a checkbox and a reason note");
    await clickSelector("#btnIntelApply", "apply the reviewed sourced field");
    await waitForBoolean(
      `window.WatchCAD.INTEL.busy === false
       && Boolean(window.WatchCAD.INTEL.commitId)
       && window.WatchCAD.STATE.spec.data.case.diameter_mm === 49`,
    "approved apply writes the sourced diameter");
    check(await evalJson(
      `JSON.stringify(document.getElementById("btnIntelRollback").hidden)`) === false,
    "apply exposes an exact rollback action");
    await waitForModel(
      `m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
    "applied intelligence reaches the real viewport");

    await clickSelector("#btnIntelRollback", "roll back the reviewed apply");
    await waitForBoolean(
      `window.WatchCAD.INTEL.busy === false
       && window.WatchCAD.INTEL.commitId === ""
       && window.WatchCAD.STATE.spec.data.case.diameter_mm === 45
       && window.WatchCAD.STATE.spec.data.derived.checksum === ${JSON.stringify(intelBaseline.checksum)}`,
    "rollback restores the exact pre-apply specification");
    await waitForModel(
      `m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
    "rolled-back intelligence reaches the real viewport");

    section("24. default Vantara assembly stays enclosed, supported and view-coherent");
    await evaluate(`window.setWorkspace("design"); "ok"`);
    await evaluate(`window.WatchCAD.setStarter("jacob-opera-vantara")`, true);
    await waitForBoolean(
      `String(window.WatchCAD.STATE.spec.data.meta.name).includes("Opera Vantara")
       && window.WatchCAD3D.activeLoads === 0`,
    "pristine Vantara starter is restored in the design workspace");
    const vantaraModel = await waitForModel(
      `m.revision === window.WatchCAD.STATE.revision
       && m.checksum === window.WatchCAD.STATE.spec.data.derived.checksum
       && m.activeLoads === 0`,
    "pristine Vantara GLB reaches the real viewport");
    const vantaraSpec = await evalJson(`JSON.stringify((() => {
      const data = window.WatchCAD.STATE.spec.data;
      return {
        name: data.meta.name,
        diameter: data.case.diameter_mm,
        dialDiameter: data.dial.diameter_mm,
        thickness: data.case.thickness_mm,
        complications: Object.keys(data.movement.complications || {}),
      };
    })())`);
    check(vantaraSpec.diameter === 49 && vantaraSpec.dialDiameter === 44.8
      && vantaraSpec.thickness === 20
      && vantaraSpec.complications.includes("triple-axis-tourbillon")
      && vantaraSpec.complications.includes("music-box"),
    "default reset is the actual Vantara study with both complications");

    const requiredParts = ["case_mid", "bezel", "caseback", "crystal",
      "movement_ring", "movement_seat", "case_inner_wall", "case_mount_post_1",
      "mainplate", "bearing_seat_centre", "arbor_centre", "support_frame_centre",
      "train_bridge", "barrel_bridge", "balance_bridge", "dial",
      "aperture_bezel_1", "complication_enclosure_frame",
      "tourbillon_outer_carrier", "tourbillon_middle_carrier",
      "tourbillon_inner_carrier", "tourbillon_carrier_post", "music_box_drum",
      "music_box_drum_2", "music_box_pin_1_1", "music_box_bearing_left",
      "music_box_bearing_right", "music_box_bearing_left_2",
      "music_box_bearing_right_2", "music_box_base", "music_box_comb_2",
      "music_box_governor_2", "time_subdial", "time_subdial_ring",
      "time_subdial_index_1", "camo_dark", "camo_mid", "camo_light",
      "camo_bright", "hour_hand",
      "vantara_elephant_head", "vantara_elephant_trunk",
      "vantara_elephant_tusk_l", "vantara_stage_gear_upper",
      "vantara_stage_bridge_upper", "vantara_stage_jewel_upper",
      "vantara_lion_body", "vantara_tiger_body", "vantara_piano_body",
      "dial_music_drum_upper_barrel", "dial_music_drum_lower_pave",
      "crown_violin_body", "crown_violin_strings", "pusher",
      "strap_scales_green", "strap_stitching", "buckle_clasp"];
    const sceneNames = new Set(vantaraModel.parts.map((row) => row.name));
    const missingParts = requiredParts.filter((name) => !sceneNames.has(name));
    check(missingParts.length === 0,
      `real GLB contains the complete named assembly${missingParts.length ? `: ${missingParts.join(", ")}` : ""}`);
    const realMeshes = await evalJson(`JSON.stringify([
      "case_inner_wall", "mainplate", "train_bridge", "dial", "aperture_bezel_1",
      "tourbillon_middle_carrier", "music_box_drum", "music_box_drum_2",
      "time_subdial", "camo_dark", "camo_bright", "case_mount_post_1",
    ].map((name) => {
      const mesh = window.WatchCAD3D.scene.getObjectByName(name);
      return {
        name,
        present: Boolean(mesh),
        vertices: mesh?.geometry?.getAttribute?.("position")?.count || 0,
      };
    }))`);
    check(realMeshes.every((row) => row.present && row.vertices > 0),
      "structural parts are real meshes with geometry, not tree labels");

    const sculptMeshes = await evalJson(`JSON.stringify([
      "vantara_figurine_body", "vantara_figurine_head", "vantara_figurine_hair",
      "vantara_lion_body", "vantara_lion_mane", "vantara_tiger_body",
      "vantara_piano_body", "vantara_piano_camo_bright",
      "vantara_piano_tiger_body", "vantara_tiger_head",
      "vantara_plaque_camo_mid", "vantara_plaque_frame",
      "dial_music_drum_upper_barrel", "dial_music_drum_upper_pave",
      "dial_music_drum_upper_caps", "dial_music_drum_lower_barrel",
      "dial_music_drum_lower_pave", "dial_music_drum_lower_bands",
      "vantara_elephant_head", "vantara_elephant_trunk",
      "vantara_elephant_ear_l", "vantara_elephant_tusk_r",
      "vantara_stage_gear_upper", "vantara_stage_bridge_upper",
      "vantara_stage_jewel_upper",
    ].map((name) => {
      const mesh = window.WatchCAD3D.scene.getObjectByName(name);
      const material = mesh?.material;
      return {
        name,
        present: Boolean(mesh),
        vertices: mesh?.geometry?.getAttribute?.("position")?.count || 0,
        hasMap: Boolean(material?.map),
        textureMode: String(material?.userData?.textureArt || ""),
        color: material?.color?.getHexString?.() || "",
      };
    }))`);
    check(sculptMeshes.length === 25 && sculptMeshes.every((row) =>
      row.present && row.vertices > 20 && !row.hasMap
      && row.textureMode === "" && row.color.length === 6),
    "Vantara scene subjects, elephant crest and stage parts are real multi-part 3-D meshes with no pasted maps");
    const sculptSummary = await evalJson(`JSON.stringify((() => {
      const names = [];
      window.WatchCAD3D.scene.traverse((node) => {
        if (!node.isMesh || !node.name) return;
        if (node.name.startsWith("vantara_") || node.name.startsWith("dial_music_drum_")) {
          names.push(node.name);
        }
      });
      const colours = new Set();
      let mapped = 0;
      let verts = 0;
      for (const name of names) {
        const mesh = window.WatchCAD3D.scene.getObjectByName(name);
        if (!mesh) continue;
        if (mesh.material?.map) mapped += 1;
        if (mesh.material?.color) colours.add(mesh.material.color.getHexString());
        verts += mesh.geometry?.getAttribute?.("position")?.count || 0;
      }
      return { names: names.length, colours: colours.size, mapped, verts };
    })())`);
    check(sculptSummary.names >= 100 && sculptSummary.colours >= 20
      && sculptSummary.mapped === 0 && sculptSummary.verts >= 30000,
    `Vantara sculpt/drum/stage geometry uses many coloured solid parts without image maps: ${JSON.stringify(sculptSummary)}`);

    const partBounds = (name) =>
      (vantaraModel.parts.find((row) => row.name === name) || {}).bounds;
    const stack = await evalJson(`JSON.stringify(window.WatchCAD.STATE.spec.data.derived.stack)`);
    const domeR = Number(stack.crystal_dome_sphere_radius_mm);
    const domeCz = Number(stack.crystal_dome_sphere_center_z_mm);
    const crystalBox = partBounds("crystal");
    check(Number.isFinite(domeR) && domeR > 20 && Number.isFinite(domeCz)
      && Number(stack.crystal_dome_height_mm) === 5.5
      && Number(stack.z_crystal_rim) === 14.25
      && Number(stack.z_crystal_bottom) === 18.8
      && crystalBox && crystalBox.max[2] - crystalBox.min[2] > 5.0,
    "the Vantara crystal is a real tall spherical dome, not a flat disc");
    const domeClearance = await evalJson(`JSON.stringify((() => {
      const stack = window.WatchCAD.STATE.spec.data.derived.stack;
      const R = Number(stack.crystal_dome_sphere_radius_mm);
      const cz = Number(stack.crystal_dome_sphere_center_z_mm);
      const skip = new Set(["crystal", "case_mid", "bezel", "caseback",
        "crown", "crown_tube", "crown_cap", "crown_grip", "pusher",
        "strap", "buckle"]);
      const worst = { gap: Infinity, name: "", r: 0, z: 0, checked: 0 };
      const offending = [];
      window.WatchCAD3D.scene.traverse((node) => {
        if (!node.isMesh || !node.geometry) return;
        const name = String(node.name || "");
        const role = String(node.userData?.role || "part");
        if (skip.has(name) || name.startsWith("rehaut") || name.startsWith("lug")
          || name.startsWith("spring_bar") || name.startsWith("crown")
          || name.startsWith("strap") || name.startsWith("buckle")
          || !["movement", "complication", "hand", "dial", "custom"].includes(role)) return;
        const pos = node.geometry.getAttribute("position");
        if (!pos) return;
        for (let i = 0; i < pos.count; i += 1) {
          const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i);
          const r = Math.hypot(x, y);
          const surface = r < R ? cz + Math.sqrt(R * R - r * r) : -1e9;
          const gap = surface - z;
          worst.checked += 1;
          if (gap < worst.gap) {
            worst.gap = gap; worst.name = name; worst.r = r; worst.z = z;
          }
          if (gap < 0.05 && offending.length < 12
            && !offending.includes(name)) offending.push(name);
        }
      });
      return { worst, offending };
    })())`);
    check(Number.isFinite(domeClearance.worst.gap)
      && domeClearance.worst.gap >= 0.05 - 1e-6
      && domeClearance.offending.length === 0,
    `every dial-stage vertex clears the spherical inner sapphire cap: ${JSON.stringify(domeClearance)}`);
    const dialBottom = partBounds("dial")?.min?.[2];
    const enclosedNames = [
      "tourbillon_outer_carrier", "tourbillon_middle_carrier",
      "tourbillon_inner_carrier", "tourbillon_balance", "tourbillon_upright_shaft",
      "music_box_drum", "music_box_drum_2", "music_box_comb", "music_box_comb_2",
      "music_box_governor", "music_box_governor_2", "music_box_base",
    ];
    const protruding = enclosedNames.filter((name) => {
      const box = partBounds(name);
      return !box || box.max[2] >= dialBottom - 0.1;
    });
    check(Number.isFinite(dialBottom) && protruding.length === 0,
    `every complication stays below the dial${protruding.length ? `: ${protruding.join(", ")}` : ""}`);

    const sculptLift = await evalJson(`JSON.stringify((() => {
      const box = (name) => {
        const node = window.WatchCAD3D.scene.getObjectByName(name);
        if (!node) return null;
        const b = node.userData.geometryBounds
          || (node.geometry?.computeBoundingBox?.(), node.geometry?.boundingBox);
        if (!b) return null;
        const low = Array.isArray(b.min) ? b.min[2] : b.min?.z;
        const high = Array.isArray(b.max) ? b.max[2] : b.max?.z;
        return Number.isFinite(low) && Number.isFinite(high)
          ? { minZ: low, maxZ: high } : null;
      };
      return {
        camoDark: box("camo_dark"), camoBright: box("camo_bright"),
        subdial: box("time_subdial"),
        elephantHead: box("vantara_elephant_head"),
        elephantTrunk: box("vantara_elephant_trunk"),
        stageBridge: box("vantara_stage_bridge_upper"),
        stageJewel: box("vantara_stage_jewel_upper"),
        pianoBody: box("vantara_piano_body"),
        lionBody: box("vantara_lion_body"),
        violinBody: box("crown_violin_body"),
      };
    })())`);
    check(sculptLift.camoDark && sculptLift.camoDark.maxZ - sculptLift.camoDark.minZ >= 0.15
      && sculptLift.camoBright.maxZ - sculptLift.camoBright.minZ >= 0.15
      && sculptLift.elephantHead && sculptLift.elephantHead.maxZ - sculptLift.elephantHead.minZ > 0.45
      && sculptLift.elephantTrunk && sculptLift.elephantTrunk.maxZ - sculptLift.elephantTrunk.minZ > 0.15
      && sculptLift.stageBridge && sculptLift.stageBridge.maxZ - sculptLift.stageBridge.minZ > 0.04
      && sculptLift.stageJewel && sculptLift.stageJewel.maxZ - sculptLift.stageJewel.minZ > 0.04
      && sculptLift.pianoBody && sculptLift.pianoBody.maxZ - sculptLift.pianoBody.minZ > 0.5
      && sculptLift.lionBody && sculptLift.lionBody.maxZ - sculptLift.lionBody.minZ > 0.4
      && sculptLift.violinBody && Math.abs(sculptLift.violinBody.maxZ - sculptLift.violinBody.minZ) > 0.5,
    `raised baguettes, elephant crest, stage, figurines and crown violin have real 3-D relief: ${JSON.stringify(sculptLift)}`);

    const materialMarkers = await evalJson(`JSON.stringify((() => {
      const dial = window.WatchCAD3D.scene.getObjectByName("dial");
      const elephant = window.WatchCAD3D.scene.getObjectByName("vantara_elephant_head");
      const stage = window.WatchCAD3D.scene.getObjectByName("vantara_stage_bridge_upper");
      const strap = window.WatchCAD3D.scene.getObjectByName("strap_scales_green");
      const crystal = window.WatchCAD3D.scene.getObjectByName("crystal");
      const extras = (mesh) => mesh?.material?.userData?.sourceExtras || {};
      return {
        series: extras(dial).visual_series || "",
        dialArt: Boolean(dial?.material?.map) || Boolean(extras(dial).dial_art),
        elephantMap: Boolean(elephant?.material?.map),
        stageMap: Boolean(stage?.material?.map),
        strapMap: Boolean(strap?.material?.map),
        elephantSeries: extras(elephant).visual_series || "",
        strapSeries: extras(strap).visual_series || "",
        crystalTransparent: Boolean(crystal?.material?.transparent),
        dialColor: dial?.material?.color?.getHexString?.() || "",
      };
    })())`);
    check(materialMarkers.series === "vantara"
      && materialMarkers.elephantSeries === "vantara"
      && materialMarkers.strapSeries === "vantara"
      && !materialMarkers.dialArt && !materialMarkers.elephantMap
      && !materialMarkers.stageMap && !materialMarkers.strapMap
      && materialMarkers.crystalTransparent
      && materialMarkers.dialColor === "06090b",
    `Vantara uses volumetric geometry and physical materials instead of a painted dial canvas: ${JSON.stringify(materialMarkers)}`);

    const centreXY = (name) => {
      const box = partBounds(name);
      return box ? [(box.min[0] + box.max[0]) / 2,
        (box.min[1] + box.max[1]) / 2] : null;
    };
    const nearXY = (actual, expected, tolerance = 0.2) =>
      Array.isArray(actual) && Math.hypot(
        actual[0] - expected[0], actual[1] - expected[1]) <= tolerance;
    const dialR = vantaraSpec.dialDiameter / 2;
    const tourbillonXY = centreXY("tourbillon_outer_carrier");
    const drumOneXY = centreXY("music_box_drum");
    const drumTwoXY = centreXY("music_box_drum_2");
    const subdialXY = centreXY("time_subdial");
    const handXY = centreXY("hour_hand");
    // The presentation dial is intentionally narrower than the canonical
    // diameter, so derive its radius from the built 12 o'clock subdial rather
    // than assuming the drawing diameter is the visible opening.
    const displayR = Array.isArray(subdialXY) ? subdialXY[1] / 0.54 : NaN;
    // Source reporting places the time subdial at 12, the triple-axis flying
    // tourbillon at 6 and the twin music-box drums low and either side of it.
    // Exact coordinates are unpublished; these are the declared inferred
    // presentation anchors used by the geometry builder.
    check(Number.isFinite(displayR) && displayR > 0
      && displayR < dialR
      && nearXY(tourbillonXY, [0, -displayR * 0.52])
      && nearXY(drumOneXY, [-displayR * 0.30, -displayR * 0.34])
      && nearXY(drumTwoXY, [displayR * 0.30, -displayR * 0.34])
      && nearXY(subdialXY, [0, displayR * 0.54])
      && nearXY(handXY, subdialXY, 1.0),
    "central tourbillon, twin music-box drums and off-centre time dial occupy the Vantara layout");

    const visualDetailNames = ["time_subdial", "time_subdial_ring",
      "time_subdial_index_1", "camo_dark", "camo_mid", "camo_light",
      "camo_bright"];
    const visualDetails = await evalJson(`JSON.stringify([
      "time_subdial", "time_subdial_ring", "time_subdial_index_1",
      "camo_dark", "camo_mid", "camo_light", "camo_bright",
    ].map((name) => {
      const mesh = window.WatchCAD3D.scene.getObjectByName(name);
      return {
        name,
        vertices: mesh?.geometry?.getAttribute?.("position")?.count || 0,
      };
    }))`);
    const visualOutside = visualDetailNames.filter((name) => {
      const box = partBounds(name);
      return !box || !Number.isFinite(box.max?.[2])
        || box.max[2] >= Number(stack.z_hands_bottom)
        || (name.startsWith("camo_") && box.max[2] - box.min[2] < 0.15);
    });
    check(visualDetails.every((row) => row.vertices > 0)
      && visualOutside.length === 0,
    `camouflage and time-dial details are raised 3-D bags under the hand stack${visualOutside.length ? `: ${visualOutside.join(", ")}` : ""}`);
    check(partBounds("aperture_bezel_1")?.max?.[2] < Number(stack.z_hands_bottom)
      && partBounds("aperture_bezel_1")?.max?.[2] < Number(stack.crystal_dome_height_mm) + 18,
      "the real dial aperture bezel clears the hand stack and dome");
    check(partBounds("case_inner_wall")?.max?.[2] > partBounds("movement_seat")?.max?.[2],
      "the case wall encloses the mounted movement");

    await evaluate(`(() => {
      const input = document.getElementById("intelQuery");
      if (!input) return false;
      input.value = "Opera Vantara";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      return true;
    })()`);
    await clickSelector("#btnIntelResearch",
      "load canonical assembly view manifests for Vantara");
    await waitForBoolean(
      `window.WatchCAD.INTEL.busy === false
       && (window.WatchCAD.INTEL.assembly?.assembly?.views || []).length === 4`,
    "four canonical view manifests arrive through the existing studio path");
    const canonicalViews = await evalJson(`JSON.stringify(
      window.WatchCAD.INTEL.assembly.assembly.views.map((view) => ({
        id: view.id, status: view.status, groups: view.visible_groups.length,
        hidden: view.hidden_groups.length, clip: view.clip,
        offsets: view.offsets_mm,
      })))`);
    check(canonicalViews.map((row) => row.id).join(",") === "front,rear,section,exploded"
      && canonicalViews.every((row) => row.status === "canonical"
        && row.hidden === 0 && row.groups >= 6),
    "front, rear, section and exploded manifests expose every group");

    const sampledViews = {};
    for (const name of ["front", "rear", "section", "exploded"]) {
      await clickSelector(`#viewportToolbar [data-view="${name}"]`,
        `${name} toolbar view`);
      await waitForBoolean(
        `window.WatchCAD3D.assemblyViewState().id === ${JSON.stringify(name)}
         && window.WatchCAD3D.modelSnapshot().assemblyView.applied`,
      `${name} manifest reaches the viewer`);
      // Isolate the manifest effects from the 2D fallback's explode value.
      await evaluate(`window.WatchCAD3D.setExplode(0); "ok"`);
      const probe = await evalJson(`JSON.stringify((() => {
        const sample = (partName) => {
          const mesh = window.WatchCAD3D.scene.getObjectByName(partName);
          return mesh ? {
            name: partName,
            visible: Boolean(mesh.visible),
            x: mesh.position.x, y: mesh.position.y, z: mesh.position.z,
            base: mesh.userData.motionCenter
              ? mesh.userData.motionCenter.toArray() : [0, 0, 0],
            clipping: (mesh.material?.clippingPlanes || []).length,
            normalY: mesh.material?.clippingPlanes?.[0]?.normal?.y ?? null,
            constant: mesh.material?.clippingPlanes?.[0]?.constant ?? null,
          } : null;
        };
        return {
          view: window.WatchCAD3D.assemblyViewState(),
          camera: window.WatchCAD3D.cameraState(),
          samples: ["case_mid", "mainplate", "tourbillon_outer_carrier", "dial",
            "hour_hand", "crystal", "strap"].map(sample),
        };
      })())`);
      const samples = Object.fromEntries(probe.samples.map((row) => [row.name, row]));
      check(probe.view.visibleGroups.length >= 6
        && probe.view.hiddenGroups.length === 0
        && Object.values(samples).every((row) => row && row.visible),
      `${name} view keeps every structural group visible`);
      const clipCount = name === "section" ? 1 : 0;
      check(Object.values(samples).every((row) => row.clipping === clipCount),
        `${name} view applies ${clipCount ? "the section plane" : "no clipping"}`);
      if (name === "section") {
        check(probe.view.clip?.axis === "y" && probe.view.clip?.at_mm === 0
          && samples.dial.normalY === 1 && Math.abs(samples.dial.constant) < 1e-6,
        "section plane is the canonical y=0 cut");
      } else {
        check(probe.view.clip === null, `${name} view has no section plane`);
      }
      for (const row of Object.values(samples)) {
        const group = row.name === "case_mid" ? "Case"
          : row.name === "mainplate" ? "Movement"
            : row.name === "tourbillon_outer_carrier" ? "Complications"
              : row.name === "dial" ? "Dial"
                : row.name === "hour_hand" ? "Hands"
                  : row.name === "crystal" ? "Crystal" : "Strap";
        const offset = probe.view.offsets_mm[group] || [0, 0, 0];
        check(Math.abs(row.x - row.base[0] - offset[0]) < 1e-3
          && Math.abs(row.y - row.base[1] - offset[1]) < 1e-3
          && Math.abs(row.z - row.base[2] - offset[2]) < 1e-3,
        `${name} places ${group} at its manifest offset relative to its motion pivot`);
      }
      const pixels = await pixelSummary();
      check(pixels && pixels.glError === 0 && pixels.opaque > 500
        && pixels.lit > 200 && pixels.colourBuckets > 6,
      `${name} renders lit, coloured WebGL geometry (${pixels ? pixels.opaque : 0} sampled pixels)`);
      sampledViews[name] = { camera: probe.camera, pixels };
    }
    const cameraPositions = Object.values(sampledViews)
      .map((row) => JSON.stringify(row.camera.position));
    check(new Set(cameraPositions).size === 4,
      "front, rear, section and exploded use four distinct real cameras");
    const pixelHashes = Object.entries(sampledViews)
      .map(([name, row]) => ({ name, hash: row.pixels.hash }));
    check(new Set(pixelHashes.map((row) => row.hash)).size === 4,
      `all four rendered frames differ at the pixel level (${pixelHashes.map((row) => `${row.name}:${row.hash}`).join(" ")})`);
    const frontPixels = sampledViews.front.pixels;
    check(frontPixels.greenish > 0 && frontPixels.goldish > 0,
      `front view renders green and warm accent pixels (${frontPixels.greenish} green, ${frontPixels.goldish} warm)`);

    section("25. inferred motion animates real meshes without changing the design");
    await clickSelector('#viewportToolbar [data-view="front"]',
      "front view before motion check");
    await waitForBoolean(
      `window.WatchCAD3D.assemblyViewState().id === "front"
       && window.WatchCAD3D.activeLoads === 0`,
    "front view is settled before motion");
    await evaluate(`(() => {
      window.WatchCAD3D.setExplode(0);
      window.__wcEvents = [];
      return "ok";
    })()`);
    const motionProbe = `JSON.stringify((() => {
      const q = (name) => {
        const mesh = window.WatchCAD3D.scene.getObjectByName(name);
        return mesh ? mesh.quaternion.toArray() : null;
      };
      const snap = window.WatchCAD3D.modelSnapshot();
      return {
        motion: window.WatchCAD3D.getMotion?.() || null,
        checksum: snap.checksum,
        revision: snap.revision,
        fingerprints: snap.parts.slice(0, 8).map((part) => part.fingerprint),
        moving: ["barrel_wheel", "escape_wheel", "tourbillon_outer_carrier",
          "tourbillon_middle_carrier", "music_box_drum", "music_box_drum_2"]
          .map((name) => ({ name, q: q(name) })),
        static: ["case_mid", "crystal", "dial", "time_subdial"]
          .map((name) => ({ name, q: q(name) })),
        pressed: document.getElementById("btnMotion")?.getAttribute("aria-pressed"),
      };
    })())`;
    const qChanged = (before, after) => Array.isArray(before) && Array.isArray(after)
      && before.some((value, index) => Math.abs(value - after[index]) > 1e-4);
    const qSame = (before, after) => Array.isArray(before) && Array.isArray(after)
      && before.every((value, index) => Math.abs(value - after[index]) < 1e-6);

    const motionBefore = await evalJson(motionProbe);
    check(motionBefore.motion?.enabled === false
      && motionBefore.motion.count >= 20 && motionBefore.motion.status === "inferred",
    `motion starts disabled with ${motionBefore.motion?.count || 0} inferred parts`);
    const stillBefore = await pixelSummary();
    await clickSelector("#btnMotion", "enable inferred motion from the toolbar");
    await waitForBoolean("window.WatchCAD3D.getMotion?.().enabled === true",
      "toolbar enables the real viewer motion loop");
    await delay(700);
    const motionDuring = await evalJson(motionProbe);
    const stillDuring = await pixelSummary();
    check(motionDuring.motion.time > 0.1 && motionDuring.pressed === "true",
      `motion clock advances (${motionDuring.motion.time}s) and the toolbar shows its state`);
    const changed = motionBefore.moving
      .filter((row) => qChanged(row.q, motionDuring.moving.find((item) => item.name === row.name)?.q));
    check(changed.length === motionBefore.moving.length,
      `all sampled gears and complications rotate in the live Three.js scene (${changed.length}/${motionBefore.moving.length})`);
    check(motionBefore.static.every((row) => qSame(
      row.q, motionDuring.static.find((item) => item.name === row.name)?.q)),
    "static case, crystal and dial quaternions do not move");
    check(motionDuring.checksum === motionBefore.checksum
      && motionDuring.revision === motionBefore.revision
      && JSON.stringify(motionDuring.fingerprints) === JSON.stringify(motionBefore.fingerprints),
    "motion leaves the canonical checksum, revision and geometry fingerprints untouched");
    check(stillBefore.glError === 0 && stillDuring.glError === 0
      && stillBefore.hash !== stillDuring.hash,
    `live WebGL framebuffer changes while animating (${stillBefore.hash} → ${stillDuring.hash})`);
    const motionEnableEvents = await events();
    check(motionEnableEvents.some((entry) => entry.type === "watchcad:motion"
      && entry.detail?.enabled === true && entry.detail.status === "inferred"),
    "enabling motion emits the inferred-motion browser event");

    await clickSelector("#btnMotion", "disable inferred motion from the toolbar");
    await waitForBoolean("window.WatchCAD3D.getMotion?.().enabled === false",
      "toolbar stops the real viewer motion loop");
    await delay(120);
    const motionAfter = await evalJson(motionProbe);
    check(motionBefore.moving.every((row) => qSame(
      row.q, motionAfter.moving.find((item) => item.name === row.name)?.q)),
    "stopping motion restores the exact static transforms");
    check(motionAfter.checksum === motionBefore.checksum
      && motionAfter.motion.time === 0 && motionAfter.pressed === "false",
    "motion stop resets the clock without changing the model");
    const motionDisableEvents = await events();
    check(motionDisableEvents.some((entry) => entry.type === "watchcad:motion"
      && entry.detail?.enabled === false),
    "disabling motion emits the browser event");

    section("resource disposal, listener stability and idle rendering");
    const perfBefore = await resources();
    for (let index = 0; index < 6; index += 1) {
      await changeField("case.diameter_mm", 40 + (index % 5));
    }
    const perfAfter = await resources();
    check(perfAfter.disposedGeometries > perfBefore.disposedGeometries,
      `old geometries disposed (${perfBefore.disposedGeometries} → ${perfAfter.disposedGeometries})`);
    check(perfAfter.disposedMaterials > perfBefore.disposedMaterials,
      `old materials disposed (${perfBefore.disposedMaterials} → ${perfAfter.disposedMaterials})`);
    check(perfAfter.textureCache === perfBefore.textureCache
      && perfAfter.cachedTexturesReferenced > 0,
    "shared texture cache survives model replacement while still referenced");
    check(perfAfter.geometries === perfBefore.geometries,
      "live scene resource count stays stable across six replacements");
    check(JSON.stringify(perfAfter.listeners) === JSON.stringify(perfBefore.listeners),
      "event listeners do not accumulate across model loads");

    await delay(500);
    const idleBefore = await resources();
    await delay(800);
    const idleAfter = await resources();
    check(idleBefore.frames === idleAfter.frames
      && idleBefore.renders === idleAfter.renders,
    "idle viewer schedules no frames or renders");

    const afterUnload = await evalJson(`JSON.stringify((() => {
      window.dispatchEvent(new Event("pagehide"));
      return window.WatchCAD3D.resourceStats();
    })())`);
    check(afterUnload.disposed && afterUnload.textureCache === 0
      && afterUnload.disposedTextures > 0 && !afterUnload.framePending,
    "pagehide disposes textures, WebGL resources and pending frames");
    check(Object.keys(afterUnload.listeners).length === 0,
      "pagehide removes every viewer listener");
  } catch (error) {
    failures.push(`test harness: ${error.message}`);
    console.error(`\nHARNESS ERROR: ${error.stack || error.message}`);
    if (server?.stderr?.__text) console.error(`\nserver log:\n${server.stderr.__text}`);
    if (firefox?.stderr?.__text) console.error(`\nfirefox log:\n${firefox.stderr.__text}`);
  } finally {
    if (bidi) {
      await bidi.end();
      try { bidi.socket.close(); } catch { /* already closed */ }
    }
    if (firefox && !firefox.killed) firefox.kill("SIGTERM");
    if (server && !server.killed) server.kill("SIGTERM");
    if (scratch && process.env.WATCHCAD_KEEP_OPEN !== "1") {
      fs.rmSync(scratch, { recursive: true, force: true });
    }
    console.log(`\n${failures.length ? `${failures.length} failure(s)` : "all real-browser checks passed"}`);
    if (failures.length) process.exitCode = 1;
  }
})();
