// 三类共享底图资源：主文档与后台工作线程请求的是同样的地址
export const RESOURCE_KINDS = [
  { id: 'basemap', label: '底图', file: 'assets/basemap.svg' },
  { id: 'legend', label: '图例', file: 'assets/legend.svg' },
  { id: 'ruler', label: '标尺', file: 'assets/ruler.svg' },
];

export const KIND_IDS = RESOURCE_KINDS.map((k) => k.id);
