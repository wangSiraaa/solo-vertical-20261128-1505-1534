// 极简 CSV：fixtures 均为无引号、无转义的规整表格；行尾空列也要保留
export function parseCsv(text) {
  const lines = text.trim().split(/\r?\n/);
  const headers = lines.shift().split(',');
  return lines.map((line) => {
    const cells = line.split(',');
    const row = {};
    headers.forEach((h, i) => {
      row[h] = i < cells.length ? cells[i] : '';
    });
    return row;
  });
}

// 数字列空字符串 → undefined，其余转 Number
export function num(row, key) {
  const v = row[key];
  if (v === undefined || v === '') return undefined;
  return Number(v);
}
