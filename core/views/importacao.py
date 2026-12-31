"""
Importação em lote:
  /importar/template  — template Excel próprio (3 abas)
  /importar/contratos-sap — formato SAP (Contratos.xlsx — uma linha = um pedido filho)
"""
import io
from datetime import datetime
import pandas as pd
from django.db import transaction
from core.db_router import alias_escrita
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from core.models import (
    Fornecedor, Contrato, PedidoFilho, OrdemProducao,
    PedidoCustoMensal, MaterialEntrada, MaterialVenda, Cliente, Filial,
)
from core.utils_lock import trava_operacao


def _parse_bool(v):
    if v is None: return False
    return str(v).strip().upper() in ("SIM","S","1","TRUE","YES")

def _parse_date(v):
    if v is None: return None
    if isinstance(v, datetime): return v.date().isoformat()
    s = str(v).strip()
    for fmt in ("%d/%m/%Y","%Y-%m-%d","%m/%d/%Y","%d-%m-%Y"):
        try: return datetime.strptime(s, fmt).date().isoformat()
        except: pass
    return None

def _lc(c):
    return str(c).replace("\n"," ").strip()

def _gcol(row, *patterns, default=""):
    """Return first non-empty value from row matching any column-name pattern (case-insensitive prefix/contains)."""
    row_lower = {k.lower(): v for k, v in row.items()}
    for pat in patterns:
        pl = pat.lower()
        # exact
        v = row_lower.get(pl)
        if v is not None and str(v).strip() not in ("", "nan"):
            return str(v).strip()
        # prefix or contains
        for k, v in row_lower.items():
            if k.startswith(pl) or pl in k:
                if v is not None and str(v).strip() not in ("", "nan"):
                    return str(v).strip()
    return default


# ── Importar Clientes, Materiais Entrada, Materiais Venda ────────────────────

@api_view(["POST"])
@parser_classes([MultiPartParser])
@trava_operacao("import_clientes")
def importar_clientes(request):
    """Importa clientes da aba 'Clientes' do template."""
    arq = request.FILES.get("arquivo")
    if not arq:
        return Response({"detail": "Arquivo não enviado"}, status=400)
    try:
        df = pd.read_excel(io.BytesIO(arq.read()), sheet_name="Clientes", header=3)
    except Exception as e:
        return Response({"detail": f"Erro ao ler arquivo: {e}"}, status=400)

    df.columns = [_lc(c) for c in df.columns]
    inseridos = atualizados = 0
    erros = []

    for i, row in df.iterrows():
        bp   = str(row.get("BP do Cliente *","") or "").strip()
        nome = str(row.get("Nome do Cliente *","") or "").strip()
        if not bp or bp in ("nan","") or bp.startswith("▼"): continue
        if not nome or nome == "nan":
            erros.append(f"Linha {i+5}: Nome em branco para BP '{bp}'")
            continue
        tipo   = str(row.get("Tipo *","EXTERNO") or "EXTERNO").strip().upper()
        if tipo not in ("INTERNO","EXTERNO"): tipo = "EXTERNO"
        status = str(row.get("Status","Ativo") or "Ativo").strip()
        if status == "nan": status = "Ativo"
        _, created = Cliente.objects.update_or_create(
            bp=bp, defaults={"nome": nome, "tipo": tipo, "status": status}
        )
        if created: inseridos += 1
        else:       atualizados += 1

    return Response({"inseridos": inseridos, "atualizados": atualizados,
                     "erros": erros, "sucesso": len(erros) == 0})


@api_view(["POST"])
@parser_classes([MultiPartParser])
@trava_operacao("import_materiais")
def importar_materiais(request):
    """
    Importa materiais das abas 'Materiais Entrada' e 'Materiais Venda'.
    Aceita arquivo com uma ou ambas as abas.
    """
    arq = request.FILES.get("arquivo")
    if not arq:
        return Response({"detail": "Arquivo não enviado"}, status=400)

    conteudo = arq.read()
    resultado = {
        "entrada":  {"inseridos": 0, "atualizados": 0, "erros": []},
        "venda":    {"inseridos": 0, "atualizados": 0, "erros": []},
    }

    for sheet, model, chave in [
        ("Materiais Entrada", MaterialEntrada, "entrada"),
        ("Materiais Venda",   MaterialVenda,   "venda"),
    ]:
        try:
            df = pd.read_excel(io.BytesIO(conteudo), sheet_name=sheet, header=3)
            df.columns = [_lc(c) for c in df.columns]
            for i, row in df.iterrows():
                cod  = str(row.get("Código SAP *","") or "").strip()
                desc = str(row.get("Descrição *","") or "").strip()
                if not cod or cod in ("nan","") or cod.startswith("▼"): continue
                if not desc or desc == "nan":
                    resultado[chave]["erros"].append(f"Linha {i+5}: Descrição em branco")
                    continue
                _, created = model.objects.update_or_create(
                    codigo=cod, defaults={"descricao": desc}
                )
                if created: resultado[chave]["inseridos"] += 1
                else:       resultado[chave]["atualizados"] += 1
        except Exception as e:
            if "Worksheet" not in str(e):  # ignorar se a aba não existir
                resultado[chave]["erros"].append(f"Erro ao ler aba '{sheet}': {e}")

    total_erros = sum(len(v["erros"]) for v in resultado.values())
    return Response({"resultado": resultado, "total_erros": total_erros,
                     "sucesso": total_erros == 0})


# ── Importar formato SAP (Contratos.xlsx) ────────────────────────────────────

@api_view(["POST"])
@parser_classes([MultiPartParser])
@trava_operacao("import_contratos_sap")
@transaction.atomic(using=alias_escrita())
def importar_contratos_sap(request):
    """
    Uma linha = um pedido filho.
    Colunas esperadas:
    Centro | Nº JUR | Nº Contrato | N° Pedido | Fornecedor(BP) |
    Fazenda/Origem | Municipio | Inicio Vlidade | Fim da validade |
    Texto breve material | UM pedido | Preço Bruto | Qtd. Contrato |
    Quantidade do Pedido | Ordem 1 | Ordem 2 | ...
    """
    arq = request.FILES.get("arquivo")
    if not arq:
        return Response({"detail": "Arquivo não enviado"}, status=400)

    try:
        df = pd.read_excel(io.BytesIO(arq.read()))
    except Exception as e:
        return Response({"detail": f"Erro ao ler arquivo: {e}"}, status=400)

    df.columns = [_lc(c) for c in df.columns]
    df = df.dropna(subset=["Nº Contrato","N° Pedido"], how="all")

    res = {"inseridos": 0, "atualizados": 0, "pedidos": 0, "erros": []}

    # Mapear colunas de ordens (Ordem 1, Ordem 2, ...)
    ordem_cols = [c for c in df.columns if str(c).startswith("Ordem")]

    # Buscar materiais para auto-mapear nome→código
    mat_nome_map = {}  # descricao.upper() → codigo
    for m in MaterialEntrada.objects.all():
        mat_nome_map[m.descricao.upper()] = m.codigo

    for i, row in df.iterrows():
        bp_raw    = str(row.get("Fornecedor","") or "").strip()
        num_ct    = str(row.get("Nº Contrato","") or "").strip()
        num_ped   = str(row.get("N° Pedido","") or "").strip()
        filial_raw= str(row.get("Centro","") or "").strip()
        jur       = str(row.get("Nº JUR","") or "").strip().upper()

        if not bp_raw or bp_raw == "nan" or not num_ct or num_ct == "nan":
            continue

        # Filial: Centro SAP (1001,1002,2003 ou 1002 etc)
        filial = filial_raw.zfill(4) if filial_raw.isdigit() else filial_raw

        # Fornecedor — criar se não existir
        forn, forn_created = Fornecedor.objects.get_or_create(
            bp=bp_raw,
            defaults={"nome": f"Fornecedor {bp_raw}", "status": "Ativo"}
        )
        # Atualizar localização se Municipio preenchido
        municipio = str(row.get("Municipio","") or "").strip()
        if municipio and municipio != "nan" and not forn.localizacao:
            forn.localizacao = municipio
            forn.save(update_fields=["localizacao"])

        # Material — código direto (col "Código Material") tem prioridade
        mat_cod_direto = str(row.get("Código Material","") or row.get("Cod. Material","") or "").strip()
        mat_cod_direto = mat_cod_direto if mat_cod_direto not in ("nan","") else ""
        mat_raw  = str(row.get("Texto breve material","") or "").strip()
        mat_nome = mat_raw if mat_raw != "nan" else ""
        if mat_cod_direto:
            mat_cod = mat_cod_direto
        else:
            mat_cod = mat_nome_map.get(mat_nome.upper())
            if not mat_cod:
                for k, v in mat_nome_map.items():
                    if k in mat_nome.upper() or mat_nome.upper() in k:
                        mat_cod = v; break
            if not mat_cod:
                mat_cod = mat_nome  # fallback: usar o nome como código

        um     = str(row.get("UM pedido","M3") or "M3").strip().upper() or "M3"
        preco  = float(row.get("Preço Bruto", 0) or 0)
        qtd_ct = row.get("Qtd. Contrato")
        qtd_ct = float(qtd_ct) if pd.notna(qtd_ct) else None
        dt_ini = _parse_date(row.get("Inicio Vlidade"))
        dt_fim = _parse_date(row.get("Fim da validade"))
        fazenda= str(row.get("Fazenda/Origem","") or "").strip() or None

        # Contrato (mãe) — update_or_create por fornecedor+numero_contrato
        contrato_defaults = {
            "numero_jur":          jur or None,
            "tipo":                "JURIDICO",
            "data_inicio":         dt_ini or "2025-01-01",
            "data_fim":            dt_fim or "2026-12-31",
            "material_codigo":     mat_cod,
            "material_descricao":  mat_nome or None,
            "unidade_medida":      um,
            "preco_material":      preco,
            "modalidade_transporte": "CIF",
            "quantidade_contrato": qtd_ct,
        }
        contrato, ct_created = Contrato.objects.update_or_create(
            fornecedor=forn, numero_contrato=num_ct,
            defaults=contrato_defaults,
        )
        if ct_created: res["inseridos"] += 1
        else:          res["atualizados"] += 1

        # Pedido filho
        if filial and num_ped and num_ped != "nan":
            pedido, _ = PedidoFilho.objects.get_or_create(
                contrato=contrato, filial=filial,
                defaults={"numero_pedido": num_ped,
                          "data_inicio": dt_ini, "data_fim": dt_fim}
            )
            if pedido.numero_pedido != num_ped:
                pedido.numero_pedido = num_ped
                pedido.save(update_fields=["numero_pedido"])
            res["pedidos"] += 1

            # Ordens de produção (Ordem 1, Ordem 2, ...)
            for oc in ordem_cols:
                ordens_raw = str(row.get(oc,"") or "").strip()
                if not ordens_raw or ordens_raw == "nan": continue
                for num_ord in ordens_raw.replace(";",",").split(","):
                    num_ord = num_ord.strip()
                    if num_ord and num_ord != "nan":
                        try: num_ord = str(int(float(num_ord)))
                        except: pass
                        OrdemProducao.objects.get_or_create(
                            pedido_filho=pedido, numero_ordem=num_ord
                        )

    total_erros = len(res["erros"])
    return Response({
        "contratos_inseridos":   res["inseridos"],
        "contratos_atualizados": res["atualizados"],
        "pedidos_criados":       res["pedidos"],
        "erros":                 res["erros"],
        "sucesso":               total_erros == 0,
    })


# ── Importar template próprio (3 abas) ───────────────────────────────────────

@api_view(["POST"])
@parser_classes([MultiPartParser])
@trava_operacao("import_template")
def importar_template(request):
    arquivo = request.FILES.get("arquivo")
    if not arquivo:
        return Response({"detail": "Arquivo não enviado"}, status=400)

    conteudo = arquivo.read()
    resultado = {
        "fornecedores": {"inseridos": 0, "atualizados": 0, "erros": []},
        "contratos":    {"inseridos": 0, "atualizados": 0, "erros": []},
        "custos":       {"inseridos": 0, "atualizados": 0, "erros": []},
    }

    # Aba Fornecedores
    try:
        df_f = pd.read_excel(io.BytesIO(conteudo), sheet_name="Fornecedores", header=3)
        df_f.columns = [_lc(c) for c in df_f.columns]
        for i, row in df_f.iterrows():
            nome = str(row.get("Nome do Fornecedor *","") or "").strip()
            bp   = str(row.get("BP do Fornecedor *","") or "").strip()
            if not nome or nome in ("nan","") or nome.startswith("▼"): continue
            if not bp or bp == "nan":
                resultado["fornecedores"]["erros"].append(f"Linha {i+5}: BP em branco para '{nome}'")
                continue
            status = str(row.get("Status","Ativo") or "Ativo").strip()
            loc    = str(row.get("Localização","") or "").strip() or None
            if status == "nan": status = "Ativo"
            dados = {"nome": nome, "status": status, "localizacao": loc or None}
            tipo = Fornecedor.tipo_de_texto(row.get("Tipo"))
            if tipo:
                dados["tipo"] = tipo
            _, created = Fornecedor.objects.update_or_create(bp=bp, defaults=dados)
            if created: resultado["fornecedores"]["inseridos"] += 1
            else:       resultado["fornecedores"]["atualizados"] += 1
    except Exception as e:
        resultado["fornecedores"]["erros"].append(f"Erro aba Fornecedores: {e}")

    # Aba Contratos
    try:
        df_c = pd.read_excel(io.BytesIO(conteudo), sheet_name="Contratos", header=3)
        df_c.columns = [_lc(c) for c in df_c.columns]
        mat_nome_map = {m.descricao.upper(): m.codigo for m in MaterialEntrada.objects.all()}
        # Colunas de ordens (prefixo "Ordem" ou "Ordens de")
        ordem_cols_c = [c for c in df_c.columns
                        if str(c).lower().startswith("ordem") or str(c).lower().startswith("ordens de")]

        with transaction.atomic(using=alias_escrita()):
            for i, row in df_c.iterrows():
                # Suporte tanto ao novo formato (SAP-like) quanto ao formato antigo
                bp_forn = _gcol(row,
                    "fornecedor (bp sap)", "fornecedor (bp", "bp do fornecedor", "fornecedor")
                num_ct  = _gcol(row,
                    "nr contrato sap", "n° contrato sap", "nº contrato sap",
                    "nr contrato", "n° contrato", "nº contrato")
                if not bp_forn or bp_forn.startswith("▼"): continue
                if not num_ct:
                    resultado["contratos"]["erros"].append(f"Linha {i+5}: Nr Contrato em branco")
                    continue

                # Fornecedor — criar se não existir, atualizar nome se veio no arquivo
                nome_forn = _gcol(row, "nome fornecedor")
                municipio = _gcol(row, "municipio")
                forn = Fornecedor.objects.filter(bp=bp_forn).first()
                if not forn:
                    forn = Fornecedor.objects.create(
                        bp=bp_forn,
                        nome=nome_forn or f"Fornecedor {bp_forn}",
                        status="Ativo",
                        localizacao=municipio or None,
                    )
                else:
                    updates = {}
                    if nome_forn and not forn.nome:
                        updates["nome"] = nome_forn
                    if municipio and not forn.localizacao:
                        updates["localizacao"] = municipio
                    if updates:
                        Fornecedor.objects.filter(pk=forn.pk).update(**updates)

                # Tipo contrato
                tipo = _gcol(row, "tipo contrato", "tipo *", "tipo").upper() or "JURIDICO"
                if tipo not in ("SPOT","JURIDICO"): tipo = "JURIDICO"

                # Material — código direto tem prioridade; fallback por nome
                mat_cod_direto = _gcol(row, "cod. material", "codigo material")
                mat_nome = _gcol(row, "texto breve material", "material *", "material")
                if mat_cod_direto:
                    mat_cod = mat_cod_direto
                else:
                    mat_cod = mat_nome_map.get(mat_nome.upper())
                    if not mat_cod:
                        for k, v in mat_nome_map.items():
                            if k in mat_nome.upper() or mat_nome.upper() in k:
                                mat_cod = v; break
                    if not mat_cod: mat_cod = mat_nome

                filial    = _gcol(row, "empresa (centro sap)", "empresa (centro", "empresa", "filial")
                filial    = filial.zfill(4) if filial.isdigit() else filial
                dt_ini    = _parse_date(_gcol(row, "data inicio", "data início") or None)
                dt_fim    = _parse_date(_gcol(row, "fim da validade", "data fim") or None)
                num_jur   = _gcol(row, "nr jur", "n° jur", "nº jur").upper() or None
                preco_raw = _gcol(row, "preco bruto", "preço bruto", "preco material", "preço material") or "0"
                try: preco = float(preco_raw)
                except: preco = 0.0
                um        = (_gcol(row, "um pedido", "unid. medida") or "M3").upper()
                modal_raw = _gcol(row, "modalidade de frete", "modalidade (cif", "modalidade") or "CIF"
                modal     = modal_raw.upper()
                if modal not in ("CIF","FOB"): modal = "CIF"
                qtd_ct_raw = _gcol(row, "qtd. contrato", "qtd contrato")
                try: qtd_ct = float(qtd_ct_raw) if qtd_ct_raw else None
                except: qtd_ct = None
                tipo_forn = (_gcol(row, "tipo fornecimento") or "EXTERNO").upper()
                if tipo_forn not in ("EXTERNO","INTERCOMPANY"): tipo_forn = "EXTERNO"
                area_ha_raw = _gcol(row, "area(ha)", "área(ha)")
                try: area_ha = float(area_ha_raw) if area_ha_raw else None
                except: area_ha = None
                fazenda   = _gcol(row, "fazenda/origem", "fazenda") or None
                status_ct = _gcol(row, "status do contrato", "status") or None
                pre_ct    = _parse_bool(_gcol(row, "pre-contrato", "pré-contrato"))
                tem_bonif = _parse_bool(_gcol(row, "tem bonificacao", "tem bonificação"))
                tipo_bonus = (_gcol(row, "tipo bonificacao", "tipo bonificação") or "").upper() or None
                meta_bonus_raw = _gcol(row, "meta vol. bonus", "meta volume bonus", "meta volume bônus")
                try: meta_bonus = float(meta_bonus_raw) if meta_bonus_raw else None
                except: meta_bonus = None
                preco_bonus_raw = _gcol(row, "preco bonus", "preço bonus", "preço bônus")
                try: preco_bonus = float(preco_bonus_raw) if preco_bonus_raw else None
                except: preco_bonus = None

                # "Filiais Bonificação" é coluna OPCIONAL: o template .xlsx
                # distribuído não a tem. Mas `defaults` do update_or_create é
                # aplicado SEMPRE — se a chave entrasse incondicionalmente,
                # reimportar a planilha antiga APAGARIA, em silêncio, o vínculo
                # cadastrado na tela para todos os contratos do arquivo. Por
                # isso a chave só entra quando a coluna existe de fato.
                _COLS_FIL_BONUS = ("filiais bonificacao", "filiais bonificação",
                                   "filiais bonus", "filiais bônus")
                tem_col_fil_bonus = any(
                    str(k).strip().lower() in _COLS_FIL_BONUS for k in row.keys())

                defaults_ct = {
                        "numero_jur":        num_jur,
                        "tipo":              tipo,
                        "tipo_fornecimento": tipo_forn,
                        "pre_contrato":      pre_ct,
                        "data_inicio":       dt_ini or "2025-01-01",
                        "data_fim":          dt_fim or "2026-12-31",
                        "material_codigo":   mat_cod,
                        "material_descricao":mat_nome or None,
                        "unidade_medida":    um,
                        "preco_material":    preco,
                        "modalidade_transporte": modal,
                        "quantidade_contrato":   qtd_ct,
                        "fazenda":           fazenda,
                        "area_hectares":     area_ha,
                        "status_contrato":   status_ct or "Ativo",
                        "tem_frete":       _parse_bool(_gcol(row, "tem frete")),
                        "tem_colheita":    _parse_bool(_gcol(row, "tem colheita")),
                        "tem_estradas":    _parse_bool(_gcol(row, "tem estradas")),
                        "tem_bonificacao": tem_bonif,
                        "tipo_bonificacao":tipo_bonus if tem_bonif else None,
                        "meta_volume_bonus":meta_bonus if tem_bonif else None,
                        "preco_bonificacao":preco_bonus if tem_bonif else None,
                }
                if tem_col_fil_bonus:
                    brutos = _gcol(row, *_COLS_FIL_BONUS).replace(";", ",")
                    cods = sorted({x.strip() for x in brutos.split(",") if x.strip()})
                    # Código que não existe zera o bônus do contrato sem avisar
                    # (nunca casa com nenhum PedidoFilho.filial) — o validador
                    # do model não roda em update_or_create, então avisa aqui.
                    if cods:
                        existentes = set(Filial.objects.filter(pk__in=cods)
                                         .values_list("codigo", flat=True))
                        desconhecidos = [x for x in cods if x not in existentes]
                        if desconhecidos:
                            resultado["contratos"]["erros"].append(
                                f"Contrato {num_ct}: filial(is) de bonificação não "
                                f"cadastrada(s), ignorada(s): {', '.join(desconhecidos)}")
                            cods = [x for x in cods if x in existentes]
                    defaults_ct["filiais_bonificacao"] = (
                        ",".join(cods) if (cods and tem_bonif) else None)

                contrato, created = Contrato.objects.update_or_create(
                    fornecedor=forn, numero_contrato=num_ct,
                    defaults=defaults_ct,
                )
                if created: resultado["contratos"]["inseridos"] += 1
                else:       resultado["contratos"]["atualizados"] += 1

                if filial and filial != "nan":
                    num_ped = _gcol(row, "nr pedido sap", "n° pedido sap", "nº pedido sap",
                                    "nr pedido", "nº pedido") or None
                    pedido, _ = PedidoFilho.objects.get_or_create(
                        contrato=contrato, filial=filial,
                        defaults={"numero_pedido": num_ped}
                    )
                    for oc in ordem_cols_c:
                        ordens_raw = str(row.get(oc,"") or "").strip()
                        for num_ord in ordens_raw.replace(";",",").split(","):
                            num_ord = num_ord.strip()
                            if num_ord and num_ord != "nan":
                                try: num_ord = str(int(float(num_ord)))
                                except: pass
                                OrdemProducao.objects.get_or_create(pedido_filho=pedido, numero_ordem=num_ord)
    except Exception as e:
        resultado["contratos"]["erros"].append(f"Erro aba Contratos: {e}")

    total_erros = sum(len(v["erros"]) for v in resultado.values())
    return Response({"resultado": resultado, "total_erros": total_erros, "sucesso": total_erros == 0})
