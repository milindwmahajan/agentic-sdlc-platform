export function stableJson(value: unknown): string {
  if (Array.isArray(value)) return '[' + value.map(stableJson).join(',') + ']';
  if (value && typeof value === 'object') {
    const obj = value as Record<string, unknown>;
    return (
      '{' +
      Object.keys(obj)
        .sort()
        .filter(k => obj[k] !== undefined)
        .map(k => JSON.stringify(k) + ':' + stableJson(obj[k]))
        .join(',') +
      '}'
    );
  }
  return JSON.stringify(value);
}
