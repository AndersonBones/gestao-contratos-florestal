"""
Viagens do LogBio (core.models.ViagemLogistica, 12/12/2026): leitura do que o
robô traz (core/services/viagens_robo.py), gravação só do que mudou e o
casamento viagem ↔ nota fiscal para MOSTRAR o status nas notas da colheita.

O robô traz duas coisas da própria tela do LogBio:
- o CSV do "Controle de Viagens" do mês (botão Exportar CSV): status, NF,
  cliente, placa, CT-e e o volume descarregado de cada viagem;
- os marcos de cada viagem (o que a página carrega no "Tempo de ciclo · 30
  dias" do painel): saída vazio, pátio, carregamento, saída carregado,
  pátio/descarga e fim — carimbados pelo rastreador nas cercas eletrônicas.
Juntam pelo código da viagem. Viagem só nos marcos (criada no mês anterior)
fica com o status dos marcos.

Caminhão programado (13/12/2026, pedido do usuário): o robô também lê o
cadastro da tela Veículos (VeiculoLogistica: carreta, capacidade, pesos,
transportadora) e o motorista de cada viagem. O retrato manda ao Portal de
Campo os caminhões a caminho/na fazenda (caminhoes_a_caminho) e, na nota, o
veículo da viagem dela; o Portal sugere a placa ao operador e avisa quando a
apontada é outra — sem mudar o apontamento.
"""
import csv
import re
from datetime import timedelta

from django.db import transaction
from django.utils.dateparse import parse_datetime

from core.db_router import alias_escrita

# Status da API do LogBio → como a tela mostra (o mesmo do CSV).
STATUS_API = {
    "em_rota": "Viagem Carregamento", "chegada_patio_carregamento": "Pátio Carregamento",
    "em_carregamento": "Em Carregamento", "em_viagem_descarga": "Viagem Descarga",
    "chegada_patio_descarga": "Pátio Descarga", "em_descarga": "Em Descarga",
    "encerrada": "Finalizada", "cancelado": "Cancelada",
}
# Etapa → o marco em que ela começa (para "desde quando" está nela).
INICIO_DA_ETAPA = {
    "Viagem Carregamento": "saida_vazio", "Pátio Carregamento": "chegada_patio_carregamento",
    "Em Carregamento": "inicio_carregamento", "Viagem Descarga": "saida_carregado",
    "Pátio Descarga": "chegada_patio_descarga", "Em Descarga": "inicio_descarga",
    "Finalizada": "finalizada_em",
}
MARCOS = {
    "saida_vazio": "temp_vazio", "chegada_patio_carregamento": "temp_chegada_patio_carregamento",
    "inicio_carregamento": "temp_em_carregamento", "saida_carregado": "temp_viagem_carregamento",
    "chegada_patio_descarga": "temp_chegada_patio_descarga", "inicio_descarga": "temp_em_descarga",
}
CAMPOS = ("status", "alerta", "fazenda", "cliente", "nota_fiscal", "nf_numero", "quantidade_nf",
          "descarregada_m3", "cte", "transportador", "placa", "motorista", *MARCOS, "finalizada_em")
# Etapas antes de o caminhão sair carregado: é o caminhão que o operador
# vai ver chegar (ou que já está no pátio/carregando).
A_CAMINHO = ("Viagem Carregamento", "Pátio Carregamento", "Em Carregamento")
# Viagem "a caminho" parada há mais que isso no LogBio não conta (esquecida aberta).
A_CAMINHO_MAX_H = 36
# Nota e viagem casam se a viagem saiu até tantos dias da data da nota.
JANELA_DIAS = 20


class ErroViagens(ValueError):
    pass


def _numero(txt):
    d = re.sub(r"\D", "", txt or "")
    return int(d) if d else None


def _volume(txt):
    """'117,53 M3' → 117.53; vazio → None."""
    m = re.match(r"\s*([\d.]*\d(?:,\d+)?)", txt or "")
    return float(m.group(1).replace(".", "").replace(",", ".")) if m else None


def _quando(txt):
    return parse_datetime(txt) if txt else None


def ler_csv(caminho):
    """{código: campos} do CSV do Controle de Viagens."""
    with open(caminho, encoding="utf-8-sig", newline="") as fh:
        linhas = list(csv.DictReader(fh, delimiter=";"))
    if linhas and not {"Código", "Status", "NF-e"} <= set(linhas[0]):
        raise ErroViagens("O CSV não tem as colunas do Controle de Viagens (Código, Status, NF-e).")
    out = {}
    for l in linhas:
        cod = (l.get("Código") or "").strip()
        if not cod:
            continue
        nf = (l.get("NF-e") or "").strip()
        out[cod] = {
            "status": (l.get("Status") or "").strip(),
            "alerta": (l.get("Alerta") or "").strip().lower() == "com alerta",
            "fazenda": (l.get("Fazenda") or "").strip(), "cliente": (l.get("Cliente") or "").strip(),
            "nota_fiscal": nf, "nf_numero": _numero(nf),
            "quantidade_nf": (l.get("Nota") or "").strip(),
            "descarregada_m3": _volume(l.get("Descarregada")),
            "cte": (l.get("CT-e") or "").strip(), "transportador": (l.get("Transportador") or "").strip(),
            "placa": placa(l.get("Placa")),
            "motorista": (l.get("Motorista") or "").strip(),
        }
    return out


def ler_marcos(respostas):
    """{código: campos} dos marcos (lista de registros de tempos_de_viagem,
    como a página do LogBio recebe; a mesma viagem pode vir repetida)."""
    out = {}
    for x in respostas:
        r = x.get("romaneios") or {}
        cod = str(r.get("codigo_romaneio") or "").strip()
        if not cod:
            continue
        d = {campo: _quando(x.get(api)) for campo, api in MARCOS.items()}
        d["finalizada_em"] = _quando(r.get("data_finalizacao"))
        d["status"] = STATUS_API.get(r.get("status") or "", r.get("status") or "")
        d["fazenda"] = ((r.get("fazenda") or {}).get("nome") or "").strip()
        d["placa"] = placa((r.get("veiculos") or {}).get("placa_cavalo"))
        d["motorista"] = ((r.get("motoristas") or {}).get("nome_motorista") or "").strip()
        out[cod] = d
    return out


def juntar(do_csv, marcos):
    """Registros completos: o CSV manda no que traz (é o retrato do mês); os
    marcos completam os horários e as viagens que não estão no CSV."""
    vazio = {c: None for c in CAMPOS} | {"status": "", "alerta": False, "fazenda": "", "cliente": "",
                                         "nota_fiscal": "", "quantidade_nf": "", "cte": "",
                                         "transportador": "", "placa": "", "motorista": ""}
    out = {}
    for cod in set(do_csv) | set(marcos):
        reg = dict(vazio)
        m, c = marcos.get(cod, {}), do_csv.get(cod, {})
        reg.update({k: v for k, v in m.items() if v not in (None, "")})
        reg.update({k: v for k, v in c.items() if v not in (None, "") or k not in m})
        out[cod] = reg
    return out


def gravar(registros):
    """Insere as viagens novas e atualiza só as que mudaram (a sincronização
    por linha leva só essas). Devolve as contagens."""
    from core.models import ViagemLogistica
    alias = alias_escrita()
    ins = atu = 0
    with transaction.atomic(using=alias):
        existentes = {v.codigo: v for v in ViagemLogistica.objects.using(alias).filter(codigo__in=list(registros))}
        novas = []
        for cod, reg in registros.items():
            v = existentes.get(cod)
            if v is None:
                novas.append(ViagemLogistica(codigo=cod, **reg))
                continue
            mudou = [k for k, val in reg.items() if getattr(v, k) != val]
            if mudou:
                for k in mudou:
                    setattr(v, k, reg[k])
                v.save(using=alias, update_fields=[*mudou, "atualizado_em"])
                atu += 1
        ViagemLogistica.objects.using(alias).bulk_create(novas, batch_size=500)
        ins = len(novas)
    return {"inseridas": ins, "atualizadas": atu, "total_lidas": len(registros),
            "sem_alteracao": len(registros) - ins - atu}


def importar(csvs, respostas_marcos, respostas_veiculos=None):
    """`csvs`: um caminho ou uma lista, do mês mais antigo ao mais novo (a
    mesma viagem em dois vale a do mais novo). `respostas_veiculos`: o que a
    tela Veículos recebeu (cadastro); None = não mexe no cadastro."""
    do_csv = {}
    for c in [csvs] if isinstance(csvs, (str, bytes)) or hasattr(csvs, "open") else csvs:
        do_csv.update(ler_csv(c))
    r = gravar(juntar(do_csv, ler_marcos(respostas_marcos)))
    if respostas_veiculos:
        r["veiculos"] = gravar_veiculos(ler_veiculos(respostas_veiculos))
    return r


# ── Cadastro de veículos (tela Veículos) ─────────────────────────────────────

def placa(txt):
    """Placa sem traço/espaço, em maiúsculas ("abc-1d23" → "ABC1D23")."""
    return re.sub(r"[^A-Z0-9]", "", str(txt or "").upper())


_MERCOSUL = "ABCDEFGHIJ"


def mesma_placa(a, b):
    """A mesma placa, inclusive antiga × Mercosul (ABC1234 = ABC1C34: o 5º
    caractere 0–9 vira A–J) — o cadastro pode ter uma e o caminhão a outra."""
    a, b = placa(a), placa(b)
    if not a or not b or len(a) != 7 or len(b) != 7:
        return bool(a) and a == b

    def norm(p):
        return p[:4] + (_MERCOSUL[int(p[4])] if p[4].isdigit() else p[4]) + p[5:]
    return norm(a) == norm(b)


def _num(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def ler_veiculos(respostas):
    """{placa do cavalo: campos} do cadastro (lista de registros de
    `veiculos`, como a página recebe). Do motorista, só o nome."""
    out = {}
    for x in respostas:
        cav = placa(x.get("placa_cavalo"))
        if not cav or len(cav) > 10:
            continue
        transp = x.get("transportadores") or {}
        mots = [((m.get("motoristas") or {}).get("nome_motorista") or "").strip()
                for m in x.get("veiculo_motoristas") or [] if isinstance(m, dict)]
        out[cav] = {
            "placa_carreta": placa(x.get("placa_carreta"))[:10],
            "transportadora": (transp.get("razao_social") or transp.get("nome_fantasia") or "").strip()[:200],
            "motorista": next((m for m in mots if m), "")[:120],
            "volume_reboque_m3": _num(x.get("volume_do_reboque")),
            "peso_tara_kg": _num(x.get("peso_tara")), "peso_bruto_kg": _num(x.get("peso_bruto")),
            "eixos": str(x.get("quantidade_eixo_conjunto") or "")[:10],
            "tracao": str(x.get("tracao_cavalo") or "")[:10],
            "operacao": str(x.get("operacao_rota_veiculo") or "")[:30],
            "ativo": x.get("ativo") is not False,
        }
    return out


def gravar_veiculos(registros):
    """Como gravar(): insere os novos e atualiza só os que mudaram. Veículo
    que saiu do cadastro fica (as viagens antigas ainda apontam para ele)."""
    from core.models import VeiculoLogistica
    alias = alias_escrita()
    atu = 0
    with transaction.atomic(using=alias):
        existentes = {v.placa_cavalo: v for v in VeiculoLogistica.objects.using(alias).filter(placa_cavalo__in=list(registros))}
        novos = []
        for cav, reg in registros.items():
            v = existentes.get(cav)
            if v is None:
                novos.append(VeiculoLogistica(placa_cavalo=cav, **reg))
                continue
            mudou = [k for k, val in reg.items() if getattr(v, k) != val]
            if mudou:
                for k in mudou:
                    setattr(v, k, reg[k])
                v.save(using=alias, update_fields=[*mudou, "atualizado_em"])
                atu += 1
        VeiculoLogistica.objects.using(alias).bulk_create(novos, batch_size=500)
    return {"inseridos": len(novos), "atualizados": atu, "total_lidos": len(registros)}


# ── Casamento com a nota ─────────────────────────────────────────────────────

def indice():
    """{nº da NF: [viagens]} das viagens com nota (leitura)."""
    from core.models import ViagemLogistica
    out = {}
    for v in ViagemLogistica.objects.filter(nf_numero__isnull=False):
        out.setdefault(v.nf_numero, []).append(v)
    return out


def viagem_da_nota(idx, nota, data_nf, jur_id=None, mapa=None):
    """A viagem da nota: mesmo número, a que saiu mais perto da data da nota
    (até JANELA_DIAS); cancelada só se não houver outra.

    Com `jur_id` e `mapa` (fazendas_do_logbio/mapa_fazendas, 13/12/2026): a
    fazenda da viagem tem de ser a da carga. O mesmo nº de NF sai no mesmo
    dia em filiais diferentes (o CSV do LogBio não traz o emissor): viagem de
    fazenda que o LogBio liga a OUTRO JUR nunca casa; de fazenda ainda sem
    vínculo, só se não houver uma da fazenda certa."""
    cands = idx.get(_numero(str(nota)))
    if not cands:
        return None

    def dist(v):
        ref = v.saida_vazio or v.finalizada_em
        if ref is None or data_nf is None:
            return timedelta(0)
        return abs(ref.date() - data_nf)
    ok = [v for v in cands if dist(v) <= timedelta(days=JANELA_DIAS)]
    if jur_id is not None and mapa is not None:
        mesma = [v for v in ok if jur_da_fazenda(v.fazenda, mapa) == jur_id]
        ok = mesma or [v for v in ok if jur_da_fazenda(v.fazenda, mapa) is None]
    if not ok:
        return None
    return min(ok, key=lambda v: (v.status == "Cancelada", dist(v)))


def cadastro_veiculos():
    """{placa do cavalo: VeiculoLogistica} (leitura)."""
    from core.models import VeiculoLogistica
    return {v.placa_cavalo: v for v in VeiculoLogistica.objects.all()}


def veiculo(placa_cavalo, cadastro):
    """O conjunto da placa no cadastro do LogBio, para mostrar; None se não há."""
    v = (cadastro or {}).get(placa(placa_cavalo))
    if v is None:
        return None
    return {"carreta": v.placa_carreta, "transportadora": v.transportadora, "motorista": v.motorista,
            "capacidade_m3": v.volume_reboque_m3, "tara_kg": v.peso_tara_kg, "bruto_kg": v.peso_bruto_kg,
            "eixos": v.eixos, "tracao": v.tracao}


def _desde(v):
    campo = INICIO_DA_ETAPA.get(v.status)
    return getattr(v, campo) if campo else None


def resumo(v, cadastro=None):
    """O que se mostra de uma viagem na nota (com o veículo do cadastro)."""
    if v is None:
        return None
    desde = _desde(v)
    return {"codigo": v.codigo, "status": v.status, "alerta": v.alerta,
            "desde": desde.isoformat() if desde else None,
            "placa": v.placa, "cte": v.cte, "fazenda": v.fazenda,
            "motorista": v.motorista, "transportador": v.transportador,
            "veiculo": veiculo(v.placa, cadastro),
            "marcos": {k: getattr(v, k).isoformat() if getattr(v, k) else None for k in (*MARCOS, "finalizada_em")}}


def _nome(txt):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(txt or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]+", " ", s).strip()


# Vínculo fazenda do LogBio → JUR só com tantas notas e essa parcela delas
# (uma NF de mesmo número de outra filial não cria vínculo falso).
APRENDER_MIN = 3
APRENDER_PARCELA = 0.8


def fazendas_do_logbio(pares, jurs):
    """({fazenda do LogBio: jur_id} aprendido, {nome normalizado: jur_id}).
    Aprendido das notas casadas com viagem pelo número (o LogBio dá outro
    nome: "AUTOMETAL - EUCALIPTO" × "AUTOMETAL III"): vale o JUR com ao menos
    APRENDER_MIN notas e APRENDER_PARCELA delas. Sem isso, o nome igual ao da
    fazenda do JUR (sem acento e pontuação). `pares`: [(fazenda, jur_id)];
    `jurs`: [(jur_id, nome da fazenda)]."""
    from collections import Counter, defaultdict
    por_faz = defaultdict(Counter)
    for f, j in pares:
        if f and j:
            por_faz[f][j] += 1
    out = {}
    for f, cont in por_faz.items():
        j, n = cont.most_common(1)[0]
        if n >= APRENDER_MIN and n >= APRENDER_PARCELA * sum(cont.values()):
            out[f] = j
    por_nome = {_nome(nome): j for j, nome in jurs if nome}
    return out, por_nome


def jur_da_fazenda(fazenda, mapa):
    """O JUR da fazenda do LogBio (None = sem vínculo)."""
    aprendido, por_nome = mapa
    return aprendido.get(fazenda) or por_nome.get(_nome(fazenda))


def mapa_fazendas(idx, notas_com_jur, jurs):
    """Aprende o vínculo fazenda do LogBio → JUR: casa cada nota só pelo
    número e data e conta de que fazenda veio a viagem. `notas_com_jur`:
    [(jur_id, nota, data_nf)]."""
    pares = []
    for jur, nota, data_nf in notas_com_jur:
        v = viagem_da_nota(idx, nota, data_nf)
        if v is not None:
            pares.append((v.fazenda, jur))
    return fazendas_do_logbio(pares, jurs)


def caminhoes_a_caminho(mapa, cadastro, agora=None):
    """Os caminhões indo para a fazenda, no pátio ou carregando (A_CAMINHO),
    com o veículo do cadastro — o que o Portal sugere antes do apontamento.
    `mapa` = fazendas_do_logbio(). Fazenda que não casa com nenhum JUR fica
    de fora."""
    from django.utils import timezone
    from core.models import ViagemLogistica
    agora = agora or timezone.now()
    out = []
    for v in ViagemLogistica.objects.filter(status__in=A_CAMINHO).order_by("codigo"):
        jur = jur_da_fazenda(v.fazenda, mapa)
        desde = _desde(v) or v.saida_vazio
        if not jur or (desde and (agora - desde).total_seconds() > A_CAMINHO_MAX_H * 3600):
            continue
        out.append({"jur_id": jur, "codigo": v.codigo, "status": v.status,
                    "desde": desde.isoformat() if desde else None,
                    "placa": v.placa, "motorista": v.motorista, "transportador": v.transportador,
                    "nf": v.nf_numero, "veiculo": veiculo(v.placa, cadastro)})
    return out
