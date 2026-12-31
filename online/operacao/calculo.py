"""
Totais de uma lista de talhões — a mesma conta da tela do desktop
(frontend/src/screens/colheita.js::_somar). Os números de cada talhão já
chegam calculados pela ponte; aqui só se soma o que o usuário pode ver.
"""

SOMAVEIS = (
    "area_ha", "volume_m3", "colhido_m3", "arrastado_m3", "estoque_m3", "transportado_m3",
    "sgf_m3", "faturado_entregue_m3", "faturado_fs_recebido_m3", "faturado_externo_medido_m3",
    "entregue_m3", "entregue_zcp015_m3", "medido_cliente_m3", "complementar_m3",
    "diferenca_medicao_m3", "em_transito_m3", "em_transito_fs_m3", "em_transito_cliente_m3",
    "notas_em_transito_fs", "notas_em_transito_cliente", "notas_complementares", "notas_sem_fator",
)

# Filtro de destino do dashboard (12/12/2026): FS = notas para filial da FS
# (entrada na ZCP015); EXTERNO = cliente externo (medição do cliente, ticket ou
# complementar). O retrato já traz cada talhão com as duas partes separadas.
DESTINOS = (("FS", "FS"), ("EXTERNO", "Cliente externo"))
_ZERAR = {
    "FS": ("faturado_externo_medido_m3", "medido_cliente_m3", "complementar_m3",
           "em_transito_cliente_m3", "notas_em_transito_cliente", "notas_complementares"),
    "EXTERNO": ("faturado_fs_recebido_m3", "entregue_zcp015_m3", "em_transito_fs_m3", "notas_em_transito_fs"),
}


def so_destino(linha, destino):
    """A linha do talhão só com o que foi para o destino (FS ou EXTERNO):
    transportado, faturado, em aberto e a faturar passam a ser só desse
    destino. Inventário, saldo, conversão e bloqueio continuam do talhão
    inteiro — o limite do talhão é físico, não por destino. O transportado do
    talhão inteiro fica em transportado_total_m3 (ver somar)."""
    l = dict(linha)
    l.setdefault("transportado_total_m3", l.get("transportado_m3"))
    v = lambda k: float(l.get(k) or 0)
    if destino == "FS":
        faturado, entregue, aberto = v("faturado_fs_recebido_m3"), v("entregue_zcp015_m3"), v("em_transito_fs_m3")
    else:
        faturado = v("faturado_externo_medido_m3") + v("complementar_m3")
        entregue = v("medido_cliente_m3") + v("complementar_m3")
        aberto = v("em_transito_cliente_m3")
    for k in _ZERAR[destino]:
        l[k] = 0.0
    l.update(faturado_entregue_m3=faturado, entregue_m3=entregue, transportado_m3=entregue,
             diferenca_medicao_m3=entregue - faturado, em_transito_m3=aberto,
             pct_transportado=100 * entregue / v("volume_m3") if v("volume_m3") else None)
    return l


def somar(linhas):
    t = {k: 0.0 for k in SOMAVEIS}
    vol_com = transp_com = total = 0.0
    for l in linhas:
        for k in SOMAVEIS:
            t[k] += float(l.get(k) or 0)
        # Saldo e conversão: sempre do talhão inteiro, mesmo com o filtro de destino.
        tr = float(l.get("transportado_total_m3", l.get("transportado_m3")) or 0)
        total += tr
        if tr:
            vol_com += float(l.get("volume_m3") or 0)
            transp_com += tr
    t["saldo_m3"] = t["volume_m3"] - total
    base = t["faturado_entregue_m3"]
    t["diferenca_medicao_pct"] = 100 * t["diferenca_medicao_m3"] / base if base else None
    t["pct"] = 100 * t["transportado_m3"] / t["volume_m3"] if t["volume_m3"] else None
    t["conversao"] = vol_com / transp_com if transp_com else None
    t["talhoes"] = len(linhas)
    t["bloqueados"] = sum(1 for l in linhas if l.get("bloqueado"))
    com_limite = [l for l in linhas if l.get("saldo_ate_bloqueio_m3") is not None]
    t["saldo_liberado_m3"] = (sum(max(0.0, l["saldo_ate_bloqueio_m3"]) for l in com_limite)
                              if com_limite else None)
    return t
