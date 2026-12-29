/**
 * SpideyCore — Real-time 3D WebGL Robotic Spider (Three.js) + Compact 2D Indicator + SVG Fallback.
 * Optimized for integrated graphics: shared geometries/materials, capped DPR, adaptive FPS,
 * visibility pause, prefers-reduced-motion, and full WebGL resource disposal.
 */
(function (global) {
  'use strict';

  const STATES = new Set(['IDLE', 'LISTENING', 'THINKING', 'SPEAKING', 'ERROR']);

  function createCarbonTexture() {
    const c = document.createElement('canvas');
    c.width = 64;
    c.height = 64;
    const g = c.getContext('2d');
    g.fillStyle = '#18181c';
    g.fillRect(0, 0, 64, 64);
    g.fillStyle = '#2c2c34';
    for (let y = 0; y < 64; y += 8) {
      for (let x = 0; x < 64; x += 8) {
        if ((x + y) % 16 === 0) g.fillRect(x, y, 4, 4);
        else g.fillRect(x + 4, y + 4, 4, 4);
      }
    }
    const tex = new global.THREE.CanvasTexture(c);
    tex.wrapS = global.THREE.RepeatWrapping;
    tex.wrapT = global.THREE.RepeatWrapping;
    tex.repeat.set(4, 4);
    return tex;
  }

  function createShadowTexture() {
    const c = document.createElement('canvas');
    c.width = 128;
    c.height = 128;
    const g = c.getContext('2d');
    const grad = g.createRadialGradient(64, 64, 8, 64, 64, 62);
    grad.addColorStop(0, 'rgba(0, 0, 0, 0.72)');
    grad.addColorStop(0.55, 'rgba(139, 0, 16, 0.22)');
    grad.addColorStop(1, 'rgba(0, 0, 0, 0)');
    g.fillStyle = grad;
    g.fillRect(0, 0, 128, 128);
    return new global.THREE.CanvasTexture(c);
  }

  class SpideyCore3D {
    constructor(container, options = {}) {
      this.container = container;
      this.state = 'IDLE';
      this.intensity = options.intensity || 'balanced';
      this.reducedMotion = Boolean(options.reducedMotion);
      this.audioLevel = 0;
      this.speechPulse = 0;
      this.pointerTarget = { x: 0, y: 0 };
      this.pointerCurrent = { x: 0, y: 0 };
      this.rafId = null;
      this.lastTime = 0;
      this.elapsed = 0;
      this.frameInterval = 1 / 60;
      this.slowFrames = 0;
      this.disposables = [];

      const THREE = global.THREE;
      if (!THREE || !this._initWebGL()) {
        this._renderSvgFallback();
        return;
      }

      this._buildScene();
      this._bindEvents();
      this.resize();
      this._start();
    }

    _initWebGL() {
      try {
        const THREE = global.THREE;
        this.renderer = new THREE.WebGLRenderer({
          antialias: true,
          alpha: true,
          powerPreference: 'high-performance',
        });
        this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75));
        this.renderer.outputEncoding = THREE.sRGBEncoding;
        this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
        this.renderer.toneMappingExposure = 1.15;
        this.renderer.domElement.className = 'spider-webgl-canvas';
        this.renderer.domElement.setAttribute('aria-label', 'SPIDEY AI 3D Robotic Core');
        this.container.replaceChildren(this.renderer.domElement);

        this.scene = new THREE.Scene();
        this.camera = new THREE.PerspectiveCamera(34, 1, 0.1, 30);
        // Slightly elevated front-facing camera so body, eyes, reactor, and all 8 legs are clearly framed
        this.camera.position.set(0, 1.65, 4.35);
        this.camera.lookAt(0, -0.06, 0);
        return true;
      } catch {
        return false;
      }
    }

    _renderSvgFallback() {
      this.isFallback = true;
      this.container.innerHTML = `
        <svg class="spider-svg-fallback" viewBox="0 0 260 220" role="img" aria-label="SPIDEY AI Robotic Core">
          <defs>
            <radialGradient id="spCoreGlow" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stop-color="#FF2038" stop-opacity="0.9"/>
              <stop offset="55%" stop-color="#E50914" stop-opacity="0.35"/>
              <stop offset="100%" stop-color="#070708" stop-opacity="0"/>
            </radialGradient>
            <linearGradient id="spArmour" x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stop-color="#27272d"/>
              <stop offset="50%" stop-color="#101014"/>
              <stop offset="100%" stop-color="#09090b"/>
            </linearGradient>
          </defs>
          <circle cx="130" cy="110" r="92" fill="url(#spCoreGlow)"/>
          <g stroke="#393940" stroke-width="5.5" stroke-linecap="round" stroke-linejoin="round" fill="none">
            <path d="M112 96 L72 62 L44 88"/><path d="M110 105 L62 92 L34 126"/>
            <path d="M112 115 L66 130 L42 168"/><path d="M116 124 L84 158 L68 192"/>
            <path d="M148 96 L188 62 L216 88"/><path d="M150 105 L198 92 L226 126"/>
            <path d="M148 115 L194 130 L218 168"/><path d="M144 124 L176 158 L192 192"/>
          </g>
          <g stroke="#E50914" stroke-width="1.4" stroke-linecap="round" fill="none" opacity="0.85">
            <path d="M108 93 L72 62"/><path d="M106 104 L62 92"/>
            <path d="M152 93 L188 62"/><path d="M154 104 L198 92"/>
          </g>
          <ellipse cx="130" cy="126" rx="26" ry="30" fill="url(#spArmour)" stroke="#393940" stroke-width="2"/>
          <polygon points="130,72 150,94 143,116 117,116 110,94" fill="url(#spArmour)" stroke="#393940" stroke-width="2"/>
          <circle cx="130" cy="96" r="8" fill="#FF2038" stroke="#393940" stroke-width="2"/>
          <circle cx="122" cy="83" r="2.6" fill="#FF2038"/><circle cx="138" cy="83" r="2.6" fill="#FF2038"/>
        </svg>`;
    }

    _track(obj) {
      this.disposables.push(obj);
      return obj;
    }

    _buildScene() {
      const THREE = global.THREE;
      const carbonTex = this._track(createCarbonTexture());
      const shadowTex = this._track(createShadowTexture());

      // Lighting for crisp matte-black armour separation
      this.scene.add(new THREE.AmbientLight(0x282832, 1.45));
      this.scene.add(new THREE.HemisphereLight(0xe2e8f0, 0x2a050a, 0.95));

      const keyLight = new THREE.DirectionalLight(0xffffff, 1.45);
      keyLight.position.set(2.4, 4.2, 4.2);
      this.scene.add(keyLight);

      const coolRim = new THREE.DirectionalLight(0x8fa4c8, 0.6);
      coolRim.position.set(-3.4, 2.8, -2.0);
      this.scene.add(coolRim);

      this.redRimLight = new THREE.PointLight(0xE50914, 2.4, 8.0);
      this.redRimLight.position.set(0, 0.9, -2.2);
      this.scene.add(this.redRimLight);

      this.reactorLight = new THREE.PointLight(0xFF2038, 1.6, 3.6);
      this.reactorLight.position.set(0, 0.35, 0.45);
      this.scene.add(this.reactorLight);

      this.scanLight = new THREE.SpotLight(0xFF2038, 0, 7, Math.PI / 6, 0.65);
      this.scanLight.position.set(0, 2.4, 2.2);
      this.scene.add(this.scanLight);
      this.scene.add(this.scanLight.target);

      // Materials
      this.armourMat = this._track(new THREE.MeshStandardMaterial({
        color: 0x101014,
        metalness: 0.68,
        roughness: 0.42,
        bumpMap: carbonTex,
        bumpScale: 0.015,
      }));
      this.edgeMat = this._track(new THREE.MeshStandardMaterial({
        color: 0x393940,
        metalness: 0.88,
        roughness: 0.24,
      }));
      this.energyMat = this._track(new THREE.MeshStandardMaterial({
        color: 0xE50914,
        emissive: 0xE50914,
        emissiveIntensity: 1.2,
        metalness: 0.2,
        roughness: 0.3,
      }));
      this.reactorMat = this._track(new THREE.MeshStandardMaterial({
        color: 0xFF2038,
        emissive: 0xFF2038,
        emissiveIntensity: 2.0,
        metalness: 0.1,
        roughness: 0.15,
      }));
      this.eyeMat = this._track(new THREE.MeshStandardMaterial({
        color: 0xFF2038,
        emissive: 0xFF2038,
        emissiveIntensity: 2.1,
        metalness: 0.1,
        roughness: 0.1,
      }));

      // Contact shadow plane
      const shadowGeo = this._track(new THREE.PlaneGeometry(3.6, 3.2));
      const shadowMat = this._track(new THREE.MeshBasicMaterial({
        map: shadowTex,
        transparent: true,
        depthWrite: false,
        opacity: 0.85,
      }));
      const shadowPlane = new THREE.Mesh(shadowGeo, shadowMat);
      shadowPlane.rotation.x = -Math.PI / 2;
      shadowPlane.position.y = -0.82;
      this.scene.add(shadowPlane);

      // Subtle futuristic spider-web background
      this._buildBackgroundWeb();

      // Holographic thinking ring behind spider
      const holoGeo = this._track(new THREE.RingGeometry(1.02, 1.055, 64));
      this.holoMat = this._track(new THREE.MeshBasicMaterial({
        color: 0xE50914,
        transparent: true,
        opacity: 0.0,
        side: THREE.DoubleSide,
      }));
      this.holoRing = new THREE.Mesh(holoGeo, this.holoMat);
      this.holoRing.position.set(0, 0.06, -0.85);
      this.scene.add(this.holoRing);

      // Audio waveform ring (LISTENING / SPEAKING)
      const wavePts = [];
      for (let i = 0; i < 64; i++) {
        const a = (i / 64) * Math.PI * 2;
        wavePts.push(new THREE.Vector3(Math.cos(a) * 1.18, -0.76, Math.sin(a) * 1.18));
      }
      this.waveGeo = this._track(new THREE.BufferGeometry().setFromPoints(wavePts));
      this.waveMat = this._track(new THREE.LineBasicMaterial({
        color: 0xFF2038,
        transparent: true,
        opacity: 0,
      }));
      this.waveLoop = new THREE.LineLoop(this.waveGeo, this.waveMat);
      this.scene.add(this.waveLoop);

      // Spider Root
      this.spiderRoot = new THREE.Group();
      this.bodyGroup = new THREE.Group();
      this.spiderRoot.add(this.bodyGroup);
      this.scene.add(this.spiderRoot);

      this._buildSpiderBody();
      this._buildEightLegs();
    }

    _buildBackgroundWeb() {
      const THREE = global.THREE;
      this.webGroup = new THREE.Group();
      this.webGroup.position.set(0, 0.05, -1.65);

      const verts = [];
      const colors = [];
      const cInner = new THREE.Color(0xE50914);
      const cOuter = new THREE.Color(0x070708);
      const spokes = 12;
      const rings = 4;
      const maxR = 2.05;

      for (let s = 0; s < spokes; s++) {
        const a = (s / spokes) * Math.PI * 2;
        verts.push(0, 0, 0, Math.cos(a) * maxR, Math.sin(a) * maxR, 0);
        colors.push(cInner.r, cInner.g, cInner.b, cOuter.r, cOuter.g, cOuter.b);
      }

      for (let r = 1; r <= rings; r++) {
        const rad = (r / rings) * maxR * 0.92;
        const fade = 1 - r / (rings + 0.6);
        const col = cOuter.clone().lerp(cInner, fade);
        for (let s = 0; s < spokes; s++) {
          const a1 = (s / spokes) * Math.PI * 2;
          const a2 = ((s + 1) / spokes) * Math.PI * 2;
          verts.push(Math.cos(a1) * rad, Math.sin(a1) * rad, 0, Math.cos(a2) * rad, Math.sin(a2) * rad, 0);
          colors.push(col.r, col.g, col.b, col.r, col.g, col.b);
        }
      }

      const webGeo = this._track(new THREE.BufferGeometry());
      webGeo.setAttribute('position', new THREE.Float32BufferAttribute(verts, 3));
      webGeo.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3));
      const webMat = this._track(new THREE.LineBasicMaterial({
        vertexColors: true,
        transparent: true,
        opacity: 0.28,
      }));
      this.webGroup.add(new THREE.LineSegments(webGeo, webMat));

      // Travelling energy particles along web spokes
      this.webParticles = [];
      const pGeo = this._track(new THREE.SphereGeometry(0.022, 8, 8));
      const pMat = this._track(new THREE.MeshBasicMaterial({ color: 0xFF2038, transparent: true, opacity: 0.65 }));
      for (let i = 0; i < 8; i++) {
        const mesh = new THREE.Mesh(pGeo, pMat);
        this.webGroup.add(mesh);
        this.webParticles.push({
          mesh,
          spoke: Math.floor((i * spokes) / 8),
          progress: (i * 0.13) % 1,
          speed: 0.14 + (i % 3) * 0.05,
        });
      }

      this.scene.add(this.webGroup);
    }

    _buildSpiderBody() {
      const THREE = global.THREE;

      // Cephalothorax (front armoured core)
      const cephaGeo = this._track(new THREE.SphereGeometry(0.36, 18, 14));
      const cepha = new THREE.Mesh(cephaGeo, this.armourMat);
      cepha.scale.set(1.08, 0.72, 1.24);
      cepha.position.set(0, 0.02, 0.24);
      this.bodyGroup.add(cepha);

      // Metallic collar / dorsal ridge on cephalothorax
      const ridgeGeo = this._track(new THREE.BoxGeometry(0.28, 0.12, 0.42));
      const ridge = new THREE.Mesh(ridgeGeo, this.edgeMat);
      ridge.position.set(0, 0.2, 0.22);
      this.bodyGroup.add(ridge);

      // Central circular energy reactor (angled forward toward camera)
      const reactorGroup = new THREE.Group();
      reactorGroup.position.set(0, 0.25, 0.27);
      reactorGroup.rotation.x = 0.42;

      const bezelGeo = this._track(new THREE.TorusGeometry(0.115, 0.022, 12, 28));
      const bezel = new THREE.Mesh(bezelGeo, this.edgeMat);
      reactorGroup.add(bezel);

      const coreGeo = this._track(new THREE.CylinderGeometry(0.092, 0.092, 0.03, 24));
      const coreMesh = new THREE.Mesh(coreGeo, this.reactorMat);
      coreMesh.rotation.x = Math.PI / 2;
      reactorGroup.add(coreMesh);
      this.bodyGroup.add(reactorGroup);

      // Pedicel (armoured waist)
      const waistGeo = this._track(new THREE.CylinderGeometry(0.11, 0.13, 0.22, 12));
      const waist = new THREE.Mesh(waistGeo, this.edgeMat);
      waist.rotation.x = Math.PI / 2;
      waist.position.set(0, 0.02, -0.18);
      this.bodyGroup.add(waist);

      // Abdomen (rear armoured shell)
      const abdGeo = this._track(new THREE.SphereGeometry(0.46, 20, 16));
      const abd = new THREE.Mesh(abdGeo, this.armourMat);
      abd.scale.set(0.96, 0.78, 1.32);
      abd.position.set(0, 0.16, -0.62);
      this.bodyGroup.add(abd);

      // Abdomen metallic dorsal ribs & crimson energy channels
      for (let i = 0; i < 3; i++) {
        const ribGeo = this._track(new THREE.TorusGeometry(0.36 - i * 0.05, 0.018, 8, 24, Math.PI));
        const rib = new THREE.Mesh(ribGeo, this.edgeMat);
        rib.position.set(0, 0.21 - i * 0.03, -0.45 - i * 0.2);
        rib.rotation.y = Math.PI / 2;
        rib.rotation.z = Math.PI / 2;
        this.bodyGroup.add(rib);

        const stripGeo = this._track(new THREE.BoxGeometry(0.035, 0.025, 0.18));
        for (const side of [-1, 1]) {
          const strip = new THREE.Mesh(stripGeo, this.energyMat);
          strip.position.set(side * (0.34 - i * 0.04), 0.16, -0.48 - i * 0.18);
          strip.rotation.y = side * 0.22;
          this.bodyGroup.add(strip);
        }
      }

      // Head / Optical Sensor Visor (tracks mouse pointer)
      this.headGroup = new THREE.Group();
      this.headGroup.position.set(0, 0.02, 0.56);

      const visorGeo = this._track(new THREE.BoxGeometry(0.34, 0.14, 0.16));
      const visor = new THREE.Mesh(visorGeo, this.edgeMat);
      this.headGroup.add(visor);

      // 4 symmetrical glowing optical sensors
      const eyePrimaryGeo = this._track(new THREE.SphereGeometry(0.034, 12, 12));
      const eyeSecGeo = this._track(new THREE.SphereGeometry(0.022, 10, 10));
      for (const side of [-1, 1]) {
        const primaryEye = new THREE.Mesh(eyePrimaryGeo, this.eyeMat);
        primaryEye.position.set(side * 0.075, 0.015, 0.08);
        this.headGroup.add(primaryEye);

        const secEye = new THREE.Mesh(eyeSecGeo, this.eyeMat);
        secEye.position.set(side * 0.145, 0.03, 0.065);
        this.headGroup.add(secEye);

        // Precision mandibles
        const mandGeo = this._track(new THREE.ConeGeometry(0.032, 0.14, 8));
        const mand = new THREE.Mesh(mandGeo, this.edgeMat);
        mand.position.set(side * 0.065, -0.09, 0.06);
        mand.rotation.x = Math.PI * 0.88;
        mand.rotation.z = side * -0.18;
        this.headGroup.add(mand);
      }

      this.bodyGroup.add(this.headGroup);
    }

    _buildEightLegs() {
      const THREE = global.THREE;
      this.legs = [];

      // Shared leg segment geometries
      const jointGeo = this._track(new THREE.SphereGeometry(0.072, 10, 10));
      const femurGeo = this._track(new THREE.CylinderGeometry(0.052, 0.068, 0.72, 10));
      const channelGeo = this._track(new THREE.BoxGeometry(0.024, 0.56, 0.022));
      const kneeGeo = this._track(new THREE.SphereGeometry(0.062, 10, 10));
      const tibiaGeo = this._track(new THREE.CylinderGeometry(0.026, 0.05, 0.84, 10));
      const footGeo = this._track(new THREE.ConeGeometry(0.026, 0.24, 8));

      // 4 pairs: front-most to rear-most
      const legConfigs = [
        { z: 0.42, x: 0.26, yaw: 0.72, femurPitch: 0.72, kneeBend: -1.48 },
        { z: 0.22, x: 0.31, yaw: 0.24, femurPitch: 0.68, kneeBend: -1.42 },
        { z: 0.02, x: 0.31, yaw: -0.24, femurPitch: 0.68, kneeBend: -1.42 },
        { z: -0.18, x: 0.27, yaw: -0.74, femurPitch: 0.72, kneeBend: -1.48 },
      ];

      for (const side of [-1, 1]) {
        legConfigs.forEach((cfg, idx) => {
          const hipPivot = new THREE.Group();
          hipPivot.position.set(side * cfg.x, -0.02, cfg.z);
          hipPivot.rotation.y = side === 1 ? -cfg.yaw : Math.PI + cfg.yaw;

          const coxa = new THREE.Mesh(jointGeo, this.edgeMat);
          hipPivot.add(coxa);

          const femurPivot = new THREE.Group();
          femurPivot.rotation.z = cfg.femurPitch;
          hipPivot.add(femurPivot);

          const femur = new THREE.Mesh(femurGeo, this.armourMat);
          femur.rotation.z = -Math.PI / 2;
          femur.position.x = 0.36;
          femurPivot.add(femur);

          const channel = new THREE.Mesh(channelGeo, this.energyMat);
          channel.rotation.z = -Math.PI / 2;
          channel.position.set(0.36, 0.056, 0);
          femurPivot.add(channel);

          const kneePivot = new THREE.Group();
          kneePivot.position.x = 0.72;
          kneePivot.rotation.z = cfg.kneeBend;
          femurPivot.add(kneePivot);

          const kneeCap = new THREE.Mesh(kneeGeo, this.edgeMat);
          kneePivot.add(kneeCap);

          const tibia = new THREE.Mesh(tibiaGeo, this.armourMat);
          tibia.rotation.z = -Math.PI / 2;
          tibia.position.x = 0.42;
          kneePivot.add(tibia);

          const foot = new THREE.Mesh(footGeo, this.edgeMat);
          foot.rotation.z = -Math.PI / 2;
          foot.position.x = 0.94;
          kneePivot.add(foot);

          this.bodyGroup.add(hipPivot);
          this.legs.push({
            side,
            idx,
            hipPivot,
            femurPivot,
            kneePivot,
            baseYaw: hipPivot.rotation.y,
            baseFemur: cfg.femurPitch,
            baseKnee: cfg.kneeBend,
            nextTwitch: 3 + Math.random() * 7,
            twitchAmt: 0,
          });
        });
      }
    }

    _bindEvents() {
      this._onResize = () => this.resize();
      this._onVisibility = () => {
        if (document.hidden) this._stop();
        else this._start();
      };
      this._onPointerMove = (e) => {
        const rect = this.container.getBoundingClientRect();
        const cx = rect.left + rect.width / 2;
        const cy = rect.top + rect.height / 2;
        this.pointerTarget.x = Math.max(-1, Math.min(1, (e.clientX - cx) / (window.innerWidth * 0.4)));
        this.pointerTarget.y = Math.max(-1, Math.min(1, (e.clientY - cy) / (window.innerHeight * 0.4)));
      };
      this._onPointerLeave = () => {
        this.pointerTarget.x = 0;
        this.pointerTarget.y = 0;
      };

      window.addEventListener('resize', this._onResize, { passive: true });
      document.addEventListener('visibilitychange', this._onVisibility);
      window.addEventListener('pointermove', this._onPointerMove, { passive: true });
      window.addEventListener('pointerleave', this._onPointerLeave, { passive: true });
    }

    resize() {
      if (this.isFallback || !this.renderer || !this.camera) return;
      const rect = this.container.getBoundingClientRect();
      const w = Math.max(150, Math.round(rect.width || 260));
      const h = Math.max(140, Math.round(rect.height || 240));
      this.camera.aspect = w / h;
      this.camera.updateProjectionMatrix();
      this.renderer.setSize(w, h, false);
    }

    setState(nextState) {
      if (!STATES.has(nextState)) return;
      this.state = nextState;
      if (this.isFallback) {
        this.container.dataset.state = nextState;
      }
    }

    setOptions({ intensity, reducedMotion } = {}) {
      if (intensity) this.intensity = intensity;
      if (typeof reducedMotion === 'boolean') this.reducedMotion = reducedMotion;
    }

    setAudioLevel(level) {
      this.audioLevel = Math.max(0, Math.min(1, Number(level) || 0));
    }

    pulseSpeech(strength = 0.85) {
      this.speechPulse = Math.max(this.speechPulse, Math.min(1, strength));
    }

    _start() {
      if (this.isFallback || this.rafId !== null || document.hidden) return;
      this.lastTime = performance.now();
      this.rafId = requestAnimationFrame((now) => this._loop(now));
    }

    _stop() {
      if (this.rafId !== null) {
        cancelAnimationFrame(this.rafId);
        this.rafId = null;
      }
    }

    _loop(now) {
      const dt = Math.min(0.06, Math.max(0.001, (now - this.lastTime) / 1000));
      if (dt < this.frameInterval * 0.85) {
        this.rafId = requestAnimationFrame((n) => this._loop(n));
        return;
      }
      this.lastTime = now;

      const t0 = performance.now();
      if (this.container.offsetParent !== null) {
        this._update(dt);
        this.renderer.render(this.scene, this.camera);
      }
      const renderMs = performance.now() - t0;

      // Adaptive 30 FPS fallback on lower-powered integrated GPUs
      if (renderMs > 18) {
        this.slowFrames++;
        if (this.slowFrames > 15) this.frameInterval = 1 / 30;
      } else {
        this.slowFrames = Math.max(0, this.slowFrames - 1);
      }

      this.rafId = requestAnimationFrame((n) => this._loop(n));
    }

    _update(dt) {
      const motion = this.reducedMotion ? 0.08 : this.intensity === 'high' ? 1.25 : this.intensity === 'low' ? 0.5 : 1.0;
      this.elapsed += dt * motion;
      this.speechPulse = Math.max(0, this.speechPulse - dt * 2.5);

      const t = this.elapsed;
      const breath = Math.sin(t * ((Math.PI * 2) / 5.0)); // ~5s mechanical breathing cycle
      const reactorWave = 0.5 + 0.5 * Math.sin(t * ((Math.PI * 2) / 3.4)); // ~3.4s reactor pulse

      // Smooth pointer interpolation (max ~7 degrees = 0.122 rad)
      this.pointerCurrent.x += (this.pointerTarget.x - this.pointerCurrent.x) * Math.min(1, dt * 6);
      this.pointerCurrent.y += (this.pointerTarget.y - this.pointerCurrent.y) * Math.min(1, dt * 6);
      this.headGroup.rotation.y = this.pointerCurrent.x * 0.12;
      this.headGroup.rotation.x = -this.pointerCurrent.y * 0.1;
      this.bodyGroup.rotation.y = this.pointerCurrent.x * 0.045;

      // Body elevation & settling (feet compensate to stay planted)
      const bodyLift = breath * 0.026;
      this.bodyGroup.position.y = bodyLift;

      // State-specific effects
      const isListening = this.state === 'LISTENING';
      const isThinking = this.state === 'THINKING';
      const isSpeaking = this.state === 'SPEAKING';
      const isError = this.state === 'ERROR';

      // Reactor & optical sensor intensity
      let reactorPower = 1.4 + reactorWave * 0.9;
      let legEnergy = 0.9 + reactorWave * 0.4;
      let eyePower = 1.8 + reactorWave * 0.4;

      if (isListening) {
        reactorPower = 2.4 + this.audioLevel * 1.4;
        eyePower = 2.9;
        legEnergy = 1.8;
      } else if (isThinking) {
        reactorPower = 2.0 + 0.8 * Math.sin(t * 5.0);
        legEnergy = 1.5 + 0.5 * Math.sin(t * 4.5);
      } else if (isSpeaking) {
        reactorPower = 1.8 + this.speechPulse * 1.8 + 0.5 * Math.abs(Math.sin(t * 7.0));
        legEnergy = 1.4 + this.speechPulse * 1.1;
      } else if (isError) {
        reactorPower = 0.9;
        eyePower = 1.1;
        legEnergy = 0.4;
      }

      this.reactorMat.emissiveIntensity = reactorPower;
      this.reactorLight.intensity = reactorPower * 0.85;
      this.energyMat.emissiveIntensity = legEnergy;
      this.eyeMat.emissiveIntensity = eyePower;

      // Holographic thinking ring & scanning light
      const targetHolo = isThinking ? 0.55 : 0.0;
      this.holoMat.opacity += (targetHolo - this.holoMat.opacity) * Math.min(1, dt * 6);
      this.holoRing.rotation.z += dt * (isThinking ? 1.4 : 0.2) * motion;

      if (isThinking) {
        this.scanLight.intensity = 2.2;
        this.scanLight.target.position.set(Math.sin(t * 2.6) * 1.1, 0, 0.2);
      } else {
        this.scanLight.intensity *= 0.9;
      }

      // 3D Audio waveform ring
      const waveTargetOp = isListening || isSpeaking ? 0.72 : 0;
      this.waveMat.opacity += (waveTargetOp - this.waveMat.opacity) * Math.min(1, dt * 8);
      if (this.waveMat.opacity > 0.02) {
        const pos = this.waveGeo.attributes.position;
        const amp = isListening ? 0.04 + this.audioLevel * 0.14 : 0.04 + this.speechPulse * 0.12;
        for (let i = 0; i < 64; i++) {
          const a = (i / 64) * Math.PI * 2;
          const r = 1.16 + Math.sin(a * 8 + t * 6) * amp;
          pos.setXYZ(i, Math.cos(a) * r, -0.76 + Math.cos(a * 6 - t * 4) * 0.02, Math.sin(a) * r);
        }
        pos.needsUpdate = true;
      }

      // Articulated legs: keep feet planted during breathing + independent 5-12s idle adjustments
      for (const leg of this.legs) {
        leg.nextTwitch -= dt;
        if (leg.nextTwitch <= 0) {
          leg.nextTwitch = 5 + Math.random() * 7;
          leg.twitchAmt = (Math.random() - 0.5) * 0.07;
        }
        leg.twitchAmt *= 0.96;

        const frontRaise = isListening && leg.idx === 0 ? 0.22 : 0;
        const thinkShift = isThinking ? Math.sin(t * 3.5 + leg.idx * 0.9) * 0.035 : 0;
        const breatheComp = -bodyLift * 0.45;

        leg.femurPivot.rotation.z = leg.baseFemur + breatheComp + frontRaise + leg.twitchAmt + thinkShift;
        leg.kneePivot.rotation.z = leg.baseKnee - breatheComp * 0.7 - frontRaise * 0.5 - thinkShift * 0.6;
      }

      // Background web travelling particles
      for (const p of this.webParticles) {
        p.progress = (p.progress + dt * p.speed * (isThinking ? 2.4 : 1.0) * motion) % 1;
        const a = (p.spoke / 12) * Math.PI * 2;
        const dist = (isThinking ? 1 - p.progress : p.progress) * 1.9;
        p.mesh.position.set(Math.cos(a) * dist, Math.sin(a) * dist, 0.02);
      }
    }

    destroy() {
      this._stop();
      window.removeEventListener('resize', this._onResize);
      document.removeEventListener('visibilitychange', this._onVisibility);
      window.removeEventListener('pointermove', this._onPointerMove);
      window.removeEventListener('pointerleave', this._onPointerLeave);
      for (const d of this.disposables) {
        if (d && typeof d.dispose === 'function') d.dispose();
      }
      if (this.renderer) this.renderer.dispose();
    }
  }

  /** Lightweight 2D Canvas indicator for the active-chat compact bar */
  class SpideyCompactCore {
    constructor(canvas, options = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.state = 'IDLE';
      this.intensity = options.intensity || 'balanced';
      this.reducedMotion = Boolean(options.reducedMotion);
      this.phase = 0;
      this.rafId = null;
      this.lastTime = 0;

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const size = 38;
      canvas.width = size * dpr;
      canvas.height = size * dpr;
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.size = size;
      this._start();
    }

    setState(s) {
      if (STATES.has(s)) this.state = s;
    }

    setOptions({ intensity, reducedMotion } = {}) {
      if (intensity) this.intensity = intensity;
      if (typeof reducedMotion === 'boolean') this.reducedMotion = reducedMotion;
    }

    setAudioLevel() {}
    pulseSpeech() {}

    _start() {
      if (this.rafId !== null) return;
      this.lastTime = performance.now();
      const loop = (now) => {
        const dt = Math.min(0.05, (now - this.lastTime) / 1000);
        this.lastTime = now;
        if (!document.hidden) this._draw(dt);
        this.rafId = requestAnimationFrame(loop);
      };
      this.rafId = requestAnimationFrame(loop);
    }

    _draw(dt) {
      const ctx = this.ctx;
      const s = this.size;
      const cx = s / 2;
      const cy = s / 2;
      const active = this.state !== 'IDLE';
      this.phase += dt * (active ? 3.2 : 1.2) * (this.reducedMotion ? 0.1 : 1);
      const pulse = 0.5 + 0.5 * Math.sin(this.phase);

      ctx.clearRect(0, 0, s, s);
      ctx.fillStyle = active ? `rgba(255, 32, 56, ${0.22 + pulse * 0.2})` : `rgba(229, 9, 20, ${0.12 + pulse * 0.08})`;
      ctx.beginPath();
      ctx.arc(cx, cy, 16, 0, Math.PI * 2);
      ctx.fill();

      ctx.strokeStyle = active ? '#FF2038' : '#393940';
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(cx, cy, 9, 0, Math.PI * 2);
      ctx.stroke();

      ctx.fillStyle = '#FF2038';
      ctx.beginPath();
      ctx.arc(cx, cy, 4 + pulse * 1.2, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  global.SpideyCore3D = SpideyCore3D;
  global.SpideyCore = SpideyCompactCore;
})(window);
