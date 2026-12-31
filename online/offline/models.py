"""
Envio feito pelo app de campo (offline/static campo.js) — o apontamento ou o
ticket gravado no celular, sem sinal, e mandado quando o sinal volta.

O celular gera o `uuid` ao gravar e manda o mesmo uuid em toda tentativa:
o servidor grava UMA vez e devolve a mesma resposta nas repetições (o sinal
cai no meio do envio e o celular não sabe se chegou).
"""
from django.conf import settings
from django.db import models


class EnvioOffline(models.Model):
    APONTAMENTO, TICKET = "APONTAMENTO", "TICKET"
    TIPOS = [(APONTAMENTO, "Apontamento"), (TICKET, "Ticket de descarga")]

    uuid = models.CharField(max_length=40, unique=True)
    tipo = models.CharField(max_length=12, choices=TIPOS)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    feito_no_aparelho = models.DateTimeField(null=True, blank=True, help_text="Relógio do celular.")
    recebido_em = models.DateTimeField(auto_now_add=True, help_text="Relógio do servidor.")
    ok = models.BooleanField(default=False, help_text="Gravado; senão, recusado (motivo na resposta).")
    resposta = models.JSONField(default=dict, help_text="O que o celular recebeu (devolvido de novo nas repetições).")
    apontamento = models.OneToOneField("apontamento.Apontamento", on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name="envio_offline")
    foto_placa = models.ForeignKey("apontamento.FotoPlaca", on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="+")
    ticket = models.ForeignKey("descarga.TicketDescarga", on_delete=models.SET_NULL, null=True,
                               blank=True, related_name="envios_offline")

    class Meta:
        ordering = ["-recebido_em"]
        verbose_name = "envio sem sinal"
        verbose_name_plural = "envios sem sinal"

    def __str__(self):
        return f"{self.get_tipo_display()} {self.uuid} ({'ok' if self.ok else 'recusado'})"
