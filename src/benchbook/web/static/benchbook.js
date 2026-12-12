// Live updates: one EventSource; ledger changes trigger a debounced htmx refresh of #content.
(function () {
  let timer = null;
  function showStatus() {
    const live = document.getElementById('live');
    live.classList.toggle('off', lost);
    live.textContent = lost ? '● reconnecting' : '● live';
  }
  function refresh() {
    clearTimeout(timer);
    timer = setTimeout(() => { htmx.trigger(document.body, 'ledger-changed'); }, 400);
  }
  const es = new EventSource('/events');
  let lost = false;
  es.addEventListener('change', refresh);
  // after a reconnect, reload once: changes made while the connection was down sent no event
  es.onopen = () => { if (lost) refresh(); lost = false; showStatus(); };
  es.onerror = () => { lost = true; showStatus(); };
  document.body.addEventListener('htmx:afterSwap', showStatus);
  document.body.addEventListener('htmx:responseError', event => {
    if (event.detail.elt.id === 'content' && event.detail.xhr.status === 404) {
      // A pinned partition disappeared after a settings change. Never keep showing stale numbers as live.
      const main = document.querySelector('main');
      main.textContent = event.detail.xhr.responseText + ' ';
      const link = document.createElement('a');
      link.href = '/';
      link.textContent = 'Reload overview';
      main.append(link);
    }
  });

  let plot = null;
  async function drawChart() {
    const el = document.getElementById('chart');
    if (!el) { plot = null; return; }
    const d = await (await fetch(el.dataset.src)).json();
    if (!el.isConnected) return; // a newer refresh already replaced this chart
    if (d.kind === 'partition') {
      const pdata = [d.t, d.verified, d.candidate, d.refuted];
      if (plot && plot.root.isConnected && plot.series.length === 4) { plot.setData(pdata); return; }
      el.innerHTML = '';
      plot = new uPlot({
        width: Math.min(el.clientWidth || 900, 1200), height: 260,
        series: [{}, {label: 'verified best', stroke: '#1a7f37', width: 2, spanGaps: true, paths: uPlot.paths.stepped({align: 1})},
                 {label: 'candidate', stroke: 'transparent', points: {show: true, size: 7, fill: '#fff', stroke: '#2f6fed', width: 1.5}},
                 {label: 'refuted / inconclusive', stroke: 'transparent', points: {show: true, size: 6, fill: '#c33', stroke: '#c33'}}],
        axes: [{}, {}],
      }, pdata, el);
      return;
    }
    const data = [d.t, d.value, d.best];
    if (plot && plot.root.isConnected && plot.series.length === 3) { plot.setData(data); return; }
    el.innerHTML = '';
    plot = new uPlot({
      width: Math.min(el.clientWidth || 900, 1200), height: 260,
      series: [{}, {label: 'experiment', stroke: 'transparent', points: {show: true, size: 4, fill: '#9db7f5', stroke: '#9db7f5'}},
               {label: 'best so far', stroke: '#2f6fed', width: 2, paths: uPlot.paths.stepped({align: 1})}],
      axes: [{}, {}],
    }, data, el);
  }
  document.body.addEventListener('htmx:afterSettle', drawChart);
  drawChart();
})();
