"""
Excel do Portal de Campo (12/12/2026, como as exportações da Colheita do
desktop): as cargas de um talhão (abertura do talhão) e o relatório do
dashboard (talhões como na tela + todas as cargas das fazendas escolhidas).
O navegador baixa o arquivo; nada fica gravado no servidor.
"""
from datetime import date
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .calculo import DESTINOS

_CAB = PatternFill("solid", fgColor="1F7A57")
_GRUPO = PatternFill("solid", fgColor="E6F2EC")
NUM, PCT, DATA, DATA_HORA = "#,##0.00", '0.0"%"', "dd/mm/yyyy", "dd/mm/yyyy hh:mm"


def resposta_xlsx(conteudo, nome):
    r = HttpResponse(conteudo, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="{nome}"'
    return r


def _salvar(wb):
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _local(dt):
    """O Excel não aceita data com fuso: hora local, sem o fuso."""
    return timezone.localtime(dt).replace(tzinfo=None) if dt else None


def _data(txt):
    try:
        return date.fromisoformat(str(txt)[:10]) if txt else None
    except ValueError:
        return None


def _rotulo_destino(destino):
    return dict(DESTINOS).get(destino, "todos")


def _planilha(ws, titulo, colunas, linhas, grupos=()):
    """colunas: [(cabeçalho, largura, formato)]; linhas: listas de valores;
    grupos: índices das linhas a destacar (linha da fazenda)."""
    ws.append([titulo])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append([c[0] for c in colunas])
    for i, (_cab, larg, _fmt) in enumerate(colunas, 1):
        cel = ws.cell(row=3, column=i)
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = _CAB
        cel.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = larg
    for n, valores in enumerate(linhas):
        ws.append(valores)
        r = ws.max_row
        for i, (_cab, _larg, fmt) in enumerate(colunas, 1):
            if fmt:
                ws.cell(row=r, column=i).number_format = fmt
            if n in grupos:
                ws.cell(row=r, column=i).fill = _GRUPO
                ws.cell(row=r, column=i).font = Font(bold=True)
    ws.freeze_panes = "A4"
    if linhas:
        ws.auto_filter.ref = f"A3:{get_column_letter(len(colunas))}{ws.max_row}"


# Uma linha por carga com o caminho inteiro (12/12/2026, pedido do usuário:
# "tudo necessário no relatório, sem cruzar bases"): SGF → nota (ZSD033N) →
# entrada (ZCP015 ou cliente) → apontamento e logística.
_COL_CARGAS = [
    ("Fazenda", 26, None), ("Talhão", 9, None), ("Talhão do SGF", 9, None),
    # SGF
    ("Romaneio SGF (CEM)", 12, None), ("Carregamento", 16, DATA_HORA),
    # nota (ZSD033N)
    ("NF", 16, None), ("Data NF", 11, DATA), ("Romaneio SAP (ZSD033N)", 15, None),
    ("Destino", 9, None), ("Cliente", 30, None), ("Volume NF (m³)", 13, NUM),
    # entrega
    ("Situação da NF", 16, None), ("Entrega", 11, DATA), ("Hora pesagem", 9, None),
    ("Volume entregue (m³)", 13, NUM), ("Diferença entregue − NF (m³)", 14, NUM),
    ("Romaneio ZCP015", 15, None), ("Filial de entrada", 18, None),
    ("Transportadora (ZCP015)", 28, None), ("Placa (ZCP015)", 11, None), ("Peso líquido (t)", 12, NUM),
    # campo e logística
    ("Apontamento", 20, None), ("Operador", 22, None), ("Apontado em", 16, DATA_HORA),
    ("Talhão apontado", 10, None), ("Placa apontada", 11, None),
    # caminhão do LogBio (13/12/2026): o da viagem da nota e se a apontada era outra
    ("Placa (LogBio)", 11, None), ("Carreta (LogBio)", 11, None), ("Capacidade (m³)", 11, NUM),
    ("Placa ≠ LogBio", 9, None),
    ("Logística (LogBio)", 18, None), ("Logística desde", 16, DATA_HORA),
    ("Observação", 34, None),
]


def _linha_carga(l):
    c, a = l["carga"], l["apontamento"]
    obs = []
    if l["complemento"]:
        obs.append("nota de complemento")
    if c.avulsa:
        obs.append("fora do SGF")
    if l["veio_de"]:
        obs.append(f"veio do talhão {l['veio_de']}")
    if l["foi_para"]:
        obs.append(f"foi para o talhão {l['foi_para']}")
    if a is not None and a.origem == "HISTORICO":
        apont, operador, quando = "Histórico (nota já entregue)", "", None
    elif a is not None:
        apont = a.get_situacao_display()
        operador = a.operador.get_full_name() or a.operador.username
        quando = _local(a.apontado_em)
    else:
        apont, operador, quando = ("Não se aponta" if l["complemento"] else "A apontar"), "", None
    v, p = c.viagem, c.pesagem_fs or {}
    entregue, nf = c.volume_entregue_m3, c.volume_nf_m3
    return [c.fazenda.nome, l["talhao"], c.talhao_sgf,
            c.romaneio_sgf or None, _local(c.data_carregamento),
            c.numeros_nf, _data(c.data_nf), c.romaneio_sap or None,
            ("FS" if l["fs"] else "Cliente") if c.notas else "", c.cliente, nf,
            l["sit"][0], _data(l["entrega"]), p.get("hora"),
            entregue, round(entregue - nf, 3) if entregue is not None and nf is not None else None,
            c.romaneio_zcp015 or None, c.filial_entrada or None,
            p.get("transportadora"), p.get("placa"), p.get("peso_t"),
            apont, operador, quando,
            a.talhao_apontado if a is not None else "", (a.placa or None) if a is not None else None,
            (v.get("placa") or None) if v else None, ((v.get("veiculo") or {}).get("carreta") or None) if v else None,
            (v.get("veiculo") or {}).get("capacidade_m3") if v else None,
            ("Sim" if a.placa_fora_logbio else "") if a is not None else "",
            v["status"] if v else "",
            _local(v["desde"]) if v else None, "; ".join(obs)]


def xlsx_talhao(fazenda, talhao, linhas, destino=""):
    wb = Workbook()
    ws = wb.active
    ws.title = f"Talhão {talhao}"[:31]
    titulo = (f"Talhão {talhao} · {fazenda.nome} ({fazenda.numero_jur}) · destino: {_rotulo_destino(destino)} · "
              f"gerado em {timezone.localtime():%d/%m/%Y %H:%M}")
    _planilha(ws, titulo, _COL_CARGAS, [_linha_carga(l) for l in linhas])
    return _salvar(wb)


_COL_TALHOES = [
    ("Fazenda", 26, None), ("Talhão", 9, None), ("Status", 14, None), ("Área (ha)", 10, NUM),
    ("Inventário (m³)", 13, NUM), ("Colhido (m³)", 12, NUM), ("Arrastado (m³)", 12, NUM), ("Estoque (m³)", 12, NUM),
    ("Transportado (m³)", 14, NUM), ("% transp.", 9, PCT), ("Saldo a transportar (m³)", 14, NUM),
    ("Conversão", 10, "0.000"), ("Bloqueio (%)", 10, PCT), ("Liberado até o bloqueio (m³)", 14, NUM),
    ("Apontamento", 12, None), ("Cargas conferidas", 10, "0"), ("Cargas a conferir", 10, "0"),
    ("Faturado (m³)", 13, NUM), ("Notas em aberto (m³)", 13, NUM), ("A faturar (m³)", 13, NUM),
]


_COL_PENDENCIAS = [
    ("Causa", 22, None), ("Pista (desktop)", 60, None), ("Fazenda", 22, None), ("Talhão", 9, None),
    ("NF", 12, None), ("Data NF", 11, DATA), ("Carregamento", 16, DATA_HORA), ("Dias", 7, None),
    ("Romaneio SAP", 13, None), ("Romaneio SGF", 12, None), ("Tipo", 8, None), ("Destino / cliente", 26, None),
    ("Volume NF (m³)", 13, NUM), ("Apontada no campo", 12, None),
]


def xlsx_pendencias(linhas, dias):
    """Notas pendentes (13/12/2026): o que está na tela, para cobrar a
    filial ou conferir a Medição Clientes."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Notas pendentes"
    titulo = (f"Notas pendentes (carregadas há mais de {dias} dias) · "
              f"gerado em {timezone.localtime():%d/%m/%Y %H:%M}")
    _planilha(ws, titulo, _COL_PENDENCIAS, [[
        l["rotulo"], l["texto"], l["carga"].fazenda.nome, l["carga"].talhao_sgf, l["carga"].numeros_nf,
        _data(l["carga"].data_nf), _local(l["carga"].data_carregamento), l["dias"], l["carga"].romaneio_sap,
        l["carga"].romaneio_sgf, "FS" if l["fs"] else "Cliente", l["carga"].cliente, l["carga"].volume_nf_m3,
        "Sim" if l["apontada"] else "Não"] for l in linhas])
    return _salvar(wb)


def xlsx_dashboard(blocos, totais, cargas, destino=""):
    wb = Workbook()
    ws = wb.active
    ws.title = "Talhões"
    linhas, grupos = [], set()
    for b in blocos:
        f, x = b["fazenda"], b["totais"]
        grupos.add(len(linhas))
        linhas.append([f"{f.nome} ({f.numero_jur})", "", f"{x['talhoes']} talhão(ões)", x["area_ha"], x["volume_m3"],
                       x["colhido_m3"], x["arrastado_m3"], x["estoque_m3"], x["transportado_m3"], x["pct"],
                       x["saldo_m3"], x["conversao"], f.limite_transporte_pct, x["saldo_liberado_m3"],
                       f"{x['bloqueados']} bloq." if x["bloqueados"] else "", x["apont"]["conferidas"],
                       x["apont"]["campo"], x["faturado_entregue_m3"], x["em_transito_m3"], x["diferenca_medicao_m3"]])
        for l in b["linhas"]:
            sem_limite = l.get("limite_transporte_efetivo") is None
            linhas.append([f.nome, l.get("talhao"), l.get("rotulo_status"), l.get("area_ha"), l.get("volume_m3"),
                           l.get("colhido_m3"), l.get("arrastado_m3"), l.get("estoque_m3"), l.get("transportado_m3"),
                           l.get("pct_transportado"), l.get("saldo_m3"), l.get("conversao"),
                           l.get("limite_transporte_efetivo"), l.get("saldo_ate_bloqueio_m3"),
                           "Sem limite" if sem_limite else "Bloqueado" if l.get("bloqueado") else "Liberado",
                           l["apont"]["conferidas"], l["apont"]["campo"], l.get("faturado_entregue_m3"),
                           l.get("em_transito_m3"), l.get("diferenca_medicao_m3")])
    titulo = (f"Operação de Colheita · destino: {_rotulo_destino(destino)} · "
              f"gerado em {timezone.localtime():%d/%m/%Y %H:%M}")
    if destino:
        titulo += " · inventário, saldo, conversão e bloqueio são do talhão inteiro"
    _planilha(ws, titulo, _COL_TALHOES, linhas, grupos)
    ws.append([])
    ws.append(["Total", "", f"{totais['talhoes']} talhão(ões)", totais["area_ha"], totais["volume_m3"],
               totais["colhido_m3"], totais["arrastado_m3"], totais["estoque_m3"], totais["transportado_m3"],
               totais["pct"], totais["saldo_m3"], totais["conversao"], None, totais["saldo_liberado_m3"],
               f"{totais['bloqueados']} bloq." if totais["bloqueados"] else "", totais["apont"]["conferidas"],
               totais["apont"]["campo"], totais["faturado_entregue_m3"], totais["em_transito_m3"],
               totais["diferenca_medicao_m3"]])
    r = ws.max_row
    for i, (_c, _l, fmt) in enumerate(_COL_TALHOES, 1):
        ws.cell(row=r, column=i).font = Font(bold=True)
        if fmt:
            ws.cell(row=r, column=i).number_format = fmt

    _planilha(wb.create_sheet("Cargas"), f"Cargas · destino: {_rotulo_destino(destino)}",
              _COL_CARGAS, [_linha_carga(l) for l in cargas])
    return _salvar(wb)
