/* watchcad 3D viewer — Three.js, physically based materials and IBL.
 *
 * The viewer is an ES module so the classic app.js (and its headless smoke
 * harness) keeps working without a module loader.  It renders the same solved
 * scene the server exports as glTF: every part, colour and material role comes
 * from /api/model.glb, so the picture is a projection of structured design
 * data — not a generated image.
 *
 * Performance: capped device pixel ratio, a single directional shadow map,
 * on-demand rendering while the camera is still, and no post-processing.
 * If WebGL is unavailable the module leaves the existing 2D canvas untouched.
 */
import * as THREE from "./vendor/three.module.js";
import { OrbitControls } from "./vendor/addons/controls/OrbitControls.js";
import { GLTFLoader } from "./vendor/addons/loaders/GLTFLoader.js";
import { RoomEnvironment } from "./vendor/addons/environments/RoomEnvironment.js";

const canvas = document.getElementById("viewer3d");

function stored(key, fallback) {
  try { return window.localStorage?.getItem(key) || fallback; } catch { return fallback; }
}

const QUALITY = {
  low: { pixelRatio: 1.0, shadows: false, shadowMap: 512, texture: 0,
    dialTexture: 512, normal: false, env: 0.85, exposure: 1.0 },
  medium: { pixelRatio: 1.35, shadows: true, shadowMap: 1024, texture: 256,
    dialTexture: 768, normal: true, env: 1.0, exposure: 1.03 },
  high: { pixelRatio: 1.9, shadows: true, shadowMap: 2048, texture: 512,
    dialTexture: 1024, normal: true, env: 1.15, exposure: 1.06 },
  // Photo preset: 2K dial/bezel prints, 1K finish bump, a 4K shadow map and a
  // denser mesh (the server tessellates B-rep features at 0.03 mm).  It is
  // deliberately opt-in: software WebGL can be slow at this resolution.
  ultra: { pixelRatio: 2.2, shadows: true, shadowMap: 4096, texture: 1024,
    dialTexture: 2048, normal: true, env: 1.28, exposure: 1.02 },
};

const BACKGROUNDS = {
  studio: { color: null, css: "", note: "studio" },
  light: { color: 0xe9edf2, css: "", note: "light" },
  dark: { color: 0x14181d, css: "", note: "dark" },
  blueprint: { color: 0x0d2137, css: "", note: "blueprint" },
};

/* Canonical assembly views.  The server's assembly manifest can override any
   of these fields through setAssemblyView(); the presets keep the toolbar and
   headless smoke harness usable before /api/intelligence/assembly is loaded. */
const ASSEMBLY_VIEWS = {
  front: { id: "front", visible_groups: null, hidden_groups: [], clip: null,
    offsets_mm: {}, camera: { direction: [0, 0, 1], target: [0, 0, 0] } },
  rear: { id: "rear", visible_groups: null, hidden_groups: [], clip: null,
    offsets_mm: {}, camera: { direction: [0, 0, -1], target: [0, 0, 0] } },
  section: { id: "section", visible_groups: null, hidden_groups: [],
    clip: { axis: "y", at_mm: 0 }, offsets_mm: {},
    camera: { direction: [1, 0, 0], target: [0, 0, 0] } },
  exploded: { id: "exploded", visible_groups: null, hidden_groups: [], clip: null,
    offsets_mm: { Case: [0, 0, -6], Movement: [0, 0, 0],
      Complications: [0, 0, 3], Dial: [0, 0, 7], Hands: [0, 0, 9],
      Crystal: [0, 0, 12], Strap: [0, 14, 0] },
    camera: { direction: [0.7, 0.7, -0.5], target: [0, 0, 0] } },
};

function envIntensity(role) {
  const scale = Number(QUALITY[S.quality]?.env ?? 1);
  const base = role === "dial" ? 0.7 : role === "crystal" ? 1.25 : 1.05;
  return base * scale;
}

function qualityExposure() {
  const base = Number(QUALITY[S.quality]?.exposure ?? 1);
  return S.watchArt === "vantara" ? base * 1.12 : base;
}

const S = {
  renderer: null,
  scene: null,
  camera: null,
  perspective: null,
  controls: null,
  projection: "perspective",
  fov: 32,
  aspect: 1,
  orthoHalfHeight: 30,
  wireframe: false,
  root: null,
  watchArt: "",
  env: null,
  loader: new GLTFLoader(),
  parts: [],
  groups: new Map(),
  tree: {},
  bounds: null,
  center: new THREE.Vector3(),
  radius: 25,
  explode: 0,
  hidden: new Set(),
  hiddenParts: new Set(),
  isolate: null,
  isolateParts: null,
  highlightParts: new Set(),
  selected: null,
  assemblyView: null,
  motion: { enabled: false, time: 0, last: 0, parts: [], count: 0 },
  view: "three",
  frame: 0,
  token: 0,
  // The newest request always owns the token.  ``activeLoad`` is the only job
  // allowed to install; ``pendingLoad`` is the newest request that superseded
  // it, so a burst of edits coalesces into one final load.
  activeLoad: null,
  pendingLoad: null,
  expectedRevision: 0,
  expectedChecksum: "",
  expectedModificationId: "",
  expectedSession: "",
  expectedPreview: false,
  expectedPreviewId: "",
  loaded: {
    session: "", revision: 0, checksum: "", generation: 0,
    modificationId: "", preview: false, previewId: "",
  },
  lastEmbeddedIdentity: emptyIdentity(),
  loadStats: { started: 0, installed: 0, stale: 0, errors: 0, sessionResets: 0 },
  stats: {
    frames: 0, renders: 0, disposedGeometries: 0,
    disposedMaterials: 0, disposedTextures: 0,
  },
  listeners: [],
  resizeObserver: null,
  disposed: false,
  shadowPlane: null,
  dirty: true,
  quality: stored("watchcad.renderQuality", "high"),
  background: stored("watchcad.background", "studio"),
  textureCache: new Map(),
  modelUrl: "",
};

if (!QUALITY[S.quality]) S.quality = "high";
if (!BACKGROUNDS[S.background]) S.background = "studio";

function sessionId() {
  try {
    // app.js creates the browser session before /api/state arrives; using its
    // helper keeps the viewer header identical to every other API request.
    return window.currentSession?.()
      || window.localStorage?.getItem("watchcad.session") || "default";
  } catch {
    return "default";
  }
}

function emit(name, detail) {
  try { window.dispatchEvent(new CustomEvent(name, { detail })); } catch { /* no events */ }
}

/* Every listener the viewer owns is tracked so pagehide can remove all of them
   and browser tests can prove repeated model swaps do not accumulate any. */
function track(target, type, fn, options) {
  if (!target?.addEventListener) return;
  target.addEventListener(type, fn, options);
  S.listeners.push({ target, type, fn, options });
}

function untrackAll() {
  for (const entry of S.listeners) {
    try { entry.target.removeEventListener(entry.type, entry.fn, entry.options); }
    catch { /* already gone */ }
  }
  S.listeners.length = 0;
}

function listenerCounts() {
  const counts = {};
  for (const entry of S.listeners) counts[entry.type] = (counts[entry.type] || 0) + 1;
  return counts;
}

function setStatus(text) {
  const node = document.getElementById("viewerInfo");
  if (node) node.textContent = text;
}

function init() {
  if (!canvas) return false;
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      powerPreference: "high-performance",
    });
  } catch (error) {
    console.warn("WebGL unavailable, keeping the 2D renderer", error);
    window.WatchCAD3D = { available: false, reason: String(error?.message || error) };
    return false;
  }

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1,
    QUALITY[S.quality]?.pixelRatio || 1.9));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = QUALITY[S.quality]?.exposure || 1.05;
  renderer.shadowMap.enabled = Boolean(QUALITY[S.quality]?.shadows);
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.setClearColor(0x000000, 0);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(32, 1, 0.4, 4000);
  camera.up.set(0, 0, 1);

  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.075;
  controls.rotateSpeed = 0.62;
  controls.zoomSpeed = 0.8;
  controls.panSpeed = 0.7;
  controls.minDistance = 6;
  controls.maxDistance = 900;
  controls.screenSpacePanning = true;
  controls.zoomToCursor = false;
  track(controls, "change", () => requestRender());

  const key = new THREE.DirectionalLight(0xfff3df, 3.1);
  key.position.set(-60, -70, 110);
  key.castShadow = true;
  key.shadow.mapSize.set(QUALITY[S.quality]?.shadowMap || 1024,
    QUALITY[S.quality]?.shadowMap || 1024);
  key.shadow.bias = -0.0008;
  key.shadow.normalBias = 0.4;
  scene.add(key);
  scene.add(key.target);

  const rim = new THREE.DirectionalLight(0xbfd6ff, 1.25);
  rim.position.set(70, 40, 55);
  scene.add(rim);

  const fill = new THREE.HemisphereLight(0xeaf2ff, 0x59616b, 0.9);
  scene.add(fill);

  // A soft fill from below the watch, so the caseback side is lit when the
  // viewer is turned over to inspect the wheel train.  Without it the exposed
  // movement reads as a dark silhouette under the dial-side key light.
  const casebackFill = new THREE.DirectionalLight(0xfff0d8, 1.7);
  casebackFill.position.set(-35, 45, -95);
  scene.add(casebackFill);

  const pmrem = new THREE.PMREMGenerator(renderer);
  pmrem.compileEquirectangularShader();
  const envScene = new RoomEnvironment();
  const env = pmrem.fromScene(envScene, 0.04);
  scene.environment = env.texture;
  pmrem.dispose();
  envScene.dispose?.();

  S.renderer = renderer;
  S.scene = scene;
  S.camera = camera;
  S.perspective = camera;
  S.fov = camera.fov;
  S.controls = controls;
  S.keyLight = key;
  S.env = env;
  S.scene.background = BACKGROUNDS[S.background]?.color != null
    ? new THREE.Color(BACKGROUNDS[S.background].color) : null;

  document.body.classList.add("webgl3d");
  bindEvents();
  resize();
  placeCamera("three", true);
  requestRender(true);

  window.WatchCAD3D = {
    available: true,
    get ready() { return Boolean(S.root); },
    get scene() { return S.scene; },
    load: () => load(),
    reload: () => load(),
    setView: (name) => placeCamera(name, true),
    setAssemblyView: (view) => setAssemblyView(view),
    assemblyViewState: () => assemblyViewState(),
    setExplode: (value) => setExplode(value),
    setVisibility: (state) => setVisibility(state),
    setProjection: (mode) => setProjection(mode),
    getProjection: () => S.projection,
    setWireframe: (on) => setWireframe(on),
    getWireframe: () => S.wireframe,
    setMotion: (value) => setMotion(value),
    getMotion: () => motionState(),
    resetMotion: () => setMotion(false),
    screenshot: (filename) => screenshot(filename),
    visibilityState: () => visibilityState(),
    selectPart: (name) => selectByName(name),
    clearSelection: () => selectByName(null),
    cameraState: () => cameraState(),
    projectPoint: (world) => projectPoint(world),
    pointerPoint: (clientX, clientY) => pointerPoint(clientX, clientY),
    zoomAt: (clientX, clientY, factor) => zoomAt(clientX, clientY, factor),
    setQuality: (name) => setQuality(name),
    setModelUrl: (url, meta) => {
      setExpectedFromDetail({ ...(meta || {}), session: meta?.session || sessionId() },
        String(url || ""));
      load();
    },
    get loadedRevision() { return S.loaded.revision; },
    get loadedGeneration() { return S.loaded.generation; },
    get identity() { return { ...S.loaded }; },
    get expected() {
      return {
        session: S.expectedSession, revision: S.expectedRevision,
        checksum: S.expectedChecksum, generation: S.loaded.generation,
        modificationId: S.expectedModificationId,
        preview: S.expectedPreview, previewId: S.expectedPreviewId,
      };
    },
    get loadStats() { return { ...S.loadStats }; },
    get activeLoads() { return S.activeLoad ? 1 : 0; },
    get pendingLoads() { return S.pendingLoad ? 1 : 0; },
    get disposed() { return S.disposed; },
    modelSnapshot: () => modelSnapshot(),
    resourceStats: () => resourceStats(),
    getQuality: () => S.quality,
    setBackground: (name) => setBackground(name),
    getBackground: () => S.background,
    presets: () => ({ quality: Object.keys(QUALITY), background: Object.keys(BACKGROUNDS) }),
    get wheelZoom() { return "pointer"; },
  };
  setStatus("3D viewer ready");
  return true;
}

function bindEvents() {
  const el = S.renderer.domElement;
  let down = null;
  track(el, "pointerdown", (event) => {
    down = { x: event.clientX, y: event.clientY, button: event.button };
  });
  track(el, "pointerup", (event) => {
    const start = down;
    down = null;
    if (!start || start.button !== 0) return;
    if (Math.hypot(event.clientX - start.x, event.clientY - start.y) > 4) return;
    pick(event.clientX, event.clientY);
  });
  track(el, "pointerleave", () => { down = null; });
  track(el, "dblclick", () => placeCamera("three", true));
  track(el, "contextmenu", (event) => event.preventDefault());
  // OrbitControls' own wheel dolly always orbits around the scene target.
  // Intercept mouse wheel in the capture phase and use the same pointer-plane
  // anchor as the 2D viewport; touch pinch is left to OrbitControls.
  track(el, "wheel", (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? el.clientHeight : 1;
    const delta = Number(event.deltaY) * unit;
    const factor = Math.max(0.5, Math.min(2, Math.exp(delta * 0.0012)));
    const rect = el.getBoundingClientRect();
    const x = Number.isFinite(event.clientX) ? event.clientX : rect.left + rect.width / 2;
    const y = Number.isFinite(event.clientY) ? event.clientY : rect.top + rect.height / 2;
    zoomAt(x, y, factor);
  }, { capture: true });
  track(el, "webglcontextlost", (event) => {
    event.preventDefault();
    document.body?.classList.remove("webgl3d");
    emit("watchcad:viewer-error", {
      message: "WebGL context lost; the software viewport is active again",
    });
  });
  track(window, "resize", () => resize());
  track(window, "pagehide", () => disposeAll());

  track(window, "watchcad:session-changed", (event) =>
    handleSessionChange(event.detail?.session));
  track(window, "watchcad:scene-changed", (event) => {
    setExpectedFromDetail(event.detail || {}, "");
    load();
  });
  track(window, "watchcad:model-url", (event) => {
    setExpectedFromDetail(event.detail || {},
      String(event.detail?.url || ""));
    load();
  });
  track(window, "watchcad:render-status", (event) => {
    const status = event.detail || {};
    if (status.status === "failed" && status.error) {
      setStatus(`render failed: ${String(status.error).slice(0, 120)}`);
    }
  });
  track(window, "watchcad:view", (event) => placeCamera(event.detail?.name, true));
  track(window, "watchcad:assembly-view", (event) =>
    setAssemblyView(event.detail?.view || event.detail));
  track(window, "watchcad:explode", (event) => setExplode(Number(event.detail?.value) || 0));
  track(window, "watchcad:zoom", (event) => zoom(Number(event.detail?.factor) || 1));
  track(window, "watchcad:visibility", (event) => setVisibility(event.detail || {}));
  track(window, "watchcad:select-part", (event) =>
    selectByName(event.detail?.name || null));
  track(window, "watchcad:clear-selection", () => selectByName(null));
  track(window, "watchcad:quality", (event) => setQuality(event.detail?.name));
  track(window, "watchcad:background", (event) => setBackground(event.detail?.name));

  if (window.ResizeObserver) {
    S.resizeObserver = new ResizeObserver(() => resize());
    S.resizeObserver.observe(el.parentElement || el);
  }
}

function resize() {
  if (!S.renderer) return;
  const parent = canvas.parentElement;
  const width = Math.max(1, parent?.clientWidth || canvas.clientWidth || 800);
  const height = Math.max(1, parent?.clientHeight || canvas.clientHeight || 600);
  S.renderer.setSize(width, height, false);
  S.aspect = width / height;
  const camera = S.camera;
  if (camera?.isOrthographicCamera) {
    applyOrthoFrustum(camera);
  } else if (camera) {
    camera.aspect = S.aspect;
  }
  camera?.updateProjectionMatrix?.();
  requestRender(true);
}

function applyOrthoFrustum(camera = S.camera) {
  if (!camera?.isOrthographicCamera) return;
  const halfH = Math.max(1, S.orthoHalfHeight || 30);
  camera.left = -halfH * S.aspect;
  camera.right = halfH * S.aspect;
  camera.top = halfH;
  camera.bottom = -halfH;
}

function setProjection(mode) {
  if (!S.renderer || !S.perspective) return false;
  const next = mode === "orthographic" ? "orthographic" : "perspective";
  if (S.projection === next) return true;
  const current = S.camera;
  const target = S.controls.target.clone();
  const position = current.position.clone();
  const distance = Math.max(1, position.distanceTo(target));
  const fov = S.fov || 32;
  let camera;
  if (next === "orthographic") {
    // Match the perspective framing at the current distance so switching does
    // not jump the picture.
    S.orthoHalfHeight = Math.tan((fov * Math.PI / 180) / 2) * distance;
    camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 4000);
    applyOrthoFrustum(camera);
  } else {
    camera = S.perspective;
    camera.fov = fov;
  }
  camera.position.copy(position);
  camera.up.copy(current.up);
  camera.quaternion.copy(current.quaternion);
  camera.lookAt(target);
  camera.updateProjectionMatrix();
  camera.updateMatrixWorld();
  S.camera = camera;
  S.controls.object = camera;
  S.controls.update();
  S.projection = next;
  resize();
  requestRender(true);
  return true;
}

function setWireframe(on) {
  S.wireframe = Boolean(on);
  if (S.root) {
    S.root.traverse((object) => {
      if (!object?.isMesh || !object.material) return;
      const materials = Array.isArray(object.material) ? object.material : [object.material];
      for (const material of materials) {
        if (material && "wireframe" in material) material.wireframe = S.wireframe;
      }
    });
  }
  requestRender(true);
}

function screenshot(filename) {
  if (!S.renderer || !S.camera || !S.scene) return false;
  try {
    S.renderer.render(S.scene, S.camera);
    const url = S.renderer.domElement.toDataURL("image/png");
    if (!url || url === "data:,") return false;
    const link = document.createElement("a");
    link.href = url;
    link.download = String(filename || "watchmaker.png");
    link.rel = "noopener";
    link.click();
    return true;
  } catch (error) {
    emit("watchcad:viewer-error", { message: `screenshot failed: ${error?.message || error}` });
    return false;
  }
}

/* Rendering is on demand: a frame is requested only while the camera is
   moving, a scene mutation marked the viewport dirty, or inferred motion is
   explicitly enabled.  When all settle no animation frame is scheduled, so an
   idle tab costs nothing. */
function scheduleFrame() {
  if (S.disposed || S.frame || !S.renderer) return;
  S.frame = requestAnimationFrame(renderFrame);
}

function renderFrame(timestamp) {
  S.frame = 0;
  if (S.disposed || !S.renderer) return;
  S.stats.frames += 1;
  if (S.motion.enabled) {
    const now = Number.isFinite(timestamp) ? timestamp : 0;
    const last = S.motion.last || now;
    S.motion.last = last;
    S.motion.time += Math.min(0.1, Math.max(0, (now - last) / 1000));
    applyMotion(S.motion.time);
    S.dirty = true;
  }
  const moved = Boolean(S.controls.update());
  if (moved || S.dirty) {
    S.dirty = false;
    S.renderer.render(S.scene, S.camera);
    S.stats.renders += 1;
  }
  if (moved || S.dirty || S.motion.enabled) scheduleFrame();
}

function applyMotion(elapsed) {
  if (!S.motion.parts.length) return;
  const time = Number.isFinite(elapsed) ? elapsed : 0;
  const quaternion = new THREE.Quaternion();
  for (const part of S.motion.parts) {
    const motion = part.userData.motion;
    if (!motion) continue;
    if (motion.kind === "translate") {
      // Slider translation: `amplitudeDeg` carries millimetres for this kind
      // (the glTF extras schema is shared with rotate/oscillate).  Subtracting
      // the initial sine keeps the static pose continuous when motion starts.
      const phase = THREE.MathUtils.degToRad(motion.phaseDeg);
      const wave = Math.sin(2 * Math.PI * motion.frequencyHz * time + phase)
        - Math.sin(phase);
      part.position.copy(motion.basePosition)
        .addScaledVector(motion.axis, motion.amplitudeDeg * wave);
      part.quaternion.copy(motion.baseQuaternion);
      continue;
    }
    let radians;
    if (motion.kind === "oscillate") {
      radians = THREE.MathUtils.degToRad(motion.amplitudeDeg)
        * Math.sin(2 * Math.PI * motion.frequencyHz * time
          + THREE.MathUtils.degToRad(motion.phaseDeg));
    } else {
      radians = THREE.MathUtils.degToRad(motion.rateDegS * time + motion.phaseDeg);
    }
    quaternion.setFromAxisAngle(motion.axis, radians);
    part.quaternion.copy(motion.baseQuaternion).multiply(quaternion);
  }
}

function resetMotionParts() {
  for (const part of S.motion.parts) {
    const motion = part.userData.motion;
    part.quaternion.copy(motion?.baseQuaternion || new THREE.Quaternion());
    if (motion?.basePosition) part.position.copy(motion.basePosition);
  }
}

function motionState() {
  return {
    enabled: Boolean(S.motion.enabled),
    count: S.motion.count,
    time: Math.round(S.motion.time * 1000) / 1000,
    status: "inferred",
    note: "presentation kinematics; not factory timing",
  };
}

function setMotion(value) {
  const enabled = Boolean(value);
  if (S.motion.enabled === enabled) return motionState();
  S.motion.enabled = enabled;
  S.motion.last = 0;
  if (!enabled) { S.motion.time = 0; resetMotionParts(); }
  requestRender(true);
  if (enabled) scheduleFrame();
  emit("watchcad:motion", motionState());
  return motionState();
}

function renderNow() {
  if (S.disposed || !S.renderer) return;
  S.stats.frames += 1;
  S.controls.update();
  S.dirty = false;
  S.renderer.render(S.scene, S.camera);
  S.stats.renders += 1;
}

function requestRender(force = false) {
  if (S.disposed) return;
  S.dirty = true;
  if (force) renderNow();
  else scheduleFrame();
}

function placeCamera(name, apply) {
  const key = String(name || "three").toLowerCase();
  S.view = key;
  if (!apply || !S.camera) return;
  if (key === "reset") {
    const direction = S.camera.position.clone().sub(S.controls.target).normalize();
    const distance = fitDistance() * 1.02;
    S.controls.target.copy(S.center);
    S.camera.position.copy(S.center).add(direction.multiplyScalar(distance));
    if (S.camera.isOrthographicCamera) {
      S.orthoHalfHeight = Math.tan((S.fov * Math.PI / 180) / 2) * distance;
      applyOrthoFrustum();
      S.camera.updateProjectionMatrix();
    }
    S.controls.update();
    requestRender(true);
    return;
  }
  let az = -0.62;
  let el = 0.82;
  let dist = fitDistance() * 1.02;
  if (key === "dial" || key === "front") { az = 0; el = Math.PI / 2 - 0.001; }
  else if (key === "rear") { az = 0; el = -Math.PI / 2 + 0.001; }
  else if (key === "right") { az = Math.PI / 2; el = 0.001; }
  else if (key === "left") { az = -Math.PI / 2; el = 0.001; }
  else if (key === "top") { az = Math.PI; el = 0.001; }
  else if (key === "bottom") { az = 0; el = 0.001; }
  else if (key === "crown") { az = Math.PI / 2; el = 0.12; dist *= 0.92; }
  else if (key === "gears") { az = -0.9; el = -1.02; dist *= 0.58; }
  else if (key === "layers") { az = 0.05; el = 0.16; dist *= 1.06; }
  // Visibility and explode are driven by the app's separate events so the
  // Three.js view stays in lockstep with the 2D fallback.
  const target = S.center;
  S.controls.target.copy(target);
  S.camera.position.set(
    target.x + dist * Math.sin(az) * Math.cos(el),
    target.y - dist * Math.cos(az) * Math.cos(el),
    target.z + dist * Math.sin(el),
  );
  S.camera.lookAt(target);
  if (S.camera.isOrthographicCamera) {
    S.orthoHalfHeight = Math.tan((S.fov * Math.PI / 180) / 2) * dist;
    applyOrthoFrustum();
    S.camera.updateProjectionMatrix();
  }
  S.controls.update();
  requestRender(true);
}

function fitDistance() {
  const fov = (S.fov || S.camera?.fov || 32) * Math.PI / 180;
  return Math.max(12, (S.radius || 25) / Math.sin(fov / 2) * 1.18);
}

function positiveInt(value) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? Math.floor(number) : 0;
}

function emptyIdentity(session = "") {
  return {
    session: String(session || ""), revision: 0, checksum: "", generation: 0,
    modificationId: "", preview: false, previewId: "",
  };
}

function publicJob(job) {
  return {
    session: job.session, revision: job.revision, checksum: job.checksum,
    modificationId: job.modificationId, preview: job.preview,
    previewId: job.previewId, generation: S.loaded.generation, token: job.token,
  };
}

function setExpectedFromDetail(detail, url) {
  S.modelUrl = String(url || "");
  S.expectedSession = String(detail.session || sessionId() || "default");
  S.expectedRevision = positiveInt(detail.revision);
  S.expectedChecksum = String(detail.checksum || "");
  S.expectedModificationId = String(detail.modification_id || detail.modificationId || "");
  S.expectedPreview = detail.preview === true || detail.preview === "true";
  S.expectedPreviewId = String(detail.preview_id || detail.previewId || "");
}

function invalidateLoads() {
  S.token += 1;
  if (S.activeLoad) {
    try { S.activeLoad.controller.abort(); } catch { /* already finished */ }
    S.activeLoad = null;
  }
  S.pendingLoad = null;
}

function handleSessionChange(session) {
  const next = String(session || sessionId() || "default");
  if (next === S.expectedSession && next === S.loaded.session) return;
  // A generation is only comparable inside its own session.  Drop the fence,
  // cancel every load from the previous session, but keep the last good root
  // on screen until the new session delivers a valid replacement.
  invalidateLoads();
  S.expectedSession = next;
  S.expectedRevision = 0;
  S.expectedChecksum = "";
  S.expectedModificationId = "";
  S.expectedPreview = false;
  S.expectedPreviewId = "";
  S.modelUrl = "";
  S.loaded = emptyIdentity(next);
  S.lastEmbeddedIdentity = emptyIdentity(next);
  S.loadStats.sessionResets += 1;
  S.tree = {};
  S.groups.clear();
  S.hidden = new Set();
  S.hiddenParts = new Set();
  S.isolate = null;
  S.isolateParts = null;
  S.highlightParts = new Set();
  S.selected = null;
  setStatus(`session ${next.slice(-8)} — loading design…`);
}

function load() {
  if (!S.renderer || S.disposed) return;
  // Every request gets a fresh token, even while another load is in flight.
  // The old fetch is aborted at once and cannot install or acknowledge anything.
  if (S.activeLoad) {
    try { S.activeLoad.controller.abort(); } catch { /* already finished */ }
    S.activeLoad = null;
  }
  const request = {
    token: ++S.token,
    session: S.expectedSession || sessionId(),
    modelUrl: S.modelUrl,
    revision: S.expectedRevision,
    checksum: S.expectedChecksum,
    modificationId: S.expectedModificationId,
    preview: S.expectedPreview,
    previewId: S.expectedPreviewId,
  };
  // A burst of edits overwrites the pending slot: only the newest one runs.
  S.pendingLoad = request;
  pumpLoads();
}

function pumpLoads() {
  if (S.activeLoad || !S.pendingLoad || S.disposed) return;
  const request = S.pendingLoad;
  S.pendingLoad = null;
  const job = { ...request, controller: new AbortController() };
  S.activeLoad = job;
  S.loadStats.started += 1;
  setStatus("loading 3D model…");
  void runLoad(job);
}

function isCurrent(job) {
  return !S.disposed && S.activeLoad === job && job.token === S.token;
}

function modelUrlFor(request) {
  const base = request.modelUrl
    || `/api/model.glb?quality=${encodeURIComponent(S.quality)}`;
  return request.revision && !/[?&]revision=/.test(base)
    ? `${base}${base.includes("?") ? "&" : "?"}revision=${request.revision}`
    : base;
}

function identityFromHeaders(headers) {
  return {
    session: String(headers?.get?.("X-WatchCAD-Session") || ""),
    revision: positiveInt(headers?.get?.("X-Design-Revision")),
    checksum: String(headers?.get?.("X-Design-Checksum") || ""),
    generation: positiveInt(headers?.get?.("X-Model-Generation")),
    modificationId: String(headers?.get?.("X-Modification-ID") || ""),
    preview: headers?.get?.("X-Model-Preview") === "true",
    previewId: String(headers?.get?.("X-Model-Preview-ID") || ""),
  };
}

function identityFromObject(value) {
  const source = value?.watchcad || value || {};
  return {
    session: String(source.session_id || source.session || ""),
    revision: positiveInt(source.revision),
    checksum: String(source.checksum || ""),
    generation: positiveInt(source.generation),
    modificationId: String(source.modification_id || source.modificationId || ""),
    preview: source.preview === true || source.preview === "true",
    previewId: String(source.preview_id || source.previewId || ""),
  };
}

function identityMismatch(actual, expected) {
  if (expected.session && actual.session !== expected.session) return "session";
  if (expected.revision && actual.revision !== expected.revision) return "revision";
  if (expected.checksum && actual.checksum !== expected.checksum) return "checksum";
  if (expected.modificationId
      && actual.modificationId !== expected.modificationId) return "modification";
  if (Boolean(actual.preview) !== Boolean(expected.preview)) return "preview";
  if (expected.previewId && actual.previewId !== expected.previewId) return "preview-id";
  if (!expected.preview && actual.previewId) return "preview-id";
  return "";
}

function generationMismatch(identity) {
  if (!identity.generation) return "missing-generation";
  if (S.loaded.session && identity.session !== S.loaded.session) return "session-fence";
  if (S.loaded.generation && identity.generation <= S.loaded.generation) {
    return "generation";
  }
  return "";
}

function emitStale(job, reason, received, source) {
  S.loadStats.stale += 1;
  emit("watchcad:viewer-stale", {
    reason, source, expected: publicJob(job), received: { ...received },
  });
}

function emitLoadError(job, error) {
  S.loadStats.errors += 1;
  const message = String(error?.message || error);
  console.warn("3D model load failed", error);
  setStatus(`3D model failed: ${message}`);
  emit("watchcad:viewer-error", {
    message, expected: publicJob(job),
  });
}

function embeddedIdentity(gltf) {
  const asset = gltf?.parser?.json?.asset || gltf?.asset || {};
  return identityFromObject(asset.extras);
}

async function runLoad(job) {
  try {
    const response = await fetch(modelUrlFor(job), {
      headers: { "X-WatchCAD-Session": job.session },
      signal: job.controller.signal,
      cache: "no-store",
    });
    if (!isCurrent(job)) return;
    if (!response.ok) throw new Error(`HTTP ${response.status}`);

    const identity = identityFromHeaders(response.headers);
    const mismatch = identityMismatch(identity, job);
    if (mismatch) {
      emitStale(job, `header-${mismatch}`, identity, "headers");
      return;
    }
    const generation = generationMismatch(identity);
    if (generation) {
      emitStale(job, generation, identity, "generation");
      return;
    }

    const buffer = await response.arrayBuffer();
    if (!isCurrent(job)) return;
    const gltf = await new Promise((resolve, reject) => {
      S.loader.parse(buffer, "", resolve, reject);
    });
    if (!isCurrent(job)) return;

    const embedded = embeddedIdentity(gltf);
    if (!embedded.session && !embedded.revision && !embedded.checksum) {
      emitLoadError(job, new Error("GLB is missing design identity metadata"));
      return;
    }
    const embeddedMismatch = identityMismatch(embedded, identity);
    if (embeddedMismatch) {
      emitStale(job, `glb-${embeddedMismatch}`, embedded, "glb");
      return;
    }

    // prepareModel builds and validates a complete replacement without touching
    // the current root, so a malformed GLB cannot blank the last good design.
    const prepared = prepareModel(gltf);
    if (!isCurrent(job)) { disposeObject(prepared.root); return; }
    install(prepared);
    await loadGroups(job, identity);
    if (!isCurrent(job)) return;
    commitLoaded(identity, embedded);
  } catch (error) {
    if (!isCurrent(job) || job.controller.signal.aborted) return;
    emitLoadError(job, error);
  } finally {
    if (S.activeLoad === job) {
      S.activeLoad = null;
      pumpLoads();
    }
  }
}

async function loadGroups(job, modelIdentity) {
  try {
    const base = `/api/scene?quality=${encodeURIComponent(S.quality)}`;
    const url = job.revision ? `${base}&revision=${job.revision}` : base;
    const response = await fetch(url, {
      headers: { "X-WatchCAD-Session": job.session },
      signal: job.controller.signal,
      cache: "no-store",
    });
    if (!isCurrent(job)) return;
    if (!response.ok) return;
    const headerIdentity = identityFromHeaders(response.headers);
    const headerMismatch = identityMismatch(headerIdentity, modelIdentity);
    if (headerMismatch) {
      emitStale(job, `scene-header-${headerMismatch}`, headerIdentity, "scene-headers");
      return;
    }
    const payload = await response.json();
    if (!isCurrent(job)) return;
    const payloadIdentity = identityFromObject(payload);
    const payloadMismatch = identityMismatch(payloadIdentity, modelIdentity);
    if (payloadMismatch) {
      emitStale(job, `scene-${payloadMismatch}`, payloadIdentity, "scene");
      return;
    }
    S.tree = payload.tree || {};
    S.groups.clear();
    for (const [group, names] of Object.entries(S.tree)) {
      for (const name of names) S.groups.set(name, group);
    }
    for (const part of S.parts) {
      if (!part.userData.group) part.userData.group = S.groups.get(part.name) || "Parts";
    }
    applyVisibility();
  } catch (error) {
    if (!isCurrent(job) || job.controller.signal.aborted) return;
    console.warn("group metadata unavailable", error);
  }
}

function geometryFingerprint(geometry) {
  const attribute = geometry?.getAttribute?.("position");
  if (!attribute) return "none:0";
  const stride = Math.max(1, Math.floor(attribute.count / 256));
  let hash = 2166136261;
  for (let index = 0; index < attribute.count; index += stride) {
    for (let axis = 0; axis < 3; axis += 1) {
      hash ^= Math.round(attribute.getComponent(index, axis) * 1000);
      hash = Math.imul(hash, 16777619);
    }
  }
  return `${(hash >>> 0).toString(16).padStart(8, "0")}:${attribute.count}`;
}

function boxData(box) {
  if (!box || (typeof box.isEmpty === "function" && box.isEmpty())) return null;
  const round = (value) => Math.round(value * 1000) / 1000;
  return {
    min: box.min.toArray().map(round),
    max: box.max.toArray().map(round),
    size: box.getSize(new THREE.Vector3()).toArray().map(round),
  };
}

function parseMotion(raw) {
  if (!raw || typeof raw !== "object") return null;
  const axisRaw = Array.isArray(raw.axis) ? raw.axis : [0, 0, 1];
  const axis = new THREE.Vector3(
    Number(axisRaw[0]) || 0, Number(axisRaw[1]) || 0, Number(axisRaw[2]) || 0);
  if (axis.lengthSq() < 1e-9) axis.set(0, 0, 1);
  axis.normalize();
  const centerRaw = Array.isArray(raw.center_mm) ? raw.center_mm : [0, 0, 0];
  const center = new THREE.Vector3(
    Number(centerRaw[0]) || 0, Number(centerRaw[1]) || 0, Number(centerRaw[2]) || 0);
  const number = (value) => (Number.isFinite(Number(value)) ? Number(value) : 0);
  const kind = raw.kind === "oscillate" ? "oscillate"
    : raw.kind === "translate" ? "translate" : "rotate";
  return {
    kind,
    axis,
    center,
    rateDegS: number(raw.rate_deg_s),
    phaseDeg: number(raw.phase_deg),
    amplitudeDeg: number(raw.amplitude_deg),
    frequencyHz: number(raw.frequency_hz),
    status: String(raw.status || "inferred"),
    note: String(raw.note || ""),
    baseQuaternion: new THREE.Quaternion(),
    basePosition: new THREE.Vector3(),
  };
}

function prepareModel(gltf) {
  const root = gltf.scene || gltf.scenes?.[0];
  if (!root) throw new Error("glTF contained no scene");
  const parts = [];
  const motionParts = [];
  const box = new THREE.Box3();
  root.updateMatrixWorld(true);
  let watchArt = "";
  root.traverse((child) => {
    if (!child.isMesh) return;
    const mats = Array.isArray(child.material) ? child.material : [child.material];
    for (const mats_item of mats) {
      const series = String(mats_item?.userData?.visual_series || "");
      const art = String(mats_item?.userData?.dial_art || "");
      if (series === "vantara" || art === "vantara") watchArt = "vantara";
      else if (art && !watchArt) watchArt = art;
    }
  });
  const vantara = watchArt === "vantara";
  try {
    root.traverse((child) => {
      if (!child.isMesh) return;
      const role = child.userData?.role || child.parent?.userData?.role || "part";
      const sourceMaterials = Array.isArray(child.material)
        ? child.material : [child.material];
      const material = makeMaterial(child.material, role, vantara);
      child.material = material;
      for (const source of sourceMaterials) {
        if (source && source !== material) source.dispose?.();
      }
      child.castShadow = role !== "crystal";
      child.receiveShadow = true;
      child.userData.role = role;
      child.userData.baseZ = 0;
      child.geometry?.computeBoundingBox?.();
      // Fingerprint and bounds stay in the original glTF frame even when the
      // vertices are re-centred on a motion pivot below.
      child.userData.geometryBounds = boxData(child.geometry?.boundingBox);
      child.userData.fingerprint = geometryFingerprint(child.geometry);
      box.expandByObject(child);
      const motion = parseMotion(child.userData?.motion);
      if (motion && child.geometry?.translate) {
        motion.baseQuaternion.copy(child.quaternion);
        child.geometry.translate(-motion.center.x, -motion.center.y, -motion.center.z);
        child.userData.motion = motion;
        child.userData.motionCenter = motion.center.clone();
        motionParts.push(child);
      }
      child.quaternion.identity();
      parts.push(child);
    });
    if (!parts.length || box.isEmpty()) throw new Error("glTF contained no meshes");
    const center = box.getCenter(new THREE.Vector3());
    const radius = box.getSize(new THREE.Vector3()).length() / 2 || 25;
    root.position.set(-center.x, -center.y, -center.z);
    root.updateMatrixWorld(true);
    for (const part of parts) {
      const pivot = part.userData.motionCenter;
      const partBox = new THREE.Box3().setFromObject(part);
      part.userData.explodeCenter = pivot
        ? pivot.clone()
        : partBox.getCenter(new THREE.Vector3()).sub(root.position);
    }
    return { root, parts, motionParts, bounds: box.clone(), radius, watchArt };
  } catch (error) {
    disposeObject(root);
    throw error;
  }
}

function install(model) {
  const preserveCamera = Boolean(S.root);
  if (S.root) {
    S.scene.remove(S.root);
    disposeObject(S.root);
    S.root = null;
  }
  S.root = model.root;
  S.watchArt = model.watchArt || "";
  if (S.renderer) S.renderer.toneMappingExposure = qualityExposure();
  S.parts = model.parts;
  S.motion.parts = model.motionParts || [];
  S.motion.count = S.motion.parts.length;
  S.motion.time = 0;
  S.motion.last = 0;
  S.bounds = model.bounds;
  S.radius = model.radius;
  S.center.set(0, 0, 0);
  S.scene.add(model.root);
  installShadowPlane();
  aimKeyLight();
  applyVisibility();
  applyExplode();
  applyClipping();
  if (S.motion.enabled) applyMotion(S.motion.time);
  else resetMotionParts();
  if (preserveCamera) requestRender(true);
  else placeCamera(S.view, true);
}

function commitLoaded(identity, embedded) {
  S.loaded = { ...identity };
  S.lastEmbeddedIdentity = { ...embedded };
  S.loadStats.installed += 1;
  setStatus(`${S.parts.length} parts · PBR / IBL · r${S.loaded.revision}`);
  emit("watchcad:viewer-model", {
    parts: S.parts.length,
    ...{ ...identity },
  });
}

function modelSnapshot() {
  return {
    ready: Boolean(S.root),
    session: S.loaded.session,
    revision: S.loaded.revision,
    generation: S.loaded.generation,
    checksum: S.loaded.checksum,
    modificationId: S.loaded.modificationId,
    preview: S.loaded.preview,
    previewId: S.loaded.previewId,
    identity: { ...S.loaded },
    embeddedIdentity: { ...S.lastEmbeddedIdentity },
    expected: {
      session: S.expectedSession, revision: S.expectedRevision,
      checksum: S.expectedChecksum, modificationId: S.expectedModificationId,
      preview: S.expectedPreview, previewId: S.expectedPreviewId,
    },
    bounds: boxData(S.bounds),
    visibility: visibilityState(),
    assemblyView: assemblyViewState(),
    motion: motionState(),
    parts: S.parts.map((part) => ({
      name: part.name,
      role: part.userData.role || "part",
      vertices: part.geometry?.getAttribute?.("position")?.count || 0,
      fingerprint: part.userData.fingerprint || "",
      bounds: part.userData.geometryBounds || boxData(part.geometry?.boundingBox),
      color: part.material?.color?.getHexString?.() || "",
      materialType: part.material?.type || "",
      visible: Boolean(part.visible),
      group: groupOf(part),
    })),
    loadStats: { ...S.loadStats },
    activeLoads: S.activeLoad ? 1 : 0,
    pendingLoads: S.pendingLoad ? 1 : 0,
  };
}

function makeMaterial(source, role, isVantara = false) {
  const extras = source?.userData || {};
  const base = source?.color?.clone?.() || new THREE.Color(0xb9c2cc);
  const sourceMap = source?.map || null;
  const textured = Boolean(sourceMap);
  const vantara = Boolean(isVantara || extras.visual_series === "vantara"
    || extras.dial_art === "vantara");
  const materialKey = String(extras.material_key || "");
  const metalness = Number.isFinite(source?.metalness) ? source.metalness
    : ["case", "hand", "part", "movement", "complication"].includes(role) ? 0.88 : 0.28;
  const darkDial = role === "dial"
    && (0.2126 * base.r + 0.7152 * base.g + 0.0722 * base.b) < 0.08;
  let effectiveMetalness = darkDial ? Math.min(metalness, 0.20) : metalness;
  let roughness = Number.isFinite(source?.roughness) ? source.roughness
    : role === "dial" ? 0.52 : 0.28;
  let envScale = 1.0;
  const finishName = String(extras.finish || "");
  if (vantara) {
    if (role === "case" && materialKey === "dial") {
      // Gem-set bezel mosaic: coloured enamel/gems, not a dark metal mirror.
      if (finishName === "matte") {
        effectiveMetalness = 0.04;
        roughness = 0.62;
        envScale = 0.85;
      } else {
        effectiveMetalness = 0.16;
        roughness = 0.20;
        envScale = 1.25;
      }
    } else if (role === "case" && materialKey === "steel") {
      // White-gold case, bezel, lugs and rails need to read bright rather
      // than muddy grey under the studio environment.
      base.lerp(new THREE.Color(0xffffff), 0.55);
      effectiveMetalness = Math.min(effectiveMetalness, 0.72);
      roughness = Math.min(roughness, 0.18);
      envScale = 1.70;
    } else if (role === "case" && materialKey === "rose_gold") {
      base.lerp(new THREE.Color(0xffe0d2), 0.20);
      effectiveMetalness = Math.min(effectiveMetalness, 0.78);
      roughness = Math.min(roughness, 0.18);
      envScale = 1.65;
    } else if (role === "dial" && materialKey === "dial") {
      if (extras.dial_art) {
        envScale = 1.20;
      } else {
        // Green guilloché, enamel and gem mosaics: glossy dielectric rather
        // than the metal mirror the "polished" finish would otherwise give.
        effectiveMetalness = darkDial ? 0.08 : 0.10;
        roughness = Math.min(roughness, 0.28);
        envScale = 1.02;
      }
    } else if (role === "hand" && materialKey === "dial") {
      // Emerald lacquered leaf hands.
      effectiveMetalness = 0.10;
      roughness = 0.20;
      envScale = 1.10;
    } else if (materialKey === "gold" || materialKey === "rose_gold") {
      if (materialKey === "gold") {
        base.lerp(new THREE.Color(0xffdf8a), 0.24);
      } else {
        base.lerp(new THREE.Color(0xffcdb8), 0.20);
      }
      effectiveMetalness = Math.min(effectiveMetalness, 0.80);
      roughness = Math.min(roughness, 0.22);
      envScale = 1.55;
    } else if (role === "custom" && materialKey === "steel") {
      base.lerp(new THREE.Color(0xffffff), 0.20);
      effectiveMetalness = Math.min(effectiveMetalness, 0.82);
      roughness = Math.min(roughness, 0.18);
      envScale = 1.50;
    } else if (role === "custom") {
      // Painted miniature figurines, enamel fields and tiger fur are diffuse
      // lacquer, not chrome.
      effectiveMetalness = 0.05;
      roughness = Math.min(Math.max(roughness, 0.20), 0.34);
      envScale = 1.05;
    } else if (role === "complication") {
      envScale = 1.35;
    } else if (role === "strap") {
      // The alligator strap is leather, not satin metal.
      base.multiplyScalar(0.76);
      effectiveMetalness = 0.0;
      roughness = 0.42;
      envScale = 0.85;
    } else if (role === "movement") {
      envScale = 1.15;
    }
  }
  if (textured) {
    // Reference relief sprites carry their own photographic palette.  Treat
    // them as painted matte dielectrics and skip the generic custom/miniature
    // material preset, which would otherwise wash out the embedded image.
    effectiveMetalness = 0.04;
    roughness = 0.42;
    envScale = 1.0;
  }
  const opacity = Number.isFinite(source?.opacity) ? source.opacity : 1.0;
  const transmission = Number(extras.transmission || 0);

  // Glass is rendered as a thin clear alpha-blended shell.  THREE's
  // transmission path samples a screen-space buffer and, on software WebGL in
  // particular, turns a 0.46-opacity sapphire into an opaque milky lens that
  // hides the dial.  Alpha blending keeps the dial crisp while preserving a
  // glassy sheen from the clearcoat and environment map.
  if (role === "crystal" || transmission > 0.5) {
    const glass = new THREE.MeshPhysicalMaterial({
      color: base,
      metalness: 0.0,
      roughness: Math.min(0.12, roughness || 0.045),
      transmission: 0.0,
      ior: Number(extras.ior || 1.52),
      transparent: true,
      // Alpha blending a light sapphire over a black dial at the backend's
      // nominal opacity reads as a grey fog.  Keep the shell almost invisible
      // so the dial colour survives, and let the clearcoat/env map supply the
      // glassy highlight instead.
      opacity: Math.max(0.015, Math.min(0.045,
        (Number.isFinite(opacity) ? opacity : 0.46) * 0.06)),
      clearcoat: Math.min(0.35, Number(extras.clearcoat || 0.35)),
      clearcoatRoughness: 0.03,
      side: THREE.DoubleSide,
      depthWrite: false,
      envMapIntensity: envIntensity(role) * 0.45,
      blending: THREE.NormalBlending,
    });
    glass.userData.sourceExtras = extras;
    return glass;
  }

  const material = new THREE.MeshStandardMaterial({
    color: base,
    metalness: Math.min(1, Math.max(0, effectiveMetalness)),
    roughness: Math.min(1, Math.max(0.02, roughness)),
    opacity: Math.min(1, Math.max(0.05, opacity)),
    transparent: opacity < 0.999,
    envMapIntensity: envIntensity(role) * envScale,
  });

  // Embedded reference relief maps (glTF baseColorTexture + alphaMode MASK).
  // They arrive already decoded by GLTFLoader; retain the shared Texture and
  // dispose it explicitly with the model instead of dropping it here.
  if (sourceMap) {
    if (THREE.SRGBColorSpace !== undefined) sourceMap.colorSpace = THREE.SRGBColorSpace;
    material.map = sourceMap;
    // Keep a light tint of the canonical part/dial colour so live colour
    // edits still reach the textured relief, while the packed reference
    // palette remains clearly visible.
    material.color.copy(base).lerp(new THREE.Color(0xffffff), 0.92);
    const alphaMode = String(extras.texture_mode || extras.alpha_mode || "MASK").toUpperCase();
    if (alphaMode === "MASK") {
      const cutoff = Number(extras.alpha_cutoff);
      material.transparent = false;
      material.depthWrite = true;
      material.alphaTest = Number.isFinite(cutoff) ? cutoff
        : (Number.isFinite(Number(source?.alphaTest)) && Number(source.alphaTest) > 0
          ? Number(source.alphaTest) : 0.45);
    } else if (alphaMode === "BLEND") {
      material.transparent = true;
      material.alphaTest = 0;
      material.depthWrite = false;
    }
    material.userData.textureArt = "reference_relief";
    material.userData.ownedTextures = [sourceMap];
    material.needsUpdate = true;
  }

  // Reference dials (Speedmaster step dial, Nautilus ribbing, Royal Oak
  // tapisserie, Vantara gem camouflage) and the Speedmaster tachymeter ring
  // carry a generated print layer.  The mesh UVs are planar in the part's XY
  // frame, so the canvas is a literal top-down view of the reference face.
  const art = String(extras.dial_art || "");
  if (art) {
    const map = dialArtTexture(art, QUALITY[S.quality]?.dialTexture || 1024);
    if (map) {
      material.map = map;
      // The canvas already carries the reference palette.  Multiply the print
      // by a light tint of the canonical colour so colour edits stay visible,
      // while the painted art is barely darkened.
      material.color.copy(base).lerp(new THREE.Color(0xffffff), 0.88);
      // A textured dial is a printed surface, not a polished metal one.  Low
      // metalness keeps black dials black under the studio key light instead
      // of turning them into grey mirrors.
      material.metalness = Math.min(material.metalness, 0.04);
      material.roughness = Math.max(material.roughness, 0.72);
      material.envMapIntensity = Math.min(material.envMapIntensity, 0.30);
      material.userData.dialArt = art;
      if (QUALITY[S.quality]?.normal) {
        const normal = dialArtNormalTexture(map);
        if (normal) {
          material.normalMap = normal;
          const normalScale = 0.55;
          material.normalScale.set(normalScale, normalScale);
        }
      }
    }
  }
  const kind = String(extras.texture || "none");
  const seed = textureSeed(extras, role, kind);
  if (kind !== "none" && S.quality !== "low") {
    material.bumpMap = patternTexture(kind, QUALITY[S.quality]?.texture || 256, seed);
    material.bumpScale = kind === "grain" ? 0.035 : kind === "weave" ? 0.05
      : kind === "scales" ? 0.30
      : role === "dial" ? 0.02 : 0.012;
    material.needsUpdate = true;
  }
  material.userData.sourceExtras = extras;
  return material;
}

/* Deterministic noise helpers.  A texture is keyed by the component/material
   identity exported in glTF extras, so the same design always produces the
   same surface and a material change produces a different one. */
function hashSeed(text) {
  let hash = 2166136261;
  for (let i = 0; i < String(text).length; i += 1) {
    hash ^= String(text).charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function seededRandom(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6D2B79F5) >>> 0;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

function textureSeed(extras, role, kind) {
  const identity = extras.texture_seed || [
    role, kind, extras.material_key, extras.watch_material, extras.finish,
  ].filter(Boolean).join("|");
  return hashSeed(identity || "watchcad");
}

/* Procedural finish textures.  There are no downloaded image maps: the pattern
   is generated on a canvas from the material/finish metadata the server put in
   the glTF extras.  This is a visual approximation of brushed, radial, grain,
   weave and guilloché finishes — not a measured surface. */
function patternTexture(kind, size, seed = 1) {
  const key = `${kind}:${size}:${seed}`;
  if (S.textureCache.has(key)) return S.textureCache.get(key);
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const random = seededRandom(hashSeed(`${seed}:${kind}:${size}`));
  ctx.fillStyle = "#808080";
  ctx.fillRect(0, 0, size, size);
  ctx.strokeStyle = "rgba(255,255,255,0.55)";
  ctx.globalAlpha = 0.7;
  if (kind === "radial" || kind === "guilloche") {
    const center = size / 2;
    if (kind === "radial") {
      for (let i = 0; i < size; i += 2) {
        const a = (i / size) * Math.PI * 2;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(center, center);
        ctx.lineTo(center + Math.cos(a) * center, center + Math.sin(a) * center);
        ctx.stroke();
      }
    } else {
      for (let r = 2; r < center; r += 3) {
        ctx.lineWidth = r % 6 ? 1 : 2;
        ctx.beginPath();
        ctx.arc(center, center, r, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
  } else if (kind === "weave") {
    const cell = Math.max(4, size / 16);
    for (let y = 0; y < size; y += cell) {
      for (let x = 0; x < size; x += cell) {
        ctx.fillStyle = (x / cell + y / cell) % 2 ? "rgba(255,255,255,0.5)"
          : "rgba(0,0,0,0.4)";
        ctx.fillRect(x, y, cell, cell);
      }
    }
  } else if (kind === "scales") {
    // Alligator/leather scales: staggered rounded cells with dark creases and
    // a soft highlight per scale.  Used as a bump map, so luminance carries
    // the relief rather than colour.
    const rows = 4;
    const cols = 4;
    const cw = size / cols;
    const ch = size / rows;
    ctx.fillStyle = "#4c4c4c";
    ctx.fillRect(0, 0, size, size);
    for (let row = -1; row <= rows; row += 1) {
      for (let col = -1; col <= cols; col += 1) {
        const cx = (col + (row % 2 ? 0.5 : 0)) * cw + cw * 0.5;
        const cy = row * ch + ch * 0.5;
        const rx = cw * 0.40;
        const ry = ch * 0.40;
        ctx.save();
        ctx.translate(cx, cy);
        const grad = ctx.createRadialGradient(-rx * 0.25, -ry * 0.3, 1,
          0, 0, Math.max(rx, ry));
        grad.addColorStop(0, "#f2f2f2");
        grad.addColorStop(0.55, "#c4c4c4");
        grad.addColorStop(1, "#7e7e7e");
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "rgba(20,20,20,0.92)";
        ctx.lineWidth = Math.max(1.4, size * 0.012);
        ctx.stroke();
        ctx.strokeStyle = "rgba(40,40,40,0.55)";
        ctx.lineWidth = Math.max(0.8, size * 0.005);
        ctx.beginPath();
        ctx.moveTo(-rx * 0.55, 0);
        ctx.quadraticCurveTo(0, ry * 0.12, rx * 0.55, 0);
        ctx.stroke();
        ctx.restore();
      }
    }
  } else if (kind === "grain") {
    const pixels = ctx.getImageData(0, 0, size, size);
    for (let i = 0; i < pixels.data.length; i += 4) {
      const v = 128 + (random() - 0.5) * 110;
      pixels.data[i] = pixels.data[i + 1] = pixels.data[i + 2] = v;
    }
    ctx.putImageData(pixels, 0, 0);
  } else { // brushed
    for (let y = 0; y < size; y += 2) {
      const v = 150 + Math.round((random() - 0.5) * 70);
      ctx.strokeStyle = `rgb(${v},${v},${v})`;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, y + 0.5);
      ctx.lineTo(size, y + 0.5);
      ctx.stroke();
    }
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.wrapS = texture.wrapT = THREE.RepeatWrapping;
  texture.repeat.set(kind === "radial" || kind === "guilloche" ? 1 : 3,
    kind === "radial" || kind === "guilloche" ? 1 : 3);
  texture.colorSpace = THREE.NoColorSpace;
  texture.anisotropy = Math.min(8, S.renderer?.capabilities?.getMaxAnisotropy?.() || 1);
  S.textureCache.set(key, texture);
  return texture;
}

/* Reference dial artwork.  Each painter receives a square canvas whose
   inscribed circle is the dial, with 12 o'clock at the top edge.  The mesh
   kernel plans the dial UVs onto that square, so this is a direct top-down
   depiction of the reference face rather than a tiling surface finish. */
function dialArtTexture(kind, size) {
  const key = `dialart:${kind}:${size}`;
  if (S.textureCache.has(key)) return S.textureCache.get(key);
  const painter = DIAL_PAINTERS[kind];
  if (!painter) return null;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.save();
  painter(ctx, size);
  ctx.restore();
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = texture.wrapT = THREE.ClampToEdgeWrapping;
  texture.anisotropy = Math.min(8,
    S.renderer?.capabilities?.getMaxAnisotropy?.() || 1);
  texture.needsUpdate = true;
  S.textureCache.set(key, texture);
  return texture;
}

/* Convert the painted dial print into a tangent-space normal map.

   The ribbing, tapisserie and applied-marker relief in a reference dial is real
   geometry, not a flat print.  The mesh kernel cannot stamp those surfaces, so
   the viewer derives a normal map from the artwork's luminance.  It is a
   presentation approximation (not a measured surface), but it gives the
   Speedmaster registers, Nautilus ribs and Royal Oak tapisserie a genuine
   raking-light response instead of reading as a sticker. */
function dialArtNormalTexture(map) {
  if (!map?.image?.getContext) return null;
  const source = map.image;
  const size = Math.min(1024, source.width || 1024);
  const key = `dialart-normal:${map.uuid}:${size}`;
  if (S.textureCache.has(key)) return S.textureCache.get(key);
  const src = document.createElement("canvas");
  src.width = src.height = size;
  const srcCtx = src.getContext("2d", { willReadFrequently: true });
  if (!srcCtx) return null;
  srcCtx.drawImage(source, 0, 0, size, size);
  let pixels;
  try { pixels = srcCtx.getImageData(0, 0, size, size); } catch { return null; }
  const data = pixels.data;
  const out = document.createElement("canvas");
  out.width = out.height = size;
  const ctx = out.getContext("2d");
  if (!ctx) return null;
  const image = ctx.createImageData(size, size);
  const strength = 2.4;
  const luminance = (x, y) => {
    const i = (Math.min(size - 1, Math.max(0, y)) * size
      + Math.min(size - 1, Math.max(0, x))) * 4;
    return (data[i] * 0.299 + data[i + 1] * 0.587 + data[i + 2] * 0.114) / 255;
  };
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const dx = (luminance(x + 1, y) - luminance(x - 1, y)) * strength;
      const dy = (luminance(x, y + 1) - luminance(x, y - 1)) * strength;
      let nx = -dx;
      let ny = dy;
      let nz = 1;
      const inv = 1 / Math.hypot(nx, ny, nz);
      nx *= inv; ny *= inv; nz *= inv;
      const outIndex = (y * size + x) * 4;
      image.data[outIndex] = Math.round((nx * 0.5 + 0.5) * 255);
      image.data[outIndex + 1] = Math.round((ny * 0.5 + 0.5) * 255);
      image.data[outIndex + 2] = Math.round((nz * 0.5 + 0.5) * 255);
      image.data[outIndex + 3] = 255;
    }
  }
  ctx.putImageData(image, 0, 0);
  const texture = new THREE.CanvasTexture(out);
  texture.colorSpace = THREE.NoColorSpace;
  texture.wrapS = texture.wrapT = THREE.ClampToEdgeWrapping;
  texture.anisotropy = Math.min(8,
    S.renderer?.capabilities?.getMaxAnisotropy?.() || 1);
  texture.needsUpdate = true;
  S.textureCache.set(key, texture);
  return texture;
}

function dialCircle(ctx, c, r) {
  ctx.beginPath();
  ctx.arc(c, c, r, 0, Math.PI * 2);
}

function dialSpacedText(ctx, text, x, y, spacing) {
  const chars = [...String(text)];
  const widths = chars.map((ch) => ctx.measureText(ch).width);
  const total = widths.reduce((sum, w) => sum + w, 0)
    + spacing * Math.max(0, chars.length - 1);
  let cursor = x - total / 2;
  ctx.textAlign = "left";
  for (let i = 0; i < chars.length; i += 1) {
    ctx.fillText(chars[i], cursor, y);
    cursor += widths[i] + spacing;
  }
}

function dialPolar(c, radius, angleDeg) {
  const theta = (angleDeg - 90) * Math.PI / 180;
  return [c + Math.cos(theta) * radius, c + Math.sin(theta) * radius];
}

function paintRegister(ctx, cx, cy, r, labels) {
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  const base = ctx.createRadialGradient(cx - r * 0.25, cy - r * 0.3, r * 0.05,
    cx, cy, r);
  base.addColorStop(0, "#1b1f24");
  base.addColorStop(0.72, "#111419");
  base.addColorStop(1, "#080a0d");
  ctx.fillStyle = base;
  ctx.fill();
  // Snailed/bouchonné register floor: fine concentric rings catch the light the
  // same way the lathe-turned subdials on the reference do.  This is printed
  // relief backed by the derived normal map, not a measured surface.
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, r * 0.96, 0, Math.PI * 2);
  ctx.clip();
  for (let ring = r * 0.06; ring < r; ring += Math.max(1, r * 0.035)) {
    ctx.strokeStyle = "rgba(198,202,206,0.10)";
    ctx.lineWidth = Math.max(0.7, r * 0.012);
    ctx.beginPath();
    ctx.arc(cx, cy, ring, 0, Math.PI * 2);
    ctx.stroke();
  }
  ctx.restore();
  ctx.strokeStyle = "#d7d5cb";
  ctx.lineWidth = Math.max(1.5, r * 0.035);
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.stroke();
  ctx.strokeStyle = "rgba(220,219,211,0.85)";
  for (let i = 0; i < 60; i += 1) {
    const major = i % 5 === 0;
    const theta = (i / 60) * Math.PI * 2 - Math.PI / 2;
    const inner = r * (major ? 0.78 : 0.86);
    ctx.lineWidth = Math.max(1, r * (major ? 0.028 : 0.014));
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(theta) * inner, cy + Math.sin(theta) * inner);
    ctx.lineTo(cx + Math.cos(theta) * r * 0.96,
      cy + Math.sin(theta) * r * 0.96);
    ctx.stroke();
  }
  ctx.fillStyle = "#e8e6dd";
  ctx.font = `${Math.max(10, Math.round(r * 0.20))}px "Helvetica Neue", Arial, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const [label, angle] of labels) {
    const [x, y] = dialPolar(0, r * 0.62, angle);
    ctx.fillText(label, cx + x, cy + y);
  }
  ctx.restore();
}

function paintSpeedmasterDial(ctx, size) {
  const c = size / 2;
  const R = size / 2;
  ctx.fillStyle = "#060708";
  ctx.fillRect(0, 0, size, size);
  const base = ctx.createRadialGradient(c * 0.86, c * 0.80, R * 0.02, c, c, R);
  base.addColorStop(0, "#1b1e22");
  base.addColorStop(0.55, "#0e1013");
  base.addColorStop(1, "#050607");
  dialCircle(ctx, c, R);
  ctx.fillStyle = base;
  ctx.fill();

  // Step-dial shoulders and the printed fifth-of-a-second track.
  ctx.strokeStyle = "rgba(120,124,128,0.45)";
  ctx.lineWidth = R * 0.010;
  dialCircle(ctx, c, R * 0.965);
  ctx.stroke();
  dialCircle(ctx, c, R * 0.905);
  ctx.stroke();
  for (let i = 0; i < 300; i += 1) {
    const major = i % 5 === 0;
    const theta = (i / 300) * Math.PI * 2 - Math.PI / 2;
    const inner = R * (major ? 0.912 : 0.924);
    const outer = R * 0.936;
    ctx.strokeStyle = major ? "rgba(238,238,232,0.95)"
      : "rgba(216,216,210,0.62)";
    ctx.lineWidth = Math.max(1, R * (major ? 0.007 : 0.003));
    ctx.beginPath();
    ctx.moveTo(c + Math.cos(theta) * inner, c + Math.sin(theta) * inner);
    ctx.lineTo(c + Math.cos(theta) * outer, c + Math.sin(theta) * outer);
    ctx.stroke();
  }

  const rx = R * 0.44;
  const rr = R * 0.245;
  const ry = R * 0.44;
  paintRegister(ctx, c - rx, c, rr,
    [["60", 0], ["40", 240], ["20", 120]]);
  paintRegister(ctx, c + rx, c, rr,
    [["30", 0], ["20", 240], ["10", 120]]);
  paintRegister(ctx, c, c + ry, rr,
    [["12", 0], ["9", 270], ["6", 180], ["3", 90]]);

  // Omega wordmark and model lines, as on the Moonwatch step dial.
  ctx.fillStyle = "#ecebe4";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `700 ${Math.round(R * 0.105)}px Georgia, "Times New Roman", serif`;
  ctx.fillText("\u03A9", c, c - R * 0.50);
  ctx.font = `600 ${Math.round(R * 0.072)}px Georgia, "Times New Roman", serif`;
  dialSpacedText(ctx, "OMEGA", c, c - R * 0.395, R * 0.012);
  ctx.font = `italic 600 ${Math.round(R * 0.062)}px Georgia, "Times New Roman", serif`;
  ctx.fillText("Speedmaster", c, c - R * 0.318);
  ctx.font = `600 ${Math.round(R * 0.033)}px "Helvetica Neue", Arial, sans-serif`;
  dialSpacedText(ctx, "PROFESSIONAL", c, c - R * 0.245, R * 0.008);
  ctx.fillStyle = "rgba(220,219,211,0.9)";
  ctx.font = `600 ${Math.round(R * 0.026)}px "Helvetica Neue", Arial, sans-serif`;
  dialSpacedText(ctx, "SWISS MADE", c, c + R * 0.845, R * 0.006);
}

function paintSpeedmasterBezel(ctx, size) {
  const c = size / 2;
  const R = size / 2;
  ctx.fillStyle = "#08090b";
  ctx.fillRect(0, 0, size, size);
  const base = ctx.createRadialGradient(c, c, R * 0.72, c, c, R);
  base.addColorStop(0, "#101318");
  base.addColorStop(0.85, "#090b0e");
  base.addColorStop(1, "#050607");
  dialCircle(ctx, c, R);
  ctx.fillStyle = base;
  ctx.fill();

  // Tachymeter graduations and the fifth-position minor ticks.
  for (let i = 0; i < 120; i += 1) {
    const theta = (i / 120) * Math.PI * 2 - Math.PI / 2;
    const major = i % 5 === 0;
    ctx.strokeStyle = major ? "rgba(238,236,228,0.95)"
      : "rgba(210,208,200,0.55)";
    ctx.lineWidth = Math.max(1, R * (major ? 0.006 : 0.0028));
    ctx.beginPath();
    ctx.moveTo(c + Math.cos(theta) * R * 0.935,
      c + Math.sin(theta) * R * 0.935);
    ctx.lineTo(c + Math.cos(theta) * R * 0.988,
      c + Math.sin(theta) * R * 0.988);
    ctx.stroke();
  }

  const values = [60, 65, 70, 75, 80, 85, 90, 100, 110, 120, 130, 140, 150,
    160, 170, 180, 190, 200, 225, 250, 275, 300, 350, 400, 500];
  ctx.fillStyle = "#efede5";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `600 ${Math.round(R * 0.044)}px "Helvetica Neue", Arial, sans-serif`;
  for (const value of values) {
    const angle = 21600 / value;
    const theta = (angle - 90) * Math.PI / 180;
    const radius = R * 0.858;
    const x = c + Math.cos(theta) * radius;
    const y = c + Math.sin(theta) * radius;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle * Math.PI / 180);
    ctx.fillText(String(value), 0, 0);
    ctx.restore();
  }

  // "TACHYMÈTRE" sits between the 60 and 65 marks on the reference bezel.
  const labelAngle = 12;
  const labelTheta = (labelAngle - 90) * Math.PI / 180;
  ctx.save();
  ctx.translate(c + Math.cos(labelTheta) * R * 0.912,
    c + Math.sin(labelTheta) * R * 0.912);
  ctx.rotate(labelAngle * Math.PI / 180);
  ctx.font = `600 ${Math.round(R * 0.026)}px "Helvetica Neue", Arial, sans-serif`;
  ctx.textAlign = "center";
  dialSpacedText(ctx, "TACHYM\u00C8TRE", 0, 0, R * 0.005);
  ctx.restore();

  // "Dot over 90": the small lume pip just outside the 90 numeral.
  const dotTheta = (21600 / 90 - 90) * Math.PI / 180;
  ctx.beginPath();
  ctx.arc(c + Math.cos(dotTheta) * R * 0.905,
    c + Math.sin(dotTheta) * R * 0.905, R * 0.011, 0, Math.PI * 2);
  ctx.fillStyle = "#efede5";
  ctx.fill();
}

function paintNautilusDial(ctx, size) {
  const c = size / 2;
  const R = size / 2;
  ctx.fillStyle = "#3c432a";
  ctx.fillRect(0, 0, size, size);
  const base = ctx.createRadialGradient(c * 0.9, c * 0.86, R * 0.02, c, c, R);
  base.addColorStop(0, "#9aa274");
  base.addColorStop(0.42, "#78804f");
  base.addColorStop(0.78, "#5a6038");
  base.addColorStop(1, "#3f4527");
  dialCircle(ctx, c, R);
  ctx.fillStyle = base;
  ctx.fill();

  // Horizontal embossed ribbing, the 5711's signature dial texture.
  ctx.save();
  dialCircle(ctx, c, R);
  ctx.clip();
  const step = Math.max(4, R * 0.033);
  for (let y = c - R; y <= c + R; y += step) {
    ctx.strokeStyle = "rgba(236,237,214,0.20)";
    ctx.lineWidth = Math.max(1, R * 0.006);
    ctx.beginPath();
    ctx.moveTo(0, y + step * 0.18);
    ctx.lineTo(size, y + step * 0.18);
    ctx.stroke();
    ctx.strokeStyle = "rgba(22,27,14,0.30)";
    ctx.beginPath();
    ctx.moveTo(0, y + step * 0.72);
    ctx.lineTo(size, y + step * 0.72);
    ctx.stroke();
  }
  ctx.restore();

  // Fine minutes track.
  ctx.strokeStyle = "rgba(232,229,202,0.8)";
  for (let i = 0; i < 60; i += 1) {
    const major = i % 5 === 0;
    const theta = (i / 60) * Math.PI * 2 - Math.PI / 2;
    const inner = R * (major ? 0.925 : 0.945);
    ctx.lineWidth = Math.max(1, R * (major ? 0.006 : 0.0025));
    ctx.beginPath();
    ctx.moveTo(c + Math.cos(theta) * inner, c + Math.sin(theta) * inner);
    ctx.lineTo(c + Math.cos(theta) * R * 0.972,
      c + Math.sin(theta) * R * 0.972);
    ctx.stroke();
  }

  ctx.fillStyle = "#eee9cc";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `600 ${Math.round(R * 0.030)}px "Helvetica Neue", Arial, sans-serif`;
  dialSpacedText(ctx, "PATEK PHILIPPE", c, c - R * 0.60, R * 0.007);
  ctx.font = `500 ${Math.round(R * 0.023)}px "Helvetica Neue", Arial, sans-serif`;
  dialSpacedText(ctx, "GENEVE", c, c - R * 0.545, R * 0.009);
  ctx.fillStyle = "rgba(232,229,202,0.82)";
  ctx.font = `500 ${Math.round(R * 0.022)}px "Helvetica Neue", Arial, sans-serif`;
  dialSpacedText(ctx, "SWISS MADE", c, c + R * 0.86, R * 0.005);
}

function paintRoyalOakDial(ctx, size) {
  const c = size / 2;
  const R = size / 2;
  ctx.fillStyle = "#0f2436";
  ctx.fillRect(0, 0, size, size);
  const base = ctx.createRadialGradient(c * 0.88, c * 0.84, R * 0.02, c, c, R);
  base.addColorStop(0, "#2f5a80");
  base.addColorStop(0.5, "#1f4569");
  base.addColorStop(1, "#102a42");
  dialCircle(ctx, c, R);
  ctx.fillStyle = base;
  ctx.fill();

  // Grande Tapisserie: a grid of raised pyramids, faked with alternating
  // bevels.  It is a printed stand-in for the stamped dial, not a stamping.
  ctx.save();
  dialCircle(ctx, c, R * 0.985);
  ctx.clip();
  const cell = R * 0.052;
  for (let row = -Math.ceil(R / cell); row <= Math.ceil(R / cell); row += 1) {
    for (let col = -Math.ceil(R / cell); col <= Math.ceil(R / cell); col += 1) {
      const x = c + col * cell;
      const y = c + row * cell;
      if ((x - c) ** 2 + (y - c) ** 2 > (R * 1.02) ** 2) continue;
      ctx.fillStyle = (row + col) % 2 ? "rgba(78,124,164,0.30)"
        : "rgba(11,31,49,0.34)";
      ctx.fillRect(x + 1, y + 1, cell - 2, cell - 2);
      ctx.strokeStyle = "rgba(168,198,224,0.22)";
      ctx.lineWidth = Math.max(1, cell * 0.07);
      ctx.beginPath();
      ctx.moveTo(x + 1, y + cell - 2);
      ctx.lineTo(x + 1, y + 1);
      ctx.lineTo(x + cell - 2, y + 1);
      ctx.stroke();
      ctx.strokeStyle = "rgba(5,17,28,0.30)";
      ctx.beginPath();
      ctx.moveTo(x + cell - 2, y + 1);
      ctx.lineTo(x + cell - 2, y + cell - 2);
      ctx.lineTo(x + 1, y + cell - 2);
      ctx.stroke();
    }
  }
  ctx.restore();

  ctx.strokeStyle = "rgba(226,232,238,0.72)";
  for (let i = 0; i < 60; i += 1) {
    const major = i % 5 === 0;
    const theta = (i / 60) * Math.PI * 2 - Math.PI / 2;
    const inner = R * (major ? 0.930 : 0.950);
    ctx.lineWidth = Math.max(1, R * (major ? 0.006 : 0.0025));
    ctx.beginPath();
    ctx.moveTo(c + Math.cos(theta) * inner, c + Math.sin(theta) * inner);
    ctx.lineTo(c + Math.cos(theta) * R * 0.975,
      c + Math.sin(theta) * R * 0.975);
    ctx.stroke();
  }

  ctx.fillStyle = "#eef2f6";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `600 ${Math.round(R * 0.030)}px "Helvetica Neue", Arial, sans-serif`;
  dialSpacedText(ctx, "AUDEMARS PIGUET", c, c - R * 0.585, R * 0.006);
  ctx.font = `500 ${Math.round(R * 0.020)}px "Helvetica Neue", Arial, sans-serif`;
  dialSpacedText(ctx, "AUTOMATIC", c, c - R * 0.535, R * 0.008);
  ctx.fillStyle = "rgba(226,232,238,0.82)";
  ctx.font = `500 ${Math.round(R * 0.021)}px "Helvetica Neue", Arial, sans-serif`;
  dialSpacedText(ctx, "SWISS MADE", c, c + R * 0.86, R * 0.005);
}

const DIAL_PAINTERS = {
  speedmaster: paintSpeedmasterDial,
  speedmaster_bezel: paintSpeedmasterBezel,
  nautilus: paintNautilusDial,
  royaloak: paintRoyalOakDial,
};

function applyQualityMaterials() {
  const vantara = S.watchArt === "vantara";
  for (const part of S.parts) {
    const material = part.material;
    const extras = material?.userData?.sourceExtras || {};
    const kind = String(extras.texture || "none");
    if (material?.isMeshStandardMaterial) {
      const preset = QUALITY[S.quality] || QUALITY.high;
      const role = part.userData?.role || "part";
      const materialKey = String(extras.material_key || "");
      material.bumpMap = kind !== "none" && S.quality !== "low"
        ? patternTexture(kind, preset.texture || 256,
          textureSeed(extras, role, kind)) : null;
      if (kind === "scales") material.bumpScale = 0.30;
      if (material.userData?.dialArt) {
        const art = material.userData.dialArt;
        const normal = preset.normal ? dialArtNormalTexture(material.map) : null;
        material.normalMap = normal;
        if (normal) {
          const normalScale = 0.55;
          material.normalScale.set(normalScale, normalScale);
        }
        material.envMapIntensity = Math.min(envIntensity(role), 0.30);
      } else if (material.userData?.textureArt) {
        // Embedded reference reliefs keep their matte dielectric lighting
        // regardless of the Vantara role presets.
        material.envMapIntensity = envIntensity(role);
      } else {
        let boost = 1.0;
        if (vantara) {
          if (role === "case" && materialKey === "steel") boost = 1.70;
          else if (role === "case" && materialKey === "rose_gold") boost = 1.65;
          else if (role === "case" && materialKey === "dial") {
            boost = String(extras.finish || "") === "matte" ? 0.85 : 1.25;
          } else if (role === "dial" && materialKey === "dial") boost = 1.02;
          else if (role === "hand" && materialKey === "dial") boost = 1.10;
          else if (materialKey === "gold" || materialKey === "rose_gold") boost = 1.55;
          else if (role === "custom" && materialKey === "steel") boost = 1.50;
          else if (role === "custom") boost = 1.05;
          else if (role === "complication") boost = 1.35;
          else if (role === "strap") boost = 0.85;
          else if (role === "movement") boost = 1.15;
        }
        material.envMapIntensity = envIntensity(role) * boost;
      }
      material.needsUpdate = true;
    }
  }
}

function setQuality(name) {
  const key = String(name || "").toLowerCase();
  if (!QUALITY[key]) return S.quality;
  S.quality = key;
  try { window.localStorage?.setItem("watchcad.renderQuality", key); } catch { /* private mode */ }
  const preset = QUALITY[key];
  if (S.renderer) {
    S.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, preset.pixelRatio));
    S.renderer.toneMappingExposure = qualityExposure();
    S.renderer.shadowMap.enabled = preset.shadows;
  }
  if (S.keyLight?.shadow) {
    S.keyLight.castShadow = preset.shadows;
    S.keyLight.shadow.mapSize.set(preset.shadowMap, preset.shadowMap);
    S.keyLight.shadow.map?.dispose?.();
    S.keyLight.shadow.map = null;
  }
  applyQualityMaterials();
  resize();
  load();
  emit("watchcad:quality-changed", { quality: key });
  return key;
}

function setBackground(name) {
  const key = String(name || "").toLowerCase();
  const preset = BACKGROUNDS[key] || BACKGROUNDS.studio;
  S.background = BACKGROUNDS[key] ? key : "studio";
  try { window.localStorage?.setItem("watchcad.background", S.background); } catch { /* private mode */ }
  if (S.scene) S.scene.background = preset.color === null ? null : new THREE.Color(preset.color);
  if (S.shadowPlane?.material) {
    S.shadowPlane.material.opacity = key === "dark" || key === "blueprint" ? 0.28 : 0.16;
  }
  requestRender(true);
  emit("watchcad:background-changed", { background: S.background });
  return S.background;
}

function installShadowPlane() {
  if (S.shadowPlane) {
    S.scene.remove(S.shadowPlane);
    disposeObject(S.shadowPlane);
  }
  const size = S.radius * 6;
  const plane = new THREE.Mesh(
    new THREE.PlaneGeometry(size, size),
    new THREE.ShadowMaterial({ color: 0x1b2430, opacity: 0.16 }),
  );
  plane.position.set(0, 0, -S.radius * 1.25);
  plane.receiveShadow = true;
  S.scene.add(plane);
  S.shadowPlane = plane;
}

function aimKeyLight() {
  const key = S.keyLight;
  if (!key) return;
  const r = Math.max(20, S.radius);
  key.position.set(-r * 1.8, -r * 2.1, r * 3.2);
  key.target.position.set(0, 0, 0);
  key.target.updateMatrixWorld();
  const cam = key.shadow.camera;
  cam.left = -r * 1.6;
  cam.right = r * 1.6;
  cam.top = r * 1.6;
  cam.bottom = -r * 1.6;
  cam.near = 1;
  cam.far = r * 9;
  cam.updateProjectionMatrix();
}

function groupOf(part) {
  return part.userData.group || S.groups.get(part.name) || "Parts";
}

function setFromArray(value, current) {
  if (Array.isArray(value)) return new Set(value);
  if (value instanceof Set) return new Set(value);
  return current;
}

function setVisibility(state = {}) {
  S.hidden = setFromArray(state.hidden, S.hidden);
  S.hiddenParts = setFromArray(state.parts_hidden, S.hiddenParts);
  S.highlightParts = setFromArray(state.highlight, S.highlightParts);
  if (Array.isArray(state.isolate) || state.isolate instanceof Set) {
    S.isolate = setFromArray(state.isolate, null);
  } else if (Object.prototype.hasOwnProperty.call(state, "isolate")) {
    S.isolate = null;
  }
  if (Array.isArray(state.parts_isolate) || state.parts_isolate instanceof Set) {
    S.isolateParts = setFromArray(state.parts_isolate, null);
  } else if (Object.prototype.hasOwnProperty.call(state, "parts_isolate")) {
    S.isolateParts = null;
  }
  applyVisibility();
}

function applyVisibility() {
  const view = S.assemblyView;
  const viewVisible = view?.visibleGroups instanceof Set ? view.visibleGroups : null;
  const viewHidden = view?.hiddenGroups instanceof Set ? view.hiddenGroups : null;
  for (const part of S.parts) {
    const group = groupOf(part);
    const manifestVisible = (!viewVisible || viewVisible.has(group))
      && (!viewHidden || !viewHidden.has(group));
    const groupVisible = manifestVisible && !S.hidden.has(group)
      && (!S.isolate || S.isolate.has(group));
    const partVisible = !S.hiddenParts.has(part.name)
      && (!S.isolateParts || S.isolateParts.has(part.name));
    part.visible = groupVisible && partVisible;
    part.userData.dimmed = Boolean((S.isolate && !S.isolate.has(group))
      || (S.isolateParts && !S.isolateParts.has(part.name)));
  }
  applyEmissive();
  requestRender(true);
}

function setAssemblyView(value) {
  const id = typeof value === "string" ? value : String(value?.id || "custom");
  const base = ASSEMBLY_VIEWS[id] || ASSEMBLY_VIEWS.front;
  const manifest = typeof value === "object" && value ? value : { id };
  const clipRaw = Object.prototype.hasOwnProperty.call(manifest, "clip")
    ? manifest.clip : base.clip;
  const clip = clipRaw && ["x", "y", "z"].includes(String(clipRaw.axis))
    && Number.isFinite(Number(clipRaw.at_mm))
    ? { axis: String(clipRaw.axis), at_mm: Number(clipRaw.at_mm) } : null;
  const offsetsRaw = manifest.offsets_mm || base.offsets_mm || {};
  const offsets = {};
  for (const [group, vector] of Object.entries(offsetsRaw)) {
    if (Array.isArray(vector) && vector.length === 3
        && vector.every((item) => Number.isFinite(Number(item)))) {
      offsets[group] = vector.map(Number);
    }
  }
  S.assemblyView = {
    id,
    visibleGroups: Array.isArray(manifest.visible_groups)
      ? new Set(manifest.visible_groups) : null,
    hiddenGroups: Array.isArray(manifest.hidden_groups)
      ? new Set(manifest.hidden_groups) : null,
    clip,
    offsets,
    camera: manifest.camera || base.camera || null,
  };
  applyVisibility();
  applyExplode();
  applyClipping();
  if (S.assemblyView.camera) placeCameraFromManifest(S.assemblyView.camera);
  return assemblyViewState();
}

function assemblyViewState() {
  const view = S.assemblyView;
  return {
    id: view?.id || "three",
    visibleGroups: view?.visibleGroups ? [...view.visibleGroups] : null,
    hiddenGroups: view?.hiddenGroups ? [...view.hiddenGroups] : [],
    clip: view?.clip ? { ...view.clip } : null,
    offsets_mm: view ? { ...view.offsets } : {},
    applied: Boolean(view),
  };
}

function placeCameraFromManifest(camera) {
  if (!S.camera || !S.controls) return;
  const direction = new THREE.Vector3(
    Number(camera?.direction?.[0]) || 0,
    Number(camera?.direction?.[1]) || 0,
    Number(camera?.direction?.[2]) || -1,
  );
  if (direction.lengthSq() < 1e-9) direction.set(0, 0, 1);
  direction.normalize();
  const target = S.center.clone();
  if (Array.isArray(camera?.target) && camera.target.length === 3) {
    target.add(new THREE.Vector3(Number(camera.target[0]) || 0,
      Number(camera.target[1]) || 0, Number(camera.target[2]) || 0));
  }
  const distance = fitDistance() * 1.02;
  S.controls.target.copy(target);
  S.camera.position.copy(target).add(direction.multiplyScalar(distance));
  S.camera.lookAt(target);
  if (S.camera.isOrthographicCamera) {
    S.orthoHalfHeight = Math.tan((S.fov * Math.PI / 180) / 2) * distance;
    applyOrthoFrustum();
    S.camera.updateProjectionMatrix();
  }
  S.view = S.assemblyView?.id || S.view;
  S.controls.update();
  requestRender(true);
}

function applyClipping() {
  const clip = S.assemblyView?.clip;
  const planes = [];
  if (clip) {
    const normal = new THREE.Vector3();
    normal[clip.axis] = 1;
    planes.push(new THREE.Plane(normal, -clip.at_mm));
  }
  if (S.renderer) S.renderer.localClippingEnabled = Boolean(planes.length);
  for (const part of S.parts) {
    const materials = Array.isArray(part.material) ? part.material : [part.material];
    for (const material of materials) {
      if (!material) continue;
      material.clippingPlanes = planes.length ? planes : null;
      material.clipShadows = Boolean(planes.length);
      material.needsUpdate = true;
    }
  }
  requestRender(true);
}

function visibilityState() {
  return {
    hidden: [...S.hidden],
    isolate: S.isolate ? [...S.isolate] : null,
    partsHidden: [...S.hiddenParts],
    partsIsolate: S.isolateParts ? [...S.isolateParts] : null,
    highlight: [...S.highlightParts],
    selected: S.selected,
  };
}

function cameraState() {
  if (!S.camera || !S.controls) return null;
  const position = S.camera.position.clone();
  const target = S.controls.target.clone();
  return {
    position: position.toArray(),
    target: target.toArray(),
    distance: position.distanceTo(target),
    fov: S.camera.fov || S.fov,
    aspect: S.camera.aspect || S.aspect,
    projection: S.projection,
    minDistance: S.controls.minDistance,
    maxDistance: S.controls.maxDistance,
  };
}

function pointerRay(clientX, clientY) {
  if (!S.camera || !S.renderer) return null;
  const rect = S.renderer.domElement.getBoundingClientRect();
  const x = Number.isFinite(clientX) ? clientX : rect.left + rect.width / 2;
  const y = Number.isFinite(clientY) ? clientY : rect.top + rect.height / 2;
  const pointer = new THREE.Vector2(
    ((x - rect.left) / Math.max(1, rect.width)) * 2 - 1,
    -((y - rect.top) / Math.max(1, rect.height)) * 2 + 1,
  );
  S.camera.updateMatrixWorld();
  const ray = new THREE.Raycaster();
  ray.setFromCamera(pointer, S.camera);
  return ray.ray;
}

function targetPlane() {
  if (!S.camera || !S.controls) return null;
  const normal = new THREE.Vector3();
  S.camera.getWorldDirection(normal);
  return new THREE.Plane().setFromNormalAndCoplanarPoint(normal, S.controls.target);
}

function pointerPoint(clientX, clientY) {
  const ray = pointerRay(clientX, clientY);
  const plane = targetPlane();
  if (!ray || !plane) return null;
  const point = new THREE.Vector3();
  return ray.intersectPlane(plane, point) ? point.toArray() : null;
}

function projectPoint(world) {
  if (!S.camera || !S.renderer || !world) return null;
  const vector = Array.isArray(world)
    ? new THREE.Vector3(Number(world[0]) || 0, Number(world[1]) || 0, Number(world[2]) || 0)
    : new THREE.Vector3(Number(world.x) || 0, Number(world.y) || 0, Number(world.z) || 0);
  S.camera.updateMatrixWorld();
  const projected = vector.project(S.camera);
  const rect = S.renderer.domElement.getBoundingClientRect();
  return {
    x: rect.left + ((projected.x + 1) / 2) * rect.width,
    y: rect.top + ((1 - projected.y) / 2) * rect.height,
    ndc: [projected.x, projected.y],
    depth: projected.z,
  };
}

function zoomAt(clientX, clientY, factor) {
  if (!S.camera || !S.controls) return cameraState();
  const before = pointerPoint(clientX, clientY);
  const offset = S.camera.position.clone().sub(S.controls.target);
  const distance = Math.max(S.controls.minDistance,
    Math.min(S.controls.maxDistance,
      offset.length() * Math.max(0.01, Number(factor) || 1)));
  offset.setLength(distance);
  S.camera.position.copy(S.controls.target).add(offset);
  S.camera.lookAt(S.controls.target);
  S.camera.updateMatrixWorld();

  // Normalise the dolly through OrbitControls first (damping, clamps and
  // orientation), then apply the pointer-plane correction.  Applying the
  // correction before update() lets the controls' spherical pass shift the
  // anchor slightly, so the order here is deliberate.
  S.controls.update();
  if (before) {
    const afterPoint = new THREE.Vector3();
    const afterRay = pointerRay(clientX, clientY);
    const afterPlane = targetPlane();
    if (afterRay && afterRay.intersectPlane(afterPlane, afterPoint)) {
      const shift = new THREE.Vector3(...before).sub(afterPoint);
      S.camera.position.add(shift);
      S.controls.target.add(shift);
      S.camera.lookAt(S.controls.target);
      S.camera.updateMatrixWorld();
    }
  }
  if (S.camera.isOrthographicCamera) {
    S.orthoHalfHeight = Math.max(1,
      S.orthoHalfHeight * Math.max(0.01, Number(factor) || 1));
    applyOrthoFrustum();
    S.camera.updateProjectionMatrix();
  }
  requestRender(true);
  return cameraState();
}

function zoom(factor) {
  if (!S.camera || !S.controls) return;
  const rect = S.renderer.domElement.getBoundingClientRect();
  zoomAt(rect.left + rect.width / 2, rect.top + rect.height / 2, factor);
}

function setExplode(value) {
  S.explode = Math.max(0, Math.min(2.5, Number(value) || 0));
  applyExplode();
}

function applyExplode() {
  const offsets = S.assemblyView?.offsets || {};
  for (const part of S.parts) {
    const group = groupOf(part);
    const offset = offsets[group] || [0, 0, 0];
    const center = part.userData.explodeCenter?.z ?? 0;
    const pivot = part.userData.motionCenter;
    part.position.set(
      (Number(offset[0]) || 0) + (pivot?.x || 0),
      (Number(offset[1]) || 0) + (pivot?.y || 0),
      (Number(offset[2]) || 0) + center * S.explode * 0.9 + (pivot?.z || 0),
    );
    // Translation motion is applied relative to this static base pose so
    // stopping motion restores the exploded/assembled transform exactly.
    if (part.userData.motion?.basePosition) {
      part.userData.motion.basePosition.copy(part.position);
    }
  }
  requestRender(true);
}

function applyEmissive() {
  for (const part of S.parts) {
    const material = part.material;
    if (!material?.emissive) continue;
    if (!material.userData.baseEmissive) {
      material.userData.baseEmissive = material.emissive.clone();
    }
    if (S.selected && part.name === S.selected) material.emissive.setHex(0x7a5a18);
    else if (S.highlightParts.has(part.name)) material.emissive.setHex(0x35506d);
    else material.emissive.copy(material.userData.baseEmissive);
  }
}

function selectByName(name) {
  S.selected = name || null;
  applyEmissive();
  requestRender(true);
}

function pick(clientX, clientY) {
  if (!S.parts.length) return;
  const rect = S.renderer.domElement.getBoundingClientRect();
  const pointer = new THREE.Vector2(
    ((clientX - rect.left) / rect.width) * 2 - 1,
    -((clientY - rect.top) / rect.height) * 2 + 1,
  );
  const ray = new THREE.Raycaster();
  ray.setFromCamera(pointer, S.camera);
  const hits = ray.intersectObjects(S.parts.filter((part) => part.visible), false);
  const hit = hits.find((item) => item.object.visible);
  if (!hit) {
    selectByName(null);
    emit("watchcad:select-part", null);
    return;
  }
  const part = hit.object;
  selectByName(part.name);
  emit("watchcad:select-part", {
    name: part.name,
    role: part.userData.role || "part",
    group: groupOf(part),
    point: [hit.point.x, hit.point.y, hit.point.z],
  });
}

function disposeObject(object) {
  const ownedTextures = new Set();
  object?.traverse?.((child) => {
    if (!child.isMesh) return;
    child.geometry?.dispose?.();
    S.stats.disposedGeometries += 1;
    const materials = Array.isArray(child.material) ? child.material : [child.material];
    for (const material of materials) {
      // Only textures that arrived embedded with this model are owned here.
      // Cached procedural textures are shared by later models and must never
      // be disposed with a material.
      for (const texture of material?.userData?.ownedTextures || []) {
        if (texture?.isTexture) ownedTextures.add(texture);
      }
      material?.dispose?.();
      S.stats.disposedMaterials += 1;
    }
  });
  for (const texture of ownedTextures) {
    texture.dispose?.();
    S.stats.disposedTextures += 1;
  }
}

function resourceStats() {
  const geometries = new Set();
  const materials = new Set();
  const textures = new Set();
  S.scene?.traverse((child) => {
    if (!child.isMesh) return;
    if (child.geometry) geometries.add(child.geometry);
    const list = Array.isArray(child.material) ? child.material : [child.material];
    for (const material of list) {
      if (!material) continue;
      materials.add(material);
      for (const value of Object.values(material)) {
        if (value?.isTexture) textures.add(value);
      }
    }
  });
  const cached = [...S.textureCache.values()];
  return {
    geometries: geometries.size,
    materials: materials.size,
    textures: textures.size,
    textureCache: cached.length,
    cachedTexturesReferenced: cached.filter((texture) => textures.has(texture)).length,
    rendererGeometries: S.renderer?.info?.memory?.geometries ?? 0,
    rendererTextures: S.renderer?.info?.memory?.textures ?? 0,
    renderCalls: S.renderer?.info?.render?.calls ?? 0,
    frames: S.stats.frames,
    renders: S.stats.renders,
    disposedGeometries: S.stats.disposedGeometries,
    disposedMaterials: S.stats.disposedMaterials,
    disposedTextures: S.stats.disposedTextures,
    listeners: listenerCounts(),
    activeLoads: S.activeLoad ? 1 : 0,
    pendingLoads: S.pendingLoad ? 1 : 0,
    framePending: Boolean(S.frame),
    disposed: S.disposed,
  };
}

function disposeAll() {
  if (S.disposed) return;
  S.disposed = true;
  invalidateLoads();
  if (S.frame && window.cancelAnimationFrame) window.cancelAnimationFrame(S.frame);
  S.frame = 0;
  S.motion.enabled = false;
  S.motion.parts = [];
  S.motion.count = 0;
  if (S.root) {
    S.scene?.remove(S.root);
    disposeObject(S.root);
    S.root = null;
    S.parts = [];
  }
  if (S.shadowPlane) {
    S.scene?.remove(S.shadowPlane);
    disposeObject(S.shadowPlane);
    S.shadowPlane = null;
  }
  for (const texture of S.textureCache.values()) {
    texture?.dispose?.();
    S.stats.disposedTextures += 1;
  }
  S.textureCache.clear();
  S.keyLight?.shadow?.map?.dispose?.();
  if (S.keyLight?.shadow) S.keyLight.shadow.map = null;
  S.env?.dispose?.();
  try { S.resizeObserver?.disconnect?.(); } catch { /* detached */ }
  S.resizeObserver = null;
  untrackAll();
  S.controls?.dispose?.();
  S.renderer?.dispose?.();
  S.scene?.clear?.();
}

if (init()) {
  load();
}

export { S as viewerState };
