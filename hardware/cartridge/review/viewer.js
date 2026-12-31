{
const $ = id => document.getElementById(id);
const PICKERS = {
  view: [['outside', 'Outside'], ['inside', 'Cables and insides']],
  tilt: [[5, '5°'], [10, '10°'], [15, '15°']],
  color: [['classic', 'White'], ['stealth', 'Black'], ['two', 'Black body, white head']],
};
const state = {view: 'outside', tilt: 10, color: 'classic', explode: 0, step: null, t: 1};

const WHITE = 0xf1efe7, BLACK = 0x26282b, GRAY = 0x9a9da1;
const PALETTES = {
  classic: {shell: WHITE, head: WHITE, trim: BLACK, name: BLACK, back: BLACK, credit: WHITE, accent: GRAY},
  stealth: {shell: BLACK, head: BLACK, trim: WHITE, name: WHITE, back: BLACK, credit: WHITE, accent: GRAY},
  two: {shell: BLACK, head: WHITE, trim: BLACK, name: WHITE, back: BLACK, credit: WHITE, accent: GRAY},
};
const ROLE = {torso: 'shell', head_shell: 'head', visor: 'trim', body_door: 'back', head_back: 'back', legs: 'back',
  neck: 'back', hands: 'trim', arms: 'accent', slide_bolts: 'accent', antenna: 'back', ears: 'accent',
  torso_letters: 'name', door_letters: 'credit'};
const HARDWARE = {speaker: 0x2f3235, speaker_marks: 0x6d7275, speaker_plug: 0x2f6fd0, screen_module: 0x16181c,
  screen_face: 0x8ff0c4, camera: 0x35506a, screen_cartridge: 0x55585c, pi_cartridge: 0x55585c, pi_board: 0x2f7d4f,
  camera_keeper: 0x55585c, pi_keeper: 0x55585c, pi_plugs: 0x1d1f22, screen_ribbon: 0xe8912d, camera_ribbon: 0xd9402f,
  speaker_cable_head: 0x2f6fd0, speaker_cable_body: 0x2f6fd0, power_cable_head: 0x9a3fb5, power_cable_body: 0x9a3fb5};
const BODY = ['torso', 'torso_letters', 'legs', 'speaker', 'speaker_marks', 'speaker_plug', 'speaker_cable_body',
  'power_cable_body', 'arms', 'hands', 'body_door', 'door_letters', 'slide_bolts'];
const HEAD = ['head_shell', 'visor', 'ears', 'screen_module', 'screen_face', 'camera', 'camera_keeper', 'screen_cartridge',
  'pi_cartridge', 'pi_keeper', 'pi_board', 'pi_plugs', 'screen_ribbon', 'camera_ribbon', 'speaker_cable_head',
  'power_cable_head', 'head_back', 'antenna'];
const SKIN = ['torso', 'torso_letters', 'body_door', 'door_letters', 'head_shell', 'visor', 'head_back', 'ears'];
const CABLES = ['screen_ribbon', 'camera_ribbon', 'speaker_cable_head', 'speaker_cable_body', 'power_cable_head', 'power_cable_body'];
// How far each part travels when pulled apart, as [rearward, up] in mm.
const PULL = {legs: [150, -40], arms: [130, 0], hands: [130, 0], speaker: [190, 0], speaker_marks: [190, 0],
  speaker_plug: [190, 0], neck: [0, 45], body_door: [300, 0], slide_bolts: [350, 0], door_letters: [300, 0], ears: [130, 0],
  screen_module: [110, 0], screen_face: [110, 0], camera: [90, 40], camera_keeper: [90, 70], screen_cartridge: [165, 0], pi_cartridge: [235, 0],
  pi_board: [235, 0], pi_keeper: [235, 0], pi_plugs: [235, 0], head_back: [320, 0], antenna: [320, 70], visor: [-30, 0]};
const SHOULDER = 144, NECK = 16, PIVOT = 37, FLOAT = 120, LEGS = 36;
const HEAD_ON = 4;

const cards = rows => rows.map(([h, p]) => `<div><h3>${h}</h3><p>${p}</p></div>`).join('');
$('choices').innerHTML = cards(CHOICES);
$('ideaslist').innerHTML = cards(IDEAS);
$('open').innerHTML = cards(OPEN);
const rowsOf = (rows, names) => rows.map(r => `<tr>${r.map((c, i) => `<td data-l="${names[i]}">${c}</td>`).join('')}</tr>`).join('');
$('cablerows').innerHTML = rowsOf(CABLE_ROWS, ['Cable', 'Uses', 'Length', 'Route']);
$('partrows').innerHTML = rowsOf(PARTS, ['Part', 'Material', 'Time', 'Plastic', 'How it prints']);
$('steps').innerHTML = STEPS.map(([h, , p], i) =>
  `<div><h3>${h}</h3><p>${p}</p><button data-step="${i}">Show this step</button></div>`).join('');
for (const [key, options] of Object.entries(PICKERS)) {
  $('p-' + key).innerHTML = options.map(([value, label]) =>
    `<label><input type="radio" name="${key}" id="${key}-${value}" value="${value}"${state[key] === value ? ' checked' : ''}>${label}</label>`).join('');
}

const view = $('view');
const renderer = new THREE.WebGLRenderer({antialias: true, alpha: true});
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.shadowMap.enabled = true;
renderer.outputEncoding = THREE.sRGBEncoding;
view.prepend(renderer.domElement);
const scene = new THREE.Scene();
const cam = new THREE.PerspectiveCamera(28, 1, 10, 6000);
cam.up.set(0, 0, 1);
scene.add(new THREE.HemisphereLight(0xffffff, 0x8a867c, 0.62));
const sun = new THREE.DirectionalLight(0xffffff, 0.72);
sun.position.set(-320, -620, 720);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
sun.shadow.bias = -0.0006;
sun.shadow.normalBias = 0.6;
Object.assign(sun.shadow.camera, {left: -420, right: 420, top: 420, bottom: -420, near: 100, far: 2200});
scene.add(sun);
const rim = new THREE.DirectionalLight(0xffffff, 0.35);
rim.position.set(500, 600, 300);
scene.add(rim);
const floor = new THREE.Mesh(new THREE.PlaneGeometry(4000, 4000), new THREE.ShadowMaterial({opacity: 0.22}));
floor.receiveShadow = true;
scene.add(floor);
const root = new THREE.Group();
scene.add(root);

const geometry = {}, edges = {}, materials = {}, shown = [];
const outline = new THREE.LineBasicMaterial({color: 0x000000, transparent: true, opacity: 0.28});
const orbit = {az: -0.5, el: 0.2, dist: 860};
const lerp = (a, b, t) => a + (b - a) * t;
let tilted, sizes = {}, timer, drag;

function material(color) {
  materials[color] = materials[color] ||
    new THREE.MeshStandardMaterial({color: new THREE.Color(color).convertSRGBToLinear(), roughness: 0.72});
  return materials[color];
}

function solid(key, color) {
  const group = new THREE.Group(), mesh = new THREE.Mesh(geometry[key], material(color));
  mesh.castShadow = mesh.receiveShadow = true;
  edges[key] = edges[key] || new THREE.EdgesGeometry(geometry[key], 30);
  group.add(mesh, new THREE.LineSegments(edges[key], outline));
  return group;
}

function build() {
  root.clear();
  shown.length = 0;
  const palette = PALETTES[state.color], body = new THREE.Group(), head = new THREE.Group();
  tilted = new THREE.Group();
  body.position.z = LEGS;
  tilted.rotation.x = -state.tilt * Math.PI / 180;
  head.position.y = -PIVOT;
  tilted.add(head);
  body.add(tilted);
  root.add(body);
  const add = (name, key, parent, z = 0) => {
    if (!geometry[key]) return;
    const group = solid(key, HARDWARE[name] ?? palette[ROLE[name]]);
    parent.add(group);
    shown.push({name, group, z});
  };
  BODY.forEach(name => add(name, name, body));
  add('neck', 'neck@' + state.tilt, body, SHOULDER);
  HEAD.forEach(name => add(name, name, head));
  place();
}

function place() {
  const apart = state.explode / 100, {step, t} = state;
  const back = step === HEAD_ON ? (1 - t) * 170 : 0;
  const lift = step !== null && step < HEAD_ON ? FLOAT : apart * 45;
  tilted.position.set(0, PIVOT + back, SHOULDER + NECK + lift);
  for (const {name, group, z} of shown) {
    const [rear, up] = PULL[name] || [0, 0];
    const added = STEPS.findIndex(([, names]) => names.includes(name));
    let k = apart;
    if (step !== null) k = added === step ? 1 - t : 0;
    group.visible = step === null ? !(state.view === 'inside' && SKIN.includes(name)) && !(apart && CABLES.includes(name))
      : added <= step;
    group.position.set(0, rear * k, z + up * k);
    if (name === 'neck' && step === HEAD_ON - 1) group.position.set(0, (1 - t) * 110, z + FLOAT);
    if (name === 'neck' && step === HEAD_ON) group.position.set(0, back, z);
  }
  draw();
}

function draw() {
  const w = view.clientWidth, h = view.clientHeight;
  renderer.setSize(w, h, false);
  cam.aspect = w / h;
  const spread = Math.max(state.explode / 100, state.step === null ? 0 : 0.55);
  const d = (orbit.dist + spread * 620) * Math.max(1, 0.8 / cam.aspect);
  const y = lerp(36, 150, spread), z = lerp(178, 205, spread);
  cam.position.set(d * Math.sin(orbit.az) * Math.cos(orbit.el), y - d * Math.cos(orbit.az) * Math.cos(orbit.el), z + d * Math.sin(orbit.el));
  cam.lookAt(0, y, z);
  cam.updateProjectionMatrix();
  renderer.render(scene, cam);
}

function describe() {
  const {height, tip, weighted} = sizes[state.tilt];
  $('r-height').textContent = height + ' mm';
  $('r-tip').textContent = weighted.toFixed(1) + ' N';
  $('why').textContent = `With 185 g of steel shot in each boot. Empty boots tip at ${tip.toFixed(1)} N. The tilt is set by the neck, a one-hour print.`;
  $('note').textContent = state.step === null ? '' : STEPS[state.step][0];
}

function play(step) {
  cancelAnimationFrame(timer);
  Object.assign(state, {step, explode: 0, t: 0});
  $('explode').value = 0;
  Object.assign(orbit, {az: 2.35, el: 0.3});
  describe();
  if (matchMedia('(prefers-reduced-motion:reduce)').matches) {
    state.t = 0.5;
    place();
    return;
  }
  const start = performance.now();
  const tick = now => {
    const u = Math.min(1, Math.max(0, (now - start - 500) / 1700));
    state.t = u * u * (3 - 2 * u);
    place();
    if (u < 1) timer = requestAnimationFrame(tick);
  };
  timer = requestAnimationFrame(tick);
}

function listen() {
  document.addEventListener('change', ({target}) => {
    if (!PICKERS[target.name]) return;
    cancelAnimationFrame(timer);
    state[target.name] = PICKERS[target.name].find(([value]) => String(value) === target.value)[0];
    if (state.step !== null) Object.assign(orbit, {az: -0.5, el: 0.2});
    if (target.name === 'view') orbit.az = state.view === 'inside' ? 2.7 : -0.5;
    state.step = null;
    describe();
    build();
  });
  $('explode').addEventListener('input', ({target}) => {
    cancelAnimationFrame(timer);
    state.explode = Number(target.value);
    state.step = null;
    if (state.explode && Math.abs(orbit.az) < 1) orbit.az = -1.05;
    describe();
    place();
  });
  $('steps').addEventListener('click', ({target}) => {
    const button = target.closest('button');
    if (!button) return;
    view.scrollIntoView({block: 'center'});
    play(Number(button.dataset.step));
  });
  view.addEventListener('pointerdown', e => {
    drag = [e.clientX, e.clientY];
    view.setPointerCapture(e.pointerId);
  });
  view.addEventListener('pointermove', e => {
    if (!drag) return;
    orbit.az -= (e.clientX - drag[0]) * 0.009;
    orbit.el = Math.max(-0.1, Math.min(1.3, orbit.el + (e.clientY - drag[1]) * 0.006));
    drag = [e.clientX, e.clientY];
    draw();
  });
  for (const name of ['pointerup', 'pointercancel']) view.addEventListener(name, () => { drag = null; });
}

async function load(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`${path} ${response.status}`);
  return response.json();
}

Promise.all([load('models.json'), load('sizes.json')]).then(([models, rows]) => {
  sizes = Object.fromEntries(rows.map(row => [row.option, row]));
  for (const {name, mesh} of models) {
    const bytes = Uint8Array.from(atob(mesh), c => c.charCodeAt(0));
    const points = Float32Array.from(new Int16Array(bytes.buffer), v => v / 50);
    geometry[name] = new THREE.BufferGeometry();
    geometry[name].setAttribute('position', new THREE.BufferAttribute(points, 3));
    geometry[name].computeVertexNormals();
  }
  describe();
  build();
  listen();
  const resize = new ResizeObserver(draw);
  resize.observe(view);
}).catch(error => { $('note').textContent = `The model did not load (${error.message}). Reload the page.`; });
}
