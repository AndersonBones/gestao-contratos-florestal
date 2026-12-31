"""Uso sem sinal (13/12/2026): app de campo, fila do celular e recebimento."""
import io
import tempfile
from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from acessos.models import Perfil
from apontamento.models import Apontamento, FotoPlaca, Notificacao
from operacao.models import Carga
from operacao.testes_base import carga, montar, talhao, usuario

from .models import EnvioOffline

_MIDIA = tempfile.mkdtemp(prefix="online_media_offline_")
LEITURA = "apontamento.placa.ler_placa_e_caixa"
OUTRA = {"jur_id": 20, "numero_jur": "F0002", "fazenda": "OUTRA", "projeto_sgf": "", "totais": {},
         "talhoes": [talhao("049", saldo=500.0)]}


def _jpeg(nome="placa.jpg"):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (90, 110, 120)).save(buf, "JPEG")
    buf.seek(0)
    buf.name = nome
    return buf


def _chave(nota, aamm="2611", cnpj="47242860001509"):
    from apontamento.chave_nfe import digito_verificador
    base = f"51{aamm}{cnpj}55001{int(nota):09d}1{12345678:08d}"
    return base + str(digito_verificador(base))


@override_settings(MEDIA_ROOT=_MIDIA)
class ApontamentoSemSinalTests(TestCase):
    def setUp(self):
        montar(cargas=[carga(1, "049", nota="12584"), carga(2, "050", nota="12585"), carga(9, "049", jur_id=20)],
               outras=[OUTRA])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.client.force_login(self.op)

    def _enviar(self, uuid="u-0001-abcd", leitura=("RTA7B23", 0.98, (10, 10, 60, 30)), foto=True, **campos):
        dados = {"uuid": uuid, "id_sgf": "1", "talhao": "049", "placa": "RTA7B23", "observacao": "",
                 "feito_em": (timezone.now() - timedelta(hours=3)).isoformat(),
                 "latitude": "-13.1", "longitude": "-55.9", "precisao": "7", **campos}
        if foto:
            dados["foto"] = _jpeg()
        with mock.patch(LEITURA, return_value=leitura):
            return self.client.post("/campo/enviar/apontamento/", dados)

    def test_dados_do_celular_tem_as_cargas_e_os_talhoes_das_fazendas_dele(self):
        d = self.client.get("/campo/dados/").json()
        self.assertEqual((d["usuario"], d["apontar"], d["descarga"]), (self.op.pk, True, False))
        self.assertEqual([f["jur_id"] for f in d["fazendas"]], [10])
        self.assertEqual(sorted(c["id_sgf"] for c in d["cargas"]), [1, 2])          # a da outra fazenda não vem
        c1 = next(c for c in d["cargas"] if c["id_sgf"] == 1)
        self.assertEqual((c1["nf"], c1["talhao_sgf"], c1["notas"][0]["nota"]), ("12584", "049", "12584"))
        self.assertTrue(d["fazendas"][0]["talhoes"])
        self.assertEqual(self.client.get("/campo/").status_code, 200)

    def test_apontado_sem_sinal_vale_a_hora_do_celular_e_a_placa_digitada(self):
        feito = timezone.now() - timedelta(hours=3)
        r = self._enviar(feito_em=feito.isoformat(), placa="RTA7B24", leitura=("RTA7B23", 0.9, (10, 10, 60, 30)))
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        self.assertTrue(d["ok"], d)
        a = Apontamento.objects.get(carga__id_sgf=1)
        self.assertEqual((a.situacao, a.talhao_apontado, a.placa, a.placa_lida), ("CONFIRMADO", "049", "RTA7B24", "RTA7B23"))
        self.assertTrue(a.placa_corrigida)                       # leitura da foto × digitada
        self.assertLess(abs((a.apontado_em - feito).total_seconds()), 1)
        e = EnvioOffline.objects.get()
        self.assertEqual((e.ok, e.apontamento, e.tipo), (True, a, "APONTAMENTO"))
        self.assertEqual(a.foto_placa.latitude, -13.1)
        # o mesmo envio de novo (o sinal caiu no meio): mesma resposta, nada duplicado
        d2 = self._enviar(feito_em=feito.isoformat(), placa="RTA7B24").json()
        self.assertTrue(d2["repetido"])
        self.assertEqual((Apontamento.objects.count(), EnvioOffline.objects.count()), (1, 1))

    def test_hora_do_celular_no_futuro_ou_antiga_demais_vale_a_do_servidor(self):
        from .servicos import hora_do_aparelho
        agora = timezone.now()
        self.assertEqual(hora_do_aparelho((agora + timedelta(hours=2)).isoformat(), agora), agora)
        self.assertEqual(hora_do_aparelho((agora - timedelta(days=40)).isoformat(), agora), agora)
        self.assertEqual(hora_do_aparelho("lixo", agora), agora)
        uma_hora = agora - timedelta(hours=1)
        self.assertEqual(hora_do_aparelho(uma_hora.isoformat(), agora), uma_hora)

    def test_carga_apontada_por_outro_enquanto_sem_sinal_e_recusada_e_avisa(self):
        apontamento_outro = usuario("op2", Perfil.OPERADOR, fazendas=[10])
        from apontamento.servicos import apontar
        apontar(apontamento_outro, Carga.objects.get(id_sgf=1), "049", placa="ABC1234",
                foto=FotoPlaca.objects.create(carga=Carga.objects.get(id_sgf=1), usuario=apontamento_outro,
                                              arquivo="x.jpg"))
        d = self._enviar().json()
        self.assertFalse(d["ok"])
        self.assertIn("já foi apontada", d["mensagem"])
        e = EnvioOffline.objects.get()
        self.assertFalse(e.ok)
        self.assertIsNotNone(e.foto_placa)                       # a foto fica no servidor
        self.assertIsNone(e.foto_placa.apontamento)
        n = Notificacao.objects.get(usuario=self.op)
        self.assertIn("NF 12584", n.titulo)
        self.assertIn("#pendencias", n.link)

    def test_talhao_diferente_sem_motivo_e_recusado_com_motivo_vai_para_aprovacao(self):
        d = self._enviar(id_sgf="2", talhao="049").json()
        self.assertFalse(d["ok"])
        self.assertIn("motivo", d["mensagem"])
        d = self._enviar(uuid="u-0002-abcd", id_sgf="2", talhao="049", observacao="SGF errado").json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["situacao"], "PENDENTE")

    def test_sem_foto_e_recusado(self):
        d = self._enviar(foto=False).json()
        self.assertFalse(d["ok"])
        self.assertIn("foto", d["mensagem"])

    def test_nota_fora_do_sgf_pela_chave_e_fazenda(self):
        from operacao.models import Retrato
        Retrato.objects.filter(pk=1).update(emitentes=["47242860001509"])
        ch = _chave("14349", aamm="2610")
        d = self._enviar(id_sgf="", chave=ch, fazenda="10").json()
        self.assertTrue(d["ok"], d)
        c = Carga.objects.get(chave=ch)
        self.assertTrue(c.avulsa)
        self.assertEqual(c.apontamento.motivo, "NOTA_FORA_SGF")
        # emitente que não é da FS: recusa
        d = self._enviar(uuid="u-0003-abcd", id_sgf="", chave=_chave("777", cnpj="12345678000195"), fazenda="10").json()
        self.assertFalse(d["ok"])
        self.assertIn("não é uma filial", d["mensagem"])

    def test_carga_de_outra_fazenda_e_envio_invalido(self):
        d = self._enviar(id_sgf="9").json()
        self.assertFalse(d["ok"])
        self.assertIn("não está nas suas fazendas", d["mensagem"])
        r = self._enviar(uuid="!", id_sgf="1")
        self.assertEqual(r.status_code, 400)

    def test_uuid_de_outro_usuario_nao_devolve_a_resposta_dele(self):
        self._enviar()
        outro = usuario("op3", Perfil.OPERADOR, fazendas=[10])
        self.client.force_login(outro)
        self.assertEqual(self._enviar().status_code, 400)

    def test_ler_placa_com_sinal_so_le(self):
        with mock.patch("apontamento.placa.ler_placa", return_value=("RTA7B23", 0.97)):
            d = self.client.post("/campo/ler-placa/", {"foto": _jpeg()}).json()
        self.assertEqual(d, {"placa": "RTA7B23", "confianca": 0.97})
        self.assertEqual(FotoPlaca.objects.count(), 0)

    def test_carimbo_diz_que_foi_sem_sinal(self):
        from apontamento import placa
        linhas = {}
        original = placa.carimbar

        def espiar(img, lat, lon, prec, quando, extra=(), **kw):
            linhas["extra"] = list(extra)
            return original(img, lat, lon, prec, quando, extra, **kw)
        with mock.patch("apontamento.placa.carimbar", side_effect=espiar):
            self._enviar()
        self.assertTrue(any("Apontada sem sinal" in t and "recebida às" in t for t in linhas["extra"]), linhas)


@override_settings(MEDIA_ROOT=_MIDIA)
class TicketSemSinalTests(TestCase):
    ALFA = "TRANSPORTES ALFA LTDA"

    def setUp(self):
        c = carga(1, "049", nota="9001")
        c["transportadora"] = self.ALFA
        c["notas"] = [{"nota": "9001", "data_nf": "2026-11-10", "tipo": "CLIENTE", "bp": "800159",
                       "cliente": "CAVACO FORTE", "volume_m3": 90.0, "status": "EM_ABERTO", "unidade": "M3"}]
        montar(cargas=[c])
        u = usuario("alfa", Perfil.TRANSPORTADORA)
        u.perfil.transportadoras = [self.ALFA]
        u.perfil.save()
        self.alfa = u
        self.client.force_login(u)

    def _enviar(self, uuid="t-0001-abcd", **campos):
        dados = {"uuid": uuid, "id_sgf": "1", "nota": "9001", "descarregado_data": "2026-11-12",
                 "descarregado_hora": "14:30", "volume_m3": "88,5", "feito_em": timezone.now().isoformat(),
                 "foto": _jpeg("ticket.jpg"), **campos}
        return self.client.post("/campo/enviar/ticket/", dados)

    def test_dados_da_transportadora_tem_so_os_tickets(self):
        d = self.client.get("/campo/dados/").json()
        self.assertEqual((d["apontar"], d["descarga"]), (False, True))
        self.assertEqual([(t["id_sgf"], t["nota"], t["unidade"]) for t in d["tickets"]], [(1, "9001", "M3")])

    def test_lanca_ticket_sem_sinal_e_repeticao_nao_duplica(self):
        from descarga.models import TicketDescarga
        d = self._enviar().json()
        self.assertTrue(d["ok"], d)
        t = TicketDescarga.objects.get()
        self.assertEqual((t.nota, t.volume_m3), ("9001", 88.5))
        self.assertTrue(self._enviar().json()["repetido"])
        self.assertEqual(TicketDescarga.objects.count(), 1)

    def test_ticket_ja_lancado_por_outro_e_recusado(self):
        self._enviar()
        d = self._enviar(uuid="t-0002-abcd", volume_m3="70").json()
        self.assertFalse(d["ok"])
        self.assertIn("já foi lançado", d["mensagem"])
        from descarga.models import TicketDescarga
        self.assertEqual(TicketDescarga.objects.get().volume_m3, 88.5)        # não sobrescreve

    def test_transportadora_nao_aponta(self):
        self.assertEqual(self.client.post("/campo/enviar/apontamento/", {"uuid": "u-0009-abcd"}).status_code, 403)


class ServiceWorkerTests(TestCase):
    def test_service_worker_na_raiz_com_versao_e_arquivos(self):
        r = self.client.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Service-Worker-Allowed"], "/")
        self.assertIn("no-cache", r["Cache-Control"])
        texto = r.content.decode()
        self.assertNotIn("__VERSAO__", texto)
        self.assertIn("offline_db.js?v=", texto)
        self.assertEqual(self.client.get("/sw.js").content, r.content)          # versão estável
        m = self.client.get("/manifest.webmanifest").json()
        self.assertEqual((m["start_url"], m["display"]), ("/", "standalone"))

    def test_paginas_registram_o_service_worker_e_o_app_de_campo_no_menu(self):
        montar(cargas=[carga(1, "049")])
        self.client.force_login(usuario("op", Perfil.OPERADOR, fazendas=[10]))
        r = self.client.get("/apontamento/")
        self.assertContains(r, "serviceWorker.register")
        self.assertContains(r, 'href="/campo/"')
        self.assertContains(r, 'name="pagina-gerada"')
        inicio = self.client.get("/", follow=True)
        self.assertContains(inicio, "/campo/?ler=1#apontar")

    def test_quem_so_le_nao_abre_o_app_de_campo(self):
        montar(cargas=[carga(1, "049")])
        self.client.force_login(usuario("leitor", Perfil.OPERADOR, fazendas=[10], abas={"apontar": "LEITURA"}))
        self.assertEqual(self.client.get("/campo/").status_code, 403)
