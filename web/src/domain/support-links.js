export function normalizeSupportUrl(value) {
  if (typeof value !== 'string' || !/^https?:\/\//i.test(value.trim())) return '';
  try {
    const url = new URL(value.trim());
    return ['http:','https:'].includes(url.protocol) && url.hostname ? url.href : '';
  } catch {
    return '';
  }
}
