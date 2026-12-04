// Frontend configuration.
// apiBase empty  -> MOCK mode (canned answers from the practice set, no backend needed)
// apiBase set    -> LIVE mode, calls POST {apiBase}/ask
// You can also override at runtime with a URL parameter: index.html?api=http://localhost:8000
window.APP_CONFIG = {
  apiBase: "",
  requestTimeoutMs: 60000,
};
