import gzip
import json

from django.test import TestCase, override_settings

from acessos.models import Perfil

from .models import Carga, Fazenda, Retrato, Talhao
from .testes_base import carga, montar, retrato, talhao, usuario

TOKEN = "t" * 40


@override_settings(PONTE_TOKEN=TOKEN)
class PonteTests(TestCase):
    """POST /api/ponte/retrato e GET /api/ponte/apontamentos."""

    def _post(self, corpo, token=TOKEN, gz=True):
        dados = json.dumps(corpo).encode()
        cab = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        if gz:
            dados = gzip.compress(dados)
            cab["HTTP_CONTENT_ENCODING"] = "gzip"
        return self.client.post("/api/ponte/retrato", dados, content_type="application/json", **cab)

    def test_sem_chave_ou_chave_errada_recusa(self):
        self.assertEqual(self._post(retrato(), token="errada").status_code, 401)
        self.assertEqual(self.client.get("/api/ponte/apontamentos").status_code, 401)
        # Usuário logado no navegador também não passa.
        u = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        self.client.force_login(u)
        self.assertEqual(self.client.get("/api/ponte/apontamentos").status_code, 401)
        self.assertFalse(Fazenda.objects.exists())

    def test_retrato_grava_e_o_seguinte_substitui(self):
        r = self._post(retrato())
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["cargas_novas"], 2)
        self.assertEqual(Retrato.atual().gerado_em.isoformat(), "2026-11-14T14:00:00+00:00")
        f = Fazenda.objects.get(jur_id=10)
        self.assertEqual(sorted(f.talhoes.values_list("codigo", flat=True)), ["049", "050", "053"])
        self.assertTrue(Talhao.objects.get(codigo="053").bloqueado)
        c = Carga.objects.get(id_sgf=1)
        self.assertEqual((c.talhao_sgf, c.volume_nf_m3, c.numeros_nf), ("049", 100.0, "5001"))
        self.assertIn("5001", c.busca)
        # Segundo retrato: carga 2 sumiu do SGF (fica inativa), carga 3 chegou,
        # talhão 053 saiu do inventário; sem gzip também aceita.
        r = self._post(retrato(talhoes=[talhao("049"), talhao("050")],
                               cargas=[carga(1, "049", volume=110.0), carga(3, "050")]), gz=False)
        self.assertEqual(r.json()["cargas_atualizadas"], 1)
        self.assertEqual(Carga.objects.get(id_sgf=1).volume_nf_m3, 110.0)
        self.assertFalse(Carga.objects.get(id_sgf=2).ativa)
        self.assertTrue(Carga.objects.get(id_sgf=3).ativa)
        self.assertFalse(Talhao.objects.filter(codigo="053").exists())

    def test_fazenda_que_saiu_do_retrato_fica_inativa(self):
        montar(outras=[{"jur_id": 11, "numero_jur": "X", "fazenda": "OUTRA", "projeto_sgf": "",
                        "totais": {}, "talhoes": []}])
        self._post(retrato())
        self.assertFalse(Fazenda.objects.get(jur_id=11).ativa)

    def test_retrato_invalido(self):
        self.assertEqual(self._post({"cargas": []}).status_code, 400)
        r = self.client.post("/api/ponte/retrato", b"nao-e-json", content_type="application/json",
                             HTTP_AUTHORIZATION=f"Bearer {TOKEN}")
        self.assertEqual(r.status_code, 400)

    def test_apontamentos_em_ordem_de_seq_com_paginas(self):
        from apontamento import servicos
        from operacao import ponte
        montar(cargas=[carga(i, "049", volume=30.0) for i in range(1, 6)])
        op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        sup = usuario("sup", Perfil.ADMINISTRADOR, todas=True)
        for i in range(1, 5):
            servicos.apontar(op, Carga.objects.get(id_sgf=i), "049")
        a = servicos.apontar(op, Carga.objects.get(id_sgf=5), "050", "carregado no 050")
        servicos.decidir(sup, a, aprovar=True)
        cab = {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}
        with self.settings():
            ponte.LIMITE_APONTAMENTOS, antes = 3, ponte.LIMITE_APONTAMENTOS
            try:
                r1 = self.client.get("/api/ponte/apontamentos?depois_de=0", **cab).json()
                ate = max(x["seq"] for x in r1["apontamentos"])
                r2 = self.client.get(f"/api/ponte/apontamentos?depois_de={ate}", **cab).json()
            finally:
                ponte.LIMITE_APONTAMENTOS = antes
        self.assertTrue(r1["tem_mais"])
        self.assertFalse(r2["tem_mais"])
        todos = r1["apontamentos"] + r2["apontamentos"]
        # 5 apontamentos; o 5º mudou depois (decisão) e vem uma vez só, já aprovado.
        self.assertEqual(len(todos), 5)
        ultimo = todos[-1]
        self.assertEqual((ultimo["id_sgf"], ultimo["situacao"], ultimo["talhao_apontado"],
                          ultimo["talhao_sgf"], ultimo["decidido_por"]),
                         (5, "APROVADO", "050", "049", "Sup"))
        self.assertEqual([x["seq"] for x in todos], sorted(x["seq"] for x in todos))


class DashboardTests(TestCase):
    def setUp(self):
        montar(outras=[{"jur_id": 11, "numero_jur": "F0001", "fazenda": "OUTRA FAZENDA", "projeto_sgf": "",
                        "totais": {}, "talhoes": [talhao("001")]}])
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)

    def test_administrador_ve_todas_filtra_e_acompanha_a_conferencia(self):
        from apontamento import servicos
        op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        servicos.apontar(op, Carga.objects.get(id_sgf=1), "049")
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "OUTRA FAZENDA")
        self.assertEqual(r.context["t"]["talhoes"], 4)
        r = self.client.get("/operacao/?fazenda=10")
        self.assertEqual([b["fazenda"].nome for b in r.context["blocos"]], ["AUTOMETAL III"])
        # Bloqueio de transporte por talhão (sem limite próprio: o do JUR).
        self.assertContains(r, ">Bloq. (%)</th>")
        # O administrador edita o bloqueio; quem só vê lê o efetivo, com "JUR".
        self.assertContains(r, 'class="campo-op campo-limite"', count=4)   # fazenda + 3 talhões
        ver = usuario("ver", Perfil.OPERADOR, fazendas=[10], abas={"dashboard": "LEITURA"})
        self.client.force_login(ver)
        self.assertContains(self.client.get("/operacao/?fazenda=10"),
                            '90,0% <span class="muted pequeno">JUR</span>', count=3)
        self.client.force_login(self.adm)
        self.assertEqual(r.context["t"]["talhoes"], 3)
        self.assertEqual(r.context["t"]["transportado_m3"], 1200.0)
        self.assertEqual(r.context["t"]["apont"]["total"], 2)
        self.assertEqual(r.context["t"]["apont"]["confirmado"], 1)
        r = self.client.get("/operacao/?status=FINALIZADO")
        self.assertEqual(r.context["blocos"], [])

    def test_filtro_de_destino_fs_ou_cliente_externo(self):
        partes = dict(faturado_fs_recebido_m3=200.0, entregue_zcp015_m3=210.0, em_transito_fs_m3=30.0,
                      notas_em_transito_fs=1, faturado_externo_medido_m3=150.0, medido_cliente_m3=160.0,
                      complementar_m3=30.0, em_transito_cliente_m3=50.0, notas_em_transito_cliente=2,
                      em_transito_m3=80.0)
        externa = carga(2, "049")
        externa["notas"][0].update(tipo="CLIENTE", cliente="CLIENTE X")
        montar(talhoes=[talhao("049", saldo=500.0, **partes)], cargas=[carga(1, "049"), externa])
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/?fazenda=10&destino=FS")
        self.assertContains(r, '<option value="FS" selected>')
        l = r.context["blocos"][0]["linhas"][0]
        self.assertEqual((l["transportado_m3"], l["faturado_entregue_m3"], l["em_transito_m3"]), (210.0, 200.0, 30.0))
        self.assertAlmostEqual(l["diferenca_medicao_m3"], 10.0)
        self.assertAlmostEqual(l["pct_transportado"], 21.0)
        t = r.context["t"]
        # Saldo e conversão continuam do talhão inteiro (400 transportados).
        self.assertEqual((t["transportado_m3"], t["saldo_m3"], t["conversao"]), (210.0, 600.0, 2.5))
        self.assertEqual((t["notas_em_transito_cliente"], t["apont"]["total"]), (0, 1))
        r = self.client.get("/operacao/?fazenda=10&destino=EXTERNO")
        l = r.context["blocos"][0]["linhas"][0]
        # Cliente: medição/ticket + complementar.
        self.assertEqual((l["transportado_m3"], l["faturado_entregue_m3"], l["em_transito_m3"]), (190.0, 180.0, 50.0))
        self.assertEqual((r.context["t"]["saldo_m3"], r.context["t"]["apont"]["total"]), (600.0, 1))
        # Sem filtro (ou valor inválido): os números do desktop, como antes.
        for q in ("", "&destino=XYZ"):
            r = self.client.get(f"/operacao/?fazenda=10{q}")
            self.assertEqual(r.context["destino_sel"], "")
            self.assertEqual(r.context["t"]["transportado_m3"], 400.0)
            self.assertEqual(r.context["t"]["apont"]["total"], 2)

    def test_abertura_do_talhao_lista_as_cargas_e_exporta(self):
        from io import BytesIO

        from openpyxl import load_workbook

        from apontamento import servicos
        externa = carga(3, "049", volume=35.5)
        externa["notas"][0].update(tipo="CLIENTE", cliente="CLIENTE X", status="ENTREGUE",
                                   data_entrega="2026-11-12", entregue_m3=37.25)   # medido pelo cliente
        fs = carga(1, "049")
        fs["romaneio_sgf"] = "41229"
        fs["notas"][0].update(status="ENTREGUE", data_entrega="2026-11-11", entregue_m3=104.0,
                              romaneio_zcp015="2000988929", filial_entrada="1002 – SRS",
                              pesagem={"hora": "14:05", "transportadora": "TRANSP TESTE", "placa": "ABC1D23",
                                       "peso_t": 38.25})
        montar(cargas=[fs, carga(2, "050"), externa])
        op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        # A carga 2 (SGF 050) apontada no 049 e aprovada: passa a contar no 049.
        a = servicos.apontar(op, Carga.objects.get(id_sgf=2), "049", observacao="caminhão saiu do 049")
        servicos.decidir(self.adm, a, aprovar=True)
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/?fazenda=10")
        self.assertContains(r, 'href="/operacao/talhao/10/049/cargas/"')
        r = self.client.get("/operacao/talhao/10/049/cargas/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(sorted(l["carga"].id_sgf for l in r.context["linhas"]), [1, 2, 3])
        movida = next(l for l in r.context["linhas"] if l["carga"].id_sgf == 2)
        self.assertEqual(movida["veio_de"], "050")
        self.assertContains(r, "veio do talhão 050")
        self.assertEqual(dict((k, n) for k, _r, n in r.context["situacoes"]), {"ENTREGUE": 2, "EM_ABERTO": 1})
        # Volume entregue de cada carga (12/12/2026); em aberto = "—".
        self.assertEqual({l["carga"].id_sgf: l["carga"].volume_entregue_m3 for l in r.context["linhas"]},
                         {1: 104.0, 2: None, 3: 37.25})
        self.assertContains(r, "TRANSP TESTE · ABC1D23 · 38,25 t")      # pesagem na FS (ZCP015)
        self.assertContains(r, '<div class="pequeno muted">SGF 41229</div>')
        self.assertContains(r, '<div class="pequeno muted">ZCP015 2000988929</div>')
        self.assertContains(r, '<td data-label="Entregue (m³)">37,25</td>')
        self.assertEqual((r.context["total"]["entregue_m3"], r.context["total"]["entregues"]), (141.25, 2))
        # No talhão do SGF ela aparece com "foi para".
        r = self.client.get("/operacao/talhao/10/050/cargas/")
        self.assertContains(r, "foi para o talhão 049")
        # Filtros: destino e situação da nota.
        r = self.client.get("/operacao/talhao/10/049/cargas/?destino=EXTERNO")
        self.assertEqual([l["carga"].id_sgf for l in r.context["linhas"]], [3])
        r = self.client.get("/operacao/talhao/10/049/cargas/?nf=EM_ABERTO")
        self.assertEqual(sorted(l["carga"].id_sgf for l in r.context["linhas"]), [2])
        # Excel do talhão: o que está na tela.
        r = self.client.get("/operacao/talhao/10/049/cargas/?destino=EXTERNO&formato=xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r["Content-Disposition"])
        def planilha(resp):
            ws = load_workbook(BytesIO(resp.content)).active
            cab = [ws.cell(3, i).value for i in range(1, ws.max_column + 1)]
            return [{cab[i]: ws.cell(r, i + 1).value for i in range(len(cab))} for r in range(4, ws.max_row + 1)]
        ext = planilha(r)
        self.assertEqual(len(ext), 1)
        self.assertEqual((ext[0]["Cliente"], ext[0]["Volume NF (m³)"], ext[0]["Volume entregue (m³)"],
                          ext[0]["Diferença entregue − NF (m³)"], ext[0]["Situação da NF"]),
                         ("CLIENTE X", 35.5, 37.25, 1.75, "Entregue"))
        # Os três romaneios e a pesagem na FS na mesma linha (sem cruzar bases).
        fs_l = next(x for x in planilha(self.client.get("/operacao/talhao/10/049/cargas/?destino=FS&formato=xlsx"))
                    if x["NF"] == "5001")
        self.assertEqual((fs_l["Romaneio SGF (CEM)"], fs_l["Romaneio SAP (ZSD033N)"], fs_l["Romaneio ZCP015"],
                          fs_l["Filial de entrada"], fs_l["Data NF"].date().isoformat()),
                         ("41229", "1000800001", "2000988929", "1002 – SRS", "2026-11-10"))
        self.assertEqual((fs_l["Volume entregue (m³)"], fs_l["Hora pesagem"], fs_l["Transportadora (ZCP015)"],
                          fs_l["Placa (ZCP015)"], fs_l["Peso líquido (t)"]),
                         (104.0, "14:05", "TRANSP TESTE", "ABC1D23", 38.25))
        # Relatório do dashboard: talhões + cargas.
        r = self.client.get("/operacao/?fazenda=10&formato=xlsx")
        wb = load_workbook(BytesIO(r.content))
        self.assertEqual(wb.sheetnames, ["Talhões", "Cargas"])
        self.assertEqual([wb["Talhões"].cell(i, 2).value for i in range(5, 8)], ["049", "050", "053"])
        self.assertEqual(wb["Cargas"].max_row, 6)        # título, vazio, cabeçalho + 3 cargas
        # Fazenda de outro: não abre.
        self.client.force_login(usuario("ver", Perfil.OPERADOR, fazendas=[11], abas={"dashboard": "LEITURA"}))
        self.assertEqual(self.client.get("/operacao/talhao/10/049/cargas/").status_code, 404)
        self.client.force_login(op)                     # operador sem a aba do dashboard
        self.assertEqual(self.client.get("/operacao/talhao/10/049/cargas/").status_code, 403)

    def test_viagem_do_logbio_aparece_na_carga(self):
        c1 = carga(1, "049")
        c1["notas"][0]["viagem"] = {
            "codigo": "2026007365", "status": "Viagem Descarga", "alerta": True,
            "desde": "2026-11-10T20:37:50+00:00", "placa": "ABC1D23", "cte": "142712",
            "marcos": {"saida_vazio": "2026-11-10T12:15:42+00:00", "inicio_carregamento": "2026-11-10T16:15:52+00:00",
                       "saida_carregado": "2026-11-10T20:37:50+00:00"}}
        montar(cargas=[c1, carga(2, "049")])
        v = Carga.objects.get(id_sgf=1).viagem
        self.assertEqual((v["status"], v["cor"], [r for r, _q in v["etapas"]]),
                         ("Viagem Descarga", "blue", ["Saída vazio", "Em carregamento", "Saída carregado"]))
        self.assertIn("Saída carregado: 10/11 16:37", v["dica"])          # hora de Cuiabá
        self.assertIsNone(Carga.objects.get(id_sgf=2).viagem)
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/talhao/10/049/cargas/")
        self.assertContains(r, ">Viagem Descarga</span>")
        self.assertContains(r, "desde 10/11 16:37")
        self.assertContains(r, 'title="Viagem com alerta no LogBio"')
        self.assertContains(self.client.get("/apontamento/"), ">Viagem Descarga</span>")

    def test_operador_nao_ve_o_dashboard_e_anonimo_vai_para_login(self):
        r = self.client.get("/operacao/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar/", r["Location"])
        self.client.force_login(usuario("op", Perfil.OPERADOR, fazendas=[10]))
        self.assertEqual(self.client.get("/operacao/").status_code, 403)

    def test_faturado_mostra_tudo_com_o_em_aberto_no_card(self):
        # 12/12/2026: o card Faturado é o total (entregue + em aberto).
        montar(talhoes=[talhao("049", faturado_fs_recebido_m3=200.0, em_transito_fs_m3=30.0,
                               faturado_externo_medido_m3=180.0, em_transito_cliente_m3=50.0,
                               em_transito_m3=80.0)])
        self.client.force_login(self.adm)
        for url, total, entregue, aberto in (("/operacao/?fazenda=10", "460,00", "380", "80"),
                                             ("/operacao/?fazenda=10&destino=FS", "230,00", "200", "30")):
            r = self.client.get(url)
            self.assertContains(r, f'Faturado (ZSD033N)</div><div class="val">{total}</div>')
            self.assertContains(r, f'entregue {entregue} · <span style="color:var(--amber)">em aberto {aberto}</span>')

    def test_aba_mapa_da_fazenda_ainda_vazia(self):
        # 12/12/2026: só a aba; Geolocalização só para quem tem escrita.
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/mapa/?fazenda=11")
        self.assertContains(r, 'href="/operacao/mapa/" class="ativo"')
        self.assertContains(r, "OUTRA FAZENDA (F0001)</span>")
        self.assertContains(r, "<h2>Geolocalização</h2>")
        ver = usuario("ver", Perfil.OPERADOR, fazendas=[10], abas={"mapa": "LEITURA"})
        self.client.force_login(ver)
        self.assertEqual(self.client.get("/")["Location"], "/operacao/mapa/")
        r = self.client.get("/operacao/mapa/?fazenda=11")             # fazenda que não é dele
        self.assertContains(r, "AUTOMETAL III")
        self.assertNotContains(r, "OUTRA FAZENDA")
        self.assertNotContains(r, "<h2>Geolocalização</h2>")
        self.client.force_login(usuario("op", Perfil.OPERADOR, fazendas=[10]))
        self.assertEqual(self.client.get("/operacao/mapa/").status_code, 403)
        self.assertNotContains(self.client.get("/apontamento/"), "Mapa da fazenda")

    def test_inicio_leva_cada_perfil_para_sua_tela(self):
        # Quem aponta carga começa no Início do campo: ler a nota e os atalhos.
        self.client.force_login(usuario("op", Perfil.OPERADOR, fazendas=[10]))
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Ler nota fiscal")
        self.assertContains(r, "Cargas a apontar")
        self.assertNotContains(r, "Tickets a lançar")     # operador sem a aba de tickets
        self.client.force_login(self.adm)
        self.assertEqual(self.client.get("/")["Location"], "/operacao/")

    def test_conferencia_no_campo_nao_conta_o_historico(self):
        """13/12/2026: "1 / 1699" parecia 1.698 a apontar; 1.598 eram notas
        entregues antes do app (histórico). O "X / Y" é sobre o que se confere
        no campo, e o histórico aparece à parte."""
        from apontamento import servicos
        from apontamento.models import Apontamento
        montar(cargas=[carga(1, "049"), carga(2, "049"), carga(3, "049")])
        servicos.apontar(usuario("op", Perfil.OPERADOR, fazendas=[10]), Carga.objects.get(id_sgf=1), "049")
        Apontamento.objects.create(carga=Carga.objects.get(id_sgf=3), talhao_sgf="049", talhao_apontado="049",
                                   situacao=Apontamento.CONFIRMADO, origem=Apontamento.HISTORICO, operador=self.adm)
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/?fazenda=10")
        a = r.context["t"]["apont"]
        self.assertEqual((a["conferidas"], a["campo"], a["a_apontar"], a["historico"], a["total"]), (1, 2, 1, 1, 3))
        self.assertContains(r, '1<span class="muted pequeno"> / 2</span>')
        self.assertContains(r, "1 a apontar")
        self.assertContains(r, "1 entregues antes do app")
        self.assertContains(r, "<td>1 / 2</td>", count=2)                  # fazenda e talhão 049
        t = self.client.get("/operacao/talhao/10/049/cargas/").context["total"]
        self.assertEqual((t["conferidas"], t["campo"], t["cargas"]), (1, 2, 3))

    def test_carga_carregada_ha_mais_de_60_dias_sai_da_tela_de_apontar(self):
        """13/12/2026: notas do talhão 101B de 2025 (acerto de estoque e
        revenda que nunca casaram com a entrada) apareciam para apontar."""
        from datetime import timedelta
        from django.test import override_settings
        from django.utils import timezone
        from offline.servicos import dados_campo
        recente, velha = carga(1, "049"), carga(2, "049")
        recente["data_carregamento"] = (timezone.now() - timedelta(days=5)).isoformat()
        velha["data_carregamento"] = (timezone.now() - timedelta(days=70)).isoformat()
        montar(cargas=[recente, velha])
        op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        with override_settings(APONTAMENTO_DIAS_A_APONTAR=60):
            self.client.force_login(op)
            self.assertEqual([c.id_sgf for c in self.client.get("/apontamento/").context["cargas"]], [1])
            self.assertEqual([c["id_sgf"] for c in dados_campo(op)["cargas"]], [1])
            self.client.force_login(self.adm)
            r = self.client.get("/operacao/?fazenda=10")
            a = r.context["t"]["apont"]
            self.assertEqual((a["a_apontar"], a["antigas"], a["campo"], a["total"]), (1, 1, 1, 2))
            self.assertContains(r, "1 em aberto há mais de 60 dias")
            t = self.client.get("/operacao/talhao/10/049/cargas/").context["total"]
            self.assertEqual((t["campo"], t["cargas"]), (1, 2))
        # Sem prazo (0), as duas aparecem.
        with override_settings(APONTAMENTO_DIAS_A_APONTAR=0):
            self.client.force_login(op)
            self.assertEqual(len(self.client.get("/apontamento/").context["cargas"]), 2)

    def test_carga_sem_nota_nao_conta_como_a_apontar(self):
        """13/12/2026: 118 a apontar no painel × 95 na tela Cargas a apontar —
        30 eram romaneios sem NF (ou nota sem situação): não dá para apontar."""
        sem_nf, sem_status = carga(2, "049"), carga(3, "049")
        sem_nf["notas"] = []
        sem_status["notas"][0]["status"] = None
        montar(cargas=[carga(1, "049"), sem_nf, sem_status])
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/?fazenda=10")
        a = r.context["t"]["apont"]
        self.assertEqual((a["a_apontar"], a["sem_nota"], a["campo"], a["total"]), (1, 2, 1, 3))
        self.assertContains(r, "1 a apontar")
        self.assertContains(r, "2 sem nota fiscal")
        self.assertContains(r, "<td>0 / 1</td>", count=2)                  # fazenda e talhão 049
        self.client.force_login(usuario("op", Perfil.OPERADOR, fazendas=[10]))
        self.assertEqual(len(self.client.get("/apontamento/").context["cargas"]), 1)   # a mesma conta da tela
        self.client.force_login(self.adm)
        t = self.client.get("/operacao/talhao/10/049/cargas/")
        self.assertEqual(t.status_code, 200)
        self.assertEqual((t.context["total"]["campo"], t.context["total"]["cargas"]), (1, 3))


@override_settings(PONTE_TOKEN=TOKEN)
class EdicaoOperacaoTalhaoTests(TestCase):
    """Colhido, arrastado e estoque: editados no dashboard (o online é o
    dono), sobrevivem ao retrato do desktop e vão para o desktop pela ponte."""

    def setUp(self):
        from .testes_base import montar
        montar(talhoes=[talhao("049", saldo=500.0, colhido_m3=100.0, arrastado_m3=80.0, estoque_m3=20.0),
                        talhao("050", saldo=50.0)],
               outras=[{"jur_id": 11, "numero_jur": "F1", "fazenda": "OUTRA", "projeto_sgf": "",
                        "totais": {}, "talhoes": [talhao("001")]}])
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        self.ed = usuario("ed", Perfil.OPERADOR, fazendas=[10], abas={"dashboard": "ESCRITA"})
        self.ver = usuario("ver", Perfil.OPERADOR, fazendas=[10], abas={"dashboard": "LEITURA"})

    def _post(self, jur, tal, corpo):
        return self.client.post(f"/operacao/talhao/{jur}/{tal}/", json.dumps(corpo),
                                content_type="application/json")

    def test_edita_soma_e_mostra_quem_editou(self):
        self.client.force_login(self.ed)
        r = self._post(10, "049", {"colhido_m3": "150,5"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["colhido_m3"], 150.5)
        # Primeira edição parte do que veio do desktop: os outros dois ficam.
        self.assertEqual((r.json()["arrastado_m3"], r.json()["estoque_m3"]), (80.0, 20.0))
        r = self._post(10, "049", {"estoque_m3": ""})            # vazio limpa
        self.assertIsNone(r.json()["estoque_m3"])
        r = self.client.get("/operacao/?fazenda=10")
        self.assertTrue(r.context["pode_editar"])
        self.assertEqual(r.context["t"]["colhido_m3"], 150.5)
        self.assertEqual(r.context["t"]["estoque_m3"], 0.0)
        self.assertContains(r, 'class="campo-op"', count=6)       # 2 talhões x 3 campos
        self.assertContains(r, 'value="150.5"')                   # sem vírgula no campo numérico
        self.assertContains(r, "Editado por Ed em")

    def test_validacao_e_permissao(self):
        self.client.force_login(self.ed)
        r = self._post(10, "049", {"arrastado_m3": -1})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "Arrastado: não pode ser negativo."))
        self.assertEqual(self._post(10, "049", {"colhido_m3": "abc"}).status_code, 400)
        self.assertEqual(self._post(10, "999", {"colhido_m3": 1}).status_code, 404)
        self.assertEqual(self._post(11, "001", {"colhido_m3": 1}).status_code, 403)   # fazenda de outro
        self.client.force_login(self.ver)
        self.assertEqual(self._post(10, "049", {"colhido_m3": 1}).status_code, 403)   # só leitura
        r = self.client.get("/operacao/")
        self.assertFalse(r.context["pode_editar"])
        self.assertNotContains(r, 'class="campo-op"')
        self.client.force_login(self.adm)
        self.assertEqual(self._post(11, "001", {"colhido_m3": 1}).status_code, 200)

    def test_retrato_nao_apaga_a_edicao_e_a_ponte_entrega(self):
        from .ponte import gravar_retrato
        from .testes_base import retrato
        self.client.force_login(self.ed)
        self._post(10, "049", {"colhido_m3": 300})
        self._post(10, "050", {"arrastado_m3": 10})
        self._post(10, "049", {"colhido_m3": 310})
        # Novo retrato do desktop com valores antigos: a edição continua valendo.
        gravar_retrato(retrato(talhoes=[talhao("049", saldo=500.0, colhido_m3=100.0), talhao("050", saldo=50.0)]))
        self.assertEqual(self.client.get("/operacao/?fazenda=10").context["t"]["colhido_m3"], 310.0)
        cab = {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}
        self.assertEqual(self.client.get("/api/ponte/operacao", HTTP_AUTHORIZATION="Bearer x").status_code, 401)
        r = self.client.get("/api/ponte/operacao?depois_de=0", **cab).json()
        lista = r["talhoes"]
        self.assertFalse(r["tem_mais"])
        # Uma linha por talhão (o 049 editado duas vezes vem uma vez, com o último valor).
        self.assertEqual([(x["talhao"], x["colhido_m3"], x["arrastado_m3"]) for x in lista],
                         [("050", None, 10.0), ("049", 310.0, 80.0)])
        self.assertEqual((lista[1]["jur_id"], lista[1]["alterado_por"]), (10, "Ed"))
        r = self.client.get(f"/api/ponte/operacao?depois_de={lista[-1]['seq']}", **cab).json()
        self.assertEqual(r["talhoes"], [])

    def test_status_so_muda_no_campo_e_vai_pela_ponte(self):
        # 29/11/2026: o status do talhão só muda no Portal de Campo; o desktop
        # mostra e recebe pela ponte.
        from .ponte import gravar_retrato
        from .testes_base import retrato
        self.client.force_login(self.ed)
        r = self.client.get("/operacao/?fazenda=10")
        self.assertContains(r, 'class="campo-status"', count=2)
        r = self._post(10, "049", {"status": "derrubando"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["status"], r.json()["rotulo_status"]), ("DERRUBANDO", "Derrubando"))
        self.assertEqual(r.json()["colhido_m3"], 100.0)          # os volumes do desktop ficam
        self.assertEqual(self._post(10, "049", {"status": "COLHENDO"}).status_code, 400)
        # Retrato do desktop com o status antigo: vale o do campo.
        gravar_retrato(retrato(talhoes=[talhao("049", saldo=500.0), talhao("050", saldo=50.0)]))
        r = self.client.get("/operacao/?fazenda=10&status=DERRUBANDO")
        self.assertEqual([l["talhao"] for b in r.context["blocos"] for l in b["linhas"]], ["049"])
        etapas = {s["status"]: s["talhoes"] for s in r.context["por_status"]}
        self.assertEqual((etapas["DERRUBANDO"], etapas["TRANSPORTANDO"]), (1, 1))
        lista = self.client.get("/api/ponte/operacao?depois_de=0",
                                HTTP_AUTHORIZATION=f"Bearer {TOKEN}").json()["talhoes"]
        self.assertEqual([(x["talhao"], x["status"]) for x in lista], [("049", "DERRUBANDO")])
        self.client.force_login(self.ver)                           # só leitura: vê, não edita
        r = self.client.get("/operacao/?fazenda=10")
        self.assertNotContains(r, 'class="campo-status"')
        self.assertContains(r, "Derrubando")
        self.assertEqual(self._post(10, "050", {"status": "FINALIZADO"}).status_code, 403)


@override_settings(PONTE_TOKEN=TOKEN)
class ConfiguracaoTalhaoTests(TestCase):
    """10/12/2026: o que muda com a operação é do Portal (bloqueio de
    transporte do talhão e o padrão da fazenda) e o administrador cria talhão
    novo aqui; código, área e m³/ha de talhão existente são do desktop."""

    def setUp(self):
        # 049: 400 de 1000 m³ transportados, sem limite; 050: limite próprio 90%.
        montar(talhoes=[talhao("049"), talhao("050", saldo=500.0, limite_transporte_pct=90.0)])
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        self.ed = usuario("ed", Perfil.OPERADOR, fazendas=[10], abas={"dashboard": "ESCRITA"})
        self.cab = {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}

    def _post(self, url, corpo):
        return self.client.post(url, json.dumps(corpo), content_type="application/json")

    def _t(self, codigo):
        return Talhao.objects.get(fazenda__jur_id=10, codigo=codigo)

    def test_limite_do_talhao_bloqueia_na_hora_e_vai_pela_ponte(self):
        self.client.force_login(self.adm)
        r = self._post("/operacao/talhao/10/049/", {"limite_transporte_pct": "40"})
        self.assertEqual(r.status_code, 200, r.content)
        t = self._t("049")
        self.assertTrue(t.bloqueado)                       # 400 transportados >= 40% de 1000
        self.assertEqual((t.saldo_ate_bloqueio_m3, t.dados["limite_transporte_efetivo"]), (0.0, 40.0))
        op = self.client.get("/api/ponte/operacao", **self.cab).json()["talhoes"]
        self.assertEqual([(o["talhao"], o["limite_transporte_pct"]) for o in op], [("049", 40.0)])
        # Limpar de propósito também vai: None = usa o padrão da fazenda.
        self._post("/operacao/talhao/10/049/", {"limite_transporte_pct": ""})
        self.assertFalse(self._t("049").bloqueado)
        op = self.client.get("/api/ponte/operacao", **self.cab).json()["talhoes"]
        self.assertIsNone(op[-1]["limite_transporte_pct"])
        self.assertIn("limite_transporte_pct", op[-1])
        # Retrato do desktop ainda sem a edição: vale a do Portal.
        montar(talhoes=[talhao("049", limite_transporte_pct=40.0, bloqueado=True, saldo=0.0),
                        talhao("050", saldo=500.0, limite_transporte_pct=90.0)])
        self.assertFalse(self._t("049").bloqueado)
        self.assertIsNone(self._t("049").dados["limite_transporte_pct"])

    def test_padrao_da_fazenda_vale_para_quem_nao_tem_limite_proprio(self):
        self.client.force_login(self.adm)
        r = self._post("/operacao/fazenda/10/", {"limite_transporte_pct": "35,5"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["bloqueados"], 1)
        self.assertTrue(self._t("049").bloqueado)          # sem limite próprio: 35,5%
        self.assertFalse(self._t("050").bloqueado)         # o próprio (90%) manda
        self.assertEqual(Fazenda.objects.get(jur_id=10).limite_transporte_pct, 35.5)
        fz = self.client.get("/api/ponte/fazendas?depois_de=0", **self.cab).json()
        self.assertEqual([(f["jur_id"], f["limite_transporte_pct"]) for f in fz["fazendas"]], [(10, 35.5)])
        self.assertEqual(self.client.get("/api/ponte/fazendas", HTTP_AUTHORIZATION="Bearer x").status_code, 401)
        montar(talhoes=[talhao("049"), talhao("050", saldo=500.0, limite_transporte_pct=90.0)])  # retrato antigo
        self.assertEqual(Fazenda.objects.get(jur_id=10).limite_transporte_pct, 35.5)
        self.assertTrue(self._t("049").bloqueado)

    def test_cria_talhao_que_aparece_na_hora_e_vai_para_o_desktop(self):
        self.client.force_login(self.adm)
        r = self._post("/operacao/fazenda/10/talhao-novo/",
                       {"talhao": " 060a ", "area_ha": "12,5", "volume_m3_ha": "200", "limite_transporte_pct": ""})
        self.assertEqual(r.status_code, 201, r.content)
        t = self._t("060A")
        self.assertEqual((t.status, t.dados["volume_m3"], t.dados["pendente"], t.bloqueado), ("EM_PE", 2500.0, True, False))
        r = self.client.get("/operacao/?fazenda=10")
        self.assertContains(r, "060A")
        self.assertEqual(r.context["t"]["talhoes"], 3)
        op = self.client.get("/api/ponte/operacao", **self.cab).json()["talhoes"]
        self.assertEqual(op[-1]["novo"], {"area_ha": 12.5, "volume_m3_ha": 200.0})
        self.assertNotIn("limite_transporte_pct", op[-1])
        # Retrato de antes do desktop criar: o talhão continua aqui.
        montar(talhoes=[talhao("049"), talhao("050", saldo=500.0, limite_transporte_pct=90.0)])
        self.assertTrue(self._t("060A").dados["pendente"])
        # Depois que o desktop cria, vale o dele (área/volume do desktop).
        montar(talhoes=[talhao("049"), talhao("050", saldo=500.0, limite_transporte_pct=90.0),
                        talhao("060A", area_ha=12.0, volume_m3=2400.0)])
        t = self._t("060A")
        self.assertNotIn("pendente", t.dados)
        self.assertEqual(t.dados["volume_m3"], 2400.0)

    def test_validacao_e_so_o_administrador(self):
        self.client.force_login(self.adm)
        url = "/operacao/fazenda/10/talhao-novo/"
        casos = [({"talhao": "049", "area_ha": 1, "volume_m3_ha": 1}, "já existe"),
                 ({"talhao": "", "area_ha": 1, "volume_m3_ha": 1}, "Informe o talhão"),
                 ({"talhao": "070", "area_ha": 0, "volume_m3_ha": 1}, "maior que zero"),
                 ({"talhao": "070", "area_ha": 1, "volume_m3_ha": -1}, "negativo"),
                 ({"talhao": "070", "area_ha": 1, "volume_m3_ha": 1, "limite_transporte_pct": 500}, "entre 1 e 300")]
        for corpo, msg in casos:
            r = self._post(url, corpo)
            self.assertEqual(r.status_code, 400, corpo)
            self.assertIn(msg, r.json()["detail"])
        self.assertEqual(self._post("/operacao/fazenda/10/", {"limite_transporte_pct": 0}).status_code, 400)
        self.client.force_login(self.ed)              # escreve no dashboard, mas não é administrador
        self.assertEqual(self._post(url, {"talhao": "070", "area_ha": 1, "volume_m3_ha": 1}).status_code, 403)
        self.assertEqual(self._post("/operacao/fazenda/10/", {"limite_transporte_pct": 50}).status_code, 403)
        self.assertEqual(self._post("/operacao/talhao/10/049/", {"limite_transporte_pct": 50}).status_code, 403)
        self.assertEqual(self._post("/operacao/talhao/10/049/", {"colhido_m3": 5}).status_code, 200)
        r = self.client.get("/operacao/")
        self.assertNotContains(r, "campo-limite")
        self.assertNotContains(r, "novo-talhao")
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/")
        self.assertContains(r, 'class="campo-op campo-limite"', count=3)   # fazenda + 2 talhões
        self.assertContains(r, 'class="btn-mini novo-talhao"', count=1)


class TemplatesTests(TestCase):
    def test_comentario_de_template_nao_quebra_linha(self):
        """{# ... #} do Django só vale numa linha: quebrado, sai como texto na
        página (aconteceu no menu e na tabela de talhões). Mais de uma linha:
        {% comment %}...{% endcomment %}."""
        from pathlib import Path
        from django.conf import settings
        ruins = []
        for arq in (Path(settings.BASE_DIR) / "templates").rglob("*.html"):
            for n, linha in enumerate(arq.read_text(encoding="utf-8").splitlines(), 1):
                if linha.count("{#") != linha.count("#}"):
                    ruins.append(f"{arq.name}:{n}")
        self.assertEqual(ruins, [])


class CarregamentoTests(TestCase):
    """Aba Carregamento: as notas apontadas, por dia e por mês, com o status
    da NF (entregue / em trânsito)."""

    def setUp(self):
        from datetime import datetime
        from django.utils import timezone
        from apontamento.models import Apontamento
        from apontamento.servicos import apontar
        from .ponte import gravar_retrato
        cargas = [carga(1, "049", volume=100.0), carga(2, "049", volume=30.0), carga(3, "050", volume=40.0)]
        montar(cargas=cargas)
        op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        fuso = timezone.get_current_timezone()
        for id_sgf, quando in ((1, datetime(2026, 11, 10, 8)), (2, datetime(2026, 11, 10, 15)),
                               (3, datetime(2026, 10, 2, 9))):
            a = apontar(op, Carga.objects.get(id_sgf=id_sgf), "049" if id_sgf < 3 else "050")
            Apontamento.objects.filter(pk=a.pk).update(apontado_em=timezone.make_aware(quando, fuso))
        # A carga de outubro chegou na FS depois: o retrato seguinte traz a NF entregue.
        cargas[2]["notas"][0].update(status="ENTREGUE", entregue_m3=41.5)
        gravar_retrato(retrato(cargas=cargas))
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)

    def test_dia_mes_talhao_e_notas_do_dia(self):
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/carregamento/", {"mes": "2026-11"})
        self.assertEqual(r.status_code, 200)
        t = r.context["total"]
        self.assertEqual((t["cargas"], t["m3"], t["transito_m3"], t["entregue_m3"]), (2, 130.0, 130.0, 0.0))
        self.assertEqual([(str(d), x["cargas"], x["m3"]) for d, x in r.context["por_dia"]],
                         [("2026-11-10", 2, 130.0)])
        meses = dict(r.context["por_mes"])
        self.assertEqual((meses["2026-11"]["m3"], meses["2026-10"]["m3"], meses["2026-10"]["entregue_m3"]),
                         (130.0, 40.0, 40.0))
        self.assertEqual(meses["2026-10"]["medido_m3"], 41.5)          # medido na entrega, não a NF (13/12)
        self.assertContains(r, "Entregue · medido (m³)")
        self.assertEqual(len(r.context["por_mes"]), 12)
        self.assertEqual([(k, x["cargas"]) for k, x in r.context["por_talhao"]], [(("AUTOMETAL III", "049"), 2)])
        r = self.client.get("/operacao/carregamento/", {"mes": "2026-11", "dia": "2026-11-10"})
        self.assertEqual([(l["nf"], l["talhao"]) for l in r.context["notas_do_dia"]], [("5001", "049"), ("5002", "049")])
        self.assertContains(r, "Notas carregadas em 10/11/2026")
        self.assertEqual([l["vol_entregue_m3"] for l in r.context["notas_do_dia"]], [None, None])
        r2 = self.client.get("/operacao/carregamento/", {"mes": "2026-10", "dia": "2026-10-02"})
        self.assertEqual([l["vol_entregue_m3"] for l in r2.context["notas_do_dia"]], [41.5])  # medido na entrega
        self.assertContains(r2, '<td data-label="Entregue (m³)">41,50</td>')
        # Compartilhar no WhatsApp: o texto do mês e o do dia, com os botões.
        tm, td = r.context["texto_mes"], r.context["texto_dia"]
        self.assertIn("*🚛 Carregamento — AUTOMETAL III*", tm)
        self.assertIn("*No mês:* 2 carga(s) · 130,0 m³ em 1 dia(s)", tm)
        self.assertIn("10/11 ter    2       130,0 m³", tm)
        self.assertIn("*🚛 Carregamento 10/11/2026 (ter) — AUTOMETAL III*", td)
        self.assertIn("🕓 08:00 · NF 5001 · talhão 049 · 100,0 m³", td)
        self.assertContains(r, 'data-compartilhar="texto-mes"')
        self.assertContains(r, 'data-compartilhar="texto-dia"')
        self.assertContains(r, "compartilhar.js")

    def test_permissao_da_aba(self):
        self.client.force_login(usuario("sem", Perfil.OPERADOR, fazendas=[10]))   # padrão: sem Carregamento
        self.assertEqual(self.client.get("/operacao/carregamento/").status_code, 403)
        self.client.force_login(usuario("ver", Perfil.OPERADOR, fazendas=[10], abas={"carregamento": "LEITURA"}))
        r = self.client.get("/operacao/carregamento/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, ">Carregamento</a>")


class CaminhaoProgramadoTests(TestCase):
    """13/12/2026: caminhão programado no LogBio. Antes de apontar, o Portal
    mostra o caminhão da viagem da nota (ou os a caminho da fazenda) e sugere
    a placa; a placa apontada fora delas fica registrada, sem recusar."""

    VEICULO = {"carreta": "TAI3I41", "transportadora": "TRANSP A LTDA", "motorista": "FULANO",
               "capacidade_m3": 110.0}

    def _montar(self, viagem=None, caminhoes=()):
        from .ponte import gravar_retrato
        from .testes_base import carga, retrato
        c1 = carga(1, "049", nota="12584")
        if viagem:
            c1["notas"][0]["viagem"] = viagem
        r = retrato(cargas=[c1, carga(2, "049", nota="12585")])
        r["caminhoes"] = list(caminhoes)
        gravar_retrato(r)

    def _cam(self, codigo, placa, nf=None, jur_id=10):
        return {"jur_id": jur_id, "codigo": codigo, "status": "Pátio Carregamento", "desde": "2026-12-13T10:12:00-04:00",
                "placa": placa, "motorista": "FULANO", "transportador": "TRANSP A", "nf": nf, "veiculo": self.VEICULO}

    def test_placa_antiga_e_mercosul_sao_a_mesma(self):
        from .logbio import mesma_placa
        self.assertTrue(mesma_placa("ABC1234", "abc-1c34"))
        self.assertFalse(mesma_placa("ABC1D23", "ABC1D24"))

    def test_vale_a_viagem_da_nota_senao_os_a_caminho_da_fazenda(self):
        from .logbio import programados
        from .models import Carga, Retrato
        self._montar(viagem={"codigo": "9", "status": "Em Carregamento", "placa": "XYZ9A87", "veiculo": self.VEICULO},
                     caminhoes=[self._cam("1", "ABC1D23"), self._cam("2", "QWE1R23", nf=99999),
                                self._cam("3", "RTY1U23", jur_id=20)])
        self.assertEqual(len(Retrato.atual().caminhoes), 3)
        p1 = programados(Carga.objects.get(id_sgf=1))
        self.assertEqual([(p["placa"], p["origem"], p["carreta"], p["capacidade_m3"]) for p in p1],
                         [("XYZ9A87", "nota", "TAI3I41", 110.0)])
        # sem viagem na nota: os da fazenda, menos o que já é de outra nota e o de outra fazenda
        self.assertEqual([p["placa"] for p in programados(Carga.objects.get(id_sgf=2))], ["ABC1D23"])
        # o LogBio já traz a NF na viagem: a nota da carga escolhe o caminhão (fora do SGF, pela chave)
        from .logbio import a_caminho
        cams = Retrato.atual().caminhoes
        self.assertEqual([(p["placa"], p["origem"]) for p in a_caminho(10, cams, notas=["099999"])],
                         [("QWE1R23", "nota")])
        self.assertEqual(sorted(p["placa"] for p in a_caminho(10, cams, todos=True)), ["ABC1D23", "QWE1R23"])

    def test_placa_fora_do_programado_aponta_e_fica_registrada(self):
        from apontamento.models import Apontamento
        from apontamento.servicos import apontar
        from acessos.models import Perfil
        from .models import Carga
        from .testes_base import usuario
        self._montar(caminhoes=[self._cam("1", "ABC1D23")])
        op = usuario("op", Perfil.OPERADOR, fazendas=[10])
        a = apontar(op, Carga.objects.get(id_sgf=1), "049", placa="RTA7B23")
        self.assertEqual((a.situacao, a.placa_logbio, a.placa_fora_logbio), (Apontamento.CONFIRMADO, "ABC1D23/TAI3I41", True))
        self.assertEqual((a.para_ponte()["placa_logbio"], a.para_ponte()["placa_fora_logbio"]), ("ABC1D23/TAI3I41", True))
        b = apontar(op, Carga.objects.get(id_sgf=2), "049", placa="ABC1D23")
        self.assertFalse(b.placa_fora_logbio)
        # relatório de carregamento marca a divergência
        self.client.force_login(usuario("adm", Perfil.ADMINISTRADOR, todas=True))
        dia = a.apontado_em.astimezone().date().isoformat()
        r = self.client.get("/operacao/carregamento/", {"mes": dia[:7], "dia": dia})
        self.assertContains(r, 'title="Programado no LogBio: ABC1D23/TAI3I41">≠ LogBio ABC1D23/TAI3I41</span>', count=1)
        self.assertIn("RTA7B23 (≠ LogBio ABC1D23/TAI3I41)", r.context["texto_dia"])        # e no WhatsApp

    def test_placa_da_carreta_tambem_vale(self):
        """Foto de trás do caminhão mostra a placa da carreta: não é divergência."""
        from .logbio import conferir
        progs = [{"placa": "ABC1D23", "carreta": "TAI3I41"}, {"placa": "XYZ9A87", "carreta": ""}]
        self.assertEqual(conferir("TAI3I41", progs), ("ABC1D23/TAI3I41, XYZ9A87", False))
        self.assertEqual(conferir("tai-3841", progs)[1], False)         # carreta no formato antigo
        self.assertEqual(conferir("XYZ9A87", progs)[1], False)
        self.assertEqual(conferir("RTA7B23", progs)[1], True)
        self.assertEqual(conferir("", progs)[1], False)

    def test_sem_logbio_nao_avisa(self):
        from apontamento.servicos import apontar
        from acessos.models import Perfil
        from .models import Carga
        from .testes_base import usuario
        self._montar()
        a = apontar(usuario("op", Perfil.OPERADOR, fazendas=[10]), Carga.objects.get(id_sgf=1), "049", placa="RTA7B23")
        self.assertEqual((a.placa_logbio, a.placa_fora_logbio), ("", False))

    def test_tela_de_apontar_e_app_de_campo_mostram_o_caminhao(self):
        from acessos.models import Perfil
        from .testes_base import usuario
        self._montar(caminhoes=[self._cam("1", "ABC1D23")])
        self.client.force_login(usuario("op", Perfil.OPERADOR, fazendas=[10]))
        r = self.client.get("/apontamento/carga/1/")
        self.assertContains(r, 'id="logbio"')
        self.assertContains(r, "caminhao_logbio.js")
        self.assertEqual(r.context["programados"][0]["placa"], "ABC1D23")
        d = self.client.get("/campo/dados/").json()
        c = next(x for x in d["cargas"] if x["id_sgf"] == 1)
        self.assertEqual((c["programados"][0]["placa"], c["programados"][0]["motorista"]), ("ABC1D23", "FULANO"))
        self.assertEqual(d["fazendas"][0]["caminhoes"][0]["carreta"], "TAI3I41")
        self.assertIn("caminhao_logbio.js", self.client.get("/sw.js").content.decode())


class NotasPendentesTests(TestCase):
    """13/12/2026: notas não entregues pela causa provável, só o
    Administrador; o motivo vem do desktop em cada nota (`pista`)."""

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone

        def com(c, motivo=None, texto="", **nota):
            c["notas"][0].update(nota)
            if motivo:
                c["notas"][0]["pista"] = {"motivo": motivo, "texto": texto, "filial": nota.pop("filial", "")}
            return c
        recente = carga(7, "049")
        recente["data_carregamento"] = (timezone.now() - timedelta(days=2)).isoformat()
        sem_nf = carga(6, "049")
        sem_nf["notas"] = []
        montar(cargas=[
            com(carga(1, "049"), "ENTRADA_SEM_VOLUME", "Entrada só fiscal (volume 0) — nota de complemento"),
            com(carga(2, "049"), "SEM_ENTRADA", "Sem entrada na ZCP015 (destino previsto: NUB)"),
            com(carga(3, "050"), "SEM_MEDICAO", "Sem linha na Medição Clientes", tipo="CLIENTE"),
            com(carga(4, "049", volume=12.37)),                                  # quebrado, sem pista
            com(carga(5, "049"), status="ENTREGUE"),                            # entregue: fora
            sem_nf, recente])
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)

    def test_so_o_administrador(self):
        from acessos.models import ESCRITA
        sup = usuario("sup", Perfil.OPERADOR, fazendas=[10], abas={"dashboard": ESCRITA})
        self.client.force_login(sup)
        self.assertEqual(self.client.get("/operacao/notas-pendentes/").status_code, 403)
        self.assertNotContains(self.client.get("/operacao/"), "/operacao/notas-pendentes/")
        self.client.force_login(self.adm)
        self.assertContains(self.client.get("/operacao/"), "/operacao/notas-pendentes/")

    def test_agrupa_pela_causa_e_so_as_carregadas_ha_mais_dias(self):
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/notas-pendentes/")
        self.assertEqual(r.status_code, 200)
        causas = {l["carga"].id_sgf: l["causa"] for l in r.context["linhas"]}
        self.assertEqual(causas, {1: "COMPLEMENTO", 2: "SEM_ENTRADA", 3: "SEM_MEDICAO", 4: "COMPLEMENTO",
                                  6: "SEM_NOTA"})
        self.assertEqual([(k, n) for k, _r, _e, _c, n, _m in r.context["resumo"]],
                         [("COMPLEMENTO", 2), ("SEM_ENTRADA", 1), ("SEM_MEDICAO", 1), ("SEM_NOTA", 1)])
        self.assertContains(r, "destino previsto: NUB")
        self.assertContains(r, "Volume quebrado (12.37 m³)")
        todas = self.client.get("/operacao/notas-pendentes/", {"dias": 0}).context["linhas"]
        self.assertIn(7, [l["carga"].id_sgf for l in todas])                  # a recente, com dias=0
        so = self.client.get("/operacao/notas-pendentes/", {"causa": "SEM_ENTRADA"}).context["linhas"]
        self.assertEqual([l["carga"].id_sgf for l in so], [2])
        x = self.client.get("/operacao/notas-pendentes/", {"formato": "xlsx"})
        self.assertEqual(x.status_code, 200)
        self.assertIn("spreadsheetml", x["Content-Type"])

    def test_carimba_as_marcadas_e_nao_a_apontada(self):
        from apontamento import servicos
        from apontamento.models import Complemento
        servicos.apontar(usuario("op", Perfil.OPERADOR, fazendas=[10]), Carga.objects.get(id_sgf=2), "049")
        self.client.force_login(self.adm)
        r = self.client.get("/operacao/notas-pendentes/")
        pode = {l["carga"].id_sgf: l["pode_carimbar"] for l in r.context["linhas"]}
        self.assertEqual((pode[1], pode[2]), (True, False))
        r = self.client.post("/operacao/notas-pendentes/?dias=15", {"id_sgf": ["1", "4", "2"]})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(sorted(Complemento.objects.filter(ativo=True).values_list("carga__id_sgf", flat=True)), [1, 4])
        linhas = self.client.get("/operacao/notas-pendentes/").context["linhas"]
        self.assertNotIn(1, [l["carga"].id_sgf for l in linhas])
