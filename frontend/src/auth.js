// Estado de autenticação do usuário logado. Por padrão fica em
// sessionStorage: expira ao fechar o processo/janela — reduz o risco de um
// token esquecido numa máquina compartilhada. Com "Lembrar de mim" marcado
// no login, passa a localStorage, que sobrevive a reaberturas do app.
const KEY = 'biomassa:auth';

export function getAuth() {
  try {
    const raw = localStorage.getItem(KEY) ?? sessionStorage.getItem(KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function getToken() {
  return getAuth()?.token || null;
}

// Sem `lembrar` informado, é um refresh de dados já autenticados (ver
// app.js::_iniciarApp) — mantém na storage onde já estava, sem promover nem
// "esquecer" a escolha original do usuário.
export function setAuth(data, { lembrar } = {}) {
  const raw = JSON.stringify(data);
  if (lembrar === undefined) {
    if (localStorage.getItem(KEY) !== null) {
      localStorage.setItem(KEY, raw);
    } else {
      sessionStorage.setItem(KEY, raw);
    }
    return;
  }
  if (lembrar) {
    localStorage.setItem(KEY, raw);
    sessionStorage.removeItem(KEY);
  } else {
    sessionStorage.setItem(KEY, raw);
    localStorage.removeItem(KEY);
  }
}

export function clearAuth() {
  localStorage.removeItem(KEY);
  sessionStorage.removeItem(KEY);
}

export function isAnonimo() {
  return getAuth()?.anonimo === true;
}

// Nível de acesso numa seção — 'EDICAO' se superusuário; no modo "somente
// leitura" (sem login), VISUALIZACAO em toda seção exceto administracao
// (lista de usuários não fica visível sem login); senão o nível gravado no
// PerfilUsuario (ou 'NENHUM' se não houver auth nenhuma).
export function nivel(secao) {
  const auth = getAuth();
  if (!auth) return 'NENHUM';
  if (auth.anonimo) return secao === 'administracao' ? 'NENHUM' : 'VISUALIZACAO';
  if (auth.is_superuser) return 'EDICAO';
  return auth.acesso?.[secao] || 'NENHUM';
}
