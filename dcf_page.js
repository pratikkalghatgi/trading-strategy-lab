{
const $ = i => document.getElementById(i);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const M = window.DCF_MODELS || {}, X = window.DCF_EXCLUDED || {}, META = window.DCF_META || {};
const money = (v, d = 1) => (v < 0 ? '\u2212$' : '$') + Math.abs(v).toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
const pct = (v, d = 1) => (v < 0 ? '\u2212' : '') + Math.abs(v).toFixed(d) + '%';
const long = d => d ? new Date(d + 'T12:00:00Z').toLocaleDateString('en-US', {month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'}) : '';

const G1 = [['fcf','Starting free cash flow ($B)',.1],['g1','Growth, years 1 to 5 (%)',.5],['g2','Growth, years 6 to 10 (%)',.5],['tg','Terminal growth (%)',.1],['r','Discount rate (%)',.1],['mos','Margin of safety (%)',1]];
const G2 = [['price','Share price ($)',.01],['shares','Shares outstanding (B)',.001],['cash','Cash and short term investments ($B)',.1],['debt','Debt and minority interest ($B)',.1]];
const row = ([k, l, s]) => `<div class="row"><label for="i_${k}">${l}</label><input type="number" id="i_${k}" step="${s}" inputmode="decimal"></div>`;
$('g1').innerHTML = G1.map(row).join(''); $('g2').innerHTML = G2.map(row).join('');

const byName = (a, b) => a.name.localeCompare(b.name);
const valued = Object.values(M).sort(byName);
const opt = c => `<option value="${esc(c.symbol)}">${esc(c.name)} (${esc(c.symbol)})</option>`;
const off = Object.entries(X).map(([t, x]) => ({symbol: t, name: x.name})).sort(byName);
$('co').innerHTML = `<optgroup label="Featured">${valued.filter(c => c.featured).map(opt).join('')}</optgroup>`
  + `<optgroup label="All valued companies (${valued.length})">${valued.map(opt).join('')}</optgroup>`
  + `<optgroup label="Not valued with a DCF (${off.length})">${off.map(opt).join('')}</optgroup>`;

// Bear and bull move growth, the discount rate and terminal growth together.
const SC = {bear: {g: -3, r: 1, tg: -0.5}, base: {g: 0, r: 0, tg: 0}, bull: {g: 3, r: -1, tg: 0.5}};
let sym = 'WMT', scen = 'base';

function dcf(fcf0, g1, g2, tg, r, net, sh) {
  let f = fcf0, sum = 0; const rows = [];
  for (let y = 1; y <= 10; y++) { const g = y <= 5 ? g1 : g2; f *= 1 + g; const df = 1 / (1 + r) ** y, pv = f * df; sum += pv; rows.push([y, g, f, df, pv]); }
  const tv = f * (1 + tg) / (r - tg), pvtv = tv / (1 + r) ** 10, ev = sum + pvtv, eq = ev + net;
  return {rows, sum, tv, pvtv, ev, eq, fv: eq / sh};
}
// Years 1 to 5 growth that makes fair value equal the price, with years 6 to 10 halfway to terminal growth.
function implied(fcf0, tg, r, net, sh, price) {
  const f = g => dcf(fcf0, g, (g + tg) / 2, tg, r, net, sh).fv - price;
  let lo = -0.3, hi = 0.8;
  if (f(lo) > 0) return {below: true}; if (f(hi) < 0) return {above: true};
  for (let i = 0; i < 80; i++) { const m = (lo + hi) / 2; if (f(m) > 0) hi = m; else lo = m; }
  return {g: (lo + hi) / 2};
}

function load() {
  $('co').value = sym;
  document.querySelectorAll('#tabs button').forEach(b => b.setAttribute('aria-pressed', b.dataset.s === scen));
  const c = M[sym];
  $('off').hidden = !!c; $('grid').hidden = !c; $('tabs').hidden = !c;
  if (!c) {
    const x = X[sym] || {};
    $('facts').innerHTML = ''; $('story').textContent = '';
    $('offwhy').textContent = (x.reason || 'This company is not covered.') + ' It stays in the screener for its other figures, but no fair value is shown.';
    return;
  }
  const s = SC[scen], tg = c.terminalGrowth + s.tg, r = c.wacc + s.r, g1 = Math.max(-2, c.growth + s.g);
  const v = {fcf: c.fcfB, g1: +g1.toFixed(1), g2: +((+g1.toFixed(1) + tg) / 2).toFixed(2), tg: +tg.toFixed(1), r: +r.toFixed(2), mos: c.marginOfSafety,
    price: c.price, shares: c.sharesB, cash: c.cashB, debt: +(c.debtB + c.minorityB).toFixed(2)};
  for (const k in v) $('i_' + k).value = v[k];
  const net = c.cashB - c.debtB - c.minorityB, last = c.history[c.history.length - 1];
  $('facts').innerHTML = [['Price', money(c.price, 2)], ['Market cap', money(c.price * c.sharesB, 0) + 'B'], [net >= 0 ? 'Net cash' : 'Net debt', money(Math.abs(net), 1) + 'B'],
    ['Free cash flow margin', pct(c.fcfMargin)], ['Revenue', money(last.revB, 0) + 'B']].map(([a, b]) => `<div><span>${a}</span><b>${b}</b></div>`).join('');
  $('story').textContent = `${c.name}, ${c.subIndustry || c.sector}. Cash flow from annual reports on SEC EDGAR through the fiscal year ended ${long(last.fy)}; balance sheet as of ${long(c.balanceDate)}; price is the close on ${long(META.pricesAsOf)}.`;
  const H = c.history;
  $('hh').innerHTML = '<tr><th>Fiscal year ended</th>' + H.map(h => `<th>${long(h.fy)}</th>`).join('') + '</tr>';
  const line = (l, f) => `<tr><td>${l}</td>${H.map(h => `<td>${f(h)}</td>`).join('')}</tr>`;
  $('hb').innerHTML = [
    line('Revenue', h => h.revB.toFixed(1)), line('Operating cash flow', h => h.cfoB.toFixed(1)), line('Capital spending', h => '\u2212' + h.capexB.toFixed(1)),
    line('Interest after tax, added back', h => (h.intB * (1 - h.tax / 100)).toFixed(1)), line('Free cash flow to the firm', h => '<b>' + h.fcffB.toFixed(1) + '</b>'),
    line('Free cash flow margin', h => pct(h.fcffB / h.revB * 100))].join('');
  const gHeld = c.growthRaw > c.growth ? `, held at the ${pct(c.growth, 0)} cap` : c.growthRaw < c.growth ? `, held at the ${pct(c.growth, 0)} floor` : '';
  const mkt = META.waccMarket || 7.72, blend = c.waccBlend != null ? c.waccBlend : c.wacc;
  const wNote = Math.abs(blend - c.wacc) > 0.005 ? `, held at the ${pct(c.wacc, 0)} ${blend < c.wacc ? 'floor' : 'cap'}` : '';
  $('notes').innerHTML = [
    `<b>Starting free cash flow</b> is the median free cash flow margin of the ${H.length} years above, ${pct(c.fcfMargin)}, times latest revenue of ${money(last.revB, 1)}B, giving ${money(c.fcfB, 1)}B. Using the median keeps one unusual year from setting the value. Figures in billions of dollars.`,
    `<b>Growth</b> for years 1 to 5 averages three year revenue growth (${pct(c.cagr3)} a year) and last year's (${pct(c.yoy)}), giving ${pct(c.growthRaw)}${gHeld}. Years 6 to 10 sit halfway between that and ${pct(c.terminalGrowth)} terminal growth.`,
    `<b>Discount rate</b> of ${pct(c.wacc, 2)} averages the cost of capital for ${esc(c.industry)} companies in Damodaran's January 2026 US data${c.waccRaw ? ` (${pct(c.waccRaw, 2)})` : ''} with the market's ${pct(mkt, 2)}, which steadies small industry groups${wNote}.`,
    `<b>Shares</b> of ${c.sharesB.toFixed(3)}B are from the cover of the latest SEC filing (${long(c.sharesDate)})${c.shareCheck ? ', checked against market data' : ''}. Debt includes short term borrowings; minority interest of ${money(c.minorityB, 1)}B is subtracted with it.`
  ].map(t => `<p>${t}</p>`).join('');
  calc();
}

function calc() {
  const c = M[sym]; if (!c) return;
  const n = k => +$('i_' + k).value || 0;
  const fcf0 = n('fcf'), g1 = n('g1') / 100, g2 = n('g2') / 100, tg = n('tg') / 100, r = n('r') / 100, mos = n('mos') / 100, price = n('price'), sh = n('shares'), net = n('cash') - n('debt');
  const clear = msg => { $('fv').textContent = 'n/a'; $('badge').textContent = msg; $('badge').className = 'badge fair'; $('bridge').innerHTML = ''; $('tb').innerHTML = ''; ['up', 'bb', 'ig', 'tw', 'imp'].forEach(i => $(i).textContent = ''); };
  if (!(sh > 0) || !(fcf0 > 0)) return clear('Enter a positive starting cash flow and share count');
  if (r <= tg) return clear('Discount rate must exceed terminal growth');
  const d = dcf(fcf0, g1, g2, tg, r, net, sh), fv = d.fv, up = price > 0 ? (fv / price - 1) * 100 : 0;
  $('fv').textContent = money(fv, 2);
  const b = $('badge'); b.className = 'badge ' + (up > 10 ? 'under' : up < -10 ? 'over' : 'fair');
  b.textContent = up > 10 ? 'Undervalued by ' + up.toFixed(0) + '%' : up < -10 ? 'Overvalued by ' + ((1 - fv / price) * 100).toFixed(0) + '%' : 'Close to fair value';
  const hi = Math.max(price, fv) * 1.25 || 1; $('mp').style.left = Math.min(99, price / hi * 100) + '%'; $('mv').style.left = Math.max(0, Math.min(99, fv / hi * 100)) + '%';
  $('lp').textContent = money(price, 2); $('lv').textContent = money(fv, 2);
  $('up').textContent = (up >= 0 ? '+' : '\u2212') + Math.abs(up).toFixed(1) + '%'; $('bb').textContent = money(fv * (1 - mos), 2); $('tw').textContent = (d.pvtv / d.ev * 100).toFixed(0) + '%';
  const im = implied(fcf0, tg, r, net, sh, price);
  $('ig').textContent = im.g != null ? pct(im.g * 100) + ' a year' : im.above ? 'Over 80% a year' : 'Below \u221230%';
  $('imp').textContent = im.g != null ? `To be worth today's price, free cash flow would need to grow about ${pct(im.g * 100)} a year for five years, then ${pct((im.g + tg) / 2 * 100)} for five more, against ${pct(g1 * 100)} in this case.` : '';
  $('bridge').innerHTML = [['Present value of years 1 to 10', d.sum], ['Terminal value', d.tv], ['Present value of terminal value', d.pvtv], ['Enterprise value', d.ev], [net >= 0 ? 'Plus net cash' : 'Less net debt and minority interest', net], ['Equity value', d.eq]]
    .map(([l, v]) => `<div><span>${l}</span><span>${money(v, 1)}B</span></div>`).join('') + `<div class="t"><span>Fair value per share</span><span>${money(fv, 2)}</span></div>`;
  $('tb').innerHTML = d.rows.map(([y, g, f, df, pv]) => `<tr><td>Year ${y}</td><td>${(g * 100).toFixed(1)}%</td><td>${f.toFixed(1)}</td><td>${df.toFixed(4)}</td><td>${pv.toFixed(1)}</td></tr>`).join('');
}

$('co').addEventListener('change', e => { sym = e.target.value; scen = 'base'; history.replaceState(null, '', '#' + sym); load(); });
$('tabs').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; scen = b.dataset.s; load(); });
document.querySelector('.grid').addEventListener('input', e => { if (e.target.matches('input')) calc(); });
window.addEventListener('hashchange', () => { const t = decodeURIComponent(location.hash.slice(1)).toUpperCase(); if ((M[t] || X[t]) && t !== sym) { sym = t; scen = 'base'; load(); } });
const h = decodeURIComponent(location.hash.slice(1)).toUpperCase();
if (M[h] || X[h]) sym = h; else if (!M[sym]) sym = (valued.find(c => c.featured) || valued[0] || {}).symbol;
load();
}
