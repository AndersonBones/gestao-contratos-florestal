// Indicador da suíte de atualização das bases no rodapé do menu — em QUALQUER
// tela, para o usuário ter certeza do que está acontecendo (pedido de
// 08/12/2026: "o usuário precisa ter certeza que está sendo atualizado, de
// forma visual"):
//   • rodando: ponto azul pulsando + a base e o passo ("ZCP015 · Gravando no
//     banco · 2 min");
//   • na fila: o pedido esperando a máquina da suíte;
//   • parado: como terminou a última (verde/âmbar/vermelho) e a que horas.
// Ao terminar, um aviso com o resultado. Consulta /suite/status (só lê a pasta
// da suíte na rede): de 5 em 5 s enquanto roda, de minuto em minuto parado.
import { api } from '../api.js';
import { nivel } from '../auth.js';
import { esc } from './formatar.js';

const RODANDO_MS = 5000;
const PARADO_MS = 60000;
const _NOMES = { SGF: 'SGF', ZSD033N: 'ZSD033N', ZCP015: 'ZCP015' };

let _timer = null;
let _toast = () => {};
let _rodandoVisto = null;      // inicio da execução que estava rodando na última consulta
let _desvioRelogio = 0;        // relógio do servidor − relógio daqui (o tempo decorrido vem do servidor)

function _hhmm(iso) {
  const d = new Date(iso);
  return isNaN(d) ? '' : d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
}

function _diaHora(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return '';
  const hoje = new Date();
  const mesmoDia = d.toDateString() === hoje.toDateString();
  return mesmoDia ? `hoje às ${_hhmm(iso)}`
    : `${d.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' })} às ${_hhmm(iso)}`;
}

function _decorrido(iso) {
  const ini = Date.parse(iso);
  if (isNaN(ini)) return '';
  const s = Math.max(0, Math.round((Date.now() + _desvioRelogio - ini) / 1000));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min`;
}

function _desenhar(el, st) {
  el.classList.remove('rodando');
  if (st.rodando) {
    const r = st.rodando;
    const atual = (r.etapas || []).find(e => e.situacao === 'rodando');
    const feitas = (r.etapas || []).filter(e => e.fim).length;
    const total = (r.etapas || []).length;
    el.classList.add('rodando');
    el.innerHTML = `
      <div class="suite-linha1"><span class="status-dot run"></span><b>Atualizando bases</b>
        ${total > 1 ? `<span style="color:var(--text3)">${feitas + 1}/${total}</span>` : ''}</div>
      <div class="suite-linha2">${atual
        ? `${esc(_NOMES[atual.etapa] || atual.etapa)} · ${esc(atual.fase || 'rodando')} · ${_decorrido(atual.inicio)}`
        : `desde ${_hhmm(r.inicio)}`}</div>`;
    el.title = `Rodando em ${r.maquina || 'na máquina da suíte'} desde ${_hhmm(r.inicio)} — clique para acompanhar`;
  } else if (st.pedido) {
    el.innerHTML = `
      <div class="suite-linha1"><span class="status-dot run"></span><b>Atualização pedida</b></div>
      <div class="suite-linha2">${esc((st.pedido.etapas || []).join(', '))} · ${st.pedido.iniciado_em
        ? 'começando' : 'aguardando a máquina da suíte'}</div>`;
    el.title = 'Clique para acompanhar';
  } else if (st.ultima) {
    const u = st.ultima;
    const sit = u.situacao;
    const [cls, txt] = sit === 'ok' ? ['ok', 'Bases atualizadas']
      : sit === 'parcial' ? ['warn', 'Atualização parcial']
      : ['fail', sit === 'interrompida' ? 'Atualização interrompida' : 'Atualização com erro'];
    el.innerHTML = `
      <div class="suite-linha1"><span class="status-dot ${cls}"></span><b>${txt}</b></div>
      <div class="suite-linha2">${esc((u.etapas || []).map(e => e.etapa).join(', '))} · ${_diaHora(u.fim && u.fim !== '—' ? u.fim : u.inicio)}</div>`;
    el.title = (u.etapas || []).map(e => `${e.etapa}: ${e.resumo || e.situacao}`).join('\n')
      + '\n\nClique para abrir o painel';
  } else {
    el.style.display = 'none';
    return;
  }
  el.style.display = 'block';
}

// Fim de uma execução que este app viu rodando: aviso com o resultado.
function _avisarFim(st, toast) {
  const u = st.ultima;
  if (!u || u.inicio !== _rodandoVisto) return;
  const partes = (u.etapas || []).map(e => {
    if (e.situacao === 'ok') {
      const novas = e.inseridas != null ? ` (${e.inseridas} novas, ${e.atualizadas ?? 0} atualizadas)` : '';
      return `${e.etapa} ok${novas}`;
    }
    return `${e.etapa}: ${e.situacao === 'parcial' ? 'parcial' : 'erro'}`;
  });
  const tipo = u.situacao === 'ok' ? 'success' : 'error';
  toast(`Atualização das bases terminou — ${partes.join(' · ')}.${u.situacao === 'ok'
    ? '' : ' Veja o motivo no painel.'}`, tipo);
  // A faixa "Dados novos disponíveis" vem quando os dados chegam de fato a
  // esta máquina (a cópia local traz o que a suíte gravou em até ~20 s — ver
  // app.js::_iniciarPollSync); avisar aqui faria a pessoa atualizar cedo demais.
}

async function _consultar(el) {
  let st;
  try {
    st = await api.suite.status();
  } catch {
    st = null;                         // falha na consulta: não incomoda, tenta depois
  }
  if (st && st.disponivel) {
    if (st.agora) _desvioRelogio = Date.parse(st.agora) - Date.now() || 0;
    if (!st.rodando && _rodandoVisto) _avisarFim(st, _toast);
    _rodandoVisto = st.rodando ? st.rodando.inicio : null;
    _desenhar(el, st);
  } else if (st && !st.disponivel) {
    el.style.display = 'none';
  }
  const ocupado = st && (st.rodando || st.pedido);
  _timer = setTimeout(() => _consultar(el), ocupado ? RODANDO_MS : PARADO_MS);
}

// Chamada pelo app.js ao entrar. `navigate`/`toast` vêm de lá (evita import
// circular com app.js).
export function iniciarIndicadorSuite({ navigate, toast }) {
  _iniciarOperacoes();
  const el = document.getElementById('suite-status');
  if (!el || _timer) return;
  if (nivel('dados') === 'NENHUM') return;   // sem acesso à Base de Dados: nada a mostrar
  _toast = toast;
  el.onclick = () => navigate('atualizacao-bases');
  _consultar(el);
}

// O painel acabou de mandar rodar: consulta já, sem esperar o minuto.
export function cutucarIndicadorSuite() {
  const el = document.getElementById('suite-status');
  if (!el || !_timer) return;
  clearTimeout(_timer);
  _timer = setTimeout(() => _consultar(el), 1500);
}

// ── Operações desta máquina (fila de gravação) ──────────────────────────────
// Importar/remover uma base roda em segundo plano, uma gravação por vez em
// todas as máquinas (core/services/operacoes.py). O api.js avisa a cada
// consulta (evento biomassa:operacao); aqui vira um bloco no rodapé do menu:
//   • na fila (âmbar pulsando): quem está gravando e por isso esta espera;
//   • rodando (azul pulsando): a base e há quanto tempo;
//   • terminou: verde/vermelho por alguns segundos, depois some.
const _ops = new Map();
const _ACAO = { importar: ['Importando', 'importada', 'importar'], remover: ['Removendo dados da', 'dados removidos', 'remover dados da'] };

function _desenharOps() {
  const el = document.getElementById('operacao-status');
  if (!el) return;
  const lista = [..._ops.values()];
  const viva = lista.find(o => o.situacao === 'rodando') || lista.find(o => o.situacao === 'na_fila');
  const ultima = viva || lista[lista.length - 1];
  el.classList.remove('rodando', 'fila');
  if (!ultima) { el.style.display = 'none'; return; }
  const [fazendo, feito, fazer] = _ACAO[ultima.acao] || [ultima.acao, 'concluída', ultima.acao];
  const fila = lista.filter(o => o.situacao === 'na_fila').length;
  let l1, l2, ponto;
  if (ultima.situacao === 'rodando') {
    el.classList.add('rodando');
    ponto = 'run'; l1 = `${fazendo} ${esc(ultima.base)}`;
    l2 = `há ${_decorrido(ultima.inicio)}${fila ? ` · mais ${fila} na fila` : ''} · pode usar o app enquanto isso`;
  } else if (ultima.situacao === 'na_fila') {
    el.classList.add('fila');
    ponto = 'fila'; l1 = `Na fila: ${fazer} ${esc(ultima.base)}`;
    l2 = `esperando ${esc(ultima.esperando || 'a vez')}`;
  } else if (ultima.situacao === 'ok') {
    ponto = 'ok'; l1 = `${esc(ultima.base)}: ${feito}`; l2 = `às ${_hhmm(ultima.fim)}`;
  } else {
    ponto = 'fail'; l1 = `Falha ao ${fazer} ${esc(ultima.base)}`; l2 = esc((ultima.erro || '').slice(0, 90));
  }
  el.innerHTML = `<div class="suite-linha1"><span class="status-dot ${ponto}"></span><b>${l1}</b></div>
    <div class="suite-linha2">${l2}</div>`;
  el.title = ultima.erro || '';
  el.style.display = 'block';
}

function _iniciarOperacoes() {
  if (_iniciarOperacoes.feito) return;
  _iniciarOperacoes.feito = true;
  window.addEventListener('biomassa:operacao', (ev) => {
    const op = ev.detail;
    if (!op || !op.id) return;
    _ops.set(op.id, op);
    if (op.situacao === 'ok' || op.situacao === 'erro') {
      // Terminada: fica à vista um pouco (erro, mais) e sai.
      setTimeout(() => { if (_ops.get(op.id)?.situacao === op.situacao) { _ops.delete(op.id); _desenharOps(); } },
                 op.situacao === 'erro' ? 30000 : 10000);
    }
    _desenharOps();
  });
  // O tempo decorrido anda mesmo entre as consultas.
  setInterval(() => { if ([..._ops.values()].some(o => o.situacao === 'rodando')) _desenharOps(); }, 5000);
}

