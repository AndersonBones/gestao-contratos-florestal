"""
Cadastra em massa o CNPJ/CPF dos clientes a partir de uma planilha com as
colunas "Cliente Recebedor" (BP) e "CNPJ".

O Excel guarda o CNPJ como número e perde o zero à esquerda (02.003.402/...
vira 2003402002542): o número é completado com zeros até 14 dígitos (CNPJ)
ou 11 (CPF), e só entra se os dígitos verificadores conferirem.

Só atualiza clientes que já existem (pelo BP); BP que não está cadastrado é
listado e fica de fora.

    python manage.py importar_cnpj_clientes media/clientes.xlsx [--simular]
"""
import pandas as pd
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.db_router import alias_escrita
from core.models import Cliente, normalizar_cnpj_cpf


def documento_da_planilha(valor):
    """CNPJ/CPF da célula, com os zeros à esquerda devolvidos; None se não
    der um documento válido."""
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return None
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    digitos = "".join(ch for ch in str(valor) if ch.isdigit())
    if not digitos:
        return None
    candidatos = [digitos] if len(digitos) in (11, 14) else []
    candidatos += [digitos.zfill(n) for n in (14, 11) if len(digitos) < n]
    for c in candidatos:
        try:
            return normalizar_cnpj_cpf(c)
        except ValidationError:
            continue
    return None


class Command(BaseCommand):
    help = "Cadastra o CNPJ/CPF dos clientes (pelo BP) a partir de uma planilha."

    def add_arguments(self, parser):
        parser.add_argument("arquivo")
        parser.add_argument("--simular", action="store_true", help="Mostra o que mudaria, sem gravar.")

    def handle(self, arquivo, simular=False, **opts):
        try:
            df = pd.read_excel(arquivo, dtype=object)
        except (OSError, ValueError) as e:
            raise CommandError(f"Não foi possível ler {arquivo}: {e}")
        colunas = {str(c).strip().lower(): c for c in df.columns}
        col_bp = colunas.get("cliente recebedor") or colunas.get("bp")
        col_doc = colunas.get("cnpj") or colunas.get("cnpj/cpf") or colunas.get("cpf")
        if col_bp is None or col_doc is None:
            raise CommandError(f"A planilha precisa das colunas 'Cliente Recebedor' (ou 'BP') e 'CNPJ'. "
                               f"Achei: {list(df.columns)}")

        clientes = {c.bp: c for c in Cliente.objects.using(alias_escrita())}
        novos, trocados, iguais, invalidos, sem_cadastro, repetidos, nao_bp = [], [], [], [], [], [], []
        vistos = {}
        for _, linha in df.iterrows():
            bruto = str(linha[col_bp] if linha[col_bp] is not None else "").strip()
            if bruto.endswith(".0"):
                bruto = bruto[:-2]
            if not bruto or bruto.lower() == "nan":
                continue
            if not bruto.isdigit():          # ex.: 404I é centro da FS Florestal, não BP
                nao_bp.append(bruto)
                continue
            bp = str(int(bruto))   # BP sem zero à esquerda, como no cadastro
            doc = documento_da_planilha(linha[col_doc])
            if doc is None:
                invalidos.append((bp, linha[col_doc]))
                continue
            if bp in vistos:                 # BP repetido na planilha: vale a 1ª linha
                if vistos[bp] != doc:
                    repetidos.append((bp, vistos[bp], doc))
                continue
            vistos[bp] = doc
            c = clientes.get(bp)
            if c is None:
                sem_cadastro.append(bp)
            elif c.cnpj_cpf == doc:
                iguais.append(bp)
            elif c.cnpj_cpf:
                trocados.append((c, c.cnpj_cpf, doc))
            else:
                novos.append((c, doc))

        if not simular:
            with transaction.atomic(using=alias_escrita()):
                for c, doc in novos:
                    Cliente.objects.using(alias_escrita()).filter(pk=c.pk).update(cnpj_cpf=doc)
                for c, _antes, doc in trocados:
                    Cliente.objects.using(alias_escrita()).filter(pk=c.pk).update(cnpj_cpf=doc)

        w = self.stdout.write
        w(("SIMULAÇÃO — nada foi gravado.\n" if simular else "") +
          f"{len(novos)} cliente(s) com CNPJ/CPF cadastrado agora; {len(trocados)} com o CNPJ/CPF trocado; "
          f"{len(iguais)} já estavam iguais.")
        for c, antes, doc in trocados:
            w(f"  trocado  BP {c.bp} {c.nome}: {antes} -> {doc}")
        if sem_cadastro:
            w(f"{len(sem_cadastro)} BP(s) da planilha sem cliente cadastrado (ficaram de fora): "
              f"{', '.join(sem_cadastro)}")
        if nao_bp:
            w(f"{len(nao_bp)} código(s) que não são BP (ficaram de fora): {', '.join(nao_bp)}")
        if invalidos:
            w(f"{len(invalidos)} linha(s) com CNPJ/CPF inválido (ficaram de fora): "
              + ", ".join(f"BP {bp} ({v})" for bp, v in invalidos))
        if repetidos:
            w(f"{len(repetidos)} BP(s) repetidos com documentos diferentes (ficou o primeiro): "
              + ", ".join(f"BP {bp} ({a} x {b})" for bp, a, b in repetidos))
