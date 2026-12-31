"""
Endpoints do relatório de Faturamento por fornecedor.

`bloco` devolve o HTML que a aba Acompanhamento de Contratos injeta ao expandir
um fornecedor — o MESMO HTML que a prévia do modal mostra (ver
core/services/relatorio_render.py::montar_html). Não há um renderizador para a
tela e outro para o documento.

O corpo do e-mail NÃO leva esta tabela: o relatório de Faturamento viaja como
anexo (PDF + XLSX, ver `_montar_anexos`) e o corpo fica com o recado da pessoa.
Quem vai no corpo é só o bloco de Bonificação, por outro renderizador.
"""
import calendar
import hashlib
import io
import re
from datetime import date, timedelta

from django.core.cache import cache
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core.models import Fornecedor, EnvioRelatorioFornecedor
from core.services import contatos as svc_contatos
from core.services.relatorio_faturamento import (
    contratos_com_entrega, montar_relatorio_fornecedor, totais_faturamento,
)
from core.services.relatorio_bonificacao import montar_relatorio_bonificacao
from core.services.relatorio_render import (
    montar_html, montar_html_bonificacao, montar_pdf, montar_xlsx,
    montar_pdf_bonificacao, montar_xlsx_bonificacao,
    montar_html_bloco_email_bonificacao, montar_html_email,
    montar_texto_whatsapp, montar_texto_email, montar_texto_email_bonificacao,
    MENSAGENS, MENSAGENS_BONIFICACAO, TEXTO_BONIFICACAO, ORIENTACOES_NF,
    TIPO_BONUS_LABEL, FRASE_PAGAMENTO_BONUS, _rotulo_periodo,
)
from core.services.relatorio_financeiro import (
    montar_pdf_financeiro, montar_relatorio_financeiro,
)
from core.views.fbl1n import partidas_do_fornecedor
from core.views.romaneios import _cache_key, CACHE_TTL_SEGUNDOS

# Cópia interna fixa em TODO e-mail de relatório a fornecedor (Acompanhamento
# e Bonificação). Não é configurável por envio de propósito: é registro interno
# da área, não escolha de quem está mandando — se virasse checkbox, o dia em
# que alguém desmarcasse seria justamente o envio que ninguém conseguiria
# reconstituir depois.
#
# Vai no Cc, não no Para: o destinatário do relatório é o fornecedor. E o
# rascunho continua editável no Outlook, então quem envia ainda pode tirar.
COPIA_INTERNA = (
    "originacaodebiomassa@fs.agr.br",
    "marcela.moura@fs.agr.br",
)

# Filtros do subbar que afetam quais contratos entram no relatório.
FILTROS = ("busca", "material", "grupo", "fazenda", "status", "tipo",
           "fornecimento", "frete", "filial", "tipo_bonificacao", "status_bonus",
           "com_entrega", "tem_bonus",
           "antecipacao", "cadencias")
PERIODO = ("exercicio", "periodo", "data_inicio", "data_fim")

# Janela em que um envio igual é considerado repetido — avisa, nunca bloqueia.
JANELA_DUPLICADO_H = 12


def _params(request, chaves):
    fonte = request.GET if request.method == "GET" else {**request.GET.dict(),
                                                         **request.data}
    return {k: fonte[k] for k in chaves if fonte.get(k)}


def _usuario(request):
    u = getattr(request, "user", None)
    return (getattr(u, "email", "") or getattr(u, "username", "") or "") if u else ""


def _relatorio(fornecedor, request):
    return montar_relatorio_fornecedor(
        fornecedor, periodo=_params(request, PERIODO),
        filtros=_params(request, FILTROS))


def _relatorio_bonus(fornecedor, request):
    """
    Árvore de bonificação do fornecedor — a MESMA que a aba Bonificação mostra.

    O anexo de bônus não recalcula nada: sai de `montar_relatorio_bonificacao`,
    a função que alimenta o endpoint `bloco_bonificacao` da tela, com o mesmo
    período e os mesmos filtros. Se o número divergisse do que o usuário viu na
    aba antes de enviar, o relatório assinado pelo fornecedor não fecharia com o
    sistema.
    """
    return montar_relatorio_bonificacao(
        fornecedor, periodo=_params(request, PERIODO),
        filtros=_params(request, FILTROS))


# Espaco no limite do nome de arquivo. O maior caso real hoje (FS FLORESTAL
# JACIARA, 14 contratos) da' 163 caracteres — cabe nos 255 do Windows, mas um
# fornecedor novo com mais contratos estouraria; dai' o corte com contagem.
_LIMITE_NOME_ARQUIVO = 180


def _parte_arquivo_com_underscore(texto):
    """Como _parte_arquivo, mas mantendo "_" entre as palavras."""
    import unicodedata
    limpo = (unicodedata.normalize("NFKD", str(texto or ""))
             .encode("ascii", "ignore").decode())
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9]+", "_", limpo)).strip("_")


def _parte_arquivo(texto):
    """Trecho seguro para nome de arquivo: sem acento, espaço nem separador."""
    import unicodedata
    limpo = (unicodedata.normalize("NFKD", str(texto or ""))
             .encode("ascii", "ignore").decode())
    # Espacos internos somem (e nao viram "_"): o "_" separa os campos do nome,
    # entao "SPOT 354" virando "SPOT_354" faria parecer dois contratos.
    return re.sub(r"[^A-Za-z0-9]", "", limpo)


def _base_nome(fornecedor, contratos, rotulo):
    """
    Base do nome de arquivo, no padrão NOME_FORNECEDOR_JUR1_JUR2_PERIODO.

    Recebe a lista de contratos em vez do relatório inteiro porque os anexos de
    bonificação nomeiam-se pelos JUR dos contratos COM bônus, que são um
    subconjunto dos do faturamento.
    """
    # O nome do fornecedor mantem "_" entre palavras; os identificadores, nao.
    nome = _parte_arquivo_com_underscore(fornecedor.nome) or "FORNECEDOR"

    vistos, ids = set(), []
    for c in contratos:
        ident = _parte_arquivo(c.numero_jur or c.numero_contrato or "")
        if ident and ident not in vistos:      # o mesmo JUR aparece em contratos distintos
            vistos.add(ident)
            ids.append(ident)

    periodo = _parte_arquivo_com_underscore(rotulo.replace("/", "_"))
    base = "_".join(filter(None, [nome, "_".join(ids), periodo]))
    if len(base) <= _LIMITE_NOME_ARQUIVO:
        return base

    # Corta a lista de contratos, nunca o fornecedor nem o periodo — sao eles
    # que identificam o arquivo para quem recebe.
    cabem, usados = [], 0
    fixo = len(nome) + len(periodo) + 20      # margem para "_e_mais_NN_"
    for ident in ids:
        if fixo + usados + len(ident) + 1 > _LIMITE_NOME_ARQUIVO:
            break
        cabem.append(ident)
        usados += len(ident) + 1
    restantes = len(ids) - len(cabem)
    return "_".join(filter(None, [nome, "_".join(cabem),
                                  f"e_mais_{restantes}" if restantes else "",
                                  periodo]))


def _filiais_fs(*rels):
    """
    Denominação das filiais FS do envio, para o assunto: "FS Sorriso", ou
    "FS Lucas do Rio Verde / FS Sorriso" quando há mais de uma.

    Sai das filiais que ESTÃO nos relatórios — no faturamento, as que tiveram
    movimento no período (só elas entram na árvore); na bonificação, as dos
    meses apurados. Com o filtro de filial da barra fica só ela. Assim o
    assunto nunca cita filial que não aparece nos anexos.

    String vazia quando não há filial nenhuma (ex. só faturamento sem
    romaneio): o assunto simplesmente fica sem o trecho.
    """
    nomes = {}
    for rel in rels:
        if rel is None:
            continue
        for c in rel.contratos:
            filiais = list(getattr(c, "filiais", []))
            for m in getattr(c, "meses", []):
                filiais += m.filiais
            for f in filiais:
                if f.codigo:
                    nomes.setdefault(f.codigo, f.nome or f.codigo)
    return " / ".join(f"FS {nomes[k]}" for k in sorted(nomes))


def _sufixo_assunto(rotulo, fornecedor, *rels):
    """Fim comum dos assuntos: "- período - FS filial - fornecedor"."""
    return " - ".join(filter(None, [rotulo, _filiais_fs(*rels), fornecedor.nome]))


def _assunto_e_anexos(fornecedor, rel, rel_bonus=None, com_fbl1n=False):
    """
    Assunto e nomes dos anexos, na ordem em que serão anexados.

    Existe num lugar só para a prévia do modal mostrar exatamente o que o envio
    vai gerar — se cada lado montasse o seu, a prévia poderia mentir.

    `rel_bonus`: quando informado (e com contratos), o fechamento de bonificação
    vai junto — o assunto muda e entram mais dois anexos. O sufixo
    "_BONIFICACAO" não é decoração: se todos os contratos do fornecedor tiverem
    bônus, os dois relatórios têm a MESMA lista de JUR e sairiam com nomes
    idênticos, e o Outlook renomearia um deles para "(2)".

    `com_fbl1n`: o Relatório Financeiro (PDF, a partir do FBL1N) vai por
    último, e o assunto passa a citá-lo ("+ Relatório Financeiro") — quem
    recebe vê na caixa de entrada que a posição de pagamentos veio junto.
    """
    rotulo = _rotulo_periodo(rel.periodo)
    base = _base_nome(fornecedor, rel.contratos, rotulo)
    nomes = [f"{base}.pdf", f"{base}.xlsx"]

    # O documento traz o que chegou (romaneio) E o que ja' foi faturado (nota
    # fiscal) — o numero acionavel para o fornecedor e' o "a faturar". Um
    # assunto so' de "recebimento" descreveria metade e esconderia justamente a
    # parte que pede acao dele.
    assunto = ("Relatório de Recebimento e Faturamento de Biomassa - "
               + _sufixo_assunto(rotulo, fornecedor, rel))

    if rel_bonus is not None and rel_bonus.contratos:
        base_bonus = _base_nome(fornecedor, rel_bonus.contratos, rotulo)
        nomes += [f"{base_bonus}_BONIFICACAO.pdf", f"{base_bonus}_BONIFICACAO.xlsx"]
        # "Fechamento" avisa, ja' na caixa de entrada, que ha' acao a tomar
        # sobre o bonus — a emissao das notas fiscais de venda.
        assunto = ("Relatório de Recebimento e Faturamento + Fechamento de "
                   "Bonificação - " + _sufixo_assunto(rotulo, fornecedor, rel, rel_bonus))

    if com_fbl1n:
        nomes.append(f"{base}_FINANCEIRO.pdf")
        titulo, sep, resto = assunto.partition(" - ")
        assunto = f"{titulo} + Relatório Financeiro{sep}{resto}"

    return assunto, nomes



def corte_padrao(periodo):
    """
    Período de corte que o modal sugere para o relatório financeiro: o mesmo
    do relatório de Faturamento, em datas — do 1º dia do primeiro mês ao
    último dia do último mês. (None, None) quando o envio não tem período
    (histórico completo): aí o financeiro também vai sem corte.
    """
    from core.views.romaneios import meses_de_texto

    if periodo.get("data_inicio") or periodo.get("data_fim"):
        return (_data_iso(periodo.get("data_inicio")),
                _data_iso(periodo.get("data_fim")))
    ano = periodo.get("exercicio")
    if not ano:
        return None, None
    ano = int(ano)
    meses = sorted(meses_de_texto(periodo.get("periodo"))) or list(range(1, 13))
    ultimo = calendar.monthrange(ano, meses[-1])[1]
    return date(ano, meses[0], 1), date(ano, meses[-1], ultimo)


def _data_iso(valor):
    """'2026-10-31' -> date; vazio -> None. Data inválida levanta SemConteudo,
    que a view devolve como 400 com a mensagem."""
    if not valor:
        return None
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        raise SemConteudo(f"Data inválida no período de corte: {valor}")


def rotulo_corte(inicio, fim):
    br = lambda d: d.strftime("%d/%m/%Y")
    if inicio and fim:
        return f"{br(inicio)} a {br(fim)}"
    if fim:
        return f"até {br(fim)}"
    if inicio:
        return f"a partir de {br(inicio)}"
    return "histórico completo"


def _corte_do_request(request, rel):
    """
    Corte escolhido no modal (`fin_inicio`/`fin_fim`); sem nenhum dos dois,
    o padrão do período do faturamento. Os dois campos vazios de propósito
    ("sem corte") chegam como `fin_sem_corte`.
    """
    fonte = request.GET if request.method == "GET" else request.data
    if fonte.get("fin_sem_corte"):
        return None, None
    inicio, fim = _data_iso(fonte.get("fin_inicio")), _data_iso(fonte.get("fin_fim"))
    if not inicio and not fim:
        return corte_padrao(rel.periodo)
    if inicio and fim and inicio > fim:
        raise SemConteudo("No período de corte, a data inicial é maior que a final.")
    return inicio, fim


def _relatorio_financeiro(fornecedor, rel, inicio=None, fim=None):
    """
    Relatório Financeiro do fornecedor — o anexo opcional "FBL1N" do e-mail
    de conferência. É o MESMO documento do botão de relatório da aba
    Financeiro (core/services/relatorio_financeiro.py), recortado pelo PERÍODO
    DE CORTE do envio, que não precisa ser o mês do faturamento: o
    recebimento pode ir do mês fechado e o financeiro até hoje.
    """
    bp = str(fornecedor.bp or "").strip()
    return montar_relatorio_financeiro(
        int(bp) if bp.isdigit() else 0,
        # So' o corte recorta: sem datas e' o historico inteiro, nunca o mes
        # do faturamento por tabela.
        partidas_do_fornecedor(fornecedor, {}, inicio, fim),
        fornecedor.nome, rotulo_corte(inicio, fim))


def _hash(rel):
    """Impressão digital dos números — usada só para detectar reenvio idêntico."""
    bruto = "|".join(
        f"{c.numero_jur}:{c.total_historico.a_faturar:.2f}:{c.valor_a_faturar:.2f}"
        for c in rel.contratos)
    return hashlib.sha256(bruto.encode()).hexdigest()


def _html_cacheado(fornecedor, request):
    """
    HTML do bloco, cacheado JÁ RENDERIZADO — não só os dados.

    É determinístico a partir de (fornecedor, filtros, período), então a segunda
    expansão do mesmo fornecedor, por qualquer usuário e em qualquer máquina,
    não repete nem a agregação nem a montagem da árvore. No pior caso medido
    (17 contratos, 1210 notas) isso troca ~3,6s por leitura de disco.
    Invalidação vem de graça dos cache.clear() que já existem (import/limpeza de
    ZCP015/KOB1 e escrita em Contrato/PedidoFilho).
    """
    periodo, filtros = _params(request, PERIODO), _params(request, FILTROS)
    chave = _cache_key("rel_fornecedor_bloco", fornecedor.pk,
                       *(f"{k}={v}" for k, v in sorted({**periodo, **filtros}.items())))
    html = cache.get(chave)
    if html is None:
        html = montar_html(_relatorio(fornecedor, request))
        cache.set(chave, html, CACHE_TTL_SEGUNDOS)
    return html


@api_view(["GET"])
def bloco(request, pk):
    """HTML do relatório de um fornecedor, para a tela."""
    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    return HttpResponse(_html_cacheado(fornecedor, request),
                        content_type="text/html; charset=utf-8")


@api_view(["GET"])
def bloco_bonificacao(request, pk):
    """
    HTML do relatório de Bonificação de um fornecedor, para a aba Bonificação.

    Mesmo desenho do `bloco` de Faturamento: um renderizador só (o mesmo HTML
    serviria prévia e e-mail, se o envio for estendido a esta aba) e cache do
    HTML já montado, invalidado pelos mesmos gatilhos de dado.
    """
    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    return HttpResponse(_html_bonificacao_cacheado(fornecedor, request),
                        content_type="text/html; charset=utf-8")


def _html_bonificacao_cacheado(fornecedor, request):
    """HTML do relatório de bonificação, cacheado já renderizado (ver
    _html_cacheado, mesma mecânica e mesmos gatilhos de invalidação)."""
    from core.services.fechamento_bonificacao import versao_cache
    periodo, filtros = _params(request, PERIODO), _params(request, FILTROS)
    # A impressão digital dos fechamentos entra na chave: o HTML mostra a NF
    # lançada na linha do pedido, e fechar/vincular não passa pelos gatilhos de
    # dado (cache.clear das importações).
    chave = _cache_key("rel_bonificacao_bloco_v5", fornecedor.pk,
                       f"fech={versao_cache(fornecedor.pk)}",
                       *(f"{k}={v}" for k, v in sorted({**periodo, **filtros}.items())))
    html = cache.get(chave)
    if html is None:
        html = montar_html_bonificacao(
            montar_relatorio_bonificacao(fornecedor, periodo=periodo, filtros=filtros))
        cache.set(chave, html, CACHE_TTL_SEGUNDOS)
    return html


@api_view(["GET"])
def totais(request):
    """
    Números dos cards do topo da aba.

    Existe para a tela parar de baixar as agregações por pedido só para somar no
    cliente — antes eram três requisições pesadas (volumes, transportadoras e
    notas fiscais) a cada abertura da aba, mesmo sem ninguém expandir nada.
    """
    from core.views.export_gestao_contratos import _contratos_filtrados

    periodo, filtros = _params(request, PERIODO), _params(request, FILTROS)
    # Sufixo de versao no prefixo: o cache destes totais nao expira
    # (CACHE_TTL_SEGUNDOS = None), entao trocar o CONJUNTO de chaves do dict
    # exige invalidar — senao a tela recebe o payload antigo, sem os campos
    # novos, ate' alguem importar algo e disparar um cache.clear().
    chave = _cache_key("rel_fornecedor_totais_v3",
                       *(f"{k}={v}" for k, v in sorted({**periodo, **filtros}.items())))
    dados = cache.get(chave)
    if dados is None:
        contratos = _contratos_filtrados(request)
        if filtros.get("com_entrega"):
            # "Teve entrega" depende do ZCP015 do período, não do cadastro, por
            # isso não cabe em `_contratos_filtrados`.
            contratos = contratos_com_entrega(contratos, periodo,
                                              filtros.get("filial", ""))
        dados = totais_faturamento(contratos, periodo, filtros.get("filial", ""))
        dados["qtd_contratos"] = len(contratos)
        # Ids dos contratos que sobraram, como em `totais_bonificacao`: a lista
        # de fornecedores é filtrada no cliente, que não baixa o ZCP015 e não
        # tem como decidir sozinho quem entregou. Sem esta lista o filtro
        # valeria no bloco expandido e não na lista — o pior dos mundos.
        dados["contratos"] = sorted(c.id for c in contratos)
        cache.set(chave, dados, CACHE_TTL_SEGUNDOS)
    return Response(dados)


@api_view(["GET"])
def aquecer(request):
    """
    Pré-calcula, para o período da barra, os agregados GLOBAIS que a prévia de
    envio usa: entregas ZCP015 com detalhe (Tabelas 2 e 3) e os quatro de
    bonificação. São os mesmos para qualquer fornecedor e ficam no cache.

    Sem isto a PRIMEIRA prévia depois de um cache.clear() (importação, edição
    de contrato) pagava ~5 s sozinha — os cards da aba só aquecem os volumes
    sem detalhe, e a bonificação nem isso — e disparava o aviso de "conexão
    VPN" sem ter nada a ver com rede. A tela chama em segundo plano assim que
    os cards carregam, enquanto a pessoa ainda escolhe o fornecedor.
    """
    from core.services.relatorio_bonificacao import _dados_do_periodo
    from core.services.relatorio_faturamento import _agregados

    periodo = _params(request, PERIODO)
    _agregados(None, com_detalhe=False)
    _agregados(periodo)
    _dados_do_periodo(periodo)
    return Response({"ok": True})


@api_view(["GET"])
def totais_bonificacao(request):
    """
    Cards do topo da aba Bonificação: contratos com bônus, volume entregue e
    bônus calculado no período.

    Mesmo motivo do `totais` de Faturamento: a tela deixa de baixar o agregado
    por pedido e o bônus de todos os contratos só para somar no cliente.
    """
    from core.views.export_gestao_contratos import _contratos_filtrados
    from core.services.relatorio_bonificacao import _dados_do_periodo

    periodo, filtros = _params(request, PERIODO), _params(request, FILTROS)
    chave = _cache_key("rel_bonificacao_totais_v2",
                       *(f"{k}={v}" for k, v in sorted({**periodo, **filtros}.items())))
    dados = cache.get(chave)
    if dados is None:
        # Os cards SOMAM AS ARVORES, em vez de refazer a conta por fora. Antes
        # recalculavam, e com filtro de filial davam outro numero: creditavam o
        # bonus INTEIRO do contrato a' filial, enquanto a arvore rateia pelo que
        # aquela filial entregou (R$ 2,55 mi contra R$ 1,09 mi no caso medido).
        # Somando a arvore, card, bloco, Excel e PDF passam a ter uma fonte so'
        # — e o filtro de status, que ja' vive dentro dela, deixa de ser
        # reimplementado aqui.
        contratos = [c for c in _contratos_filtrados(request) if c.tem_bonificacao]
        fornecedores = {}
        for c in contratos:
            fornecedores.setdefault(c.fornecedor_id, c.fornecedor)

        # `dados` uma vez so' para todos: sao os quatro agregados do periodo,
        # iguais para qualquer fornecedor.
        do_periodo = _dados_do_periodo(periodo) if fornecedores else None
        relatorios = [montar_relatorio_bonificacao(f, periodo=periodo,
                                                   filtros=filtros, dados=do_periodo)
                      for f in fornecedores.values()]
        dados = {
            "qtd_contratos": sum(len(r.contratos) for r in relatorios),
            "entregue": round(sum(r.total_entregue for r in relatorios), 2),
            "bonus": round(sum(r.total_bonus for r in relatorios), 2),
            # Soma dos NET de cada arvore, nunca `bonus` netado por uma
            # aliquota media: contratos tem aliquotas diferentes entre si.
            "bonus_net": round(sum(r.total_bonus_net for r in relatorios), 2),
            # Ids dos contratos que sobraram. A lista de fornecedores da tela e'
            # filtrada no cliente, que nao tem como recalcular `atingiu` — sem
            # esta lista o filtro de status valeria no bloco e nao na lista.
            "contratos": sorted(c.contrato_id for r in relatorios
                                for c in r.contratos),
        }
        cache.set(chave, dados, CACHE_TTL_SEGUNDOS)
    return Response(dados)


@api_view(["GET"])
def previa(request, pk):
    """
    Alimenta o modal de envio: destinatários, o HTML que será enviado, os
    totais e os avisos. O HTML é o mesmo do `bloco` — a prévia não pode
    divergir do que sai.
    """
    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    rel = _relatorio(fornecedor, request)
    telefones = svc_contatos.telefones_do_fornecedor(fornecedor)
    # As duas variantes de assunto/anexos vao juntas na resposta para o modal
    # alternar o checkbox sem uma segunda ida ao servidor — e sem montar o nome
    # do arquivo por conta propria, que e' como a previa comecaria a mentir.
    rel_bonus = _relatorio_bonus(fornecedor, request)
    assunto, anexos = _assunto_e_anexos(fornecedor, rel)
    assunto_bonus, anexos_bonus = _assunto_e_anexos(fornecedor, rel, rel_bonus)
    # Nome do anexo FBL1N pronto, pelo mesmo motivo das variantes acima.
    anexo_fbl1n = _assunto_e_anexos(fornecedor, rel, com_fbl1n=True)[1][-1]
    fin_inicio, fin_fim = corte_padrao(rel.periodo)
    rel_fin = _relatorio_financeiro(fornecedor, rel, fin_inicio, fin_fim)
    assunto_fin = _assunto_e_anexos(fornecedor, rel, com_fbl1n=True)[0]
    assunto_bonus_fin = _assunto_e_anexos(fornecedor, rel, rel_bonus, com_fbl1n=True)[0]

    ultimo = (EnvioRelatorioFornecedor.objects
              .filter(fornecedor=fornecedor,
                      enviado_em__gte=timezone.now() - timedelta(hours=JANELA_DUPLICADO_H))
              .first())

    return Response({
        "fornecedor": {"id": fornecedor.id, "nome": fornecedor.nome,
                       "bp": fornecedor.bp},
        "emails": svc_contatos.emails_do_fornecedor(fornecedor),
        # O modal mostra a cópia interna em vez de deixá-la invisível: quem
        # envia tem de saber quem mais vai receber antes de clicar.
        "copia": list(COPIA_INTERNA),
        "telefones": telefones,
        "qtd_contratos": len(rel.contratos),
        "periodo_rotulo": _rotulo_periodo(rel.periodo),
        "volume_a_faturar": round(rel.total_historico.a_faturar, 2),
        "valor_a_faturar": round(rel.valor_a_faturar, 2),
        "tem_negativos": rel.tem_negativos,
        "html": _html_cacheado(fornecedor, request),
        "texto_whatsapp": montar_texto_whatsapp(rel),
        "assunto": assunto,
        "anexos": anexos,
        # Bonificacao: habilita o checkbox e alimenta o aviso de bonus zerado.
        "tem_bonificacao": bool(rel_bonus.contratos),
        "bonus_no_periodo": round(rel_bonus.total_bonus, 2),
        "qtd_contratos_bonificacao": len(rel_bonus.contratos),
        "assunto_bonificacao": assunto_bonus,
        "anexos_bonificacao": anexos_bonus,
        # Paragrafo das notas fiscais, para a previa substituir o marcador
        # {bonus} do modelo — o texto continua existindo so' em Python.
        "texto_bonificacao": TEXTO_BONIFICACAO,
        # Frase da data de pagamento do bonus, com {data} para a previa
        # preencher (ver frase_pagamento_bonus, que faz o mesmo no envio).
        "texto_pagamento_bonus": FRASE_PAGAMENTO_BONUS,
        # Opcao "anexar o relatorio financeiro (FBL1N)": habilita o checkbox e
        # mostra quantas notas vao no PDF. Sem BP numerico nao ha' como casar
        # com o FBL1N.
        "fbl1n": {
            "bp_valido": str(fornecedor.bp or "").strip().isdigit(),
            "qtd_notas": len(rel_fin.notas),
            # Periodo de corte sugerido (o do faturamento); o modal deixa
            # trocar e reconsulta `previa_financeiro`.
            "data_inicio": fin_inicio.isoformat() if fin_inicio else "",
            "data_fim": fin_fim.isoformat() if fin_fim else "",
            "rotulo_corte": rel_fin.periodo_rotulo,
            "pago": rel_fin.pago, "a_pagar": rel_fin.a_pagar,
            "vencido": rel_fin.vencido,
            "assunto": assunto_fin,
            "assunto_bonificacao": assunto_bonus_fin,
            "anexo": anexo_fbl1n,
        },
        # Faixa do mes de fechamento + quebra por filial/pedido. Vai TAL QUAL
        # no corpo do e-mail quando a bonificacao acompanha o envio; a previa
        # exibe este mesmo HTML para a revisao valer.
        "html_corpo_bonificacao": montar_html_bloco_email_bonificacao(rel_bonus),
        # `texto` ja' vem com o periodo preenchido; o {prazo} fica como
        # marcador para a previa substituir pela data escolhida na hora. O
        # texto que REALMENTE vai no e-mail continua sendo gerado no envio,
        # pela mesma funcao — a previa so' antecipa o resultado.
        "modelos_mensagem": [
            {"id": k, "rotulo": v["rotulo"],
             "exige_prazo": "{prazo}" in v["texto"],
             "texto": v["texto"].replace("{periodo}", _rotulo_periodo(rel.periodo))}
            for k, v in MENSAGENS.items()
        ],
        "avisos": _avisos(rel, fornecedor),
        "ultimo_envio": None if not ultimo else {
            "quando": ultimo.enviado_em.isoformat(), "usuario": ultimo.usuario,
            "canal": ultimo.canal,
            "mesmo_conteudo": ultimo.hash_conteudo == _hash(rel),
        },
    })


@api_view(["GET"])
def previa_financeiro(request, pk):
    """
    Recalcula o resumo do relatório financeiro quando o período de corte muda
    no modal — sem refazer a prévia inteira (faturamento + bonificação), que é
    a parte cara.
    """
    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    rel = _relatorio(fornecedor, request)
    try:
        inicio, fim = _corte_do_request(request, rel)
    except SemConteudo as e:
        return Response({"detail": str(e)}, status=400)
    rel_fin = _relatorio_financeiro(fornecedor, rel, inicio, fim)
    return Response({
        "qtd_notas": len(rel_fin.notas),
        "rotulo_corte": rel_fin.periodo_rotulo,
        "pago": rel_fin.pago, "a_pagar": rel_fin.a_pagar,
        "vencido": rel_fin.vencido,
    })


def _avisos(rel, fornecedor):
    """
    Sinaliza o que o usuário precisa saber ANTES de mandar para fora.

    O aviso de numero_pedido repetido cobre um risco real: PedidoFilho.
    numero_pedido não tem unique=True e os volumes são chaveados por ele —
    dois fornecedores com o mesmo número (erro de digitação) trocariam volume
    entre si. É um problema que já existe no export interno, mas cuja gravidade
    muda quando o documento vai para terceiro.
    """
    from core.models import PedidoFilho

    avisos = []
    if not svc_contatos.emails_do_fornecedor(fornecedor):
        avisos.append("Fornecedor sem e-mail cadastrado.")
    if not any(t["e164"] for t in svc_contatos.telefones_do_fornecedor(fornecedor)):
        avisos.append("Fornecedor sem telefone válido para WhatsApp.")

    numeros = [p.numero_pedido for c in rel.contratos for f in c.filiais
               for p in f.pedidos if p.numero_pedido and p.numero_pedido != "-"]
    if numeros:
        repetidos = (PedidoFilho.objects
                     .filter(numero_pedido__in=numeros)
                     .exclude(contrato__fornecedor_id=fornecedor.id)
                     .values_list("numero_pedido", flat=True).distinct())
        if repetidos:
            avisos.append(
                "Números de pedido também usados por outro fornecedor: "
                + ", ".join(sorted(repetidos))
                + ". Confira os volumes antes de enviar.")
    return avisos


def _registrar(fornecedor, rel, canal, destinatarios, request, assunto="",
               status="PREPARADO", erro=""):
    return EnvioRelatorioFornecedor.objects.create(
        fornecedor=fornecedor, canal=canal, status=status,
        destinatarios=", ".join(destinatarios), assunto=assunto,
        periodo=_rotulo_periodo(rel.periodo),
        contratos_jur=", ".join(c.numero_jur or c.numero_contrato or "-"
                                for c in rel.contratos),
        qtd_contratos=len(rel.contratos),
        volume_a_faturar=round(rel.total_historico.a_faturar, 2),
        valor_a_faturar=round(rel.valor_a_faturar, 2),
        hash_conteudo=_hash(rel), usuario=_usuario(request), erro=erro,
    )


class SemConteudo(Exception):
    """Nada a gerar com o filtro atual — a mensagem vai direto para a tela."""


def _montar_anexos(fornecedor, request, incluir_bonus, somente_pdf=False,
                   incluir_fbl1n=False):
    """
    Assunto e anexos do relatório do fornecedor: PDF + XLSX, mais o par de
    bonificação quando pedido.

    Existe num lugar só porque dois consumidores partem dos MESMOS arquivos —
    `enviar_email` (anexa no rascunho) e `exportar` (baixa o PDF). Se cada um
    montasse o seu, o arquivo arquivado poderia ter nome ou conteúdo diferente
    do que o fornecedor recebeu, e ninguém notaria até dar divergência numa
    conferência.

    `somente_pdf` pula a geração das planilhas — é o que o export usa. Não é
    micro-otimização: no fornecedor com 17 contratos o xlsx tem ~300 KB e
    montá-lo para descartar em seguida custa segundos de espera na tela.

    Levanta SemConteudo quando o filtro não seleciona contrato — não anexar em
    silêncio é deliberado: um e-mail pedindo nota fiscal de bônus sem o
    demonstrativo do bônus é pior que um erro. O mesmo vale para o relatório
    financeiro pedido sem nenhuma nota FBL1N no período.
    """
    _XLSX = "vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    rel = _relatorio(fornecedor, request)
    if not rel.contratos:
        raise SemConteudo("Nenhum contrato no filtro selecionado.")

    rel_bonus = _relatorio_bonus(fornecedor, request) if incluir_bonus else None
    if incluir_bonus and not rel_bonus.contratos:
        raise SemConteudo("Nenhum contrato com bonificação no filtro selecionado.")

    rel_fin = None
    if incluir_fbl1n:
        rel_fin = _relatorio_financeiro(fornecedor, rel,
                                        *_corte_do_request(request, rel))
        if not rel_fin.notas:
            raise SemConteudo("Nenhuma nota fiscal FBL1N do fornecedor no "
                              "período selecionado.")

    assunto, nomes = _assunto_e_anexos(fornecedor, rel, rel_bonus,
                                       com_fbl1n=incluir_fbl1n)
    anexos = [(nomes[0], montar_pdf(rel), "application", "pdf")]
    if not somente_pdf:
        anexos.append((nomes[1], montar_xlsx(rel), "application", _XLSX))
    if rel_bonus is not None:
        anexos.append((nomes[2], montar_pdf_bonificacao(rel_bonus), "application", "pdf"))
        if not somente_pdf:
            anexos.append((nomes[3], montar_xlsx_bonificacao(rel_bonus), "application", _XLSX))
    if rel_fin is not None:
        anexos.append((nomes[-1], montar_pdf_financeiro(rel_fin), "application", "pdf"))
    return assunto, anexos, rel, rel_bonus


def juntar_pdfs(partes):
    """Um PDF só, com as páginas de cada parte na ordem (vetorial, sem
    rasterizar: o pdfium copia as páginas como estão)."""
    if len(partes) == 1:
        return partes[0]
    import pypdfium2 as pdfium

    destino = pdfium.PdfDocument.new()
    fontes = []
    try:
        for dados in partes:
            fonte = pdfium.PdfDocument(dados)
            fontes.append(fonte)
            destino.import_pages(fonte)
        saida = io.BytesIO()
        destino.save(saida)
        return saida.getvalue()
    finally:
        for f in fontes:
            f.close()
        destino.close()


def _escolha(request, chave):
    """Opção do modal de export: "1" = quero (erro se não houver), "0" = não
    quero, ausente = None (entra se houver)."""
    valor = request.GET.get(chave)
    if valor in (None, ""):
        return None
    return valor not in ("0", "false", "False")


@api_view(["GET"])
def exportar(request, pk):
    """
    Devolve o relatório do fornecedor em PDF, para arquivar ou anexar à mão.

    Desde 07/12/2026 (pedido do usuário) é UM PDF só, na ordem:
    1. o relatório de recebimento e faturamento — o mesmo PDF que o e-mail
       anexa (`montar_pdf`);
    2. o fechamento de bonificação, quando o fornecedor tem contrato com bônus
       no filtro — o mesmo da aba Bonificação e do anexo do e-mail
       (`_relatorio_bonus` + `montar_pdf_bonificacao`);
    3. o relatório financeiro (FBL1N), quando o fornecedor tem BP numérico e
       notas no corte — o padrão é o período do faturamento, como o modal de
       envio sugere (`fin_inicio`/`fin_fim`/`fin_sem_corte` trocam o corte).
    O modal de export da tela escolhe as partes (`bonus` e `financeiro` = "1"
    ou "0", e o período de corte do financeiro), como o modal de envio: parte
    pedida que não existe dá 400 com o motivo. Sem os parâmetros, entra o que
    houver, sem erro. As partes que entraram vão no cabeçalho
    X-Relatorio-Partes, para a tela dizer.

    Nome: o do anexo do e-mail; com bonificação ou financeiro junto ganha
    "_COMPLETO", para não ser confundido com o PDF só de faturamento.

    GET, não POST: não muda nada no servidor e não registra envio. Exportar não
    é enviar, então o log de EnvioRelatorioFornecedor não é tocado — senão a
    tela de histórico passaria a contar arquivo baixado como relatório enviado
    ao fornecedor.
    """
    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    rel = _relatorio(fornecedor, request)
    if not rel.contratos:
        return Response({"detail": "Nenhum contrato no filtro selecionado."}, status=400)

    partes, codigos = [montar_pdf(rel)], ["faturamento"]
    quer_bonus, quer_fin = _escolha(request, "bonus"), _escolha(request, "financeiro")

    if quer_bonus is not False:
        rel_bonus = _relatorio_bonus(fornecedor, request)
        if rel_bonus.contratos:
            partes.append(montar_pdf_bonificacao(rel_bonus))
            codigos.append("bonificacao")
        elif quer_bonus:
            return Response({"detail": "Nenhum contrato com bonificação no filtro "
                                       "selecionado."}, status=400)

    if quer_fin is not False:
        bp_ok = str(fornecedor.bp or "").strip().isdigit()
        if not bp_ok and quer_fin:
            return Response({"detail": "Fornecedor sem BP numérico para casar com "
                                       "o FBL1N."}, status=400)
        if bp_ok:
            try:
                corte = _corte_do_request(request, rel)
            except SemConteudo as e:
                return Response({"detail": str(e)}, status=400)
            rel_fin = _relatorio_financeiro(fornecedor, rel, *corte)
            if rel_fin.notas:
                partes.append(montar_pdf_financeiro(rel_fin))
                codigos.append("financeiro")
            elif quer_fin:
                return Response({"detail": "Nenhuma nota fiscal FBL1N do fornecedor "
                                           f"em {rel_fin.periodo_rotulo}."}, status=400)

    nome = _assunto_e_anexos(fornecedor, rel)[1][0]
    if len(partes) > 1:
        nome = nome[:-len(".pdf")] + "_COMPLETO.pdf"
    resp = HttpResponse(juntar_pdfs(partes), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{nome}"'
    resp["X-Relatorio-Partes"] = ",".join(codigos)
    return resp


@api_view(["POST"])
def enviar_email(request, pk):
    """
    Monta PDF + XLSX, escreve o .eml e abre como rascunho no Outlook do usuário.

    NÃO envia: quem clica em Enviar é a pessoa, depois de revisar. Por isso o
    log nasce como PREPARADO e a resposta fala em "rascunho".
    """
    from core.services import envio_outlook

    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    destinatarios = (request.data.get("emails")
                     or svc_contatos.emails_do_fornecedor(fornecedor))
    if not destinatarios:
        return Response({"detail": "Fornecedor sem e-mail cadastrado."}, status=400)

    incluir_bonus = bool(request.data.get("incluir_bonificacao"))
    incluir_fbl1n = bool(request.data.get("incluir_fbl1n"))
    try:
        assunto, anexos, rel, rel_bonus = _montar_anexos(
            fornecedor, request, incluir_bonus, incluir_fbl1n=incluir_fbl1n)
    except SemConteudo as e:
        return Response({"detail": str(e)}, status=400)

    try:
        # O relatorio vai nos ANEXOS, nunca no corpo. O corpo recebe apenas o
        # modelo de mensagem escolhido (ou nada), e continua editavel no
        # Outlook — a conferencia do conteudo acontece na previa do modal.
        modelo = request.data.get("mensagem") or "nenhuma"
        prazo = request.data.get("prazo") or ""
        pagamento = request.data.get("pagamento") or ""
        corpo_texto = montar_texto_email(rel, modelo, prazo, incluir_bonus,
                                         pagamento=pagamento)
        # Sem bonificacao o corpo continua VAZIO e sem parte HTML — o relatorio
        # vai nos anexos e a pessoa escreve o recado dela. A excecao e' o
        # fechamento de bonus: ali o fornecedor precisa ver filial, pedido e
        # valor para emitir as notas certas, entao a tabela vai no corpo.
        corpo_html = ""
        if incluir_bonus:
            corpo_html = montar_html_email(
                corpo_texto, montar_html_bloco_email_bonificacao(rel_bonus))
        caminho = envio_outlook.abrir_rascunho(
            destinatarios, assunto, corpo_html=corpo_html, anexos=anexos,
            rotulo=fornecedor.nome, corpo_texto=corpo_texto,
            copia=COPIA_INTERNA)
    except OSError as e:
        # Sem cliente de e-mail registrado para .eml: salva os anexos e diz onde
        # estão, em vez de sumir com o trabalho.
        pasta = envio_outlook.salvar_anexos(anexos, rotulo=fornecedor.nome)
        envio = _registrar(fornecedor, rel, "EMAIL", destinatarios, request,
                           assunto, status="FALHOU", erro=str(e))
        return Response({"status": "salvo", "caminho": pasta, "envio_id": envio.id,
                         "detail": "Não foi possível abrir seu cliente de e-mail. "
                                   f"Arquivos salvos em {pasta}"}, status=200)

    envio = _registrar(fornecedor, rel, "EMAIL", destinatarios, request, assunto)
    return Response({"status": "rascunho", "caminho": caminho, "envio_id": envio.id,
                     "destinatarios": destinatarios})


@api_view(["POST"])
def enviar_whatsapp(request, pk):
    """Abre a conversa no WhatsApp com o resumo pré-preenchido."""
    from core.services import envio_outlook

    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    numero = request.data.get("telefone") or ""
    if numero:
        e164, motivo = svc_contatos.normalizar_telefone_br(numero)
    else:
        validos = [t for t in svc_contatos.telefones_do_fornecedor(fornecedor)
                   if t["e164"]]
        e164 = validos[0]["e164"] if validos else None
        motivo = "" if e164 else "sem telefone válido cadastrado"
    if not e164:
        return Response({"detail": f"Telefone inválido: {motivo}"}, status=400)

    rel = _relatorio(fornecedor, request)
    if not rel.contratos:
        return Response({"detail": "Nenhum contrato no filtro selecionado."}, status=400)

    url = envio_outlook.abrir_whatsapp(e164, montar_texto_whatsapp(rel))
    envio = _registrar(fornecedor, rel, "WHATSAPP", [e164], request)
    return Response({"status": "aberto", "url": url, "envio_id": envio.id})


@api_view(["PATCH"])
def confirmar_envio(request, pk):
    """
    O usuário diz se chegou a enviar de fato. Sem isso o registro fica
    PREPARADO — que é a informação honesta, não um "enviado" presumido.
    """
    envio = get_object_or_404(EnvioRelatorioFornecedor, pk=pk)
    status = (request.data.get("status") or "").upper()
    if status not in ("CONFIRMADO", "CANCELADO"):
        return Response({"detail": "status deve ser CONFIRMADO ou CANCELADO."},
                        status=400)
    envio.status = status
    envio.save(update_fields=["status"])
    return Response({"id": envio.id, "status": envio.status})


# =============================================================================
# Envio autônomo do fechamento de Bonificação (aba Bonificação)
# =============================================================================
# Rota SEPARADA do envio de Faturamento, e não um modo dele: o documento é só o
# de bônus, o assunto é outro e o rito é outro — aqui não se pede devolução do
# relatório assinado, porque a nota fiscal emitida já é o aceite do valor.
#
# O recorte segue o filtro da barra (inclusive "Tipo Bonificação"), como todo o
# resto da aba. Só a cadência mensal está homologada para envio por enquanto, e
# isso é AVISO e não bloqueio: quem envia revisa a prévia antes.

_TIPOS_BONUS_HOMOLOGADOS = ("MENSAL",)


def _assunto_e_anexos_bonificacao(fornecedor, rel, rel_fat=None):
    """
    Assunto e nomes dos anexos do fechamento de bonificação.

    O sufixo "_BONIFICACAO" é o mesmo do envio conjunto (ver _assunto_e_anexos):
    o fornecedor que receber as duas rotas no mesmo mês tem que ver o mesmo
    nome para o mesmo documento.

    `rel_fat`: quando informado (e com contratos), o relatório de RECEBIMENTO
    vai junto — espelho exato da opção que a aba de Acompanhamento já tem no
    sentido contrário (`_assunto_e_anexos(rel, rel_bonus)`). O assunto é o
    MESMO das duas rotas quando os dois documentos viajam juntos: para o
    fornecedor é o mesmo e-mail, e dois assuntos diferentes para o mesmo
    conteúdo é o que faz alguém achar que recebeu coisas distintas.

    A bonificação vem PRIMEIRO na lista aqui (o inverso do envio conjunto),
    porque é o documento que motiva este envio — quem abre o e-mail a partir
    da aba Bonificação espera o fechamento no topo.
    """
    rotulo = _rotulo_periodo(rel.periodo)
    base = _base_nome(fornecedor, rel.contratos, rotulo)
    nomes = [f"{base}_BONIFICACAO.pdf", f"{base}_BONIFICACAO.xlsx"]
    assunto = ("Fechamento de Bonificação de Biomassa - "
               + _sufixo_assunto(rotulo, fornecedor, rel))

    if rel_fat is not None and rel_fat.contratos:
        base_fat = _base_nome(fornecedor, rel_fat.contratos, rotulo)
        nomes += [f"{base_fat}.pdf", f"{base_fat}.xlsx"]
        assunto = ("Relatório de Recebimento e Faturamento + Fechamento de "
                   "Bonificação - " + _sufixo_assunto(rotulo, fornecedor, rel_fat, rel))

    return assunto, nomes


def _hash_bonificacao(rel):
    """Impressão digital do bônus por contrato — detecta reenvio idêntico."""
    bruto = "|".join(f"{c.numero_jur}:{c.bonus:.2f}" for c in rel.contratos)
    return hashlib.sha256(bruto.encode()).hexdigest()


def _avisos_bonificacao(rel, fornecedor):
    avisos = []
    if not svc_contatos.emails_do_fornecedor(fornecedor):
        avisos.append("Fornecedor sem e-mail cadastrado.")

    fora = sorted({c.tipo_bonificacao for c in rel.contratos}
                  - set(_TIPOS_BONUS_HOMOLOGADOS))
    if fora:
        nomes = ", ".join(TIPO_BONUS_LABEL.get(t, t) for t in fora)
        avisos.append(
            f"O documento inclui bonificação de {nomes}. Por ora só a cadência "
            "mensal foi homologada para envio — use o filtro \"Tipo Bonificação\" "
            "na barra se quiser enviar apenas ela.")

    if not rel.total_bonus:
        avisos.append("Nenhum bônus apurado no período selecionado — "
                      "o documento sairia zerado.")

    from core.services.relatorio_render import notas_a_emitir
    sem_cnpj = sorted({f"{n['filial_codigo']} - {n['filial_nome']}".strip(" -")
                       for n in notas_a_emitir(rel) if not n["cnpj"]})
    if sem_cnpj:
        avisos.append(
            "Filial sem CNPJ cadastrado (o e-mail sai com \"CNPJ não cadastrado\" no "
            "destinatário): " + ", ".join(sem_cnpj) + ". Cadastre a filial em Clientes "
            "como \"FS IND. <sigla>\" com o CNPJ.")
    return avisos


def _registrar_bonificacao(fornecedor, rel, destinatarios, request, assunto="",
                           status="PREPARADO", erro=""):
    """
    Log do envio de bonificação.

    Os campos de snapshot são os mesmos do faturamento com outro significado,
    documentado no modelo: aqui guardam o volume ENTREGUE e o valor do BÔNUS.
    """
    return EnvioRelatorioFornecedor.objects.create(
        fornecedor=fornecedor, canal="EMAIL", relatorio="BONIFICACAO",
        status=status, destinatarios=", ".join(destinatarios), assunto=assunto,
        periodo=_rotulo_periodo(rel.periodo),
        contratos_jur=", ".join(c.numero_jur or c.numero_contrato or "-"
                                for c in rel.contratos),
        qtd_contratos=len(rel.contratos),
        volume_a_faturar=round(rel.total_entregue, 2),
        valor_a_faturar=round(rel.total_bonus, 2),
        hash_conteudo=_hash_bonificacao(rel), usuario=_usuario(request), erro=erro,
    )


@api_view(["GET"])
def previa_bonificacao(request, pk):
    """Alimenta o modal de envio da aba Bonificação."""
    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    rel = _relatorio_bonus(fornecedor, request)
    # O modal oferece anexar o relatório de recebimento; a prévia precisa dizer
    # se há o que anexar, senão o checkbox apareceria habilitado e o envio
    # falharia depois (mesmo cuidado de `_renderOpcaoBonificacao` no sentido
    # contrário).
    rel_fat = _relatorio(fornecedor, request)
    assunto, anexos = _assunto_e_anexos_bonificacao(fornecedor, rel)

    ultimo = (EnvioRelatorioFornecedor.objects
              .filter(fornecedor=fornecedor, relatorio="BONIFICACAO",
                      enviado_em__gte=timezone.now() - timedelta(hours=JANELA_DUPLICADO_H))
              .first())

    return Response({
        "fornecedor": {"id": fornecedor.id, "nome": fornecedor.nome,
                       "bp": fornecedor.bp},
        "emails": svc_contatos.emails_do_fornecedor(fornecedor),
        "copia": list(COPIA_INTERNA),
        "qtd_contratos": len(rel.contratos),
        "periodo_rotulo": _rotulo_periodo(rel.periodo),
        "entregue": round(rel.total_entregue, 2),
        "bonus": round(rel.total_bonus, 2),
        # Para a opção "anexar também o relatório de recebimento".
        "qtd_contratos_faturamento": len(rel_fat.contratos),
        "a_faturar_no_periodo": round(rel_fat.valor_a_faturar, 2),
        "tipos": sorted({TIPO_BONUS_LABEL.get(c.tipo_bonificacao, c.tipo_bonificacao)
                         for c in rel.contratos}),
        # Relatorio completo (o mesmo da aba) para conferencia no modal...
        "html": _html_bonificacao_cacheado(fornecedor, request),
        # ...e o bloco que realmente vai DENTRO do corpo do e-mail.
        "html_corpo": montar_html_bloco_email_bonificacao(rel),
        "assunto": assunto,
        "anexos": anexos,
        # {pagamento} fica como marcador nos modelos, como o {prazo}; a previa
        # troca pela frase abaixo (ou por nada, sem data escolhida).
        "texto_pagamento_bonus": FRASE_PAGAMENTO_BONUS,
        "modelos_mensagem": [
            {"id": k, "rotulo": v["rotulo"],
             "exige_prazo": "{prazo}" in v["texto"],
             "aceita_pagamento": "{pagamento}" in v["texto"],
             "texto": v["texto"].replace("{periodo}", _rotulo_periodo(rel.periodo))
                                .replace("{orientacoes}", ORIENTACOES_NF)}
            for k, v in MENSAGENS_BONIFICACAO.items()
        ],
        "avisos": _avisos_bonificacao(rel, fornecedor),
        "ultimo_envio": None if not ultimo else {
            "quando": ultimo.enviado_em.isoformat(), "usuario": ultimo.usuario,
            "canal": ultimo.canal,
            "mesmo_conteudo": ultimo.hash_conteudo == _hash_bonificacao(rel),
        },
    })


@api_view(["GET"])
def exportar_bonificacao(request, pk):
    """
    Devolve o fechamento de BONIFICAÇÃO de um fornecedor em PDF, para arquivar
    ou anexar à mão.

    Mesmo PDF e mesmo nome de arquivo que `enviar_email_bonificacao` anexaria —
    sai de `_relatorio_bonus` e `montar_pdf_bonificacao`, as mesmas funções, com
    o período e os filtros da tela. Um documento que divergisse do que foi
    enviado por e-mail não serviria para conferência.

    Só o PDF, não a planilha: o XLSX existe no e-mail porque o fornecedor às
    vezes quer os números para trabalhar; quem exporta aqui quer o documento.
    Mesma decisão de `exportar` (faturamento).

    Não confundir com `exportar-bonificacao-pdf`
    (core/views/export_gestao_contratos.py), que é o CONSOLIDADO de todos os
    fornecedores do filtro — a folha interna que os gestores assinam. Este é o
    de um fornecedor só, o que vai para ele.

    GET, não POST: não muda nada no servidor e não registra envio. Exportar não
    é enviar, então o log de EnvioRelatorioFornecedor não é tocado — senão a
    tela de histórico passaria a contar arquivo baixado como fechamento enviado
    ao fornecedor.
    """
    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    rel = _relatorio_bonus(fornecedor, request)
    if not rel.contratos:
        return Response({"detail": "Nenhum contrato com bonificação no filtro "
                                   "selecionado."}, status=400)

    _assunto, nomes = _assunto_e_anexos_bonificacao(fornecedor, rel)
    resp = HttpResponse(montar_pdf_bonificacao(rel), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{nomes[0]}"'
    return resp


@api_view(["POST"])
def enviar_email_bonificacao(request, pk):
    """Monta PDF + XLSX de bônus e abre o rascunho no Outlook do usuário."""
    from core.services import envio_outlook

    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    destinatarios = (request.data.get("emails")
                     or svc_contatos.emails_do_fornecedor(fornecedor))
    if not destinatarios:
        return Response({"detail": "Fornecedor sem e-mail cadastrado."}, status=400)

    rel = _relatorio_bonus(fornecedor, request)
    if not rel.contratos:
        return Response({"detail": "Nenhum contrato com bonificação no filtro "
                                   "selecionado."}, status=400)

    # Opção do modal: mandar o relatório de RECEBIMENTO no mesmo e-mail —
    # espelho do "Enviar também o fechamento de bonificação" da outra aba.
    incluir_fat = bool(request.data.get("incluir_faturamento"))
    rel_fat = _relatorio(fornecedor, request) if incluir_fat else None
    if incluir_fat and not rel_fat.contratos:
        return Response({"detail": "Nenhum contrato no filtro selecionado para "
                                   "o relatório de recebimento."}, status=400)

    _XLSX = "vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assunto, nomes = _assunto_e_anexos_bonificacao(fornecedor, rel, rel_fat)
    anexos = [
        (nomes[0], montar_pdf_bonificacao(rel), "application", "pdf"),
        (nomes[1], montar_xlsx_bonificacao(rel), "application", _XLSX),
    ]
    if rel_fat is not None:
        anexos += [
            (nomes[2], montar_pdf(rel_fat), "application", "pdf"),
            (nomes[3], montar_xlsx(rel_fat), "application", _XLSX),
        ]

    try:
        modelo = request.data.get("mensagem") or "nenhuma"
        prazo = request.data.get("prazo") or ""
        pagamento = request.data.get("pagamento") or ""
        corpo_texto = montar_texto_email_bonificacao(rel, modelo, prazo,
                                                     pagamento=pagamento)
        # A tabela vai no corpo mesmo sem mensagem escolhida: ela e' o motivo
        # do e-mail — e' dela que o fornecedor tira filial, pedido e valor para
        # emitir cada nota. O texto acima dela continua livre para edicao.
        corpo_html = montar_html_email(
            corpo_texto, montar_html_bloco_email_bonificacao(rel))
        caminho = envio_outlook.abrir_rascunho(
            destinatarios, assunto, corpo_html=corpo_html, anexos=anexos,
            rotulo=f"{fornecedor.nome} bonificacao", corpo_texto=corpo_texto,
            copia=COPIA_INTERNA)
    except OSError as e:
        pasta = envio_outlook.salvar_anexos(anexos,
                                            rotulo=f"{fornecedor.nome} bonificacao")
        envio = _registrar_bonificacao(fornecedor, rel, destinatarios, request,
                                       assunto, status="FALHOU", erro=str(e))
        return Response({"status": "salvo", "caminho": pasta, "envio_id": envio.id,
                         "detail": "Não foi possível abrir seu cliente de e-mail. "
                                   f"Arquivos salvos em {pasta}"}, status=200)

    envio = _registrar_bonificacao(fornecedor, rel, destinatarios, request, assunto)
    return Response({"status": "rascunho", "caminho": caminho, "envio_id": envio.id,
                     "destinatarios": destinatarios})
