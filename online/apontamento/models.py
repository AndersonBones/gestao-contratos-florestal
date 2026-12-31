"""
Apontamento de carregamento: o operador confirma, na fazenda, o talhão de
cada carga que já está no SGF. É a garantia de que o SGF reflete o que de fato
aconteceu no campo. Dono do dado: a aplicação online (o desktop recebe pela
ponte).

Situações:
- CONFIRMADO: mesmo talhão do SGF;
- PENDENTE: talhão diferente do SGF, talhão já bloqueado ou uma das regras de
  aprovação ligadas pelo Administrador (apontamento/regras.py) — quem aprova
  na fazenda é notificado e decide;
- APROVADO: o administrador aceitou — a carga passa a contar no talhão apontado;
- REPROVADO: o administrador recusou — continua valendo o talhão do SGF.
"""
from django.conf import settings
from django.db import models, transaction
from django.db.models import F


class Sequencia(models.Model):
    """Contador da ponte: cada alteração de apontamento ganha um número maior
    que todos os anteriores, e o desktop busca "o que mudou depois do N"."""
    nome = models.CharField(max_length=30, primary_key=True)
    valor = models.BigIntegerField(default=0)

    @classmethod
    def proximo(cls, nome):
        with transaction.atomic():
            cls.objects.get_or_create(nome=nome)
            cls.objects.filter(nome=nome).update(valor=F("valor") + 1)
            return cls.objects.select_for_update().get(nome=nome).valor


class Apontamento(models.Model):
    CONFIRMADO, PENDENTE, APROVADO, REPROVADO = "CONFIRMADO", "PENDENTE", "APROVADO", "REPROVADO"
    SITUACOES = [
        (CONFIRMADO, "Confirmado"),
        (PENDENTE, "Aguardando aprovação"),
        (APROVADO, "Aprovado"),
        (REPROVADO, "Reprovado"),
    ]
    TALHAO_DIFERENTE, TALHAO_BLOQUEADO = "TALHAO_DIFERENTE", "TALHAO_BLOQUEADO"
    ACIMA_SALDO, NOTA_FORA_SGF = "ACIMA_SALDO", "NOTA_FORA_SGF"
    VOLUME_SGF_NF, PLACA_REPETIDA = "VOLUME_SGF_NF", "PLACA_REPETIDA"
    MOTIVOS = [
        (TALHAO_DIFERENTE, "Talhão diferente do SGF"),
        (TALHAO_BLOQUEADO, "Talhão do SGF já bloqueado para apontamento"),
        (ACIMA_SALDO, "Carga acima do saldo do talhão"),
        (NOTA_FORA_SGF, "Nota fora do SGF"),
        (VOLUME_SGF_NF, "Volume do SGF diferente da nota"),
        (PLACA_REPETIDA, "Placa repetida em pouco tempo"),
    ]

    carga = models.OneToOneField("operacao.Carga", on_delete=models.PROTECT, related_name="apontamento")
    talhao_sgf = models.CharField(max_length=30, blank=True, default="")
    talhao_apontado = models.CharField(max_length=30)
    situacao = models.CharField(max_length=12, choices=SITUACOES)
    motivo = models.CharField(max_length=20, choices=MOTIVOS, blank=True, default="")
    # Todos os motivos de ir para aprovação, cada um com o detalhe do caso:
    # [{"codigo": "PLACA_REPETIDA", "detalhe": "Placa ... há 40 min na NF ..."}].
    # `motivo` fica com o primeiro (apontamentos antigos só têm ele).
    motivos = models.JSONField(default=list, blank=True)
    observacao = models.TextField(blank=True, default="")
    operador = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                 related_name="apontamentos")
    apontado_em = models.DateTimeField(auto_now_add=True)
    decidido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name="decisoes")
    decidido_em = models.DateTimeField(null=True, blank=True)
    justificativa = models.TextField(blank=True, default="")
    # Placa do caminhão: a final (confirmada/corrigida pelo operador) e a lida
    # na foto — quando diferem, o operador corrigiu a leitura.
    placa = models.CharField(max_length=7, blank=True, default="")
    placa_lida = models.CharField(max_length=7, blank=True, default="")
    # Caminhão programado no LogBio (13/12/2026): a(s) placa(s) sugerida(s)
    # na hora de apontar e se a apontada era outra. Só aviso (pedido do
    # usuário): aponta normalmente e aparece nos relatórios.
    placa_logbio = models.CharField(max_length=40, blank=True, default="")
    placa_fora_logbio = models.BooleanField(default=False)
    # CAMPO: conferido pelo operador na fazenda. HISTORICO: carga que já tinha
    # a nota entregue quando o apontamento começou — registrada como
    # carregada na data da entrega (manage.py registrar_carregamento_historico).
    CAMPO, HISTORICO = "CAMPO", "HISTORICO"
    origem = models.CharField(max_length=10, default=CAMPO,
                              choices=[(CAMPO, "Campo"), (HISTORICO, "Histórico (nota já entregue)")])
    seq = models.BigIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["-apontado_em"]

    @property
    def lista_motivos(self):
        rotulos = dict(self.MOTIVOS)
        itens = self.motivos or ([{"codigo": self.motivo, "detalhe": ""}] if self.motivo else [])
        return [{"codigo": m["codigo"], "rotulo": rotulos.get(m["codigo"], m["codigo"]),
                 "detalhe": m.get("detalhe") or ""} for m in itens]

    @property
    def motivos_texto(self):
        return "; ".join(m["rotulo"] for m in self.lista_motivos)

    @property
    def placa_corrigida(self):
        return bool(self.placa and self.placa_lida and self.placa != self.placa_lida)

    def save(self, *a, **kw):
        self.seq = Sequencia.proximo("apontamento")
        super().save(*a, **kw)

    @property
    def talhao_valido(self):
        """O talhão em que a carga conta."""
        return self.talhao_apontado if self.situacao in (self.CONFIRMADO, self.APROVADO) else self.talhao_sgf

    def para_ponte(self):
        def nome(u):
            return (u.get_full_name() or u.username) if u else ""
        return {
            "id": self.pk, "seq": self.seq, "id_sgf": self.carga.id_sgf,
            "talhao_sgf": self.talhao_sgf, "talhao_apontado": self.talhao_apontado,
            "placa": self.placa, "situacao": self.situacao, "operador": nome(self.operador),
            "origem": self.origem,
            "apontado_em": self.apontado_em.isoformat() if self.apontado_em else None,
            "decidido_por": nome(self.decidido_por),
            "decidido_em": self.decidido_em.isoformat() if self.decidido_em else None,
            "observacao": "\n".join(x for x in (self.observacao, self.justificativa) if x),
            # nota fora do SGF: o desktop acha a nota pela chave e a fazenda pelo JUR
            "avulsa": self.carga.avulsa, "chave": self.carga.chave,
            "jur_id": self.carga.fazenda.jur_id if self.carga.avulsa else None,
            "placa_logbio": self.placa_logbio, "placa_fora_logbio": self.placa_fora_logbio,
        }


def _caminho_foto(instancia, nome):
    from django.utils import timezone
    agora = timezone.localtime(instancia.recebida_em or timezone.now())
    return f"placas/{agora:%Y/%m}/carga{instancia.carga_id}_{agora:%Y%m%d%H%M%S}.jpg"


class FotoPlaca(models.Model):
    """Foto da placa do caminhão tirada no apontamento, já carimbada: a
    localização e a data/hora estão NA foto (EXIF GPS/DateTimeOriginal e
    impressas numa faixa — ver apontamento/placa.py::carimbar).

    A data/hora é a do SERVIDOR ao receber (não dá para mexer no celular);
    a do aparelho fica guardada também. A localização é a do GPS do aparelho
    no momento da foto; se a própria foto trouxer GPS no EXIF, fica também."""
    carga = models.ForeignKey("operacao.Carga", on_delete=models.PROTECT, related_name="fotos_placa")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    apontamento = models.OneToOneField(Apontamento, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name="foto_placa")
    arquivo = models.FileField(upload_to=_caminho_foto)
    placa_lida = models.CharField(max_length=7, blank=True, default="")
    confianca = models.FloatField(null=True, blank=True)
    # Sem localização (GPS negado, desligado ou sem sinal) a foto vale do
    # mesmo jeito: a placa é lida e a foto fica marcada "sem localização".
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    precisao_m = models.FloatField(null=True, blank=True)
    latitude_exif = models.FloatField(null=True, blank=True)
    longitude_exif = models.FloatField(null=True, blank=True)
    tirada_em = models.DateTimeField(null=True, blank=True, help_text="Relógio do aparelho.")
    recebida_em = models.DateTimeField(default=None, null=True, help_text="Relógio do servidor (vale).")
    flash = models.BooleanField(default=False, help_text="Tirada com a lanterna/flash ligado.")

    class Meta:
        ordering = ["-recebida_em"]

    @property
    def tem_localizacao(self):
        return self.latitude is not None and self.longitude is not None

    @property
    def link_mapa(self):
        if not self.tem_localizacao:
            return ""
        return f"https://www.google.com/maps?q={self.latitude:.6f},{self.longitude:.6f}"


class Notificacao(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="notificacoes")
    titulo = models.CharField(max_length=200)
    texto = models.TextField(blank=True, default="")
    link = models.CharField(max_length=300, blank=True, default="")
    apontamento = models.ForeignKey(Apontamento, on_delete=models.CASCADE, null=True, blank=True,
                                    related_name="notificacoes",
                                    help_text="O apontamento de que a notificação trata (mostra talhões e NF).")
    criada_em = models.DateTimeField(auto_now_add=True)
    lida_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-criada_em"]


class RegraAprovacao(models.Model):
    """O que o Administrador mudou numa regra de aprovação (tela Regras de
    aprovação). Regra sem linha aqui vale como no catálogo
    (apontamento/regras.py): ligada, com o valor padrão."""
    codigo = models.CharField(max_length=20, primary_key=True)
    ativa = models.BooleanField(default=True)
    valor = models.FloatField(null=True, blank=True)
    alterado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="+")
    alterado_em = models.DateTimeField(null=True, blank=True)


class Complemento(models.Model):
    """Carga do SGF carimbada pelo Administrador como NOTA DE COMPLEMENTO
    (pedido do usuário em 12/12/2026): não há caminhão para apontar. No SGF
    ela tem romaneio próprio, igual a uma carga normal — não dá para
    reconhecer sozinha; a dica é o volume quebrado (Carga.volume_quebrado).

    Carimbada, sai da lista A apontar, das contagens e dos tickets de
    descarga. O desktop recebe pela ponte (GET /api/ponte/complementos):
    nota de cliente externo conta como entregue com o próprio volume
    (status COMPLEMENTAR); nota FS continua esperando a entrada na ZCP015.
    Desfazer = ativo False (a ponte leva a mudança, por isso não apaga)."""
    carga = models.OneToOneField("operacao.Carga", on_delete=models.PROTECT, related_name="complemento")
    ativo = models.BooleanField(default=True)
    marcado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    marcado_em = models.DateTimeField()
    seq = models.BigIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["-marcado_em"]

    def save(self, *a, **kw):
        self.seq = Sequencia.proximo("complemento")
        super().save(*a, **kw)

    def para_ponte(self):
        u = self.marcado_por
        return {
            "id": self.pk, "seq": self.seq, "id_sgf": self.carga.id_sgf, "ativo": self.ativo,
            "notas": [n["nota"] for n in self.carga.notas if n.get("nota")],
            "marcado_por": (u.get_full_name() or u.username) if u else "",
            "marcado_em": self.marcado_em.isoformat() if self.marcado_em else None,
        }
