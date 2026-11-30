(function () {
  var style = getComputedStyle(document.documentElement);
  var accent = style.getPropertyValue('--accent').trim();
  var accent2 = style.getPropertyValue('--accent2').trim();
  var ink = style.getPropertyValue('--ink').trim();
  var muted = style.getPropertyValue('--muted').trim();
  var rule = style.getPropertyValue('--rule').trim();

  var data = [
    ['test_locator.py', 22],
    ['test_recorder.py', 22],
    ['test_models.py', 8],
    ['test_engine_retry.py', 6],
    ['test_engine_features.py', 5],
    ['test_report.py', 5],
    ['test_template.py', 5],
    ['test_cli.py', 4],
    ['test_config_lazy.py', 4],
    ['test_actions_contract.py', 2],
    ['test_result_store.py', 2],
    ['test_locate.py', 1],
    ['test_workers.py', 1]
  ].sort(function (a, b) { return a[1] - b[1]; });

  var chart = echarts.init(document.getElementById('chart-tests'), null, { renderer: 'svg' });
  chart.setOption({
    animation: false,
    grid: { left: 8, right: 42, top: 10, bottom: 8, containLabel: true },
    tooltip: { trigger: 'axis', appendToBody: true, axisPointer: { type: 'shadow' } },
    xAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: rule } },
      axisLabel: { color: muted },
      axisLine: { show: false },
      axisTick: { show: false }
    },
    yAxis: {
      type: 'category',
      data: data.map(function (item) { return item[0]; }),
      axisLabel: {
        color: ink,
        fontFamily: 'JetBrains Mono, monospace',
        fontSize: 11
      },
      axisLine: { lineStyle: { color: rule } },
      axisTick: { show: false }
    },
    series: [{
      type: 'bar',
      data: data.map(function (item) {
        var tuned = [
          'test_config_lazy.py', 'test_result_store.py', 'test_engine_features.py',
          'test_cli.py', 'test_locate.py', 'test_workers.py', 'test_report.py'
        ].indexOf(item[0]) >= 0;
        return {
          value: item[1],
          itemStyle: {
            color: tuned ? accent2 : accent,
            borderRadius: [0, 4, 4, 0]
          }
        };
      }),
      barWidth: 11,
      label: {
        show: true,
        position: 'right',
        color: muted,
        fontFamily: 'JetBrains Mono, monospace',
        fontSize: 11
      }
    }]
  });
  window.addEventListener('resize', function () { chart.resize(); });
})();
