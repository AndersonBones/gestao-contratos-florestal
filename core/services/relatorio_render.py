"""
Renderização do relatório de Faturamento por fornecedor.

`montar_html` é o ÚNICO renderizador de HTML do relatório: o mesmo retorno
alimenta a tela (aba Faturamento), a prévia do modal de envio e o corpo do
e-mail. Não existem duas implementações para manter sincronizadas — divergir
entre o que se revisa e o que se envia seria o pior tipo de bug num documento
que sai da empresa.

PDF e XLSX têm emissores próprios porque são MÍDIAS diferentes, não layouts
diferentes: partem da mesma árvore (core/services/relatorio_faturamento.py) e
da mesma semântica de colunas.

Sobre o CSS: fica embutido no próprio HTML, como constante deste módulo, e não
no frontend/src/styles.css. Cliente de e-mail não carrega folha de estilo
externa, então CSS no styles.css só serviria à tela e recriaria a duplicação
que este módulo existe para evitar. Classes (e não style= por célula) porque o
HTML de um fornecedor grande tem milhares de células, e o inline repetido
multiplicaria por várias vezes o tamanho da string que se monta, cacheia e
injeta no DOM.
"""

from reportlab.lib import colors

from core.services import tema

_INDENT_PX = 10   # recuo por nível — curto de propósito: níveis muito afastados
                  # quebram a leitura em tela estreita e no celular

# Cores vindas de core/services/tema.py — o mesmo lugar que alimenta o PDF, o
# corpo do e-mail e as planilhas. Chaves de CSS precisam ser dobradas ({{ }}) por
# ser f-string.
ESTILO = f"""
<style>
.rfat{{font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;font-size:12px;color:{tema.TEXTO}}}
.rfat h2{{font-size:15px;margin:0 0 2px}}
.rfat h3{{font-size:12px;margin:16px 0 4px;color:{tema.TITULO_SECAO};text-transform:uppercase;letter-spacing:.04em}}
.rfat .sub{{font-size:11px;color:{tema.TEXTO_SECUNDARIO};margin:0 0 10px}}
.rfat table{{border-collapse:collapse;width:100%;margin-bottom:6px}}
.rfat th{{background:{tema.CABECALHO_FUNDO};color:{tema.CABECALHO_TEXTO};font-weight:600;font-size:10px;
  text-align:right;padding:5px 7px;white-space:nowrap}}
.rfat th.l{{text-align:left}}
.rfat td{{padding:4px 7px;text-align:right;white-space:nowrap;border-bottom:1px solid {tema.DIVISORIA}}}
.rfat td.l{{text-align:left}}
.rfat tr.tot td{{font-weight:700;background:{tema.TOTAL_FUNDO};border-top:2px solid {tema.TOTAL_BORDA}}}
/* Linhas de agrupamento: quanto mais alto o nivel, mais escura a faixa e mais
   pesado o texto — e' o que faz a tabela ser lida como dinamica do Excel, em
   vez de uma lista plana. A linha de nota (n4) fica sem fundo, para o detalhe
   nao competir com os subtotais. Nao definir `color` aqui: senao venceria o
   .neg por especificidade e o negativo deixaria de sair em vermelho. */
.rfat tr.n0 td{{background:{tema.FUNDO_NIVEL[0]};font-weight:700;border-top:1.5px solid {tema.TOTAL_BORDA}}}
.rfat tr.n1 td{{background:{tema.FUNDO_NIVEL[1]};font-weight:600}}
.rfat tr.n2 td{{background:{tema.FUNDO_NIVEL[2]};font-weight:600}}
.rfat tr.n3 td{{background:{tema.FUNDO_NIVEL[3]};font-weight:500}}
.rfat tr.n0 td.l{{color:{tema.TITULO_SECAO}}}
.rfat tr.n1 td.l{{color:{tema.TITULO_SECAO}}}
.rfat tr.n2 td.l{{color:{tema.TEXTO_SECUNDARIO}}}
.rfat tr.n3 td.l{{color:{tema.TEXTO_SECUNDARIO}}}
.rfat tr.n4 td.l{{color:{tema.TEXTO_TERCIARIO}}}
.rfat .neg{{color:{tema.NEGATIVO}}}
.rfat .rodape{{font-size:10px;color:{tema.TEXTO_SECUNDARIO};margin:10px 0 0;line-height:1.5}}
</style>
"""

_MESES = ["", "janeiro", "fevereiro", "março", "abril", "maio", "junho",
          "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]

# O PDF imprime duas notas por linha para caber em menos paginas. Quem recebe
# nao tem como adivinhar isso, entao a ordem de leitura vai escrita na propria
# tabela. So' o PDF usa esse arranjo — no HTML cada nota ocupa uma linha.
LEGENDA_DUAS_NOTAS = (
    "Cada linha traz DUAS notas fiscais, lado a lado: leia a da esquerda, "
    "depois a da direita, e siga para a linha de baixo."
)

NOTA_NEGATIVOS = (
    "Volume à Faturar negativo indica faturamento à frente da entrega (nota "
    "emitida acima do volume já entregue). Saldo negativo indica volume "
    "entregue acima do contratado."
)


# -- Formatação ---------------------------------------------------------------

def _num(v, casas=2):
    """Formato brasileiro: 1.234,56. Zero vira travessão, para a tabela respirar."""
    if not v:
        return "—"
    txt = f"{abs(v):,.{casas}f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return f"-{txt}" if v < 0 else txt


def _cel(v, casas=2):
    """Célula numérica: destaca negativo em vermelho (mesma regra da tela)."""
    txt = _num(v, casas)
    return f'<td class="neg">{txt}</td>' if v and v < 0 else f"<td>{txt}</td>"


def _data(d):
    if not d:
        return "—"
    if isinstance(d, str):          # ISO vindo do agregado de notas fiscais
        partes = d.split("-")
        return f"{partes[2]}/{partes[1]}/{partes[0]}" if len(partes) == 3 else d
    return d.strftime("%d/%m/%Y")


def rotulo_contrato(c):
    """
    "N0382 · Cavaco de Eucalipto" — como o contrato é identificado onde só o
    número apareceria.

    O número JUR sozinho não diz nada para quem recebe: o mesmo fornecedor tem
    contratos de materiais diferentes, e é o material que explica por que os
    volumes de dois contratos não se comparam. As Tabelas 1 já trazem o material
    em coluna própria; isto cobre os cabeçalhos e as linhas de subtotal, que até
    agora traziam só o número.
    """
    numero = c.numero_jur or c.numero_contrato or "—"
    return f"{numero} · {c.material}" if c.material else numero


def _esc(txt):
    return (str(txt or "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _rotulo_periodo(periodo):
    """
    Rótulo do período, usado em TODO lugar: título da tela, dos PDFs, nome dos
    arquivos, assunto e corpo do e-mail.

    `periodo` pode trazer vários meses ("6,7") desde que a tela de Gestão de
    Contratos ganhou seleção múltipla. Até 01/10/2026 esta função fazia
    `int(mes)` no valor cru e derrubava o bloco da tela com ValueError.

    Meses contíguos viram intervalo ("Janeiro a Junho/2026") porque a forma
    extensa não cabe num assunto de e-mail nem num nome de arquivo; soltos são
    listados ("Junho e Agosto/2026"), que é a única forma honesta de dizê-los.
    """
    from core.views.romaneios import meses_de_texto

    ano = periodo.get("exercicio")
    meses = sorted(meses_de_texto(periodo.get("periodo")))

    if meses and ano:
        nomes = [_MESES[m] for m in meses]
        if len(meses) == 1:
            rotulo = nomes[0]
        elif meses == list(range(meses[0], meses[-1] + 1)) and len(meses) > 2:
            rotulo = f"{nomes[0]} a {nomes[-1]}"
        else:
            rotulo = " e ".join([", ".join(nomes[:-1]), nomes[-1]]) if len(nomes) > 1 else nomes[0]
        return f"{rotulo}/{ano}"
    if ano:
        return str(ano)
    return "histórico completo"


def _nivel(texto, nivel):
    """Primeira coluna de T2/T3: recuo proporcional ao nível da hierarquia."""
    return (f'<td class="l" style="padding-left:{7 + nivel * _INDENT_PX}px">'
            f"{_esc(texto)}</td>")


# -- Tabelas ------------------------------------------------------------------

def _tabela1(rel):
    """Totais por contrato — histórico completo, ignora o filtro de período."""
    cabecalhos = ["Nº JUR", "Fazenda", "Material", "Vigência", "Vol. Contrato",
                  "Vol. Entregue", "Vol. Saldo", "Vol. Faturado",
                  "Vol. à Faturar", "Valor Faturado", "Valor a Faturar", "Preço",
                  "Antecipação", "Compensado", "Saldo a Compensar"]
    ths = "".join(f'<th class="l">{h}</th>' if i < 4 else f"<th>{h}</th>"
                  for i, h in enumerate(cabecalhos))

    linhas = []
    for c in rel.contratos:
        vig = f"{_data(c.data_inicio)} a {_data(c.data_fim)}"
        linhas.append(
            "<tr>"
            f'<td class="l">{_esc(c.numero_jur or "—")}</td>'
            f'<td class="l">{_esc(c.fazenda or "—")}</td>'
            f'<td class="l">{_esc(c.material)}</td>'
            f'<td class="l">{vig}</td>'
            f"{_cel(c.volume_contrato)}{_cel(c.total_historico.entregue)}"
            f"{_cel(c.saldo)}{_cel(c.total_historico.fiscal)}"
            f"{_cel(c.total_historico.a_faturar)}{_cel(c.valor_faturado)}"
            f"{_cel(c.valor_a_faturar)}{_cel(c.preco)}"
            f"{_cel(c.antecipacao)}{_cel(c.compensado)}"
            f"{_cel(c.saldo_antecipacao)}"
            "</tr>"
        )

    total = (
        '<tr class="tot">'
        '<td class="l" colspan="4">TOTAL</td>'
        f"{_cel(rel.volume_contrato)}{_cel(rel.total_historico.entregue)}"
        f"{_cel(rel.volume_contrato - rel.total_historico.entregue)}"
        f"{_cel(rel.total_historico.fiscal)}{_cel(rel.total_historico.a_faturar)}"
        f"{_cel(rel.valor_faturado)}{_cel(rel.valor_a_faturar)}<td>—</td>"
        f"{_cel(rel.antecipacao)}{_cel(rel.compensado)}"
        f"{_cel(rel.saldo_antecipacao)}"
        "</tr>"
    )
    return (f"<h3>Tabela 1 — Totais por contrato (histórico completo)</h3>"
            f"<table><thead><tr>{ths}</tr></thead>"
            f"<tbody>{''.join(linhas)}{total}</tbody></table>")


def _tabela2(c, rotulo_periodo):
    """Contrato > filial > pedido > transportadora, no período filtrado."""
    ths = ('<th class="l">Contrato / Filial / Pedido / Transportadora</th>'
           "<th>Entregue</th><th>Fiscal</th><th>a Faturar</th>")

    def linha(rotulo, nivel, m):
        return (f'<tr class="n{nivel}">{_nivel(rotulo, nivel)}'
                f"{_cel(m.entregue)}{_cel(m.fiscal)}{_cel(m.a_faturar)}</tr>")

    linhas = [linha(f"CONTRATO {rotulo_contrato(c)}", 0, c.total_periodo)]
    for f in c.filiais:
        linhas.append(linha(f.rotulo, 1, f.metricas))
        for p in f.pedidos:
            linhas.append(linha(f"Pedido {p.numero_pedido}", 2, p.metricas))
            for t in p.transportadoras:
                linhas.append(linha(t.rotulo, 3, t.metricas))

    return (f"<h3>Tabela 2 — {_esc(rotulo_contrato(c))} · "
            f"{rotulo_periodo}</h3>"
            f"<table><thead><tr>{ths}</tr></thead>"
            f"<tbody>{''.join(linhas)}</tbody></table>")


def _tabela3(c, rotulo_periodo):
    """
    Mesma hierarquia da Tabela 2, descendo até a nota fiscal.

    Cada nível de agrupamento (contrato, filial, pedido, transportadora) traz o
    SUBTOTAL do seu grupo, como numa tabela dinâmica do Excel: as colunas de
    identificação da nota (NFe e data) ficam vazias, porque não existem no
    nível agregado, e as três de volume mostram a soma. Assim dá para conferir
    o fechamento em qualquer nível sem somar as notas na mão.
    """
    ths = ('<th class="l">Contrato / Filial / Pedido / Transportadora</th>'
           "<th>NFe</th><th>Dt. Pesagem Inicial</th><th>Volume Fiscal</th>"
           "<th>Volume Entregue</th><th>Volume a faturar</th>")

    def subtotal(rotulo, nivel, m):
        return (f'<tr class="n{nivel}">{_nivel(rotulo, nivel)}'
                "<td></td><td></td>"
                f"{_cel(m.fiscal)}{_cel(m.entregue)}{_cel(m.a_faturar)}</tr>")

    linhas = [subtotal(f"CONTRATO {rotulo_contrato(c)}", 0, c.total_periodo)]
    for f in c.filiais:
        linhas.append(subtotal(f.rotulo, 1, f.metricas))
        for p in f.pedidos:
            linhas.append(subtotal("Pedido " + p.numero_pedido, 2, p.metricas))
            for t in p.transportadoras:
                linhas.append(subtotal(t.rotulo, 3, t.metricas))
                for n in t.notas:
                    linhas.append(
                        f'<tr class="n4">{_nivel("", 4)}'
                        f'<td>{_esc(n.nr_nota_fiscal)}</td>'
                        f"<td>{_data(n.data_pesagem)}</td>"
                        f"{_cel(n.metricas.fiscal)}{_cel(n.metricas.entregue)}"
                        f"{_cel(n.metricas.a_faturar)}</tr>")

    return (f"<h3>Tabela 3 — {_esc(rotulo_contrato(c))} · "
            f"por nota fiscal · {rotulo_periodo}</h3>"
            f"<table><thead><tr>{ths}</tr></thead>"
            f"<tbody>{''.join(linhas)}</tbody></table>")


# -- Ponto de entrada ---------------------------------------------------------

def montar_html(rel, incluir_estilo=True):
    """
    HTML do relatório de um fornecedor. Consumido, sem nenhuma variação de
    conteúdo, pela tela (bloco expandido) e pela prévia do modal. O que o
    fornecedor recebe sai desta mesma árvore, mas como anexo (montar_pdf /
    montar_xlsx) — o corpo do e-mail não leva esta tabela.

    `incluir_estilo=False` só para embutir num documento que já traz o <style>.
    """
    rotulo = _rotulo_periodo(rel.periodo)
    partes = [ESTILO if incluir_estilo else "", '<div class="rfat">']
    partes.append(f"<h2>{_esc(rel.fornecedor_nome)}</h2>")
    partes.append(f'<p class="sub">BP {_esc(rel.fornecedor_bp)} · '
                  f"período de referência: {rotulo}</p>")

    if not rel.contratos:
        partes.append("<p>Nenhum contrato no filtro selecionado.</p></div>")
        return "".join(partes)

    partes.append(_tabela1(rel))
    for c in rel.contratos:
        if not c.tem_movimento_no_periodo:
            partes.append(f"<h3>{_esc(rotulo_contrato(c))} · "
                          f"{rotulo}</h3>"
                          f'<p class="sub">Sem movimentação no período.</p>')
            continue
        partes.append(_tabela2(c, rotulo))
        partes.append(_tabela3(c, rotulo))

    if rel.tem_negativos:
        partes.append(f'<p class="rodape">{NOTA_NEGATIVOS}</p>')
    partes.append("</div>")
    return "".join(partes)


# =============================================================================
# PDF
# =============================================================================
# Mídia diferente do HTML, mas MESMO layout e MESMA árvore: as 3 tabelas, com a
# hierarquia por indentação curta. Table(repeatRows=1) repete o cabeçalho em
# toda quebra de página sem nenhum código de paginação manual.

_PDF_INDENT_PT = 8


def _pdf_estilos():
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT
    from reportlab.lib.styles import ParagraphStyle
    base = ParagraphStyle("cel", fontName="Helvetica", fontSize=7, leading=9)
    # Cabecalho como Paragraph (e nao texto puro) para QUEBRAR em duas linhas
    # em vez de transbordar por cima da coluna vizinha: a Tabela 1 tem 15
    # colunas em A4 paisagem, e rotulo como "Saldo a Compensar" nao cabe numa
    # linha so'. Paragraph ignora o TableStyle, entao cor/negrito/alinhamento
    # vem daqui e precisam bater com o cabecalho desenhado por _pdf_tabela.
    cabecalho = ParagraphStyle(
        "cab", fontName="Helvetica-Bold", fontSize=7, leading=8,
        textColor=colors.HexColor(tema.CABECALHO_TEXTO), alignment=TA_RIGHT)
    return {
        "base": base,
        "cab": cabecalho,
        "cab_esq": ParagraphStyle("cab_l", parent=cabecalho, alignment=TA_LEFT),
        "titulo": ParagraphStyle("tit", fontName="Helvetica-Bold", fontSize=13,
                                 leading=16, spaceAfter=2),
        "sub": ParagraphStyle("sub", fontName="Helvetica", fontSize=8,
                              textColor=tema.TEXTO_SECUNDARIO, spaceAfter=10),
        "secao": ParagraphStyle("sec", fontName="Helvetica-Bold", fontSize=8.5,
                                textColor=tema.TITULO_SECAO, spaceBefore=10,
                                spaceAfter=3),
        "legenda": ParagraphStyle("leg", fontName="Helvetica-Oblique", fontSize=6.5,
                                  textColor=tema.TEXTO_SECUNDARIO, spaceAfter=3,
                                  leading=8),
        "rodape": ParagraphStyle("rod", fontName="Helvetica-Oblique", fontSize=7,
                                 textColor=tema.TEXTO_SECUNDARIO, spaceBefore=8,
                                 leading=9),
        "nivel": [ParagraphStyle(f"n{n}", parent=base,
                                 leftIndent=n * _PDF_INDENT_PT,
                                 fontName="Helvetica-Bold" if n == 0 else "Helvetica")
                  for n in range(5)],
    }


# Mesma escala do HTML e do e-mail, por nivel de agrupamento (ver tema.py).
_PDF_FUNDO_NIVEL = tema.FUNDO_NIVEL


# Entrelinha das linhas de dado. O reportlab usa leading 12 por padrao em
# celula de texto simples, e ("FONTSIZE", ...) NAO mexe nisso — era o maior
# desperdicio vertical do documento (por isso diminuir a fonte nao adiantava, e
# trocar Paragraph por texto puro chegava a piorar). O comando FONT define
# nome, tamanho e entrelinha de uma vez.
_PDF_FONTE = 7
_PDF_LEADING = 8


def _pdf_tabela(dados, larguras, niveis=None, separador_apos=None,
                colunas_esquerda=(), destacar_ultima=False):
    """
    `niveis`: {indice_da_linha: nivel} das linhas de agrupamento, para receberem
    a faixa de fundo e o negrito — o equivalente no PDF do destaque que o HTML
    da' via classes n0..n3.
    `separador_apos`: indice de coluna que recebe linha vertical a' direita,
    para separar blocos repetidos lado a lado.
    `colunas_esquerda`: indices das colunas de TEXTO. Celula feita com
    Paragraph ignora o ALIGN da tabela e desenha a' esquerda, entao sem isto o
    cabecalho fica a' direita e o conteudo a' esquerda, desalinhados.
    `destacar_ultima`: pinta a ultima linha como o cabecalho — fecha a tabela
    com o mesmo peso com que ela abre, e o total nao se perde entre as linhas.

    Nao se usa `rowHeights` fixo (que daria compactacao parecida): rotulo longo
    de transportadora quebra em duas linhas e altura fixa cortaria o texto.
    """
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle

    t = Table(dados, colWidths=larguras, repeatRows=1)

    # FONT vem PRIMEIRO: ele tambem define o nome da fonte, entao aplicado
    # depois apagaria o negrito das linhas de agrupamento e do cabecalho.
    base = [
        ("FONT", (0, 0), (-1, -1), "Helvetica", _PDF_FONTE, _PDF_LEADING),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        *[("ALIGN", (i, 0), (i, -1), "LEFT") for i in colunas_esquerda],
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25,
         colors.HexColor(tema.DIVISORIA_PDF)),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    if separador_apos is not None:
        base.append(("LINEAFTER", (separador_apos, 0), (separador_apos, -1),
                     0.5, colors.HexColor(tema.SEPARADOR_VERTICAL)))

    destaque = []
    for linha, nivel in (niveis or {}).items():
        cor = colors.HexColor(_PDF_FUNDO_NIVEL[min(nivel, len(_PDF_FUNDO_NIVEL) - 1)])
        destaque.append(("BACKGROUND", (0, linha), (-1, linha), cor))
        destaque.append(("FONTNAME", (0, linha), (-1, linha), "Helvetica-Bold"))

    cabecalho = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(tema.CABECALHO_FUNDO)),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor(tema.CABECALHO_TEXTO)),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ]
    # Depois do cabecalho na lista: comando posterior vence, entao a faixa de
    # nivel que por acaso caia na ultima linha nao apaga o destaque do total.
    if destacar_ultima:
        fim = len(dados) - 1
        cabecalho += [
            ("BACKGROUND", (0, fim), (-1, fim),
             colors.HexColor(tema.CABECALHO_FUNDO)),
            ("TEXTCOLOR", (0, fim), (-1, fim),
             colors.HexColor(tema.CABECALHO_TEXTO)),
            ("FONTNAME", (0, fim), (-1, fim), "Helvetica-Bold"),
        ]
    t.setStyle(TableStyle(base + destaque + cabecalho))
    return t


# Altura do logo e margem superior reservada para ele. Os dois andam juntos:
# aumentar o logo sem aumentar a margem faria a marca invadir a primeira linha
# da tabela.
_LOGO_ALTURA_MM = 6
_MARGEM_TOPO_MM = 14


def _marca_e_rodape(canvas, documento, texto_rodape):
    """
    Logo no topo e rodapé de identificação, em TODA página.

    Em toda página, e não só na primeira, porque estes documentos são impressos
    e assinados: folha solta sem marca nem identificação de fornecedor não diz
    de onde veio.

    Logo ausente não interrompe nada — `caminho_logo` devolve None enquanto o
    arquivo não estiver no repositório (ver tema.py).
    """
    from reportlab.lib.units import mm

    canvas.saveState()

    logo = tema.caminho_logo()
    if logo:
        altura = _LOGO_ALTURA_MM * mm
        topo = documento.pagesize[1] - 8 * mm
        # `preserveAspectRatio` com `anchor="sw"`: a largura acompanha a
        # proporção real do arquivo, então trocar o PNG por um mais largo não
        # deforma a marca. `mask="auto"` respeita a transparência do PNG.
        canvas.drawImage(logo, 10 * mm, topo - altura,
                         width=None, height=altura,
                         preserveAspectRatio=True, anchor="sw", mask="auto")

    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(colors.HexColor(tema.TEXTO_SECUNDARIO))
    canvas.drawString(10 * mm, 7 * mm, texto_rodape)
    canvas.drawRightString(documento.pagesize[0] - 10 * mm, 7 * mm,
                           f"pagina {documento.page}")
    canvas.restoreState()


def montar_pdf(rel):
    """Bytes do PDF do relatório de um fornecedor."""
    import io as _io
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

    est = _pdf_estilos()
    rotulo = _rotulo_periodo(rel.periodo)
    buf = _io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(A4),
        leftMargin=8 * mm, rightMargin=8 * mm,
        topMargin=_MARGEM_TOPO_MM * mm, bottomMargin=9 * mm,
        title=f"Faturamento - {rel.fornecedor_nome}",
    )
    largura = doc.width

    def cabecalho_rodape(canvas, documento):
        # Identificacao do fornecedor em TODA pagina: se algum dia vazar dado de
        # outro fornecedor, fica visivel para quem revisa antes de enviar.
        _marca_e_rodape(
            canvas, documento,
            f"{rel.fornecedor_nome} - BP {rel.fornecedor_bp} - {rotulo}")

    def nivel(txt, n):
        return Paragraph(_esc(txt), est["nivel"][n])

    fluxo = [Paragraph(_esc(rel.fornecedor_nome), est["titulo"]),
             Paragraph(f"BP {_esc(rel.fornecedor_bp)} - periodo de referencia: {rotulo}",
                       est["sub"])]

    if not rel.contratos:
        fluxo.append(Paragraph("Nenhum contrato no filtro selecionado.", est["base"]))
        doc.build(fluxo, onFirstPage=cabecalho_rodape, onLaterPages=cabecalho_rodape)
        return buf.getvalue()

    # -- Tabela 1
    fluxo.append(Paragraph("Tabela 1 - Totais por contrato (historico completo)",
                           est["secao"]))
    cabecalhos_t1 = ["No JUR", "Fazenda", "Material", "Vigencia", "Vol. Contrato",
                     "Vol. Entregue", "Vol. Saldo", "Vol. Faturado",
                     "Vol. a Faturar", "Valor Faturado", "Valor a Faturar",
                     "Preco", "Antecipacao", "Compensado", "Saldo a Compensar"]
    linhas = [[Paragraph(_esc(h), est["cab_esq"] if i < 4 else est["cab"])
               for i, h in enumerate(cabecalhos_t1)]]
    for c in rel.contratos:
        linhas.append([
            Paragraph(_esc(c.numero_jur or "-"), est["base"]),
            Paragraph(_esc(c.fazenda or "-"), est["base"]),
            Paragraph(_esc(c.material), est["base"]),
            Paragraph(f"{_data(c.data_inicio)} a {_data(c.data_fim)}", est["base"]),
            _num(c.volume_contrato), _num(c.total_historico.entregue),
            _num(c.saldo), _num(c.total_historico.fiscal),
            _num(c.total_historico.a_faturar), _num(c.valor_faturado),
            _num(c.valor_a_faturar), _num(c.preco),
            _num(c.antecipacao), _num(c.compensado), _num(c.saldo_antecipacao),
        ])
    linhas.append(["TOTAL", "", "", "", _num(rel.volume_contrato),
                   _num(rel.total_historico.entregue),
                   _num(rel.volume_contrato - rel.total_historico.entregue),
                   _num(rel.total_historico.fiscal),
                   _num(rel.total_historico.a_faturar), _num(rel.valor_faturado),
                   _num(rel.valor_a_faturar), "",
                   _num(rel.antecipacao), _num(rel.compensado),
                   _num(rel.saldo_antecipacao)])
    # 15 colunas em A4 paisagem (796,5pt uteis). As larguras nao sao chute: a
    # coluna numerica tem 0,064 = 51,0pt porque "Compensado" mede 50,3pt em
    # Helvetica-Bold 7 com o padding de _pdf_tabela — abaixo disso o reportlab
    # quebra a palavra NO MEIO ("Compensad"/"o"). Preco leva a menor fatia
    # (valor sempre curto) e as 4 de texto ficam com o resto, quebrando em duas
    # linhas quando preciso. Soma = 1,0.
    prop = ([0.05, 0.085, 0.09, 0.085] + [0.064] * 7 + [0.05] + [0.064] * 3)
    fluxo.append(_pdf_tabela(linhas, [largura * x for x in prop],
                             colunas_esquerda=(0, 1, 2, 3)))

    # -- Tabelas 2 e 3, por contrato
    for c in rel.contratos:
        titulo = rotulo_contrato(c)
        if not c.tem_movimento_no_periodo:
            fluxo.append(Paragraph(f"{_esc(titulo)} - {rotulo}", est["secao"]))
            fluxo.append(Paragraph("Sem movimentacao no periodo.", est["base"]))
            continue

        fluxo.append(Paragraph(f"Tabela 2 - {_esc(titulo)} - {rotulo}", est["secao"]))
        t2 = [["Contrato / Filial / Pedido / Transportadora",
               "Entregue", "Fiscal", "a Faturar"],
              [nivel(f"CONTRATO {titulo}", 0), _num(c.total_periodo.entregue),
               _num(c.total_periodo.fiscal), _num(c.total_periodo.a_faturar)]]
        niveis2 = {1: 0}
        for f in c.filiais:
            niveis2[len(t2)] = 1
            t2.append([nivel(f.rotulo, 1), _num(f.metricas.entregue),
                       _num(f.metricas.fiscal), _num(f.metricas.a_faturar)])
            for p in f.pedidos:
                niveis2[len(t2)] = 2
                t2.append([nivel(f"Pedido {p.numero_pedido}", 2),
                           _num(p.metricas.entregue), _num(p.metricas.fiscal),
                           _num(p.metricas.a_faturar)])
                for t in p.transportadoras:
                    niveis2[len(t2)] = 3
                    t2.append([nivel(t.rotulo, 3), _num(t.metricas.entregue),
                               _num(t.metricas.fiscal), _num(t.metricas.a_faturar)])
        fluxo.append(_pdf_tabela(t2, [largura * x for x in (0.55, 0.15, 0.15, 0.15)],
                                 niveis2))

        fluxo.append(Paragraph(
            f"Tabela 3 - {_esc(titulo)} - por nota fiscal - {rotulo}", est["secao"]))
        fluxo.append(Paragraph(_esc(LEGENDA_DUAS_NOTAS), est["legenda"]))
        # DUAS notas por linha. Na linha de nota a coluna de hierarquia vai
        # vazia — ela so' existe para alinhar com os agrupamentos —, e essa
        # largura ociosa (20% da pagina) e' o maior desperdicio do documento.
        # Preenchendo-a com um segundo bloco, o numero de linhas de nota cai
        # pela metade. Medido: 24 -> 12 paginas no maior fornecedor.
        vazio_nota = [""] * 5

        def subtotal3(rotulo, n, m):
            # Subtotal do grupo: NFe/data em branco (nao existem no nivel
            # agregado) e volumes somados nas posicoes de Fiscal/Entregue/a
            # faturar do PRIMEIRO bloco, sob os cabecalhos correspondentes.
            return ([nivel(rotulo, n), "", "",
                     _num(m.fiscal), _num(m.entregue), _num(m.a_faturar)]
                    + vazio_nota)

        def celulas_nota(n):
            return [n.nr_nota_fiscal, _data(n.data_pesagem),
                    _num(n.metricas.fiscal), _num(n.metricas.entregue),
                    _num(n.metricas.a_faturar)]

        # "1a nota" / "2a nota" no cabecalho: sem isso a legenda fala de
        # esquerda e direita sem que nada na tabela marque onde uma acaba e a
        # outra comeca (alem da linha vertical separadora).
        campos = ["NFe", "Dt. Pesagem", "Vol. Fiscal", "Vol. Entregue",
                  "Vol. a faturar"]
        campos_nota = (["1a nota - " + campos[0]] + campos[1:]
                       + ["2a nota - " + campos[0]] + campos[1:])
        t3 = [["Contrato / Filial / Pedido / Transportadora"] + campos_nota,
              subtotal3(f"CONTRATO {titulo}", 0, c.total_periodo)]
        niveis3 = {1: 0}
        for f in c.filiais:
            niveis3[len(t3)] = 1
            t3.append(subtotal3(f.rotulo, 1, f.metricas))
            for p in f.pedidos:
                niveis3[len(t3)] = 2
                t3.append(subtotal3(f"Pedido {p.numero_pedido}", 2, p.metricas))
                for t in p.transportadoras:
                    niveis3[len(t3)] = 3
                    t3.append(subtotal3(t.rotulo, 3, t.metricas))
                    par = []
                    for n in t.notas:
                        par.extend(celulas_nota(n))
                        if len(par) == 10:
                            t3.append([""] + par)
                            par = []
                    if par:          # numero impar: a ultima nota fecha sozinha
                        t3.append([""] + par + vazio_nota)
        # 20% para a hierarquia + 8% para cada um dos 10 campos de nota
        fluxo.append(_pdf_tabela(t3, [largura * 0.20] + [largura * 0.08] * 10,
                                 niveis3, separador_apos=5))

    if rel.tem_negativos:
        fluxo.append(Spacer(1, 4))
        fluxo.append(Paragraph(_esc(NOTA_NEGATIVOS), est["rodape"]))

    doc.build(fluxo, onFirstPage=cabecalho_rodape, onLaterPages=cabecalho_rodape)
    return buf.getvalue()


# =============================================================================
# XLSX
# =============================================================================
# Aqui o layout NAO e' o das 3 tabelas, de proposito: replicar blocos
# estilizados numa planilha e' o pior caso do Excel (arquivo grande, geracao
# lenta, navegacao ruim) e ainda assim nao vira dinamica de verdade. Entrega-se
# dado plano, e o fornecedor monta a Tabela Dinamica em 3 cliques -- podendo
# ainda reagrupar por transportadora/filial/mes, o que o layout fixo nao permite.

_COLS_RESUMO = ["No JUR", "Fazenda", "Material", "Unidade", "Inicio", "Fim",
                "Status", "Vol. Contrato", "Vol. Entregue", "Vol. Saldo",
                "Vol. Faturado", "Vol. a Faturar", "Valor Faturado",
                "Valor a Faturar", "Preco", "Antecipacao", "Compensado",
                "Saldo a Compensar"]

_COLS_DETALHE = ["No JUR", "Fazenda", "Material", "Filial", "Pedido",
                 "Transportadora", "NFe", "Dt. Pesagem", "Vol. Fiscal",
                 "Vol. Entregue", "Vol. a Faturar"]


def _celula_num(ws, valor, formato="#,##0.00"):
    from openpyxl.cell import WriteOnlyCell
    c = WriteOnlyCell(ws, value=valor)
    # openpyxl deduplica estilos: o mesmo number_format em milhares de celulas
    # vira UM registro de estilo no arquivo. Por isso da' pra formatar cada
    # celula sem pagar o preco de um estilo por celula.
    c.number_format = formato
    return c


def montar_xlsx(rel):
    """Bytes do .xlsx: aba Resumo (Tabela 1) e aba Detalhe (uma linha por NFe)."""
    import io as _io
    from openpyxl import Workbook

    # write_only: escreve linha a linha, sem manter as celulas em memoria.
    wb = Workbook(write_only=True)

    resumo = wb.create_sheet("Resumo")
    resumo.append(_COLS_RESUMO)
    for c in rel.contratos:
        resumo.append([
            c.numero_jur, c.fazenda, c.material, c.unidade,
            _data(c.data_inicio), _data(c.data_fim), c.status,
            _celula_num(resumo, c.volume_contrato),
            _celula_num(resumo, c.total_historico.entregue),
            _celula_num(resumo, c.saldo),
            _celula_num(resumo, c.total_historico.fiscal),
            _celula_num(resumo, c.total_historico.a_faturar),
            _celula_num(resumo, c.valor_faturado),
            _celula_num(resumo, c.valor_a_faturar),
            _celula_num(resumo, c.preco),
            _celula_num(resumo, c.antecipacao),
            _celula_num(resumo, c.compensado),
            _celula_num(resumo, c.saldo_antecipacao),
        ])

    detalhe = wb.create_sheet("Detalhe")
    detalhe.append(_COLS_DETALHE)
    for c in rel.contratos:
        for f in c.filiais:
            for p in f.pedidos:
                for t in p.transportadoras:
                    for n in t.notas:
                        # TODA coluna de nivel preenchida em TODA linha: celula
                        # vazia herdada do nivel de cima quebra a Tabela
                        # Dinamica (o Excel trata como categoria em branco).
                        detalhe.append([
                            c.numero_jur, c.fazenda, c.material,
                            f.rotulo, p.numero_pedido, t.rotulo,
                            n.nr_nota_fiscal, _data(n.data_pesagem),
                            _celula_num(detalhe, n.metricas.fiscal),
                            _celula_num(detalhe, n.metricas.entregue),
                            _celula_num(detalhe, n.metricas.a_faturar),
                        ])

    buf = _io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# =============================================================================
# WhatsApp
# =============================================================================

# Modelos de mensagem para o corpo do e-mail, por objetivo do envio.
#
# Vivem aqui, e não no JS, para o texto que vai no .eml ser gerado num lugar só
# — o modal apenas escolhe qual. O corpo continua editável: o rascunho abre no
# Outlook e a pessoa ajusta o que quiser antes de enviar.
#
# `{periodo}` é preenchido com o período do relatório; `{prazo}` com a data
# informada no modal. Placeholder não preenchido nunca sai no texto: sem prazo,
# o modelo de fechamento não é oferecido (ver a view).
# Paragrafo acrescentado quando o relatorio de bonificacao vai junto. Nao pode
# conter chaves: os modelos passam por .format() logo abaixo.
# Como o fornecedor emite a nota do bônus. Vale para as DUAS rotas de envio
# (junto ao faturamento e o fechamento autônomo da aba Bonificação), por isso
# vive numa constante só — escrito duas vezes, um dia divergiria.
ORIENTACOES_NF = (
    "Orientações para a emissão:\n"
    "- Emitir uma nota fiscal para cada filial FS, conforme o pedido "
    "correspondente.\n"
    "- Destinatário: a filial FS do pedido, com o nome e o CNPJ indicados na "
    "tabela \"Notas fiscais a emitir\" abaixo.\n"
    "- A nota deve conter apenas o valor da bonificação, com quantidade "
    "0 (zero) ou 1 (um).\n"
    "- Não é necessário emitir CT-e nem guia florestal."
)

TEXTO_BONIFICACAO = (
    "Solicitamos também a emissão das notas fiscais de venda referentes à "
    "bonificação do período, nos valores discriminados abaixo e no relatório "
    "de bonificação em anexo.\n\n"
    + ORIENTACOES_NF
)

# Prazo de pagamento do bônus, escolhido no modal. Opcional: sem data a frase
# não entra (melhor nenhuma data que uma data inventada). Ano por extenso, ao
# contrário do prazo (dd/mm): o pagamento costuma cair no mês seguinte, às
# vezes no ano seguinte, e "05/01" num fechamento de novembro seria ambíguo.
# 01/12/2026: "prazo de pagamento até", não "será realizado em" (pedido do usuário).
FRASE_PAGAMENTO_BONUS = "O prazo de pagamento da bonificação é até {data}."


def frase_pagamento_bonus(pagamento):
    """Parágrafo do prazo de pagamento (com a linha em branco depois), ou ""."""
    if not pagamento:
        return ""
    partes = str(pagamento).split("-")
    data = f"{partes[2]}/{partes[1]}/{partes[0]}" if len(partes) == 3 else str(pagamento)
    return FRASE_PAGAMENTO_BONUS.format(data=data) + "\n\n"

# `{bonus}` fica ANTES do fecho de cada modelo, e nao no fim do texto: colado no
# fim, o pedido das notas sairia depois da assinatura. Sem bonificacao o marcador
# vira string vazia e o paragrafo seguinte assume o lugar, sem linha sobrando.
MENSAGENS = {
    "nenhuma": {"rotulo": "Sem mensagem (escrever no Outlook)", "texto": ""},
    "fechamento": {
        "rotulo": "Fechamento mensal",
        "texto": (
            "Prezados,\n\n"
            "Segue em anexo o relatório referente a {periodo}.\n\n"
            "Solicitamos, por gentileza, a conferência do documento e a devolução "
            "do relatório devidamente assinado até o dia {prazo}\n\n"
            "{bonus}"
            "Em caso de divergências ou necessidade de ajustes, pedimos que nos "
            "sinalizem antes do prazo informado.\n\n"
            "Ficamos à disposição.\n\n"
            "Atenciosamente,\n"
        ),
    },
    "rotineiro": {
        "rotulo": "Envio rotineiro",
        "texto": (
            "Prezados,\n\n"
            "Segue em anexo o relatório referente a {periodo}, para conhecimento "
            "e acompanhamento.\n\n"
            "{bonus}"
            "Em caso de dúvidas ou necessidade de esclarecimentos, ficamos à "
            "disposição.\n\n"
            "Atenciosamente,\n"
        ),
    },
}


def montar_texto_email(rel, modelo="nenhuma", prazo="", com_bonificacao=False,
                       pagamento=""):
    """
    Corpo do e-mail conforme o modelo escolhido no modal.

    `prazo`: data no formato ISO (YYYY-MM-DD), exibida como dd/mm.
    `com_bonificacao`: acrescenta o pedido de emissão das notas fiscais de venda.
    `pagamento`: data ISO do pagamento do bônus; só vale com `com_bonificacao`.

    No modelo "Sem mensagem" o corpo continua vazio mesmo com bonificação: quem
    escolheu escrever à mão não deve receber texto automático — e o pedido das
    notas seria a única frase de um e-mail que era para estar em branco.
    """
    dados = MENSAGENS.get(modelo) or MENSAGENS["nenhuma"]
    if not dados["texto"]:
        return ""
    prazo_fmt = ""
    if prazo:
        partes = str(prazo).split("-")
        prazo_fmt = f"{partes[2]}/{partes[1]}" if len(partes) == 3 else str(prazo)
    return dados["texto"].format(
        periodo=_rotulo_periodo(rel.periodo), prazo=prazo_fmt,
        bonus=(f"{TEXTO_BONIFICACAO}\n\n{frase_pagamento_bonus(pagamento)}"
               if com_bonificacao else ""))


def montar_texto_whatsapp(rel, limite_chars=1200):
    """
    Resumo em texto — nivel da Tabela 1 apenas.

    wa.me passa o texto na URL, que tem limite pratico (~2000 chars) e o
    WhatsApp trunca o excedente. Por isso: uma linha por contrato e, se
    estourar, colapsa para totais e remete ao e-mail, em vez de entregar uma
    mensagem cortada no meio de um numero.
    """
    rotulo = _rotulo_periodo(rel.periodo)
    cabecalho = (f"*Faturamento - {rel.fornecedor_nome}*\n"
                 f"Periodo de referencia: {rotulo}\n\n")

    linhas = []
    for c in rel.contratos:
        jur = c.numero_jur or c.numero_contrato or "-"
        fazenda = f" ({c.fazenda})" if c.fazenda else ""
        linhas.append(f"- {jur}{fazenda}: {_num(c.total_historico.a_faturar)} "
                      f"a faturar (R$ {_num(c.valor_a_faturar)})")

    rodape = (f"\n*Total a faturar:* {_num(rel.total_historico.a_faturar)} "
              f"(R$ {_num(rel.valor_a_faturar)})")

    completo = cabecalho + "\n".join(linhas) + rodape
    if len(completo) <= limite_chars:
        return completo

    return (cabecalho
            + f"{len(rel.contratos)} contratos no periodo.\n"
            + rodape.strip()
            + "\n\nDetalhamento por contrato e por nota fiscal no e-mail.")


# =============================================================================
# Bonificação
# =============================================================================
# Mesmo layout por fornecedor do Faturamento, com duas diferenças de negócio:
# a hierarquia é MÊS > FILIAL > PEDIDO (o bônus é apurado por mês), e não há
# tabela de "histórico completo" — período faz parte da apuração, então as duas
# tabelas respeitam o mesmo Mês/Ano.

TIPO_BONUS_LABEL = {
    "MENSAL": "Cadência mensal",
    "VOLUME_ACUMULADO": "A cada N m³ acumulados",
    "FIM_CONTRATO": "Fim de contrato",
}


def _badge_meta(atingiu):
    cor = ((tema.BADGE_OK_TEXTO, tema.BADGE_OK_FUNDO) if atingiu
           else (tema.BADGE_NEUTRO_TEXTO, tema.BADGE_NEUTRO_FUNDO))
    texto = "Atingiu" if atingiu else "Não atingiu"
    return (f'<span style="font-size:9px;padding:1px 6px;border-radius:10px;'
            f'color:{cor[0]};background:{cor[1]}">{texto}</span>')


def _bonus_net(no, contrato_no):
    """
    NET de um nó qualquer da árvore de bonificação (contrato, mês, filial ou
    pedido), usando a alíquota do CONTRATO — a única que existe, já que bônus
    não tem alíquota própria por filial ou pedido.

    `contrato_no` é sempre o nó de contrato em escopo: `_tabela_bonus_meses` o
    recebe como argumento, e as demais tabelas iteram `rel.contratos`.
    """
    from core.services.relatorio_bonificacao import netar
    return netar(no.bonus, contrato_no.aliquota)


def meta_do_bonus(c):
    """
    A meta contra a qual o bônus do contrato é apurado, como NÚMERO.

    Irmão de `condicao_bonus`, que devolve a mesma regra em TEXTO para a folha
    de aprovação ("cada 100,00"). Os dois têm de concordar sobre qual campo
    vale em cada tipo — por isso há um lugar só que decide isso.

    FIM_CONTRATO não usa `meta_volume_bonus`: os 11 contratos desse tipo na
    base têm o campo vazio, e a condição deles é entregar a quantidade
    contratada. Ler o campo cru deixaria a meta em branco justamente onde ela
    é o contrato inteiro.
    """
    if c.tipo_bonificacao == "FIM_CONTRATO":
        return c.quantidade_contrato or 0.0
    return c.meta_volume_bonus or 0.0


def _tabela_bonus_contratos(rel):
    """Tabela 1 — um contrato com bonificação por linha."""
    cabecalhos = ["Nº JUR", "Fazenda", "Material", "Tipo de Bônus",
                  "Preço Bônus", "Vol. Contrato", "Meta", "Volume Fiscal",
                  "Vol. Entregue", "Bônus Calculado", "Bônus NET", "Status"]
    ths = "".join(f'<th class="l">{h}</th>' if i < 4 else f"<th>{h}</th>"
                  for i, h in enumerate(cabecalhos))

    linhas = []
    for c in rel.contratos:
        linhas.append(
            "<tr>"
            f'<td class="l">{_esc(c.numero_jur or "—")}</td>'
            f'<td class="l">{_esc(c.fazenda or "—")}</td>'
            f'<td class="l">{_esc(c.material)}</td>'
            f'<td class="l">{_esc(TIPO_BONUS_LABEL.get(c.tipo_bonificacao, c.tipo_bonificacao or "—"))}</td>'
            f"{_cel(c.preco_bonificacao)}{_cel(c.quantidade_contrato)}"
            f"{_cel(meta_do_bonus(c))}{_cel(c.peso_nf)}{_cel(c.entregue)}"
            f"{_cel(c.bonus)}{_cel(c.bonus_net)}"
            f'<td>{_badge_meta(c.atingiu)}</td>'
            "</tr>")

    total = (
        '<tr class="tot">'
        '<td class="l" colspan="7">TOTAL</td>'
        f"{_cel(rel.total_peso_nf)}{_cel(rel.total_entregue)}"
        f"{_cel(rel.total_bonus)}{_cel(rel.total_bonus_net)}<td>—</td></tr>")

    return (f"<h3>Tabela 1 — Contratos com bonificação</h3>"
            f"<table><thead><tr>{ths}</tr></thead>"
            f"<tbody>{''.join(linhas)}{total}</tbody></table>")


# Nota que acompanha toda tabela de cadencia, em qualquer documento: ela e' do
# CONTRATO INTEIRO e nao respeita o filtro de periodo (a cadencia e' a estrutura
# do contrato, nao um recorte de mes). Sem dizer isso, o bonus daqui divergindo
# do bonus da linha do contrato pareceria erro.
_NOTA_CADENCIA = ("Contrato inteiro — não segue o filtro de período, porque a "
                  "cadência é a divisão do contrato e não um recorte de mês.")


def _tabela_bonus_cadencias(c):
    """
    Tabela 2 dos contratos "a cada N m³ acumulados": a divisão do contrato em
    blocos de bônus, com os pedidos de cada um — substitui a visão por mês
    nesse tipo (decisão do usuário, 02/10/2026).
    """
    ths = ('<th class="l">Cadência / Pedido</th>'
           "<th>Meta</th><th>Volume Fiscal</th><th>Vol. Entregue</th>"
           "<th>Bônus (R$)</th><th>Bônus NET (R$)</th><th>Status</th>")

    linhas = []
    for cad in c.cadencias:
        linhas.append(
            f'<tr class="n0">{_nivel(cad.rotulo, 0)}'
            f'{_cel(cad.volume) if cad.volume else "<td>—</td>"}'
            f"{_cel(cad.peso_nf)}{_cel(cad.entregue)}{_cel(cad.bonus)}"
            f"{_cel(cad.bonus_net)}"
            f"<td>{_badge_meta(cad.atingiu)}</td></tr>")
        for p in cad.pedidos:
            linhas.append(
                f'<tr class="n1">{_nivel("Pedido " + p.numero_pedido, 1)}'
                f"<td>—</td>{_cel(p.peso_nf)}{_cel(p.entregue)}{_cel(p.bonus)}"
                f"{_cel(_bonus_net(p, cad))}<td></td></tr>")
        if not cad.pedidos:
            linhas.append(
                f'<tr class="n1">{_nivel("sem pedido atribuído", 1)}'
                '<td>—</td><td>—</td><td>—</td><td>—</td><td>—</td><td></td></tr>')

    if not linhas:
        return (f"<h3>{_esc(rotulo_contrato(c))}</h3>"
                '<p class="sub">Contrato sem quantidade ou meta cadastrada — '
                "não há como dividir em cadências.</p>")

    return (f"<h3>Tabela 2 — {_esc(rotulo_contrato(c))} · por cadência</h3>"
            f'<p class="sub">{_esc(_NOTA_CADENCIA)}</p>'
            f"<table><thead><tr>{ths}</tr></thead>"
            f"<tbody>{''.join(linhas)}</tbody></table>")


def _selo_nf(dados):
    """Selo da NF lançada na linha do pedido (relatório de bônus da tela)."""
    if not dados:
        return ""
    base = "font-size:9px;padding:1px 6px;border-radius:10px;white-space:nowrap;"
    if dados["status"] == "CONCLUIDO" and dados["nf_numero"]:
        data = dados["nf_data"].strftime("%d/%m/%Y") if dados["nf_data"] else ""
        dica = (f"Fechamento nº {dados['fechamento_id']} · NF {dados['nf_numero']}"
                f"{' de ' + data if data else ''}"
                f"{' · R$ ' + _num(dados['nf_valor']) if dados['nf_valor'] is not None else ''}")
        return (f'<span title="{_esc(dica)}" style="{base}color:{tema.BADGE_OK_TEXTO};'
                f'background:{tema.BADGE_OK_FUNDO}">NF {_esc(dados["nf_numero"])}</span>')
    dica = f"Fechamento nº {dados['fechamento_id']} · aguardando a nota fiscal"
    if dados.get("justificativa_sem_nf"):
        dica += f" · fechado sem NF: {dados['justificativa_sem_nf']}"
    return (f'<span title="{_esc(dica)}" style="{base}color:#92400e;background:#fef3c7">'
            "Aguardando NF</span>")


def _tabela_bonus_meses(c, rotulo_periodo, notas=None):
    """
    Tabela 2 — mês > filial > pedido, com subtotal em cada nível.

    O bônus de filial e pedido é RATEIO do bônus daquele mês pelo volume
    entregue, nunca uma apuração própria: o bônus existe no nível do contrato/mês
    (ver core/services/relatorio_bonificacao.py).
    """
    # A meta aparece na linha do MÊS e só nela: ela é do contrato, não da filial
    # nem do pedido — repeti-la nos níveis de baixo sugeriria que cada um tem
    # meta própria, quando ali o que há é rateio do bônus do mês.
    from core.services.fechamento_bonificacao import nota_do_mes

    meta = meta_do_bonus(c)
    ths = ('<th class="l">Mês / Filial / Pedido</th>'
           "<th>Meta</th><th>Volume Fiscal</th><th>Vol. Entregue</th>"
           "<th>Bônus (R$)</th><th>Bônus NET (R$)</th><th>NF lançada</th><th>Status</th>")

    linhas = []
    for m in c.meses:
        linhas.append(
            f'<tr class="n0">{_nivel(m.rotulo, 0)}'
            f'{_cel(meta) if meta else "<td>—</td>"}<td>—</td>'
            f"{_cel(m.entregue)}{_cel(m.bonus)}{_cel(_bonus_net(m, c))}<td></td>"
            f"<td>{_badge_meta(m.atingiu)}</td></tr>")
        for f in m.filiais:
            linhas.append(
                f'<tr class="n1">{_nivel(f.rotulo, 1)}<td>—</td>'
                f"{_cel(f.peso_nf)}{_cel(f.entregue)}{_cel(f.bonus)}"
                f"{_cel(_bonus_net(f, c))}<td></td><td></td></tr>")
            for p in f.pedidos:
                # NF lançada no fechamento que cobre este mês (16/11/2026).
                nf = (nota_do_mes(notas, p.numero_pedido, m.ano, m.mes)
                      if notas is not None else None)
                linhas.append(
                    f'<tr class="n2">{_nivel("Pedido " + p.numero_pedido, 2)}'
                    f"<td>—</td>{_cel(p.peso_nf)}{_cel(p.entregue)}{_cel(p.bonus)}"
                    f"{_cel(_bonus_net(p, c))}<td>{_selo_nf(nf)}</td><td></td></tr>")

    if not linhas:
        return (f"<h3>{_esc(rotulo_contrato(c))} · {rotulo_periodo}</h3>"
                f'<p class="sub">Sem movimentação no período.</p>')

    return (f"<h3>Tabela 2 — {_esc(rotulo_contrato(c))} · "
            f"por mês · {rotulo_periodo}</h3>"
            f"<table><thead><tr>{ths}</tr></thead>"
            f"<tbody>{''.join(linhas)}</tbody></table>")


def montar_html_bonificacao(rel, incluir_estilo=True):
    """
    HTML do relatório de bonificação de um fornecedor. Mesma função para a tela
    e para qualquer uso futuro (prévia/e-mail) — um renderizador só.
    """
    rotulo = _rotulo_periodo(rel.periodo)
    partes = [ESTILO if incluir_estilo else "", '<div class="rfat">']
    partes.append(f"<h2>{_esc(rel.fornecedor_nome)}</h2>")
    partes.append(f'<p class="sub">BP {_esc(rel.fornecedor_bp)} · '
                  f"bonificação apurada em: {rotulo}</p>")

    if not rel.contratos:
        partes.append("<p>Nenhum contrato com bonificação no filtro selecionado.</p>"
                      "</div>")
        return "".join(partes)

    from core.services.fechamento_bonificacao import notas_por_pedido

    partes.append(_tabela_bonus_contratos(rel))
    notas = notas_por_pedido(rel.fornecedor_id)
    for c in rel.contratos:
        partes.append(_tabela_bonus_cadencias(c)
                      if c.tipo_bonificacao == "VOLUME_ACUMULADO"
                      else _tabela_bonus_meses(c, rotulo, notas))
    partes.append("</div>")
    return "".join(partes)


# -- PDF e XLSX da bonificação -------------------------------------------------
# Mesmos moldes do Faturamento (_pdf_estilos/_pdf_tabela e o XLSX plano), porque
# os dois documentos viajam no MESMO e-mail: divergir de tipografia ou de forma
# de tabela faria o fornecedor achar que vieram de sistemas diferentes.

_COLS_BONUS_RESUMO = ["No JUR", "Fazenda", "Material", "Unidade", "Tipo de Bonus",
                      "Preco Bonus", "Vol. Contrato", "Meta Volume",
                      "Volume Fiscal", "Vol. Entregue", "Bonus (R$)", "Status"]

# "Cadencia" convive com Mes/Ano na mesma aba: contrato VOLUME_ACUMULADO
# preenche Cadencia e deixa Mes/Ano em "-", os demais fazem o inverso. Duas
# abas separadas quebrariam a Tabela Dinamica que o fornecedor monta em cima.
_COLS_BONUS_DETALHE = ["No JUR", "Fazenda", "Material", "Tipo de Bonus", "Mes",
                       "Ano", "Cadencia", "Filial", "Pedido", "Volume Fiscal",
                       "Vol. Entregue", "Bonus (R$)"]


def _status_bonus(atingiu):
    return "Atingiu" if atingiu else "Nao atingiu"


def montar_pdf_bonificacao(rel):
    """
    Bytes do PDF do relatório de bonificação de um fornecedor.

    Sem o arranjo de duas notas por linha do Faturamento: aqui a folha é o
    pedido dentro do mês, não a nota fiscal — uma ordem de grandeza menos
    linhas, então a compactação não se pagaria contra a legibilidade.
    """
    import io as _io
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph

    est = _pdf_estilos()
    rotulo = _rotulo_periodo(rel.periodo)
    buf = _io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(A4),
        leftMargin=8 * mm, rightMargin=8 * mm,
        topMargin=_MARGEM_TOPO_MM * mm, bottomMargin=9 * mm,
        title=f"Bonificacao - {rel.fornecedor_nome}",
    )
    largura = doc.width

    def cabecalho_rodape(canvas, documento):
        # Fornecedor em toda pagina, mesma razao do PDF de Faturamento: um
        # vazamento de dado entre fornecedores fica visivel na revisao.
        _marca_e_rodape(
            canvas, documento,
            f"{rel.fornecedor_nome} - BP {rel.fornecedor_bp} - "
            f"bonificacao {rotulo}")

    fluxo = _fluxo_bonificacao(rel, est, largura)
    doc.build(fluxo, onFirstPage=cabecalho_rodape, onLaterPages=cabecalho_rodape)
    return buf.getvalue()


def _fluxo_bonificacao(rel, est, largura):
    """
    Flowables do relatório de bonificação de UM fornecedor.

    Existe separado de montar_pdf_bonificacao para o PDF consolidado repetir
    exatamente o mesmo conteúdo por fornecedor — reimplementar as tabelas lá
    daria dois documentos que divergem com o tempo.
    """
    from reportlab.platypus import Paragraph

    rotulo = _rotulo_periodo(rel.periodo)

    def nivel(txt, n):
        return Paragraph(_esc(txt), est["nivel"][n])

    fluxo = [Paragraph(_esc(rel.fornecedor_nome), est["titulo"]),
             Paragraph(f"BP {_esc(rel.fornecedor_bp)} - bonificacao apurada em: {rotulo}",
                       est["sub"])]

    if not rel.contratos:
        fluxo.append(Paragraph("Nenhum contrato com bonificacao no filtro selecionado.",
                               est["base"]))
        return fluxo

    # -- Tabela 1
    fluxo.append(Paragraph("Tabela 1 - Contratos com bonificacao", est["secao"]))
    linhas = [["No JUR", "Fazenda", "Material", "Tipo de Bonus", "Preco Bonus",
               "Vol. Contrato", "Meta", "Volume Fiscal", "Vol. Entregue",
               "Bonus Calculado", "Status"]]
    for c in rel.contratos:
        linhas.append([
            Paragraph(_esc(c.numero_jur or "-"), est["base"]),
            Paragraph(_esc(c.fazenda or "-"), est["base"]),
            Paragraph(_esc(c.material), est["base"]),
            Paragraph(_esc(TIPO_BONUS_LABEL.get(c.tipo_bonificacao,
                                                c.tipo_bonificacao or "-")), est["base"]),
            _num(c.preco_bonificacao), _num(c.quantidade_contrato),
            _num(meta_do_bonus(c)), _num(c.peso_nf), _num(c.entregue),
            _num(c.bonus), _status_bonus(c.atingiu),
        ])
    linhas.append(["TOTAL", "", "", "", "", "", "", _num(rel.total_peso_nf),
                   _num(rel.total_entregue), _num(rel.total_bonus), ""])
    prop = [0.10, 0.12, 0.13, 0.12, 0.07, 0.08, 0.07, 0.08, 0.08, 0.08, 0.07]
    fluxo.append(_pdf_tabela(linhas, [largura * x for x in prop]))

    # -- Tabela 2, por contrato
    for c in rel.contratos:
        titulo = rotulo_contrato(c)
        if c.tipo_bonificacao == "VOLUME_ACUMULADO":
            # Por CADENCIA, nao por mes — mesma troca da tela.
            fluxo.append(Paragraph(f"Tabela 2 - {_esc(titulo)} - por cadencia",
                                   est["secao"]))
            fluxo.append(Paragraph(_esc(_NOTA_CADENCIA), est["legenda"]))
            t2 = [["Cadencia / Pedido", "Meta", "Volume Fiscal",
                   "Vol. Entregue", "Bonus (R$)", "Status"]]
            niveis2 = {}
            for cad in c.cadencias:
                niveis2[len(t2)] = 0
                t2.append([nivel(cad.rotulo, 0),
                           _num(cad.volume) if cad.volume else "-",
                           _num(cad.peso_nf), _num(cad.entregue),
                           _num(cad.bonus), _status_bonus(cad.atingiu)])
                for p in cad.pedidos:
                    niveis2[len(t2)] = 1
                    t2.append([nivel(f"Pedido {p.numero_pedido}", 1), "-",
                               _num(p.peso_nf), _num(p.entregue),
                               _num(p.bonus), ""])
            fluxo.append(_pdf_tabela(
                t2, [largura * x for x in (0.34, 0.13, 0.13, 0.13, 0.13, 0.14)],
                niveis2))
            continue

        if not c.meses:
            fluxo.append(Paragraph(f"{_esc(titulo)} - {rotulo}", est["secao"]))
            fluxo.append(Paragraph("Sem movimentacao no periodo.", est["base"]))
            continue

        fluxo.append(Paragraph(f"Tabela 2 - {_esc(titulo)} - por mes - {rotulo}",
                               est["secao"]))
        meta = meta_do_bonus(c)
        t2 = [["Mes / Filial / Pedido", "Meta", "Volume Fiscal", "Vol. Entregue",
               "Bonus (R$)", "Status"]]
        niveis2 = {}
        for m in c.meses:
            niveis2[len(t2)] = 0
            # Volume fiscal em branco no nivel do mes: MesBonusNo nao agrega
            # volume de nota, so' o entregue (que e' a base do bonus). A meta so'
            # na linha do mes — e' do contrato, nao da filial nem do pedido.
            t2.append([nivel(m.rotulo, 0), _num(meta) if meta else "-", "-",
                       _num(m.entregue), _num(m.bonus),
                       _status_bonus(m.atingiu)])
            for f in m.filiais:
                niveis2[len(t2)] = 1
                t2.append([nivel(f.rotulo, 1), "-", _num(f.peso_nf),
                           _num(f.entregue), _num(f.bonus), ""])
                for p in f.pedidos:
                    niveis2[len(t2)] = 2
                    t2.append([nivel(f"Pedido {p.numero_pedido}", 2), "-",
                               _num(p.peso_nf), _num(p.entregue),
                               _num(p.bonus), ""])
        # Mesmas larguras da tabela de cadencia: as duas versoes da Tabela 2
        # tem agora as mesmas colunas.
        fluxo.append(_pdf_tabela(
            t2, [largura * x for x in (0.34, 0.13, 0.13, 0.13, 0.13, 0.14)],
            niveis2))

    return fluxo


def montar_xlsx_bonificacao(rel):
    """
    Bytes do .xlsx de bonificação: aba Resumo (um contrato por linha) e aba
    Detalhe (uma linha por pedido dentro do mês).

    Mesma escolha do XLSX de Faturamento: dado plano, para o fornecedor montar a
    Tabela Dinamica como quiser. Aqui isso pesa ainda mais, porque é do bônus por
    pedido que saem as notas fiscais de venda que ele precisa emitir.
    """
    import io as _io
    from openpyxl import Workbook

    wb = Workbook(write_only=True)

    resumo = wb.create_sheet("Resumo")
    resumo.append(_COLS_BONUS_RESUMO)
    for c in rel.contratos:
        resumo.append([
            c.numero_jur, c.fazenda, c.material, c.unidade,
            TIPO_BONUS_LABEL.get(c.tipo_bonificacao, c.tipo_bonificacao or ""),
            _celula_num(resumo, c.preco_bonificacao),
            _celula_num(resumo, c.quantidade_contrato),
            _celula_num(resumo, meta_do_bonus(c)),
            _celula_num(resumo, c.peso_nf),
            _celula_num(resumo, c.entregue),
            _celula_num(resumo, c.bonus),
            _status_bonus(c.atingiu),
        ])

    detalhe = wb.create_sheet("Detalhe")
    detalhe.append(_COLS_BONUS_DETALHE)
    for c in rel.contratos:
        tipo = TIPO_BONUS_LABEL.get(c.tipo_bonificacao, c.tipo_bonificacao or "")
        if c.tipo_bonificacao == "VOLUME_ACUMULADO":
            for cad in c.cadencias:
                for p in cad.pedidos:
                    detalhe.append([
                        c.numero_jur, c.fazenda, c.material, tipo,
                        "-", "-", cad.rotulo, p.filial or "-", p.numero_pedido,
                        _celula_num(detalhe, p.peso_nf),
                        _celula_num(detalhe, p.entregue),
                        _celula_num(detalhe, p.bonus),
                    ])
            continue
        for m in c.meses:
            for f in m.filiais:
                for p in f.pedidos:
                    # TODA coluna de nivel preenchida em TODA linha — celula
                    # vazia vira categoria em branco na Tabela Dinamica.
                    detalhe.append([
                        c.numero_jur, c.fazenda, c.material, tipo,
                        m.mes, m.ano, "-", f.rotulo, p.numero_pedido,
                        _celula_num(detalhe, p.peso_nf),
                        _celula_num(detalhe, p.entregue),
                        _celula_num(detalhe, p.bonus),
                    ])

    buf = _io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# -- Corpo do e-mail de fechamento de bonificação ------------------------------
# Única situação em que o corpo do e-mail leva o relatório: o fornecedor precisa
# ver filial, pedido e valor para emitir UMA nota fiscal por filial FS, e exigir
# que ele abra o anexo antes de saber como dividir as notas é o caminho curto
# para nota emitida na filial errada.
#
# Estilos INLINE, e não a folha ESTILO usada na tela: vários clientes de e-mail
# descartam o bloco <style> do corpo (o Gmail é o caso conhecido), e a tabela
# chegaria sem as faixas que distinguem contrato de mês, de filial e de pedido —
# justamente a leitura que orienta a emissão.

_EMAIL_FONTE = ("font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;"
                f"font-size:13px;color:{tema.TEXTO}")


def _celula_email(nivel, indent=False):
    peso = "700" if nivel <= 1 else "600" if nivel == 2 else "400"
    fundo = _PDF_FUNDO_NIVEL[min(nivel, len(_PDF_FUNDO_NIVEL) - 1)]
    pad = f"padding:5px 8px;padding-left:{8 + nivel * 12}px" if indent else "padding:5px 8px"
    return (f'background:{fundo};font-weight:{peso};{pad};'
            f"border-bottom:1px solid {tema.DIVISORIA}")


def montar_html_bloco_email_bonificacao(rel):
    """
    Faixa do mês de fechamento + a quebra contrato > mês > filial > pedido.

    É o pedaço do corpo que NÃO depende do modelo de mensagem escolhido — por
    isso sai daqui inteiro e é o mesmo objeto que a prévia do modal exibe e que
    o envio embute, sem cada lado remontar o seu.
    """
    rotulo = _rotulo_periodo(rel.periodo)
    partes = [f'<div style="{_EMAIL_FONTE}">']

    # O mes do fechamento vem antes de tudo: e' o dado que muda a cada envio e o
    # que o fornecedor confere primeiro.
    partes.append(
        f'<div style="background:{tema.CABECALHO_FUNDO};'
        f'color:{tema.CABECALHO_TEXTO};padding:9px 12px;'
        f'border-radius:4px;font-weight:700;letter-spacing:.03em;'
        f'margin:14px 0 10px">FECHAMENTO DE BONIFICAÇÃO · {_esc(rotulo.upper())}'
        f"</div>")

    if not rel.contratos:
        partes.append("<p>Nenhum contrato com bonificação no período.</p></div>")
        return "".join(partes)

    th = (f'background:{tema.CABECALHO_FUNDO};color:{tema.CABECALHO_TEXTO};'
          'font-size:11px;font-weight:600;padding:6px 8px;text-align:right')
    partes.append(
        '<table cellspacing="0" cellpadding="0" '
        'style="border-collapse:collapse;width:100%;font-size:12px">'
        f'<tr><th style="{th};text-align:left">Contrato / Mês ou Cadência / Pedido</th>'
        f'<th style="{th}">Meta</th>'
        f'<th style="{th}">Volume Fiscal</th>'
        f'<th style="{th}">Vol. Entregue</th>'
        f'<th style="{th}">Bônus (R$)</th></tr>')

    def linha(rotulo_, nivel, meta, fiscal, entregue, bonus):
        # `meta` e `fiscal` None viram travessao: no nivel do mes nao ha' volume
        # fiscal agregado (ver MesBonusNo), e meta so' existe nos niveis em que
        # ela e' do contrato — contrato, mes e cadencia. Mesma leitura da tela.
        est = _celula_email(nivel)
        return (f'<tr><td style="{_celula_email(nivel, indent=True)};'
                f'text-align:left">{_esc(rotulo_)}</td>'
                f'<td style="{est};text-align:right">{_num(meta)}</td>'
                f'<td style="{est};text-align:right">{_num(fiscal)}</td>'
                f'<td style="{est};text-align:right">{_num(entregue)}</td>'
                f'<td style="{est};text-align:right">{_num(bonus)}</td></tr>')

    for c in rel.contratos:
        titulo = rotulo_contrato(c)
        if c.fazenda:
            titulo = f"{titulo} · {c.fazenda}"
        meta = meta_do_bonus(c)
        partes.append(linha(f"CONTRATO {titulo}", 0, meta, c.peso_nf, c.entregue,
                            c.bonus))
        if c.tipo_bonificacao == "VOLUME_ACUMULADO":
            # Por CADENCIA, nao por mes — mesma troca da tela e do PDF. A nota
            # fiscal do fornecedor sai do bonus do PEDIDO, que continua no
            # nivel de baixo; so' muda o agrupamento acima dele.
            for cad in c.cadencias:
                partes.append(linha(cad.rotulo, 1, cad.volume, cad.peso_nf,
                                    cad.entregue, cad.bonus))
                for p in cad.pedidos:
                    partes.append(linha(f"Pedido {p.numero_pedido} · {p.filial}",
                                        3, None, p.peso_nf, p.entregue, p.bonus))
            continue
        for m in c.meses:
            partes.append(linha(m.rotulo, 1, meta, None, m.entregue, m.bonus))
            for f in m.filiais:
                partes.append(linha(f.rotulo, 2, None, f.peso_nf, f.entregue,
                                    f.bonus))
                for p in f.pedidos:
                    partes.append(linha(f"Pedido {p.numero_pedido}", 3, None,
                                        p.peso_nf, p.entregue, p.bonus))

    tot = ("padding:7px 8px;font-weight:700;"
           f"background:{tema.TOTAL_FUNDO};"
           f"border-top:2px solid {tema.TOTAL_BORDA}")
    partes.append(
        f'<tr><td style="{tot}">TOTAL</td>'
        f'<td style="{tot};text-align:right">—</td>'
        f'<td style="{tot};text-align:right">{_num(rel.total_peso_nf)}</td>'
        f'<td style="{tot};text-align:right">{_num(rel.total_entregue)}</td>'
        f'<td style="{tot};text-align:right">{_num(rel.total_bonus)}</td>'
        "</tr></table>")

    partes.append(_html_notas_a_emitir(notas_a_emitir(rel), th))
    partes.append(
        f'<p style="font-size:11px;color:{tema.TEXTO_SECUNDARIO};margin:8px 0 0">'
        "Uma nota fiscal por pedido, emitida contra a filial FS do pedido, no "
        "valor de bônus indicado. O detalhamento completo está no relatório em "
        "anexo.</p>")
    partes.append("</div>")
    return "".join(partes)


def notas_a_emitir(rel):
    """
    Uma nota por pedido com bônus: contrato, pedido, filial FS destinatária
    (código, nome, CNPJ) e valor bruto.

    Os valores saem da MESMA apuração do fechamento de bonificação
    (fechamento_bonificacao._itens_do_relatorio): a nota que o fornecedor
    emite a partir deste e-mail é a que o fechamento vai procurar depois na
    ZCP015/FBL1N, pelo pedido e pelo valor. O CNPJ vem de
    core/services/filiais_fs.py.
    """
    from core.services.fechamento_bonificacao import _itens_do_relatorio
    from core.services.filiais_fs import dados_filiais

    filiais = dados_filiais()
    notas = []
    for it in _itens_do_relatorio(rel):
        f = filiais.get(it["filial"]) or {}
        notas.append({
            "contrato": it["numero_jur"] or it["numero_contrato"] or "-",
            "numero_pedido": it["numero_pedido"],
            "filial_codigo": it["filial"], "filial_nome": f.get("nome", ""),
            "cnpj": f.get("cnpj", ""), "valor": it["valor_bruto"],
        })
    return notas


def _html_notas_a_emitir(notas, th):
    """Tabela "Notas fiscais a emitir" do corpo do e-mail — 5 colunas, como a
    tabela do fechamento acima (o e-mail é lido no Outlook, que não lida bem
    com larguras diferentes empilhadas)."""
    from core.services.filiais_fs import formatar_cnpj

    if not notas:
        return ""
    td = f"padding:6px 8px;border-bottom:1px solid {tema.DIVISORIA};vertical-align:top"
    linhas = []
    for n in notas:
        filial = (f"{n['filial_codigo']} - {n['filial_nome']}" if n["filial_nome"]
                  else n["filial_codigo"] or "-")
        cnpj = (_esc(formatar_cnpj(n["cnpj"])) if n["cnpj"] else
                '<span style="color:#b91c1c;font-weight:600">CNPJ não cadastrado — '
                "confirme com a FS antes de emitir</span>")
        linhas.append(
            f'<tr><td style="{td};text-align:left">{_esc(n["contrato"])}</td>'
            f'<td style="{td};text-align:left">{_esc(n["numero_pedido"])}</td>'
            f'<td style="{td};text-align:left;font-weight:600">FS · {_esc(filial)}</td>'
            f'<td style="{td};text-align:left;white-space:nowrap">{cnpj}</td>'
            f'<td style="{td};text-align:right;font-weight:700">{_num(n["valor"])}</td></tr>')
    tot = ("padding:7px 8px;font-weight:700;"
           f"background:{tema.TOTAL_FUNDO};"
           f"border-top:2px solid {tema.TOTAL_BORDA}")
    total = sum(n["valor"] for n in notas)
    return (
        f'<div style="background:{tema.CABECALHO_FUNDO};color:{tema.CABECALHO_TEXTO};'
        'padding:9px 12px;border-radius:4px;font-weight:700;letter-spacing:.03em;'
        f'margin:18px 0 10px">NOTAS FISCAIS A EMITIR · UMA POR PEDIDO</div>'
        '<table cellspacing="0" cellpadding="0" '
        'style="border-collapse:collapse;width:100%;font-size:12px">'
        f'<tr><th style="{th};text-align:left">Contrato</th>'
        f'<th style="{th};text-align:left">Pedido</th>'
        f'<th style="{th};text-align:left">Destinatário (filial FS)</th>'
        f'<th style="{th};text-align:left">CNPJ do destinatário</th>'
        f'<th style="{th}">Valor da NF (R$)</th></tr>'
        + "".join(linhas)
        + f'<tr><td style="{tot}">TOTAL</td><td style="{tot}">{len(notas)} nota(s)</td>'
          f'<td style="{tot}"></td><td style="{tot}"></td>'
          f'<td style="{tot};text-align:right">{_num(total)}</td></tr></table>')


def montar_html_email(texto, bloco=""):
    """
    Corpo HTML completo: a mensagem escolhida e, abaixo, o bloco do fechamento.

    A ordem é fixa (texto e depois bloco) porque a prévia do modal exibe os dois
    na mesma sequência — é o que mantém "o que eu revisei" igual a "o que saiu".
    """
    paragrafos = "".join(
        f'<p style="margin:0 0 12px;line-height:1.5">'
        f'{_esc(p).replace(chr(10), "<br>")}</p>'
        for p in (texto or "").split("\n\n") if p.strip())
    return (f'<html><body style="{_EMAIL_FONTE}">'
            f"{paragrafos}{bloco}</body></html>")


# -- Mensagens do envio autônomo de bonificação --------------------------------
# Separadas de MENSAGENS porque o rito é outro: aqui NÃO se pede devolução do
# relatório assinado — a própria nota fiscal emitida é o aceite do valor. O
# prazo, quando existe, é o da EMISSÃO da nota, não o da devolução.
#
# As orientações de emissão vêm de ORIENTACOES_NF, o mesmo texto que o envio de
# faturamento usa dentro de TEXTO_BONIFICACAO: as duas rotas pedem a nota fiscal
# do mesmo jeito, e escrever isso duas vezes garantiria que um dia divergissem.

MENSAGENS_BONIFICACAO = {
    "nenhuma": {"rotulo": "Sem mensagem (escrever no Outlook)", "texto": ""},
    "fechamento_bonus": {
        "rotulo": "Fechamento de bonificação (com prazo)",
        "texto": (
            "Prezados,\n\n"
            "Segue o fechamento da bonificação referente a {periodo}, "
            "detalhado abaixo e no relatório em anexo.\n\n"
            "Solicitamos a conferência dos valores e a emissão das notas "
            "fiscais de venda até o dia {prazo}\n\n"
            "{pagamento}"
            "{orientacoes}\n\n"
            "Em caso de divergências, pedimos que nos sinalizem antes da "
            "emissão.\n\n"
            "Ficamos à disposição.\n\n"
            "Atenciosamente,\n"
        ),
    },
    "conferencia_bonus": {
        "rotulo": "Fechamento de bonificação (sem prazo)",
        "texto": (
            "Prezados,\n\n"
            "Segue o fechamento da bonificação referente a {periodo}, "
            "detalhado abaixo e no relatório em anexo.\n\n"
            "Solicitamos a conferência dos valores e a emissão das notas "
            "fiscais de venda correspondentes.\n\n"
            "{pagamento}"
            "{orientacoes}\n\n"
            "Em caso de divergências, pedimos que nos sinalizem antes da "
            "emissão.\n\n"
            "Ficamos à disposição.\n\n"
            "Atenciosamente,\n"
        ),
    },
}


def montar_texto_email_bonificacao(rel, modelo="nenhuma", prazo="", pagamento=""):
    """
    Corpo do e-mail do envio autônomo de bonificação.

    Mesma mecânica de montar_texto_email — marcadores resolvidos aqui e na
    prévia do modal, para os dois caminhos chegarem ao mesmo texto.
    """
    dados = MENSAGENS_BONIFICACAO.get(modelo) or MENSAGENS_BONIFICACAO["nenhuma"]
    if not dados["texto"]:
        return ""
    prazo_fmt = ""
    if prazo:
        partes = str(prazo).split("-")
        prazo_fmt = f"{partes[2]}/{partes[1]}" if len(partes) == 3 else str(prazo)
    return dados["texto"].format(periodo=_rotulo_periodo(rel.periodo),
                                 prazo=prazo_fmt,
                                 pagamento=frase_pagamento_bonus(pagamento),
                                 orientacoes=ORIENTACOES_NF)


def condicao_bonus(c):
    """
    A regra que dispara o bônus, em uma linha ("a cada 100,00 M3 acumulados").

    Numa folha de aprovação de pagamento, o tipo do bônus sozinho não basta:
    quem assina precisa ver contra qual meta o valor foi apurado sem abrir o
    contrato.
    """
    # Sem a unidade e sem repetir a regra: a unidade vai no cabecalho da coluna
    # (ver _unidade_comum) e a regra na coluna "Tipo de Bonus" ao lado. Texto
    # longo aqui quebra em duas linhas e engorda a tabela inteira.
    if c.tipo_bonificacao == "MENSAL":
        return f"{_num(c.meta_volume_bonus)}/mes"
    if c.tipo_bonificacao == "VOLUME_ACUMULADO":
        return f"cada {_num(c.meta_volume_bonus)}"
    if c.tipo_bonificacao == "FIM_CONTRATO":
        return f"total {_num(c.quantidade_contrato)}"
    return "-"


def _unidade_comum(relatorios):
    """
    A unidade dos contratos, se for uma só — para ir no cabeçalho em vez de se
    repetir em cada linha.

    Devolve "" quando há mais de uma: aí a unidade tem de continuar visível
    linha a linha, senão o documento somaria peras com maçãs em silêncio.
    """
    unidades = {c.unidade for r in relatorios for c in r.contratos if c.unidade}
    return unidades.pop() if len(unidades) == 1 else ""


# Quem assina a folha de bonificacao, na ordem em que assina.
CARGOS_ASSINATURA = (
    "Comprador(a) de Biomassa",
    "Coordenador(a) ou Gerente",
    "Supervisor(a) Administrativo(a)",
    "Supervisor(a) de Controladoria",
)


def _bloco_assinatura(est, largura, total, total_net=None):
    """
    Campo de "de acordo" ao pé do documento.

    KeepTogether: a declaração e as linhas de assinatura não podem cair em
    páginas diferentes — assinatura órfã numa página sem os valores não prova
    concordância com coisa alguma.

    SEM campo de data (decisão do usuário, 01/10/2026): era
    "Data: ____ / ____ / ________" para quem assina preencher, virou a data de
    geração por algumas horas, e saiu de vez. A data em que o documento foi
    produzido continua no SUBTÍTULO ("gerado em dd/mm/aaaa hh:mm", ver
    montar_pdf_bonificacao_consolidado), que é o que identifica de quando são os
    números — o ZCP015 é reimportado toda semana.
    """
    from reportlab.lib import colors
    from reportlab.platypus import KeepTogether, Paragraph, Spacer, Table, TableStyle

    # O valor AUTORIZADO e' o bruto — e' o que o fornecedor fatura e o que sai
    # no pagamento. O NET vem junto como informacao de custo (pedido do usuario,
    # 01/10/2026), entre parenteses para nao haver duvida sobre qual dos dois
    # esta' sendo aprovado.
    net_txt = f" (NET R$ {_num(total_net)})" if total_net is not None else ""
    declaracao = (
        "Declaro ter conferido os valores acima e estar de acordo com o "
        f"pagamento das bonificacoes relacionadas neste documento, no total de "
        f"R$ {_num(total)}{net_txt}.")

    linhas = Table(
        [[""] * len(CARGOS_ASSINATURA), list(CARGOS_ASSINATURA)],
        colWidths=[largura / len(CARGOS_ASSINATURA)] * len(CARGOS_ASSINATURA),
        rowHeights=[26, 12])
    linhas.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Helvetica", 7, 9),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6,
         colors.HexColor(tema.TEXTO_SECUNDARIO)),
        ("TEXTCOLOR", (0, 1), (-1, 1), colors.HexColor(tema.TEXTO_SECUNDARIO)),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
    ]))

    return KeepTogether([
        Spacer(1, 14),
        Paragraph("De acordo - aprovacao do pagamento das bonificacoes", est["secao"]),
        Paragraph(_esc(declaracao), est["base"]),
        Spacer(1, 16),
        linhas,
    ])


def montar_pdf_bonificacao_consolidado(relatorios, periodo=None, filtros_texto=""):
    """
    Bytes do PDF consolidado de bonificação — a folha que os gestores assinam
    para aprovar o pagamento.

    É a Tabela 1 da tela, de todos os fornecedores do filtro, num documento só:
    uma linha por fornecedor e, para quem tem mais de um contrato, uma linha de
    quebra por contrato. NÃO desce a mês, filial ou pedido — quem assina aprova
    o valor a pagar, e o rastro por pedido está no relatório individual.

    Documento INTERNO: ao contrário do PDF por fornecedor (que vai anexado ao
    e-mail), aqui os fornecedores convivem de propósito.
    """
    import io as _io
    from datetime import datetime
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    est = _pdf_estilos()
    rotulo = _rotulo_periodo(periodo or {})
    buf = _io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(A4),
        leftMargin=8 * mm, rightMargin=8 * mm,
        topMargin=_MARGEM_TOPO_MM * mm, bottomMargin=9 * mm,
        title=f"Bonificação Consolidada - {rotulo}",
    )
    largura = doc.width

    def cabecalho_rodape(canvas, documento):
        _marca_e_rodape(canvas, documento,
                        f"Bonificação Consolidada - {rotulo}")

    relatorios = sorted(relatorios, key=lambda r: r.fornecedor_nome)
    fluxo = [Paragraph("Bonificação Consolidada", est["titulo"])]

    # Separador "·" e nao "-": o proprio valor de um filtro pode conter hifen
    # ("Filial: 1001 - Lucas do Rio Verde"), e ai' nao daria para saber onde um
    # bloco do subtitulo termina e o outro comeca.
    sub = f"Periodo de referencia: {rotulo} · {len(relatorios)} fornecedor(es)"
    if filtros_texto:
        sub += f" · filtros: {filtros_texto}"
    gerado_em = datetime.now()
    sub += f" · gerado em {gerado_em:%d/%m/%Y %H:%M}"
    fluxo.append(Paragraph(_esc(sub), est["sub"]))

    if not relatorios:
        fluxo.append(Paragraph("Nenhum fornecedor com bonificacao no filtro "
                               "selecionado.", est["base"]))
        doc.build(fluxo, onFirstPage=cabecalho_rodape, onLaterPages=cabecalho_rodape)
        return buf.getvalue()

    def celula(txt, n):
        return Paragraph(_esc(txt), est["nivel"][n])

    def sub(txt):
        """Celula da linha de contrato: sem negrito e sem recuo."""
        return Paragraph(_esc(txt), est["base"])

    # Nº JUR e material em colunas proprias, e nao concatenados ao nome: no
    # rotulo eles empurravam o fornecedor para dentro da celula e a coluna
    # deixava de ser lida de cima a baixo.
    un = _unidade_comum(relatorios)
    sufixo = f" ({un})" if un else ""
    # "Bonus NET": o bruto menos a aliquota do contrato — leitura de CUSTO.
    # So' entra aqui e na tela; o PDF individual, o XLSX e o e-mail do
    # fornecedor seguem so' com o bruto, que e' o valor da nota fiscal dele.
    linhas = [["Fornecedor", "BP", "No JUR", "Material", "Tipo de Bonus",
               "Preco Bonus", f"Condicao{sufixo}", f"Volume Fiscal{sufixo}",
               f"Vol. Entregue{sufixo}", "Bonus (R$)", "Bonus NET (R$)",
               "Status"]]
    niveis = {}

    def tipo_de(c):
        return TIPO_BONUS_LABEL.get(c.tipo_bonificacao, c.tipo_bonificacao or "-")

    for r in relatorios:
        # Fornecedor de um contrato so' nao ganha linha de quebra: a linha dele
        # ja' carrega JUR, material, preco e condicao nas colunas certas.
        unico = r.contratos[0] if len(r.contratos) == 1 else None

        niveis[len(linhas)] = 0
        linhas.append([
            celula(r.fornecedor_nome, 0),
            r.fornecedor_bp or "-",
            celula(unico.numero_jur or unico.numero_contrato or "-", 0)
            if unico else "",
            celula(unico.material, 0) if unico else "",
            celula(tipo_de(unico), 0) if unico else "",
            _num(unico.preco_bonificacao) if unico else "",
            celula(condicao_bonus(unico), 0) if unico else "",
            _num(r.total_peso_nf), _num(r.total_entregue), _num(r.total_bonus),
            _num(r.total_bonus_net),
            celula(_status_bonus(unico.atingiu), 0) if unico else "",
        ])

        if unico:
            continue
        for c in r.contratos:
            # Faixa mais clara distingue a quebra (niveis=2), mas SEM recuo: o
            # texto indentado nao alinhava com a coluna da linha do fornecedor.
            niveis[len(linhas)] = 2
            linhas.append([
                "", "",
                sub(c.numero_jur or c.numero_contrato or "-"),
                sub(c.material), sub(tipo_de(c)),
                _num(c.preco_bonificacao),
                sub(condicao_bonus(c)),
                _num(c.peso_nf), _num(c.entregue), _num(c.bonus),
                _num(c.bonus_net),
                sub(_status_bonus(c.atingiu)),
            ])

    total = sum(r.total_bonus for r in relatorios)
    # Soma dos NET de cada fornecedor, nunca `total` netado por uma aliquota
    # media: contratos tem aliquotas diferentes entre si (9,25% e 9,26%
    # convivem na base).
    total_net = sum(r.total_bonus_net for r in relatorios)
    linhas.append(["TOTAL", "", "", "", "", "", "",
                   _num(sum(r.total_peso_nf for r in relatorios)),
                   _num(sum(r.total_entregue for r in relatorios)),
                   _num(total), _num(total_net), ""])

    # 12 colunas (somam 1.0). A coluna nova saiu do espaco das de texto, que
    # tinham folga; as de numero ja' estavam no limite do que cabe sem quebrar.
    prop = [0.13, 0.04, 0.07, 0.09, 0.09, 0.06, 0.09, 0.08, 0.08, 0.09, 0.09, 0.09]
    # Colunas de texto alinhadas a' esquerda, cabecalho junto; as de numero
    # ficam a' direita, que e' o padrao de _pdf_tabela.
    fluxo.append(_pdf_tabela(linhas, [largura * x for x in prop], niveis,
                             colunas_esquerda=(0, 1, 2, 3, 4, 6, 11),
                             destacar_ultima=True))
    fluxo.append(_bloco_assinatura(est, largura, total, total_net))

    doc.build(fluxo, onFirstPage=cabecalho_rodape, onLaterPages=cabecalho_rodape)
    return buf.getvalue()
