"""
Ticket de descarga das notas de CLIENTE externo, lançado pela transportadora.

A nota de cliente só fecha no desktop quando entra na planilha Medição
Clientes, que é mantida à mão e chega com atraso. O ticket da balança do
cliente, lançado aqui por quem fez o transporte, fecha a nota antes: no
desktop ela passa a contar como entregue com o volume do ticket até a
planilha chegar — aí vale a planilha, e a diferença entre os dois aparece
(core/views/florestal.py::_sgf_por_projeto).

Um ticket por nota (carga + número da nota). Dono do dado: esta aplicação;
o desktop busca pela ponte (GET /api/ponte/tickets).
"""
import os
from django.conf import settings
from django.db import models


def _caminho_foto(instancia, nome):
    from django.utils import timezone
    agora = timezone.localtime(instancia.foto_recebida_em or timezone.now())
    ext = os.path.splitext(nome or "")[1].lower() if (nome or "").lower().endswith(".pdf") else ".jpg"
    return f"tickets/{agora:%Y/%m}/nf{instancia.nota}_{agora:%Y%m%d%H%M%S}{ext}"


class TicketDescarga(models.Model):
    carga = models.ForeignKey("operacao.Carga", on_delete=models.PROTECT, related_name="tickets")
    # Identificação da nota, copiada da carga no lançamento: é a chave com que
    # o desktop casa o ticket (BP + nota + data da nota, como a Medição Clientes).
    nota = models.CharField(max_length=20)
    data_nf = models.DateField(null=True, blank=True)
    bp_cliente = models.CharField(max_length=20, blank=True, default="")
    cliente = models.CharField(max_length=200, blank=True, default="")
    transportadora = models.CharField(max_length=200, blank=True, default="",
                                      help_text="Da carga (SGF), no lançamento.")

    numero_ticket = models.CharField(max_length=30)
    descarregado_em = models.DateTimeField(help_text="Data/hora da descarga no cliente (do ticket).")
    peso_liquido_t = models.FloatField(null=True, blank=True, help_text="Peso líquido, em toneladas.")
    volume_m3 = models.FloatField(null=True, blank=True, help_text="Volume medido pelo cliente, em m³.")
    observacao = models.TextField(blank=True, default="")
    # Avisos que a pessoa confirmou ao lançar (22/11/2026): NF que não aparece
    # no ticket, ticket de outro cliente, medição longe do volume da nota.
    # Vazio = nada a conferir. O administrador vê na lista de lançados.
    alerta_leitura = models.TextField(blank=True, default="")
    # sha256 do arquivo enviado (antes do carimbo): a mesma foto não pode ser
    # o ticket de uma nota de OUTRA carga (na mesma carga pode: um ticket às
    # vezes cobre as duas NFs do mesmo caminhão).
    foto_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)

    # Foto do ticket, carimbada com a localização e a data/hora do servidor
    # (mesmo tratamento da foto da placa — apontamento/placa.py::carimbar).
    # O comprovante (foto ou PDF) é OPCIONAL desde 22/11/2026; vazio = sem
    # comprovante. Imagem é guardada carimbada (.jpg); PDF, como veio.
    foto = models.FileField(upload_to=_caminho_foto, blank=True)
    # Opcional desde 21/11/2026 (pedido do usuário): o ticket vale sem a
    # localização, como a foto da placa — a foto sai carimbada com
    # "Localização não obtida".
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    precisao_m = models.FloatField(null=True, blank=True)
    foto_recebida_em = models.DateTimeField(null=True, help_text="Relógio do servidor (vale).")

    lancado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    lancado_em = models.DateTimeField(auto_now_add=True)
    alterado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+")
    alterado_em = models.DateTimeField(auto_now=True)
    seq = models.BigIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["-descarregado_em"]
        constraints = [models.UniqueConstraint(fields=["carga", "nota"], name="um_ticket_por_nota")]

    def __str__(self):
        return f"Ticket {self.numero_ticket} · NF {self.nota}"

    def save(self, *a, **kw):
        from apontamento.models import Sequencia
        self.seq = Sequencia.proximo("ticket")
        super().save(*a, **kw)

    # Status da nota no último retrato do desktop → (rótulo, cor do selo).
    SITUACAO_DA_NOTA = {
        "EM_ABERTO": ("Aguardando o app desktop", "gray"),   # lançado, ainda não sincronizado
        "TICKET": ("Entregue pelo ticket", "blue"),          # vale o ticket até a planilha
        "ENTREGUE": ("Medida pelo cliente", "green"),        # a planilha chegou: vale ela
        "COMPLEMENTAR": ("Complementar", "green"),
    }

    @property
    def situacao(self):
        st = next((n.get("status") for n in self.carga.notas or [] if n.get("nota") == self.nota), None)
        return self.SITUACAO_DA_NOTA.get(st, (st or "—", "gray"))

    @property
    def corrigivel(self):
        """Ainda dá para corrigir: a planilha do cliente não chegou."""
        st = next((n.get("status") for n in self.carga.notas or [] if n.get("nota") == self.nota), None)
        return st in ("EM_ABERTO", "TICKET")

    @property
    def eh_pdf(self):
        return bool(self.foto) and self.foto.name.lower().endswith(".pdf")

    @property
    def tem_localizacao(self):
        return self.latitude is not None and self.longitude is not None

    @property
    def link_mapa(self):
        if not self.tem_localizacao:
            return ""
        return f"https://www.google.com/maps?q={self.latitude:.6f},{self.longitude:.6f}"

    def para_ponte(self):
        def nome(u):
            return (u.get_full_name() or u.username) if u else ""
        return {
            "id": self.pk, "seq": self.seq, "id_sgf": self.carga.id_sgf,
            "nota": self.nota, "data_nf": self.data_nf.isoformat() if self.data_nf else None,
            "bp_cliente": self.bp_cliente, "cliente": self.cliente, "transportadora": self.transportadora,
            "numero_ticket": self.numero_ticket,
            "descarregado_em": self.descarregado_em.isoformat() if self.descarregado_em else None,
            "peso_liquido_t": self.peso_liquido_t, "volume_m3": self.volume_m3,
            "observacao": self.observacao,
            "lancado_por": nome(self.alterado_por or self.lancado_por),
            "lancado_em": (self.alterado_em or self.lancado_em).isoformat(),
        }
