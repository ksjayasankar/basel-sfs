/** v1 `fmtTime`: whole milliseconds under one second, else seconds with one decimal. */
export const fmtTime = (ms: number): string => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);
