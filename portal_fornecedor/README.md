# Portal do Fornecedor

Projeto Django separado do app desktop (`../core`) e do Portal de Campo (`../online`). Tem endereço, banco e serviço próprios.

Aqui a FS publica o relatório mensal de cada fornecedor. O fornecedor abre, assina com certificado digital ICP-Brasil ou contesta, e tudo fica no histórico. O fluxo substitui o envio de PDF por e-mail e a devolução assinada por e-mail.

## Quem usa

| Perfil | O que faz |
|---|---|
| **Fornecedor** (externo) | Vê só os documentos do próprio BP. Abre, baixa, envia o PDF assinado ou contesta. Entra por convite: o portal manda por e-mail um link que vale uma vez, por 7 dias, onde ele cria a própria senha. O login é o e-mail. |
| **Equipe FS** | Painel do mês (fornecedor × documento), assinaturas em análise, contestações, fornecedores e convites. Criada só pela linha de comando: `manage.py criar_equipe email "Nome"`. |

## Fluxo de um documento

```
desktop publica ──► Não aberto ──(fornecedor abre o PDF)──► Visto
                                                       │
       documento que pede assinatura ──────────────────┤
                                                       ▼
  envia o PDF assinado:                      "Não concordo" + texto ──► Contestado
    conferido sozinho ──► Assinado                      │ equipe responde
    algo a confirmar  ──► Em análise ─(equipe)─► Assinado ou volta a Visto
    sem assinatura/alterado ──► recusado na hora, com o motivo
```

- **O que pede assinatura** é definido em `core/services/ponte_fornecedor.py::EXIGE_ASSINATURA`. Desde 26/11/2026, **todos** pedem assinatura: Recebimento e Faturamento, Financeiro e Bonificação. Um tipo novo que não esteja na lista também pede. O portal ainda aceita documento só "para conhecimento" (abrir basta, fica "Ciente"), caso algum tipo volte a ser assim.
- **Visto** é a primeira vez que o PDF é aberto pelo fornecedor. A equipe abrindo não conta. No celular, conta ao tocar em "Abrir o PDF".
- **Republicar** com o mesmo conteúdo não muda nada, porque o PDF é gerado byte a byte igual (`_pdf_estavel` no desktop). Com conteúdo diferente, sai a versão seguinte e a anterior fica como "Substituído" no histórico, com a assinatura que tinha. A tela avisa quando a versão nova substitui uma já assinada.

## Duas formas de assinar

Na tela do documento, o fornecedor escolhe:

- **Assinar aqui** (`relatorios/assinatura_web.py` + `static/assinar.js`), com o certificado **A1** (arquivo .pfx/.p12). O navegador não acessa os certificados instalados no Windows, então a pessoa escolhe o arquivo e digita a senha. No Edge e no Chrome, o arquivo é lembrado (só a senha da próxima vez). A **chave nunca sai do navegador**: o servidor recebe só o certificado, acrescenta ao PDF uma **página de assinatura** (o relatório fica intacto no começo) e devolve os atributos a assinar; o navegador assina (RSA, SHA-256, `static/vendor/forge-1.3.1.min.js`) e devolve só a assinatura. O resultado passa pela mesma conferência abaixo.
- **Assinar no Adobe**: baixa o PDF, assina no Adobe (certificado instalado, token, cartão ou nuvem) e arrasta o PDF assinado de volta.

Levantamento de 29/11/2026: os relatórios assinados de 2026 usaram todos certificado A1, pelo Adobe.

## Conferência da assinatura (`relatorios/assinatura.py`)

O fornecedor assina no computador dele, no programa que já usa (Adobe, Assinador SERPRO, o programa do token). A assinatura PAdES é **acrescentada** ao fim do arquivo, então o PDF publicado é, byte a byte, o começo do PDF assinado. É isso que prova que ele assinou exatamente o que foi publicado.

**Só é aceita sozinha quando tudo se confirma:**
1. o publicado é o começo do assinado;
2. a assinatura cobre o publicado inteiro;
3. a assinatura está íntegra (pyHanko);
4. o certificado encadeia numa AC Raiz da ICP-Brasil (`relatorios/raizes_icp/`);
5. o CNPJ do certificado é o do fornecedor, ou a mesma raiz de CNPJ (outra filial). No fornecedor pessoa física, vale o CPF.

**Recusada na hora:**
- arquivo que não é PDF;
- PDF sem assinatura;
- assinatura quebrada, ou seja, o arquivo foi alterado depois de assinado.

**Vai para análise da equipe:**
- arquivo regravado;
- e-CPF de representante num fornecedor PJ;
- cadeia não confirmada;
- fornecedor sem CNPJ/CPF no cadastro;
- portal sem o pyHanko;
- erro inesperado na conferência.

Nunca se aceita por omissão.

No servidor (`PORTAL_DEBUG=0`), o portal não sobe sem o pyHanko.

## Ponte com o desktop

A base do desktop fica na rede da FS, que a internet não alcança, por isso quem chama é sempre o desktop. Ele chama por HTTPS, com `Authorization: Bearer <PORTAL_PONTE_TOKEN>`:

```
desktop ── POST /api/ponte/publicar ──────────► portal   PDFs do mês de UM fornecedor (base64 + gzip)
desktop ◄─ GET  /api/ponte/situacao?depois_de ─ portal   o que mudou depois do seq N
desktop ◄─ GET  /api/ponte/assinatura/<id> ──── portal   PDF assinado → pasta da base na rede
desktop ── POST /api/ponte/convite ───────────► portal   link de primeiro acesso
```

No desktop, tudo fica em **Gestão de Contratos → Acompanhamento**, com UM mês escolhido no período:
- **"Publicar no portal"** no modal de envio de um fornecedor. Publica os mesmos PDFs do e-mail, com as mesmas opções de bonificação e financeiro.
- **"⇪ Publicar todos no portal"** publica todos os fornecedores do filtro. Inclui a bonificação quando há bônus apurado e o financeiro do período.
- **Selo "Portal: …"** em cada fornecedor. Clicando nele, aparece o detalhe e o **convite**: o portal manda o e-mail com o link (variáveis `PORTAL_EMAIL_*`); se não conseguir, o desktop abre o e-mail no Outlook já com o link.
- **PDF assinado:** o desktop baixa e arquiva em `<pasta da base>/Portal do Fornecedor/Assinados/AAAA-MM/`.

A configuração do desktop é o arquivo `portal_fornecedor.json` na pasta da base da rede, com `{"url": "https://...", "token": "..."}`. Ele vale para todas as máquinas. Também dá para usar as variáveis `BIOMASSA_PORTAL_FORNECEDOR_URL` e `BIOMASSA_PORTAL_FORNECEDOR_TOKEN`. A chave nunca vai para o código nem para o git.

## Rodar em desenvolvimento

```
cd portal_fornecedor
python manage.py migrate
python manage.py criar_equipe voce@fs.agr.br "Seu Nome"
python manage.py runserver 127.0.0.1:8770
python manage.py test          # suíte do portal
```

Em dev, a chave da ponte é `dev-ponte-fornecedor`.

## Publicar no servidor

```
python portal_fornecedor/deploy/empacotar.py        # gera deploy/pacotes/fornecedor_*.tar.gz
scp ... && sudo bash instalar.sh fornecedor_*.tar.gz
```

O instalador:
- cria o serviço `portal-fornecedor` (porta 8010), o banco `portal_fornecedor` e `/etc/portal-fornecedor.env`;
- configura o HTTPS pelo Caddy, com cada site num arquivo em `/etc/caddy/sites/`;
- agenda backup diário de 30 dias.

Ele pode ir na mesma máquina do Portal de Campo. Sem `DOMINIO`, o endereço é `fornecedor.<ip>.sslip.io`, só para demonstração. Para valer, use um domínio da empresa: `sudo DOMINIO=fornecedor.exemplo.com.br bash instalar.sh ...`.

Os termos de uso (`templates/contas/termos.html`) são uma **minuta**: revisar com o Jurídico antes de pôr no ar.
