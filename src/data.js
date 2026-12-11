// 合成字幕数据：全部为本地构造的中文样例，不读取任何外部资源或凭据。
// 两条轨时间区间重叠，但行数不同（短句单行 = 24px，长句两行 = 48px）。
export const TRACKS = {
  theatrical: {
    version: 'theatrical',
    label: '院线版',
    cues: [
      { id: 't-c1', start: 1.0, end: 3.0, text: '开场第一句（院线短句）' },
      { id: 't-c2', start: 3.0, end: 5.0, text: '中段独白，节奏更紧。' },
      { id: 't-c3', start: 5.0, end: 7.0, text: '尾声：灯亮之前的最后一句。' }
    ]
  },
  director: {
    version: 'director',
    label: '导演版',
    cues: [
      {
        id: 'd-c1',
        start: 1.0,
        end: 3.0,
        // 两行：公开版面 48px（每行 line-height 24px）
        text: '开场第一句（导演加长）\n附带导演注释，拆成两行'
      },
      {
        id: 'd-c2',
        start: 3.0,
        end: 5.0,
        text: '中段独白保留完整段落，\n第二行解释镜头停顿的用意。'
      },
      {
        id: 'd-c3',
        start: 5.0,
        end: 7.0,
        text: '尾声：灯亮之前，\n导演版多出的留白台词。'
      }
    ]
  }
};

export const DURATION = 8.0;
