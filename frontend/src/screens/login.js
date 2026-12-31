import { api } from '../api.js';
import { setAuth } from '../auth.js';

function _shell(innerHtml) {
  const root = document.getElementById('app');
  root.innerHTML = `
    <div style="display:flex;align-items:center;justify-content:center;height:100vh;background:var(--bg)">
      <div class="card" style="width:360px;padding:28px">
        <h2 style="margin:0 0 4px;font-size:18px">Biomassa</h2>
        <p style="margin:0 0 20px;font-size:12px;color:var(--text2)">Gestão de Custos de Entrada</p>
        ${innerHtml}
      </div>
    </div>`;
}

// Tela inicial: escolher entre continuar sem login (somente leitura, exceto
// Administração) ou fazer login (acesso conforme definido pelo admin).
export function renderLogin(onSuccess) {
  _shell(`
    <p style="margin:0 0 16px;font-size:13px;color:var(--text2)">
      Você pode ver as telas sem fazer login (somente leitura), ou entrar com
      seu e-mail e senha pra ter o acesso definido pelo administrador.
    </p>
    <button class="btn btn-primary" id="btn-ir-login" style="width:100%;margin-bottom:8px">Fazer login</button>
    <button class="btn" id="btn-somente-leitura" style="width:100%">Continuar sem login (somente leitura)</button>
  `);

  document.getElementById('btn-ir-login').onclick = () => _renderForm(onSuccess);
  document.getElementById('btn-somente-leitura').onclick = () => {
    setAuth({ anonimo: true });
    onSuccess();
  };
}

function _renderForm(onSuccess) {
  _shell(`
    <div class="form-group">
      <label class="form-label">E-mail</label>
      <input type="email" id="login-email" placeholder="seu.email@empresa.com" autocomplete="username" />
    </div>
    <div class="form-group">
      <label class="form-label">Senha</label>
      <input type="password" id="login-senha" autocomplete="current-password" />
    </div>
    <label style="display:flex;align-items:center;gap:6px;font-size:13px;margin-bottom:12px;color:var(--text2)">
      <input type="checkbox" id="login-lembrar" />
      Lembrar de mim nesta máquina
    </label>
    <div id="login-erro" style="color:var(--red);font-size:12px;margin-bottom:10px;display:none"></div>
    <button class="btn btn-primary" id="login-btn" style="width:100%;margin-bottom:8px">Entrar</button>
    <button class="btn" id="btn-voltar" style="width:100%">← Voltar</button>
  `);

  const email = document.getElementById('login-email');
  const senha = document.getElementById('login-senha');
  const erro  = document.getElementById('login-erro');
  const btn   = document.getElementById('login-btn');

  const tentar = async () => {
    erro.style.display = 'none';
    if (!email.value.trim() || !senha.value) {
      erro.textContent = 'Preencha e-mail e senha.';
      erro.style.display = 'block';
      return;
    }
    btn.disabled = true; btn.textContent = 'Entrando...';
    try {
      const lembrar = document.getElementById('login-lembrar').checked;
      const data = await api.auth.login(email.value.trim(), senha.value);
      setAuth(data, { lembrar });
      onSuccess();
    } catch (e) {
      erro.textContent = e.message || 'E-mail ou senha inválidos.';
      erro.style.display = 'block';
      btn.disabled = false; btn.textContent = 'Entrar';
    }
  };

  btn.onclick = tentar;
  document.getElementById('btn-voltar').onclick = () => renderLogin(onSuccess);
  [email, senha].forEach(el => el.addEventListener('keydown', e => { if (e.key === 'Enter') tentar(); }));
  email.focus();
}
