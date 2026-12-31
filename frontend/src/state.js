// Utilitário de persistência de estado por tela via sessionStorage.
// Módulo sem dependências para evitar ciclos de importação.
export const screenState = {
  get(key, def) {
    try { const v = sessionStorage.getItem(key); return v !== null ? JSON.parse(v) : def; } catch { return def; }
  },
  set(key, val) {
    try { sessionStorage.setItem(key, JSON.stringify(val)); } catch {}
  },
};
