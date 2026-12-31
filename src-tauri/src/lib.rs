use std::io::{BufRead, BufReader};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::{AppHandle, Emitter, Manager, WindowEvent};

const BACKEND_PORT: u16 = 8765;
// Precisa acomodar o pior caso real de trabalho que o backend pode fazer
// antes de responder — não só o lock de migração (até 60s, ver
// scripts/server_entry.py::_rodar_migrate_com_lock), mas também a cópia
// INICIAL do banco de rede pra cópia local (primeira execução desta
// instalação, ou depois de limpar %LOCALAPPDATA% — ver core/db_sync.py):
// isso é uma transferência de arquivo inteiro pela rede/VPN, não uma
// operação instantânea, e pode legitimamente levar minutos num banco grande
// numa conexão lenta. Diferente de um travamento sem fim (esses já são
// detectados antes disso — ver checagem de rede com timeout em
// scripts/server_entry.py e a detecção de processo morto logo abaixo), aqui
// o processo está genuinamente progredindo, só demorando — por isso o teto
// é generoso (10 minutos), não os 90s de antes (que bastavam quando o pior
// caso era só esperar um lock, nunca copiar um arquivo inteiro).
const HEALTH_TIMEOUT: Duration = Duration::from_secs(600);

// Caminho fixo do banco de REDE — a fonte da verdade, onde toda escrita
// acontece (ver config/settings.py::DATABASES["rede"] e
// core/db_router.py). Antes o usuário escolhia via diálogo de pasta (ficava
// salvo em config.json) na primeira execução; agora é sempre o mesmo
// diretório de rede compartilhado entre todas as instalações, sem nenhuma
// etapa de seleção.
const DB_PATH_REDE: &str = r"F:\BIOMASSA\23. Base de Dados\Banco de dados\biomassa.db";

// Cópia LOCAL do banco — usada pra TODA leitura (ver core/db_router.py), pra
// nunca depender da rede/VPN só pra navegar/consultar. Mesma convenção de
// pasta já usada pelo cache de arquivo e pelo marker de migração
// (config/settings.py::CACHES, scripts/server_entry.py::_marker_path) — lê
// LOCALAPPDATA direto, sem passar pela API de diretórios do Tauri, pra ficar
// no MESMO lugar que o lado Python já espera.
fn db_path_local() -> std::path::PathBuf {
    let base = std::env::var("LOCALAPPDATA").unwrap_or_else(|_| ".".into());
    std::path::Path::new(&base).join("Biomassa").join("local.db")
}

#[derive(Default)]
struct BackendState(Mutex<Option<Child>>);

fn kill_backend(state: &BackendState) {
    if let Some(mut child) = state.0.lock().unwrap().take() {
        let _ = child.kill();
        let _ = child.wait();
    }
}

// `async`: comando síncrono do Tauri 2 roda na THREAD PRINCIPAL da janela —
// o laço abaixo espera o backend (migrate + cópia da base pela rede, que
// passa de 1 min na troca de versão) e, nesse tempo, a janela não processa
// mensagens: o Windows a marca "Não está respondendo" e a barra congela
// (relatado em 18/11/2026, versão 1.4.0). Fora da thread principal, a
// janela segue viva; emit/navigate são seguros de qualquer thread.
#[tauri::command(async)]
fn start_backend(
    app: AppHandle,
    window: tauri::WebviewWindow,
    state: tauri::State<'_, BackendState>,
) -> Result<(), String> {
    {
        let guard = state.0.lock().unwrap();
        if guard.is_some() {
            return Ok(()); // já rodando — chamada duplicada acidental do bootstrap
        }
    }

    let resource_dir = app.path().resource_dir().map_err(|e| e.to_string())?;
    let backend_exe = resource_dir.join("backend").join("server_entry.exe");

    if !backend_exe.exists() {
        return Err(format!("Backend não encontrado em {:?}", backend_exe));
    }

    // Diferente de antes, NÃO checa se a pasta de rede está acessível aqui —
    // isso já causou o app "nunca iniciar" quando a checagem (sem timeout)
    // travava numa VPN lenta/instável, e mesmo com timeout ainda bloqueava o
    // boot à toa: leitura agora vem sempre da cópia LOCAL (ver
    // core/db_router.py), então o app funciona normalmente com a rede fora
    // do ar, exceto na primeiríssima execução desta instalação (quando ainda
    // não existe cópia local — nesse caso o próprio backend, ao tentar criar
    // a cópia inicial, falha com um erro claro que aparece via timeout do
    // health-check abaixo). Escrita/"Atualizar" continuam precisando da rede,
    // mas falham na hora certa (dentro da ação), não trancam o app inteiro.
    let db_path_local = db_path_local();
    if let Some(dir) = db_path_local.parent() {
        let _ = std::fs::create_dir_all(dir);
    }

    let mut cmd = Command::new(&backend_exe);
    cmd.env("BIOMASSA_DB_PATH_LOCAL", db_path_local.as_os_str())
        .env("BIOMASSA_DB_PATH_REDE", DB_PATH_REDE)
        .env("BIOMASSA_PORT", BACKEND_PORT.to_string())
        // Usado pelo backend (scripts/server_entry.py::_ja_migrado_nesta_maquina)
        // pra pular migrate quando esta máquina já migrou com sucesso nesta
        // mesma versão contra este mesmo banco — versão muda a cada build
        // novo (possivelmente com migrações novas), invalidando a marca.
        .env("BIOMASSA_APP_VERSION", app.package_info().version.to_string())
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        // Capturado (não mais Stdio::null()) — se o processo morrer cedo
        // (ex.: falha ao acessar a rede antes mesmo de subir o servidor),
        // dá pra mostrar o motivo real em vez de só "não respondeu a tempo"
        // depois de esperar os 90s inteiros à toa. Drenado por uma thread
        // separada continuamente (ver abaixo) pra nunca travar o processo
        // filho por pipe cheio, mesmo que ele rode/imprima por muito tempo.
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Falha ao iniciar backend: {e}"))?;

    let stderr_buf: Arc<Mutex<String>> = Arc::new(Mutex::new(String::new()));
    if let Some(stderr) = child.stderr.take() {
        let buf = stderr_buf.clone();
        std::thread::spawn(move || {
            for linha in BufReader::new(stderr).lines().map_while(Result::ok) {
                let mut b = buf.lock().unwrap();
                b.push_str(&linha);
                b.push('\n');
                // Mantém só o final — só interessa pro diagnóstico de um
                // processo que morreu cedo, não um log completo sem limite.
                let len = b.len();
                if len > 4000 {
                    let corte = len - 4000;
                    *b = b[corte..].to_string();
                }
            }
        });
    }

    *state.0.lock().unwrap() = Some(child);

    let health_url = format!("http://127.0.0.1:{BACKEND_PORT}/health");
    let inicio = Instant::now();
    let deadline = inicio + HEALTH_TIMEOUT;
    loop {
        // Emite o tempo decorrido (segundos) pro bootstrap.html animar a
        // progress bar (ver window.__TAURI__.event.listen('boot-progress')) —
        // best-effort, `emit` só falha se a janela já tiver sido destruída,
        // o que não deveria bloquear o boot em si.
        let _ = window.emit("boot-progress", inicio.elapsed().as_secs_f64());
        if Instant::now() > deadline {
            kill_backend(&state);
            return Err("Backend não respondeu a tempo".into());
        }
        // Detecta se o processo já morreu (ex.: erro fatal no boot do
        // Python, ver scripts/server_entry.py) — sem isso, o loop ficava
        // girando até os 90s mesmo com o processo já morto, sempre com a
        // mesma mensagem genérica de timeout, nunca a causa real.
        {
            let mut guard = state.0.lock().unwrap();
            if let Some(filho) = guard.as_mut() {
                if let Ok(Some(status)) = filho.try_wait() {
                    *guard = None;
                    drop(guard);
                    let saida = stderr_buf.lock().unwrap().trim().to_string();
                    return Err(if saida.is_empty() {
                        format!("O backend encerrou inesperadamente ({status}).")
                    } else {
                        format!("O backend encerrou inesperadamente ({status}): {saida}")
                    });
                }
            }
        }
        match ureq::get(&health_url).timeout(Duration::from_secs(2)).call() {
            Ok(resp) if resp.status() == 200 => break,
            _ => std::thread::sleep(Duration::from_millis(300)),
        }
    }

    // ?boot=1 marca inequivocamente "processo do app acabou de iniciar" pro
    // frontend (ver app.js::_iniciarApp) — sessionStorage sozinho não é
    // confiável pra essa distinção: o WebView2 pode reter sessionStorage
    // entre reinícios do processo (ex.: encerramento abrupto tratado como
    // "restaurar sessão" pelo Chromium por baixo), o que faria o app abrir
    // direto numa tela de dados de novo em vez de pousar limpo.
    let app_url = url::Url::parse(&format!("http://127.0.0.1:{BACKEND_PORT}/?boot=1"))
        .map_err(|e| e.to_string())?;
    if window.navigate(app_url.clone()).is_err() {
        // Fallback pra versões do crate tauri onde .navigate() não existe
        // ou falha por algum motivo — redireciona via JS mesmo.
        let _ = window.eval(&format!("window.location.replace('{app_url}')"));
    }
    Ok(())
}

// Escreve um arquivo escolhido pelo usuário via diálogo nativo "Salvar como"
// (window.__TAURI__.dialog.save no frontend) — usado pelos botões de
// exportar Excel/CSV (Projeção de Compra, Contratos) em vez do padrão
// `<a download>`, que no WebView2 salva direto numa pasta padrão sem
// perguntar nada. Comando Rust próprio em vez do plugin @tauri-apps/plugin-fs:
// evita ter que liberar escrita em qualquer pasta arbitrária no sistema de
// capabilities/ACL — este código roda como Rust nosso, sem passar por ACL de
// plugin. `conteudo_base64` porque a IPC do Tauri serializa argumentos como
// JSON; base64 é ~33% de overhead contra ~300% de mandar um array de bytes
// cru como números JSON.
#[tauri::command]
fn save_file(path: String, conteudo_base64: String) -> Result<(), String> {
    use base64::Engine;
    let bytes = base64::engine::general_purpose::STANDARD
        .decode(conteudo_base64)
        .map_err(|e| format!("Conteúdo inválido: {e}"))?;
    std::fs::write(&path, &bytes).map_err(|e| format!("Falha ao salvar arquivo: {e}"))
}

// Pasta fixa dos prints do Recebimento Diário (pedido do usuário, 08/11/2026).
const PASTA_PRINTS: &str = r"C:\Temp\Recebimento_diario";

// PDF VETORIAL da janela que chamou, pela função "imprimir em PDF" do próprio
// WebView2 (ICoreWebView2_7::PrintToPdf) — sem diálogo, texto e cores como
// vetor: zoom sem borrar e arquivo de poucas centenas de KB (o PDF de imagem
// que havia antes tinha alguns MB). Usado pelo 📷 Print do Recebimento Diário,
// que deixa só o relatório visível na mídia de impressão antes de chamar (ver
// _gcRecebimentoPrint em gestao_contratos.js).
//
// Página de `largura_pol` × `altura_pol` polegadas, sem margens, cabeçalho ou
// rodapé, com as cores de fundo (as das filiais). `escala` encolhe o conteúdo
// quando o relatório passaria do limite de página do PDF (200 pol).
//
// Grava em PASTA_PRINTS (criada se não existir) e devolve o caminho completo.
// Só o NOME vem da tela: pasta embutida nele é descartada, então não dá para
// escrever fora de PASTA_PRINTS por aqui.
#[tauri::command]
async fn print_pdf(
    window: tauri::WebviewWindow,
    nome: String,
    largura_pol: f64,
    altura_pol: f64,
    escala: f64,
) -> Result<String, String> {
    let nome = std::path::Path::new(&nome)
        .file_name()
        .ok_or_else(|| "Nome de arquivo inválido".to_string())?
        .to_owned();
    let pasta = std::path::Path::new(PASTA_PRINTS);
    std::fs::create_dir_all(pasta)
        .map_err(|e| format!("Não foi possível criar a pasta {PASTA_PRINTS}: {e}"))?;
    let caminho = pasta.join(nome);

    let (tx, rx) = std::sync::mpsc::channel::<Result<(), String>>();
    #[cfg(windows)]
    {
        let destino = caminho.display().to_string();
        let tx_erro = tx.clone();
        window
            .with_webview(move |wv| {
                if let Err(e) = imprimir_pdf_webview2(wv, &destino, largura_pol, altura_pol, escala, tx) {
                    let _ = tx_erro.send(Err(e));
                }
            })
            .map_err(|e| format!("Falha ao acessar a janela: {e}"))?;
    }
    #[cfg(not(windows))]
    {
        let _ = (&window, largura_pol, altura_pol, escala);
        let _ = tx.send(Err("PDF vetorial só existe no Windows (WebView2)".into()));
    }

    // O PrintToPdf é assíncrono e avisa pelo handler; a espera vai para uma
    // thread de bloqueio para não prender o runtime.
    tauri::async_runtime::spawn_blocking(move || rx.recv_timeout(std::time::Duration::from_secs(120)))
        .await
        .map_err(|e| format!("Falha ao aguardar o PDF: {e}"))?
        .map_err(|_| "O PDF demorou demais para ser gerado".to_string())??;
    Ok(caminho.display().to_string())
}

#[cfg(windows)]
fn imprimir_pdf_webview2(
    wv: tauri::webview::PlatformWebview,
    destino: &str,
    largura_pol: f64,
    altura_pol: f64,
    escala: f64,
    tx: std::sync::mpsc::Sender<Result<(), String>>,
) -> Result<(), String> {
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use webview2_com::PrintToPdfCompletedHandler;
    use windows::core::{Interface, HSTRING};

    let erro = |etapa: &str, e: windows::core::Error| format!("{etapa}: {e}");
    unsafe {
        let core = wv.controller().CoreWebView2().map_err(|e| erro("WebView2", e))?;
        let core7: ICoreWebView2_7 = core
            .cast()
            .map_err(|e| erro("Esta versão do WebView2 não gera PDF", e))?;
        let env6: ICoreWebView2Environment6 = wv
            .environment()
            .cast()
            .map_err(|e| erro("Esta versão do WebView2 não gera PDF", e))?;
        let cfg = env6.CreatePrintSettings().map_err(|e| erro("Configuração de impressão", e))?;
        cfg.SetOrientation(COREWEBVIEW2_PRINT_ORIENTATION_PORTRAIT).map_err(|e| erro("Orientação", e))?;
        cfg.SetPageWidth(largura_pol).map_err(|e| erro("Largura da página", e))?;
        cfg.SetPageHeight(altura_pol).map_err(|e| erro("Altura da página", e))?;
        cfg.SetScaleFactor(escala.clamp(0.1, 2.0)).map_err(|e| erro("Escala", e))?;
        for margem in [
            ICoreWebView2PrintSettings::SetMarginTop,
            ICoreWebView2PrintSettings::SetMarginBottom,
            ICoreWebView2PrintSettings::SetMarginLeft,
            ICoreWebView2PrintSettings::SetMarginRight,
        ] {
            margem(&cfg, 0.0).map_err(|e| erro("Margens", e))?;
        }
        cfg.SetShouldPrintBackgrounds(true).map_err(|e| erro("Cores de fundo", e))?;
        cfg.SetShouldPrintHeaderAndFooter(false).map_err(|e| erro("Cabeçalho/rodapé", e))?;

        let handler = PrintToPdfCompletedHandler::create(Box::new(move |res, ok| {
            let r = match res {
                Err(e) => Err(format!("Falha ao gerar o PDF: {e}")),
                Ok(()) if !ok => Err("O WebView2 não conseguiu gerar o PDF".to_string()),
                Ok(()) => Ok(()),
            };
            let _ = tx.send(r);
            Ok(())
        }));
        core7
            .PrintToPdf(&HSTRING::from(destino), &cfg, &handler)
            .map_err(|e| erro("Falha ao iniciar o PDF", e))?;
    }
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        // precisa ser o PRIMEIRO plugin registrado (exigência da própria
        // doc do plugin) — senão outro plugin pode rodar antes dele
        // conseguir barrar a segunda instância.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.unminimize();
                let _ = w.set_focus();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .manage(BackendState::default())
        .invoke_handler(tauri::generate_handler![start_backend, save_file, print_pdf])
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { .. } = event {
                let state = window.state::<BackendState>();
                kill_backend(&state);
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
