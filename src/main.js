/* 页面装配：表单通知、拖拽通知、预设切换、计数与日志。 */
(function () {
  'use strict';

  const doc = document;
  const host = doc.getElementById('grid-host');
  const errorLine = doc.getElementById('error-line');
  const dragHint = doc.getElementById('drag-hint');
  const SCALE = 14; // 拖拽时每 14px 对应 1 个坐标单位

  const app = CalGrid.createApp(host, 3); // 默认打开题面 3×3 样例

  const els = {
    hIndex: doc.getElementById('h-index'),
    hTarget: doc.getElementById('h-target'),
    vIndex: doc.getElementById('v-index'),
    vTarget: doc.getElementById('v-target'),
    notifications: doc.getElementById('stat-notifications'),
    moves: doc.getElementById('stat-moves'),
    noops: doc.getElementById('stat-noops'),
    writes: doc.getElementById('stat-writes'),
    total: doc.getElementById('stat-total'),
    limit: doc.getElementById('stat-limit'),
    log: doc.getElementById('log')
  };

  function flashAffected(plan) {
    if (plan.noop) return;
    for (const { r, c } of plan.affected) {
      const cell = app.view.cellAt(r, c);
      cell.classList.remove('flash');
      // 强制重排以重启动画
      void cell.offsetWidth;
      cell.classList.add('flash');
    }
  }

  function renderStats() {
    const s = app.stats;
    els.notifications.textContent = s.notifications;
    els.moves.textContent = s.moves;
    els.noops.textContent = s.noops;
    els.writes.textContent = s.lastWrites;
    els.total.textContent = s.cellWrites;
    const n = app.model.n;
    const limit = 2 * n - 1;
    els.limit.textContent = limit;
    els.limit.classList.toggle('over-limit', s.lastWrites > limit);
    els.limit.classList.toggle('within-limit', s.notifications > 0 && s.lastWrites <= limit);
  }

  function renderLog() {
    const s = app.stats;
    if (s.history.length === 0) {
      els.log.innerHTML = '<div id="log-empty">暂无通知</div>';
      return;
    }
    els.log.innerHTML = '';
    for (const h of s.history) {
      const row = doc.createElement('div');
      row.className = 'entry' + (h.noop ? ' noop' : '');
      const desc = h.noop
        ? `#${h.seq} 横${h.hIndex} 停于 ${h.hFrom}；竖${h.vIndex} 停于 ${h.vFrom}（原位）`
        : `#${h.seq} 横${h.hIndex}: ${h.hFrom}→${h.hTo}；竖${h.vIndex}: ${h.vFrom}→${h.vTo}`;
      const left = doc.createElement('span');
      left.textContent = desc;
      const right = doc.createElement('span');
      right.className = 'writes';
      right.textContent = `改写 ${h.writes}`;
      row.append(left, right);
      els.log.appendChild(row);
    }
    els.log.scrollTop = els.log.scrollHeight;
  }

  function sendFromForm() {
    errorLine.textContent = '';
    try {
      const result = app.sendNotification(
        Number(els.hIndex.value),
        Number(els.hTarget.value),
        Number(els.vIndex.value),
        Number(els.vTarget.value)
      );
      flashAffected(result.plan);
      renderStats();
      renderLog();
    } catch (err) {
      errorLine.textContent = '通知被拒绝：' + err.message;
    }
  }

  doc.getElementById('btn-send').addEventListener('click', sendFromForm);
  doc.getElementById('btn-repeat').addEventListener('click', () => {
    // 重发与当前输入完全相同的通知；坐标若已是目标值则为“停在原位”
    sendFromForm();
  });

  doc.querySelectorAll('button[data-size]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const n = Number(btn.dataset.size);
      app.loadGrid(n);
      bindDrag();
      const max = n - 1;
      els.hIndex.max = max;
      els.vIndex.max = max;
      if (n === 3) {
        els.hIndex.value = 1; els.hTarget.value = 10;
        els.vIndex.value = 2; els.vTarget.value = 20;
      } else {
        els.hIndex.value = 0; els.hTarget.value = 100;
        els.vIndex.value = max; els.vTarget.value = 200;
      }
      renderStats();
      renderLog();
      dragHint.textContent = '';
    });
  });

  /* ---- 拖拽：从交叉点按下，纵向拖横线、横向拖竖线，松手发一次通知 ---- */
  let drag = null;

  function bindDrag() {
    // 每次 loadGrid 生成的都是全新元素，这里仅对当前视图的格子绑定一次
    app.view.cells.forEach((cell) => {
      cell.addEventListener('pointerdown', onPointerDown);
    });
  }

  function onPointerDown(event) {
    const r = Number(event.currentTarget.dataset.r);
    const c = Number(event.currentTarget.dataset.c);
    const cell = event.currentTarget;
    drag = {
      r,
      c,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      hFrom: app.model.h[r],
      vFrom: app.model.v[c],
      hTarget: app.model.h[r],
      vTarget: app.model.v[c],
      moved: false,
      cell
    };
    cell.classList.add('dragging');
    cell.setPointerCapture(event.pointerId);
    cell.addEventListener('pointermove', onPointerMove);
    cell.addEventListener('pointerup', onPointerUp, { once: true });
    cell.addEventListener('pointercancel', onPointerCancel, { once: true });
  }

  function onPointerMove(event) {
    if (!drag) return;
    const dy = event.clientY - drag.startY;
    const dx = event.clientX - drag.startX;
    drag.hTarget = drag.hFrom + Math.round(dy / SCALE); // 向下为坐标增大
    drag.vTarget = drag.vFrom + Math.round(dx / SCALE); // 向右为坐标增大
    drag.moved = drag.hTarget !== drag.hFrom || drag.vTarget !== drag.vFrom;
    dragHint.textContent =
      `拖拽中：横线 ${drag.hFrom} → ${drag.hTarget}，竖线 ${drag.vFrom} → ${drag.vTarget}` +
      (drag.moved ? '' : '（未离开原位，松手将记为停在原位的通知）');
  }

  function finishDrag(send) {
    if (!drag) return;
    const { r, c, hTarget, vTarget, cell, pointerId } = drag;
    cell.classList.remove('dragging');
    cell.removeEventListener('pointermove', onPointerMove);
    if (cell.hasPointerCapture(pointerId)) cell.releasePointerCapture(pointerId);
    if (send) {
      const result = app.sendNotification(r, hTarget, c, vTarget);
      flashAffected(result.plan);
      renderStats();
      renderLog();
      dragHint.textContent = result.plan.noop
        ? '停在原位的通知：交叉点标签零改写。'
        : `通知已发送：${result.writes} 个交叉点标签同步更新（上限 2n−1 = ${2 * app.model.n - 1}）。`;
    } else {
      dragHint.textContent = '拖拽已取消，未发送通知。';
    }
    drag = null;
  }

  function onPointerUp() {
    finishDrag(true);
  }

  function onPointerCancel() {
    finishDrag(false);
  }

  bindDrag();
  renderStats();
})();
