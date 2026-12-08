/* 32 件合成产品元数据；配色与 assets/img/pNN-w{96,384}.svg 一致。
   仅用于本地前端功能与性能核验，全部为合成输入。 */
(function () {
  'use strict';
  var COLORS = [
    '#e63946', '#f4a261', '#e9c46a', '#8ab17d', '#2a9d8f', '#219ebc',
    '#1d70b8', '#3a5a9e', '#5e60ce', '#7b2cbf', '#9d4edd', '#c9184a',
    '#ff6d00', '#fb8500', '#ffb703', '#80b918', '#52b788', '#06d6a0',
    '#118ab2', '#0077b6', '#03045e', '#3a0ca3', '#7209b7', '#b5179e',
    '#f72585', '#ff4d6d', '#c1121f', '#7f5539', '#6c757d', '#343a40',
    '#006d77', '#e76f51'
  ];
  window.PRODUCTS = COLORS.map(function (color, i) {
    var index = i + 1;
    var id = 'p' + (index < 10 ? '0' + index : String(index));
    return { id: id, index: index, name: '示例产品 ' + (index < 10 ? '0' + index : String(index)), color: color };
  });
})();
