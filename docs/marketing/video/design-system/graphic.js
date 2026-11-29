// Shared by every graphic: reads window.DATA (or ?data=), fills [data-k] elements, sets --dur and slot.
(function () {
  let d = window.DATA;
  if (!d) { try { d = JSON.parse(new URLSearchParams(location.search).get('data') || '{}'); } catch (e) { d = {}; } }
  window.DATA = d;
  const ready = () => {
    document.documentElement.style.setProperty('--dur', d.dur || 3);
    document.querySelectorAll('[data-k]').forEach((el) => {
      const v = d[el.dataset.k];
      if (v === undefined || v === '') { if (el.dataset.optional !== undefined) el.remove(); return; }
      el.textContent = v;
    });
    if (d.pos) document.querySelectorAll('[data-slot]').forEach((el) => { el.className = el.className.replace(/slot-\w+/, 'slot-' + d.pos); });
    if (d.theme) document.querySelectorAll('.card').forEach((el) => el.classList.add(d.theme));
    if (window.build) window.build(d);
  };
  document.readyState === 'loading' ? document.addEventListener('DOMContentLoaded', ready) : ready();
})();
