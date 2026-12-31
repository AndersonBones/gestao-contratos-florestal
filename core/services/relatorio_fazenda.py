"""
Relatório completo da fazenda — botão "↓ Relatório da fazenda" da Operação de
Colheita (29/11/2026). Um Excel de UM projeto florestal (JUR), em abas:

- Resumo: o cadastro do projeto, os totais e os talhões por status;
- Talhões: a tabela do Dashboard, talhão a talhão;
- Notas: todas as notas da fazenda, com as colunas da abertura do talhão;
- Carregamento: as cargas apontadas no Portal de Campo, e o total por mês.

Nenhuma conta é feita aqui: os números vêm de dados_colheita, das notas do
_sgf_por_projeto e de linhas_carregamento — os mesmos da tela, para o Excel
nunca divergir dela.
"""
import io
import re
import unicodedata
from collections import OrderedDict
from datetime import date

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

_AZUL = "1F4E78"
_NUM = "#,##0.00"
_DATA = "DD/MM/YYYY"

# Aba Talhões: (título, largura, chave da linha do dashboard, formato).
_COLUNAS_TALHOES = [
    ("Talhão", 9, "talhao", None), ("Status", 14, "status", None),
    ("Área (ha)", 10, "area_ha", _NUM), ("Inv. (m³/ha)", 11, "volume_m3_ha", _NUM),
    ("Inventário (m³)", 13, "volume_m3", _NUM), ("Colhido (m³)", 12, "colhido_m3", _NUM),
    ("Arrastado (m³)", 13, "arrastado_m3", _NUM), ("Estoque (m³)", 12, "estoque_m3", _NUM),
    # Mesma ordem da tela (08/12/2026): transporte → bloqueio → faturamento.
    # Faturado = só notas entregues, como o card da tela: Faturado + Em trânsito
    # = o emitido; Vol. a faturar = Entregue − Faturado.
    ("Transportado (m³)", 15, "transportado_m3", _NUM), ("Transp. (m³/ha)", 13, "transportado_m3_ha", _NUM),
    ("% transportado", 13, "pct_transportado", _NUM), ("Saldo a transportar (m³)", 17, "saldo_m3", _NUM),
    ("Conversão", 11, "conversao", "0.000"),
    ("Bloqueio de transporte (%)", 16, "limite_transporte_efetivo", _NUM),
    ("Saldo liberado p/ transp. (m³)", 18, "saldo_ate_bloqueio_m3", _NUM),
    ("Bloqueado", 10, "bloqueado", None),
    ("Faturado (m³)", 13, "faturado_entregue_m3", _NUM), ("Em trânsito (m³)", 14, "em_transito_m3", _NUM),
    ("Notas em trânsito", 12, "notas_em_transito", "0"), ("Entregue (m³)", 13, "entregue_m3", _NUM),
    ("Vol. a faturar (m³)", 15, "diferenca_medicao_m3", _NUM),
]
# Colunas da aba Talhões que são somadas na linha Total.
_SOMA_TALHOES = {"area_ha", "volume_m3", "colhido_m3", "arrastado_m3", "estoque_m3", "transportado_m3",
                 "saldo_m3", "faturado_entregue_m3", "entregue_m3", "diferenca_medicao_m3", "em_transito_m3",
                 "notas_em_transito"}


def _cabecalho(ws, colunas, linha=1):
    for i, (titulo, largura) in enumerate(colunas, 1):
        c = ws.cell(row=linha, column=i, value=titulo)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=_AZUL)
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = largura
    # Em texto: ws.cell(...) criaria a linha seguinte, e o append pularia uma.
    ws.freeze_panes = f"A{linha + 1}"


def _negrito(ws, linha):
    for c in ws[linha]:
        c.font = Font(bold=True)


def _vazio(ws, texto):
    ws.append([texto])
    ws.cell(row=ws.max_row, column=1).font = Font(italic=True, color="666666")


def _nome_arquivo(j):
    base = f"Relatorio fazenda {j.fazenda or ''} {j.numero_jur} {timezone.localdate():%Y-%m-%d}"
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9\- ]", "", base)).strip() + ".xlsx"


def _aba_resumo(ws, j, faz, rotulos, codigo, origem):
    ws.title = "Resumo"
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 26
    ws.column_dimensions["C"].width = 14
    ws.append(["Relatório completo da fazenda"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Gerado em {timezone.localtime():%d/%m/%Y %H:%M}"])
    ws["A2"].font = Font(italic=True, color="666666")
    ws.append([])
    cadastro = [
        ("Projeto Florestal (JUR)", j.numero_jur, None),
        ("Fazenda", j.fazenda, None),
        ("Fomentado", j.nome_fomentado, None),
        ("Fornecedor", j.fornecedor.nome if j.fornecedor_id else None, None),
        ("Projeto no SGF", f"{codigo} ({origem})" if codigo else "não encontrado", None),
        ("Início", j.data_inicio, _DATA),
        ("Fim", j.data_fim, _DATA),
        ("Bloqueio de transporte padrão (%)", j.limite_transporte_pct, _NUM),
    ]
    _bloco(ws, "Cadastro", cadastro)
    t = faz["totais"] if faz else {}
    totais = [
        ("Talhões", t.get("talhoes"), "0"),
        ("Talhões bloqueados para transporte", t.get("bloqueados"), "0"),
        ("Área (ha)", t.get("area_ha"), _NUM),
        ("Inventário (m³)", t.get("volume_m3"), _NUM),
        ("Colhido (m³)", t.get("colhido_m3"), _NUM),
        ("Arrastado (m³)", t.get("arrastado_m3"), _NUM),
        ("Estoque (m³)", t.get("estoque_m3"), _NUM),
        ("Transportado (m³)", t.get("transportado_m3"), _NUM),
        ("% transportado", t.get("pct_transportado"), _NUM),
        ("Saldo a transportar (m³)", t.get("saldo_m3"), _NUM),
        ("Faturado (m³)", t.get("faturado_entregue_m3"), _NUM),
        ("Entregue (m³)", t.get("entregue_m3"), _NUM),
        ("Vol. a faturar (m³)", t.get("diferenca_medicao_m3"), _NUM),
        ("Em trânsito (m³)", t.get("em_transito_m3"), _NUM),
        ("Notas em trânsito", t.get("notas_em_transito"), "0"),
        ("Conversão (inventário ÷ transportado)", t.get("conversao"), "0.000"),
    ]
    ws.append([])
    _bloco(ws, "Totais", totais)
    ws.append([])
    ws.append(["Talhões por status", "Talhões", "Área (ha)"])
    _negrito(ws, ws.max_row)
    contagem = OrderedDict((k, [0, 0.0]) for k in rotulos)
    for l in (faz["talhoes"] if faz else []):
        c = contagem.setdefault(l["status"], [0, 0.0])
        c[0] += 1
        c[1] += l["area_ha"] or 0.0
    for k, (n, area) in contagem.items():
        ws.append([rotulos.get(k, k), n, round(area, 2)])
        ws.cell(row=ws.max_row, column=3).number_format = _NUM


def _bloco(ws, titulo, linhas):
    ws.append([titulo])
    _negrito(ws, ws.max_row)
    for rotulo, valor, fmt in linhas:
        ws.append([rotulo, valor])
        if fmt and valor is not None:
            ws.cell(row=ws.max_row, column=2).number_format = fmt
            ws.cell(row=ws.max_row, column=2).alignment = Alignment(horizontal="right")


def _aba_talhoes(ws, faz, rotulos):
    ws.title = "Talhões"
    _cabecalho(ws, [(t, w) for t, w, _k, _f in _COLUNAS_TALHOES])
    linhas = faz["talhoes"] if faz else []
    if not linhas:
        _vazio(ws, "Projeto sem inventário de talhões.")
        return
    for l in linhas:
        valores = []
        for _t, _w, chave, _f in _COLUNAS_TALHOES:
            v = l.get(chave)
            if chave == "status":
                v = rotulos.get(v, v)
            elif chave == "bloqueado":
                v = "Sim" if v else "Não"
            valores.append(v)
        ws.append(valores)
    t = faz["totais"]
    ws.append([f"Total · {len(linhas)} talhão(ões)"] + [
        t.get(chave) if chave in _SOMA_TALHOES or chave in ("pct_transportado", "conversao") else None
        for _t, _w, chave, _f in _COLUNAS_TALHOES[1:]])
    _negrito(ws, ws.max_row)
    for i, (_t, _w, _k, fmt) in enumerate(_COLUNAS_TALHOES, 1):
        if fmt:
            for r in range(2, ws.max_row + 1):
                ws.cell(row=r, column=i).number_format = fmt
    ws.auto_filter.ref = f"A1:{get_column_letter(len(_COLUNAS_TALHOES))}{ws.max_row - 1}"


def _aba_notas(ws, notas_por_talhao):
    from core.views.florestal import (_ORDEM_STATUS, CAB_NOTAS, NOTAS_DATAS, NOTAS_NUMEROS,
                                      NOTAS_SOMAS, valores_nota)
    ws.title = "Notas"
    cab = [("Talhão", 9)] + CAB_NOTAS
    _cabecalho(ws, cab)
    notas = sorted(((talhao, n) for talhao, lista in notas_por_talhao.items() for n in lista),
                   key=lambda x: (x[0], _ORDEM_STATUS.get(x[1]["status"], 9), x[1]["data_nf"] or date.min,
                                  x[1]["nota"]))
    if not notas:
        _vazio(ws, "Nenhuma nota desta fazenda na ZSD033N.")
        return
    hoje = date.today()
    for talhao, n in notas:
        ws.append([talhao] + valores_nota(n, hoje))
    ultima = ws.max_row
    total = [None] * len(cab)
    total[0] = f"Total · {len(notas)} nota(s)"
    for i in NOTAS_SOMAS:
        col = get_column_letter(i + 2)          # +1 da coluna Talhão, +1 da base 1
        total[i + 1] = f"=SUM({col}2:{col}{ultima})"
    ws.append(total)
    _negrito(ws, ws.max_row)
    for r in range(2, ws.max_row + 1):
        for i in NOTAS_DATAS:
            ws.cell(row=r, column=i + 2).number_format = _DATA
        for i in NOTAS_NUMEROS:
            ws.cell(row=r, column=i + 2).number_format = _NUM
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cab))}{ultima}"


def _aba_carregamento(ws, linhas):
    ws.title = "Carregamento"
    cab = [("Data", 11), ("Hora", 7), ("Talhão", 9), ("NF", 16), ("Cliente", 34), ("Placa", 10),
           ("Volume NF (m³)", 14), ("Volume entregue (m³)", 14), ("NF", 12), ("Apontamento", 14),
           ("Operador", 22), ("Romaneio SGF (CEM)", 12), ("Romaneio SAP (ZSD033N)", 15),
           ("Romaneio ZCP015", 15), ("Entrega", 11), ("Transportadora (ZCP015)", 30), ("Placa (ZCP015)", 11)]
    _cabecalho(ws, cab)
    if not linhas:
        _vazio(ws, "Nenhuma carga apontada no Portal de Campo para esta fazenda.")
        return
    for l in sorted(linhas, key=lambda x: x["quando"]):
        ws.append([l["dia"], l["quando"].strftime("%H:%M"), l["talhao"], l["nf"], l["cliente"], l["placa"],
                   round(l["m3"], 3), l.get("vol_entregue_m3"),
                   "Entregue" if l["entregue"] else "Em trânsito", l["situacao"],
                   l["operador"], l.get("romaneio_sgf"), l.get("romaneio_sap"), l.get("romaneio_zcp015"),
                   l.get("data_entrega"), l.get("transportadora_zcp015"), l.get("placa_zcp015")])
    ultima = ws.max_row
    ws.append([f"Total · {len(linhas)} carga(s)"] + [None] * 5 + [f"=SUM(G2:G{ultima})", f"=SUM(H2:H{ultima})"])
    _negrito(ws, ws.max_row)
    for r in range(2, ws.max_row + 1):
        ws.cell(row=r, column=1).number_format = _DATA
        ws.cell(row=r, column=7).number_format = _NUM
        ws.cell(row=r, column=8).number_format = _NUM
        ws.cell(row=r, column=15).number_format = _DATA
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cab))}{ultima}"

    # Por mês, logo ao lado: a mesma soma da aba Carregamento da tela.
    meses = OrderedDict()
    for l in sorted(linhas, key=lambda x: x["mes"]):
        m = meses.setdefault(l["mes"], {"cargas": 0, "m3": 0.0, "entregue": 0.0, "transito": 0.0})
        m["cargas"] += 1
        m["m3"] += l["m3"]
        m["entregue" if l["entregue"] else "transito"] += l["m3"]
    col0 = len(cab) + 2
    for i, (titulo, largura) in enumerate([("Mês", 9), ("Cargas", 8), ("Volume (m³)", 13),
                                           ("Entregue (m³)", 13), ("Em trânsito (m³)", 15)]):
        c = ws.cell(row=1, column=col0 + i, value=titulo)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=_AZUL)
        ws.column_dimensions[get_column_letter(col0 + i)].width = largura
    for r, (mes, m) in enumerate(meses.items(), 2):
        for i, v in enumerate([f"{mes[5:]}/{mes[:4]}", m["cargas"], round(m["m3"], 3),
                               round(m["entregue"], 3), round(m["transito"], 3)]):
            c = ws.cell(row=r, column=col0 + i, value=v)
            if i >= 2:
                c.number_format = _NUM


def montar(j):
    """(bytes do .xlsx, nome do arquivo) do relatório completo do JUR `j`."""
    from core.models import InventarioTalhao
    from core.services.carregamento import linhas_carregamento
    from core.views.florestal import _projeto_sgf_do_jur, _sgf_por_projeto, dados_colheita

    sgf = _sgf_por_projeto(com_notas=True)
    dados = dados_colheita(j.id, sgf=sgf)
    faz = dados["fazendas"][0] if dados["fazendas"] else None
    codigo, origem = _projeto_sgf_do_jur(j, sgf)
    rotulos = dict(InventarioTalhao.STATUS)

    wb = Workbook()
    _aba_resumo(wb.active, j, faz, rotulos, codigo, origem)
    _aba_talhoes(wb.create_sheet(), faz, rotulos)
    _aba_notas(wb.create_sheet(), sgf.get(codigo, {}).get("notas", {}) if codigo else {})
    _aba_carregamento(wb.create_sheet(), [l for l in linhas_carregamento(sgf) if l["jur_id"] == j.id])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), _nome_arquivo(j)
