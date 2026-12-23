// 배경 입자와 국경선입니다(팀명 "선 넘기 전": 국경을 넘기 전에 확인한다).
// 판정이 나오면 색이 바뀝니다. 반입차단이면 입자가 선에 막혀 눌리고, 확정하지 않은 판정(보류)은 흩어집니다.
// 반입할 수 있다고 읽히지 않도록, 어떤 판정에서도 입자가 선을 넘어가지는 않습니다.
const MODES = {
  idle:       { color: [0.20, 0.79, 0.50], spread: 0.0,  dim: 1.0,  press: 0.0 },
  BLOCKED:    { color: [0.92, 0.26, 0.20], spread: 0.0,  dim: 1.0,  press: 1.0 },
  NOT_LISTED: { color: [0.16, 0.95, 0.58], spread: 0.0,  dim: 0.9,  press: 0.0 },
  ANSWERED:   { color: [0.38, 0.68, 0.86], spread: 0.0,  dim: 0.9,  press: 0.0 },
  HOLD:       { color: [0.95, 0.62, 0.16], spread: 0.95, dim: 0.9,  press: 0.0 },
  REFUSED:    { color: [0.55, 0.62, 0.60], spread: 0.6,  dim: 0.8,  press: 0.0 },
}
const COUNT = 26000

const VERT = `
attribute vec3 a; attribute float r;
uniform float t, spread, dpr, wall; uniform vec2 res, center; uniform float size;
varying float glow;
void main() {
  vec3 p = a;
  p += 0.40 * sin(p.yzx * 2.1 + vec3(t * 0.31, t * 0.27, t * 0.23));
  p += 0.24 * sin(p.zxy * 3.4 - vec3(t * 0.19, t * 0.29, t * 0.21));
  p += 0.09 * sin(p.yzx * 6.0 + t * 0.35);
  p *= 1.0 + spread * (r * r * 1.5 - 0.15);
  float c = cos(t * 0.10), s = sin(t * 0.10);
  p.xz = mat2(c, -s, s, c) * p.xz;
  float depth = 3.6 / (3.6 - p.z);
  vec2 px = center + p.xy * size * depth;
  float over = wall - px.x;
  if (over > 0.0) px.x = wall + 2.0 + over * 0.10 * r;
  gl_Position = vec4(px / res * 2.0 - 1.0, 0.0, 1.0);
  gl_PointSize = dpr * depth * (r > 0.985 ? 5.0 : 2.1);
  glow = (0.26 + 0.34 * smoothstep(-1.2, 1.4, p.z)) * (r > 0.985 ? 1.6 : 1.0);
}`
const FRAG = `
precision mediump float;
uniform vec3 color; uniform float dim; varying float glow;
void main() {
  float d = length(gl_PointCoord - 0.5) * 2.0;
  float k = smoothstep(1.0, 0.0, d) * glow * dim;
  gl_FragColor = vec4(color * k, 0.0); // 알파 0: 뒤 배경을 가리지 않고 빛만 더합니다.
}`

const live = new WeakMap()

function start(canvas, line) {
  const gl = canvas.getContext("webgl", { alpha: true, antialias: false, powerPreference: "low-power" })
  if (!gl) return null // WebGL이 없으면 CSS 배경만 보입니다.
  const program = gl.createProgram()
  for (const [type, source] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) {
    const shader = gl.createShader(type)
    gl.shaderSource(shader, source)
    gl.compileShader(shader)
    gl.attachShader(program, shader)
  }
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null
  gl.useProgram(program)

  const points = new Float32Array(COUNT * 4)
  for (let i = 0; i < COUNT; i++) {
    const y = 1 - (2 * (i + 0.5)) / COUNT
    const ring = Math.sqrt(1 - y * y)
    const angle = i * 2.399963 + Math.random() * 0.05
    points.set([ring * Math.cos(angle), y, ring * Math.sin(angle), Math.random()], i * 4)
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
  gl.bufferData(gl.ARRAY_BUFFER, points, gl.STATIC_DRAW)
  for (const [name, length, offset] of [["a", 3, 0], ["r", 1, 12]]) {
    const at = gl.getAttribLocation(program, name)
    gl.enableVertexAttribArray(at)
    gl.vertexAttribPointer(at, length, gl.FLOAT, false, 16, offset)
  }
  gl.enable(gl.BLEND)
  gl.blendFunc(gl.ONE, gl.ONE)
  const at = Object.fromEntries(
    ["t", "spread", "dpr", "res", "center", "size", "color", "dim", "wall"].map((n) => [n, gl.getUniformLocation(program, n)]),
  )

  const still = matchMedia("(prefers-reduced-motion: reduce)")
  const now = { color: [...MODES.idle.color], spread: 0, dim: 1, speed: 1, press: 0, size: 0 }
  const self = { mode: "idle", frame: 0 }
  let clock = 20
  let last = performance.now()

  function draw(time) {
    self.frame = requestAnimationFrame(draw)
    const step = Math.min((time - last) / 1000, 0.05)
    last = time
    const target = MODES[self.mode] ?? MODES.idle
    // 답을 찾는 동안에는 빠르게 돕니다.
    const running = document.querySelector('[data-testid="stApp"]')?.dataset.testScriptState === "running"
    const ease = still.matches ? 1 : 1 - Math.exp(-step * 2.2)
    now.color = now.color.map((v, i) => v + (target.color[i] - v) * ease)
    now.spread += (target.spread - now.spread) * ease
    now.dim += (target.dim - now.dim) * ease
    now.press += (target.press - now.press) * ease
    now.speed += ((running ? 5 : 1) - now.speed) * ease
    if (!still.matches) clock += step * now.speed

    const dpr = Math.min(devicePixelRatio || 1, 1.5)
    const w = Math.round(canvas.clientWidth * dpr)
    const h = Math.round(canvas.clientHeight * dpr)
    if (canvas.width !== w || canvas.height !== h) Object.assign(canvas, { width: w, height: h })
    gl.viewport(0, 0, w, h)
    gl.clearColor(0, 0, 0, 0)
    gl.clear(gl.COLOR_BUFFER_BIT)
    gl.uniform1f(at.t, clock)
    gl.uniform1f(at.spread, now.spread)
    gl.uniform1f(at.dpr, dpr)
    gl.uniform2f(at.res, w, h)
    // 국경선은 질문 칸 바로 오른쪽에 세웁니다. 자리가 없는 좁은 화면에서는 글자를 가리지 않게 흐리게 둡니다.
    const card = document.querySelector('[data-testid="stForm"]')?.getBoundingClientRect()
    const edge = ((card?.right ?? canvas.clientWidth * 0.55) + 28) * dpr
    const wide = w - edge > 220 * dpr
    const wall = wide ? edge : w * 0.2
    const size = Math.min(h * (self.mode === "idle" ? 0.34 : 0.27), (w - wall) * 0.44)
    now.size = now.size ? now.size + (size - now.size) * ease : size
    const center = wall + now.size * (1.45 - 0.95 * now.press)
    gl.uniform2f(at.center, center, h * (self.mode === "idle" ? 0.5 : 0.68))
    gl.uniform1f(at.size, now.size)
    gl.uniform1f(at.wall, wall)
    gl.uniform1f(at.dim, now.dim * (wide ? 1 : 0.4))
    line.style.transform = `translateX(${wall / dpr}px)`
    line.style.color = `rgb(${now.color.map((v) => Math.round(v * 255)).join(" ")})`
    line.style.opacity = wide ? 0.55 + 0.45 * now.press : 0.2
    gl.uniform3fv(at.color, now.color)
    gl.drawArrays(gl.POINTS, 0, COUNT)
  }
  self.frame = requestAnimationFrame(draw)
  self.stop = () => {
    cancelAnimationFrame(self.frame)
    gl.getExtension("WEBGL_lose_context")?.loseContext()
  }
  return self
}

export default function ({ data, parentElement }) {
  if (!live.has(parentElement)) live.set(parentElement, start(parentElement.querySelector("canvas"), parentElement.querySelector(".line")))
  const orb = live.get(parentElement)
  if (orb) orb.mode = data?.mode ?? "idle"
  return () => {
    live.get(parentElement)?.stop()
    live.delete(parentElement)
  }
}
