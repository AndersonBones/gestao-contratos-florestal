from datetime import datetime, timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from acessos.models import Perfil
from operacao.models import Carga
from operacao.ponte import gravar_retrato
from operacao.testes_base import carga, montar, retrato, talhao, usuario

from .models import Apontamento, Notificacao
from .servicos import RegraApontamento, apontar, decidir

OUTRA = {"jur_id": 20, "numero_jur": "F0002", "fazenda": "OUTRA", "projeto_sgf": "", "totais": {},
         "talhoes": [talhao("049", saldo=500.0)]}


class RegrasApontamentoTests(TestCase):
    """Talhões do retrato padrão: 049 (saldo 500), 050 (saldo 50), 053
    (bloqueado). Cargas: 1 no 049, 2 no 050 e 3 no 053, de 100 m³ cada."""

    def setUp(self):
        montar(cargas=[carga(1, "049"), carga(2, "050"), carga(3, "053")])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        self.c1, self.c2, self.c3 = (Carga.objects.get(id_sgf=i) for i in (1, 2, 3))

    def test_mesmo_talhao_do_sgf_confirma_sem_notificar(self):
        a = apontar(self.op, self.c1, " 049 ")
        self.assertEqual((a.situacao, a.talhao_apontado, a.talhao_valido), ("CONFIRMADO", "049", "049"))
        self.assertFalse(Notificacao.objects.exists())
        with self.assertRaisesMessage(RegraApontamento, "já foi apontada"):
            apontar(self.op, self.c1, "049")

    def test_talhao_diferente_notifica_os_administradores_que_decidem(self):
        adm2 = usuario("adm2", Perfil.ADMINISTRADOR, todas=True)
        usuario("inativo", Perfil.ADMINISTRADOR, todas=True, ativo=False)
        with self.assertRaisesMessage(RegraApontamento, "motivo"):
            apontar(self.op, self.c2, "049")                      # sem observação
        a = apontar(self.op, self.c2, "049", "SGF errado, carregou no 049")
        self.assertEqual((a.situacao, a.motivo, a.talhao_sgf), ("PENDENTE", "TALHAO_DIFERENTE", "050"))
        self.assertEqual(a.talhao_valido, "050")                   # até decidir, vale o SGF
        self.assertEqual(sorted(Notificacao.objects.values_list("usuario__username", flat=True)),
                         ["adm", "adm2"])
        self.assertIn("talhão 049 (SGF: 050)", Notificacao.objects.first().titulo)
        with self.assertRaisesMessage(RegraApontamento, "não permite aprovar"):
            decidir(self.op, a, aprovar=True)
        a = decidir(adm2, a, aprovar=True)
        self.assertEqual((a.situacao, a.talhao_valido, a.decidido_por), ("APROVADO", "049", adm2))
        self.assertEqual(Notificacao.objects.filter(usuario=self.op).get().titulo,
                         "NF 5002: apontamento aprovado — vale o talhão 049")
        with self.assertRaisesMessage(RegraApontamento, "já foi decidido"):
            decidir(self.adm, a, aprovar=False, justificativa="x")

    def test_reprovar_exige_justificativa_e_mantem_o_sgf(self):
        gravar_retrato(retrato(cargas=[carga(1, "049", volume=40.0), carga(2, "050"), carga(3, "053")]))
        self.c1.refresh_from_db()
        a = apontar(self.op, self.c1, "050", "acho que foi no 050")      # 40 m³ cabem nos 50
        with self.assertRaisesMessage(RegraApontamento, "motivo da reprovação"):
            decidir(self.adm, a, aprovar=False)
        a = decidir(self.adm, a, aprovar=False, justificativa="Conferido: foi no 049")
        self.assertEqual((a.situacao, a.talhao_valido), ("REPROVADO", "049"))

    def test_bloqueio_e_saldo_do_talhao_escolhido(self):
        from .models import RegraAprovacao
        with self.assertRaisesMessage(RegraApontamento, "bloqueado"):
            apontar(self.op, self.c1, "053", "x")
        # Regra "Carga acima do saldo" desligada: recusa, como antes de 10/12/2026.
        RegraAprovacao.objects.create(codigo="ACIMA_SALDO", ativa=False)
        with self.assertRaisesMessage(RegraApontamento, "A carga (100,00 m³) não cabe no saldo do "
                                                        "talhão 050 até o bloqueio (50,00 m³)"):
            apontar(self.op, self.c1, "050", "x")
        with self.assertRaisesMessage(RegraApontamento, "não está no inventário"):
            apontar(self.op, self.c1, "999", "x")
        # O próprio talhão do SGF já bloqueado: não recusa (a carga existiu),
        # mas vai para o administrador ver o estouro.
        a = apontar(self.op, self.c3, "053")
        self.assertEqual((a.situacao, a.motivo), ("PENDENTE", "TALHAO_BLOQUEADO"))

    def test_operador_so_nas_suas_fazendas_e_administrador_em_todas(self):
        gravar_retrato(retrato(cargas=[carga(1, "049"), carga(9, "049", jur_id=20)], outras=[OUTRA]))
        c9 = Carga.objects.get(id_sgf=9)
        with self.assertRaisesMessage(RegraApontamento, "não está sob sua responsabilidade"):
            apontar(self.op, c9, "049")
        self.assertEqual(apontar(self.adm, c9, "049").situacao, "CONFIRMADO")

    def test_carga_que_saiu_do_sgf_nao_aceita(self):
        gravar_retrato(retrato(cargas=[carga(1, "049")]))
        self.c2.refresh_from_db()
        with self.assertRaisesMessage(RegraApontamento, "não está mais no SGF"):
            apontar(self.op, self.c2, "050")


class TelasApontamentoTests(TestCase):
    def setUp(self):
        montar(cargas=[carga(1, "049", nota="12584", placa="QWE1234"), carga(2, "050", volume=30.0)])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)

    def test_fluxo_completo_pelas_telas(self):
        self.client.force_login(self.op)
        r = self.client.get("/apontamento/?q=qwe1")
        self.assertEqual([c.id_sgf for c in r.context["cargas"]], [1])
        r = self.client.get("/apontamento/carga/2/")
        self.assertContains(r, "Talhão no SGF")
        f = _foto(Carga.objects.get(id_sgf=2), self.op)
        r = self.client.post("/apontamento/carga/2/", {"talhao": "049", "observacao": "foi no 049",
                                                       "foto_id": f.pk, "placa": "RTA7B23"}, follow=True)
        self.assertContains(r, "enviada para aprovação")
        self.assertEqual(Apontamento.objects.get().situacao, "PENDENTE")
        r = self.client.get("/apontamento/")
        self.assertEqual([c.id_sgf for c in r.context["cargas"]], [1])   # a apontada sai da lista

        self.client.force_login(self.adm)
        r = self.client.get("/apontamento/aprovacoes/")
        self.assertContains(r, "050 → 049")
        self.assertEqual((r.context["aprovacoes_pendentes"], r.context["notificacoes_nao_lidas"]), (1, 1))
        a = Apontamento.objects.get()
        r = self.client.post(f"/apontamento/aprovacoes/{a.pk}/decidir/", {"decisao": "aprovar"}, follow=True)
        self.assertContains(r, "Apontamento aprovado")
        a.refresh_from_db()
        self.assertEqual(a.situacao, "APROVADO")
        r = self.client.post("/apontamento/notificacoes/", follow=True)
        self.assertEqual(r.context["notificacoes_nao_lidas"], 0)

    def test_operador_so_ve_apontar_e_meus(self):
        self.client.force_login(self.op)
        for url in ("/apontamento/", "/apontamento/meus/", "/apontamento/notificacoes/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        for url in ("/operacao/", "/apontamento/aprovacoes/", "/acessos/"):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post("/apontamento/aprovacoes/1/decidir/", {"decisao": "aprovar"}).status_code, 403)
        menu = self.client.get("/apontamento/meus/").content.decode()
        self.assertIn("Meus apontamentos", menu)
        self.assertNotIn("Dashboard", menu)
        self.assertNotIn("Aprovações", menu)

    def test_um_item_no_menu_com_abas_a_apontar_e_apontados(self):
        """10/12/2026: "Apontamento" e "Apontamentos" no menu eram redundantes —
        agora é um item só, com as abas "A apontar" e "Apontados" na tela."""
        import re
        self.client.force_login(self.op)
        html = self.client.get("/apontamento/").content.decode()
        menu = html.split('id="menu-principal"')[1].split("</nav>")[0]
        self.assertEqual(len(re.findall(r'href="/apontamento/(?:meus/|equipe/)?"', menu)), 1)
        self.assertIn('<nav class="abas" aria-label="Apontamento">', html)
        self.assertIn('href="/apontamento/meus/"', html)               # operador: Apontados = os meus
        r = self.client.get("/apontamento/meus/")
        self.assertContains(r, 'aria-current="page">Apontados</a>')
        self.client.force_login(self.adm)
        html = self.client.get("/apontamento/").content.decode()
        self.assertIn('href="/apontamento/equipe/"', html)             # supervisão: os da equipe
        self.assertNotIn('href="/apontamento/meus/"', html)
        # Só com a supervisão (sem apontar): o item leva à equipe, sem abas.
        sup = usuario("sup", Perfil.OPERADOR, fazendas=[10], abas={"apontamentos": "LEITURA"})
        self.client.force_login(sup)
        r = self.client.get("/apontamento/equipe/")
        self.assertNotContains(r, 'class="abas"')
        self.assertRegex(r.content.decode(), r'href="/apontamento/equipe/"\s+class="ativo"')

    def test_busca_enquanto_digita(self):
        """A tela tem o bloco que o busca_cargas.js troca, e a mesma URL com
        ?q= devolve só as cargas filtradas dentro dele."""
        self.client.force_login(self.op)
        r = self.client.get("/apontamento/")
        self.assertContains(r, 'id="resultado-cargas"')
        self.assertContains(r, 'id="busca-cargas"')
        self.assertContains(r, "busca_cargas.js")
        r = self.client.get("/apontamento/", {"q": "12584"}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual([c.id_sgf for c in r.context["cargas"]], [1])
        html = r.content.decode()
        bloco = html[html.index('id="resultado-cargas"'):]
        self.assertIn("NF 12584", bloco)
        self.assertIn("1 carga(s) a apontar", bloco)

    def test_lista_separada_por_destino_com_filtro(self):
        """12/12/2026: as cargas a apontar ficam separadas por destino (cliente
        da nota), não misturadas numa lista só; dá para ver um destino só."""
        c3 = carga(3, "049", nota="7003", volume=40.0)
        c3["notas"][0]["cliente"] = "BUNGE ALIMENTOS"
        gravar_retrato(retrato(cargas=[carga(1, "049", nota="12584"), carga(2, "050", volume=30.0), c3]))
        self.client.force_login(self.op)
        r = self.client.get("/apontamento/")
        self.assertEqual([(g["destino"], [c.id_sgf for c in g["cargas"]], g["m3"]) for g in r.context["grupos"]],
                         [("BUNGE ALIMENTOS", [3], 40.0), ("FS INDUSTRIA", [2, 1], 130.0)])
        html = r.content.decode()
        self.assertIn("3 carga(s) a apontar · 2 destinos", html)
        self.assertIn('<option value="FS INDUSTRIA" >FS INDUSTRIA (2)</option>', html)
        self.assertLess(html.index("BUNGE ALIMENTOS <span"), html.index("FS INDUSTRIA <span"))
        r = self.client.get("/apontamento/", {"destino": "BUNGE ALIMENTOS"})
        self.assertEqual([c.id_sgf for c in r.context["cargas"]], [3])
        self.assertContains(r, '<option value="BUNGE ALIMENTOS" selected>')
        # destino que não existe mais: mostra todos
        r = self.client.get("/apontamento/", {"destino": "OUTRO"})
        self.assertEqual(len(r.context["cargas"]), 3)

    def test_erro_de_regra_volta_para_a_tela_com_mensagem(self):
        self.client.force_login(self.op)
        f = _foto(Carga.objects.get(id_sgf=1), self.op)
        r = self.client.post("/apontamento/carga/1/", {"talhao": "053", "observacao": "x",
                                                       "foto_id": f.pk, "placa": "RTA7B23"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "bloqueado para apontamento")
        self.assertFalse(Apontamento.objects.exists())


class ListasDeApontamentoTests(TestCase):
    """Meus apontamentos e histórico: filtro por dia e situação, paginação
    de 30; o histórico do operador é o das suas fazendas (de todos os
    operadores)."""

    def setUp(self):
        gravar_retrato(retrato(cargas=[carga(i, "049", volume=1.0) for i in range(1, 41)]
                               + [carga(99, "049", jur_id=20)], outras=[OUTRA]))
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.op2 = usuario("op2", Perfil.OPERADOR, fazendas=[10, 20])
        fuso = timezone.get_current_timezone()
        ontem = timezone.make_aware(datetime(2026, 11, 13, 9), fuso)
        hoje = timezone.make_aware(datetime(2026, 11, 14, 9), fuso)
        for i in range(1, 36):                                   # 35 do op: 5 ontem, 30 hoje
            a = apontar(self.op, Carga.objects.get(id_sgf=i), "049")
            Apontamento.objects.filter(pk=a.pk).update(apontado_em=ontem if i <= 5 else hoje + timedelta(minutes=i))
        for i in (36, 37):                                       # 2 do op2 na fazenda do op
            apontar(self.op2, Carga.objects.get(id_sgf=i), "049")
        apontar(self.op2, Carga.objects.get(id_sgf=99), "049")   # fazenda que o op não vê

    def test_meus_com_filtro_por_dia_e_paginas(self):
        self.client.force_login(self.op)
        r = self.client.get("/apontamento/meus/")
        self.assertEqual((r.context["pagina"].paginator.count, r.context["pagina"].paginator.num_pages), (35, 2))
        r = self.client.get("/apontamento/meus/?dia=2026-11-13")
        self.assertEqual(r.context["pagina"].paginator.count, 5)
        self.assertContains(r, "5 apontamento(s) em 13/11/2026")
        r = self.client.get("/apontamento/meus/?dia=2026-11-14")
        self.assertEqual(r.context["pagina"].paginator.num_pages, 1)
        self.assertEqual(r.context["pagina"].paginator.count, 30)
        # A paginação leva o filtro junto.
        r = self.client.get("/apontamento/meus/?situacao=CONFIRMADO")
        self.assertContains(r, "situacao=CONFIRMADO&pagina=2")
        r = self.client.get("/apontamento/meus/?situacao=CONFIRMADO&pagina=2")
        self.assertEqual(len(r.context["pagina"].object_list), 5)
        r = self.client.get("/apontamento/meus/?dia=ontem")
        self.assertEqual(r.context["pagina"].paginator.count, 35)   # dia inválido: ignora
        self.assertContains(r, "Dia inválido")

    def test_meus_so_tem_os_do_proprio_usuario_e_historico_saiu(self):
        self.client.force_login(self.op2)
        self.assertEqual(self.client.get("/apontamento/meus/").context["pagina"].paginator.count, 3)
        self.assertEqual(self.client.get("/apontamento/historico/").status_code, 404)

    def test_supervisor_ve_os_apontamentos_da_equipe(self):
        # 29/11/2026: o supervisor (administrador) vê os apontamentos de todos,
        # por operador, período e talhão — no lugar de "Meus apontamentos".
        adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        self.client.force_login(adm)
        r = self.client.get("/apontamento/equipe/")
        self.assertEqual(r.context["pagina"].paginator.count, 38)
        self.assertEqual([(x["nome"], x["total"]) for x in r.context["resumo"]], [("Op", 35), ("Op2", 3)])
        self.assertEqual(r.context["total"]["total"], 38)
        menu = r.content.decode()
        self.assertIn('href="/apontamento/equipe/"', menu)
        self.assertNotIn("Meus apontamentos", menu)
        r = self.client.get(f"/apontamento/equipe/?operador={self.op2.pk}")
        self.assertEqual(r.context["pagina"].paginator.count, 3)
        r = self.client.get("/apontamento/equipe/?de=2026-11-13&ate=2026-11-13")
        self.assertEqual(r.context["pagina"].paginator.count, 5)
        r = self.client.get("/apontamento/equipe/?de=2026-11-14&ate=2026-11-13")   # invertido: troca
        self.assertEqual(r.context["filtros"], {"de": "2026-11-13", "ate": "2026-11-14"})
        self.assertEqual(self.client.get("/apontamento/equipe/?talhao=050").context["pagina"].paginator.count, 0)
        self.assertEqual(self.client.get("/apontamento/equipe/?talhao=049").context["pagina"].paginator.count, 38)
        self.assertEqual(self.client.get("/apontamento/equipe/?fazenda=20").context["pagina"].paginator.count, 1)
        # A paginação leva os filtros junto.
        r = self.client.get(f"/apontamento/equipe/?operador={self.op.pk}&talhao=049")
        self.assertContains(r, f"operador={self.op.pk}&talhao=049&pagina=2")
        self.assertEqual(self.client.get("/apontamento/equipe/?de=ontem").status_code, 200)

    def test_operador_supervisor_so_ve_as_suas_fazendas_e_quem_nao_tem_a_aba_nao_entra(self):
        sup = usuario("sup", Perfil.OPERADOR, fazendas=[10], abas={"apontamentos": "LEITURA"})
        self.client.force_login(sup)
        r = self.client.get("/apontamento/equipe/")
        self.assertEqual(r.context["pagina"].paginator.count, 37)   # o da fazenda 20 fica de fora
        self.client.force_login(self.op)                            # operador comum: só os dele
        self.assertEqual(self.client.get("/apontamento/equipe/").status_code, 403)
        self.assertContains(self.client.get("/apontamento/meus/"), "Meus apontamentos")


class NotificacaoTalhoesTests(TestCase):
    """A notificação mostra o talhão do SGF e o apontado em destaque, com a
    data de emissão da NF, e ganha "vale"/"recusado" depois da decisão."""

    def setUp(self):
        montar(cargas=[carga(1, "049", volume=40.0, nota="12584")])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10], abas={"apontar": "ESCRITA"})
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)

    def test_aprovador_e_operador_veem_os_dois_talhoes_e_a_emissao(self):
        a = apontar(self.op, Carga.objects.get(id_sgf=1), "050", "carregou no 050")
        n = Notificacao.objects.get(usuario=self.adm)
        self.assertEqual(n.apontamento, a)
        self.client.force_login(self.adm)
        r = self.client.get("/apontamento/notificacoes/")
        html = r.content.decode()
        self.assertIn("Talhão diferente do SGF", html)
        self.assertIn("Emissão <b>10/11/2026</b>", html)
        self.assertRegex(html, r'talhao-caixa sgf\s*"[^>]*>\s*<div class="rot">Talhão SGF</div>\s*<div class="cod">049')
        self.assertRegex(html, r'talhao-caixa apontado diferente[^>]*>\s*<div class="rot">Talhão apontado</div>\s*<div class="cod">050')
        self.assertNotIn(">vale<", html)                          # pendente: nenhum vale ainda

        decidir(self.adm, a, aprovar=False, justificativa="foi no 049")
        self.client.force_login(self.op)
        html = self.client.get("/apontamento/notificacoes/").content.decode()
        self.assertIn("Apontamento reprovado", html)
        self.assertIn("talhao-caixa sgf vale", html)
        self.assertIn(">recusado<", html)
        self.assertEqual(Carga.objects.get(id_sgf=1).data_nf.isoformat(), "2026-11-10")


def _chave(nota, aamm="2611", serie=1, cnpj="12345678000195", modelo="55"):
    """Chave de acesso válida (com o dígito verificador certo)."""
    from .chave_nfe import digito_verificador
    base = f"51{aamm}{cnpj}{modelo}{serie:03d}{int(nota):09d}1{12345678:08d}"
    return base + str(digito_verificador(base))


class LeitorChaveNFeTests(TestCase):
    """Código de barras do DANFE: valida a chave e leva direto à carga."""

    def setUp(self):
        # Cargas 1 e 2 com notas de novembro; a 3 tem o mesmo número da 1, mas
        # é de outra filial e outro mês; a 9 é de uma fazenda que o op não tem.
        c1 = carga(1, "049", nota="12584")
        c3 = carga(3, "050", nota="12584")
        c3["notas"][0]["data_nf"] = "2026-08-02"
        montar(cargas=[c1, carga(2, "050", nota="12585"), c3, carga(9, "049", jur_id=20, nota="777")],
               outras=[OUTRA])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.client.force_login(self.op)

    def test_valida_a_chave(self):
        from .chave_nfe import ChaveInvalida, ler_chave
        ch = ler_chave(" NFe" + _chave("12584") + " ")
        self.assertEqual((ch.nota, ch.serie, ch.mes_ano, ch.cnpj, ch.uf), ("12584", 1, "11/2026", "12345678000195", "51"))
        errada = _chave("12584")[:-1] + str((int(_chave("12584")[-1]) + 1) % 10)
        for texto, trecho in ((errada, "dígito verificador"), ("123", "44 dígitos"),
                              (_chave("1", modelo="65"), "modelo 65"), (_chave("1", aamm="2613"), "mês")):
            with self.assertRaisesMessage(ChaveInvalida, trecho):
                ler_chave(texto)

    def test_uma_carga_abre_o_apontamento_e_o_mes_desempata(self):
        r = self.client.get("/apontamento/chave/", {"chave": _chave("12584")})
        self.assertRedirects(r, "/apontamento/carga/1/")          # a de novembro, não a de agosto
        r = self.client.get("/apontamento/chave/", {"chave": _chave("12584", aamm="2608")})
        self.assertRedirects(r, "/apontamento/carga/3/")

    def test_ja_apontada_nao_encontrada_e_invalida(self):
        apontar(self.op, Carga.objects.get(id_sgf=2), "050")
        r = self.client.get("/apontamento/chave/", {"chave": _chave("12585")}, follow=True)
        self.assertContains(r, "NF 12585 já foi apontada no talhão 050 (confirmado)")
        r = self.client.get("/apontamento/chave/", {"chave": _chave("777")}, follow=True)   # fazenda de outro
        self.assertContains(r, "não está nas cargas do SGF das suas fazendas")
        r = self.client.get("/apontamento/chave/", {"chave": "1234"}, follow=True)
        self.assertContains(r, "44 dígitos")

    def test_mesmo_numero_e_mes_em_duas_cargas_lista_para_escolher(self):
        from operacao.ponte import gravar_retrato
        gravar_retrato(retrato(cargas=[carga(1, "049", nota="12584"), carga(4, "050", nota="12584")]))
        r = self.client.get("/apontamento/chave/", {"chave": _chave("12584")})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(sorted(c.id_sgf for c in r.context["cargas"]), [1, 4])
        self.assertContains(r, "2 cargas com esse número")

    def test_tela_tem_o_leitor(self):
        r = self.client.get("/apontamento/")
        self.assertContains(r, 'id="form-chave"')
        self.assertContains(r, "vendor/zxing-library-0.21.3.min.js")
        self.assertContains(r, "leitor_nfe.js")



class SoNotasDisponiveisTests(TestCase):
    """Só aparece (e só se aponta) carga com a nota em aberto e ainda não
    apontada: nota entregue ou carga sem nota fica de fora."""

    def setUp(self):
        aberta = carga(1, "049", volume=30.0, nota="500")
        entregue = carga(2, "049", volume=30.0, nota="501")
        entregue["notas"][0]["status"] = "ENTREGUE"
        complementar = carga(3, "049", volume=30.0, nota="502")
        complementar["notas"][0]["status"] = "COMPLEMENTAR"
        sem_nf = carga(4, "049", volume=30.0, nota="503")
        sem_nf["notas"] = [{"nota": "503", "data_nf": None, "tipo": None, "cliente": "", "volume_m3": None,
                            "status": None}]
        montar(cargas=[aberta, entregue, complementar, sem_nf, carga(5, "050", volume=30.0, nota="504")])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.client.force_login(self.op)

    def test_lista_so_tem_as_disponiveis(self):
        self.assertEqual(dict(Carga.objects.values_list("id_sgf", "em_aberto")),
                         {1: True, 2: False, 3: False, 4: False, 5: True})
        apontar(self.op, Carga.objects.get(id_sgf=5), "050")                  # utilizada: sai também
        r = self.client.get("/apontamento/")
        self.assertEqual([c.id_sgf for c in r.context["cargas"]], [1])
        self.assertContains(r, "1 carga(s) a apontar")
        r = self.client.get("/apontamento/", {"q": "501"})                    # nem buscando
        self.assertEqual(list(r.context["cargas"]), [])

    def test_entregue_nao_aponta_nem_pelo_endereco_nem_pelo_leitor(self):
        with self.assertRaisesMessage(RegraApontamento, "não está disponível para apontamento"):
            apontar(self.op, Carga.objects.get(id_sgf=2), "049")
        r = self.client.get("/apontamento/carga/2/", follow=True)
        self.assertContains(r, "NF 501 não está disponível para apontamento")
        r = self.client.get("/apontamento/chave/", {"chave": _chave("501")}, follow=True)
        self.assertContains(r, "NF 501 não está disponível para apontamento: já foi entregue")
        self.assertRedirects(self.client.get("/apontamento/chave/", {"chave": _chave("500")}),
                             "/apontamento/carga/1/")

    def test_nota_que_chega_na_fs_sai_da_lista_no_retrato_seguinte(self):
        from operacao.ponte import gravar_retrato
        c = carga(1, "049", volume=30.0, nota="500")
        c["notas"][0]["status"] = "ENTREGUE"
        gravar_retrato(retrato(cargas=[c]))
        self.assertFalse(Carga.objects.get(id_sgf=1).em_aberto)
        self.assertEqual(list(self.client.get("/apontamento/").context["cargas"]), [])


import tempfile as _tempfile

_MIDIA = _tempfile.mkdtemp(prefix="online_media_teste_")


def _jpeg(largura=640, altura=360, cor=(90, 110, 120)):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (largura, altura), cor).save(buf, "JPEG")
    buf.seek(0)
    buf.name = "placa.jpg"
    return buf


@override_settings(MEDIA_ROOT=_MIDIA)
def _foto(carga, usuario, placa_lida="RTA7B23"):
    """FotoPlaca pronta (sem passar pelo OCR) para os testes de tela."""
    from django.core.files.base import ContentFile
    from django.utils import timezone
    from .models import FotoPlaca
    f = FotoPlaca(carga=carga, usuario=usuario, placa_lida=placa_lida, latitude=-13.1, longitude=-55.6,
                  precisao_m=5, recebida_em=timezone.now())
    f.arquivo.save("placa.jpg", ContentFile(_jpeg().read()), save=False)
    f.save()
    return f


class PlacaValidadorTests(TestCase):
    def test_formatos_antigo_e_mercosul(self):
        from .placa import formatar_placa, normalizar_placa
        # Digitada: só os dois formatos, sem "consertar".
        casos = {"RTA7B23": "RTA7B23", "rta-7b23": "RTA7B23", "ABC1234": "ABC1234", "abc-1234": "ABC1234",
                 "RTA7823": "RTA7823", "R7A7B23": None, "ABCD123": None, "AB1234": None, "1234567": None,
                 "": None}
        for entrada, esperado in casos.items():
            self.assertEqual(normalizar_placa(entrada), esperado, entrada)
        # Lida pela foto: corrige as trocas do OCR pela posição.
        ocr = {"R7A7B23": "RTA7B23",            # 7 na 2ª posição é letra (T)
               "RTA7BZ3": "RTA7B23",            # Z no fim é número (2)
               "0BC1234": "OBC1234", "AB1234": None}
        for entrada, esperado in ocr.items():
            self.assertEqual(normalizar_placa(entrada, corrigir_ocr=True), esperado, entrada)
        self.assertEqual((formatar_placa("ABC1234"), formatar_placa("RTA7B23")), ("ABC-1234", "RTA7B23"))


@override_settings(MEDIA_ROOT=_MIDIA)
class FotoPlacaTests(TestCase):
    """Foto da placa: a localização e a data/hora ficam NA foto (EXIF e
    faixa), a placa lida preenche o campo, e o apontamento exige a foto."""

    def setUp(self):
        montar(cargas=[carga(1, "049", nota="12584"), carga(2, "050", volume=30.0, nota="12585"),
                       carga(9, "049", jur_id=20, nota="777")], outras=[OUTRA])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.client.force_login(self.op)

    def _enviar(self, id_sgf=1, **extra):
        from unittest import mock
        dados = {"foto": _jpeg(), "latitude": "-13.123456", "longitude": "-55.654321", "precisao": "8.4",
                 "tirada_em": "1763213412000", "flash": "1", **extra}
        with mock.patch("apontamento.placa.ler_placa_e_caixa", return_value=("RTA7B23", 0.97, (300, 200, 360, 220))):
            return self.client.post(f"/apontamento/carga/{id_sgf}/foto-placa/", dados)

    def test_foto_leva_gps_e_data_hora_e_preenche_a_placa(self):
        from .models import FotoPlaca
        from .placa import ler_exif_carimbo
        r = self._enviar()
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        self.assertEqual((d["placa"], d["confianca"]), ("RTA7B23", 0.97))
        f = FotoPlaca.objects.get(pk=d["id"])
        self.assertEqual((f.placa_lida, f.flash, f.usuario, f.carga.id_sgf), ("RTA7B23", True, self.op, 1))
        self.assertIsNotNone(f.tirada_em)
        jpeg = self.client.get(d["url"])
        self.assertEqual(jpeg["Content-Type"], "image/jpeg")
        lat, lon, quando = ler_exif_carimbo(b"".join(jpeg.streaming_content))
        self.assertAlmostEqual(lat, -13.123456, places=5)
        self.assertAlmostEqual(lon, -55.654321, places=5)
        self.assertEqual(quando, f.recebida_em.astimezone(__import__("zoneinfo").ZoneInfo("America/Cuiaba"))
                         .strftime("%Y:%m:%d %H:%M:%S"))              # hora do servidor, não do celular
        self.assertIn("google.com/maps?q=-13.123456,-55.654321", f.link_mapa)

    def test_sem_localizacao_le_a_placa_do_mesmo_jeito_e_foto_de_outra_fazenda_nao_abre(self):
        """20/11/2026: a localização é registro, não condição para ler a placa."""
        from .models import FotoPlaca
        from .placa import ler_exif_carimbo
        r = self._enviar(latitude="", longitude="", precisao="")
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        self.assertEqual((d["placa"], d["sem_localizacao"]), ("RTA7B23", True))
        f = FotoPlaca.objects.get(pk=d["id"])
        self.assertEqual((f.latitude, f.longitude, f.tem_localizacao, f.link_mapa), (None, None, False, ""))
        lat_lon_quando = ler_exif_carimbo(b"".join(self.client.get(d["url"]).streaming_content))
        self.assertEqual(lat_lon_quando[:2], (None, None))                    # sem bloco GPS no EXIF
        self.assertEqual(self._enviar(id_sgf=9).status_code, 404)           # fazenda de outro
        d = self._enviar().json()
        self.client.force_login(usuario("outro", Perfil.OPERADOR, fazendas=[20]))
        self.assertEqual(self.client.get(d["url"]).status_code, 404)

    def test_apontar_exige_foto_e_placa_valida_e_guarda_a_correcao(self):
        from .models import Apontamento, FotoPlaca
        r = self.client.post("/apontamento/carga/1/", {"talhao": "049", "placa": "RTA7B23"})
        self.assertContains(r, "Tire a foto da placa")
        d = self._enviar().json()
        r = self.client.post("/apontamento/carga/1/", {"talhao": "049", "placa": "XX12", "foto_id": d["id"]})
        self.assertContains(r, "Placa XX12 inválida")
        # A foto de uma carga não serve para outra.
        r = self.client.post("/apontamento/carga/2/", {"talhao": "050", "placa": "RTA7B23", "foto_id": d["id"]})
        self.assertContains(r, "Tire a foto da placa")
        # Operador corrigiu a leitura (RTA7B23 → RTA7B28).
        r = self.client.post("/apontamento/carga/1/", {"talhao": "049", "placa": "rta-7b28", "foto_id": d["id"]},
                             follow=True)
        self.assertContains(r, "confirmada no talhão 049")
        a = Apontamento.objects.get()
        self.assertEqual((a.placa, a.placa_lida, a.placa_corrigida), ("RTA7B28", "RTA7B23", True))
        self.assertEqual(FotoPlaca.objects.get(pk=d["id"]).apontamento, a)
        # A mesma foto não serve para outro apontamento.
        self.assertEqual(self._enviar(id_sgf=1).status_code, 400)            # carga já apontada

    def test_tela_tem_a_camera_e_o_validador(self):
        r = self.client.get("/apontamento/carga/1/")
        self.assertContains(r, 'id="bloco-foto"')
        self.assertContains(r, "foto_placa.js")
        self.assertContains(r, 'pattern="[A-Za-z]{3}-?[0-9][A-Za-z0-9][0-9]{2}"')


class CarregamentoHistoricoTests(TestCase):
    """Carga com a nota entregue e sem apontamento conta como apontada no DIA
    DE EMISSÃO da nota (origem histórica, 12/12/2026), sozinha a cada retrato,
    sem contar como conferida no campo. Os históricos antigos (gravados na
    data da entrega) passam para o dia de emissão pelo comando ou pelo
    retrato seguinte."""

    def setUp(self):
        from operacao.ponte import gravar_retrato

        def com(i, status, entrega=None, data_nf="2026-08-01"):
            c = carga(i, "049", volume=30.0)
            c["notas"][0].update(status=status, data_nf=data_nf, data_entrega=entrega)
            return c
        self.com = com
        # A carga 5 foi apontada no campo antes de ser entregue: fica como está.
        cs = [com(1, "ENTREGUE", "2026-08-03"), com(2, "COMPLEMENTAR", "2026-08-05"), com(3, "EM_ABERTO"),
              com(4, "ENTREGUE", None, "2026-07-20"), com(5, "EM_ABERTO")]
        montar(cargas=cs)
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        apontar(self.op, Carga.objects.get(id_sgf=5), "049")
        cs[4] = com(5, "ENTREGUE", "2026-08-09")
        gravar_retrato(retrato(cargas=cs))

    def test_entregue_vira_apontada_no_dia_de_emissao(self):
        import io
        from django.core.management import call_command
        from django.utils import timezone
        h = {a.carga.id_sgf: a for a in Apontamento.objects.filter(origem="HISTORICO")}
        self.assertEqual(sorted(h), [1, 2, 4])                            # 3 em aberto, 5 apontada no campo
        dias = {k: timezone.localtime(a.apontado_em).date().isoformat() for k, a in h.items()}
        self.assertEqual(dias, {1: "2026-08-01", 2: "2026-08-01", 4: "2026-07-20"})   # emissão, não entrega
        a = h[1]
        self.assertEqual((a.situacao, a.talhao_apontado, a.operador.is_active, a.para_ponte()["origem"]),
                         ("CONFIRMADO", "049", False, "HISTORICO"))
        self.assertIn("dia de emissão da NF (01/08/2026)", a.observacao)
        self.assertEqual(Apontamento.objects.get(carga__id_sgf=5).origem, "CAMPO")
        self.assertFalse(Notificacao.objects.exists())
        # Histórico antigo (gravado na data da entrega) passa para o dia de
        # emissão e volta para o desktop (seq novo).
        Apontamento.objects.filter(pk=a.pk).update(apontado_em=a.apontado_em + timezone.timedelta(days=2))
        seq = Apontamento.objects.get(pk=a.pk).seq
        saida = io.StringIO()
        call_command("registrar_carregamento_historico", "--simular", stdout=saida)
        self.assertIn("0 carga(s)", saida.getvalue())
        self.assertIn("1 registro(s) histórico(s) mudarão", saida.getvalue())
        call_command("registrar_carregamento_historico", stdout=io.StringIO())
        a.refresh_from_db()
        self.assertEqual((timezone.localtime(a.apontado_em).date().isoformat(), a.seq > seq), ("2026-08-01", True))
        call_command("registrar_carregamento_historico", stdout=io.StringIO())   # de novo: não duplica
        self.assertEqual(Apontamento.objects.filter(origem="HISTORICO").count(), 3)
        # A carga 3 chega: o retrato seguinte registra sozinho.
        from operacao.ponte import gravar_retrato
        cs = [self.com(1, "ENTREGUE", "2026-08-03"), self.com(2, "COMPLEMENTAR", "2026-08-05"),
              self.com(3, "ENTREGUE", "2026-08-20", "2026-08-15"), self.com(4, "ENTREGUE", None, "2026-07-20"),
              self.com(5, "ENTREGUE", "2026-08-09")]
        r = gravar_retrato(retrato(cargas=cs))
        self.assertEqual((r["historico_novas"], r["historico_ajustadas"]), (1, 0))
        a3 = Apontamento.objects.get(carga__id_sgf=3)
        self.assertEqual((a3.origem, timezone.localtime(a3.apontado_em).date().isoformat()), ("HISTORICO", "2026-08-15"))
        # Carregamento conta; conferência no campo, não.
        self.client.force_login(usuario("adm", Perfil.ADMINISTRADOR, todas=True))
        r = self.client.get("/operacao/carregamento/", {"mes": "2026-08"})
        self.assertEqual((r.context["total"]["cargas"], r.context["total"]["entregues"]), (3, 3))
        r = self.client.get("/operacao/")
        self.assertEqual((r.context["t"]["apont"]["conferidas"], r.context["t"]["apont"]["total"]), (1, 5))

class LeitorChaveComChaveNoRetratoTests(TestCase):
    """
    18/11/2026: com a chave de acesso na ZSD033N (vem no retrato), o leitor do
    DANFE casa a nota pela chave inteira e confere o CNPJ do emitente.
    """
    FS_A, FS_B = "11111111000191", "22222222000172"

    def setUp(self):
        c1 = carga(1, "049", nota="12584")
        c1["notas"][0]["chave"] = _chave("12584", cnpj=self.FS_A)
        c4 = carga(4, "050", nota="12584")              # mesmo nº e mês, outra filial
        c4["notas"][0]["chave"] = _chave("12584", cnpj=self.FS_B)
        montar(cargas=[c1, c4])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.client.force_login(self.op)

    def test_a_chave_escolhe_a_carga_certa_entre_notas_de_mesmo_numero(self):
        self.assertRedirects(self.client.get("/apontamento/chave/", {"chave": _chave("12584", cnpj=self.FS_A)}),
                             "/apontamento/carga/1/")
        self.assertRedirects(self.client.get("/apontamento/chave/", {"chave": _chave("12584", cnpj=self.FS_B)}),
                             "/apontamento/carga/4/")

    def test_emitente_que_nao_e_da_fs_florestal(self):
        r = self.client.get("/apontamento/chave/", {"chave": _chave("12584", cnpj="12345678000195")},
                            follow=True)
        self.assertContains(r, "o emitente (CNPJ 12.345.678/0001-95) não é uma filial da FS Florestal")
        # emitente da FS, nota sem carga no SGF: vai para a nota fora do SGF
        ch = _chave("99999", cnpj=self.FS_A)
        self.assertRedirects(self.client.get("/apontamento/chave/", {"chave": ch}),
                             f"/apontamento/fora-sgf/?chave={ch}", fetch_redirect_response=False)

    def test_a_chave_entra_na_busca_das_cargas(self):
        self.assertIn(_chave("12584", cnpj=self.FS_A), Carga.objects.get(id_sgf=1).busca)


class NotaForaDoSgfTests(TestCase):
    """
    18/11/2026: venda da FS Florestal feita fora do SGF (ex.: NF 14349) não
    tinha carga e não dava para apontar. Lida a chave do DANFE, o operador
    escolhe a fazenda; a carga é criada aqui e segue o apontamento de sempre,
    no talhão do inventário (não há talhão do SGF). Desde 10/12/2026 vai para
    aprovação se a regra "Nota fora do SGF" estiver ligada (padrão).
    """
    FS = "47242860001509"

    def setUp(self):
        from operacao.models import Retrato
        montar(cargas=[carga(1, "049", nota="12584")], outras=[OUTRA])
        Retrato.objects.filter(pk=1).update(emitentes=[self.FS])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.client.force_login(self.op)
        self.ch = _chave("14349", aamm="2610", cnpj=self.FS)

    def test_le_a_chave_escolhe_a_fazenda_e_aponta(self):
        r = self.client.get("/apontamento/chave/", {"chave": self.ch}, follow=True)
        self.assertContains(r, "não está em nenhuma carga do SGF")
        self.assertContains(r, "AUTOMETAL III")
        r = self.client.post("/apontamento/fora-sgf/", {"chave": self.ch, "fazenda": "10"})
        c = Carga.objects.get(chave=self.ch)
        self.assertRedirects(r, f"/apontamento/carga/{c.id_sgf}/", fetch_redirect_response=False)
        self.assertTrue(c.avulsa and c.em_aberto and c.ativa)
        self.assertGreaterEqual(c.id_sgf, 10 ** 12)
        self.assertEqual((c.fazenda.jur_id, c.numeros_nf), (10, "14349"))
        # a página de apontar mostra que é fora do SGF
        self.assertContains(self.client.get(f"/apontamento/carga/{c.id_sgf}/"), "Venda fora do SGF")
        # qualquer talhão do inventário, sem observação; vai para aprovação
        # pela regra "Nota fora do SGF" (ligada por padrão)
        a = apontar(self.op, c, "049")
        self.assertEqual((a.situacao, a.motivo), (Apontamento.PENDENTE, "NOTA_FORA_SGF"))
        p = a.para_ponte()
        self.assertEqual((p["avulsa"], p["chave"], p["jur_id"], p["talhao_apontado"]), (True, self.ch, 10, "049"))
        # a mesma chave de novo leva à carga já criada
        r = self.client.post("/apontamento/fora-sgf/", {"chave": self.ch, "fazenda": "10"})
        self.assertEqual(Carga.objects.filter(chave=self.ch).count(), 1)

    def test_talhao_bloqueado_nao_aceita(self):
        from .servicos import criar_carga_fora_sgf
        from .chave_nfe import ler_chave
        from operacao.models import Fazenda
        c = criar_carga_fora_sgf(ler_chave(self.ch), Fazenda.objects.get(jur_id=10))
        with self.assertRaisesMessage(RegraApontamento, "bloqueado"):
            apontar(self.op, c, "053")

    def test_retrato_nao_desativa_a_carga_fora_do_sgf(self):
        from .servicos import criar_carga_fora_sgf
        from .chave_nfe import ler_chave
        from operacao.models import Fazenda, Retrato
        c = criar_carga_fora_sgf(ler_chave(self.ch), Fazenda.objects.get(jur_id=10))
        r = retrato(cargas=[carga(1, "049", nota="12584")])
        r["emitentes"] = [self.FS, "47242860000448"]
        gravar_retrato(r)
        c.refresh_from_db()
        self.assertTrue(c.ativa)
        self.assertEqual(Retrato.atual().emitentes, [self.FS, "47242860000448"])
        # retrato sem "emitentes" (desktop antigo) mantém o que havia
        gravar_retrato(retrato(cargas=[carga(1, "049", nota="12584")]))
        self.assertEqual(Retrato.atual().emitentes, [self.FS, "47242860000448"])

    def test_carga_de_outra_fazenda_nao_vira_fora_do_sgf(self):
        c9 = carga(9, "049", jur_id=20, nota="14349")
        c9["notas"][0]["data_nf"] = "2026-10-20"
        gravar_retrato(retrato(cargas=[carga(1, "049", nota="12584"), c9], outras=[OUTRA]))
        r = self.client.get("/apontamento/chave/", {"chave": self.ch}, follow=True)
        self.assertContains(r, "é de uma carga de outra fazenda")
        self.assertFalse(Carga.objects.filter(avulsa=True).exists())


class LerPlacaRecortesTests(TestCase):
    """
    20/11/2026: placa pequena na foto (na tela a 70 cm, caminhão longe) não
    era achada na foto inteira reduzida para o detector. ler_placa() lê a foto
    inteira e, se não resolver, recortes dela, e fica com a placa mais votada.
    12/12/2026: recortes em grade 3×3 e corte pelo pior caractere.
    """

    def _leitor(self, por_tamanho):
        from types import SimpleNamespace as N
        chamadas = []

        class Falso:
            def predict(self, bgr):
                tam = (bgr.shape[1], bgr.shape[0])
                chamadas.append(tam)
                return [N(ocr=N(text=t, confidence=c), detection=N(confidence=d))
                        for t, c, d in por_tamanho(tam)]
        return Falso(), chamadas

    def test_foto_inteira_confiavel_para_ai(self):
        from unittest import mock
        from PIL import Image
        from .placa import ler_placa
        leitor, chamadas = self._leitor(lambda tam: [("RTA7B23", 0.99, 0.9)])
        with mock.patch("apontamento.placa._leitor", return_value=leitor):
            self.assertEqual(ler_placa(Image.new("RGB", (400, 600))), ("RTA7B23", 0.99))
        self.assertEqual(chamadas, [(400, 600)])

    def test_sem_leitura_na_inteira_le_a_grade_e_para_com_duas_confiaveis(self):
        """12/12/2026: a foto é do caminhão inteiro — a placa sai pequena. A
        grade 3×3 substitui as faixas da largura toda (que o detector também
        reduzia); para quando a mesma placa foi lida com confiança em dois
        recortes."""
        from unittest import mock
        from PIL import Image
        from .placa import ler_placa

        def leituras(tam):
            if tam == (400, 600):
                return []                                   # some na foto inteira
            return [("BRA2A26", 0.98, 0.7), ("BRA2A2", 0.9, 0.9)]   # uma inválida
        leitor, chamadas = self._leitor(leituras)
        with mock.patch("apontamento.placa._leitor", return_value=leitor):
            self.assertEqual(ler_placa(Image.new("RGB", (400, 600))), ("BRA2A26", 0.98))
        self.assertEqual(chamadas, [(400, 600), (320, 360), (180, 270)])   # inteira, centro, 1º da grade

    def test_grade_comeca_pelo_centro_e_cobre_a_foto(self):
        from PIL import Image, ImageDraw
        from .placa import _recortes
        img = Image.new("RGB", (400, 600))
        ImageDraw.Draw(img).rectangle((195, 295, 205, 305), fill=(255, 0, 0))   # só no recorte do meio
        recortes = [r for r, _ in _recortes(img)]
        self.assertEqual(len(recortes), 11)                 # inteira + centro + 3×3
        self.assertEqual([r.size for r in recortes[2:]], [(180, 270)] * 9)
        self.assertEqual(recortes[2].getpixel((90, 135)), (255, 0, 0))
        self.assertFalse(any((255, 0, 0) in [c for _, c in r.getcolors(1 << 16)] for r in recortes[3:]))

    def test_carimbo_marca_e_amplia_a_placa(self):
        """12/12/2026: a foto é do caminhão inteiro e é guardada com 1600 px —
        a placa ficava ilegível para quem confere. O carimbo marca a placa na
        foto e a mostra ampliada na faixa."""
        import io
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from PIL import Image, ImageDraw
        from .placa import carimbar
        foto = Image.new("RGB", (3072, 1728), (40, 90, 40))
        ImageDraw.Draw(foto).rectangle((1500, 1000, 1560, 1020), fill=(250, 250, 250))   # a "placa"
        quando = datetime(2026, 12, 12, 14, 0, tzinfo=ZoneInfo("America/Cuiaba"))
        sem = Image.open(io.BytesIO(carimbar(foto, None, None, 0, quando, ["x"])))
        com = Image.open(io.BytesIO(carimbar(foto, None, None, 0, quando, ["x"], caixa_placa=(1500, 1000, 1560, 1020))))
        self.assertEqual(sem.width, 1600)
        self.assertEqual(com.width, 1600)
        self.assertGreater(com.height - sem.height, 250)        # faixa com a placa ampliada (800 px de largura)
        r, g, b = com.getpixel((1600 * 1500 // 3072 - 6, 1600 * 1010 // 3072))
        self.assertTrue(r > 200 and g > 170 and b < 80, (r, g, b))   # moldura amarela em volta da placa
        self.assertGreater(sum(com.getpixel((x, 900 + 150))[0] for x in range(200, 600)) / 400, 200)   # placa branca, ampliada

    def test_caractere_chutado_nao_vale(self):
        """A média alta esconde o caractere chutado (placa pequena): vale o
        pior caractere."""
        from unittest import mock
        from PIL import Image
        from .placa import ler_placa
        chute = [0.99, 0.99, 0.35, 0.99, 0.99, 0.99, 0.99]
        leitor, _ = self._leitor(lambda tam: [("UAG1172", chute, 0.9)])
        with mock.patch("apontamento.placa._leitor", return_value=leitor):
            self.assertEqual(ler_placa(Image.new("RGB", (400, 600))), (None, None))
        leitor, _ = self._leitor(lambda tam: [("UAU1A72", [0.97] * 7, 0.9)])
        with mock.patch("apontamento.placa._leitor", return_value=leitor):
            self.assertEqual(ler_placa(Image.new("RGB", (400, 600))), ("UAU1A72", 0.97))

    def test_nada_legivel_devolve_vazio(self):
        from unittest import mock
        from PIL import Image
        from .placa import ler_placa
        leitor, _ = self._leitor(lambda tam: [("XX", 0.9, 0.9)])
        with mock.patch("apontamento.placa._leitor", return_value=leitor):
            self.assertEqual(ler_placa(Image.new("RGB", (400, 600))), (None, None))


class InicioCampoTests(TestCase):
    """Início de quem aponta carga: botão de ler a nota, atalhos com os
    pendentes e o resumo do dia. Talhões do retrato padrão: 053 bloqueado."""

    def setUp(self):
        montar(cargas=[carga(1, "049"), carga(2, "050"), carga(3, "053")])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])

    def test_conta_cargas_apontadas_hoje_e_bloqueados(self):
        apontar(self.op, Carga.objects.get(id_sgf=1), "049")
        apontar(self.op, Carga.objects.get(id_sgf=2), "049", "carregou no 049")   # vai para aprovação
        self.client.force_login(self.op)
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        c = r.context
        self.assertEqual((c["a_apontar"], c["apontadas_hoje"], c["bloqueados"], c["meus_pendentes"]), (1, 2, 1, 1))
        self.assertEqual(c["titulo_fazenda"], "AUTOMETAL III")
        self.assertContains(r, "1 aguardando aprovação")
        self.assertContains(r, 'href="/campo/?ler=1#apontar"')        # abre o App de campo (13/12)
        self.assertNotContains(r, "Tickets a lançar")

    def test_operador_com_tickets_ve_o_atalho(self):
        op = usuario("op2", Perfil.OPERADOR, fazendas=[10], abas={"apontar": "ESCRITA", "descarga": "ESCRITA"})
        self.client.force_login(op)
        r = self.client.get("/")
        self.assertContains(r, "Tickets a lançar")
        self.assertEqual(r.context["tickets_a_lancar"], 0)

    def test_sem_apontamento_segue_para_a_primeira_aba(self):
        self.client.force_login(usuario("dash", Perfil.OPERADOR, fazendas=[10], abas={"dashboard": "LEITURA"}))
        self.assertEqual(self.client.get("/")["Location"], "/operacao/")



class RegrasDeAprovacaoTests(TestCase):
    """
    10/12/2026: o Administrador liga/desliga regras que mandam o apontamento
    para aprovação (Aprovações → Regras): carga acima do saldo (em vez de
    recusar), nota fora do SGF, volume SGF × nota e placa repetida em pouco
    tempo. Sem mexer, valem ligadas com o valor padrão (10 % e 3 horas).
    """

    def setUp(self):
        c2 = carga(2, "050")
        c2["volume_sgf_m3"] = 35.0                       # SGF com 35 m³, nota com 100
        montar(cargas=[carga(1, "049"), c2, carga(3, "049", nota="7003"), carga(4, "049")])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        self.c1, self.c2, self.c3, self.c4 = (Carga.objects.get(id_sgf=i) for i in (1, 2, 3, 4))

    def desligar(self, codigo, valor=None):
        from .models import RegraAprovacao
        RegraAprovacao.objects.update_or_create(codigo=codigo, defaults={"ativa": valor is not None,
                                                                         "valor": valor})

    def test_acima_do_saldo_vai_para_aprovacao_com_os_dois_motivos(self):
        a = apontar(self.op, self.c1, "050", "carregou no 050")      # 100 m³ no saldo de 50
        self.assertEqual(a.situacao, "PENDENTE")
        self.assertEqual([m["codigo"] for m in a.lista_motivos], ["TALHAO_DIFERENTE", "ACIMA_SALDO"])
        self.assertIn("não cabe no saldo do talhão 050", a.lista_motivos[1]["detalhe"])
        n = Notificacao.objects.get(usuario=self.adm)
        self.assertTrue(n.titulo.endswith("apontada no talhão 050 (SGF: 049) (+1 motivo)"), n.titulo)
        self.assertIn("não cabe no saldo", n.texto)
        # talhão bloqueado continua recusado, mesmo com a regra ligada
        with self.assertRaisesMessage(RegraApontamento, "bloqueado"):
            apontar(self.op, self.c3, "053", "x")

    def test_volume_do_sgf_diferente_da_nota(self):
        a = apontar(self.op, self.c2, "050")                         # talhão do SGF, mas 35 × 100 m³
        self.assertEqual((a.situacao, a.motivo, a.talhao_valido), ("PENDENTE", "VOLUME_SGF_NF", "050"))
        self.assertIn("SGF 35,00 m³ × nota 100,00 m³ (186% de diferença; limite 10%)",
                      a.lista_motivos[0]["detalhe"])
        self.assertIn("volume do sgf diferente da nota", Notificacao.objects.get(usuario=self.adm).titulo)
        a = decidir(self.adm, a, aprovar=False, justificativa="SGF digitado errado")
        self.assertEqual((a.situacao, a.talhao_valido), ("REPROVADO", "050"))
        self.assertIn("vale o talhão 050", Notificacao.objects.get(usuario=self.op).titulo)

    def test_nota_em_tonelada_compara_o_peso_nao_o_m3_convertido(self):
        # SGF lança na unidade do material (35 t); a nota tem 35,2 t, que
        # viram ~100 m³ só na conversão — não é diferença.
        def em_t(id_sgf, peso):
            c = carga(id_sgf, "049", volume=100.0)
            c["volume_sgf_m3"] = 35.0
            c["notas"][0]["peso_nf_t"] = peso
            return c
        gravar_retrato(retrato(cargas=[em_t(1, 35.2), em_t(3, 45.0)]))
        c1, c3 = Carga.objects.get(id_sgf=1), Carga.objects.get(id_sgf=3)
        self.assertEqual(c1.quantidade_nf_nativa, (35.2, "t"))
        self.assertEqual(apontar(self.op, c1, "049").situacao, "CONFIRMADO")
        a = apontar(self.op, c3, "049")
        self.assertEqual((a.situacao, a.motivo), ("PENDENTE", "VOLUME_SGF_NF"))
        self.assertIn("SGF 35,00 t × nota 45,00 t (29% de diferença", a.lista_motivos[0]["detalhe"])

    def test_retrato_sem_peso_da_nota_nao_compara(self):
        c = carga(2, "050")
        c["volume_sgf_m3"] = 35.0
        del c["notas"][0]["peso_nf_t"]                   # desktop antigo: não dá para saber a unidade
        gravar_retrato(retrato(cargas=[c]))
        c2 = Carga.objects.get(id_sgf=2)
        self.assertIsNone(c2.quantidade_nf_nativa)
        self.assertEqual(apontar(self.op, c2, "050").situacao, "CONFIRMADO")

    def test_volume_com_limite_maior_ou_desligado_confirma(self):
        self.desligar("VOLUME_SGF_NF", valor=200.0)                   # 186% < 200%
        self.assertEqual(apontar(self.op, self.c2, "050").situacao, "CONFIRMADO")

    def test_placa_repetida_em_pouco_tempo(self):
        a1 = apontar(self.op, self.c1, "049", placa="abc-1d23")
        self.assertEqual((a1.situacao, a1.placa), ("CONFIRMADO", "ABC1D23"))
        a3 = apontar(self.op, self.c3, "049", placa="ABC1D23")
        self.assertEqual((a3.situacao, a3.motivo), ("PENDENTE", "PLACA_REPETIDA"))
        self.assertRegex(a3.lista_motivos[0]["detalhe"],
                         r"Placa ABC1D23 apontada há \d+ min na NF 5001 \(AUTOMETAL III\)\.")
        # outra placa, ou a mesma depois do limite: confirma
        self.assertEqual(apontar(self.op, self.c4, "049", placa="XYZ9876").situacao, "CONFIRMADO")
        Apontamento.objects.update(apontado_em=timezone.now() - timedelta(hours=4))
        self.c2.refresh_from_db()
        self.desligar("VOLUME_SGF_NF")
        self.assertEqual(apontar(self.op, self.c2, "050", placa="ABC1D23").situacao, "CONFIRMADO")

    def test_placa_repetida_desligada(self):
        self.desligar("PLACA_REPETIDA")
        apontar(self.op, self.c1, "049", placa="ABC1D23")
        self.assertEqual(apontar(self.op, self.c3, "049", placa="ABC1D23").situacao, "CONFIRMADO")

    def test_nota_fora_do_sgf_reprovada_fica_fora_do_inventario(self):
        from operacao.models import Fazenda
        from .chave_nfe import ler_chave
        from .servicos import criar_carga_fora_sgf
        c = criar_carga_fora_sgf(ler_chave(_chave("14349", aamm="2610", cnpj="47242860001509")),
                                 Fazenda.objects.get(jur_id=10))
        a = apontar(self.op, c, "049")
        self.assertEqual((a.situacao, a.motivo), ("PENDENTE", "NOTA_FORA_SGF"))
        self.client.force_login(self.adm)
        r = self.client.get("/apontamento/aprovacoes/")
        self.assertContains(r, "Reprovar (nota fora do inventário)")
        self.assertContains(r, "Lançada pela chave do DANFE, no talhão 049.")
        decidir(self.adm, a, aprovar=False, justificativa="não é desta fazenda")
        self.assertEqual(Notificacao.objects.get(usuario=self.op).titulo,
                         "NF 14349: apontamento reprovado — a nota fica fora do inventário")

    def test_nota_fora_do_sgf_com_a_regra_desligada_confirma(self):
        from operacao.models import Fazenda
        from .chave_nfe import ler_chave
        from .servicos import criar_carga_fora_sgf
        self.desligar("NOTA_FORA_SGF")
        c = criar_carga_fora_sgf(ler_chave(_chave("14349", aamm="2610", cnpj="47242860001509")),
                                 Fazenda.objects.get(jur_id=10))
        self.assertEqual(apontar(self.op, c, "049").situacao, "CONFIRMADO")

    def test_tela_de_regras_so_o_administrador_muda(self):
        from acessos.models import ESCRITA
        from .models import RegraAprovacao
        sup = usuario("sup", Perfil.OPERADOR, fazendas=[10], abas={"apontar": ESCRITA, "aprovacoes": ESCRITA})
        self.client.force_login(sup)
        r = self.client.get("/apontamento/aprovacoes/regras/")
        self.assertContains(r, "Placa repetida em pouco tempo")
        self.assertContains(r, "Só o Administrador muda as regras.")
        self.assertNotContains(r, "Salvar regras")
        self.client.post("/apontamento/aprovacoes/regras/", {"valor_PLACA_REPETIDA": "5"})
        self.assertFalse(RegraAprovacao.objects.exists())
        self.assertContains(self.client.get("/apontamento/aprovacoes/"), "regras de aprovação")
        # operador sem a aba Aprovações nem vê
        self.client.force_login(self.op)
        self.assertNotEqual(self.client.get("/apontamento/aprovacoes/regras/").status_code, 200)

        self.client.force_login(self.adm)
        r = self.client.get("/apontamento/aprovacoes/regras/")
        self.assertContains(r, "Salvar regras")
        self.assertContains(r, 'value="3,0"')
        tudo = {"ativa_ACIMA_SALDO": "1", "ativa_NOTA_FORA_SGF": "1", "ativa_VOLUME_SGF_NF": "1",
                "valor_VOLUME_SGF_NF": "10", "ativa_PLACA_REPETIDA": "1", "valor_PLACA_REPETIDA": "3"}
        r = self.client.post("/apontamento/aprovacoes/regras/", tudo, follow=True)
        self.assertContains(r, "Nada mudou.")
        self.assertFalse(RegraAprovacao.objects.exists())
        r = self.client.post("/apontamento/aprovacoes/regras/", {**tudo, "valor_PLACA_REPETIDA": "100"},
                             follow=True)
        self.assertContains(r, "use um valor entre 0,5 e 48 horas")
        self.assertFalse(RegraAprovacao.objects.exists())
        sem_nota = {k: v for k, v in tudo.items() if k != "ativa_NOTA_FORA_SGF"}
        r = self.client.post("/apontamento/aprovacoes/regras/", {**sem_nota, "valor_PLACA_REPETIDA": "1,5"},
                             follow=True)
        self.assertContains(r, "Regras salvas: Nota fora do SGF, Placa repetida em pouco tempo.")
        self.assertEqual(sorted(RegraAprovacao.objects.values_list("codigo", "ativa", "valor")),
                         [("NOTA_FORA_SGF", False, None), ("PLACA_REPETIDA", True, 1.5)])
        self.assertContains(r, "Alterada por Adm")
        from .regras import vigentes
        v = vigentes()
        self.assertNotIn("NOTA_FORA_SGF", v)
        self.assertEqual((v["PLACA_REPETIDA"], v["VOLUME_SGF_NF"], v["TALHAO_DIFERENTE"]), (1.5, 10.0, None))


@override_settings(PONTE_TOKEN="token-de-teste-complemento")
class NotaDeComplementoTests(TestCase):
    """
    12/12/2026: nota de complemento não tem caminhão — o Administrador carimba
    e ela sai da lista A apontar, das contagens e dos tickets. No SGF tem
    romaneio próprio, igual a uma carga normal; a dica é o volume quebrado
    (74% das complementares, 2% das normais).
    """

    def setUp(self):
        comp = carga(2, "050", volume=12.37, nota="7002")
        comp["notas"][0]["tipo"] = "CLIENTE"
        montar(cargas=[carga(1, "049", nota="12584"), comp])
        self.op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        self.c1, self.c2 = Carga.objects.get(id_sgf=1), Carga.objects.get(id_sgf=2)

    def test_volume_quebrado_na_unidade_da_nota(self):
        self.assertTrue(self.c2.volume_quebrado)
        self.assertFalse(self.c1.volume_quebrado)
        t = carga(3, "049", volume=100.45)                 # 35 t viram 100,45 m³: não é quebrado
        t["volume_sgf_m3"] = 35.0
        t["notas"][0].update(peso_nf_t=35.0, tipo="CLIENTE")
        fs = carga(4, "049", volume=48.27)                 # nota FS: volume quebrado é comum, sem dica
        gravar_retrato(retrato(cargas=[t, fs]))
        self.assertFalse(Carga.objects.get(id_sgf=3).volume_quebrado)
        self.assertFalse(Carga.objects.get(id_sgf=4).volume_quebrado)

    def test_administrador_marca_e_some_de_tudo(self):
        from descarga.servicos import pendentes
        from .models import Complemento
        self.client.force_login(self.adm)
        r = self.client.get("/apontamento/")
        self.assertContains(r, "volume quebrado", count=1)
        self.assertEqual(len(pendentes(self.adm)), 1)
        self.assertContains(self.client.get("/apontamento/carga/2/"), "Marcar como nota de complemento")
        r = self.client.post("/apontamento/carga/2/complemento/", {"acao": "marcar"}, follow=True)
        self.assertContains(r, "NF 7002 marcada como nota de complemento")
        self.assertEqual([c.id_sgf for c in r.context["cargas"]], [1])
        self.assertContains(r, "Marcadas como nota de complemento (1)")
        self.assertEqual(pendentes(self.adm), [])
        from operacao.views import _apontamentos_por_talhao
        self.assertEqual(_apontamentos_por_talhao([self.c2.fazenda_id])[(10, "050")]["total"], 0)
        with self.assertRaisesMessage(RegraApontamento, "marcada como nota de complemento"):
            apontar(self.op, self.c2, "050")
        r = self.client.get("/apontamento/chave/", {"chave": _chave("7002")}, follow=True)
        self.assertContains(r, "NF 7002 está marcada como nota de complemento")

        # a ponte leva o carimbo e o desfazer
        cab = {"HTTP_AUTHORIZATION": "Bearer token-de-teste-complemento"}
        j = self.client.get("/api/ponte/complementos?depois_de=0", **cab).json()
        self.assertEqual([(x["id_sgf"], x["ativo"], x["notas"], x["marcado_por"]) for x in j["complementos"]],
                         [(2, True, ["7002"], "Adm")])
        seq = j["complementos"][0]["seq"]
        r = self.client.post("/apontamento/carga/2/complemento/", {"acao": "desfazer"}, follow=True)
        self.assertContains(r, "NF 7002 voltou para a lista de apontamento")
        self.assertEqual(sorted(c.id_sgf for c in r.context["cargas"]), [1, 2])
        j = self.client.get(f"/api/ponte/complementos?depois_de={seq}", **cab).json()
        self.assertEqual([(x["id_sgf"], x["ativo"]) for x in j["complementos"]], [(2, False)])
        self.assertEqual(Complemento.objects.count(), 1)
        self.assertEqual(self.client.get("/api/ponte/complementos").status_code, 401)

    def test_so_o_administrador_e_so_carga_nao_apontada(self):
        from .models import Complemento
        from .servicos import marcar_complemento
        self.client.force_login(self.op)
        self.assertNotContains(self.client.get("/apontamento/carga/2/"), "Marcar como nota de complemento")
        self.assertNotContains(self.client.get("/apontamento/"), "volume quebrado")
        r = self.client.post("/apontamento/carga/2/complemento/", {"acao": "marcar"}, follow=True)
        self.assertContains(r, "Só o Administrador marca nota de complemento")
        self.assertFalse(Complemento.objects.exists())
        apontar(self.op, self.c1, "049")
        with self.assertRaisesMessage(RegraApontamento, "já foi apontada"):
            marcar_complemento(self.adm, self.c1)
