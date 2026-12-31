"""
Cadastro rápido de CONTRATOS DE VENDA (ContratoVendaIndu) a partir da ZSD033N
— o mesmo espírito do cadastro pela ZMM172 (core/services/zmm172_cadastro.py):
o sistema sugere tudo o que dá para inferir dos romaneios, o usuário revisa e
só então grava. Nada é criado em silêncio.

O que vem de onde (medido em 14/11/2026 nos 33 contratos já cadastrados):

| Campo              | Origem                                               | Acerto |
|--------------------|------------------------------------------------------|--------|
| Cliente            | BP do cliente na ZSD033N                             | 33/33  |
| Material / tipo    | material da ZSD033N (tipo vem do Material de venda)  | 33/33  |
| Centro             | centro vendedor mais frequente                       | 31/33  |
| Preço unitário     | valor unitário mais frequente, sem estornos (< 0)    | 29/33  |
| JUR                | o dos contratos já cadastrados com o MESMO centro    | sugestão |
| Fornecedor         | o do contrato de compra com o mesmo nº de JUR;       | 28/32  |
|                    | sem ele, o dos cadastrados com o mesmo centro        |        |
| Contrato comercial | do cliente → vigência cobrindo a 1ª nota → preço     | 21/28  |

Não se infere e por isso fica de fora: o vínculo com o contrato de compra
intercompany (só 1 dos 33 tem; complete no cadastro se for o caso).

O contrato comercial é OPCIONAL (deixou de ser obrigatório em 14/11/2026):
cliente sem nenhum comercial cadastra sem vínculo, e ele é feito depois. O
cliente que ainda não existe é criado pelo BP e nome da ZSD033N (tipo
EXTERNO, o padrão do cadastro de clientes), como a ZMM172 faz com o
fornecedor.

Única regra que BLOQUEIA o cadastro rápido (o motivo aparece na linha): o
material não está em Materiais de venda — o tipo do cliente vem dele.
"""
from collections import defaultdict

from django.db import transaction
from django.db.models import Count, Max, Min, Sum

from core.db_router import alias_escrita
from core.models import (Cliente, Contrato, ContratoJUR, ContratoVendaComercial,
                         ContratoVendaIndu, Fornecedor, MaterialVenda, ZSD033NLancamento)

_MAX_NUMERO = ContratoVendaIndu._meta.get_field("numero_contrato_sap").max_length
_MAX_CENTRO = ContratoVendaIndu._meta.get_field("centro").max_length


def _mais_frequente(contagens):
    """{valor: (n, ultima_data)} -> valor mais frequente; empate, o mais recente."""
    if not contagens:
        return None
    return max(contagens.items(), key=lambda kv: (kv[1][0], kv[1][1] or ""))[0]


def _zsd_por_contrato(numeros=None, data_inicio=None, data_fim=None):
    """Resumo por contrato de venda dos romaneios da ZSD033N."""
    qs = ZSD033NLancamento.objects.exclude(contrato_venda="")
    if numeros is not None:
        qs = qs.filter(contrato_venda__in=list(numeros))
    if data_inicio:
        qs = qs.filter(data_documento__gte=data_inicio)
    if data_fim:
        qs = qs.filter(data_documento__lte=data_fim)

    resumo = {}
    for r in (qs.values("contrato_venda")
              .annotate(volume=Sum("volume_m3"), lancamentos=Count("id"),
                        primeira=Min("data_documento"), ultima=Max("data_documento"))):
        resumo[r["contrato_venda"]] = {
            "volume": r["volume"] or 0.0, "lancamentos": r["lancamentos"],
            "primeira": r["primeira"], "ultima": r["ultima"],
            "bp": defaultdict(lambda: [0, None]), "material": defaultdict(lambda: [0, None]),
            "centro": defaultdict(lambda: [0, None]), "preco": defaultdict(lambda: [0, None]),
            "nome": {}, "material_desc": {},
        }

    def contar(campo, chave, filtro=None):
        base = qs.filter(**filtro) if filtro else qs
        for r in (base.values("contrato_venda", campo)
                  .annotate(n=Count("id"), ult=Max("data_documento")).order_by()):
            s = resumo.get(r["contrato_venda"])
            if s is None or r[campo] in (None, ""):
                continue
            s[chave][r[campo]] = [r["n"], r["ult"].isoformat() if r["ult"] else None]

    contar("bp_cliente", "bp")
    contar("material_codigo", "material")
    contar("centro_vendedor", "centro")
    contar("valor_unitario", "preco", {"valor_unitario__gt": 0})  # < 0 é estorno
    for r in qs.values("contrato_venda", "bp_cliente", "nome_cliente",
                       "material_codigo", "material_descricao").distinct():
        s = resumo.get(r["contrato_venda"])
        if s is not None:
            s["nome"].setdefault(r["bp_cliente"], r["nome_cliente"])
            s["material_desc"].setdefault(r["material_codigo"], r["material_descricao"])
    return resumo


def _mapas():
    """O que os contratos já cadastrados e os contratos de compra ensinam."""
    jur_por_centro, forn_por_centro = defaultdict(set), defaultdict(set)
    for centro, jur_id, forn_id in ContratoVendaIndu.objects.values_list(
            "centro", "contrato_jur_id", "fornecedor_id"):
        if jur_id:
            jur_por_centro[centro].add(jur_id)
        if forn_id:
            forn_por_centro[centro].add(forn_id)

    # Fornecedor de cada JUR = o do contrato de compra com o mesmo nº de JUR
    # (as unidades da FS Florestal: NVM I, Jaciara, SJRC...).
    contagem = defaultdict(lambda: defaultdict(int))
    for numero_jur, forn_id in Contrato.objects.exclude(numero_jur=None).values_list(
            "numero_jur", "fornecedor_id"):
        contagem[(numero_jur or "").strip()][forn_id] += 1
    forn_por_jur = {}
    for jur_id, numero_jur in ContratoJUR.objects.values_list("id", "numero_jur"):
        c = contagem.get((numero_jur or "").strip())
        if c:
            forn_por_jur[jur_id] = max(c.items(), key=lambda kv: kv[1])[0]
    return jur_por_centro, forn_por_centro, forn_por_jur


def _fornecedor_para(jur_id, centro, forn_por_jur, forn_por_centro):
    if jur_id and jur_id in forn_por_jur:
        return forn_por_jur[jur_id], "JUR"
    do_centro = forn_por_centro.get(centro) or set()
    if len(do_centro) == 1:
        return next(iter(do_centro)), "centro"
    return None, None


def _comercial_sugerido(candidatos, primeira, preco):
    """Entre os contratos comerciais do cliente: o que está em vigência na 1ª
    nota e, se ainda houver mais de um, o do mesmo preço."""
    if not candidatos:
        return None, None
    vigentes = [c for c in candidatos
                if primeira and c.data_inicio <= primeira <= c.data_fim]
    base = vigentes or candidatos
    if preco is not None:
        mesmo_preco = [c for c in base if abs((c.preco_unitario or 0) - preco) < 0.01]
        if len(mesmo_preco) == 1:
            return mesmo_preco[0].id, ("vigência e preço" if vigentes else "preço")
    if len(base) == 1:
        return base[0].id, ("vigência" if vigentes else "único do cliente")
    return None, None


def contratos_pendentes(data_inicio=None, data_fim=None, numeros=None):
    """Contratos de venda da ZSD033N sem cadastro, com o que dá para inferir."""
    cadastrados = set(ContratoVendaIndu.objects.values_list("numero_contrato_sap", flat=True))
    resumo = _zsd_por_contrato(numeros, data_inicio, data_fim)
    resumo = {n: s for n, s in resumo.items() if n not in cadastrados}

    jur_por_centro, forn_por_centro, forn_por_jur = _mapas()
    materiais = {m.codigo: m for m in MaterialVenda.objects.all()}
    clientes = {c.bp: c for c in Cliente.objects.all()}
    comerciais = defaultdict(list)
    for c in ContratoVendaComercial.objects.select_related("cliente").order_by("-data_inicio"):
        comerciais[c.cliente.bp].append(c)

    pendentes = []
    for numero, s in resumo.items():
        bp = _mais_frequente(s["bp"])
        material = _mais_frequente(s["material"])
        centro = _mais_frequente(s["centro"])
        preco = _mais_frequente(s["preco"])
        mat = materiais.get(material)
        cli = clientes.get(bp)
        cands = comerciais.get(bp, [])

        jurs_centro = jur_por_centro.get(centro) or set()
        jur_id = next(iter(jurs_centro)) if len(jurs_centro) == 1 else None
        forn_id, origem_forn = _fornecedor_para(jur_id, centro, forn_por_jur, forn_por_centro)
        forn_centro_id, _ = _fornecedor_para(None, centro, forn_por_jur, forn_por_centro)
        cvc_id, origem_cvc = _comercial_sugerido(cands, s["primeira"], preco)

        if len(numero) > _MAX_NUMERO:
            bloqueio = f"nº de contrato com mais de {_MAX_NUMERO} caracteres"
        elif not mat:
            bloqueio = f"material {material} não está em Materiais de venda — cadastre-o antes"
        elif not bp:
            bloqueio = "romaneios sem BP do cliente"
        else:
            bloqueio = None

        pendentes.append({
            "numero_contrato_sap": numero,
            "cliente_bp":          bp,
            "cliente_nome":        cli.nome if cli else s["nome"].get(bp),
            "cliente_id":          cli.id if cli else None,  # None = será criado pelo BP
            "material_codigo":     material,
            "material_descricao":  mat.descricao if mat else s["material_desc"].get(material),
            "tipo_cliente":        mat.tipo if mat else None,
            "centro":              (centro or "")[:_MAX_CENTRO],
            "preco_sugerido":      round(preco, 2) if preco is not None else None,
            "volume":              round(s["volume"], 3),
            "lancamentos":         s["lancamentos"],
            "primeira_nota":       s["primeira"],
            "ultima_nota":         s["ultima"],
            "jur_sugerido_id":     jur_id,
            "origem_jur":          "centro" if jur_id else None,
            "fornecedor_sugerido_id": forn_id,
            "origem_fornecedor":   origem_forn,
            # Plano B da tela quando o JUR escolhido não tem contrato de compra.
            "fornecedor_do_centro_id": forn_centro_id,
            "comerciais": [{
                "id": c.id, "numero_jur": c.numero_jur, "preco_unitario": c.preco_unitario,
                "data_inicio": c.data_inicio, "data_fim": c.data_fim, "ativo": c.ativo,
            } for c in cands],
            "comercial_sugerido_id": cvc_id,
            "origem_comercial":    origem_cvc,
            "bloqueio":            bloqueio,
        })
    pendentes.sort(key=lambda p: (p["bloqueio"] is not None,
                                  -(p["ultima_nota"].toordinal() if p["ultima_nota"] else 0),
                                  p["numero_contrato_sap"]))

    ids_forn = set(forn_por_jur.values()) | {
        f for p in pendentes for f in (p["fornecedor_sugerido_id"], p["fornecedor_do_centro_id"]) if f}
    return {
        "pendentes": pendentes,
        "jurs": list(ContratoJUR.objects.order_by("numero_jur")
                     .values("id", "numero_jur", "fazenda", "ativo")),
        # A tela troca o fornecedor quando o usuário troca o JUR.
        "fornecedor_por_jur": forn_por_jur,
        "fornecedores": {f.id: f.nome for f in Fornecedor.objects.filter(id__in=ids_forn)},
    }


def cadastrar(itens):
    """
    `itens`: [{numero_contrato_sap, contrato_venda_comercial_id (opcional),
    contrato_jur_id (opcional), preco_unitario (opcional)}].

    Cliente, material, tipo, centro e fornecedor são recalculados aqui a
    partir da ZSD033N e do cadastro — nunca o que veio do navegador. Da tela
    vêm só as escolhas do usuário: contrato comercial, JUR e o preço revisado.
    Devolve também os BPs dos clientes criados.
    """
    numeros = {str(i.get("numero_contrato_sap") or "").strip() for i in itens}
    info = contratos_pendentes(numeros=numeros)
    por_numero = {p["numero_contrato_sap"]: p for p in info["pendentes"]}
    _jur_por_centro, forn_por_centro, forn_por_jur = _mapas()
    jurs = set(ContratoJUR.objects.values_list("id", flat=True))

    criados, ignorados, clientes_criados = [], [], []
    with transaction.atomic(using=alias_escrita()):
        for item in itens:
            numero = str(item.get("numero_contrato_sap") or "").strip()
            p = por_numero.get(numero)
            if p is None:
                motivo = ("já cadastrado"
                          if ContratoVendaIndu.objects.filter(numero_contrato_sap=numero).exists()
                          else "contrato não está na ZSD033N")
                ignorados.append({"numero_contrato_sap": numero, "motivo": motivo})
                continue
            if p["bloqueio"]:
                ignorados.append({"numero_contrato_sap": numero, "motivo": p["bloqueio"]})
                continue

            cvc_id = item.get("contrato_venda_comercial_id") or None
            if cvc_id is not None and not any(c["id"] == cvc_id for c in p["comerciais"]):
                ignorados.append({"numero_contrato_sap": numero,
                                  "motivo": "o contrato comercial escolhido não é deste cliente"})
                continue

            jur_id = item.get("contrato_jur_id") or None
            if jur_id is not None and jur_id not in jurs:
                ignorados.append({"numero_contrato_sap": numero, "motivo": "JUR não encontrado"})
                continue

            preco = item.get("preco_unitario")
            if preco in (None, ""):
                preco = p["preco_sugerido"]
            try:
                preco = round(float(preco), 2)
            except (TypeError, ValueError):
                preco = None
            if not preco or preco <= 0:
                ignorados.append({"numero_contrato_sap": numero, "motivo": "informe o preço unitário"})
                continue

            forn_id, _origem = _fornecedor_para(jur_id, p["centro"], forn_por_jur, forn_por_centro)
            cliente = Cliente.objects.filter(bp=p["cliente_bp"]).first()
            if cliente is None:
                cliente = Cliente.objects.create(bp=p["cliente_bp"],
                                                 nome=p["cliente_nome"] or f"BP {p['cliente_bp']}")
                clientes_criados.append(p["cliente_bp"])
            obj = ContratoVendaIndu.objects.create(
                numero_contrato_sap=numero,
                cliente=cliente,
                centro=p["centro"],
                material_venda_id=p["material_codigo"],
                tipo_cliente=p["tipo_cliente"] or "",
                preco_unitario=preco,
                contrato_jur_id=jur_id,
                fornecedor_id=forn_id,
                contrato_venda_comercial_id=cvc_id,
                ativo=True,
            )
            criados.append({"numero_contrato_sap": numero, "id": obj.id,
                            "sem_comercial": cvc_id is None})
    return {"criados": criados, "ignorados": ignorados, "clientes_criados": clientes_criados}
