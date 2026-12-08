// 所有金额一律以最小整数单位（练习币分）内部记账，杜绝浮点误差。
// 1 练习币 = 100 分。

/** 把练习币（number/string）转成最小整数单位 */
export function c(value) {
  if (typeof value === 'string') {
    const [whole, frac = ''] = value.split('.');
    return Math.round(Number(whole) * 100 + Number((frac + '00').slice(0, 2)) * (whole.startsWith('-') ? -1 : 1));
  }
  return Math.round(value * 100);
}

/** 最小整数单位 -> 两位小数练习币字符串 */
export function fmt(minor) {
  const sign = minor < 0 ? '-' : '';
  const abs = Math.abs(minor);
  return `${sign}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, '0')}`;
}

export function add(...xs) {
  return xs.reduce((a, b) => a + b, 0);
}

/** 按比例分摊（units/totalUnits * amount），最后一笔兜底，保证分毫不差 */
export function allocateByUnits(amount, weights) {
  const totalWeight = weights.reduce((a, b) => a + b, 0);
  if (totalWeight === 0) return weights.map(() => 0);
  const out = [];
  let allocated = 0;
  weights.forEach((w, i) => {
    if (i === weights.length - 1) {
      out.push(amount - allocated);
    } else {
      const part = Math.floor((amount * w) / totalWeight);
      out.push(part);
      allocated += part;
    }
  });
  return out;
}
