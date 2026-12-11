// 内网资料：晨刊源稿 reader.ts（题面原样，前八个空行使 paintInside 落在第 9 行）。
// 下面模板字符串以 8 个换行开头：split('\n') 后函数声明恰在第 9 个元素（1 基第 9 行）。
export const morningSource = `







function paintInside(end: number) {
 let a = 1;
 while (performance.now() < end) a = (a * 33 + 11) % 71023;
 return a;
}
`;
