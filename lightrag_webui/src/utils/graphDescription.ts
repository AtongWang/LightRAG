export function formatGraphDescription(value: string): string {
  return value.replace(/project:[0-9a-f]{32}:/g, '').replace(/<SEP>/g, '\n')
}
