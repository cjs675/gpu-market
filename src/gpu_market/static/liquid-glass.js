/*
 * Minimal WebGL liquid refraction field + pointer-reactive liquid glass controls.
 * Pure vanilla WebGL1 — zero dependencies, zero build step.
 */

(function () {
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ── 1. Interactive tilt + specular sheen for all .lg-btn controls ──
  function bindLiquidButton(el) {
    if (el.dataset.lgBound) return;
    el.dataset.lgBound = "1";

    el.addEventListener("pointermove", (e) => {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const x = e.clientX - r.left;
      const y = e.clientY - r.top;
      const px = (x / r.width) * 100;
      const py = (y / r.height) * 100;
      const rx = ((0.5 - y / r.height) * 10).toFixed(2);
      const ry = (((x / r.width) - 0.5) * 12).toFixed(2);
      el.style.setProperty("--mx", `${px}%`);
      el.style.setProperty("--my", `${py}%`);
      el.style.setProperty("--rx", `${rx}deg`);
      el.style.setProperty("--ry", `${ry}deg`);
      el.style.setProperty("--hover", "1");
    });

    el.addEventListener("pointerleave", () => {
      el.style.setProperty("--mx", "50%");
      el.style.setProperty("--my", "50%");
      el.style.setProperty("--rx", "0deg");
      el.style.setProperty("--ry", "0deg");
      el.style.setProperty("--hover", "0");
    });
  }

  window.bindLiquidButtons = function bindLiquidButtons(root = document) {
    root.querySelectorAll(".lg-btn").forEach(bindLiquidButton);
  };

  window.bindLiquidButtons(document);

  // ── 2. Full-viewport WebGL liquid refraction shader ──
  const canvas = document.getElementById("liquidBg");
  if (!canvas) return;

  const gl = canvas.getContext("webgl", {
    alpha: false,
    antialias: false,
    powerPreference: "low-power",
  });
  if (!gl) return;

  const vertSrc = `
    attribute vec2 a_pos;
    void main() {
      gl_Position = vec4(a_pos, 0.0, 1.0);
    }
  `;

  const fragSrc = `
    precision mediump float;
    uniform vec2 u_res;
    uniform vec2 u_mouse;
    uniform float u_time;
    uniform float u_theme; // 0.0 = dark, 1.0 = light

    // Smooth metaball-like liquid glass caustics
    float blob(vec2 uv, vec2 c, float r) {
      float d = length(uv - c);
      return exp(-d * d / (r * r));
    }

    void main() {
      vec2 uv = gl_FragCoord.xy / u_res.xy;
      float aspect = u_res.x / max(u_res.y, 1.0);
      vec2 p = (uv - 0.5) * vec2(aspect, 1.0);
      vec2 m = (u_mouse - 0.5) * vec2(aspect, 1.0);

      float t = u_time * 0.22;

      // Drifting liquid glass lenses
      vec2 c1 = vec2(sin(t * 0.9) * 0.48, cos(t * 0.7) * 0.26 + 0.14);
      vec2 c2 = vec2(cos(t * 0.6 + 1.4) * 0.52, sin(t * 0.8 + 0.5) * 0.24 - 0.08);
      vec2 c3 = mix(vec2(-0.15, 0.28), m, 0.65);

      float f1 = blob(p, c1, 0.34);
      float f2 = blob(p, c2, 0.38);
      float f3 = blob(p, c3, 0.22);

      // Subtle ripple interference
      float wave = sin(p.x * 5.0 + t * 2.2) * cos(p.y * 4.0 - t * 1.7) * 0.035;
      float field = f1 + f2 * 0.9 + f3 * 0.75 + wave;

      // Chromatic Fresnel edge highlight
      float edge = smoothstep(0.45, 0.95, field) - smoothstep(0.95, 1.55, field);
      float spec = pow(max(0.0, edge), 1.4);

      vec3 darkBase = vec3(0.019, 0.019, 0.026);
      vec3 lightBase = vec3(1.0, 1.0, 1.0);

      // Cool mercury / glass iridescent tint
      vec3 tintDark = mix(
        vec3(0.24, 0.52, 0.88),
        vec3(0.56, 0.40, 0.92),
        0.5 + 0.5 * sin(t + p.x * 2.0)
      );
      vec3 tintLight = mix(
        vec3(0.58, 0.80, 0.98),
        vec3(0.78, 0.68, 0.98),
        0.5 + 0.5 * cos(t + p.y * 2.2)
      );

      vec3 darkCol = darkBase
        + tintDark * f1 * 0.09
        + vec3(0.32, 0.72, 0.90) * f2 * 0.07
        + vec3(0.85, 0.92, 1.0) * f3 * 0.06
        + tintDark * spec * 0.14;

      vec3 lightCol = lightBase
        - (vec3(1.0) - tintLight) * f1 * 0.10
        - vec3(0.08, 0.06, 0.02) * f2 * 0.08
        - vec3(0.05, 0.04, 0.02) * f3 * 0.07
        + (tintLight - vec3(0.85)) * spec * 0.22;

      vec3 col = mix(darkCol, lightCol, u_theme);
      gl_FragColor = vec4(col, 1.0);
    }
  `;

  function compile(type, src) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    return gl.getShaderParameter(s, gl.COMPILE_STATUS) ? s : null;
  }

  const vs = compile(gl.VERTEX_SHADER, vertSrc);
  const fs = compile(gl.FRAGMENT_SHADER, fragSrc);
  if (!vs || !fs) return;

  const prog = gl.createProgram();
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;
  gl.useProgram(prog);

  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(
    gl.ARRAY_BUFFER,
    new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]),
    gl.STATIC_DRAW
  );

  const posLoc = gl.getAttribLocation(prog, "a_pos");
  gl.enableVertexAttribArray(posLoc);
  gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 0, 0);

  const uRes = gl.getUniformLocation(prog, "u_res");
  const uMouse = gl.getUniformLocation(prog, "u_mouse");
  const uTime = gl.getUniformLocation(prog, "u_time");
  const uTheme = gl.getUniformLocation(prog, "u_theme");

  let targetX = 0.5;
  let targetY = 0.65;
  let curX = 0.5;
  let curY = 0.65;
  let curTheme = document.documentElement.dataset.theme === "light" ? 1.0 : 0.0;

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.25);
    const scale = 0.6; // smooth low-res liquid field, cheap on battery/GPU
    canvas.width = Math.max(1, Math.floor(window.innerWidth * dpr * scale));
    canvas.height = Math.max(1, Math.floor(window.innerHeight * dpr * scale));
    gl.viewport(0, 0, canvas.width, canvas.height);
  }

  window.addEventListener("resize", resize);
  window.addEventListener("pointermove", (e) => {
    targetX = e.clientX / Math.max(window.innerWidth, 1);
    targetY = 1.0 - e.clientY / Math.max(window.innerHeight, 1);
  });

  resize();

  const start = performance.now();
  function frame(now) {
    const t = reduced ? 0.0 : (now - start) / 1000.0;
    const goalTheme = document.documentElement.dataset.theme === "light" ? 1.0 : 0.0;
    curTheme += (goalTheme - curTheme) * 0.08;
    curX += (targetX - curX) * 0.06;
    curY += (targetY - curY) * 0.06;

    gl.uniform2f(uRes, canvas.width, canvas.height);
    gl.uniform2f(uMouse, curX, curY);
    gl.uniform1f(uTime, t);
    gl.uniform1f(uTheme, curTheme);
    gl.drawArrays(gl.TRIANGLES, 0, 6);

    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
})();
