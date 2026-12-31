# Portal de Campo (aplicação online)

Projeto Django separado do app desktop (`../core`). Ele tem banco próprio e roda no domínio da aplicação. Tem quatro módulos:

| Módulo | Endereço |
|---|---|
| **Dashboard**: Operação de Colheita | `/operacao/` |
| **Acessos e responsabilidades** | `/acessos/` |
| **Apontamento**: confirmação do talhão de cada carga do SGF | `/apontamento/` |
| **Tickets de descarga**: a transportadora lança o ticket da descarga das notas de cliente | `/descarga/` |

## Perfis e abas

- **Administrador:** acesso total, com escrita em todas as abas e em todas as fazendas. Não pode ser restringido, para sempre haver alguém capaz de liberar acesso aos outros.
- **Operador:** só as abas escolhidas no cadastro, cada uma com o nível **Leitura** ou **Escrita**, e só nas fazendas dele. Um operador novo vem com Apontamento (escrita) e Meus apontamentos (leitura).
- **Transportadora:** usuário externo. Só a aba Tickets de descarga, com escrita, e só as notas de cliente das cargas que a transportadora dele levou (nome da transportadora no SGF, escolhido no cadastro). Não vê fazendas, dashboard nem apontamento.

| Aba | Leitura | Escrita |
|---|---|---|
| Dashboard | vê a operação | edita **colhido, arrastado e estoque** de cada talhão, direto na tabela |
| Apontamento | vê a fila de cargas | confirma ou corrige o talhão |
| Meus apontamentos | os que ele fez | — |
| Aprovações | vê só as solicitações que ele mesmo fez e a decisão de cada uma | vê as das fazendas dele, aprova ou reprova e recebe a notificação |
| Tickets de descarga | vê as notas e os tickets | lança e corrige o ticket (data/hora, peso líquido ou medição e, se tiver, o comprovante) |
| Acessos | vê os usuários | cadastra e edita **operadores**. Não mexe em administrador nem no próprio acesso. |

Meus apontamentos tem filtro por dia e por situação, com paginação de 30.

## Como os dados chegam

A base do desktop fica na rede da empresa, e a internet não chega até ela. Por isso quem fala é o **desktop**: ele envia e busca os dados por HTTPS, com uma chave no cabeçalho. Nenhuma conexão entra na rede.

```
desktop ── POST /api/ponte/retrato ─────────────► online   (colheita calculada + cargas do SGF com as notas)
desktop ◄─ GET  /api/ponte/apontamentos?depois_de  online   (talhão confirmado/corrigido + decisão do administrador)
desktop ◄─ GET  /api/ponte/operacao?depois_de      online   (colhido, arrastado e estoque editados no campo)
desktop ◄─ GET  /api/ponte/tickets?depois_de       online   (ticket de descarga das notas de cliente)
```

- **O cálculo é feito no desktop:** `core/views/florestal.py::dados_colheita` calcula, e o online só mostra. Por isso os números são idênticos nas duas pontas.
- **Uma carga apontada em talhão diferente** fica *aguardando aprovação*. Os administradores e os operadores com escrita em Aprovações na fazenda recebem uma notificação. Se a carga é **aprovada**, ela passa a contar no talhão apontado, também no desktop (`ApontamentoCampo`). Se é **reprovada**, continua valendo o talhão do SGF.
- **O volume da carga é o da nota fiscal.** O caminhão só é medido na entrega.
- **Colhido, arrastado e estoque são da aplicação online.** São editados no dashboard e vão para o desktop pela ponte (`GET /api/ponte/operacao`). No desktop, eles ficam só para leitura nos talhões que já existem. Ao salvar o JUR, os valores atuais são mantidos.
- **Talhão bloqueado** (chegou ao limite de transporte) não pode ser escolhido. Também não pode ser escolhido um talhão em que o volume da nota não cabe no saldo até o bloqueio. Se o próprio talhão do SGF já estiver bloqueado, a carga vai para o administrador.

No desktop, a ponte roda com `python manage.py ponte_online [sincronizar|publicar|buscar]`. Ela busca os apontamentos e depois publica o retrato. Configuração:

- variáveis `BIOMASSA_ONLINE_URL` e `BIOMASSA_ONLINE_TOKEN`; ou
- `ponte_online.json` na pasta da base da rede: `{"url": "https://...", "token": "..."}`. Essa opção vale para todas as máquinas.

## Tickets de descarga

A nota de cliente só fechava no desktop com a planilha Medição Clientes, que chega com atraso. Agora a transportadora lança o ticket da balança do cliente logo depois de descarregar:

- **O que entra:** data/hora da descarga, a medição (m³) **ou** o peso líquido (t) e a foto do ticket, com a data/hora e, se o celular der, a localização gravadas na foto (o mesmo carimbo da foto da placa). Desde 21/11/2026 a localização é opcional: sem ela, a foto sai carimbada com "Localização não obtida". Peso acima de 80 t ou medição acima de 250 m³ é recusado, para pegar kg digitado no lugar de t. O nº do ticket não é pedido (21/11/2026).
- **Comprovante (22/11/2026):** obrigatório no lançamento; o que varia é a forma de enviar: a foto pela câmera guiada ou um arquivo anexado: JPEG, PNG, WebP ou PDF (a foto da galeria do iPhone chega como JPEG, o Safari converte), até 15 MB. A imagem vira o JPEG carimbado; o PDF é guardado como veio, sem carimbo, e a leitura usa a 1ª página (`leitura.abrir_comprovante`, pypdfium2 a 200 dpi). Outro tipo de arquivo é recusado. Na correção, sem arquivo novo fica o anterior. Na lista de lançados aparece "foto" ou "PDF".
- **Medição ou peso:** vem do desktop na nota (`unidade`). Vale o cadastro do cliente (campo **Ticket de descarga**); sem cadastro, vale a unidade do material da ZSD033N. Exemplo: a NEOVIA compra em m³, mas pesa em kg, então fica como **Peso** no cadastro. Nota de retrato antigo, sem a unidade, aceita os dois.
- **Quais notas:** as de cliente externo ainda sem a planilha. Um ticket por nota. Dá para corrigir enquanto a planilha não chegar.
- **No desktop:** com o ticket e sem a planilha, a nota conta como **entregue pelo volume do ticket** (status `TICKET`). Só com o peso, a tonelada vira m³ pelo fator do JUR; sem fator, a nota continua em aberto. Quando a planilha chega, vale ela, e a diferença entre a planilha e o ticket aparece na aba **Descarga Clientes** da Operação de Colheita.
- Como a nota com ticket passa a contar como entregue, a carga sai da fila de Apontamento da fazenda, do mesmo jeito que acontece quando a planilha chega.

### Leitura do ticket pela foto

Ao escolher a foto, a tela envia uma cópia (2400 px) para `descarga/carga/<id>/nf/<nota>/ler/`. O servidor lê com OCR local (`descarga/leitura.py`, RapidOCR PP-OCRv5) e devolve os campos para **pré-preencher**. Nada é gravado: quem lança é a pessoa, depois de conferir.

- **Sem modelo por cliente.** A leitura procura rótulos e padrões que todo ticket tem e só devolve um valor quando ele se confirma:
  - **peso:** bruto − tara = líquido. A conta fecha nos dois sentidos; o rótulo "líquido"/"recebido" decide, e sem rótulo vale o maior;
  - **metragem da Bunge:** o total escrito à mão vale se bater com [(E/2)+A]×L×C. Sem a fórmula para conferir, só vale se ficar a até 15% do volume da nota;
  - **data:** a do rótulo do ticket ("DATA:", "Data/Hora entrada/saída", "Data da Pesagem"), entre a emissão da nota e 20 dias depois. Detalhes em "Data, placa e comprovante na frente".
- **O que não se confirma fica em branco.** Campo preenchido pela foto fica verde, com o selo "lido do ticket". A leitura nunca passa por cima do que já foi digitado.
- **Nota e placa:** a tela avisa se a NF da carga **não** aparece no ticket (foto do ticket errado). A placa lida no ticket é comparada com a placa da foto do apontamento. A placa que vem do SGF é **fictícia**, então o Portal não a mostra nem compara com ela. Antes do apontamento, o caminhão aparece como ícone + transportadora; depois, aparece a placa real lida na foto (22/11/2026).
- **Modelos:** ficam em `descarga/modelos/` (13 MB) e vão junto com a pasta. O servidor não baixa nada; o proxy bloquearia o download.
- **Barra de progresso (22/11/2026)** no ticket, na foto de perto e na placa (`static/progresso_envio.js`). Primeiro mostra o envio real da foto, até 40%. Depois mostra a leitura pelo tempo típico (ticket 12 s, de perto 6 s, placa 3 s), cada vez mais devagar, até no máximo 95%. Completa quando a resposta chega. Se demorar muito mais que o típico (fila no servidor), avisa que o servidor está ocupado.
- **Servidor:** uma leitura por vez (trava), cerca de 400 MB de memória e 10 a 30 s por foto na CPU. Se a leitura falhar, a tela pede para digitar.

### Data, placa e comprovante na frente (22/11/2026)

Medido em tickets reais com gabarito da Medição Clientes: 80 da Bunge e 100+ dos outros clientes. Avaliação em `leitura.campos()`, sem OCR novo.

- **Data:** na Bunge, foram de 22 para 38 certas, e as erradas caíram de 10 para 2. Nos outros clientes, de 48 para 52 certas.
  - **Data com rótulo:** a data ao lado ou embaixo do rótulo do ticket ("DATA:", "Data/Hora entrada/saída", "Data da Pesagem"). Na leitura do manuscrito, aceita:
    - espaços: "24 /08 / 26";
    - a barra lida como 1: "09106/26";
    - a barra que falta: "2408/26" ou "30 /06 0026";
    - o 0 lido como 9 e o ano trocado: "24/98/76".

    Fica a data mais repetida.
  - **Sem rótulo:** a data completa mais recente, fora dos campos da NF.
  - **A emissão da NF nunca é a descarga.** Era o erro mais comum, porque a regra antiga pegava a 1ª data do ticket, que é a do canhoto. Se só houver a emissão, a data fica em branco.
  - **Data e hora em campos separados (22/11/2026).** Na Bunge, na Neovia e nas NFS, a data costuma sair sem a hora (28 de 41 datas achadas nesses três clientes). Com o campo único, a data lida não entrava. Agora a data entra e a tela pede só a hora.
  - **Data fora do período da NF:** quando nada cai entre a emissão e 20 dias depois, a data que o ticket traz volta em `data_fora_nf`. A tela avisa que é ticket de outra nota e não preenche. Sem data nenhuma, a tela também avisa.
- **Placa:** achada em 49 de 80 tickets da Bunge, contra 23 antes.
  - **No formulário, à mão:** a placa vem depois de "PLACA:" e cada caractere é corrigido pela posição: 3 letras, 1 número, letra ou número, 2 números. Por exemplo, "UAT-7CS0" vira UAT7C50 e "+BY2 C32" vira TBY2C32. "RECEBIMENTO" não vira placa.
  - **No comprovante impresso:** o valor vem embaixo do rótulo "Placa".
  - **"PLACA DO VEÍCULO" da DANFE:** vem do SGF (fictícia) e não é lida pelo rótulo.
- **Placa confere** (`placa_confere`): a placa da foto do carregamento é procurada no ticket tolerando as trocas do OCR (S=5, O=0, I=1, B=8…) e 1 caractere diferente. Confirmou 8 de 9 placas conhecidas, contra 3 antes. Deu "confere" falso em 0,26% das comparações com placas da mesma frota.
- **Comprovante na frente** (o "Registro de Peso" impresso da balança sobre o formulário): ele traz "metragem 113,62", a data/hora de entrada e saída e a placa.
  - A metragem impressa vale também com o valor na caixa ao lado do rótulo.
  - O mesmo valor lido em dois lugares longe um do outro (manuscrito e impresso) é confiança alta.
  - Um único número com cara de metragem no ticket é confiança média.
  - Resultado na Bunge: 55 certas (18 em alta, **nenhuma errada em alta**), contra 52 (10 em alta).
- **O que falta:** a letra miúda do comprovante às vezes sai trocada ("113,62" lido "122,62"). Uma 2ª leitura com zoom ao lado dos rótulos foi testada, mas custou de 5 a 9 s por recorte e ficou de fora.

### Câmera guiada e medição (22/11/2026)

- **Câmera guiada** (`static/camera_guiada.js`): no ticket, o alvo de foto abre a câmera com um retângulo e orientação ao vivo, cerca de 4 análises por segundo.
  - **O que diz:** "Aproxime", "Afaste um pouco", "Centralize o ticket", "Segure firme", "Pouca luz". Com pouca luz, liga a lanterna se o aparelho tiver.
  - **Como acha o papel:** separa o papel claro do fundo (limiar de Otsu). Sem contraste com o fundo (papel em mesa branca), só a luz e a nitidez contam.
  - **Foto automática:** com tudo certo por cerca de 1 s, o retângulo fica verde e a foto é tirada sozinha, em resolução cheia (`ImageCapture.takePhoto`) no Android; nos outros aparelhos, com o quadro do vídeo. "Tirar agora" e "Usar a câmera do celular" ficam sempre disponíveis.
  - **Calibrar num aparelho:** `?diag=1` na URL mostra os números (luz, nitidez, papel).
- **Foto de perto:** quando a foto inteira não dá a medição ou o peso, aparece o botão "Fotografar de perto…", com um retângulo baixo e largo. A foto vai para o mesmo endpoint com `campo=volume|peso` (`leitura.ler_campo`) e não substitui a foto do ticket.
- **Medição da Bunge (regra de 22/11/2026):** em 80 tickets reais, os acertos foram de 18 para 51.
  - **Confiança alta** (nenhum errado nos 80): o impresso da balança ("… metragem 117,18"), ou o total escrito batendo com [(E/2)+A]×L×C.
  - **Confiança média** ("confira"): o total escrito na faixa da nota, que é −8% a +25% do volume (98% das 960 medições da Bunge), ou a fórmula na faixa. O "(m³)" lido como "(my)"/"(rm2)" é descartado, e o ")" ou "|" manuscrito vira 1.
  - **Na tela:** a confiança média aparece em amarelo ("lido do ticket — confira"); a alta, em verde.

### Conferência e foto ruim (22/11/2026)

- **Conferir antes de lançar.** Três situações pedem que a pessoa marque "Conferi" antes de lançar:
  - a NF da carga não aparece no ticket;
  - o ticket é de outro cliente. A leitura reconhece Bunge e ADM pelo formulário, e Neovia e LDC pelo nome; a Gelnex não imprime o nome e não é acusada;
  - a medição está a mais de 20% do volume da nota.

  O que foi confirmado fica em `alerta_leitura`. Na lista de lançados, esses tickets aparecem com o selo "conferir".
- **Foto repetida.** A mesma foto (sha256 do arquivo enviado) não vale para uma nota de outra carga. Na mesma carga vale: um ticket às vezes cobre duas NFs.
- **Foto ruim.** `static/qualidade_foto.js` mede no celular, numa cópia de 640 px:
  - **Tremida:** a nitidez (variância do Laplaciano, só na parte iluminada) abaixo de 120.
  - **Escura:** o brilho das partes mais claras (percentil 90, não a média) abaixo de 70.
  - **Calibração:** feita com 60 tickets e 7 placas reais, mais versões noturnas simuladas, porque não há foto noturna real na pasta: o WhatsApp apaga a hora.
  - **Calibração:** feita com 60 tickets e 7 placas reais. No Edge, pegou 32 de 32 tremidas e 31 de 32 escuras, sem acusar nenhuma boa.
  - **No ticket:** a tela oferece "Tirar outra" ou "Usar assim mesmo"; usar assim mesmo entra na conferência.
  - **Na placa:** a foto é enviada assim mesmo e a tela diz para tirar outra.
  - **À noite (22/11/2026):** com flash, a foto não é acusada (19 de 20 tickets e 7 de 7 placas) e o valor do ticket é lido. Sem flash, o ticket é acusado de escuro e o servidor realça o brilho antes de ler (`leitura.realcar_se_escura`). A placa lê bem no escuro (7 de 7), então nela não há aviso de escura. A NF pode não ser achada à noite, porque o canhoto fica na borda que o flash não alcança; isso só pede o "Conferi".

## Foto da placa (apontamento)

O operador tira a foto da placa do caminhão no apontamento, e ela é obrigatória (`ONLINE_EXIGE_FOTO=1`).

- **Câmera:** a foto é tirada pela câmera dentro do app, que mede a luz e **liga o flash/lanterna sozinha no escuro** (Android/Chrome). O botão 💡 liga e desliga. No iPhone, onde o navegador não controla o flash, use "📱 Câmera do celular".
- **Localização e data/hora gravadas na foto:** o GPS do aparelho vai junto com a foto. O servidor grava a localização e a data/hora **no EXIF** (GPS e DateTimeOriginal) e **impressas numa faixa** da imagem, que continua visível mesmo se a foto for repassada. Vale a hora do servidor; a do aparelho também fica guardada. A localização é registro, não condição: sem ela (GPS negado, desligado ou sem sinal) a foto é aceita, a placa é lida do mesmo jeito e a foto fica marcada "sem localização" (o celular espera até 6 s pela localização antes de enviar).
- **Leitura da placa:** o [fast-alpr](https://github.com/ankandrew/fast-alpr) (MIT) roda no próprio servidor, em ONNX, só com o processador: detector `yolo-v9-s-608` + leitor `cct-s-v2`. Lê a foto inteira e, se não resolver, recortes dela (centro e faixas), ficando com a placa mais votada — placa pequena na foto (caminhão longe) só aparece nos recortes. De 0,3 a 1,5 s por foto. Os modelos (≈33 MB) baixam uma vez para o cache (o servidor precisa de acesso ao GitHub na primeira foto). A foto sobe com até 2048 px no lado maior. A placa lida preenche o campo.
- **Validação da placa:** só aceita o formato antigo (ABC1234) ou Mercosul (ABC1D23). O que a foto lê tem as trocas O↔0, I↔1… corrigidas pela posição; o que o operador digita é validado sem correção. Se o operador corrigir a leitura, ficam a placa lida e a final ("corrigida").
- **Acesso às fotos:** ficam em `ONLINE_MEDIA_ROOT` (um disco persistente no servidor) e só abrem para quem enxerga a fazenda da carga.
- **HTTPS:** câmera e GPS exigem HTTPS (ou `localhost`).

## Rodar local

```bash
cd online
python manage.py migrate
python manage.py criar_admin admin --nome "Administrador"
python manage.py runserver 127.0.0.1:8890
```

Em outro terminal, na raiz do repositório:

```bash
BIOMASSA_ONLINE_URL=http://127.0.0.1:8890 BIOMASSA_ONLINE_TOKEN=dev-ponte python manage.py ponte_online
```

Em desenvolvimento (`ONLINE_DEBUG=1`, o padrão), a chave da ponte é `dev-ponte` e o banco é `online/online.db`.

### Testar no celular (rede local)

```bash
cd online
python manage.py rodar_celular
```

Mostra o endereço (ex.: `https://192.168.1.105:8891/`; a porta 8891 deixa o `runserver` da ponte na 8890) para abrir no celular, **na mesma rede Wi-Fi**. É HTTPS com
certificado autoassinado, porque câmera (foto da placa, leitor do DANFE) e GPS só funcionam em HTTPS: o celular avisa
"conexão não particular" — toque em **Avançado → Continuar**. O certificado fica em `online/.cert/` (fora do git) e é
refeito se o IP da máquina mudar. Se o celular não abrir, libere a porta no Firewall do Windows. Só funciona com
`ONLINE_DEBUG=1`; não é servidor de produção.

Testes: `cd online && python manage.py test` (ponte, regras do apontamento, permissões e telas). Do lado do desktop: `python manage.py test core.tests.PonteOnlineTests`.

## Servidor

Kit em `deploy/`: `empacotar.py` (roda aqui) e `instalar.sh` (roda no servidor, Ubuntu 24.04, ARM ou x86). O mesmo script instala e atualiza:
- **Primeira vez:** instala Postgres, Caddy (HTTPS automático do Let's Encrypt) e Python. Gera as chaves e a senha do banco em `/etc/portal.env` (fica só no servidor). Cria o serviço `portal`: gunicorn com 1 processo e 4 threads, para os modelos da leitura carregarem uma vez só (~600 MB no pico).
- **Também configura:** libera as portas 80/443 no firewall da imagem da Oracle e agenda um backup diário em `/var/backups/portal` (banco e fotos, guardados por 14 dias).
- **Nas próximas vezes:** troca o código numa pasta nova (as 3 últimas ficam), migra e reinicia. Banco, fotos e chaves ficam.
- **Endereço:** sem domínio, usa `<ip-público>.sslip.io` (ex.: `129-151-10-20.sslip.io`), com HTTPS válido. Com domínio próprio: `sudo DOMINIO=portal.exemplo.com.br bash ...`.

Todas as bibliotecas do `requirements.txt` têm versão para ARM com Python 3.12 (conferido em 22/11/2026).

### Demonstração na Oracle Cloud (grátis)

**1. Conta e máquina (console da Oracle)**
1. Crie a conta em cloud.oracle.com com a **região Brazil East (São Paulo)**. A região principal não muda depois. Pede cartão, só para verificação.
2. Recomendado: em *Billing → Upgrade*, passe para **Pay As You Go**. Continua grátis dentro dos limites e a Oracle não recolhe a máquina "ociosa" (o Portal fica parado quase sempre). Crie um *Budget* de R$ 1 com alerta por e-mail.
3. *Compute → Instances → Create instance*:
   - imagem **Canonical Ubuntu 24.04**;
   - shape **VM.Standard.A1.Flex** (Ampere) com **2 OCPU e 12 GB** (o limite grátis desde jun/2026);
   - rede: deixe criar a VCN com subnet pública e **IPv4 público**;
   - SSH: **Save private key** e guarde o arquivo `.key`.

   Se der "Out of capacity", tente de novo mais tarde.
4. Libere a internet nas portas do site: *Networking → Virtual cloud networks → (a VCN) → Subnets → (a subnet) → Security List → Add Ingress Rules*. Origem `0.0.0.0/0`, TCP, portas **80** e depois **443**.

**2. Instalar (desta máquina, no PowerShell)**
```powershell
python online\deploy\empacotar.py                       # gera online\deploy\pacotes\portal_....tar.gz
scp -i C:\caminho\chave.key online\deploy\pacotes\portal_XXXX.tar.gz ubuntu@IP_PUBLICO:
ssh -i C:\caminho\chave.key ubuntu@IP_PUBLICO
```
No servidor:
```bash
tar -xzf portal_XXXX.tar.gz deploy/instalar.sh
sudo bash deploy/instalar.sh portal_XXXX.tar.gz         # 5–10 min na primeira vez
```
No fim, o script mostra o endereço e os dois comandos seguintes: criar o administrador e ver a chave da ponte. A chave fica só no servidor e não vai para o git.

Se o `ssh` reclamar da permissão da chave no Windows, rode `icacls C:\caminho\chave.key /inheritance:r /grant:r "%USERNAME%:R"`.

**3. Dados do desktop → Portal (ponte, por enquanto manual)**

Na raiz do repositório, com a chave do passo anterior:
```powershell
$env:BIOMASSA_ONLINE_URL = "https://IP-COM-TRACOS.sslip.io"
$env:BIOMASSA_ONLINE_TOKEN = "<ONLINE_PONTE_TOKEN do servidor>"
.venv\Scripts\python manage.py ponte_online
```
Ela publica o retrato e busca os apontamentos e os tickets. O que for para a internet é o que estiver na base que o `manage.py` usar.

**4. Atualizar:** gere um pacote novo, copie com `scp` e rode o mesmo `sudo bash deploy/instalar.sh portal_NOVO.tar.gz`.

**Útil no servidor:**
- `journalctl -u portal -f` (log do Portal);
- `systemctl restart portal`;
- `ls /var/backups/portal`;
- para baixar um backup: `scp -i chave.key ubuntu@IP:/var/backups/portal/banco_AAAAMMDD.dump .` (antes, `sudo cp` para a pasta do `ubuntu`).

**Segurança:**
- **Login:** senha errada 5 vezes no mesmo login (ou 20 do mesmo endereço) em 15 min barra por 15 min, até com a senha certa (`acessos.forms.LoginComLimiteForm`, tabela `TentativaLogin`).
- **Desktop:** a ponte confia nos certificados do `certifi`, porque o repositório do Windows recusa os do Let's Encrypt novo.

Variáveis (geradas pelo `instalar.sh`; para outro servidor, defina à mão):

| Variável | Para quê |
|---|---|
| `ONLINE_DEBUG=0` | modo produção (cookies seguros, HTTPS, HSTS) |
| `ONLINE_SECRET_KEY` | obrigatória |
| `ONLINE_PONTE_TOKEN` | chave da ponte, 32+ caracteres; a mesma vai no `BIOMASSA_ONLINE_TOKEN` do desktop |
| `ONLINE_ALLOWED_HOSTS` / `ONLINE_CSRF_ORIGINS` | o domínio (ex.: `colheita.exemplo.com.br` / `https://colheita.exemplo.com.br`) |
| `ONLINE_DATABASE_URL` | `postgres://usuario:senha@host:5432/banco` |
| `ONLINE_MEDIA_ROOT` | pasta das fotos e PDFs (disco persistente) |
| `ONLINE_EMAIL_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_FROM` | opcional: SMTP do convite e do "Esqueci minha senha" (porta 587 STARTTLS ou 465 SSL). Sem ele, o link sai só na tela de Acessos |

### Acesso dos usuários (convite e nova senha)

- **Novo usuário sem senha:** o Portal gera um link para ele criar a própria senha. O link vai por e-mail (quando há SMTP e o cadastro tem e-mail). O administrador também vê o link na tela, com **Copiar** e **Enviar pelo WhatsApp** (o celular do cadastro). Se o administrador digitar uma senha, ela vale como antes.
- **Nova senha:**
  - Em Acessos → Editar há **Gerar link de nova senha** (ou **Reenviar convite**). Não serve para o próprio usuário logado, que usa Trocar senha.
  - Na tela de login, **Esqueci minha senha** manda o link para o e-mail do cadastro. A resposta é a mesma exista ou não o login. O limite é 3 e-mails por usuário e 10 pedidos por endereço em 15 min. Sem SMTP, a tela manda pedir o link ao administrador.
- **O link:**
  - É o token do Django e vale 3 dias (`PASSWORD_RESET_TIMEOUT`).
  - Vale uma vez só, e cai se o usuário estiver inativo.
  - Depois de criar a senha, o usuário já entra logado.
  - Na lista de Acessos, quem ainda não criou a senha aparece como **Aguardando 1º acesso**.

## Pendente

- **Hospedagem:** demonstração na Oracle Cloud (conta do usuário corporativo); depois, passar para uma conta da empresa. A rede da empresa não tem proxy nem inspeção TLS e alcança Oracle, AWS, Render e Magalu, e o SSH (porta 22) sai (testado em 22/11/2026).
- **Ponte automática:** rodar a ponte no laço do vigia do desktop. Por enquanto ela só roda pelo comando.
- **Abrir pelo app desktop:** janela própria do Tauri, sem acesso aos comandos do desktop, com login de uso único.
- **Sem sinal na fazenda:** a tela do operador hoje precisa de internet. Para funcionar offline, ela precisa virar um app instalável com fila de envio.
