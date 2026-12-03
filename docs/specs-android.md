# Especificação Técnica: Sincronização e Pareamento Multiplataforma (Windows 11 $\leftrightarrow$ Android) via Syncthing e ADB

Esta especificação define o pipeline contínuo de sincronização de dados (saves, BIOS, ROMs) e o provisionamento de emuladores compatíveis entre uma estação de trabalho **Windows 11** e qualquer dispositivo **Android ARM64** (Smartphones, Tablets ou Consoles Portáteis dedicados como Ayn Odin, Retroid Pocket, Anbernic, etc.).

> [!NOTE]
> **Perfil de Referência Homologado:**  
> Um smartphone com chipset Qualcomm Snapdragon 8 Gen 5 (arquitetura ARM64) foi utilizado como **baseline empírico de validação móvel**, confirmando a execução com folga de emuladores de 6ª geração (PS2/GameCube) e a compatibilidade do Android Scoped Storage. A arquitetura aqui descrita é, no entanto, agnóstica e compatível com qualquer dispositivo Android 10+ ARM64.

---

## 1. Topologia de Sincronização no Syncthing

Para evitar conflitos de gravação, perda de progresso e preservar a banda de rede local, o ecossistema divide as pastas compartilhadas em três categorias operacionais de acordo com a mutabilidade dos dados:

```
+---------------------------------------------------------------------------------------------------------+
|                                           TOPOLOGIA SYNCTHING                                           |
|                                                                                                         |
|   Windows 11 (Host Portátil)                                  Dispositivo Android (Qualquer ARM64)      |
|                                                                                                         |
|   [data\saves\]   <============== (Bidirecional / Send-Receive) =============> [/RetroGames/saves/]    |
|   - Saves por jogo (.srm, .mcd, .ps2, .gci, .bin)                                                       |
|                                                                                                         |
|   [data\bios\]    ---------------- (Unidirecional / Send-Only) --------------> [/RetroGames/bios/]     |
|   - Imagens de firmware oficiais                                                                        |
|                                                                                                         |
|   [data\roms\]    ---------------- (Unidirecional / Send-Only) --------------> [/RetroGames/roms/]     |
|   - Imagens comprimidas (.chd, .cso, .rvz)                                                              |
+---------------------------------------------------------------------------------------------------------+
```

### 1.1 Políticas das Pastas Compartilhadas

| Pasta ID | Caminho Windows | Caminho Android | Tipo de Sincronia | Política de Versionamento |
| :--- | :--- | :--- | :--- | :--- |
| `retrogames-saves` | `data\saves\` | `/storage/emulated/0/RetroGames/saves/` | **Send & Receive (Bidirecional)** | **Simple File Versioning** (Manter 5 versões para mitigar corrupção de save) |
| `retrogames-bios` | `data\bios\` | `/storage/emulated/0/RetroGames/bios/` | **Send Only** (PC) $\rightarrow$ **Receive Only** (Android) | Sem versionamento (estático) |
| `retrogames-roms` | `data\roms\` | `/storage/emulated/0/RetroGames/roms/` | **Send Only** (PC) $\rightarrow$ **Receive Only** (Android) | Sem versionamento (estático) |

---

## 2. Regras de Exclusão de Arquivos (`.stignore`)

> [!WARNING]
> **Savestates vs. Saves de Bateria / Memory Card:**  
> Savestates (`.state`, `.s01`, etc.) dependem do estado interno de registradores e versão exata do compilador na arquitetura (x86_64 vs. ARM64). Sincronizá-los entre PC e Android causa travamentos e falhas de memória. Apenas saves in-game (SRAM / Memory Card) devem ser sincronizados.

O arquivo de ignore deve ser posicionado em `data\saves\.stignore` no Windows e espelhado no Android:

```text
// .stignore para retrogames-saves

// 1. Proibir Savestates (Incompatibilidade binária x86_64 vs ARM64)
*.state*
*.s[0-9][0-9]
*.nvram.bak
*.ppst*
*.p2s*
PPSSPP_STATE/

// 2. Proibir Arquivos de Lock e Temporários Ativos
*.tmp*
*.lock*
*.lck
*.wal
*.shm

// 3. Metadados do Sistema Operacional e do Syncthing
(?d).DS_Store
(?d)thumbs.db
(?d)desktop.ini
(?d).syncthing.*

// 4. Plataformas Exclusivas de Desktop (Windows-only - isolamento mobile)
ps3/
xbox360/
switch/
```

Em `data\roms\.stignore` e `data\bios\.stignore` (e nos diretórios correspondentes do Android), mantenha o isolamento das plataformas exclusivas de desktop e dos recibos locais de conversão CHD:

```text
// Plataformas exclusivas do desktop e recibos locais de conversao
(?i)/ps3
(?i)/xbox360
(?i)/switch
*.retrogame.json
```

---

## 3. Matriz de Compatibilidade e Formatos de Cartão de Memória

Para evitar perdas por concorrência (quando dois aparelhos alteram o mesmo arquivo simultaneamente gerando `.sync-conflict`), adota-se o padrão **Cartão por Título / Jogo Individual**:

| Plataforma | App Windows | App Android | Formato Unificado do Save | Diretório de Destino (Relativo a `saves/`) |
| :--- | :--- | :--- | :--- | :--- |
| **SNES** | RetroArch (`snes9x`) | RetroArch (`snes9x`) | `.srm` individual por ROM | `snes/` |
| **PS1** | DuckStation (Qt) | DuckStation Android | **Title-specific Card** (`<Title>_<ID>.mcd`) | `ps1/` |
| **PS2** | PCSX2 (Qt v2.0+) | NetherSX2 (ARM64) | **Title-specific Card** (`<Title>_<ID>.ps2`) | `ps2/` |
| **PSP** | PPSSPP Windows | PPSSPP Android | Pastas `SAVEDATA` nativas (selecione o Memory Stick no app Android) | `psp/PSP/SAVEDATA/` |
| **GameCube** | Dolphin | Dolphin Android | Pastas de Região e GCI individuais (transferência/importação no Scoped Storage) | `gc/` |
| **Dreamcast** | Flycast | Flycast Android | Arquivo VMU padrão (`vmu_save_A1.bin`) | `dc/` |
| **Nintendo Wii** | Dolphin | Dolphin Android | Pastas de títulos e saves nativos (transferência/importação no Scoped Storage) | `wii/` |
| **Nintendo 64** | RetroArch (`mupen64plus-next`) | RetroArch (`mupen64plus-next`) | Arquivos `.sra`/`.fla`/`.eep`/`.mpk`/`.srm` por jogo | `n64/` |

> [!NOTE]
> **Sistemas Exclusivos do Host Desktop (Windows-only):**  
> As plataformas PlayStation 3 (RPCS3), Microsoft Xbox 360 (Xenia) e Nintendo Switch (Ryujinx) operam com suporte exclusivo no Windows 11 desktop, pois não dispõem de emulação nativa e paridade funcional com o ecossistema Android ARM64. Suas pastas de salvamento (`saves/ps3/`, `saves/xbox360/`, `saves/switch/`) são ignoradas ativamente pelo `.stignore`, prevenindo transferência desnecessária e economizando armazenamento no dispositivo móvel.

> [!IMPORTANT]
> **Padronização de Nomenclatura Sem Espaços:**  
> O Android Scoped Storage e o Syncthing têm alta sensibilidade a arquivos com espaços, aspas ou caracteres especiais (`'"~^!?\:;*<>|#`), especialmente ao operar sobre cartões microSD formatados em FAT32 ou exFAT. O pipeline de ingestão (`uv run retrogame-lab import-rom`) e o lançador (`scripts/launch.ps1`) garantem que todos os arquivos sejam previamente higienizados no PC antes do envio unidirecional para o dispositivo móvel.

---

## 4. Script de Provisionamento de Emuladores para Android (`setup_android_emulators.ps1`)

O [script executável](../scripts/setup_android_emulators.ps1) utiliza o **Android Debug Bridge (ADB)** como fonte única de verdade para:

1. Validar a conexão ADB, exigindo `-DeviceId <serial>` quando houver múltiplos dispositivos autorizados conectados.
2. Criar a estrutura hierárquica completa em `/storage/emulated/0/RetroGames/` (`bios/`, `roms/`, `saves/` com `.stfolder`, `config/`, `states/`), incluindo `wii` e `n64`.
3. Injetar `.stignore` em LF puro nas três pastas sincronizadas (`saves/`, `roms/` e `bios/`), preservando arquivos existentes.
4. Conceder permissão especial **`MANAGE_EXTERNAL_STORAGE`** (Scoped Storage do Android 11+) aos emuladores e ao Syncthing.
5. Baixar e instalar os APKs ARM64 compatíveis (com fallback offline em `tools/android_apks/`), verificando código de retorno do ADB e SHA-256 publicado do [Syncthing-Fork](https://github.com/researchxxl/syncthing-android/releases).
6. Configurar whitelist de economia de bateria para o Syncthing (`dumpsys deviceidle`).
7. Espelhar `templates/android/` em `/storage/emulated/0/RetroGames/config/`, aplicar perfis ao pacote detectado (RetroArch `com.retroarch.aarch64`/`com.retroarch`, PPSSPP `org.ppsspp.ppsspp`/`org.ppsspp.ppssppgold`, Flycast com validação de acesso direto ao armazenamento, DuckStation), injetar o override `Mupen64Plus-Next.cfg`, gerar playlists de SNES e N64 e aplicar o perfil inicial do Dolphin somente na primeira execução preservando instalações existentes.

Para instalação offline com `-SkipDownload`, coloque o APK oficial da versão indicada no script em `tools/android_apks/` com o nome publicado. Clientes legados do Syncthing já instalados continuam reconhecidos; a troca de pacote em um aparelho pareado requer a migração da configuração pelo app.

---

## 5. Procedimento de Configuração Operacional

> [!TIP]
> Para um passo a passo detalhado voltado a novos usuários, consulte o [Guia de Início e Integração Multiplataforma](guia-inicio.md).

1. **Inicialização do Syncthing:**
   * **No Windows:** Instale via Winget (`winget install Syncthing.Syncthing`) e inicie o serviço. Acesse `http://127.0.0.1:8384`.
   * **No Android:** Abra o **Syncthing-Fork** instalado por `.\retrogame android` e conceda a permissão de acesso a todos os arquivos (`MANAGE_EXTERNAL_STORAGE`).
2. **Pareamento de Dispositivos:**
   * Use o [pareamento autenticado pelo CLI](guia-inicio.md#54-aplicação-pelo-cli) ou cadastre o ID de cada dispositivo no painel do outro.
   * Ative a opção **Local Discovery (LAN)** para garantir que as transferências ocorram em rede local de alta velocidade sem passar por relays de internet.
3. **Mapeamento de Pastas:**
   * `retrogames-saves`: Mapeia `data\saves\` (Windows) $\leftrightarrow$ `/storage/emulated/0/RetroGames/saves/` (Android) no modo **Send & Receive**.
   * `retrogames-bios`: Mapeia `data\bios\` $\rightarrow$ `/storage/emulated/0/RetroGames/bios/` no modo **Send Only** no PC.
   * `retrogames-roms`: Mapeia `data\roms\` $\rightarrow$ `/storage/emulated/0/RetroGames/roms/` no modo **Send Only** no PC.
4. **Provisionamento Automatizado via ADB:**
   * Conecte o dispositivo Android via cabo USB com Depuração USB ativada.
   * Execute:
     ```powershell
     # Via orquestrador unificado:
     .\retrogame android

     # Ou diretamente pelo script PowerShell:
     pwsh -File .\scripts\setup_android_emulators.ps1
     ```
5. **Configuração dos Emuladores no Android:**
   * Graças à **injeção automática de configurações** executada na etapa 7 do script ADB:
     * **RetroArch:** Já inicializa com diretórios de BIOS (`RetroGames/bios/`), saves (`RetroGames/saves/snes/` e override `Mupen64Plus-Next.cfg` para `RetroGames/saves/n64/`) e ROMs (`RetroGames/roms/`), backend Vulkan e playlists de Super Nintendo e Nintendo 64 geradas dinamicamente (ver nota de segurança abaixo).
     * **PPSSPP:** Após a injeção do perfil gráfico/ROMs, selecione `/storage/emulated/0/RetroGames/saves/psp/` como pasta do Memory Stick no menu *Configurações → Sistema → Pasta do Memory Stick* para que `PSP/SAVEDATA/` fique sincronizado.
     * **Dolphin:** Após aplicar o perfil inicial, abra o aplicativo e adicione `RetroGames/roms/gc/` e `RetroGames/roms/wii/` pelo seletor do Android. Sob o Scoped Storage, os saves de GC/Wii residem na pasta privada do Dolphin; utilize a importação/exportação de dados do app ou cópia via ADB para transferi-los com `RetroGames/saves/gc/` e `RetroGames/saves/wii/`.
     * **Flycast:** Quando `MANAGE_EXTERNAL_STORAGE` está concedida, inicializa com VMU em `RetroGames/saves/dc/` (`vmu_save_A1.bin`), BIOS em `RetroGames/bios/dc/` (`dc_boot.bin`) e ROMs em `RetroGames/roms/dc/`.
     * **DuckStation:** O script disponibiliza o perfil em `RetroGames/config/`. Se o Android pedir acesso aos arquivos, selecione o diretório pelo app.
     * **NetherSX2:** Importe o cartão `.ps2` e vincule-o ao jogo no app. Use a pasta compartilhada para transferir o arquivo do título após o fechamento do emulador. [Procedimento de cartões de PS2](guia-inicio.md#62-cartões-de-playstation-2-no-pcsx2-e-nethersx2)

> [!IMPORTANT]
> **Delimitação de Segurança Android sem Root (RetroArch e Núcleos Libretro):**  
> O RetroGame Lab opera em dispositivos de fábrica **sem privilégios de root**. A partir do Android 10, o linker dinâmico do sistema operacional (`linker64`) proíbe o carregamento (`dlopen`) de código executável nativo (`.so`) a partir do armazenamento externo ou compartilhado (`/storage/emulated/0/...`), permitindo execução estritamente a partir do namespace interno da aplicação (`/data/user/0/<pacote>/`).  
> Como o ADB sem root não tem permissão de escrita em diretórios privados de outros aplicativos, o script automatiza toda a configuração do RetroArch e gera as playlists de Super Nintendo e Nintendo 64 pré-vinculadas aos núcleos, mas exige uma **ação única do usuário no primeiro boot** para que o próprio processo do RetroArch baixe os binários para seu namespace interno:  
> 1. No RetroArch, acesse **Atualizador Online** (*Online Updater*).  
> 2. Toque em **Atualizar Arquivos de Informações dos Núcleos** (*Update Core Info Files*).  
> 3. Toque em **Baixar Núcleo** (*Core Downloader*).  
> 4. Selecione **Nintendo - SNES / SFC (Snes9x)** e **Nintendo - Nintendo 64 (Mupen64Plus-Next GLES3)**.  
> Uma vez baixados, todos os títulos das abas de SNES e N64 abrirão imediatamente sem requerer qualquer outra configuração.

---

## 6. Rotina de Cross-Save Segura

1. **Sempre salve pelo menu in-game:** Use save points ou memory card do jogo; nunca confie em savestate para troca de aparelhos.
2. **Feche o aplicativo antes de trocar:** Os emuladores gravam em cache de memória e só descarregam as alterações no arquivo físico no momento do encerramento da sessão.
3. **Confirme a sincronização:** Aguarde o Syncthing indicar que as pastas estão atualizadas nos dois dispositivos antes de abrir o jogo na outra ponta.
4. **Preserve a nomenclatura higienizada:** Arquivos sem espaços garantem que os parsers dos emuladores Android (baseados em Linux/POSIX) e o sistema de arquivos FAT32/exFAT não gerem erros de I/O ou arquivos temporários não sincronizáveis.
