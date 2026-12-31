"""
Regras do apontamento — as views só chamam estas funções.

apontar():
  - só nas fazendas do usuário, só carga ativa e ainda não apontada;
  - mesmo talhão do SGF e talhão liberado → CONFIRMADO;
  - mesmo talhão do SGF, mas o talhão já bloqueado → PENDENTE (o administrador
    vê que o talhão estourou o limite);
  - talhão diferente: o talhão escolhido precisa existir na fazenda, não pode
    estar bloqueado, e o volume da nota precisa caber no saldo até o bloqueio
    (a tolerância do cadastro) → PENDENTE, com notificação a quem aprova (aprovadores());
  - as regras de aprovação ligadas pelo Administrador (regras.py) também
    mandam para PENDENTE: carga acima do saldo (em vez de recusar), nota fora
    do SGF, volume SGF × nota, placa repetida em pouco tempo. Todos os motivos
    ficam em Apontamento.motivos.

decidir(): quem tem ESCRITA em Aprovações (o administrador sempre), nas
fazendas dele, só apontamento PENDENTE; avisa o operador.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from acessos.models import ESCRITA, Perfil
from acessos.permissoes import fazendas_visiveis, pode, responde_pela_fazenda
from operacao.templatetags.formato import num

from .models import Apontamento, Notificacao


class RegraApontamento(Exception):
    pass


def _nome(u):
    return u.get_full_name() or u.username


def aprovadores(fazenda):
    """Quem recebe a notificação de apontamento a aprovar: os
    administradores e os operadores com ESCRITA em Aprovações que respondem
    pela fazenda."""
    from django.db.models import Q
    ops = Q(perfil__papel=Perfil.OPERADOR, perfil__abas__aprovacoes=ESCRITA) & (
        Q(perfil__todas_fazendas=True) | Q(perfil__fazendas=fazenda))
    return list(get_user_model().objects.filter(is_active=True)
                .filter(Q(perfil__papel=Perfil.ADMINISTRADOR) | ops).distinct())


def em_aprovacao(usuario):
    """Apontamentos que o usuário enxerga na aba Aprovações: quem aprova
    (escrita, ou administrador), os das suas fazendas; quem só tem leitura,
    só as solicitações que ele mesmo fez."""
    qs = Apontamento.objects.filter(carga__fazenda__in=fazendas_visiveis(usuario))
    return qs if pode(usuario, "aprovacoes", escrita=True) else qs.filter(operador=usuario)


def notificar(usuarios, titulo, texto="", link="", apontamento=None):
    Notificacao.objects.bulk_create([Notificacao(usuario=u, titulo=titulo, texto=texto, link=link,
                                                 apontamento=apontamento)
                                     for u in usuarios])


# id_sgf das cargas fora do SGF: bem acima dos ids do SGF (~43 mil em 11/2026).
ID_FORA_SGF = 10 ** 12


@transaction.atomic
def criar_carga_fora_sgf(chave, fazenda):
    """Carga de uma venda da FS Florestal feita fora do SGF, pela chave do
    DANFE (apontamento/chave_nfe.py), na fazenda escolhida. A mesma chave
    duas vezes devolve a carga já criada. Os dados da nota (cliente, volume,
    status) chegam no próximo retrato do desktop, pela chave."""
    from apontamento.models import Sequencia
    from operacao.models import Carga
    existente = Carga.objects.filter(chave=chave.chave).first()
    if existente is not None:
        return existente
    return Carga.objects.create(
        id_sgf=ID_FORA_SGF + Sequencia.proximo("carga_fora_sgf"), fazenda=fazenda,
        avulsa=True, chave=chave.chave, ativa=True, em_aberto=True,
        notas=[{"nota": chave.nota, "data_nf": None, "tipo": None, "bp": "", "cliente": "",
                "volume_m3": None, "status": "EM_ABERTO", "chave": chave.chave}],
        busca=f"{chave.nota} {chave.chave}")


@transaction.atomic
def apontar(usuario, carga, talhao, observacao="", placa="", foto=None):
    """`foto`: FotoPlaca desta carga, tirada por este usuário (a view exige,
    ver settings.APONTAMENTO_EXIGE_FOTO); `placa`: a confirmada/corrigida
    pelo operador, no formato brasileiro."""
    if not pode(usuario, "apontar", escrita=True):
        raise RegraApontamento("Seu acesso não permite apontar.")
    if not responde_pela_fazenda(usuario, carga.fazenda):
        raise RegraApontamento("Esta carga é de uma fazenda que não está sob sua responsabilidade.")
    if not carga.ativa:
        raise RegraApontamento("Esta carga não está mais no SGF.")
    if e_complemento(carga):
        raise RegraApontamento(f"NF {carga.numeros_nf} está marcada como nota de complemento: "
                               "não tem carga para apontar.")
    # Antes do "já apontada": nota entregue ganha o apontamento histórico
    # sozinha (apontamento/historico.py), e o que importa dizer é que chegou.
    if not carga.em_aberto:
        raise RegraApontamento(f"NF {carga.numeros_nf} não está disponível para apontamento: já foi entregue "
                               "ou ainda não tem nota emitida.")
    if Apontamento.objects.filter(carga=carga).exists():
        raise RegraApontamento("Esta carga já foi apontada.")

    talhao = (talhao or "").strip().upper()
    destino = carga.fazenda.talhoes.filter(codigo=talhao).first()
    if destino is None:
        raise RegraApontamento(f"O talhão {talhao or '(vazio)'} não está no inventário da fazenda.")

    observacao = (observacao or "").strip()
    if foto is not None and (foto.carga_id != carga.pk or foto.usuario_id != usuario.pk
                             or foto.apontamento_id is not None):
        raise RegraApontamento("A foto da placa não é desta carga. Tire a foto de novo.")
    if placa:
        from .placa import normalizar_placa
        placa_ok = normalizar_placa(placa)
        if not placa_ok:
            raise RegraApontamento(f"Placa {placa} inválida: use o formato ABC1234 ou ABC1D23 (Mercosul).")
        placa = placa_ok

    from .regras import vigentes
    regras = vigentes()
    motivos = []                     # [(codigo, detalhe)], na ordem de importância
    vol = carga.volume_nf_m3 or 0.0

    def conferir_destino():
        """Talhão escolhido fora o do SGF: bloqueado recusa; acima do saldo
        recusa, ou vai para aprovação se a regra estiver ligada."""
        if destino.bloqueado:
            raise RegraApontamento(f"O talhão {talhao} está bloqueado para apontamento "
                                   "(chegou ao limite de transporte).")
        saldo = destino.saldo_ate_bloqueio_m3
        if saldo is not None and vol > saldo:
            texto = (f"A carga ({num(vol)} m³) não cabe no saldo do talhão {talhao} "
                     f"até o bloqueio ({num(saldo)} m³)")
            if Apontamento.ACIMA_SALDO not in regras:
                raise RegraApontamento(texto + ".")
            motivos.append((Apontamento.ACIMA_SALDO, texto + "."))

    if carga.avulsa:
        # Nota fora do SGF: não há talhão do SGF para comparar — vale o
        # escolhido no inventário, dentro do limite de transporte.
        conferir_destino()
        if Apontamento.NOTA_FORA_SGF in regras:
            motivos.insert(0, (Apontamento.NOTA_FORA_SGF,
                               f"Lançada pela chave do DANFE, no talhão {talhao}."))
    elif talhao == carga.talhao_sgf:
        if destino.bloqueado:
            motivos.append((Apontamento.TALHAO_BLOQUEADO,
                            f"O talhão {talhao} já chegou ao limite de transporte."))
    else:
        conferir_destino()
        if not observacao:
            raise RegraApontamento("Informe o motivo de o talhão ser diferente do SGF.")
        motivos.insert(0, (Apontamento.TALHAO_DIFERENTE,
                           f"SGF: {carga.talhao_sgf or '—'} → apontado: {talhao}."))

    # SGF × nota na unidade do material (t ou m³), nunca o m³ convertido.
    limite = regras.get(Apontamento.VOLUME_SGF_NF)
    sgf, nativa = carga.volume_sgf_m3, carga.quantidade_nf_nativa
    if Apontamento.VOLUME_SGF_NF in regras and not carga.avulsa and sgf and nativa:
        nf, un = nativa
        dif = abs(nf - sgf) / sgf * 100
        if dif > limite:
            motivos.append((Apontamento.VOLUME_SGF_NF,
                            f"SGF {num(sgf)} {un} × nota {num(nf)} {un} ({num(dif, 0)}% de diferença; "
                            f"limite {num(limite, 0)}%)."))

    if Apontamento.PLACA_REPETIDA in regras and placa:
        agora = timezone.now()
        outro = (Apontamento.objects
                 .filter(placa=placa, origem=Apontamento.CAMPO,
                         apontado_em__gte=agora - timedelta(hours=regras[Apontamento.PLACA_REPETIDA]))
                 .select_related("carga__fazenda").order_by("-apontado_em").first())
        if outro is not None:
            minutos = max(int((agora - outro.apontado_em).total_seconds() // 60), 0)
            ha = f"{minutos // 60}h{minutos % 60:02d}" if minutos >= 60 else f"{minutos} min"
            motivos.append((Apontamento.PLACA_REPETIDA,
                            f"Placa {placa} apontada há {ha} na NF {outro.carga.numeros_nf} "
                            f"({outro.carga.fazenda.nome})."))

    situacao = Apontamento.PENDENTE if motivos else Apontamento.CONFIRMADO
    # Caminhão programado no LogBio (13/12/2026): só registra — não recusa
    # nem pede aprovação (decisão do usuário).
    from operacao.logbio import conferir, programados
    placa_logbio, fora_logbio = conferir(placa, programados(carga))
    a = Apontamento.objects.create(carga=carga, talhao_sgf=carga.talhao_sgf, talhao_apontado=talhao,
                                   situacao=situacao, motivo=motivos[0][0] if motivos else "",
                                   motivos=[{"codigo": c, "detalhe": d} for c, d in motivos],
                                   observacao=observacao, operador=usuario, placa=placa or "",
                                   placa_lida=foto.placa_lida if foto is not None else "",
                                   placa_logbio=placa_logbio, placa_fora_logbio=fora_logbio)
    if foto is not None:
        foto.apontamento = a
        foto.save(update_fields=["apontamento"])
    if situacao == Apontamento.PENDENTE:
        primeiro = motivos[0][0]
        if primeiro == Apontamento.TALHAO_DIFERENTE:
            titulo = (f"{carga.fazenda.nome}: NF {carga.numeros_nf} apontada no talhão {talhao} "
                      f"(SGF: {carga.talhao_sgf})")
        elif primeiro == Apontamento.TALHAO_BLOQUEADO:
            titulo = (f"{carga.fazenda.nome}: NF {carga.numeros_nf} no talhão {talhao}, "
                      "que já está bloqueado")
        else:
            titulo = f"{carga.fazenda.nome}: NF {carga.numeros_nf} — {dict(Apontamento.MOTIVOS)[primeiro].lower()}"
        if len(motivos) > 1:
            titulo += f" (+{len(motivos) - 1} motivo{'s' if len(motivos) > 2 else ''})"
        detalhes = " ".join(d for _, d in motivos)
        notificar(aprovadores(carga.fazenda), titulo[:200],
                  f"Apontado por {_nome(usuario)}. {detalhes} {observacao}".strip(),
                  reverse("apontamento:aprovacoes"), apontamento=a)
    return a


def e_complemento(carga):
    from .models import Complemento
    return Complemento.objects.filter(carga=carga, ativo=True).exists()


@transaction.atomic
def marcar_complemento(usuario, carga, ativo=True):
    """Carimba (ou desfaz) a carga como nota de complemento. Só o
    Administrador; só carga do SGF ainda não apontada."""
    from acessos.permissoes import perfil_de
    from .models import Complemento
    p = perfil_de(usuario)
    if not (p and p.administrador):
        raise RegraApontamento("Só o Administrador marca nota de complemento.")
    if carga.avulsa:
        raise RegraApontamento("Nota fora do SGF não pode ser marcada como complemento.")
    if ativo and Apontamento.objects.filter(carga=carga).exists():
        raise RegraApontamento(f"NF {carga.numeros_nf} já foi apontada: não pode virar complemento.")
    c = Complemento.objects.select_for_update().filter(carga=carga).first()
    if c is None:
        if not ativo:
            raise RegraApontamento(f"NF {carga.numeros_nf} não está marcada como complemento.")
        c = Complemento(carga=carga)
    elif c.ativo == ativo:
        return c
    c.ativo, c.marcado_por, c.marcado_em = ativo, usuario, timezone.now()
    c.save()
    return c


@transaction.atomic
def decidir(usuario, apontamento, aprovar, justificativa=""):
    if not pode(usuario, "aprovacoes", escrita=True):
        raise RegraApontamento("Seu acesso não permite aprovar apontamentos.")
    a = Apontamento.objects.select_for_update().get(pk=apontamento.pk)
    if not responde_pela_fazenda(usuario, a.carga.fazenda):
        raise RegraApontamento("Esta fazenda não está sob sua responsabilidade.")
    if a.situacao != Apontamento.PENDENTE:
        raise RegraApontamento("Este apontamento já foi decidido.")
    justificativa = (justificativa or "").strip()
    if not aprovar and not justificativa:
        raise RegraApontamento("Informe o motivo da reprovação.")
    a.situacao = Apontamento.APROVADO if aprovar else Apontamento.REPROVADO
    a.decidido_por, a.decidido_em, a.justificativa = usuario, timezone.now(), justificativa
    a.save()
    vale = a.talhao_apontado if aprovar else a.talhao_sgf
    efeito = f"vale o talhão {vale}" if vale else "a nota fica fora do inventário"
    notificar([a.operador],
              f"NF {a.carga.numeros_nf}: apontamento {'aprovado' if aprovar else 'reprovado'} "
              f"— {efeito}",
              f"Por {_nome(usuario)}. {justificativa}".strip(), reverse("apontamento:meus"),
              apontamento=a)
    return a
