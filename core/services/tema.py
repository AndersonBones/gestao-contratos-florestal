"""
Paleta da FS — fonte única de cor do backend.

Todo hex que sai em documento (HTML do relatório, PDF, corpo do e-mail,
planilha) vem daqui. Antes estavam espalhados por `relatorio_render.py`,
`export_gestao_contratos.py`, `export_projecoes.py` e `views/contratos.py`, e o
mesmo azul institucional aparecia escrito literalmente em cinco arquivos.

O lado do CSS vive em `frontend/src/styles.css`. Os dois não se enxergam, então
`core/tests.py::PaletaUnicaTests` compara os hex de marca dos dois arquivos e
falha se um mudar sem o outro — sem essa amarra, a tela passa a divergir do
documento, que é justamente o que este módulo existe para impedir.
"""
import os

# -- Paleta de marca ----------------------------------------------------------
# Os dez tons da identidade FS. Nada aqui é derivado: é a referência.

VERDE_MEDIO = "#1B7754"     # primária: cabeçalhos, títulos, nav ativo
VERDE_ESCURO = "#103B39"    # primária escura: hover, faixa de rodapé
VERDE_AGUA = "#57BDA3"      # acento; vira a primária no tema escuro
VERDE_FOLHA = "#79AC2B"     # sucesso
VERDE_CLARO = "#8BDB70"     # sucesso claro
AMARELO = "#F7D21E"         # aviso
TERRA = "#8E7446"           # acento terroso, categorias
CINZA_ESCURO = "#5C6062"    # texto secundário
CINZA_CLARO = "#A1A5A7"     # texto terciário, bordas
CREME = "#FAFFEB"           # tinta de superfície

# Vermelho de sistema, DELIBERADAMENTE fora da paleta de marca: a identidade da
# FS não tem vermelho, e volume a faturar negativo é o dado que mais precisa
# saltar num relatório que vai ao fornecedor. Tijolo dessaturado, que convive
# com os verdes e com o TERRA sem gritar.
VERMELHO = "#A32D2D"


# -- Derivados ----------------------------------------------------------------

def _mistura(cor, fundo="#FFFFFF", forca=0.15):
    """
    `cor` diluída em `fundo`. `forca` 0 = só o fundo, 1 = só a cor.

    Existe para as faixas e superfícies claras saírem da primária por cálculo,
    e não por hex escolhido a olho: mudar VERDE_MEDIO reajusta a escala inteira.
    """
    def canais(h):
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

    c, f = canais(cor), canais(fundo)
    return "#" + "".join(
        f"{round(f[i] - forca * (f[i] - c[i])):02X}" for i in range(3))


# Escala de faixas por nível hierárquico: contrato > filial > pedido >
# transportadora. Diluída sobre BRANCO e não sobre o CREME — sobre o creme os
# tons puxam para o amarelo e a tabela perde a leitura de "verde mais forte em
# cima". O creme fica para a linha TOTAL, onde a diferença de matiz ajuda.
FUNDO_NIVEL = [_mistura(VERDE_MEDIO, forca=f) for f in (0.18, 0.11, 0.06, 0.03)]

PRIMARIA_SUAVE = _mistura(VERDE_MEDIO, forca=0.14)   # fundo de destaque claro
PRIMARIA_MEDIA = _mistura(VERDE_MEDIO, forca=0.35)   # borda de destaque


# -- Papéis nos documentos ----------------------------------------------------
# Nomeados pelo que fazem, não pela cor: quem for trocar a paleta amanhã mexe
# nas constantes de marca acima e nada aqui precisa ser relido.

TEXTO = "#1A1A19"
TEXTO_SECUNDARIO = CINZA_ESCURO
# CINZA_CLARO puro dá 2,5:1 sobre branco — serve de BORDA, não de texto. O
# terciário é ele escurecido até passar 4,5:1, mantendo o leve tom frio. A linha
# de nota fiscal do relatório usa esta cor e carrega número de NFe: dado que o
# fornecedor confere, não enfeite.
TEXTO_TERCIARIO = "#747778"
BORDA = CINZA_CLARO

CABECALHO_FUNDO = VERDE_MEDIO
CABECALHO_TEXTO = "#FFFFFF"
TITULO_SECAO = VERDE_MEDIO

TOTAL_FUNDO = CREME
TOTAL_BORDA = VERDE_MEDIO

DIVISORIA = "#E4E7E1"          # entre linhas, no HTML e no e-mail
DIVISORIA_PDF = "#D8DCD5"      # idem no PDF, um tom mais forte para imprimir
SEPARADOR_VERTICAL = BORDA

NEGATIVO = VERMELHO

BADGE_OK_TEXTO = VERDE_MEDIO
BADGE_OK_FUNDO = PRIMARIA_SUAVE
BADGE_NEUTRO_TEXTO = CINZA_ESCURO
BADGE_NEUTRO_FUNDO = "#EDEDEA"

# Cabeçalho das planilhas (openpyxl quer o hex sem "#").
XLSX_CABECALHO_FUNDO = VERDE_MEDIO.lstrip("#")
XLSX_CABECALHO_TEXTO = "FFFFFF"
XLSX_GRADE = BORDA.lstrip("#")


def rgb_normalizado(hexa):
    """(r, g, b) em 0..1 — formato que o canvas do reportlab pede."""
    h = hexa.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


# -- Logo ---------------------------------------------------------------------

# Mora em `frontend/assets/` e NÃO em `core/static/`: sem STATIC_ROOT nem
# collectstatic, `/static/...` só funciona com DEBUG=True, e no .exe DEBUG é
# False — seria o clássico "funciona em dev e quebra no empacotado". A árvore
# `frontend/` já tem rota própria (core/urls_frontend.py) e já é copiada inteira
# pelo server_entry.spec.
LOGO_RELATIVO = os.path.join("frontend", "assets", "logo_fs.png")


def caminho_logo():
    """
    Caminho absoluto do logo, ou None se o arquivo não estiver lá.

    Devolve None em vez de levantar de propósito: documento sem logo é muito
    melhor que documento que não gera. O logo não está versionado até alguém
    commitá-lo, e um clone novo geraria relatório nenhum se isto explodisse.
    """
    from django.conf import settings

    caminho = os.path.join(settings.BASE_DIR, LOGO_RELATIVO)
    return caminho if os.path.exists(caminho) else None
