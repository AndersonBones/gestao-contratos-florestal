// "De quando é este número?" — a data da última importação de cada base que a
// tela usa, ao lado do título (pedido de 08/12/2026: o usuário precisa ter
// certeza de que os dados estão atualizados). Vem de /operacoes/bases (os
// históricos de importação). Base parada há mais de 2 dias fica em âmbar.
import { api } from '../api.js';
import { esc } from './formatar.js';

const VELHA_MS = 2 * 24 * 3600 * 1000;

function _quando(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return '—';
  const hoje = new Date();
  const ontem = new Date(hoje); ontem.setDate(hoje.getDate() - 1);
  const hora = d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
  if (d.toDateString() === hoje.toDateString()) return `hoje ${hora}`;
  if (d.toDateString() === ontem.toDateString()) return `ontem ${hora}`;
  return `${d.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' })} ${hora}`;
}

// Preenche o elemento `id` com "Dados: ZCP015 hoje 22:45 · ZSD033N ontem 18:00".
// Com { portal: true }, acrescenta quando este app atualizou o Portal de Campo
// (botão ou automático depois de importar uma base — 12/12/2026).
// Falhar aqui não atrapalha a tela: o elemento só fica vazio.
export async function mostrarFrescor(id, bases, { portal = false } = {}) {
  const el = document.getElementById(id);
  if (!el) return;
  try {
    const r = await api.operacoes.bases();
    const partes = bases.map(b => {
      const iso = r.bases?.[b];
      if (!iso) return `<span title="Nunca importada">${esc(b)} —</span>`;
      const velha = Date.now() - new Date(iso).getTime() > VELHA_MS;
      return `<span style="${velha ? 'color:var(--amber);font-weight:600' : ''}"
        title="Última importação de ${esc(b)}: ${new Date(iso).toLocaleString('pt-BR')}${velha ? ' — há mais de 2 dias' : ''}">${esc(b)} ${_quando(iso)}</span>`;
    });
    const p = portal && r.portal;
    if (p?.em) {
      partes.push(`<span style="${p.ok ? '' : 'color:var(--red);font-weight:600'}"
        title="${esc(p.texto || '')}">Portal ${p.ok ? '' : 'não atualizado '}${_quando(p.em)}</span>`);
    }
    el.innerHTML = `<span style="color:var(--text3)">Dados:</span> ${partes.join(' · ')}`;
  } catch {
    el.innerHTML = '';
  }
}
