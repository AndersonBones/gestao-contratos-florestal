fn main() {
    // Declara os comandos Rust próprios (src/lib.rs) para o sistema de ACL do
    // Tauri. Sem isto, comando próprio só pode ser chamado de origem LOCAL — e
    // no app instalado a página é servida pelo Django em
    // http://127.0.0.1:8765, que para o Tauri é origem REMOTA (só em dev o
    // devUrl conta como local). Era por isso que o 📷 Print e o "Salvar como"
    // dos exports funcionavam no `npm run dev` e não no instalado.
    //
    // Com o manifesto, cada comando vira uma permissão (allow-save-file,
    // allow-start-backend) e passa a exigir capability TAMBÉM na origem local
    // — ver capabilities/default.json (local) e capabilities/remoto.json.
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&["start_backend", "save_file", "print_pdf"]),
    ))
    .expect("falha ao rodar o tauri-build");
}
