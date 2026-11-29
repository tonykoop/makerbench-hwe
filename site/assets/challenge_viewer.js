// Interactive 3D CAD Viewer for MakerBench Flagship Challenges (Three.js + STLLoader + OrbitControls).
// Renders submitted competition CAD meshes with Solid / X-Ray / Wireframe modes,
// 3D COTS keep-out box overlays, ground/roof reference grid, and smooth orbit controls.

import * as THREE from "three";
import { STLLoader } from "three/addons/loaders/STLLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

let activeDispose = null;

export function unmountChallengeViewer() {
  if (typeof activeDispose === "function") {
    try {
      activeDispose();
    } catch (_) {}
    activeDispose = null;
  }
}

export function mountChallengeViewer(container, options) {
  unmountChallengeViewer();
  if (!container || !options || !options.stlUrl) return;

  container.innerHTML = "";
  const width = Math.max(container.clientWidth || 720, 320);
  const height = 430;

  // Toolbar overlay
  const toolbar = document.createElement("div");
  toolbar.className = "ch-3d-toolbar";

  const makeBtn = (label, pressed, onClick) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "ch-3d-btn";
    b.textContent = label;
    if (pressed !== null) b.setAttribute("aria-pressed", String(pressed));
    b.addEventListener("click", () => onClick(b));
    return b;
  };

  const canvasWrap = document.createElement("div");
  canvasWrap.className = "ch-3d-canvas";
  canvasWrap.style.height = height + "px";

  const statusNote = document.createElement("div");
  statusNote.className = "ch-3d-status";
  statusNote.textContent = "Loading 3D CAD mesh…";

  container.appendChild(toolbar);
  container.appendChild(canvasWrap);
  container.appendChild(statusNote);

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
  } catch (err) {
    statusNote.textContent = "WebGL unavailable in this browser — switch tabs to view orthographic & solver renders.";
    return;
  }

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(width, height);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.08;
  canvasWrap.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0b1220);

  const camera = new THREE.PerspectiveCamera(42, width / height, 0.1, 50000);

  // Studio 3-point lighting
  scene.add(new THREE.AmbientLight(0xdbeafe, 0.55));
  const key = new THREE.DirectionalLight(0xffffff, 1.25);
  key.position.set(1.2, 1.5, 1.3);
  scene.add(key);
  const rim = new THREE.DirectionalLight(0x38bdf8, 0.65);
  rim.position.set(-1.2, 0.6, -1.0);
  scene.add(rim);
  const fill = new THREE.DirectionalLight(0xfbbf24, 0.25);
  fill.position.set(0.4, -1.0, 0.8);
  scene.add(fill);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.autoRotate = true;
  controls.autoRotateSpeed = 1.3;

  // CAD models are Z-up (roof at Z=0); map CAD Z-up -> Three.js Y-up via root group rotation.
  const modelRoot = new THREE.Group();
  modelRoot.rotation.x = -Math.PI / 2;
  scene.add(modelRoot);

  let solidMesh = null;
  let edgeLines = null;
  let cotsGroup = new THREE.Group();
  let gridHelper = null;
  let defaultCamPos = new THREE.Vector3(240, 140, 240);
  let defaultTarget = new THREE.Vector3(0, 30, 0);
  let xrayOn = false;
  let wireOn = false;
  let cotsOn = Boolean(options.cotsKit && options.cotsKit.some((c) => c.keepout_center_mm));

  // Build translucent 3D COTS keep-out overlays (in CAD Z-up coordinates inside modelRoot)
  if (cotsOn) {
    options.cotsKit.forEach((c) => {
      if (!c.keepout_center_mm || !c.size_mm) return;
      const [sx, sy, sz] = c.size_mm;
      const [cx, cy, cz] = c.keepout_center_mm;
      const color = c.requires_sky_view ? 0xfbbf24 : 0x34d399;
      const boxGeo = new THREE.BoxGeometry(sx, sy, sz);
      const boxMat = new THREE.MeshStandardMaterial({
        color,
        transparent: true,
        opacity: 0.42,
        roughness: 0.35,
        depthWrite: false,
      });
      const box = new THREE.Mesh(boxGeo, boxMat);
      box.position.set(cx, cy, cz);
      const boxEdge = new THREE.LineSegments(
        new THREE.EdgesGeometry(boxGeo),
        new THREE.LineBasicMaterial({ color })
      );
      box.add(boxEdge);
      cotsGroup.add(box);
    });
    cotsGroup.visible = false; // Turn on automatically when X-Ray or COTS toggle is clicked
    modelRoot.add(cotsGroup);
  }

  const applyMaterialState = () => {
    if (!solidMesh) return;
    solidMesh.material.transparent = xrayOn;
    solidMesh.material.opacity = xrayOn ? 0.34 : 1.0;
    solidMesh.material.depthWrite = !xrayOn;
    solidMesh.material.needsUpdate = true;
    if (edgeLines) edgeLines.visible = wireOn || xrayOn;
  };

  toolbar.appendChild(
    makeBtn("X-Ray", false, (btn) => {
      xrayOn = !xrayOn;
      btn.setAttribute("aria-pressed", String(xrayOn));
      if (xrayOn && cotsOn && !cotsGroup.visible) {
        cotsGroup.visible = true;
        const cb = toolbar.querySelector("[data-cots-btn]");
        if (cb) cb.setAttribute("aria-pressed", "true");
      }
      applyMaterialState();
    })
  );

  toolbar.appendChild(
    makeBtn("Edges", false, (btn) => {
      wireOn = !wireOn;
      btn.setAttribute("aria-pressed", String(wireOn));
      applyMaterialState();
    })
  );

  if (cotsOn) {
    const cotsBtn = makeBtn("COTS Kit", false, (btn) => {
      cotsGroup.visible = !cotsGroup.visible;
      btn.setAttribute("aria-pressed", String(cotsGroup.visible));
      if (cotsGroup.visible && !xrayOn) {
        xrayOn = true;
        const xb = toolbar.firstChild;
        if (xb) xb.setAttribute("aria-pressed", "true");
        applyMaterialState();
      }
    });
    cotsBtn.setAttribute("data-cots-btn", "1");
    toolbar.appendChild(cotsBtn);
  }

  toolbar.appendChild(
    makeBtn("Auto-Spin", true, (btn) => {
      controls.autoRotate = !controls.autoRotate;
      btn.setAttribute("aria-pressed", String(controls.autoRotate));
    })
  );

  toolbar.appendChild(
    makeBtn("Reset View", null, () => {
      camera.position.copy(defaultCamPos);
      controls.target.copy(defaultTarget);
      controls.update();
    })
  );

  const hint = document.createElement("span");
  hint.className = "ch-3d-hint";
  hint.textContent = "Drag to orbit · Scroll to zoom · Right-drag to pan";
  toolbar.appendChild(hint);

  const loader = new STLLoader();
  loader.load(
    options.stlUrl,
    (geometry) => {
      geometry.computeVertexNormals();
      geometry.computeBoundingBox();
      const bb = geometry.boundingBox;
      const size = new THREE.Vector3();
      const center = new THREE.Vector3();
      bb.getSize(size);
      bb.getCenter(center);

      const isWood = (options.domain || "").indexOf("instrument") !== -1;
      const mat = new THREE.MeshStandardMaterial({
        color: isWood ? 0xd99b52 : 0x38bdf8,
        metalness: isWood ? 0.05 : 0.18,
        roughness: isWood ? 0.58 : 0.36,
        side: THREE.DoubleSide,
      });
      solidMesh = new THREE.Mesh(geometry, mat);
      modelRoot.add(solidMesh);

      edgeLines = new THREE.LineSegments(
        new THREE.EdgesGeometry(geometry, 24),
        new THREE.LineBasicMaterial({ color: 0xe2e8f0, transparent: true, opacity: 0.45 })
      );
      edgeLines.visible = false;
      modelRoot.add(edgeLines);

      // Ground / vehicle-roof reference grid at Three.js Y = bb.min.z (CAD z_min)
      const maxDim = Math.max(size.x, size.y, size.z, 50);
      gridHelper = new THREE.GridHelper(maxDim * 2.2, 20, 0x334155, 0x1e293b);
      gridHelper.position.set(center.x, bb.min.z - 0.5, -center.y);
      scene.add(gridHelper);

      // Frame camera cleanly in Three.js Y-up space (CAD (x, y, z) -> Three (x, z, -y))
      defaultTarget.set(center.x, center.z, -center.y);
      const dist = maxDim * 1.45;
      defaultCamPos.set(
        defaultTarget.x - dist * 0.72,
        defaultTarget.y + dist * 0.52,
        defaultTarget.z + dist * 0.85
      );
      camera.position.copy(defaultCamPos);
      camera.near = Math.max(maxDim / 1000, 0.1);
      camera.far = maxDim * 30;
      camera.updateProjectionMatrix();
      controls.target.copy(defaultTarget);
      controls.maxDistance = maxDim * 8;
      controls.update();

      const tris = geometry.attributes.position ? Math.round(geometry.attributes.position.count / 3) : 0;
      statusNote.textContent =
        `${size.x.toFixed(1)} × ${size.y.toFixed(1)} × ${size.z.toFixed(1)} mm  ·  ${tris.toLocaleString()} triangles`;
    },
    undefined,
    () => {
      statusNote.textContent = "Could not load 3D STL mesh.";
    }
  );

  let disposed = false;
  let rafId = 0;

  const onResize = () => {
    if (disposed) return;
    const w = Math.max(canvasWrap.clientWidth || width, 280);
    renderer.setSize(w, height);
    camera.aspect = w / height;
    camera.updateProjectionMatrix();
  };
  window.addEventListener("resize", onResize);

  const animate = () => {
    if (disposed) return;
    rafId = requestAnimationFrame(animate);
    controls.update();
    renderer.render(scene, camera);
  };
  animate();

  activeDispose = () => {
    disposed = true;
    cancelAnimationFrame(rafId);
    window.removeEventListener("resize", onResize);
    controls.dispose();
    renderer.dispose();
  };
}

// Expose to non-module challenge.js cleanly
window.MakerBenchChallenge3D = {
  mount: mountChallengeViewer,
  unmount: unmountChallengeViewer,
};
