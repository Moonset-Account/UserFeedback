/**
 * 图层渲染：把已通过汇合身份校验的坐标信封与注名信封绘制到 SVG。
 * 调用方保证只有 READY（两份内容同图版同修订）时才会调用这里，
 * 因此图层首次可见时不可能出现跨图版 / 跨修订的半成品。
 */

const SVG_NS = 'http://www.w3.org/2000/svg';

function svgElement(tag, attrs = {}, children = []) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined) node.setAttribute(key, String(value));
  }
  for (const child of [].concat(children)) {
    if (child != null) node.appendChild(child);
  }
  return node;
}

function pointsToString(points) {
  return points.map((p) => `${p[0]},${p[1]}`).join(' ');
}

function addTitle(node, text) {
  if (!text) return;
  const title = svgElement('title');
  title.textContent = text;
  node.appendChild(title);
}

function renderFeature(feature, color) {
  if (feature.kind === 'polygon') {
    const node = svgElement('polygon', {
      points: pointsToString(feature.points),
      class: 'feat-polygon',
      fill: color,
      'fill-opacity': 0.12,
      stroke: color,
      'stroke-width': 2,
      'stroke-linejoin': 'round',
    });
    addTitle(node, `${feature.id} ${feature.name ?? ''}`.trim());
    return node;
  }

  if (feature.kind === 'polyline') {
    const node = svgElement('polyline', {
      points: pointsToString(feature.points),
      class: 'feat-line',
      fill: 'none',
      stroke: color,
      'stroke-width': 2.6,
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'stroke-dasharray': feature.dashed ? '9 7' : null,
    });
    addTitle(node, `${feature.id} ${feature.name ?? ''}`.trim());
    return node;
  }

  // point / marker
  const group = svgElement('g', {
    class: `feat-point marker-${feature.marker ?? 'dot'}`,
    transform: `translate(${feature.x} ${feature.y})`,
  });
  if (feature.marker === 'triangle') {
    group.appendChild(svgElement('polygon', {
      points: '0,-8 7,6 -7,6',
      class: 'feat-marker',
      fill: '#0b1f33',
      stroke: color,
      'stroke-width': 2,
    }));
  } else if (feature.marker === 'station') {
    group.appendChild(svgElement('circle', { r: 7.5, class: 'feat-halo', fill: color, 'fill-opacity': 0.25 }));
    group.appendChild(svgElement('circle', { r: 4, class: 'feat-core', fill: '#0b1f33', stroke: color, 'stroke-width': 2.4 }));
  } else if (feature.marker === 'gauge') {
    group.appendChild(svgElement('rect', { x: -5, y: -5, width: 10, height: 10, class: 'feat-marker', fill: '#0b1f33', stroke: color, 'stroke-width': 2, transform: 'rotate(45)' }));
  } else if (feature.marker === 'plot') {
    group.appendChild(svgElement('rect', { x: -6, y: -6, width: 12, height: 12, class: 'feat-marker', fill: color, 'fill-opacity': 0.22, stroke: color, 'stroke-width': 2 }));
    group.appendChild(svgElement('circle', { r: 2.2, fill: color }));
  } else {
    group.appendChild(svgElement('circle', { r: 6, class: 'feat-halo', fill: color, 'fill-opacity': 0.25 }));
    group.appendChild(svgElement('circle', { r: 3.4, class: 'feat-core', fill: '#0b1f33', stroke: color, 'stroke-width': 2 }));
  }
  addTitle(group, `${feature.id} ${feature.name ?? ''}`.trim());
  return group;
}

/** 渲染坐标层（蓝图几何）。 */
export function renderCoordinateLayer(layerGroup, coordinatesEnvelope, plate) {
  layerGroup.replaceChildren();
  const fragment = document.createDocumentFragment();
  for (const feature of coordinatesEnvelope.features ?? []) {
    fragment.appendChild(renderFeature(feature, plate.color));
  }
  layerGroup.appendChild(fragment);
  layerGroup.dataset.plateId = coordinatesEnvelope.plateId;
  layerGroup.dataset.revision = coordinatesEnvelope.revision;
  layerGroup.dataset.featureCount = String((coordinatesEnvelope.features ?? []).length);
}

/** 渲染注名层（文字 + 引线 + 锚点）。 */
export function renderLabelLayer(layerGroup, annotationsEnvelope, plate) {
  layerGroup.replaceChildren();
  const fragment = document.createDocumentFragment();

  for (const label of annotationsEnvelope.labels ?? []) {
    const textX = label.x + (label.dx ?? 0);
    const textY = label.y + (label.dy ?? 0);
    const anchor = svgElement('g', { class: 'map-label', 'data-label-id': label.id, 'data-ref': label.ref ?? '' });

    if ((label.dx ?? 0) !== 0 || (label.dy ?? 0) !== 0) {
      anchor.appendChild(svgElement('line', {
        class: 'label-leader',
        x1: label.x, y1: label.y, x2: textX, y2: textY - 4,
      }));
    }
    anchor.appendChild(svgElement('circle', {
      class: 'label-anchor',
      cx: label.x, cy: label.y, r: 2.6,
    }));

    const text = svgElement('text', {
      class: 'label-text',
      x: textX,
      y: textY,
      'text-anchor': label.textAnchor ?? (label.dx > 0 ? 'start' : label.dx < 0 ? 'end' : 'middle'),
    });
    text.textContent = label.text;
    anchor.appendChild(text);
    addTitle(anchor, `${label.id} → ${label.ref ?? '-'}`);
    fragment.appendChild(anchor);
  }

  layerGroup.appendChild(fragment);
  layerGroup.dataset.plateId = annotationsEnvelope.plateId;
  layerGroup.dataset.revision = annotationsEnvelope.revision;
  layerGroup.dataset.labelCount = String((annotationsEnvelope.labels ?? []).length);
}

/** 一次性把汇合成功的完整束提交到舞台。 */
export function renderBundle({ coordinateLayer, labelLayer }, bundle, plate) {
  renderCoordinateLayer(coordinateLayer, bundle.coordinates, plate);
  renderLabelLayer(labelLayer, bundle.annotations, plate);
}

/** 清空两层（错误 / 复位时确保舞台上不留旧图内容）。 */
export function clearLayers(coordinateLayer, labelLayer) {
  coordinateLayer.replaceChildren();
  labelLayer.replaceChildren();
  delete coordinateLayer.dataset.plateId;
  delete labelLayer.dataset.plateId;
}
