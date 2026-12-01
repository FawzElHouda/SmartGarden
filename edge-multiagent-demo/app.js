const $ = (id) => document.getElementById(id);
const controls = {
  soil: $('soil'), temperature: $('temperature'), light: $('light'), reservoir: $('reservoir'),
};
const canvas = $('garden-scene');
const ctx = canvas.getContext('2d');
let raining = false;
let busy = false;
let sceneActions = { pump: false, fan: false, grow_light: false };
let sceneSensors = { soil_moisture: 24, temperature_c: 31, light_lux: 1600, water_reserve: 65, rain: false };
let metrics = { cycles: 0, messages: 0, agents: {}, coordinator_average_latency_ms: 0 };
let lastMqttRevision = 0;
let yaw = -0.62;
let zoom = 1;
let dragging = false;
let dragX = 0;
let dragYaw = 0;
let messageTotal = 0;
let decisionCount = 0;
let viewport = { width: 0, height: 0, scale: 1, cx: 0, cy: 0 };

function readSensors() {
  return {
    soil_moisture: Number(controls.soil.value),
    temperature_c: Number(controls.temperature.value),
    light_lux: Number(controls.light.value),
    water_reserve: Number(controls.reservoir.value),
    rain: raining,
  };
}

function updateMqttStatus(mqtt) {
  const card = $('mqtt-card');
  card.classList.toggle('is-connected', Boolean(mqtt.enabled && mqtt.connected));
  card.classList.toggle('has-error', Boolean(mqtt.enabled && !mqtt.connected && mqtt.error));
  if (!mqtt.enabled) {
    $('mqtt-status').textContent = 'Mode simulation · MQTT désactivé';
    $('mqtt-detail').textContent = 'Les curseurs pilotent les agents. Pour des capteurs réels et Home Assistant, configure mqtt.env puis redémarre le serveur.';
  } else if (mqtt.connected) {
    $('mqtt-status').textContent = `MQTT connecté · ${mqtt.host}:${mqtt.port}`;
    $('mqtt-detail').textContent = `Capteurs : ${mqtt.sensor_topic} · États et équipements Home Assistant : ${mqtt.state_topic}`;
  } else {
    $('mqtt-status').textContent = mqtt.error ? 'MQTT en attente de configuration' : 'Connexion au broker MQTT…';
    $('mqtt-detail').textContent = mqtt.error || `Broker ${mqtt.host}:${mqtt.port} · vérifie le broker et mqtt.env`;
  }
}

function updateLlmStatus(llm) {
  if (!llm) return;
  if (!llm.enabled) {
    $('llm-status').textContent = 'LLM désactivé · règles de secours';
    $('llm-status').title = 'Active GARDEN_LLM_ENABLED dans llm.env pour utiliser Ollama.';
    return;
  }
  if (llm.successful_agents === null || llm.successful_agents === undefined) {
    $('llm-status').textContent = `LLM local · ${llm.model} · test au premier cycle`;
    $('llm-status').title = `Ollama : ${llm.url}`;
    return;
  }
  const success = Number(llm.successful_agents);
  const total = Number(llm.total_agents || 3);
  if (success === total) {
    $('llm-status').textContent = `Ollama actif · ${llm.model} · ${success}/${total} agents`;
    $('llm-status').title = `Ollama : ${llm.url}`;
  } else {
    const fallbackCount = total - success;
    $('llm-status').textContent = `Ollama indisponible · secours par règles · ${fallbackCount} agent(s)`;
    $('llm-status').title = (llm.errors || []).join('\n') || `Vérifie Ollama sur ${llm.url}`;
  }
}

function applyMqttSnapshot(state) {
  if (!state || !state.sensors) return;
  const sensors = state.sensors;
  sceneSensors = { ...sensors };
  controls.soil.value = String(sensors.soil_moisture);
  controls.temperature.value = String(sensors.temperature_c);
  controls.light.value = String(sensors.light_lux);
  controls.reservoir.value = String(sensors.water_reserve);
  $('soil-value').textContent = String(sensors.soil_moisture);
  $('temperature-value').textContent = String(sensors.temperature_c);
  $('light-value').textContent = Number(sensors.light_lux).toLocaleString('fr-FR');
  $('reservoir-value').textContent = String(sensors.water_reserve);
  $('scene-reading').textContent = `Sol ${sensors.soil_moisture} % · ${sensors.temperature_c} °C · ${Number(sensors.light_lux).toLocaleString('fr-FR')} lux · réserve ${sensors.water_reserve} %`;
  raining = Boolean(sensors.rain);
  const rainButton = $('rain-toggle');
  rainButton.classList.toggle('on', raining);
  rainButton.setAttribute('aria-pressed', String(raining));
  rainButton.setAttribute('aria-label', raining ? 'Désactiver la pluie' : 'Activer la pluie');
  $('rain-state').textContent = raining ? 'Pluie détectée' : 'Pas de pluie';

  const agents = state.agents || {};
  updateLlmStatus(state.llm);
  updateAgent('agent-irrigation', 'irrigation-state', agents.Irrigation || { active: false, status: 'Aucune mesure' });
  updateAgent('agent-climate', 'climate-state', agents.Climat || { active: false, status: 'Aucune mesure' });
  updateAgent('agent-water', 'water-state', agents['Gestion de l’eau'] || { active: false, status: 'Aucune mesure' });
  const actions = state.actions || { pump: false, fan: false, grow_light: false };
  updateDevices(actions);
  const labels = { pump: 'pompe d’irrigation', fan: 'ventilation', grow_light: 'lampe horticole' };
  const enabled = Object.entries(actions).filter(([, active]) => active).map(([name]) => labels[name]);
  $('decision-text').textContent = `${state.reason || 'Décision reçue via MQTT.'} ${enabled.length ? `Équipements actifs : ${enabled.join(', ')}.` : 'Tous les équipements restent arrêtés.'}`;
  $('scene-state').textContent = 'Mesures MQTT reçues';
  $('edge-state').textContent = 'Prête';
  $('coordinator-state').textContent = 'Arbitre les propositions';
  $('coordinator-badge').textContent = 'Décision prise';
  $('network-label').textContent = 'Cycle MQTT terminé';
  $('network-label').parentElement.classList.remove('busy');
  $('network-label').parentElement.classList.add('done');
  const messageList = $('message-list');
  messageList.replaceChildren();
  messageTotal = 0;
  $('message-count').textContent = '0';
  (state.messages || []).forEach(addMessage);
  if (!messageList.children.length) messageList.innerHTML = '<li class="empty-log">Aucun détail de message pour ce cycle.</li>';
  if (state.metrics) {
    decisionCount = state.metrics.cycles || decisionCount + 1;
    $('decision-count').textContent = `${decisionCount} cycles Edge`;
    updateMetrics(state.metrics);
  }
}
async function refreshMqttStatus() {
  try {
    const response = await fetch('/api/garden/health', { cache: 'no-store' });
    if (!response.ok) throw new Error('API indisponible');
    const health = await response.json();
    const mqtt = health.mqtt || { enabled: false, connected: false };
    updateMqttStatus(mqtt);
    updateLlmStatus(health.llm);
    const revision = Number(mqtt.revision || 0);
    if (mqtt.last_source === "mqtt" && revision > lastMqttRevision) {
      lastMqttRevision = revision;
      applyMqttSnapshot(mqtt.latest_state);
    }
  } catch {
    $('mqtt-status').textContent = 'Passerelle Python hors ligne';
    $('mqtt-detail').textContent = 'Relance le serveur avec run.ps1.';
  }
}
function refreshReadouts() {
  const sensors = readSensors();
  sceneSensors = sensors;
  $('soil-value').textContent = String(sensors.soil_moisture);
  $('temperature-value').textContent = String(sensors.temperature_c);
  $('light-value').textContent = sensors.light_lux.toLocaleString('fr-FR');
  $('reservoir-value').textContent = String(sensors.water_reserve);
  $('scene-reading').textContent = `Sol ${sensors.soil_moisture} % · ${sensors.temperature_c} °C · ${sensors.light_lux.toLocaleString('fr-FR')} lux · réserve ${sensors.water_reserve} %`;
}

function setStage(id, active) { $(id).classList.toggle('is-active', active); }
function setWire(name, active) {
  const wire = document.querySelector(`[data-wire="${name}"]`);
  if (wire) wire.classList.toggle('active', active);
}
function wait(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

function addMessage(message) {
  const list = $('message-list');
  list.querySelector('.empty-log')?.remove();
  const item = document.createElement('li');
  item.className = 'new-message';
  const from = document.createElement('span');
  from.className = 'from';
  from.textContent = message.from;
  const arrow = document.createElement('span');
  arrow.className = 'arrow';
  arrow.textContent = '→';
  const text = document.createElement('span');
  text.textContent = `${message.to} · ${message.text}`;
  item.append(from, arrow, text);
  list.prepend(item);
  while (list.children.length > 24) list.lastElementChild.remove();
  messageTotal += 1;
  $('message-count').textContent = String(messageTotal);
  $('metric-messages').textContent = String(messageTotal);
}

function updateAgent(cardId, statusId, result) {
  $(statusId).textContent = result.status;
  $(cardId).classList.toggle('is-active', result.active);
}

function updateDevices(actions) {
  const states = [
    ['pump', actions.pump, 'En marche', 'Arrêtée'],
    ['fan', actions.fan, 'En marche', 'Arrêtée'],
    ['grow-light', actions.grow_light, 'Allumée', 'Éteinte'],
  ];
  states.forEach(([name, active, on, off]) => {
    const node = $(`device-${name}`);
    node.classList.toggle('is-on', active);
    node.querySelector('small').textContent = active ? on : off;
  });
  sceneActions = { ...actions };
}

function updateMetrics(value) {
  metrics = value;
  $('metric-decisions').textContent = String(value.cycles);
  $('metric-messages').textContent = String(value.messages);
  $('metric-latency').textContent = value.cycles ? `${value.coordinator_average_latency_ms.toFixed(3)} ms` : '—';
  const rows = [
    ['Irrigation', 'irrigation'], ['Climat', 'climate'], ["Gestion de l’eau", 'water'],
  ];
  rows.forEach(([name, suffix]) => {
    const stat = value.agents[name];
    if (!stat) return;
    $(`perf-${suffix}`).textContent = `${stat.intervention_rate.toFixed(1)} % · ${stat.interventions}/${stat.calls}`;
    $(`llm-rate-${suffix}`).textContent = `${Number(stat.llm_success_rate || 0).toFixed(0)} %`;
    $(`latency-${suffix}`).textContent = `${stat.average_latency_ms.toFixed(3)} ms`;
  });
}

async function simulate() {
  if (busy) return;
  busy = true;
  const button = $('simulate-button');
  button.disabled = true;
  $('network-label').textContent = 'Transmission en cours';
  $('network-label').parentElement.classList.add('busy');
  $('network-label').parentElement.classList.remove('done');
  $('scene-state').textContent = 'Mesures en cours d’analyse';
  $('edge-state').textContent = 'Réception…';
  $('coordinator-badge').textContent = 'Attend';
  ['stage-sensors', 'stage-edge', 'stage-agents', 'stage-coordinator', 'stage-devices'].forEach((id) => setStage(id, false));
  ['sensor-edge', 'edge-agents', 'agents-coordinator', 'coordinator-devices'].forEach((name) => setWire(name, false));
  const sensors = readSensors();
  try {
    setStage('stage-sensors', true);
    setWire('sensor-edge', true);
    await wait(240);
    setStage('stage-sensors', false);
    setStage('stage-edge', true);
    setWire('sensor-edge', false);
    $('edge-state').textContent = 'Mesures vérifiées';
    const response = await fetch('/api/garden/simulate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(sensors),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Réponse Edge : ${response.status}`);
    updateLlmStatus(result.llm);

    setWire('edge-agents', true);
    await wait(240);
    setStage('stage-edge', false);
    setStage('stage-agents', true);
    setWire('edge-agents', false);
    updateAgent('agent-irrigation', 'irrigation-state', result.agents.Irrigation);
    updateAgent('agent-climate', 'climate-state', result.agents.Climat);
    updateAgent('agent-water', 'water-state', result.agents['Gestion de l’eau']);
    result.messages.slice(0, 2).forEach(addMessage);
    result.messages.slice(2, 5).forEach(addMessage);

    setWire('agents-coordinator', true);
    await wait(300);
    setWire('agents-coordinator', false);
    setStage('stage-agents', false);
    setStage('stage-coordinator', true);
    $('coordinator-state').textContent = 'Arbitre les propositions';
    $('coordinator-badge').textContent = 'Décision prise';
    addMessage(result.messages[5]);

    setWire('coordinator-devices', true);
    await wait(260);
    setWire('coordinator-devices', false);
    setStage('stage-coordinator', false);
    setStage('stage-devices', true);
    updateDevices(result.actions);
    const labels = { pump: 'pompe d’irrigation', fan: 'ventilation', grow_light: 'lampe horticole' };
    const enabled = Object.entries(result.actions).filter(([, active]) => active).map(([name]) => labels[name]);
    $('decision-text').textContent = enabled.length
      ? `${result.reason} Équipements actifs : ${enabled.join(', ')}.`
      : `${result.reason} Tous les équipements restent arrêtés.`;
    decisionCount += 1;
    $('decision-count').textContent = `${decisionCount} cycle${decisionCount > 1 ? 's' : ''} dans cette session`;
    updateMetrics(result.metrics);
    $('network-label').textContent = 'Cycle terminé';
    $('network-label').parentElement.classList.remove('busy');
    $('network-label').parentElement.classList.add('done');
    $('scene-state').textContent = 'Équipements mis à jour';
    $('edge-state').textContent = 'Prête';
  } catch (error) {
    $('network-label').textContent = 'Edge Python indisponible';
    $('network-label').parentElement.classList.remove('busy');
    $('scene-state').textContent = 'Démarre le serveur Python avec run.ps1';
    $('edge-state').textContent = 'API hors ligne';
    $('decision-text').textContent = `Impossible de joindre l’API Python : ${error.message}`;
  } finally {
    busy = false;
    button.disabled = false;
  }
}

function project(x, y, z) {
  const dx = x - 6;
  const dy = y - 4;
  const cos = Math.cos(yaw);
  const sin = Math.sin(yaw);
  const rx = dx * cos - dy * sin;
  const ry = dx * sin + dy * cos;
  const { cx, cy, scale } = viewport;
  return { x: cx + (rx - ry) * scale * 0.88, y: cy + (rx + ry) * scale * 0.48 - z * scale };
}

function polygon(points, fill, stroke = null, lineWidth = 1) {
  ctx.beginPath();
  points.forEach((point, index) => {
    const p = project(point[0], point[1], point[2]);
    if (index === 0) ctx.moveTo(p.x, p.y);
    else ctx.lineTo(p.x, p.y);
  });
  ctx.closePath();
  ctx.fillStyle = fill;
  ctx.fill();
  if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lineWidth; ctx.stroke(); }
}

function line3(a, b, color, width = 1, dash = []) {
  const p = project(a[0], a[1], a[2]);
  const q = project(b[0], b[1], b[2]);
  ctx.beginPath();
  ctx.setLineDash(dash);
  ctx.moveTo(p.x, p.y);
  ctx.lineTo(q.x, q.y);
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.stroke();
  ctx.setLineDash([]);
}

function drawLeaf(x, y, angle, color, size = 1) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.beginPath();
  ctx.moveTo(0, 0);
  ctx.bezierCurveTo(8 * size, -9 * size, 20 * size, -7 * size, 22 * size, 0);
  ctx.bezierCurveTo(17 * size, 7 * size, 7 * size, 7 * size, 0, 0);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.strokeStyle = '#a4dfa77a';
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.restore();
}

function drawPlant(x, y, size, index) {
  const health = Math.max(0.28, Math.min(1, sceneSensors.soil_moisture / 55));
  const height = (0.65 + health * 0.6) * size;
  const base = project(x, y, 0.72);
  const top = project(x, y, 0.72 + height);
  const tint = Math.round(92 + health * 75);
  const green = `rgb(${Math.round(40 + (1 - health) * 70)},${tint},${Math.round(65 + health * 25)})`;
  ctx.beginPath(); ctx.moveTo(base.x, base.y); ctx.lineTo(top.x, top.y);
  ctx.strokeStyle = '#6ab878'; ctx.lineWidth = 3 * zoom; ctx.stroke();
  const angles = [-2.7, -0.8, -3.5, -1.4];
  angles.forEach((angle, leafIndex) => {
    const side = leafIndex % 2 === 0 ? -1 : 1;
    const node = project(x + side * 0.27, y + (leafIndex - 1.5) * 0.1, 0.82 + height * (0.43 + leafIndex * 0.1));
    line3([x, y, 0.72 + height * (0.42 + leafIndex * 0.1)], [x + side * 0.27, y + (leafIndex - 1.5) * 0.1, 0.82 + height * (0.43 + leafIndex * 0.1)], '#78bb7c', 1.5);
    drawLeaf(node.x, node.y, angles[leafIndex], green, 0.55 * size);
  });
  if (index % 3 === 0) {
    ctx.beginPath(); ctx.arc(top.x, top.y, 3.5 * zoom, 0, Math.PI * 2);
    ctx.fillStyle = '#e6bd6d'; ctx.fill();
  }
}

function drawLabel(point, title, value, color) {
  const p = project(point[0], point[1], point[2]);
  const text = `${title}  ${value}`;
  ctx.font = `600 ${Math.max(9, 10 * zoom)}px Arial`;
  const w = ctx.measureText(text).width + 16;
  ctx.fillStyle = '#0c1b27e8';
  ctx.strokeStyle = `${color}99`;
  ctx.lineWidth = 1;
  ctx.beginPath(); ctx.roundRect(p.x - w / 2, p.y - 12, w, 23, 7); ctx.fill(); ctx.stroke();
  ctx.fillStyle = color;
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.fillText(text, p.x, p.y);
}

function drawSensor(x, y, label, value, color, z = 1.8) {
  line3([x, y, 0.45], [x, y, z], '#91a8a3', 2);
  const p = project(x, y, z);
  ctx.beginPath(); ctx.arc(p.x, p.y, 5 * zoom, 0, Math.PI * 2);
  ctx.fillStyle = color; ctx.shadowBlur = 11; ctx.shadowColor = color; ctx.fill(); ctx.shadowBlur = 0;
  drawLabel([x, y, z + 0.36], label, value, color);
}

function drawBox(x, y, z, w, d, h, top, side, front, edge = '#a3c8b9') {
  const a = [x, y, z + h], b = [x + w, y, z + h], c = [x + w, y + d, z + h], e = [x, y + d, z + h];
  polygon([a, b, [x + w, y, z], [x, y, z]], front, edge);
  polygon([b, c, [x + w, y + d, z], [x + w, y, z]], side, edge);
  polygon([a, b, c, e], top, edge);
}

function drawFan(time) {
  const hub = project(10.8, 6.4, 3.65);
  ctx.beginPath(); ctx.arc(hub.x, hub.y, 13 * zoom, 0, Math.PI * 2);
  ctx.fillStyle = sceneActions.fan ? '#f2cf7c' : '#78928d'; ctx.fill();
  ctx.strokeStyle = '#d7e5d7'; ctx.lineWidth = 2; ctx.stroke();
  ctx.save(); ctx.translate(hub.x, hub.y);
  const angle = sceneActions.fan ? time * 0.008 : -0.45;
  ctx.rotate(angle);
  for (let i = 0; i < 4; i++) {
    ctx.rotate(Math.PI / 2);
    ctx.beginPath(); ctx.ellipse(0, -8 * zoom, 4 * zoom, 8 * zoom, 0, 0, Math.PI * 2);
    ctx.fillStyle = sceneActions.fan ? '#f2cf7c' : '#b6cec2'; ctx.fill();
  }
  ctx.restore();
}

function drawScene(time = 0) {
  if (!ctx || !viewport.width) return;
  const w = viewport.width, h = viewport.height;
  const sky = ctx.createLinearGradient(0, 0, 0, h);
  sky.addColorStop(0, '#102532'); sky.addColorStop(1, '#132b31');
  ctx.fillStyle = sky; ctx.fillRect(0, 0, w, h);
  const { scale } = viewport;
  const soilRatio = Math.max(0, Math.min(1, sceneSensors.soil_moisture / 100));

  // Serre, fond et ossature légère.
  polygon([[0, 0, 0], [12, 0, 0], [12, 8, 0], [0, 8, 0]], '#182e34', '#45605a', 2);
  polygon([[0, 0, 0], [12, 0, 0], [12, 8, 0], [0, 8, 0]], '#4b6962', '#59776c', 1);
  const frame = 'rgba(160,205,191,.38)';
  [[0,0],[12,0],[12,8],[0,8]].forEach(([x,y]) => line3([x,y,0], [x,y,4.8], frame, 2));
  [[0,0],[12,0],[12,8],[0,8]].forEach(([x,y], i, arr) => line3([x,y,4.8], [arr[(i + 1) % arr.length][0], arr[(i + 1) % arr.length][1], 4.8], frame, 2));
  line3([0,0,4.8], [6,0,6], frame, 2); line3([12,0,4.8], [6,0,6], frame, 2);
  line3([0,8,4.8], [6,8,6], frame, 2); line3([12,8,4.8], [6,8,6], frame, 2);
  line3([6,0,6], [6,8,6], 'rgba(160,205,191,.27)', 1.5);
  [[0,0,4.8],[12,0,4.8],[0,8,4.8],[12,8,4.8]].forEach(p => line3(p, [6,4,3.8], 'rgba(160,205,191,.10)', 1));

  // Bac surélevé et sol : la teinte change avec l’humidité.
  const dry = `rgb(${Math.round(116 - soilRatio * 24)},${Math.round(77 + soilRatio * 45)},${Math.round(47 + soilRatio * 16)})`;
  const soilPoints = [[1.3,1.2,.45],[10.7,1.2,.45],[10.7,6.8,.45],[1.3,6.8,.45]];
  polygon([[1.3,6.8,.45],[10.7,6.8,.45],[10.7,6.8,0],[1.3,6.8,0]], '#644b38', '#90745a');
  polygon([[10.7,1.2,.45],[10.7,6.8,.45],[10.7,6.8,0],[10.7,1.2,0]], '#745740', '#90745a');
  polygon(soilPoints, dry, '#c0a574', 2);
  // Rangs de tuyaux goutte-à-goutte.
  [2.2, 4.0, 5.8].forEach(y => line3([1.8,y,.5],[10.2,y,.5], '#76b8bd', 3));
  for (let x = 2.5; x <= 9.6; x += 1.4) [2.2,4.0,5.8].forEach(y => {
    const p = project(x,y,.53); ctx.beginPath(); ctx.arc(p.x,p.y,2.2*zoom,0,Math.PI*2); ctx.fillStyle='#a4e3d2'; ctx.fill();
  });
  // Plants grow taller when the soil contains enough moisture.
  let plantIndex = 0;
  for (const y of [2.6, 4.0, 5.4]) for (const x of [2.5,4.2,5.9,7.6,9.3]) drawPlant(x,y,0.8 + ((plantIndex++ % 3) * .08),plantIndex);

  // Virtual sensor probes with live readouts.
  drawSensor(1.0, 4.8, 'SOL', `${sceneSensors.soil_moisture}%`, '#6edab7', 1.4);
  drawSensor(1.5, 1.1, 'TEMP', `${sceneSensors.temperature_c}°C`, '#ff9d91', 2.2);
  drawSensor(9.8, 1.0, 'LUX', `${sceneSensors.light_lux.toLocaleString('fr-FR')}`, '#f3d17d', 1.8);
  drawSensor(10.7, 4.8, 'EAU', `${sceneSensors.water_reserve}%`, '#81c9ef', 2.0);

  // Water tank and pump are separate simulated actuators.
  drawBox(10.25, .6, .1, 1.15, 1.15, 2.15, '#79bcd0', '#397e91', '#4d99a5', '#a7e5e3');
  const tankWater = Math.max(.1, sceneSensors.water_reserve / 100) * 1.8;
  polygon([[10.32,.68,.1+tankWater],[11.33,.68,.1+tankWater],[11.33,1.66,.1+tankWater],[10.32,1.66,.1+tankWater]], '#68c7d588', '#97e5dc');
  drawBox(9.5, 1.0, .1, .62, .62, .55, sceneActions.pump ? '#b2f1cb' : '#79918a', sceneActions.pump ? '#31896e' : '#566d68', '#5d7c74');
  drawLabel([9.8, 1.1, 1.05], 'POMPE', sceneActions.pump ? 'ON' : 'OFF', sceneActions.pump ? '#8ef0bf' : '#b6c8bd');

  // Grow light and light cone.
  line3([7.2,1.1,4.4],[7.2,1.1,3.45],'#b9b89e',3);
  const lamp = project(7.2,1.1,3.35);
  if (sceneActions.grow_light) {
    ctx.beginPath(); ctx.moveTo(lamp.x,lamp.y); ctx.lineTo(project(5.4,3,0.5).x,project(5.4,3,0.5).y); ctx.lineTo(project(8.8,3,0.5).x,project(8.8,3,0.5).y); ctx.closePath(); ctx.fillStyle='rgba(241,207,105,.15)'; ctx.fill();
  }
  ctx.beginPath(); ctx.ellipse(lamp.x,lamp.y,10*zoom,5*zoom,0,0,Math.PI*2); ctx.fillStyle=sceneActions.grow_light?'#ffe38e':'#7f8a72'; ctx.fill();
  ctx.beginPath(); ctx.arc(lamp.x,lamp.y,3*zoom,0,Math.PI*2); ctx.fillStyle=sceneActions.grow_light?'#fff4bd':'#7f8a72'; ctx.fill();
  drawLabel([7.2,1.1,4.72], 'LAMPE', sceneActions.grow_light ? 'ON' : 'OFF', sceneActions.grow_light ? '#ffe58e' : '#b6c8bd');

  // Ventilation unit.
  line3([10.8,6.4,0],[10.8,6.4,3.55],'#b9c4b3',3);
  drawFan(time);
  drawLabel([10.8,6.4,4.12], 'VENTILATION', sceneActions.fan ? 'ON' : 'OFF', sceneActions.fan ? '#ffe58e' : '#b6c8bd');

  // Animated rain or irrigation drops make sensor changes visible in the scene.
  if (sceneSensors.rain || sceneActions.pump) {
    const rainOn = sceneSensors.rain;
    ctx.fillStyle = rainOn ? '#80cdf0' : '#a0eee0';
    const seed = Math.floor(time / 60);
    for (let i = 0; i < 13; i++) {
      const x = rainOn ? (i * 73 + seed * 3) % Math.max(1, w) : project(2 + (i % 7), 2 + ((i * 3) % 4), 1.8 + ((time / 180 + i) % 1.5)).x;
      const y = rainOn ? (i * 39 + seed * 5) % Math.max(1, h * .68) : project(2 + (i % 7), 2 + ((i * 3) % 4), 1.8 + ((time / 180 + i) % 1.5)).y;
      ctx.beginPath(); ctx.ellipse(x,y,1.7*zoom,4*zoom,-.18,0,Math.PI*2); ctx.fill();
    }
  }

  // Small orientation badge keeps the view legible after rotating.
  ctx.font = '10px Consolas,monospace'; ctx.textAlign = 'left'; ctx.textBaseline = 'top'; ctx.fillStyle = '#9bb8ae';
  ctx.fillText(`ORIENTATION  ${(yaw * 180 / Math.PI + 360).toFixed(0)}°`, 16, 14);
}

function resizeScene() {
  const rect = canvas.getBoundingClientRect();
  const ratio = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = Math.max(1, Math.round(rect.width * ratio));
  canvas.height = Math.max(1, Math.round(rect.height * ratio));
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  viewport.width = rect.width;
  viewport.height = rect.height;
  viewport.scale = Math.min(rect.width / 22, rect.height / 13) * zoom;
  viewport.cx = rect.width / 2;
  viewport.cy = rect.height * 0.61;
}

function animate(time) { drawScene(time); requestAnimationFrame(animate); }

Object.values(controls).forEach((input) => input.addEventListener('input', refreshReadouts));
$('rain-toggle').addEventListener('click', (event) => {
  raining = !raining;
  const button = event.currentTarget;
  button.classList.toggle('on', raining);
  button.setAttribute('aria-pressed', String(raining));
  button.setAttribute('aria-label', raining ? 'Désactiver la pluie' : 'Activer la pluie');
  $('rain-state').textContent = raining ? 'Pluie détectée' : 'Pas de pluie';
  refreshReadouts();
});
$('simulate-button').addEventListener('click', simulate);
document.querySelectorAll('[data-preset]').forEach((button) => button.addEventListener('click', () => {
  const presets = {
    dry: { soil: 24, temperature: 26, light: 12000, reservoir: 70, rain: false },
    heat: { soil: 55, temperature: 38, light: 26000, reservoir: 60, rain: false },
    rain: { soil: 28, temperature: 22, light: 9000, reservoir: 75, rain: true },
  };
  const value = presets[button.dataset.preset];
  controls.soil.value = value.soil;
  controls.temperature.value = value.temperature;
  controls.light.value = value.light;
  controls.reservoir.value = value.reservoir;
  raining = value.rain;
  $('rain-toggle').classList.toggle('on', raining);
  $('rain-toggle').setAttribute('aria-pressed', String(raining));
  $('rain-toggle').setAttribute('aria-label', raining ? 'Désactiver la pluie' : 'Activer la pluie');
  $('rain-state').textContent = raining ? 'Pluie détectée' : 'Pas de pluie';
  refreshReadouts();
  // Presets are complete demos: applying one immediately runs the agent cycle.
  void simulate();
}));

canvas.addEventListener('pointerdown', (event) => {
  dragging = true; dragX = event.clientX; dragYaw = yaw; canvas.classList.add('dragging');
  canvas.setPointerCapture(event.pointerId);
});
canvas.addEventListener('pointermove', (event) => {
  if (!dragging) return;
  yaw = dragYaw + (event.clientX - dragX) * 0.009;
});
function stopDrag() { dragging = false; canvas.classList.remove('dragging'); }
canvas.addEventListener('pointerup', stopDrag);
canvas.addEventListener('pointercancel', stopDrag);
canvas.addEventListener('wheel', (event) => {
  event.preventDefault();
  zoom = Math.max(0.72, Math.min(1.55, zoom + (event.deltaY < 0 ? 0.06 : -0.06)));
  resizeScene();
}, { passive: false });
canvas.addEventListener('dblclick', () => { yaw = -0.62; zoom = 1; resizeScene(); });
canvas.addEventListener('keydown', (event) => {
  if (event.key === 'ArrowLeft') yaw -= .12;
  if (event.key === 'ArrowRight') yaw += .12;
  if (event.key === '+' || event.key === '=') zoom = Math.min(1.55, zoom + .08);
  if (event.key === '-') zoom = Math.max(.72, zoom - .08);
  resizeScene();
});
window.addEventListener('resize', resizeScene);
if ('ResizeObserver' in window) new ResizeObserver(resizeScene).observe(canvas);
refreshReadouts();
refreshMqttStatus();
window.setInterval(refreshMqttStatus, 1000);
resizeScene();
requestAnimationFrame(animate);





