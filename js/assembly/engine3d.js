/**
 * Universal 3D Assembly Engine (Three.js)
 * Completely generic: Renders any ConstructionObject without hardcoded models.
 */
import { GeometryEngine } from '../core/geometry.js';
import { ExplodeEngine } from './explode.js';
import { AssemblySequencer } from './sequencer.js';
import { AppState } from '../core/config.js';

const ENGINE_BATCH_THRESHOLD = 300;

const ENGINE_SOLID_VS = `
attribute vec3 aOffset; attribute vec3 aColor; attribute float aHi; attribute float aVis;
varying vec3 vNormal; varying vec3 vColor; varying float vHi; varying float vVis;
void main() {
  vNormal = normalize(normalMatrix * normal);
  vColor = aColor;
  vHi = aHi;
  vVis = aVis;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position + aOffset, 1.0);
}`;
const ENGINE_SOLID_FS = `
varying vec3 vNormal; varying vec3 vColor; varying float vHi; varying float vVis;
void main() {
  if (vVis < 0.5) discard;
  vec3 n = normalize(vNormal);
  float hemi = 0.55 + 0.30 * n.y;
  float sun = 0.45 * max(dot(n, normalize(vec3(0.45, 0.80, 0.35))), 0.0);
  vec3 c = vColor * min(hemi + sun, 1.15);
  if (vHi > 0.5) c = mix(c, vec3(0.01, 0.52, 0.78), 0.50);
  gl_FragColor = vec4(c, 1.0);
}`;
const ENGINE_LINE_VS = `
attribute vec3 aOffset; attribute float aVis;
varying float vVis;
void main() {
  vVis = aVis;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position + aOffset, 1.0);
}`;
const ENGINE_LINE_FS = `
varying float vVis;
void main() {
  if (vVis < 0.5) discard;
  gl_FragColor = vec4(0.118, 0.071, 0.051, 0.85);
}`;

export class Engine3D {
  constructor(containerElement, onPartSelected) {
    this.container = containerElement;
    this.onPartSelected = onPartSelected;

    this.scene = null;
    this.camera = null;
    this.renderer = null;
    this.rootGroup = null;
    this.meshMap = new Map();
    this.meshMap._engine = this;
    this._batched = null;
    this._needsRender = true;
    this._lineMat = null;

    this.raycaster = new THREE.Raycaster();
    this.mouse = new THREE.Vector2();

    this.isMouseDown = false;
    this.mouseX = 0;
    this.mouseY = 0;
    this.cameraAngleX = 0.55;
    this.cameraAngleY = -0.75;
    this.cameraDistance = 380;
    this.cameraTarget = new THREE.Vector3(0, 50, 0);

    this.initScene();
  }

  initScene() {
    const width = this.container.clientWidth || 800;
    const height = this.container.clientHeight || 600;

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x060911);

    this.camera = new THREE.PerspectiveCamera(40, width / height, 1, 3000);
    this.updateCameraTransform();

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, preserveDrawingBuffer: true });
    this.renderer.setSize(width, height);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;

    this.container.innerHTML = '';
    this.container.appendChild(this.renderer.domElement);

    // Warm Architectural Studio Lighting
    const ambientLight = new THREE.AmbientLight(0xfff7ed, 0.85);
    this.scene.add(ambientLight);

    this.sunLight = new THREE.DirectionalLight(0xffedd5, 0.95);
    this.sunLight.position.set(220, 350, 240);
    this.sunLight.castShadow = true;
    this.sunLight.shadow.mapSize.width = 2048;
    this.sunLight.shadow.mapSize.height = 2048;
    this.sunLight.shadow.bias = -0.0001;
    this.scene.add(this.sunLight);

    const rimLight = new THREE.DirectionalLight(0x38bdf8, 0.45);
    rimLight.position.set(-220, 180, -220);
    this.scene.add(rimLight);

    // Grid Bed
    const grid = new THREE.GridHelper(600, 60, 0x1e293b, 0x0f172a);
    grid.position.y = -2;
    this.scene.add(grid);

    this.rootGroup = new THREE.Group();
    this.scene.add(this.rootGroup);

    this.bindEvents();
    this.animate();
  }

  requestRender() {
    this._needsRender = true;
  }

  clearAssembly() {
    if (!this.rootGroup) return;
    while (this.rootGroup.children.length > 0) {
      const child = this.rootGroup.children[0];
      this.disposeObject(child);
      this.rootGroup.remove(child);
    }
    this._batched = null;
    this.meshMap.clear();
    this.meshMap._engine = this;
    this.requestRender();
  }

  disposeObject(obj) {
    if (!obj) return;
    obj.traverse(child => {
      if (child.geometry) {
        child.geometry.dispose();
      }
      if (child.material) {
        if (Array.isArray(child.material)) {
          child.material.forEach(m => m.dispose());
        } else {
          child.material.dispose();
        }
      }
    });
  }

  loadModel(model, materialThickness) {
    // Clear and dispose all existing meshes thoroughly
    this.clearAssembly();

    if (!model) return;

    const parts = model.parts || [];
    const large = parts.length > ENGINE_BATCH_THRESHOLD;
    if (this.sunLight) this.sunLight.castShadow = !large;

    if (large) {
      this._loadBatched(parts, materialThickness);
    } else {
      parts.forEach(part => {
        const group = this.buildPartGroup(part, materialThickness);
        if (group) {
          this.rootGroup.add(group);
          this.meshMap.set(part.id, group);
        }
      });
    }

    const { explodeFactor, activeStep, selectedPartId } = AppState.getState();
    if (parts.length > 0) {
      ExplodeEngine.applyExplode(this.meshMap, parts, explodeFactor);
      AssemblySequencer.applyStepFilter(this.meshMap, parts, activeStep);
      this.updateHighlight(selectedPartId);
    } else {
      this.updateHighlight(null);
    }
    this.requestRender();
  }

  _partGeoData(part, thickness) {
    let geoData = null;
    if (typeof part.generate2D === 'function') {
      try { geoData = part.generate2D(thickness, 0.15, 0.10); } catch (e) {}
    }
    if (!geoData && part.geometry && Array.isArray(part.geometry.outline)) {
      geoData = part.geometry;
    }
    if (!geoData || !Array.isArray(geoData.outline) || geoData.outline.length === 0) {
      const hw = (part.width || 40) / 2;
      const hl = (part.length || 40) / 2;
      geoData = { outline: [[-hw, -hl], [hw, -hl], [hw, hl], [-hw, hl]], cutouts: [] };
    }
    return geoData;
  }

  _loadBatched(parts, thickness) {
    const built = [];
    const euler = new THREE.Euler();
    const quat = new THREE.Quaternion();
    const scale = new THREE.Vector3(1, 1, 1);
    const mat4 = new THREE.Matrix4();
    const curveSegments = parts.length > 1000 ? 3 : 4;

    for (const part of parts) {
      const geoData = this._partGeoData(part, thickness);
      const geo = GeometryEngine.createThreeExtrude(geoData, thickness, { fast: true, curveSegments });
      if (!geo) continue;
      const posArr = part.getAssembledPos ? part.getAssembledPos(thickness) : (part.assembledPos || [0, 0, 0]);
      const rotArr = part.getAssembledRot ? part.getAssembledRot(thickness) : (part.assembledRot || [0, 0, 0]);
      euler.set(rotArr[0] || 0, rotArr[1] || 0, rotArr[2] || 0);
      quat.setFromEuler(euler);
      mat4.compose(new THREE.Vector3(posArr[0] || 0, posArr[1] || 0, posArr[2] || 0), quat, scale);
      geo.applyMatrix4(mat4);
      const edges = new THREE.EdgesGeometry(geo, 25);
      const col = new THREE.Color(part.color || '#d4a373');
      built.push({
        part, basePos: [posArr[0] || 0, posArr[1] || 0, posArr[2] || 0],
        pos: geo.attributes.position.array, nrm: geo.attributes.normal.array,
        line: edges.attributes.position.array, col
      });
      geo.dispose();
      edges.dispose();
    }

    const nS = built.reduce((n, p) => n + p.pos.length / 3, 0);
    const nL = built.reduce((n, p) => n + p.line.length / 3, 0);
    const sPos = new Float32Array(nS * 3), sNrm = new Float32Array(nS * 3), sCol = new Float32Array(nS * 3);
    const sOff = new Float32Array(nS * 3), sHi = new Float32Array(nS), sVis = new Float32Array(nS).fill(1);
    const lPos = new Float32Array(nL * 3), lOff = new Float32Array(nL * 3), lVis = new Float32Array(nL).fill(1);
    const ranges = [];
    let vs = 0, vl = 0;

    for (const b of built) {
      const ns = b.pos.length / 3, nl = b.line.length / 3;
      sPos.set(b.pos, vs * 3);
      sNrm.set(b.nrm, vs * 3);
      lPos.set(b.line, vl * 3);
      for (let i = vs; i < vs + ns; i++) {
        sCol[i * 3] = b.col.r; sCol[i * 3 + 1] = b.col.g; sCol[i * 3 + 2] = b.col.b;
      }
      ranges.push({ start: vs, end: vs + ns, id: b.part.id });
      this.meshMap.set(b.part.id, {
        _isProxy: true,
        position: { x: b.basePos[0], y: b.basePos[1], z: b.basePos[2] },
        rotation: { x: 0, y: 0, z: 0 },
        visible: true,
        _basePos: b.basePos,
        solidRange: [vs, ns],
        lineRange: [vl, nl]
      });
      vs += ns; vl += nl;
    }

    const solidGeo = new THREE.BufferGeometry();
    solidGeo.setAttribute('position', new THREE.BufferAttribute(sPos, 3));
    solidGeo.setAttribute('normal', new THREE.BufferAttribute(sNrm, 3));
    solidGeo.setAttribute('aColor', new THREE.BufferAttribute(sCol, 3));
    const sOffAttr = new THREE.BufferAttribute(sOff, 3).setUsage(THREE.DynamicDrawUsage);
    const sHiAttr = new THREE.BufferAttribute(sHi, 1).setUsage(THREE.DynamicDrawUsage);
    const sVisAttr = new THREE.BufferAttribute(sVis, 1).setUsage(THREE.DynamicDrawUsage);
    solidGeo.setAttribute('aOffset', sOffAttr);
    solidGeo.setAttribute('aHi', sHiAttr);
    solidGeo.setAttribute('aVis', sVisAttr);
    const mesh = new THREE.Mesh(solidGeo, new THREE.ShaderMaterial({ vertexShader: ENGINE_SOLID_VS, fragmentShader: ENGINE_SOLID_FS }));
    mesh.frustumCulled = false;

    const lineGeo = new THREE.BufferGeometry();
    lineGeo.setAttribute('position', new THREE.BufferAttribute(lPos, 3));
    const lOffAttr = new THREE.BufferAttribute(lOff, 3).setUsage(THREE.DynamicDrawUsage);
    const lVisAttr = new THREE.BufferAttribute(lVis, 1).setUsage(THREE.DynamicDrawUsage);
    lineGeo.setAttribute('aOffset', lOffAttr);
    lineGeo.setAttribute('aVis', lVisAttr);
    const wireframe = new THREE.LineSegments(lineGeo, new THREE.ShaderMaterial({
      vertexShader: ENGINE_LINE_VS, fragmentShader: ENGINE_LINE_FS, transparent: true
    }));
    const { showWireframe } = AppState.getState();
    wireframe.visible = showWireframe;
    wireframe.frustumCulled = false;

    this.rootGroup.add(mesh, wireframe);
    this._batched = { mesh, wireframe, sOffAttr, sHiAttr, sVisAttr, lOffAttr, lVisAttr, ranges };
  }

  syncBatched() {
    if (!this._batched) return;
    const { sOffAttr, sVisAttr, lOffAttr, lVisAttr } = this._batched;
    const sOff = sOffAttr.array, sVis = sVisAttr.array;
    const lOff = lOffAttr.array, lVis = lVisAttr.array;
    for (const proxy of this.meshMap.values()) {
      if (!proxy._isProxy) continue;
      const dx = proxy.position.x - proxy._basePos[0];
      const dy = proxy.position.y - proxy._basePos[1];
      const dz = proxy.position.z - proxy._basePos[2];
      const vis = proxy.visible ? 1.0 : 0.0;
      const [ss, sn] = proxy.solidRange, [ls, ln] = proxy.lineRange;
      for (let i = ss; i < ss + sn; i++) {
        sOff[i * 3] = dx; sOff[i * 3 + 1] = dy; sOff[i * 3 + 2] = dz;
        sVis[i] = vis;
      }
      for (let i = ls; i < ls + ln; i++) {
        lOff[i * 3] = dx; lOff[i * 3 + 1] = dy; lOff[i * 3 + 2] = dz;
        lVis[i] = vis;
      }
    }
    sOffAttr.needsUpdate = sVisAttr.needsUpdate = true;
    lOffAttr.needsUpdate = lVisAttr.needsUpdate = true;
    this.requestRender();
  }

  buildPartGroup(part, thickness) {
    const geoData = this._partGeoData(part, thickness);
    const geometry = GeometryEngine.createThreeExtrude(geoData, thickness);
    if (!geometry) return null;

    const group = new THREE.Group();
    group.userData = { partId: part.id, partData: part };

    const mat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(part.color || '#d4a373'),
      roughness: 0.72,
      metalness: 0.05
    });

    const mesh = new THREE.Mesh(geometry, mat);
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    mesh.userData = { partId: part.id };
    group.add(mesh);

    // Laser cut edges
    const edges = new THREE.EdgesGeometry(geometry, 25);
    const lineMat = new THREE.LineBasicMaterial({
      color: 0x1e120d,
      linewidth: 1,
      transparent: true,
      opacity: 0.85
    });
    const wireframe = new THREE.LineSegments(edges, lineMat);
    wireframe.name = 'wireframe';
    const { showWireframe } = AppState.getState();
    wireframe.visible = showWireframe;
    group.add(wireframe);

    // assembledPos/Rot may be parametric functions of thickness (e.g. simple-house walls)
    group.position.set(...(part.getAssembledPos ? part.getAssembledPos(thickness) : part.assembledPos));
    group.rotation.set(...(part.getAssembledRot ? part.getAssembledRot(thickness) : part.assembledRot));

    return group;
  }

  updateHighlight(selectedPartId) {
    if (this._batched) {
      const sHi = this._batched.sHiAttr.array;
      for (const [id, proxy] of this.meshMap) {
        if (!proxy._isProxy) continue;
        const hi = id === selectedPartId ? 1.0 : 0.0;
        const [ss, sn] = proxy.solidRange;
        for (let i = ss; i < ss + sn; i++) sHi[i] = hi;
      }
      this._batched.sHiAttr.needsUpdate = true;
      this.requestRender();
      return;
    }
    this.meshMap.forEach((grp, id) => {
      const mesh = grp.children[0];
      if (!mesh) return;

      if (id === selectedPartId) {
        mesh.material.emissive = new THREE.Color(0x0284c7);
        mesh.material.emissiveIntensity = 0.55;
      } else {
        mesh.material.emissive = new THREE.Color(0x000000);
        mesh.material.emissiveIntensity = 0.0;
      }
    });
    this.requestRender();
  }

  toggleWireframe(visible) {
    if (this._batched) {
      this._batched.wireframe.visible = visible;
      this.requestRender();
      return;
    }
    this.meshMap.forEach(grp => {
      const wf = grp.getObjectByName('wireframe');
      if (wf) wf.visible = visible;
    });
    this.requestRender();
  }

  setCameraLook(targetVec, dist, angleX = 0.55, angleY = -0.75) {
    this.cameraTarget.copy(targetVec);
    this.cameraDistance = dist;
    this.cameraAngleX = angleX;
    this.cameraAngleY = angleY;
    this.updateCameraTransform();
  }

  updateCameraTransform() {
    const x = this.cameraTarget.x + this.cameraDistance * Math.cos(this.cameraAngleX) * Math.sin(this.cameraAngleY);
    const y = this.cameraTarget.y + this.cameraDistance * Math.sin(this.cameraAngleX);
    const z = this.cameraTarget.z + this.cameraDistance * Math.cos(this.cameraAngleX) * Math.cos(this.cameraAngleY);

    this.camera.position.set(x, y, z);
    this.camera.lookAt(this.cameraTarget);
    this.requestRender();
  }

  onResize() {
    if (!this.container || !this.renderer || !this.camera) return;
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(width, height);
    this.requestRender();
  }

  _findBatchedId(vertIndex) {
    const ranges = this._batched.ranges;
    let lo = 0, hi = ranges.length - 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const r = ranges[mid];
      if (vertIndex < r.start) hi = mid - 1;
      else if (vertIndex >= r.end) lo = mid + 1;
      else return r.id;
    }
    return null;
  }

  bindEvents() {
    const el = this.renderer.domElement;

    el.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      this.isMouseDown = true;
      this.mouseX = e.clientX;
      this.mouseY = e.clientY;

      const rect = el.getBoundingClientRect();
      this.mouse.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      this.mouse.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;

      this.raycaster.setFromCamera(this.mouse, this.camera);
      if (this._batched) {
        const hits = this.raycaster.intersectObject(this._batched.mesh, false);
        if (hits.length > 0) {
          const id = this._findBatchedId((hits[0].faceIndex || 0) * 3);
          if (id && this.onPartSelected) this.onPartSelected(id);
        }
        return;
      }
      const intersects = this.raycaster.intersectObjects(this.rootGroup.children, true);

      if (intersects.length > 0) {
        let top = intersects[0].object;
        while (top && top.parent !== this.rootGroup) {
          top = top.parent;
        }
        if (top && top.userData && top.userData.partId) {
          if (this.onPartSelected) this.onPartSelected(top.userData.partId);
        }
      }
    });

    window.addEventListener('mousemove', (e) => {
      if (!this.isMouseDown) return;
      const dx = e.clientX - this.mouseX;
      const dy = e.clientY - this.mouseY;
      this.mouseX = e.clientX;
      this.mouseY = e.clientY;

      this.cameraAngleY -= dx * 0.007;
      this.cameraAngleX += dy * 0.007;
      this.cameraAngleX = Math.max(-Math.PI / 2.2, Math.min(Math.PI / 2.2, this.cameraAngleX));
      this.updateCameraTransform();
    });

    window.addEventListener('mouseup', () => {
      this.isMouseDown = false;
    });

    el.addEventListener('wheel', (e) => {
      e.preventDefault();
      this.cameraDistance += e.deltaY * 0.28;
      this.cameraDistance = Math.max(30, Math.min(900, this.cameraDistance));
      this.updateCameraTransform();
    }, { passive: false });

    window.addEventListener('resize', () => this.onResize());
  }

  animate() {
    requestAnimationFrame(() => this.animate());
    if (this._needsRender && this.renderer && this.scene && this.camera) {
      this._needsRender = false;
      this.renderer.render(this.scene, this.camera);
    }
  }
}
