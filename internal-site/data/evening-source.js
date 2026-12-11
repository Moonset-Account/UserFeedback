// 内网资料：晚刊源稿 reader.ts（题面原样，前两个空行使 foldInside 落在第 3 行）。
export const eveningSource = `

function foldInside(end: number) {
 let a = 1;
 while (performance.now() < end) a = (a * 33 + 11) % 71023;
 return a;
}
`;
