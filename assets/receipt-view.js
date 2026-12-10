/* 普通回执视图(首屏唯一脚本, ≤4 KiB); 核对视图按需加载, 不响应也可读 */
(function () {
  'use strict';

  var VER_NAME = { jia: '甲', yi: '乙' };
  var epoch = 0;           // 状态迁移 +1, 迟到异步凭此判废
  var state = null;        // 当前 {num, ver, mode, cols}
  var dataCache = {};      // 数据按 (编号,版别) 去重
  var scriptCache = {};    // 脚本每会话至多一次

  function $(id) { return document.getElementById(id); }

  function loadScript(src) {
    if (!scriptCache[src]) {
      scriptCache[src] = new Promise(function (resolve, reject) {
        var s = document.createElement('script');
        s.src = src;
        s.onload = resolve;
        s.onerror = function () { reject(new Error('加载失败: ' + src)); };
        document.head.appendChild(s);
      });
    }
    return scriptCache[src];
  }

  function fetchReceipt(num, ver) {
    var key = num + '/' + ver;
    if (!dataCache[key]) {
      dataCache[key] = fetch('data/' + num + '-' + ver + '.json')
        .then(function (r) { return r.json(); });
    }
    return dataCache[key];
  }

  function same(a, b) {
    return a && b && a.num === b.num && a.ver === b.ver && a.mode === b.mode
      && a.cols[0] === b.cols[0] && a.cols[1] === b.cols[1];
  }

  // 同步骨架: 先清旧签收人, 不得短暂残留
  function renderShell(st) {
    $('num').textContent = st.num;
    $('ver').textContent = VER_NAME[st.ver];
    $('signer').textContent = '…';
    $('items').textContent = '';
    document.body.dataset.mode = st.mode;
  }

  function apply(st) {
    state = st;
    var my = ++epoch;
    renderShell(st);
    fetchReceipt(st.num, st.ver).then(function (d) {
      if (my !== epoch) return; // 迟到数据, 丢弃
      $('signer').textContent = d.signer;
      $('items').textContent = d.items.join('、');
    });
    if (st.mode === 'check') {
      loadScript('assets/check-view.js').then(function () {
        if (my !== epoch) return; // 迟到视图不得覆盖后退恢复的状态
        window.CheckView.open(st, api);
      });
    } else if (window.CheckView) {
      window.CheckView.close();
    }
  }

  function nav(st) {
    // 同号不同版别/选择仍是两条记录
    if (!same(st, state)) {
      history.pushState(st, '', '#' + st.num + '/' + st.ver + '/' + st.mode
        + (st.mode === 'check' ? '/' + st.cols.join('-') : ''));
    }
    apply(st);
  }

  window.addEventListener('popstate', function (e) {
    if (e.state) apply(e.state); // 恢复该笔编号与双栏选择
  });

  var api = {
    fetchReceipt: fetchReceipt,
    onCols: function (cols) {
      nav({ num: state.num, ver: state.ver, mode: 'check', cols: cols });
    }
  };

  function bind(id, fn) { $(id).addEventListener('click', fn); }

  bind('open-check', function () {
    nav({ num: state.num, ver: state.ver, mode: 'check',
          cols: [state.ver, state.ver === 'jia' ? 'yi' : 'jia'] });
  });
  bind('close-check', function () {
    nav({ num: state.num, ver: state.ver, mode: 'normal', cols: state.cols });
  });
  bind('switch-ver', function () {
    nav({ num: state.num, ver: state.ver === 'jia' ? 'yi' : 'jia',
          mode: state.mode, cols: state.cols });
  });
  document.querySelectorAll('[data-open]').forEach(function (b) {
    b.addEventListener('click', function () {
      nav({ num: b.dataset.open, ver: 'jia', mode: 'normal', cols: ['jia', 'yi'] });
    });
  });

  // 初始状态落底, 保证 popstate 总有完整状态
  function fromHash() {
    var p = location.hash.replace(/^#/, '').split('/');
    if (p.length >= 3 && VER_NAME[p[1]]) {
      return { num: p[0], ver: p[1], mode: p[2] === 'check' ? 'check' : 'normal',
               cols: p[3] ? p[3].split('-') : ['jia', 'yi'] };
    }
    return null;
  }
  var initial = fromHash() || { num: 'R7', ver: 'jia', mode: 'normal', cols: ['jia', 'yi'] };
  history.replaceState(initial, '', '#' + initial.num + '/' + initial.ver + '/' + initial.mode);
  apply(initial);
})();

/*
 *ppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppp
*/
