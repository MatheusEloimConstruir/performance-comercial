function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function hexToRgba(hex, alpha) {
  hex = hex.trim().replace("#", "");
  const r = parseInt(hex.substring(0, 2), 16);
  const g = parseInt(hex.substring(2, 4), 16);
  const b = parseInt(hex.substring(4, 6), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}

function fmtMoeda(v) {
  return v.toLocaleString("pt-BR", { style: "currency", currency: "BRL", maximumFractionDigits: 0 });
}

function fmtMoedaCompacta(v) {
  return v.toLocaleString("pt-BR", { style: "currency", currency: "BRL", notation: "compact", maximumFractionDigits: 1 });
}

function fmtPct(v) {
  return (v * 100).toLocaleString("pt-BR", { maximumFractionDigits: 1 }) + "%";
}

// Anima o texto de um elemento do valor anterior (guardado em data-raw) até `to`,
// usando ease-out cúbico. `formatter` recebe o valor numérico interpolado.
//
// O valor final correto é sempre aplicado de forma síncrona antes de iniciar a
// animação: se o navegador suspender requestAnimationFrame (aba em segundo
// plano, etc.), o texto exibido continua correto — só perde o efeito de transição.
function animateValue(el, to, formatter, duration) {
  duration = duration || 800;
  const from = parseFloat(el.dataset.raw || "0");
  el.dataset.raw = to;
  el.textContent = formatter(to);
  if (from === to) return;
  const start = performance.now();
  function tick(now) {
    const t = Math.min(1, (now - start) / duration);
    const eased = 1 - Math.pow(1 - t, 3);
    const val = from + (to - from) * eased;
    el.textContent = formatter(val);
    if (t < 1) requestAnimationFrame(tick);
    else el.textContent = formatter(to);
  }
  requestAnimationFrame(tick);
}

// Desenha um anel de progresso (SVG) dentro de `el`, com o % no centro.
function renderRing(el, pct, opts) {
  opts = opts || {};
  const size = opts.size || 76;
  const stroke = opts.stroke || 9;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const clamped = Math.max(0, Math.min(1, pct));
  const color = opts.color || cssVar("--accent-1");
  const track = opts.track || "rgba(255,255,255,0.09)";
  const label = opts.label !== undefined ? opts.label : Math.round(clamped * 100) + "%";

  if (!el.dataset.ringInit) {
    el.innerHTML = `
      <svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" class="ring-svg">
        <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${track}" stroke-width="${stroke}"/>
        <circle class="ring-progress" cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${color}" stroke-width="${stroke}"
          stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${c}"
          transform="rotate(-90 ${size / 2} ${size / 2})"/>
      </svg>
      <div class="ring-label"></div>
    `;
    el.dataset.ringInit = "1";
    // força um reflow antes de aplicar o offset final, para a transição rodar
    el.querySelector(".ring-progress").getBoundingClientRect();
  }
  const circle = el.querySelector(".ring-progress");
  circle.style.stroke = color;
  circle.setAttribute("stroke-dashoffset", String(c * (1 - clamped)));
  el.querySelector(".ring-label").textContent = label;
}

const ICON_PATHS = {
  carteira: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><path d="M3 13h18"/>',
  cobertura: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/>',
  meta: '<path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/>',
  realizado: '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
  calendario: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18"/><path d="M8 3v4"/><path d="M16 3v4"/>',
  percentual: '<circle cx="7.5" cy="7.5" r="2.5"/><circle cx="16.5" cy="16.5" r="2.5"/><path d="M19 5 5 19"/>',
};

function icon(name) {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICON_PATHS[name] || ""}</svg>`;
}

function verticalGradient(colorTop, colorBottom) {
  return (context) => {
    const { ctx, chartArea } = context.chart;
    if (!chartArea) return colorTop;
    const g = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
    g.addColorStop(0, colorTop);
    g.addColorStop(1, colorBottom);
    return g;
  };
}
