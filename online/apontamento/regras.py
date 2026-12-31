"""
Regras que mandam o apontamento para aprovação (pedido do usuário em
10/12/2026). O Administrador liga, desliga e ajusta os números na tela
Regras de aprovação (Aprovações → Regras); o que ele não mexeu vale como no
catálogo abaixo (ligada, valor padrão).

As duas primeiras são fixas (sempre valem): são a razão de existir a
aprovação — o talhão em que a carga conta.

Efeito da decisão: aprovado, a carga conta no talhão apontado; reprovado,
continua valendo o talhão do SGF (para carga do SGF apontada no próprio
talhão do SGF a decisão fica só como registro) e a nota fora do SGF não
entra em talhão nenhum (o desktop só soma CONFIRMADO/APROVADO).
"""
from __future__ import annotations

from dataclasses import dataclass

from django.utils import timezone


@dataclass(frozen=True)
class Regra:
    codigo: str
    titulo: str
    descricao: str
    unidade: str = ""          # do valor; vazio = regra sem número
    padrao: float | None = None
    minimo: float | None = None
    maximo: float | None = None
    fixa: bool = False


CATALOGO = [
    Regra("TALHAO_DIFERENTE", "Talhão diferente do SGF",
          "O operador apontou um talhão diferente do que está no SGF (com o motivo). "
          "Aprovado, a carga passa a contar no talhão apontado.", fixa=True),
    Regra("TALHAO_BLOQUEADO", "Talhão do SGF já bloqueado",
          "A carga é do talhão do SGF, mas ele já chegou ao limite de transporte.", fixa=True),
    Regra("ACIMA_SALDO", "Carga acima do saldo do talhão",
          "O volume da nota passa do saldo do talhão escolhido até o bloqueio. "
          "Desligada, o portal recusa o apontamento. Talhão já bloqueado continua recusado."),
    Regra("NOTA_FORA_SGF", "Nota fora do SGF",
          "Carga lançada pela chave do DANFE, sem carga no SGF. Desligada, é confirmada direto. "
          "Reprovada, a nota não entra em nenhum talhão."),
    Regra("VOLUME_SGF_NF", "Volume do SGF diferente da nota",
          "A quantidade da carga no SGF e a da nota diferem mais que o limite (em % do SGF), "
          "comparadas na unidade do material: toneladas ou m³, antes de qualquer conversão.",
          unidade="%", padrao=10.0, minimo=1.0, maximo=500.0),
    Regra("PLACA_REPETIDA", "Placa repetida em pouco tempo",
          "A mesma placa já foi apontada em outra carga há menos que o limite: "
          "o caminhão não teria dado a volta.",
          unidade="horas", padrao=3.0, minimo=0.5, maximo=48.0),
]
POR_CODIGO = {r.codigo: r for r in CATALOGO}


def _salvas():
    from .models import RegraAprovacao
    return {r.codigo: r for r in RegraAprovacao.objects.select_related("alterado_por")}


def vigentes():
    """{codigo: valor} das regras ligadas (valor None = regra sem número)."""
    salvas, out = _salvas(), {}
    for r in CATALOGO:
        s = salvas.get(r.codigo)
        if r.fixa or s is None:
            out[r.codigo] = r.padrao
        elif s.ativa:
            out[r.codigo] = s.valor if s.valor is not None else r.padrao
    return out


def linhas():
    """Para a tela: cada regra do catálogo com o estado atual."""
    salvas, out = _salvas(), []
    for r in CATALOGO:
        s = salvas.get(r.codigo)
        out.append({
            "regra": r,
            "ativa": True if (r.fixa or s is None) else s.ativa,
            "valor": (s.valor if s is not None and s.valor is not None else r.padrao),
            "alterado_por": s.alterado_por if s is not None else None,
            "alterado_em": s.alterado_em if s is not None else None,
        })
    return out


def _ler_valor(r, texto):
    texto = (texto or "").strip().replace(",", ".")
    try:
        v = float(texto)
    except ValueError:
        raise ValueError(f"{r.titulo}: informe um número.") from None
    if not (r.minimo <= v <= r.maximo):
        def br(x):
            return f"{x:g}".replace(".", ",")
        raise ValueError(f"{r.titulo}: use um valor entre {br(r.minimo)} e {br(r.maximo)} {r.unidade}.")
    return v


def salvar(usuario, dados):
    """Grava o formulário da tela. Confere tudo antes de gravar; só toca nas
    regras que mudaram (o "alterado por" fica de quem mudou de fato)."""
    from .models import RegraAprovacao
    atuais = {l["regra"].codigo: l for l in linhas()}
    novas = {}
    for r in CATALOGO:
        if r.fixa:
            continue
        ativa = dados.get(f"ativa_{r.codigo}") == "1"
        valor = _ler_valor(r, dados.get(f"valor_{r.codigo}")) if r.unidade else None
        a = atuais[r.codigo]
        if ativa != a["ativa"] or (r.unidade and valor != a["valor"]):
            novas[r.codigo] = (ativa, valor)
    agora = timezone.now()
    for codigo, (ativa, valor) in novas.items():
        RegraAprovacao.objects.update_or_create(codigo=codigo, defaults={
            "ativa": ativa, "valor": valor, "alterado_por": usuario, "alterado_em": agora})
    return [POR_CODIGO[c].titulo for c in novas]
