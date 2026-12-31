"""Números no padrão brasileiro (1.234,56) sem depender de locale do servidor."""
from django import template

register = template.Library()


def _br(v, casas):
    s = f"{v:,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


@register.filter
def num(v, casas=2):
    """1.234,56; vazio vira "—"."""
    if v is None or v == "":
        return "—"
    try:
        return _br(float(v), int(casas))
    except (TypeError, ValueError):
        return v


@register.filter
def sinal(v, casas=2):
    """+1.234,56 / −12,00."""
    if v is None or v == "":
        return "—"
    v = float(v)
    return ("+" if v >= 0 else "") + _br(v, int(casas))


@register.filter
def pct(v, casas=1):
    if v is None or v == "":
        return "—"
    return _br(float(v), int(casas)) + "%"


@register.filter
def largura(v):
    """% limitado a 0–100, para barras."""
    try:
        return max(0, min(100, round(float(v))))
    except (TypeError, ValueError):
        return 0


@register.filter
def mais(a, b):
    """a + b em float (o |add do Django trunca para inteiro)."""
    return float(a or 0) + float(b or 0)


@register.filter
def sub(a, b):
    return float(a or 0) - float(b or 0)


@register.filter
def dado(d, chave):
    """d[chave] num dict (chave com ponto não funciona no template)."""
    try:
        return d.get(chave)
    except AttributeError:
        return None


@register.filter
def data_iso(v):
    """'2026-11-10' (ou com hora) → '10/11/2026'; vazio vira '—'."""
    txt = str(v or "")[:10]
    if len(txt) == 10 and txt[4] == "-" and txt[7] == "-":
        return f"{txt[8:]}/{txt[5:7]}/{txt[:4]}"
    return txt or "—"


@register.simple_tag
def estatico(caminho):
    """URL do arquivo estático com ?v=<data de modificação do arquivo>.

    Sem isso o celular continuava com o script antigo em cache depois de uma
    mudança (o arquivo vem sem Cache-Control e o navegador decide sozinho por
    quanto tempo guardar): com a versão na URL, mudou o arquivo, muda a URL e
    ele baixa de novo."""
    import os
    from django.contrib.staticfiles import finders
    from django.templatetags.static import static
    url = static(caminho)
    try:
        achado = finders.find(caminho)
        if achado:
            return f"{url}?v={int(os.path.getmtime(achado))}"
    except Exception:
        pass
    return url


# Ícones de traço (Lucide, licença ISC): o Portal não usa emoji — no sol e em
# celular antigo o emoji muda de cara de aparelho para aparelho.
_ICONES = {
    "camera": '<path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z"/><circle cx="12" cy="13" r="3"/>',
    "codigo": '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/><path d="M8 7v10"/><path d="M12 7v10"/><path d="M17 7v10"/>',
    "caminhao": '<path d="M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2"/><path d="M15 18H9"/><path d="M19 18h2a1 1 0 0 0 1-1v-3.65a1 1 0 0 0-.22-.624l-3.48-4.35A1 1 0 0 0 17.52 8H14"/><circle cx="17" cy="18" r="2"/><circle cx="7" cy="18" r="2"/>',
    "ticket": '<path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1Z"/><path d="M8 8h8"/><path d="M8 12h8"/><path d="M8 16h5"/>',
    "aprovar": '<rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="m9 14 2 2 4-4"/>',
    "painel": '<path d="M3 3v16a2 2 0 0 0 2 2h16"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>',
    "lista": '<path d="M8 6h13"/><path d="M8 12h13"/><path d="M8 18h13"/><path d="M3 6h.01"/><path d="M3 12h.01"/><path d="M3 18h.01"/>',
    "sino": '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
    "menu": '<path d="M4 6h16"/><path d="M4 12h16"/><path d="M4 18h16"/>',
    "voltar": '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>',
    "seta": '<path d="m9 18 6-6-6-6"/>',
    "busca": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    "mapa": '<path d="M14.106 5.553a2 2 0 0 0 1.788 0l3.659-1.83A1 1 0 0 1 21 4.619v12.764a1 1 0 0 1-.553.894l-4.553 2.277a2 2 0 0 1-1.788 0l-4.212-2.106a2 2 0 0 0-1.788 0l-3.659 1.83A1 1 0 0 1 3 19.381V6.618a1 1 0 0 1 .553-.894l4.553-2.277a2 2 0 0 1 1.788 0z"/><path d="M15 5.764v15"/><path d="M9 3.236v15"/>',
    "local": '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/>',
    "ok": '<path d="M20 6 9 17l-5-5"/>',
    "alerta": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    "cadeado": '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    "imagem": '<rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>',
    "teclado": '<path d="M10 8h.01"/><path d="M12 12h.01"/><path d="M14 8h.01"/><path d="M16 12h.01"/><path d="M18 8h.01"/><path d="M6 8h.01"/><path d="M7 16h10"/><path d="M8 12h.01"/><rect width="20" height="16" x="2" y="4" rx="2"/>',
    "sair": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
    "usuarios": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    "tema": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
}


@register.simple_tag
def icone(nome, tamanho=24):
    """<svg> do ícone, na cor do texto (currentColor), escondido do leitor de
    tela (o texto ao lado, ou o aria-label do botão, é que diz o que é)."""
    from django.utils.html import format_html
    from django.utils.safestring import mark_safe
    return format_html(
        '<svg class="ic" aria-hidden="true" width="{0}" height="{0}" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{1}</svg>',
        int(tamanho), mark_safe(_ICONES[nome]))
