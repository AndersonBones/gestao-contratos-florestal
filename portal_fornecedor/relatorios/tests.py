import base64
import gzip
import json
import shutil
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from contas.models import Convite, Perfil

from . import assinatura as conf
from . import servicos
from .models import Assinatura, Documento, Evento, Fornecedor

User = get_user_model()
TOKEN = "chave-de-teste-da-ponte"
_MEDIA = tempfile.mkdtemp(prefix="portal_teste_")


def pdf(texto="relatorio"):
    return (b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n% " + texto.encode() + b"\n%%EOF\n")


def assinado(original, cobre=True):
    """Imita o salvamento incremental: o original + um dicionário de assinatura."""
    n = len(original)
    inicio_conteudo = n + 40 if cobre else 10
    extra = (f"\n2 0 obj << /Type /Sig /ByteRange [0 {inicio_conteudo} {inicio_conteudo + 20} 30] "
             f"/Contents <{'00' * 8}> >> endobj\n%%EOF\n").encode()
    return original + extra + b" " * 60


def b64(dados):
    return base64.b64encode(dados).decode()


FORN = {"bp": "800100", "nome": "Fazenda Teste Ltda", "documento": "12.345.678/0001-90",
        "emails": ["contato@fazenda.test"]}


@override_settings(PONTE_TOKEN=TOKEN, MEDIA_ROOT=_MEDIA, RAIZES_ICP=_MEDIA + "/sem_raizes")
class Base(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_MEDIA, ignore_errors=True)

    def ponte(self, metodo, caminho, corpo=None, token=TOKEN):
        cab = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        if metodo == "GET":
            return self.client.get("/api/ponte/" + caminho, **cab)
        dados = gzip.compress(json.dumps(corpo).encode())
        return self.client.post("/api/ponte/" + caminho, data=dados, content_type="application/json",
                                HTTP_CONTENT_ENCODING="gzip", **cab)

    def publicar(self, conteudo=None, tipo="FATURAMENTO", exige=True, comp="2026-10", forn=FORN, recorte=""):
        r = self.ponte("POST", "publicar", {
            "fornecedor": forn, "competencia": comp, "recorte": recorte, "publicado_por": "anderson",
            "documentos": [{"tipo": tipo, "nome_arquivo": f"{tipo}.pdf", "exige_assinatura": exige,
                            "conteudo_b64": b64(conteudo or pdf())}]})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def usuario_fornecedor(self, bp="800100", email="joao@fazenda.test"):
        f = Fornecedor.objects.get(bp=bp)
        u = User.objects.create_user(email, email, "senha-forte-123")
        Perfil.objects.create(usuario=u, papel=Perfil.FORNECEDOR, fornecedor=f)
        return u

    def usuario_equipe(self):
        u = User.objects.create_user("equipe@fs.test", "equipe@fs.test", "senha-forte-123")
        Perfil.objects.create(usuario=u, papel=Perfil.EQUIPE)
        return u


class PonteTests(Base):
    def test_sem_chave_ou_chave_errada_e_401(self):
        self.assertEqual(self.ponte("GET", "situacao?depois_de=0", token="errada").status_code, 401)
        self.assertEqual(self.client.get("/api/ponte/situacao").status_code, 401)

    def test_publicar_cria_fornecedor_e_documento(self):
        r = self.publicar()
        f = Fornecedor.objects.get(bp="800100")
        self.assertEqual(f.documento, "12345678000190")          # só dígitos
        d = Documento.objects.get()
        self.assertEqual((d.versao, d.situacao, d.exige_assinatura), (1, "DISPONIVEL", True))
        self.assertTrue(r["documentos"][0]["novo"])
        self.assertFalse(r["tem_usuario"])
        self.assertEqual(d.eventos.first().tipo, Evento.PUBLICADO)

    def test_republicar_igual_nao_cria_versao_e_diferente_substitui(self):
        self.publicar(pdf("a"))
        r = self.publicar(pdf("a"))
        self.assertFalse(r["documentos"][0]["novo"])
        self.assertEqual(Documento.objects.count(), 1)
        r = self.publicar(pdf("b"))
        self.assertEqual(r["documentos"][0]["versao"], 2)
        self.assertEqual(r["documentos"][0]["substituiu"]["versao"], 1)
        v1, v2 = Documento.objects.order_by("versao")
        self.assertEqual(v1.situacao, Documento.SUBSTITUIDO)
        self.assertIsNotNone(v1.substituido_em)
        self.assertTrue(v2.ativo)

    def test_recorte_e_tipo_sao_documentos_distintos(self):
        self.publicar(recorte="FS Sorriso")
        self.publicar(recorte="FS Lucas do Rio Verde")
        self.publicar(tipo="FINANCEIRO", exige=False)
        self.assertEqual(Documento.objects.filter(substituido_em__isnull=True).count(), 3)

    def test_recusa_competencia_invalida_e_conteudo_que_nao_e_pdf(self):
        r = self.ponte("POST", "publicar", {"fornecedor": FORN, "competencia": "2026-13",
                                            "documentos": [{"tipo": "FATURAMENTO", "conteudo_b64": b64(pdf())}]})
        self.assertEqual(r.status_code, 400)
        r = self.ponte("POST", "publicar", {"fornecedor": FORN, "competencia": "2026-10",
                                            "documentos": [{"tipo": "FATURAMENTO", "conteudo_b64": b64(b"oi")}]})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Documento.objects.count(), 0)

    def test_situacao_entrega_o_que_mudou_depois_do_seq(self):
        self.publicar()
        lista = self.ponte("GET", "situacao?depois_de=0").json()["documentos"]
        self.assertEqual(len(lista), 1)
        seq = lista[0]["seq"]
        self.assertEqual(self.ponte("GET", f"situacao?depois_de={seq}").json()["documentos"], [])
        u = self.usuario_fornecedor()
        self.client.force_login(u)
        self.client.get(f"/relatorios/{lista[0]['id']}/pdf/")
        mudou = self.ponte("GET", f"situacao?depois_de={seq}").json()["documentos"]
        self.assertEqual([m["situacao"] for m in mudou], ["VISTO"])
        self.assertIsNotNone(mudou[0]["visto_em"])

    def test_convite_pela_ponte(self):
        from django.core import mail
        r = self.ponte("POST", "convite", {"fornecedor": FORN, "nome": "João", "email": "Joao@Fazenda.test"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("/contas/convite/", r.json()["url"])
        self.assertFalse(r.json()["enviado"])            # desktop antigo: sem "enviar", abre o Outlook
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Convite.objects.get().email, "joao@fazenda.test")

    def test_convite_pela_ponte_com_envio_manda_o_email(self):
        """01/12/2026: o desktop pede e o PORTAL manda o e-mail com o link."""
        from django.core import mail
        r = self.ponte("POST", "convite", {"fornecedor": FORN, "nome": "João", "email": "joao@fazenda.test",
                                           "enviar": True})
        self.assertTrue(r.json()["enviado"], r.content)
        (m,) = mail.outbox
        self.assertEqual(m.to, ["joao@fazenda.test"])
        self.assertIn(r.json()["url"], m.body)
        self.assertIsNotNone(Convite.objects.get().enviado_em)


class AcessoTests(Base):
    def setUp(self):
        self.doc_id = self.publicar()["documentos"][0]["id"]
        self.publicar(forn={**FORN, "bp": "800200", "nome": "Outro", "documento": "98765432000100"})
        self.outro_id = Documento.objects.get(fornecedor__bp="800200").pk
        self.u = self.usuario_fornecedor()

    def test_fornecedor_so_ve_os_proprios(self):
        self.client.force_login(self.u)
        self.assertEqual(self.client.get(f"/relatorios/{self.doc_id}/").status_code, 200)
        self.assertEqual(self.client.get(f"/relatorios/{self.outro_id}/").status_code, 404)
        self.assertEqual(self.client.get(f"/relatorios/{self.outro_id}/pdf/").status_code, 404)
        self.assertEqual(self.client.get("/relatorios/painel/").status_code, 403)
        r = self.client.get("/relatorios/")
        self.assertContains(r, "Recebimento e Faturamento")
        self.assertNotContains(r, "Outro")

    def test_abrir_marca_visto_so_para_o_fornecedor(self):
        eq = self.usuario_equipe()
        self.client.force_login(eq)
        self.client.get(f"/relatorios/{self.doc_id}/pdf/")
        self.assertEqual(Documento.objects.get(pk=self.doc_id).situacao, "DISPONIVEL")
        self.client.force_login(self.u)
        r = self.client.get(f"/relatorios/{self.doc_id}/pdf/")
        self.assertEqual(r["Content-Type"], "application/pdf")
        d = Documento.objects.get(pk=self.doc_id)
        self.assertEqual(d.situacao, "VISTO")
        self.assertFalse(d.concluido)                      # exige assinatura
        self.client.get(f"/relatorios/{self.doc_id}/pdf/?baixar=1")
        self.assertEqual(list(d.eventos.values_list("tipo", flat=True)), ["PUBLICADO", "VISTO", "BAIXADO"])

    def test_documento_sem_assinatura_fica_ciente_ao_abrir(self):
        fin = self.publicar(tipo="FINANCEIRO", exige=False)["documentos"][0]["id"]
        self.client.force_login(self.u)
        self.client.get(f"/relatorios/{fin}/pdf/")
        d = Documento.objects.get(pk=fin)
        self.assertTrue(d.concluido)
        self.assertEqual(d.pill, ("CIENTE", "Ciente"))

    def test_anonimo_vai_para_o_login(self):
        r = self.client.get(f"/relatorios/{self.doc_id}/pdf/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar/", r["Location"])

    def test_equipe_ve_painel(self):
        self.client.force_login(self.usuario_equipe())
        r = self.client.get("/relatorios/painel/?competencia=2026-10")
        self.assertContains(r, "Fazenda Teste Ltda")
        self.assertContains(r, "Outro")


class AssinaturaFluxoTests(Base):
    def setUp(self):
        self.original = pdf("outubro")
        self.doc = Documento.objects.get(pk=self.publicar(self.original)["documentos"][0]["id"])
        self.u = self.usuario_fornecedor()
        self.client.force_login(self.u)

    def enviar(self, dados, nome="assinado.pdf"):
        return self.client.post(f"/relatorios/{self.doc.pk}/assinar/",
                                {"pdf": SimpleUploadedFile(nome, dados, "application/pdf")}, follow=True)

    def test_pdf_sem_assinatura_e_recusado_e_documento_continua_aberto(self):
        r = self.enviar(self.original)
        self.assertContains(r, "Assinatura não aceita")
        self.assertEqual(Assinatura.objects.get().situacao, Assinatura.RECUSADA)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.situacao, "DISPONIVEL")

    def test_nao_pdf_e_recusado(self):
        self.enviar(b"nao sou pdf")
        self.assertEqual(Assinatura.objects.get().motivo, "O arquivo enviado não é um PDF.")

    def test_assinado_vai_para_analise_quando_nao_da_para_conferir(self):
        # Sem pyHanko (ou com assinatura falsa, que ele não lê) nunca é aceito sozinho.
        self.enviar(assinado(self.original))
        a = Assinatura.objects.get()
        self.assertEqual(a.situacao, Assinatura.EM_ANALISE)
        self.assertTrue(a.verificacao["publicado_e_o_inicio_do_enviado"])
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.situacao, "EM_ANALISE")
        # outra tentativa enquanto está em análise é barrada
        r = self.enviar(assinado(self.original))
        self.assertContains(r, "em análise")
        self.assertEqual(Assinatura.objects.count(), 1)

    def test_equipe_aprova_ou_reprova_a_analise(self):
        self.enviar(assinado(self.original))
        a = Assinatura.objects.get()
        eq = self.usuario_equipe()
        with self.assertRaises(servicos.Recusado):
            servicos.decidir_analise(a, False, eq, "")      # reprovar exige motivo
        servicos.decidir_analise(a, False, eq, "Assinou o PDF de setembro.")
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.situacao, "VISTO")
        self.enviar(assinado(self.original))
        a2 = Assinatura.objects.filter(situacao=Assinatura.EM_ANALISE).get()
        self.client.force_login(eq)
        self.client.post(f"/relatorios/analise/{a2.pk}/decidir/", {"decisao": "aprovar"})
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.situacao, "ASSINADO")
        self.assertIsNotNone(self.doc.concluido_em)
        ponte = self.ponte("GET", "situacao?depois_de=0").json()["documentos"][-1]
        self.assertEqual(ponte["assinatura"]["conferida_por"], "equipe@fs.test")

    def test_assinatura_valida_conclui_sozinha(self):
        valida = conf.Resultado(conf.VALIDA, signatario_nome="FAZENDA TESTE LTDA", cnpj="12345678000190")
        with mock.patch.object(conf, "conferir", return_value=valida):
            r = self.enviar(assinado(self.original))
        self.assertContains(r, "Assinatura conferida")
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.situacao, "ASSINADO")
        r = self.enviar(assinado(self.original))
        self.assertContains(r, "já está assinado")

    def test_versao_substituida_nao_aceita_assinatura(self):
        self.publicar(pdf("outubro corrigido"))
        r = self.enviar(assinado(self.original))
        self.assertContains(r, "substituído")

    def test_equipe_nao_assina(self):
        self.client.force_login(self.usuario_equipe())
        r = self.client.post(f"/relatorios/{self.doc.pk}/assinar/",
                             {"pdf": SimpleUploadedFile("a.pdf", assinado(self.original))})
        self.assertEqual(r.status_code, 403)

    def test_contestar_e_responder(self):
        r = self.client.post(f"/relatorios/{self.doc.pk}/contestar/", {"texto": "curto"}, follow=True)
        self.assertContains(r, "pelo menos uma frase")
        self.client.post(f"/relatorios/{self.doc.pk}/contestar/",
                         {"texto": "O romaneio 123 de 10/10 não é nosso."})
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.situacao, "CONTESTADO")
        c = self.doc.contestacoes.get()
        servicos.responder(c, self.usuario_equipe(), "Conferimos: é de vocês, ticket anexo ao romaneio.")
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.situacao, "VISTO")
        tipos = list(self.doc.eventos.values_list("tipo", flat=True))
        self.assertIn("CONTESTADO", tipos)
        self.assertIn("RESPONDIDO", tipos)


class ConferenciaTests(TestCase):
    """Partes da conferência que não dependem da biblioteca de criptografia."""

    def test_faixas_e_cobertura(self):
        orig = pdf()
        env = assinado(orig)
        (br,) = conf.faixas_assinadas(env)
        self.assertTrue(conf.cobre_publicado(br, len(orig), len(env)))
        (br2,) = conf.faixas_assinadas(assinado(orig, cobre=False))
        self.assertFalse(conf.cobre_publicado(br2, len(orig), len(env)))

    def test_conteudo_primitivo_desce_pela_tag_explicita(self):
        # [0] EXPLICIT { OCTET STRING "01011980" + CPF }  — comprimento 0x33 ("3" em ASCII!)
        valor = b"01011980" + b"12345678901" + b"0" * 32
        der = bytes([0xA0, len(valor) + 2, 0x04, len(valor)]) + valor
        self.assertEqual(conf.conteudo_primitivo(der), valor)

    def test_confere_titular(self):
        self.assertTrue(conf.confere_titular("12345678000190", "", "12345678000190"))
        self.assertTrue(conf.confere_titular("12345678000190", "", "12345678000271"))   # outra filial
        self.assertFalse(conf.confere_titular("12345678000190", "11122233344", ""))      # e-CPF em PJ
        self.assertTrue(conf.confere_titular("11122233344", "11122233344", ""))
        self.assertFalse(conf.confere_titular("", "11122233344", "12345678000190"))     # sem cadastro

    def test_recusas_sem_criptografia(self):
        orig = pdf()
        self.assertEqual(conf.conferir(orig, b"xx", "").situacao, conf.RECUSADA)
        self.assertEqual(conf.conferir(orig, orig, "").situacao, conf.RECUSADA)
        r = conf.conferir(orig, pdf("outro sem assinatura"), "")
        self.assertEqual(r.situacao, conf.RECUSADA)
        self.assertIn("não tem assinatura", r.motivo)

    def test_nunca_valida_sem_conferencia_criptografica(self):
        orig = pdf()
        r = conf.conferir(orig, assinado(orig), "12345678000190")
        self.assertEqual(r.situacao, conf.EM_ANALISE)

    def test_cripto_quebrada_recusa_e_regravado_vai_para_analise(self):
        orig = pdf()
        cert = object()
        base = {"cobre": True, "intacta": True, "valida": True, "confiavel": True, "cert": cert,
                "quando": None, "problema": "", "sem_raizes": False}
        ident = ("FAZENDA TESTE LTDA", "11122233344", "12345678000190", "AC Teste")
        with mock.patch.object(conf, "_pyhanko_disponivel", return_value=True), \
             mock.patch.object(conf, "identidade_icp", return_value=ident):
            with mock.patch.object(conf, "_validar_cripto", return_value=[{**base, "intacta": False}]):
                self.assertEqual(conf.conferir(orig, assinado(orig), "12345678000190").situacao, conf.RECUSADA)
            with mock.patch.object(conf, "_validar_cripto", return_value=[base]):
                self.assertEqual(conf.conferir(orig, assinado(orig), "12345678000190").situacao, conf.VALIDA)
                outro = assinado(pdf("regravado"))
                r = conf.conferir(orig, outro, "12345678000190")
                self.assertEqual(r.situacao, conf.EM_ANALISE)
                self.assertIn("não é cópia exata", r.motivo)
                r = conf.conferir(orig, assinado(orig), "99999999000199")
                self.assertEqual(r.situacao, conf.EM_ANALISE)
                self.assertIn("representante", r.motivo)
            with mock.patch.object(conf, "_validar_cripto", return_value=[{**base, "confiavel": False}]):
                self.assertEqual(conf.conferir(orig, assinado(orig), "12345678000190").situacao,
                                 conf.EM_ANALISE)
            with mock.patch.object(conf, "_validar_cripto", side_effect=ValueError("pdf estranho")):
                self.assertEqual(conf.conferir(orig, assinado(orig), "12345678000190").situacao,
                                 conf.EM_ANALISE)


def _cadeia_teste(cnpj="12345678000190", dias=30):
    """AC de teste + certificado do titular (CN "NOME:CNPJ", como na ICP-Brasil),
    com a chave — para o teste fazer o papel do navegador."""
    import datetime as dt
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    agora = dt.datetime.now(dt.timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_nome = x509.Name([x509.NameAttribute(NameOID.COUNTRY_NAME, "BR"),
                         x509.NameAttribute(NameOID.COMMON_NAME, "AC Teste Portal")])
    ca = (x509.CertificateBuilder().subject_name(ca_nome).issuer_name(ca_nome).public_key(ca_key.public_key())
          .serial_number(1).not_valid_before(agora - dt.timedelta(days=2))
          .not_valid_after(agora + dt.timedelta(days=60))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                       crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .sign(ca_key, hashes.SHA256()))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COUNTRY_NAME, "BR"),
                      x509.NameAttribute(NameOID.COMMON_NAME, f"FAZENDA TESTE LTDA:{cnpj}")])
    inicio = agora - dt.timedelta(days=1 if dias > 0 else 10)
    leaf = (x509.CertificateBuilder().subject_name(nome).issuer_name(ca_nome).public_key(key.public_key())
            .serial_number(2).not_valid_before(inicio)
            .not_valid_after(agora + dt.timedelta(days=dias))
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=True, key_encipherment=True,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                         crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .sign(ca_key, hashes.SHA256()))
    def der(c):
        return c.public_bytes(serialization.Encoding.DER)
    return key, der(leaf), der(ca), ca.public_bytes(serialization.Encoding.PEM)


def _pdf_reportlab():
    import io
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    c.drawString(72, 500, "Relatorio de Recebimento e Faturamento - teste")
    c.showPage()
    c.save()
    return buf.getvalue()


class AssinarNoPortalTests(Base):
    """29/11/2026: "Assinar aqui" com o certificado A1. O teste faz o papel do
    navegador: manda só o certificado, assina os atributos com a chave e
    devolve a assinatura. A chave nunca vai ao servidor."""

    def setUp(self):
        self.publicado = _pdf_reportlab()
        self.publicar(self.publicado)
        self.doc = Documento.objects.get()
        self.u = self.usuario_fornecedor()
        self.client.force_login(self.u)

    def _assinar(self, chave, certs, trocar_chave=None):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        r = self.client.post(f"/relatorios/{self.doc.pk}/assinar/preparar/",
                             json.dumps({"certificados": [b64(c) for c in certs]}), content_type="application/json")
        if r.status_code != 200:
            return r
        dados = r.json()
        atributos = base64.b64decode(dados["atributos"])
        assinatura = (trocar_chave or chave).sign(atributos, padding.PKCS1v15(), hashes.SHA256())
        return self.client.post(f"/relatorios/{self.doc.pk}/assinar/concluir/",
                                json.dumps({"token": dados["token"], "assinatura": b64(assinatura)}),
                                content_type="application/json")

    def test_assina_no_portal_e_fica_assinado_com_raiz_confiavel(self):
        chave, folha, ca, ca_pem = _cadeia_teste()
        raizes = tempfile.mkdtemp(prefix="raizes_teste_")
        with open(f"{raizes}/ac_teste.crt", "wb") as fh:
            fh.write(ca_pem)
        with self.settings(RAIZES_ICP=raizes):
            r = self._assinar(chave, [folha, ca])
        shutil.rmtree(raizes, ignore_errors=True)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["situacao"], Assinatura.VALIDA, r.json())
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.situacao, Documento.ASSINADO)
        a = Assinatura.objects.get()
        self.assertEqual((a.forma, a.signatario_cnpj, a.signatario_nome),
                         (Assinatura.PORTAL, "12345678000190", "FAZENDA TESTE LTDA"))
        with a.arquivo.open("rb") as fh:
            assinado_pdf = fh.read()
        self.assertTrue(assinado_pdf.startswith(self.publicado))    # o relatório intacto no começo
        self.assertTrue(a.nome_arquivo.endswith("_ASSINADO.pdf"))
        self.assertTrue(self.doc.eventos.filter(detalhe__startswith="Assinado no portal").exists())
        from .models import PreparoAssinatura
        self.assertFalse(PreparoAssinatura.objects.exists())         # o preparo é apagado no fim

    def test_sem_raizes_vai_para_analise(self):
        chave, folha, ca, _pem = _cadeia_teste()
        r = self._assinar(chave, [folha, ca])
        self.assertEqual(r.json()["situacao"], Assinatura.EM_ANALISE)
        self.assertIn("ICP-Brasil", r.json()["motivo"])

    def test_assinatura_de_outra_chave_e_recusada_sem_gravar(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        chave, folha, ca, _pem = _cadeia_teste()
        outra = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        r = self._assinar(chave, [folha, ca], trocar_chave=outra)
        self.assertEqual(r.status_code, 400)
        self.assertIn("não confere com o certificado", r.json()["detail"])
        self.assertFalse(Assinatura.objects.exists())

    def test_certificado_vencido_lixo_e_quem_nao_pode(self):
        chave, folha, ca, _pem = _cadeia_teste(dias=-1)
        r = self._assinar(chave, [folha, ca])
        self.assertEqual(r.status_code, 400)
        self.assertIn("venceu", r.json()["detail"])
        r = self.client.post(f"/relatorios/{self.doc.pk}/assinar/preparar/",
                             json.dumps({"certificados": ["bGl4bw=="]}), content_type="application/json")
        self.assertIn("não traz um certificado", r.json()["detail"])
        r = self.client.post(f"/relatorios/{self.doc.pk}/assinar/concluir/",
                             json.dumps({"token": "inventado", "assinatura": "AAAA"}), content_type="application/json")
        self.assertIn("expirou", r.json()["detail"])
        self.client.force_login(self.usuario_equipe())
        r = self.client.post(f"/relatorios/{self.doc.pk}/assinar/preparar/", "{}", content_type="application/json")
        self.assertEqual(r.status_code, 403)

    def test_pagina_mostra_os_dois_caminhos_e_a_ajuda(self):
        r = self.client.get(f"/relatorios/{self.doc.pk}/")
        for trecho in ('id="assinar-aqui"', 'Onde está meu certificado?', 'certmgr.msc',
                       'vendor/forge-1.3.1.min.js', 'Assinar no Adobe', 'id="zona-pdf"'):
            self.assertContains(r, trecho)
        self.client.force_login(self.usuario_equipe())                # a equipe não assina
        self.assertNotContains(self.client.get(f"/relatorios/{self.doc.pk}/"), 'id="assinar-aqui"')

    def test_documento_que_nao_pede_assinatura(self):
        self.publicar(_pdf_reportlab(), tipo="FINANCEIRO", exige=False)
        fin = Documento.objects.get(tipo="FINANCEIRO")
        chave, folha, ca, _pem = _cadeia_teste()
        r = self.client.post(f"/relatorios/{fin.pk}/assinar/preparar/",
                             json.dumps({"certificados": [b64(folha)]}), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("não pede assinatura", r.json()["detail"])
