import io
import tempfile
from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from acessos.models import Perfil
from operacao.models import Carga
from operacao.testes_base import montar, retrato, usuario
from operacao.ponte import gravar_retrato

from .models import TicketDescarga

_MIDIA = tempfile.mkdtemp(prefix="online_media_ticket_")
TOKEN = "t" * 40
ALFA, BETA = "TRANSPORTES ALFA LTDA", "TRANSPORTES BETA LTDA"


def _jpeg():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (200, 200, 190)).save(buf, "JPEG")
    buf.seek(0)
    buf.name = "ticket.jpg"
    return buf


def _pdf():
    """PDF de uma página com um retângulo (feito pelo Pillow, sem depender de arquivo)."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (600, 800), (255, 255, 255)).save(buf, "PDF")
    return buf.getvalue()


def _carga(id_sgf, transportadora, tipo="CLIENTE", status="EM_ABERTO", nota=None, jur_id=10, unidade=None):
    nota = nota or str(9000 + id_sgf)
    return {"id_sgf": id_sgf, "jur_id": jur_id, "talhao_sgf": "049", "romaneio_sap": f"10009{id_sgf:05d}",
            "data_carregamento": "2026-11-10T08:30:00-04:00", "placa": "ABC1D23",
            "transportadora": transportadora, "volume_sgf_m3": 90.0, "volume_nf_m3": 90.0,
            "notas": [{"nota": nota, "data_nf": "2026-11-10", "tipo": tipo, "bp": "800159",
                       "cliente": "CAVACO FORTE" if tipo == "CLIENTE" else "FS INDUSTRIA",
                       "volume_m3": 90.0, "status": status,
                       **({"unidade": unidade} if unidade is not None else {})}]}


def _retrato():
    return {"cargas": [_carga(1, ALFA), _carga(2, BETA), _carga(3, ALFA, tipo="FS"),
                       _carga(4, ALFA, status="ENTREGUE")]}


@override_settings(MEDIA_ROOT=_MIDIA)
class TicketDescargaTests(TestCase):
    """A transportadora lança o ticket da descarga das notas de cliente que
    ela levou; o desktop busca pela ponte."""

    def setUp(self):
        montar(**_retrato())
        u = usuario("alfa", Perfil.TRANSPORTADORA)
        u.perfil.transportadoras = [ALFA]
        u.perfil.save()
        self.alfa = u
        self.client.force_login(u)

    def _post(self, id_sgf=1, nota="9001", foto=True, **dados):
        base = {"numero_ticket": "T-5521", "descarregado_em": "2026-11-12T14:30",
                "peso_liquido_t": "38,52", "volume_m3": "", "observacao": "",
                "latitude": "-13.1", "longitude": "-55.6", "precisao": "6"}
        base.update(dados)
        if foto:
            base["foto"] = _jpeg()
        return self.client.post(f"/descarga/carga/{id_sgf}/nf/{nota}/", base)

    def test_transportadora_ve_so_as_notas_de_cliente_em_aberto_que_levou(self):
        r = self.client.get("/descarga/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([(c.id_sgf, n["nota"]) for c, n in r.context["pagina"]], [(1, "9001")])

    def test_transportadora_comeca_nos_tickets_e_nao_acessa_o_resto(self):
        self.assertRedirects(self.client.get("/"), "/descarga/")
        for url in ("/operacao/", "/apontamento/", "/acessos/"):
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_lanca_ticket_com_foto_e_sai_da_lista_a_lancar(self):
        r = self._post()
        self.assertRedirects(r, "/descarga/")
        t = TicketDescarga.objects.get()
        self.assertEqual((t.nota, t.numero_ticket, t.peso_liquido_t, t.volume_m3, t.bp_cliente, t.transportadora),
                         ("9001", "T-5521", 38.52, None, "800159", ALFA))
        self.assertEqual(str(t.data_nf), "2026-11-10")
        self.assertGreater(t.seq, 0)
        self.assertEqual(self.client.get(f"/descarga/foto/{t.pk}/")["Content-Type"], "image/jpeg")
        self.assertEqual(list(self.client.get("/descarga/").context["pagina"]), [])
        self.assertEqual(list(self.client.get("/descarga/?aba=lancados").context["pagina"]), [t])

    def test_lanca_sem_localizacao(self):
        """21/11/2026: o ticket vale sem a localização (como a foto da placa)."""
        r = self._post(latitude="", longitude="", precisao="")
        self.assertRedirects(r, "/descarga/")
        t = TicketDescarga.objects.get()
        self.assertEqual((t.latitude, t.longitude, t.tem_localizacao, t.link_mapa), (None, None, False, ""))
        self.assertContains(self.client.get("/descarga/?aba=lancados"), "sem localização")

    def test_comprovante_obrigatorio_no_lancamento(self):
        """22/11/2026: o comprovante é obrigatório; o que varia é a forma (foto ou PDF)."""
        r = self._post(foto=False)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Envie o comprovante", " ".join(str(m) for m in r.context["messages"]))
        self.assertFalse(TicketDescarga.objects.exists())
        tela = self.client.get("/descarga/carga/1/nf/9001/").content.decode()
        self.assertIn('id="falta-comprovante"', tela)
        self.assertIn('accept="image/*,application/pdf,.pdf"', tela)

    def test_lanca_com_pdf_e_png(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        pdf = _pdf()
        r = self.client.post("/descarga/carga/1/nf/9001/", {
            "descarregado_em": "2026-11-12T14:30", "peso_liquido_t": "38,52",
            "foto": SimpleUploadedFile("ticket.pdf", pdf, content_type="application/pdf")})
        self.assertRedirects(r, "/descarga/")
        t = TicketDescarga.objects.get()
        self.assertTrue(t.foto.name.endswith(".pdf") and t.eh_pdf)
        resp = self.client.get(f"/descarga/foto/{t.pk}/")
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertEqual(b"".join(resp.streaming_content), pdf)          # guardado como veio
        self.assertContains(self.client.get("/descarga/?aba=lancados"), ">PDF</a>")
        # PNG da galeria vira o JPEG carimbado
        buf = io.BytesIO()
        Image.new("RGB", (640, 480), (90, 120, 150)).save(buf, "PNG")
        r = self.client.post("/descarga/carga/1/nf/9001/", {
            "descarregado_em": "2026-11-12T14:30", "peso_liquido_t": "38,52",
            "foto": SimpleUploadedFile("ticket.png", buf.getvalue(), content_type="image/png")})
        self.assertRedirects(r, "/descarga/")
        t.refresh_from_db()
        self.assertTrue(t.foto.name.endswith(".jpg"))
        self.assertEqual(self.client.get(f"/descarga/foto/{t.pk}/")["Content-Type"], "image/jpeg")

    def test_arquivo_que_nao_e_foto_nem_pdf_e_recusado(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        r = self.client.post("/descarga/carga/1/nf/9001/", {
            "descarregado_em": "2026-11-12T14:30", "peso_liquido_t": "38,52",
            "foto": SimpleUploadedFile("ticket.docx", b"PK nao e foto")})
        self.assertEqual(r.status_code, 200)
        self.assertIn("nem um PDF", " ".join(str(m) for m in r.context["messages"]))
        self.assertFalse(TicketDescarga.objects.exists())

    def test_data_e_hora_em_campos_separados(self):
        """22/11/2026: a tela manda data e hora separadas — a leitura acha a
        data sem a hora com frequência, e o campo único ficava vazio."""
        r = self._post(descarregado_em="", descarregado_data="2026-11-12", descarregado_hora="09:05")
        self.assertRedirects(r, "/descarga/")
        t = TicketDescarga.objects.get()
        self.assertEqual(timezone.localtime(t.descarregado_em).strftime("%d/%m/%Y %H:%M"), "12/11/2026 09:05")
        tela = self.client.get("/descarga/carga/1/nf/9001/").content.decode()
        self.assertIn('id="descarregado_data" value="2026-11-12"', tela)
        self.assertIn('id="descarregado_hora" value="09:05"', tela)
        # só a data: pede a hora e não grava
        r = self._post(descarregado_em="", descarregado_data="2026-11-13", descarregado_hora="")
        self.assertEqual(r.status_code, 200)
        self.assertIn("data e a hora", " ".join(str(m) for m in r.context["messages"]))
        t.refresh_from_db()
        self.assertEqual(timezone.localtime(t.descarregado_em).day, 12)

    def test_regras_do_lancamento(self):
        amanha = (timezone.localtime() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        casos = [
            ({"foto": False}, "Envie o comprovante"),
            ({"peso_liquido_t": "38520"}, "Confira a unidade"),
            ({"peso_liquido_t": ""}, "peso líquido (t) ou a medição"),
            ({"descarregado_em": amanha}, "no futuro"),
            ({"descarregado_em": "2026-11-09T10:00"}, "antes da emissão"),
        ]
        for dados, msg in casos:
            foto = dados.pop("foto", True)
            r = self._post(foto=foto, **dados)
            self.assertEqual(r.status_code, 200, dados)
            self.assertIn(msg, " ".join(str(m) for m in r.context["messages"]), dados)
        self.assertFalse(TicketDescarga.objects.exists())

    def test_nao_lanca_em_nota_ja_medida_nem_de_outra_transportadora(self):
        r = self._post(id_sgf=4, nota="9004")
        self.assertIn("já foi medida", " ".join(str(m) for m in r.context["messages"]))
        self.assertEqual(self._post(id_sgf=2, nota="9002").status_code, 404)   # carga da BETA
        self.assertEqual(self._post(id_sgf=3, nota="9003").status_code, 404)   # nota FS
        self.assertFalse(TicketDescarga.objects.exists())

    def test_correcao_sem_foto_nova_atualiza_o_mesmo_ticket(self):
        self._post()
        seq = TicketDescarga.objects.get().seq
        r = self._post(foto=False, numero_ticket="T-5522", volume_m3="95,4", peso_liquido_t="")
        self.assertRedirects(r, "/descarga/")
        t = TicketDescarga.objects.get()
        self.assertEqual((t.numero_ticket, t.volume_m3, t.peso_liquido_t), ("T-5522", 95.4, None))
        self.assertGreater(t.seq, seq)
        self.assertEqual(t.alterado_por, self.alfa)

    def test_somente_leitura_nao_lanca(self):
        op = usuario("op", Perfil.OPERADOR, fazendas=[10], abas={"descarga": "LEITURA"})
        self.client.force_login(op)
        self.assertEqual(len(self.client.get("/descarga/").context["pagina"]), 2)   # as duas da fazenda
        self._post()
        self.assertFalse(TicketDescarga.objects.exists())

    @override_settings(PONTE_TOKEN=TOKEN)
    def test_ponte_entrega_os_tickets_depois_do_cursor(self):
        self._post()
        self.assertEqual(self.client.get("/api/ponte/tickets").status_code, 401)
        cab = {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}
        d = self.client.get("/api/ponte/tickets?depois_de=0", **cab).json()
        self.assertEqual(len(d["tickets"]), 1)
        t = d["tickets"][0]
        self.assertEqual((t["id_sgf"], t["nota"], t["bp_cliente"], t["data_nf"], t["peso_liquido_t"]),
                         (1, "9001", "800159", "2026-11-10", 38.52))
        self.assertEqual(self.client.get(f"/api/ponte/tickets?depois_de={t['seq']}", **cab).json()["tickets"], [])

    def test_retrato_marca_as_cargas_com_nota_de_cliente(self):
        self.assertEqual(sorted(Carga.objects.filter(tem_nota_cliente=True).values_list("id_sgf", flat=True)),
                         [1, 2, 4])
        # o status TICKET que volta do desktop mantém a nota corrigível
        self._post()
        r = _retrato()
        r["cargas"][0]["notas"][0]["status"] = "TICKET"
        gravar_retrato(retrato(**r))
        t = TicketDescarga.objects.get()
        self.assertTrue(t.corrigivel)
        self.assertEqual(t.situacao[0], "Entregue pelo ticket")


class CadastroTransportadoraTests(TestCase):
    def setUp(self):
        montar(**_retrato())
        self.admin = usuario("admin", Perfil.ADMINISTRADOR, todas=True)
        self.client.force_login(self.admin)

    def test_cria_usuario_transportadora_com_as_transportadoras_do_sgf(self):
        form = self.client.get("/acessos/novo/").context["form"]
        self.assertEqual([c for c, _r in form.fields["transportadoras"].choices], [ALFA, BETA])
        dados = {"username": "beta", "nome": "Motorista Beta", "papel": Perfil.TRANSPORTADORA,
                 "ativo": "on", "senha": "uma-senha-bem-forte-9", "transportadoras": [BETA]}
        self.assertRedirects(self.client.post("/acessos/novo/", dados), "/acessos/")
        p = Perfil.objects.get(usuario__username="beta")
        self.assertEqual((p.transportadoras, p.abas, p.todas_fazendas), ([BETA], {}, False))
        self.assertEqual(p.acessos(), {"descarga": "ESCRITA"})

    def test_transportadora_precisa_de_transportadora(self):
        dados = {"username": "x", "nome": "X", "papel": Perfil.TRANSPORTADORA, "ativo": "on",
                 "senha": "uma-senha-bem-forte-9"}
        r = self.client.post("/acessos/novo/", dados)
        self.assertContains(r, "Escolha a(s) transportadora(s)")


def _caixa(x, y, texto, w=None, h=20):
    """Texto lido pelo OCR na posição (x, y) — como o motor devolve."""
    return (x, y, x + (w or 12 * len(texto)), y + h, texto, 0.95)


class LeituraTicketRegrasTests(TestCase):
    """Regras da leitura do ticket, sem o motor de OCR (textos já lidos)."""

    def test_ticket_de_balanca_peso_pelo_trio_data_hora_placa_e_nota(self):
        from datetime import date
        from .leitura import campos
        # ticket da LDC: a conta fecha nos dois sentidos (64.260 − 39.740 = 24.520)
        itens = [_caixa(50, 10, "Ticket: 140707"), _caixa(50, 60, "SPE9A94-MT"), _caixa(50, 100, "19/03/2026"),
                 _caixa(200, 100, "13:24:32"), _caixa(50, 140, "Peso Ticket"), _caixa(300, 140, "Peso Receb."),
                 _caixa(50, 170, "64.260"), _caixa(180, 170, "24.520"), _caixa(300, 170, "39.740"),
                 _caixa(50, 300, "NF 4756"), _caixa(50, 330, "17/03/2026")]
        r = campos(itens, "4756", date(2026, 3, 17))
        self.assertEqual((r["peso_liquido_t"], r["data"], r["hora"]), (39.74, "2026-03-19", "13:24"))
        self.assertTrue(r["nota_confere"])
        self.assertEqual(r["placas"][0], "SPE9A94")
        self.assertIsNone(r["volume_m3"])

    def test_sem_trio_vale_o_rotulo_liquido_e_data_fora_da_janela_nao_entra(self):
        from datetime import date
        from .leitura import campos
        itens = [_caixa(10, 10, "Peso Liquido:"), _caixa(200, 10, "38.570 kg"), _caixa(10, 50, "01/01/2026")]
        r = campos(itens, "7826", date(2026, 6, 20))
        self.assertEqual((r["peso_liquido_t"], r["data"]), (38.57, ""))
        self.assertFalse(r["nota_confere"])

    def test_bunge_so_devolve_a_metragem_quando_a_formula_confere(self):
        from .leitura import campos
        base = [_caixa(10, 10, "CONTROLE DE RECEBIMENTO DE BIOMASSAS"),
                _caixa(10, 60, "Comprimento:"), _caixa(200, 60, "18,60"),
                _caixa(10, 100, "Altura:"), _caixa(200, 100, "2,60"),
                _caixa(10, 140, "Largura:"), _caixa(200, 140, "2,40"),
                _caixa(10, 180, "Excesso:"), _caixa(200, 180, "0,00")]
        ok = campos(base + [_caixa(10, 220, "Metragem Total (m3):"), _caixa(260, 220, "116,06")], "7259")
        self.assertEqual((ok["volume_m3"], ok["origem_volume"]), (116.06, "metragem total confere com a fórmula"))
        # total lido errado (176 fora da faixa): vale a fórmula com os 4 valores
        # bem lidos, mas com confiança média ("confira")
        errado = campos(base + [_caixa(10, 220, "Metragem Total (m3):"), _caixa(260, 220, "176,06")], "7259")
        self.assertEqual((errado["volume_m3"], errado["confianca_volume"]), (116.06, "media"))
        self.assertEqual(ok["confianca_volume"], "alta")
        # "(m³)" lido como "(rm2)" e o 1 manuscrito como ")": 116,25
        torto = campos([_caixa(10, 10, "CONTROLE DE RECEBIMENTO DE BIOMASSAS"),
                        _caixa(10, 220, "Metragem Total:"), _caixa(260, 220, "(rm2)))6.25")], "1", volume_nf=110.0)
        self.assertEqual(torto["volume_m3"], 116.25)
        # sem C/A/L/E para conferir: o total só vale perto do volume da nota
        so_total = [_caixa(10, 10, "CONTROLE DE RECEBIMENTO DE BIOMASSAS"),
                    _caixa(10, 220, "Metragem Total (m3):"), _caixa(260, 220, "196,80")]
        self.assertIsNone(campos(so_total, "1", volume_nf=110.0)["volume_m3"])
        so_total[-1] = _caixa(260, 220, "116,80")
        self.assertEqual(campos(so_total, "1", volume_nf=110.0)["volume_m3"], 116.8)


@override_settings(MEDIA_ROOT=_MIDIA)
class LerTicketFotoTests(TestCase):
    """Endpoint que lê a foto e devolve os campos para pré-preencher."""

    def setUp(self):
        montar(**_retrato())
        u = usuario("alfa", Perfil.TRANSPORTADORA)
        u.perfil.transportadoras = [ALFA]
        u.perfil.save()
        self.client.force_login(u)

    def test_devolve_os_campos_lidos_sem_gravar_nada(self):
        from unittest import mock
        lido = {"nota_confere": True, "data": "2026-11-12", "hora": "14:30", "peso_liquido_t": 38.57,
                "origem_peso": "bruto − tara = líquido", "volume_m3": None, "origem_volume": "",
                "placas": ["ABC1D23"], "textos": 40}
        with mock.patch("descarga.leitura.ler_ticket", return_value=dict(lido)) as ler:
            r = self.client.post("/descarga/carga/1/nf/9001/ler/", {"foto": _jpeg()})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["peso_liquido_t"], 38.57)
        self.assertEqual(r.json()["placa_apontada"], "")          # carga ainda sem apontamento
        # nota, emissão, unidade, volume da nota e a placa apontada (carga ainda sem apontamento)
        self.assertEqual(ler.call_args.args[1:], ("9001", __import__("datetime").date(2026, 11, 10), "", 90.0, ""))
        self.assertFalse(TicketDescarga.objects.exists())

    def test_sem_foto_outra_transportadora_e_falha_da_leitura(self):
        from unittest import mock
        self.assertEqual(self.client.post("/descarga/carga/1/nf/9001/ler/").status_code, 400)
        self.assertEqual(self.client.post("/descarga/carga/2/nf/9002/ler/", {"foto": _jpeg()}).status_code, 404)
        self.assertEqual(self.client.get("/descarga/carga/1/nf/9001/ler/").status_code, 405)
        with mock.patch("descarga.leitura.ler_ticket", side_effect=RuntimeError("motor")),                 self.assertLogs("descarga.views", "ERROR"):
            r = self.client.post("/descarga/carga/1/nf/9001/ler/", {"foto": _jpeg()})
        self.assertEqual(r.status_code, 503)
        self.assertIn("preencha à mão", r.json()["detail"])


@override_settings(MEDIA_ROOT=_MIDIA)
class TicketPelaUnidadeDaNotaTests(TestCase):
    """Nota vendida em m³: o ticket pede só a medição; em t, só o peso
    líquido. O nº do ticket não é mais pedido."""

    def setUp(self):
        montar(cargas=[_carga(1, ALFA, unidade="M3"), _carga(2, ALFA, unidade="TO")])
        u = usuario("alfa", Perfil.TRANSPORTADORA)
        u.perfil.transportadoras = [ALFA]
        u.perfil.save()
        self.client.force_login(u)

    def _post(self, id_sgf, nota, **dados):
        base = {"descarregado_em": "2026-11-12T14:30", "latitude": "-13.1", "longitude": "-55.6",
                "precisao": "6", "foto": _jpeg()}
        base.update(dados)
        return self.client.post(f"/descarga/carga/{id_sgf}/nf/{nota}/", base)

    def _msgs(self, r):
        return " ".join(str(m) for m in r.context["messages"])

    def test_nota_em_m3_pede_so_a_medicao(self):
        tela = self.client.get("/descarga/carga/1/nf/9001/").content.decode()
        self.assertIn('id="volume_m3"', tela)
        self.assertNotIn('id="peso_liquido_t"', tela)
        self.assertNotIn('numero_ticket', tela)
        self.assertIn("Informe a medição (m³)", self._msgs(self._post(1, "9001", peso_liquido_t="38,5")))
        self.assertRedirects(self._post(1, "9001", volume_m3="117,18", peso_liquido_t="38,5"), "/descarga/")
        t = TicketDescarga.objects.get()
        self.assertEqual((t.volume_m3, t.peso_liquido_t, t.numero_ticket), (117.18, None, ""))

    def test_nota_em_t_pede_so_o_peso(self):
        tela = self.client.get("/descarga/carga/2/nf/9002/").content.decode()
        self.assertIn('id="peso_liquido_t"', tela)
        self.assertNotIn('id="volume_m3"', tela)
        self.assertIn("Informe o peso líquido (t)", self._msgs(self._post(2, "9002", volume_m3="117")))
        self.assertRedirects(self._post(2, "9002", peso_liquido_t="38,52"), "/descarga/")
        self.assertEqual(TicketDescarga.objects.get().peso_liquido_t, 38.52)

    def test_leitura_da_foto_segue_a_unidade(self):
        from .leitura import campos
        itens = [_caixa(10, 10, "Peso Liquido:"), _caixa(200, 10, "38.570 kg"),
                 _caixa(10, 50, "Metragem Total:"), _caixa(200, 50, "117,18")]
        self.assertEqual((campos(itens, "1", unidade="M3")["peso_liquido_t"],
                          campos(itens, "1", unidade="M3")["volume_m3"]), (None, 117.18))
        self.assertEqual((campos(itens, "1", unidade="TO")["peso_liquido_t"],
                          campos(itens, "1", unidade="TO")["volume_m3"]), (38.57, None))


@override_settings(MEDIA_ROOT=_MIDIA)
class ConferenciaDoTicketTests(TestCase):
    """22/11/2026: ticket de outro cliente detectável, a mesma foto não vale
    para nota de outra carga, e o que a pessoa confirmou fica gravado."""

    def setUp(self):
        dupla = _carga(5, ALFA)
        dupla["notas"].append(dict(dupla["notas"][0], nota="9006"))     # 2 NFs no mesmo caminhão
        montar(cargas=[_carga(1, ALFA), dupla])
        u = usuario("alfa", Perfil.TRANSPORTADORA)
        u.perfil.transportadoras = [ALFA]
        u.perfil.save()
        self.client.force_login(u)

    def _post(self, id_sgf, nota, foto, **dados):
        base = {"descarregado_em": "2026-11-12T14:30", "peso_liquido_t": "38,52", "foto": foto}
        base.update(dados)
        return self.client.post(f"/descarga/carga/{id_sgf}/nf/{nota}/", base)

    def _foto(self, cor=(200, 200, 190)):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (640, 480), cor).save(buf, "JPEG")
        return buf.getvalue()

    def test_mesma_foto_em_outra_carga_e_recusada_na_mesma_carga_vale(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        foto = self._foto()
        self.assertRedirects(self._post(5, "9005", SimpleUploadedFile("t.jpg", foto)), "/descarga/")
        # mesma carga, a outra NF do caminhão: um ticket só cobre as duas
        self.assertRedirects(self._post(5, "9006", SimpleUploadedFile("t.jpg", foto)), "/descarga/")
        r = self._post(1, "9001", SimpleUploadedFile("t.jpg", foto))
        self.assertIn("já foi lançada como o ticket da NF 9005", " ".join(str(m) for m in r.context["messages"]))
        self.assertEqual(TicketDescarga.objects.count(), 2)
        r = self._post(1, "9001", SimpleUploadedFile("t.jpg", self._foto((10, 20, 30))))
        self.assertRedirects(r, "/descarga/")

    def test_o_que_foi_conferido_fica_gravado_e_aparece_na_lista(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        aviso = "O ticket parece ser da ADM, mas a nota é da BUNGE."
        self._post(1, "9001", SimpleUploadedFile("t.jpg", self._foto()), alerta_leitura=aviso)
        self.assertEqual(TicketDescarga.objects.get().alerta_leitura, aviso)
        tela = self.client.get("/descarga/?aba=lancados")
        self.assertContains(tela, "conferir")
        self.assertContains(tela, aviso)
        tela = self.client.get("/descarga/carga/1/nf/9001/").content.decode()
        self.assertIn('id="conferencia"', tela)
        self.assertIn('data-volume="90.0"', tela)

    def test_tela_leva_o_peso_da_nota_em_tonelada(self):
        """03/12/2026: o peso lido longe do peso da nota (> 20%) pede o
        "Conferi" — a tela precisa do peso da nota (retrato: peso_nf_t)."""
        from operacao.models import Carga
        c = Carga.objects.get(id_sgf=1)
        c.notas[0]["peso_nf_t"] = 38.5
        c.save()
        tela = self.client.get("/descarga/carga/1/nf/9001/").content.decode()
        self.assertIn('data-peso="38.5"', tela)
        self.assertIn("do peso da nota", tela)

    def test_leitura_acusa_ticket_de_outro_cliente(self):
        from unittest import mock
        from django.core.files.uploadedfile import SimpleUploadedFile
        from operacao.models import Carga
        c = Carga.objects.get(id_sgf=1)
        c.notas[0]["cliente"] = "BUNGE - SORRISO"
        c.save()
        lido = {"nota_confere": False, "cliente_detectado": "ADM", "data": "", "hora": "", "peso_liquido_t": None,
                "origem_peso": "", "volume_m3": None, "origem_volume": "", "placas": [], "textos": 30}
        with mock.patch("descarga.leitura.ler_ticket", return_value=dict(lido)):
            d = self.client.post("/descarga/carga/1/nf/9001/ler/",
                                 {"foto": SimpleUploadedFile("t.jpg", self._foto())}).json()
        self.assertEqual((d["cliente_nota"], d["cliente_diverge"]), ("BUNGE", True))
        lido["cliente_detectado"] = "BUNGE"
        with mock.patch("descarga.leitura.ler_ticket", return_value=dict(lido)):
            d = self.client.post("/descarga/carga/1/nf/9001/ler/",
                                 {"foto": SimpleUploadedFile("t.jpg", self._foto())}).json()
        self.assertFalse(d["cliente_diverge"])

    def test_reconhece_o_cliente_pelo_nome_e_pelo_formulario(self):
        from .leitura import cliente_da_nota, cliente_do_texto
        self.assertEqual(cliente_do_texto("controle de recebimento de biomassas fornecedor"), "BUNGE")
        self.assertEqual(cliente_do_texto("controle de recebimento cavaco"), "ADM")
        self.assertEqual(cliente_do_texto("neovia nutricao e saude animal"), "NEOVIA")
        self.assertEqual(cliente_do_texto("recebemos de fs florestal s.a"), "")       # só o canhoto
        self.assertEqual(cliente_do_texto("fornecedor", [(0, 0, 1, 1, "ADM", 1.0)]), "ADM")
        self.assertEqual(cliente_do_texto("bunge adm do brasil"), "")                  # empate: não acusa
        self.assertEqual((cliente_da_nota("LDC - NOVA MUTUM"), cliente_da_nota("CAVACO FORTE")), ("LDC", ""))


class AbrirComprovanteTests(TestCase):
    def test_pdf_vira_imagem_da_primeira_pagina_e_imagem_passa_direto(self):
        from apontamento.placa import abrir_imagem
        from .leitura import abrir_comprovante
        img = abrir_comprovante(io.BytesIO(_pdf()), abrir_imagem)
        self.assertEqual(img.mode, "RGB")
        self.assertGreater(img.width, 1000)          # renderizado a 200 dpi
        self.assertEqual(abrir_comprovante(_jpeg(), abrir_imagem).size, (640, 480))
        with self.assertRaises(ValueError):
            abrir_comprovante(io.BytesIO(b"%PDF-1.4 quebrado"), abrir_imagem)


class RealceDeFotoEscuraTests(TestCase):
    """22/11/2026: ticket fotografado à noite sem flash é realçado antes do
    OCR; foto de dia passa intacta."""

    def test_realca_so_a_escura(self):
        from PIL import Image
        from .leitura import realcar_se_escura
        clara = Image.new("RGB", (64, 64), (200, 200, 200))
        self.assertIs(realcar_se_escura(clara), clara)
        escura = Image.new("RGB", (64, 64), (20, 20, 20))
        escura.paste((45, 45, 45), (0, 0, 32, 64))
        realcada = realcar_se_escura(escura)
        self.assertIsNot(realcada, escura)
        self.assertGreater(max(realcada.convert("L").getdata()), 200)


@override_settings(MEDIA_ROOT=_MIDIA)
class LeituraDataPlacaMedicaoV3Tests(TestCase):
    """22/11/2026, com os textos como o OCR leu em tickets reais: data
    manuscrita torta, emissão da NF que não é a descarga, placa à mão com as
    trocas do OCR e o comprovante impresso na frente do formulário."""

    def test_data_manuscrita_lida_com_tolerancia_e_emissao_nao_conta(self):
        from datetime import date
        from .leitura import data_e_hora
        emissao, hoje = date(2026, 8, 20), date(2026, 8, 30)
        danfe = [_caixa(10, 10, "DATA DE EMISSÃO"), _caixa(200, 10, "20.08.2026")]
        for escrito, esperado in [("DATA: 24 /08 / 26", date(2026, 8, 24)),   # espaços
                                  ("DATA 24106 /26", None),                     # 24/06 fora da janela
                                  ("DATA: 24/98/76", date(2026, 8, 24)),       # 0 lido 9, ano trocado
                                  ("DATA: 2408/26", date(2026, 8, 24)),        # sem a 1ª barra
                                  ("DATA: 24 /08 0026", date(2026, 8, 24))]:   # sem a 2ª barra
            dt, _h = data_e_hora(danfe + [_caixa(10, 200, escrito)], emissao, hoje)
            self.assertEqual(dt, esperado, escrito)
        # só a emissão no ticket: em branco (a emissão não é a descarga)
        self.assertEqual(data_e_hora(danfe, emissao, hoje), (None, ""))

    def test_data_fora_do_periodo_da_nf_vira_aviso_e_nao_preenche(self):
        """Ticket de outra nota (ou NF lida errada): a data que ele traz volta
        em data_fora_nf, para a tela avisar — antes sumia sem explicação."""
        from datetime import date
        from .leitura import campos
        itens = [_caixa(10, 10, "DATA: 24/06/2026 10:15")]
        r = campos(itens, "9001", date(2026, 8, 20), hoje=date(2026, 8, 30))
        self.assertEqual((r["data"], r["data_fora_nf"]), ("", "2026-06-24"))
        r = campos(itens, "9001", date(2026, 6, 20), hoje=date(2026, 8, 30))
        self.assertEqual((r["data"], r["hora"], r["data_fora_nf"]), ("2026-06-24", "10:15", ""))

    def test_data_do_comprovante_com_hora_e_rotulo_embaixo(self):
        from datetime import date
        from .leitura import data_e_hora
        itens = [_caixa(10, 10, "Data/Hora entrada"), _caixa(10, 34, "24/08/2026 06:54:43"),
                 _caixa(300, 10, "Data da Pesagem"), _caixa(300, 34, "24/08/2026")]
        self.assertEqual(data_e_hora(itens, date(2026, 8, 20), date(2026, 8, 30)), (date(2026, 8, 24), "06:54"))
        # nunca no futuro
        self.assertEqual(data_e_hora(itens, None, date(2026, 8, 20))[0], None)

    def test_placa_manuscrita_corrigida_pela_posicao(self):
        from .leitura import placas
        for escrito, placa in [("PLACA:+BY2 C32 Número NF: 12405-1", "TBY2C32"),
                               ("PLACA: TOQ 2ASS NúmerO NF: 10434", "TOQ2A55"),
                               ("PLACA:UAT-7CS0 NúmerO NF:9578", "UAT7C50"),
                               ("PLACA:5PP.0G43NúmerO NF:49.10-]", "SPP0G43")]:
            self.assertEqual(placas([_caixa(10, 10, escrito)])[:1], [placa], escrito)
        # "RECEBIMENTO" não vira placa; a da DANFE (SGF, fictícia) não é lida pelo rótulo
        self.assertEqual(placas([_caixa(10, 10, "PLACA: RECEBIMENTO")]), [])
        self.assertEqual(placas([_caixa(10, 10, "PLACA DO VEÍCULO"), _caixa(10, 34, "XYZ9Z99")])[:1], ["XYZ9Z99"])
        self.assertEqual(placas([_caixa(10, 10, "PLACA:UAT-7CS0"), _caixa(10, 200, "PLACA DO VEÍCULO XYZ9Z99")])[0],
                         "UAT7C50")

    def test_placa_confere_tolera_o_ocr_mas_nao_aceita_outra_da_frota(self):
        from .leitura import campos, placa_confere
        itens = [_caixa(10, 10, "PLACA:T8Y-2E39 Número NF: 9097-1")]
        self.assertTrue(placa_confere(itens, "TBY2E59"))           # 1 caractere trocado (5 → 3)
        self.assertFalse(placa_confere(itens, "TBY2C32"))          # mesma frota, outra placa
        self.assertFalse(placa_confere(itens, ""))
        self.assertTrue(campos(itens, "9097", placa_apontada="TBY2E59")["placa_confere"])
        self.assertFalse(campos(itens, "9097")["placa_confere"])

    def test_medicao_do_comprovante_impresso_na_frente(self):
        from .leitura import campos
        form = [_caixa(10, 10, "CONTROLE DE RECEBIMENTO DE BIOMASSAS"), _caixa(10, 300, "Metragem Total:"),
                _caixa(10, 40, "Comprimento Carreta:")]
        # rótulo "Metragem" do comprovante e o valor na caixa ao lado
        r = campos(form + [_caixa(600, 500, "Metragem"), _caixa(720, 500, "113,62")], "1", unidade="M3", volume_nf=110.0)
        self.assertEqual((r["volume_m3"], r["confianca_volume"]), (113.62, "alta"))
        # o mesmo valor manuscrito e no comprovante (longe um do outro): alta
        r = campos(form + [_caixa(200, 300, "116,16"), _caixa(700, 900, "116.16")], "1", unidade="M3", volume_nf=110.0)
        self.assertEqual((r["volume_m3"], r["confianca_volume"]), (116.16, "alta"))
        # o volume da própria nota impresso não é medição
        r = campos(form + [_caixa(700, 900, "110.00")], "1", unidade="M3", volume_nf=110.0)
        self.assertIsNone(r["volume_m3"])
        # um único número com cara de metragem, longe do rótulo: média (confira)
        r = campos(form + [_caixa(700, 900, "118,49")], "1", unidade="M3", volume_nf=110.0)
        self.assertEqual((r["volume_m3"], r["confianca_volume"]), (118.49, "media"))


class FotoDePertoTests(TestCase):
    """22/11/2026: segunda foto da câmera guiada, só do número difícil."""

    def setUp(self):
        montar(**_retrato())
        u = usuario("alfa", Perfil.TRANSPORTADORA)
        u.perfil.transportadoras = [ALFA]
        u.perfil.save()
        self.client.force_login(u)

    def test_le_o_numero_do_campo_pela_faixa_da_nota(self):
        from PIL import Image
        from unittest import mock
        from . import leitura
        foto = Image.new("RGB", (800, 200), (230, 230, 230))
        # total manuscrito com o "(m³)" e o 1 virando ")"; o 12 do formulário fica fora da faixa
        lido = [_caixa(10, 10, "Metragem Total"), _caixa(300, 10, "(my)06,68"), _caixa(10, 60, "12,50")]
        with mock.patch.object(leitura, "ler_textos", return_value=lido):
            self.assertEqual(leitura.ler_campo(foto, "volume", 100.0)["volume_m3"], 106.68)
        with mock.patch.object(leitura, "ler_textos", return_value=[_caixa(10, 10, "Liquido 38.520 kg")]):
            self.assertEqual(leitura.ler_campo(foto, "peso")["peso_liquido_t"], 38.52)
        with mock.patch.object(leitura, "ler_textos", return_value=[_caixa(10, 10, "ilegível")]):
            self.assertIsNone(leitura.ler_campo(foto, "volume", 100.0)["volume_m3"])

    def test_endpoint_com_campo_usa_a_leitura_de_perto(self):
        from unittest import mock
        with mock.patch("descarga.leitura.ler_campo", return_value={"volume_m3": 117.18, "lido": []}) as lc, \
                mock.patch("descarga.leitura.ler_ticket") as lt:
            r = self.client.post("/descarga/carga/1/nf/9001/ler/", {"foto": _jpeg(), "campo": "volume"})
        self.assertEqual(r.json()["volume_m3"], 117.18)
        self.assertEqual(lc.call_args.args[1:], ("volume", 90.0))
        lt.assert_not_called()


class TransportadoraPorBpTests(TestCase):
    """Desde 08/12/2026 o usuário Transportadora é ligado ao parceiro do
    cadastro do desktop (BP); a carga traz o BP pelo vínculo nome do SGF →
    parceiro feito lá. Nome do SGF gravado antes continua valendo."""

    TRANSP = [{"bp": "800047", "nome": "FRIBON TRANSPORTES", "ativa": True},
              {"bp": "800099", "nome": "SAIU DO MERCADO", "ativa": False}]

    def setUp(self):
        cargas = [dict(_carga(1, ALFA), bp_transportadora="800047"),
                  dict(_carga(2, BETA), bp_transportadora=""),
                  dict(_carga(5, "ALFA COM OUTRO NOME"), bp_transportadora="800047")]
        gravar_retrato(dict(retrato(cargas=cargas), transportadoras=self.TRANSP))
        self.admin = usuario("admin", Perfil.ADMINISTRADOR, todas=True)
        self.client.force_login(self.admin)

    def test_opcoes_sao_as_transportadoras_ativas_do_cadastro(self):
        form = self.client.get("/acessos/novo/").context["form"]
        self.assertEqual(form.fields["transportadoras"].choices, [("800047", "FRIBON TRANSPORTES (800047)")])

    def test_usuario_pelo_bp_ve_as_cargas_de_todos_os_nomes_ligados(self):
        from .servicos import cargas_visiveis
        dados = {"username": "fribon", "nome": "Fribon", "papel": Perfil.TRANSPORTADORA,
                 "ativo": "on", "senha": "uma-senha-bem-forte-9", "transportadoras": ["800047"]}
        self.assertRedirects(self.client.post("/acessos/novo/", dados), "/acessos/")
        u = Perfil.objects.get(usuario__username="fribon").usuario
        self.assertEqual(sorted(cargas_visiveis(u).values_list("id_sgf", flat=True)), [1, 5])
        lista = self.client.get("/acessos/").content.decode()
        self.assertIn("FRIBON TRANSPORTES", lista)

    def test_nome_antigo_gravado_continua_valendo_e_aparece_para_desmarcar(self):
        from .servicos import cargas_visiveis
        u = usuario("beta", Perfil.TRANSPORTADORA)
        u.perfil.transportadoras = [BETA]
        u.perfil.save()
        self.assertEqual(list(cargas_visiveis(u).values_list("id_sgf", flat=True)), [2])
        form = self.client.get(f"/acessos/{u.pk}/").context["form"]
        self.assertIn((BETA, BETA), form.fields["transportadoras"].choices)

    def test_desktop_antigo_sem_lista_mantem_a_anterior(self):
        from operacao.models import Retrato
        gravar_retrato(retrato(cargas=[_carga(1, ALFA)]))
        self.assertEqual([t["bp"] for t in Retrato.atual().transportadoras], ["800047", "800099"])
        self.assertEqual(Carga.objects.get(id_sgf=1).bp_transportadora, "")
