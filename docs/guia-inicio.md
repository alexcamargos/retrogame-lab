# Guia de Inicio e Integracao Multiplataforma (Windows 11 <---> Android)

Este guia orienta passo a passo a configuracao do ecossistema **RetroGame Lab**, desde o provisionamento inicial no **Windows 11** ate a integracao sem erros com dispositivos **Android ARM64** (Smartphones, Tablets ou consoles dedicados como Ayn Odin, Retroid Pocket e Anbernic) utilizando **Syncthing** e automacao via **PowerShell Core (`pwsh`)** e **ADB**.

---

## 1. Visao Geral da Arquitetura e Fluxo de Dados

O ecossistema opera sob o principio de **Portabilidade Estatica (Zero-Install)** no computador e espelhamento higienizado no dispositivo movel:

* **Saves de Jogo (Bidirecional / Send-Receive):** Seus dados de progresso (*in-game saves*, memory cards e arquivos `.srm`) sao sincronizados entre o PC e o Android. Alteracoes feitas em um aparelho sao refletidas no outro.
* **Firmwares de BIOS (Unidirecional / Send-Only do PC):** Mantidos de forma centralizada e auditada no Windows e transmitidos apenas para leitura no Android.
* **ROMs e Imagens de Disco (Unidirecional / Send-Only do PC):** Ingeridas, compactadas (`.chd`, `.rvz`, `.cso`) e higienizadas no Windows antes do envio para o Android.
* **Savestates (Isolamento Estrito):** Estados congelados de emulador (`*.state*`) **nunca sao sincronizados** entre arquiteturas distintas (x86_64 vs ARM64) devido a diferencas de registradores e compilacao, evitando falhas e travamentos.

---

## 2. Etapa 1: Provisionamento e Configuracao no Windows 11

### 2.1 Pre-requisitos do Sistema Host
* **Sistema Operacional:** Windows 11 (qualquer CPU x86_64, com iGPU integrada ou dGPU dedicada).
* **Terminal:** PowerShell Core 7+ (`pwsh`).
* **Gerenciador de Dependencias:** Astral `uv` para executar o CLI Python.
* **Permissoes:** Acesso de Administrador no terminal apenas para a instalacao inicial de runtimes de sistema (DirectX e Visual C++).

### 2.2 Execucao do Bootstrap Automatizado
Abra o **PowerShell 7 (`pwsh`)** como Administrador na raiz do repositorio e execute o orquestrador unificado (ou o script direto):

```powershell
# Provisionamento completo de runtimes (winget), pastas, templates e marcadores portateis
.\retrogame bootstrap

# Ou diretamente via script PowerShell:
pwsh -NoProfile -File scripts\bootstrap.ps1
```

O script executara de forma idempotente:
1. Instalacao dos pacotes necessarios via `winget` (`Microsoft.VCRedist.2015+.x64`, `Microsoft.DirectX`, `Google.PlatformTools`, `Syncthing.Syncthing`, `7zip.7zip`, `Astral-sh.uv`, `Git.Git`).
2. Criacao da estrutura de diretorios em `data/` (`bios`, `roms`, `saves`, `states`) e `bin/`.
3. Criacao dos marcadores de portabilidade (`portable.txt`) para PCSX2, DuckStation e Dolphin.
4. Vinculacao da pasta `bin/ppsspp/memstick/PSP/SAVEDATA` a `data/saves/psp/PSP/SAVEDATA/` via juncao NTFS.
5. Injecao dos templates pre-configurados de `templates/config/` (direcionando saves e BIOS para caminhos relativos de `data/`).

### 2.3 Download e Instalacao dos Emuladores Portateis no Windows 11

O RetroGame Lab adota a filosofia de **Portabilidade Estatica (Zero-Install)**: os emuladores nao sao instalados no sistema operacional via instaladores `.exe`/`.msi` nem gravam no registro do Windows ou `%APPDATA%`. Eles operam de forma autocontida a partir de subpastas em `bin/`.

Voce pode provisionar os emuladores de forma automatizada (recomendado) ou manual:

#### Opcao A: Download Automatizado (Recomendado)
Execute o comando unificado para baixar e descompactar as builds portateis oficiais de 64 bits para cada plataforma:

```powershell
# Baixa e configura todos os emuladores homologados em bin/
.\retrogame download-emulators

# Ou durante o bootstrap inicial:
.\retrogame bootstrap -DownloadEmulators

# Para baixar apenas emuladores especificos:
.\retrogame download-emulators -Emulators pcsx2,duckstation
```

O script automatiza:
* Consulta as releases mais recentes via GitHub API e buildbots oficiais.
* Baixa os arquivos compactados (`.zip` e `.7z`) e extrai diretamente em `bin/<emulador>/`.
* Garante a criacao dos arquivos de portabilidade (`portable.txt`) e preserva os templates injetados.
* Baixa e instala automaticamente o core Libretro `snes9x_libretro.dll` em `bin/retroarch/cores/` (sem necessidade de navegacao em menus).
* Caso um jogo de SNES seja iniciado pelo lancador sem o core presente, o proprio `launch.ps1` realiza o auto-provisionamento em tempo de execucao.

#### Checagem e Atualizacao de Emuladores
O gerenciador mantem um manifesto local em `bin/.versions.json` rastreando a versao exata de cada emulador:

```powershell
# Compara as versoes instaladas contra as releases oficiais disponiveis (sem baixar nada)
.\retrogame check-updates

# Atualiza apenas os emuladores que possuem versoes mais novas disponiveis
.\retrogame update-emulators

# Forca a reinstalacao/re-download de emuladores especificos
.\retrogame download-emulators -Force -Emulators pcsx2,duckstation
```

#### Opcao B: Download e Extracao Manual
Caso prefira baixar manualmente, faca o download das versoes portateis oficiais (Windows x64) e extraia o conteudo de cada pacote diretamente dentro da subpasta indicada em `bin/`:

| Plataforma / Sistema | Pasta de Destino | Executavel Esperado | Pacote Portatil Oficial Homologado |
| :--- | :--- | :--- | :--- |
| **SNES / N64 / 2D** (RetroArch) | `bin/retroarch/` | `retroarch.exe` | [RetroArch Windows x86_64 (.7z)](https://www.retroarch.com/?page=platforms)<br>*(Os cores Snes9x e Mupen64Plus-Next são baixados automaticamente)* |
| **PlayStation 1** (DuckStation) | `bin/duckstation/` | `duckstation-qt.exe` | [DuckStation Releases](https://github.com/stenzek/duckstation/releases) (`duckstation-windows-x64-release.zip`) |
| **PlayStation 2** (PCSX2) | `bin/pcsx2/` | `pcsx2-qt.exe` | [PCSX2 Releases](https://pcsx2.net/downloads) (`pcsx2-v...-windows-x64-Qt.7z`) |
| **PSP** (PPSSPP) | `bin/ppsspp/` | `PPSSPPWindows64.exe` | [PPSSPP Download](https://www.ppsspp.org/download/) (`PPSSPP Windows zip` portatil) |
| **GameCube / Wii** (Dolphin) | `bin/dolphin/` | `Dolphin.exe` | [Dolphin Emulator](https://dolphin-emu.org/download/) (`Windows x64 7z` portatil) |
| **Dreamcast** (Flycast) | `bin/flycast/` | `flycast.exe` | [Flycast Releases](https://github.com/flyinghead/flycast/releases) (`flycast-win64.zip`) |
| **PlayStation 3** (RPCS3 - Windows) | `bin/rpcs3/` | `rpcs3.exe` | [RPCS3 Binaries](https://github.com/RPCS3/rpcs3-binaries-win/releases) (`rpcs3-...-win64.7z`) |
| **Xbox 360** (Xenia - Windows) | `bin/xenia/` | `xenia.exe` | [Xenia Canary](https://github.com/xenia-canary/xenia-canary-releases/releases) (`xenia_canary.zip`) |
| **Nintendo Switch** (Ryujinx - Windows) | `bin/ryujinx/` | `Ryujinx.exe` | [Ryujinx Releases](https://git.ryujinx.app/Ryubing/Ryujinx/releases) (`ryujinx-...-win_x64.zip`) |
| **Frontend** (ES-DE Opcional) | `bin/es-de/` | `ES-DE.exe` | [ES-DE Frontend](https://es-de.org/) (`Portable Release .zip`) |

> [!IMPORTANT]
> **Marcador de Portabilidade:**  
> Apos extrair manualmente, certifique-se de que o arquivo vazio `portable.txt` continue presente dentro de `bin/duckstation/`, `bin/pcsx2/`, `bin/dolphin/`, `bin/xenia/` e `bin/rpcs3/`, e a subpasta `portable/` em `bin/ryujinx/`, forçando o armazenamento isolado e portátil de configurações e saves.

### 2.4 Ativacao do Ambiente Python do Repositorio
No mesmo terminal (ou em sessao comum sem elevacao):

```powershell
# Instala dependencias locais e ferramentas de auditoria via Astral uv
uv sync

# Valida a instalacao da CLI e visualiza as plataformas suportadas
.\retrogame info

# Ou diretamente via CLI Python:
uv run retrogame-lab info
```

---

## 3. Etapa 2: Organizacao de BIOS, ROMs e Higienizacao

### 3.1 Adicao de Firmwares de BIOS
Deposite os firmwares oficiais nas pastas correspondentes em `data/bios/`:
* **PS1:** `data/bios/ps1/scph1001.bin` ou `scph5501.bin`.
* **PS2:** `data/bios/ps2/scph39001.bin`.
* **Dreamcast:** `data/bios/dc/dc_boot.bin` (e opcionalmente `dc_flash.bin`).

### 3.2 Ingestao Segura de Jogos (ROMs)
> [!IMPORTANT]
> **Proibicao de Espacos e Caracteres Especiais:**  
> Sistemas de arquivos moveis (FAT32/exFAT) e emuladores baseados em Android frequentemente falham ou criam saves duplicados ao lidar com espacos (` `) ou caracteres como `'`, `"`, `~`, `!`, `#`.

Utilize sempre o comando oficial de ingestao para adicionar jogos:

```powershell
# Importa uma ROM individual sanitizando o nome e validando a extensao (modo copia)
.\retrogame import-rom "data\temp\Super Mario World.sfc" -p snes

# Importa movendo o arquivo original para data/roms/<plataforma>/
.\retrogame import-rom "data\temp\Gran Turismo 2.chd" -p ps1 --move

# Importa em lote uma pasta inteira de jogos
.\retrogame import-rom "data\temp\LotePS2\" -p ps2
```

Caso voce tenha depositado arquivos manualmente:
```powershell
# Simula a correcao dos nomes (Dry Run)
.\retrogame sanitize

# Aplica a correcao no disco (substitui espacos por '_' e remove caracteres especiais)
.\retrogame sanitize --apply
```

### 3.3 Ingestao Direta de Jogos Preservados (No-Intro / Redump / Internet Archive)
Para usuarios que possuem as midias fisicas originais mas nao dispoem de leitor optico ou gravador USB no momento, o RetroGame Lab disponibiliza uma interface integrada de busca e download conectada aos acervos oficiais de preservacao digital (*No-Intro* para cartuchos e *Redump* para midias opticas):

```powershell
# Busca e download interativo para qualquer plataforma homologada
.\retrogame fetch-roms -p ps1 -q "crash"
.\retrogame fetch-roms -p ps2 -q "gran turismo"
.\retrogame fetch-roms -p psp -q "patapon"
.\retrogame fetch-roms -p gc  -q "metroid"
.\retrogame fetch-roms -p dc  -q "sonic"
.\retrogame fetch-roms -p snes -q "mario"

# Ou utilizando os atalhos diretos por plataforma:
.\retrogame fetch-ps1 -q "resident evil"
.\retrogame fetch-snes -q "donkey kong"

# Especificando uma colecao/identificador alternativo no Internet Archive:
.\retrogame fetch-roms -p ps1 -i "minha-colecao-customizada"
```

O fluxo:
1. Consulta e armazena em cache local (`scratch/cache_<identificador>_files.json`) a lista de titulos catalogados.
2. Apresenta uma tabela interativa com numeracao, titulos e tamanho estimado.
3. Permite selecionar um ou varios jogos simultaneamente (ex: `1` ou `1, 3, 5`), pesquisar novos termos (`/busca <termo>`) ou alternar colecoes (`/colecao <id>`).
4. Baixa o arquivo para a area contabilmente isolada em `scratch/downloads/`.
5. Extrai a imagem no formato homologado (ex.: `.chd` para PS1/DC, `.rvz` para GC, `.sfc` para SNES, `.cso` ou `.iso` para PSP).
6. Aciona automaticamente a esteira de `import_rom` com sanitizacao de nome (substituindo espacos por `_`), validacao estrutural e destino canonico em `data/roms/<plataforma>/`.

### 3.4 Compressao de Discos (CD/DVD)
Para converter pastas contendo `.cue`/`.bin` ou `.iso` de PS1, PS2 e Dreamcast em arquivos compactados `.chd`:

```powershell
.\retrogame convert-chd -SourceDirectory data\roms\ps1
```

> [!NOTE]
> Mídias de GameCube e Wii nao devem ser convertidas para `.chd`. O formato canonico homologado e **`.rvz`**, gerado nativamente pelo proprio Dolphin (`Dolphin.exe -b -e input.iso --convert-to-rvz`).

---

## 4. Etapa 3: Preparacao e Provisionamento do Android via ADB

### 4.1 Habilitacao da Depuracao USB no Android
1. No dispositivo Android, acesse **Configuracoes** $\rightarrow$ **Sobre o telefone**.
2. Toque no item **Numero da versao** (ou *Build Number*) **7 vezes** consecutivas para liberar as **Opcoes do desenvolvedor**.
3. Va em **Sistema / Configuracoes Adicionais** $\rightarrow$ **Opcoes do desenvolvedor**.
4. Ative a chave **Depuracao USB** (*USB Debugging*).
5. Conecte o aparelho ao PC via cabo USB.
6. Na tela do Android, confirme a caixa de dialogo **Permitir a depuracao USB?** e marque **Sempre permitir a partir deste computador**.

### 4.2 Execucao do Provisionamento Automatizado
No PC com PowerShell Core, execute:

```powershell
# Provisiona diretorios, permissoes Scoped Storage e emuladores no Android via ADB
.\retrogame android

# Ou diretamente pelo script:
pwsh -NoProfile -File scripts\setup_android_emulators.ps1
```

O script realiza automaticamente todas as configuracoes criticas de sistema:
1. **Identificacao da ABI:** Confirma que o processador e `arm64-v8a`.
2. **Estrutura de Pastas:** Cria `/storage/emulated/0/RetroGames/` com subpastas `bios/`, `roms/` e `saves/` particionadas por plataforma.
3. **Injecao de Seguranca:** Grava os arquivos `.stignore` em `saves/`, `roms/` e `bios/` no Android para impedir o envio de savestates, arquivos de trava, pastas exclusivas de desktop e recibos locais de conversao.
4. **Bypass de Scoped Storage:** Concede a permissao especial `MANAGE_EXTERNAL_STORAGE` para os pacotes dos emuladores via `appops`, permitindo leitura e gravacao direta em `/storage/emulated/0/RetroGames/`.
5. **Whitelist de Bateria (Doze Mode):** Adiciona os pacotes do Syncthing a lista de isencao de economia de energia (`dumpsys deviceidle whitelist`), garantindo sincronizacao em segundo plano com a tela apagada.
6. **Instalacao de Emuladores:** Baixa e instala as versoes oficiais ARM64 de RetroArch, PPSSPP, Dolphin, Flycast e NetherSX2 Classic (e instala DuckStation caso o APK esteja presente na pasta `tools/android_apks/`).
7. **Configuracoes:** Disponibiliza perfis em `/storage/emulated/0/RetroGames/config/`. Na primeira instalacao, inicia o Dolphin para que ele crie sua configuracao e aplica o perfil inicial ao arquivo criado; configuracoes existentes sao preservadas. Adicione as pastas de jogos no aplicativo.

---

## 5. Etapa 4: Configuracao do Syncthing (Windows 11 <---> Android)

O **Syncthing** garante a troca de saves e o envio de jogos na rede local Wi-Fi sem intermediarios em nuvem e sem risco de vazamento de dados.

### 5.1 Inicializacao dos Servicos
* **No Windows:** Abra o menu Iniciar, inicie o aplicativo **Syncthing** (ou abra no navegador o endereco `http://127.0.0.1:8384`).
* **No Android:** Abra o **Syncthing-Fork** e conceda acesso a todos os arquivos (`MANAGE_EXTERNAL_STORAGE`). Para uma instalação nova, use o [canal mantido do Syncthing-Fork](https://github.com/researchxxl/syncthing-android/releases).

### 5.2 Pareamento dos Dois Aparelhos
1. No painel web do Windows (`http://127.0.0.1:8384`), clique em **Acoes** $\rightarrow$ **Mostrar ID**.
2. No app do Android, va na aba **Dispositivos**, toque em **+** e escaneie o QR Code exibido na tela do PC (ou digite o ID manualmente).
3. No PC, surgira uma notificacao solicitando autorizacao do novo dispositivo. Clique em **Adicionar Dispositivo**.
4. Nas configuracoes avancadas do dispositivo pareado em ambas as pontas, garanta que a opcao **Descoberta Local (LAN)** esteja ativada.

### 5.3 Configuracao das 3 Pastas Compartilhadas

Configure as três pastas conforme os tipos abaixo. Em uma instalação existente,
pause o dispositivo remoto antes de editar os compartilhamentos. Mantenha os
IDs e caminhos já cadastrados.

#### Pasta 1: `retrogames-saves` (A mais importante - Bidirecional)
* **Rotulo / ID da Pasta:** `retrogames-saves`
* **Caminho no Windows:** `<pasta_do_projeto>\data\saves` (ex.: `C:\retrogame-lab\data\saves`)
* **Caminho no Android:** `/storage/emulated/0/RetroGames/saves`
* **Tipo de Pasta no Windows:** **Envio e Recebimento (Send & Receive)**
* **Tipo de Pasta no Android:** **Envio e Recebimento (Send & Receive)**
* **Versionamento de Arquivo (Windows e Android):**
  * Selecione **Versionamento Simples de Arquivo (Simple File Versioning)**.
  * Mantenha **5 versoes**. (Garante que se algum save corromper, voce podera restaurar versoes anteriores na pasta `.stversions`).
* **Verificacao de Ignore:** Certifique-se de que a aba *Padroes de Exclusao* aponte para o arquivo `.stignore` contendo `*.state*`.

#### Pasta 2: `retrogames-bios` (Unidirecional PC -> Android)
* **Rotulo / ID da Pasta:** `retrogames-bios`
* **Caminho no Windows:** `<pasta_do_projeto>\data\bios` (ex.: `C:\retrogame-lab\data\bios`)
* **Caminho no Android:** `/storage/emulated/0/RetroGames/bios`
* **Tipo de Pasta no Windows:** **Apenas Envio (Send Only)**
* **Tipo de Pasta no Android:** **Apenas Recebimento (Receive Only)**
* **Versionamento:** Desativado.

#### Pasta 3: `retrogames-roms` (Unidirecional PC -> Android)
* **Rotulo / ID da Pasta:** `retrogames-roms`
* **Caminho no Windows:** `<pasta_do_projeto>\data\roms` (ex.: `C:\retrogame-lab\data\roms`)
* **Caminho no Android:** `/storage/emulated/0/RetroGames/roms`
* **Tipo de Pasta no Windows:** **Apenas Envio (Send Only)**
* **Tipo de Pasta no Android:** **Apenas Recebimento (Receive Only)**
* **Versionamento:** Desativado.

Em ROMs e BIOS, coloque os padrões abaixo no início do `.stignore` de cada pasta,
no Windows e no Android, mantendo as regras locais. Se houver uma diretiva
`#escape=`, ela fica antes dos padrões. O Syncthing lê os filtros em cada aparelho.

```text
(?i)/ps3
(?i)/xbox360
(?i)/switch
*.retrogame.json
```

No Syncthing-Fork, abra ROMs e BIOS, escolha **Somente receber** em **Tipo de pasta**
e salve. Confira **Enviar e receber** em saves. Retome o pareamento depois de verificar
os três tipos e os filtros nas duas pontas.

### 5.4 Aplicação pelo CLI

Encerre o Syncthing no Windows e deixe o Syncthing-Fork em execução no Android.
Na interface web do **Android**, abra **Ações → Configurações → GUI** e copie
a chave da API. O CLI consulta a interface do aparelho na porta padrão `8384`
pelo ADB e verifica o ID antes de alterar os compartilhamentos. Se o Windows
ainda estiver sem configuração, o CLI gera a identidade local pelo binário do
Syncthing. Depois instala os filtros e confirma o cadastro das três pastas no
Android pela API.

```powershell
adb devices
$env:RETROGAME_SYNCTHING_ANDROID_API_KEY = Read-Host -MaskInput 'Chave da API do Android'
try {
    .\retrogame syncthing --apply --device-id 'SERIAL_ADB'
} finally {
    Remove-Item Env:RETROGAME_SYNCTHING_ANDROID_API_KEY
}
```

Substitua `SERIAL_ADB` pelo serial listado pelo `adb devices`. Com um único
aparelho autorizado, `--device-id` é opcional. Use `--apply --no-android` para
ajustar só o Windows. Use `--apply --no-windows` para instalar apenas os filtros
e as permissões no Android. O `config.zip` do Syncthing-Fork serve para restaurar
ou migrar uma configuração exportada pelo app.

---

## 6. Etapa 5: Calibracao dos Emuladores no Android

> [!NOTE]
> **Configuracao via ADB:** No primeiro provisionamento, o script tenta aplicar o perfil inicial do Dolphin apos o aplicativo criar seus arquivos. Configuracoes existentes sao preservadas, mesmo com `-ForceTemplates`. Selecione as pastas de jogos no Dolphin e conceda acesso pelo seletor do Android.

Para que os emuladores leiam os mesmos arquivos sincronizados pelo Syncthing, confirme os seguintes caminhos no dispositivo Android:

### 6.1 DuckStation (PlayStation 1)
1. Abra o DuckStation no Android.
2. Em **Configuracoes de Diretorio**:
   * Diretorio de BIOS: aponte para `/storage/emulated/0/RetroGames/bios/ps1/`.
   * Diretorio de Jogos: aponte para `/storage/emulated/0/RetroGames/roms/ps1/`.
3. Em **Cartoes de Memoria (Memory Cards)**:
   * Diretorio de Salvamento: `/storage/emulated/0/RetroGames/saves/ps1/`.
   * Tipo do Slot 1: **Cartao separado por titulo (Separate card per title)**. *(Obrigatorio para compatibilidade com o template do PC)*.

### 6.2 Cartões de PlayStation 2 no PCSX2 e NetherSX2

No Windows, abra o PCSX2 portátil, atualize a lista de jogos e feche o emulador.
O lançador usa o serial e o CRC dessa lista para montar o cartão do título.
Use `-NewPs2Card` no primeiro lançamento de um título sem cartão. Se o jogo
já tinha um cartão e o arquivo sumiu, recupere-o do backup ou da outra ponta
antes de lançar.

```powershell
.\retrogame ps2-card
.\retrogame ps2-card --apply
.\retrogame launch -Platform ps2 -RomPath 'data\roms\ps2\jogo.chd' -NewPs2Card
```

O comando `ps2-card` mostra a prévia da migração. Com `--apply`, ele guarda os
INIs alterados em `scratch/`. Cada cartão novo fica em `data/saves/ps2/`.

No NetherSX2, importe a BIOS e adicione `RetroGames/roms/ps2/` à lista de jogos.
Em **Configurações do aplicativo → Memory Cards → Importar Memory Card**,
importe o `.ps2`. Nas propriedades do jogo, atribua esse cartão ao slot 1
e desative o slot 2 se o jogo usa apenas um cartão.
A versão `v2.2n-3668` usa a cópia privada em
`Android/data/xyz.aethersx2.android/files/memcards/`. A pasta
`RetroGames/saves/ps2/` serve de destino intermediário para a transferência.

Para voltar ao PC, saia do jogo no NetherSX2 e obtenha o `.ps2` do título
pela exportação de dados do app ou via `adb pull` da pasta privada indicada
acima. Com os emuladores fechados, faça backup do cartão de destino e atualize
a cópia compartilhada. No caminho inverso, aguarde a transferência para
`RetroGames/saves/ps2/` e atualize a cópia do cartão usada pelo NetherSX2.

### 6.3 RetroArch (SNES / Nintendo 64 / 2D)

O script de provisionamento automatizado já injeta os diretórios de BIOS, saves (`saves/snes/` e override `Mupen64Plus-Next.cfg` apontando para `saves/n64/`) e as playlists de Super Nintendo e Nintendo 64. Devido à segurança da plataforma Android (restrição de namespace do linker nativo sem permissão de root no ADB), os binários de núcleos (.so) precisam ser baixados diretamente pelo processo do RetroArch no primeiro uso:

1. Abra o RetroArch no Android.
2. Vá em **Atualizador Online** (*Online Updater*):
   * Toque em **Atualizar Arquivos de Informações dos Núcleos** (*Update Core Info Files*).
   * Toque em **Baixar Núcleo** (*Core Downloader*) e selecione **Nintendo - SNES / SFC (Snes9x)** e **Nintendo - Nintendo 64 (Mupen64Plus-Next GLES3)**.
3. Concluído o download, vá para as abas de **Super Nintendo** e **Nintendo 64** criadas pelo provisionamento e execute qualquer jogo com 1 clique.
4. *(Opcional / Confirmação)* Em **Configurações** $\rightarrow$ **Diretório**, confirme se:
   * Gravação / Salvar (*Savefile*): aponta para `/storage/emulated/0/RetroGames/saves/snes/` (o override de N64 redireciona automaticamente para `saves/n64/`).
   * Estados Salvos (*Savestate*): mantido fora da pasta `saves/` compartilhada (`/storage/emulated/0/RetroGames/states`).
   * Sistema / BIOS: aponta para `/storage/emulated/0/RetroGames/bios/`.

### 6.4 PPSSPP (PlayStation Portable)
1. Abra o PPSSPP no Android.
2. Va em **Configuracoes** $\rightarrow$ **Sistema** $\rightarrow$ **Pasta do Memory Stick** (*Memory Stick folder*).
3. Selecione a pasta `/storage/emulated/0/RetroGames/saves/psp/` pelo seletor do Android (obrigatorio sob Scoped Storage).
4. Os dados serao lidos e gravados automaticamente na subpasta `PSP/SAVEDATA/`.

### 6.5 Dolphin (GameCube / Wii)
1. Abra o Dolphin.
2. Adicione as pastas de jogos `/storage/emulated/0/RetroGames/roms/gc/` e `/storage/emulated/0/RetroGames/roms/wii/` pelo seletor do Android.
3. Sob o Scoped Storage do Android, os saves de GameCube (`GC/`) e Wii (`Wii/title/`) permanecem no armazenamento privado do Dolphin (`Android/data/org.dolphinemu.dolphinemu/files/`). Utilize a exportacao/importacao de dados do aplicativo ou `adb pull`/`adb push` com o emulador fechado para transferir saves entre o Dolphin Android e `RetroGames/saves/gc/` ou `RetroGames/saves/wii/`.

### 6.6 Flycast (Dreamcast)
1. Abra o Flycast.
2. Caso o acesso direto ao armazenamento (`MANAGE_EXTERNAL_STORAGE`) esteja ativo, `emu.cfg` ja aponta ROMs para `/storage/emulated/0/RetroGames/roms/dc/`, BIOS para `/storage/emulated/0/RetroGames/bios/dc/` (`dc_boot.bin`) e VMUs para `/storage/emulated/0/RetroGames/saves/dc/` (`vmu_save_A1.bin`).
3. Em aparelhos sem acesso direto liberado, adicione as pastas pelo seletor do aplicativo e utilize a importacao/exportacao de VMUs.

---

## 7. Etapa 6: Rotina de Operacao Cross-Save (Sem Perdas e Sem Conflitos)

Para alternar entre jogar no computador e no dispositivo movel de forma segura e transparente, siga sempre este protocolo:

1. **Salve sempre pelo menu do jogo:** Utilize os *save points* e opcoes nativas de gravacao de jogo ou cartao de memoria. **Nunca use savestates** para trocar de aparelho.
2. **Encerre o emulador no aparelho de origem:** Emuladores mantem arquivos abertos em buffers de memoria RAM enquanto estao em execucao. Apenas ao fechar a aplicacao os dados sao descarregados fisicamente para o arquivo de disco.
3. **Confirme a sincronizacao:** Com ambos os aparelhos conectados, aguarde o Syncthing indicar que as pastas estao atualizadas nos dois dispositivos. O tempo varia conforme a rede e o estado do aplicativo.
4. **Abra o emulador no aparelho de destino:** Ao iniciar a sessao no outro aparelho, seu progresso estara perfeitamente atualizado.

O comando `sanitize` preserva saves nativos, arquivos de historico e conjuntos CUE/GDI/BIN. Leia os avisos de colisao e de saves associados antes de alterar nomes. Para imagens ISO, `convert-chd` exige a opcao explicita `--media-type cd` ou `--media-type dvd`; o script PowerShell usa `-MediaType cd` ou `-MediaType dvd`.

Depois de mover a pasta do projeto, execute `bootstrap -SkipWinget` para validar as juncoes de saves. Se uma junção antiga ainda apontar para um diretorio existente, o bootstrap interrompe a operacao para evitar ocultar saves que possam estar nesse local.

---

## 8. Verificacao de Integridade e Resolucao de Problemas

### 8.1 Como Auditar o Estado do Ecossistema
A qualquer momento, voce pode rodar a auditoria integrada para checar se ha arquivos corrompidos, savestates indevidos ou nomes com espacos:

```powershell
# Execucao visual via orquestrador unificado
.\retrogame audit

# Ou diretamente pelo script ou CLI Python
pwsh -NoProfile -File scripts\audit_library.ps1
uv run retrogame-lab audit
```

Se todos os modulos apresentarem `[OK]`, o seu ambiente esta em conformidade total.

### 8.2 Guia de Solucao de Problemas Comuns

| Sintoma | Causa Provavel | Solucao Recomendada |
| :--- | :--- | :--- |
| **Arquivos `.sync-conflict` gerados na pasta de saves** | O jogo foi salvo em ambos os aparelhos quase simultaneamente ou o emulador permaneceu aberto em duas pontas. | Feche o emulador em ambos os aparelhos. Inspecione os dois arquivos gerados, mantenha o com a data/hora mais recente e apague o `.sync-conflict`. Sempre feche o emulador antes de trocar de dispositivo. |
| **O save nao atualiza no Android** | O Syncthing foi suspenso pelo sistema operacional Android (Doze Mode). | Reexecute `.\retrogame android` para reinserir o pacote na whitelist de bateria, ou acesse no Android: *Configuracoes -> Bateria -> Otimizacao de Bateria -> Syncthing -> Nao Otimizar*. |
| **Emulador no Android nao consegue gravar saves** | Falta da permissao `MANAGE_EXTERNAL_STORAGE` (Android 11+). | Reexecute o script de provisionamento ou conceda manualmente via ADB: `adb shell "appops set <pacote> MANAGE_EXTERNAL_STORAGE allow"`. |
| **O auditor reporta erro de savestate em `data/saves/`** | Savestates foram salvos na pasta de saves em vez de `data/states/`. | Mova os arquivos `*.state*` para `data/states/` e confirme que o arquivo `data/saves/.stignore` existe. |
| **Nomes de ROMs nao aparecem ou causam erro no launcher** | Nome do arquivo contem espacos ou aspas/caracteres especiais. | Execute `.\retrogame sanitize --apply` para renomear automaticamente. |
