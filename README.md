# Sentence Miner

> **Mine sentences. Learn any language.**

Aplicação desktop e web **local-first** para mineração de sentenças (*Sentence Mining*), leitura imersiva com áudio neural, controle exato de vocabulário conhecido (*i+1*), prática ativa (Modo Ditado e Tradução Bilíngue com diff LCS) e integração bidirecional com o **Anki Desktop** via **AnkiConnect** + **Extensão de Navegador (Manifest V3)**.

---

## Arquitetura

```text
sentence_miner/
├── app.py                 # API FastAPI (127.0.0.1:8000), SQLite, AnkiConnect e segurança
├── desktop.py             # Orquestrador Windows (pywebview/Edge WebView2, System Tray, backup rotativo)
├── audio_service.py       # Síntese neural edge-tts (áudio composto, read-along WordBoundary, ditado)
├── nlp_service.py         # Lematização leve (NLTK), Reverso Context, Tatoeba, dictionaryapi.dev, Datamuse
├── ingest_service.py      # Extração de artigos (Trafilatura), YouTube, legendas (.srt/.vtt) e livros (.epub/.md)
├── generate_assets.py     # Gerador de ícones oficiais (.svg, .png, .ico) via Pillow
├── static/
│   ├── index.html         # SPA completa (Modo Claro/Escuro, Leitor i+1, Bancada, Ditado, Tradução Bilíngue)
│   ├── logo.svg
│   └── favicon.png
├── extension/             # Extensão Manifest V3 (Chrome / Edge / Brave)
│   ├── manifest.json
│   ├── background.js      # Service Worker (CORS, X-SM-Client, menu de contexto, atalho Alt+Shift+M)
│   ├── content.js         # Popover Shadow DOM, chips de palavras, exemplos Reverso, marcação em lote
│   ├── content.css        # Seleção terracota (#DF7337) e destaque .sm-known-word
│   ├── popup.html
│   └── popup.js
├── assets/
│   └── app.ico
├── installer.iss          # Script Inno Setup para instalador Windows
└── requirements.txt
```

### Persistência Local (Unificada)
Todos os dados do usuário ficam armazenados fora do repositório, em `%APPDATA%\SentenceMiner\`:
- `vocab.db` — Banco SQLite unificado (textos, cards, vocabulário conhecido exato, progresso de leitura, erros do Modo Ditado, sessões de tradução bilíngue).
- `audio_cache/` — Cache de áudios neurais MP3 (limpeza automática de arquivos > 7 dias na inicialização).
- `backups/` — Backups rotativos online do `vocab.db` (até 5 backups mais recentes).

---

## Principais Funcionalidades

- **Ingestão Multi-Fonte + Analisador de Dificuldade (i+1):** Artigos web (URL), transcrições do YouTube (com player sincronizado oculto), legendas `.srt`/`.vtt` (com mídia local opcional) e livros `.epub`/`.md` com progresso persistente. Prévia de compreensão (`%`), tempo estimado e contagem de frases *i+1* antes de importar.
- **Leitor Interativo & Leitura Guiada (Karaokê TTS):** Destaque exato de vocabulário conhecido (sem lematização: conhecer `walk` não marca `walked`; aceitando palavras de 1 letra como `"a"` e `"I"`), seleção por chips na Bancada de Captura (incluindo *phrasal verbs* adjacentes e separáveis), recorte de contexto e modo *Shadowing* com loop de frase.
- **Enriquecimento Linguístico Leve:** IPA, definição EN (`dictionaryapi.dev`), colocações anti-interferência PT → EN + Datamuse, pesquisa direta e exemplos bilíngues do Reverso Context (fallback Tatoeba) e criação de cards em 1 clique.
- **Integração Nativa com AnkiConnect (2 Modelos):**
  - **`Shangrila`**: `Front` (PT) → `Back` (frase EN limpa para `{{type:Back}}`), `description` (IPA, definição, colocações, exemplos) e `Audio` (MP3 neural composto).
  - **`Shangrila Monolingue`**: `Sentence` (lacuna `[...]`), `Definition` (definição EN anti-spoiler), `Word` (`{{type:Word}}`), `Extra` e `Audio`.
  - Os dois modelos são criados automaticamente no primeiro envio, se não existirem.
  - Palavras mineradas ficam "em estudo" e não contam na `%` de compreensão até serem marcadas como conhecidas ou amadurecerem no Anki.
  - Promoção automática de palavras maduras (`ivl ≥ 21d`) e aba de reforço de *Leeches* (`lapses ≥ 3`).
- **Prática Ativa:**
  - **Modo Ditado (Audio Cloze):** Áudio apenas da frase (sem spoiler), velocidade `0.8x` lenta, atalho `Ctrl + Space` e diff palavra por palavra (LCS). Frases erradas ficam salvas e voltam primeiro na fila até serem acertadas.
  - **Tradução Bilíngue & Retradução Ativa:** 3 etapas lado a lado (`EN → PT`, `PT → EN` com original oculto e diff visual LCS com mineração direta nos erros).
- **Extensão de Navegador (MV3):** Captura flutuante em qualquer página (`Alt + Shift + M`), chips de palavra-chave, exemplos do Reverso, `Alt + Clique` para marcar conhecida e marcação em lote.

---

## Pré-requisitos

- **Python 3.10+** (testado em Windows 11 com Python 3.15)
- **Anki Desktop** com o complemento **AnkiConnect** (código `2055492159`, porta padrão `127.0.0.1:8765`)
- **Microsoft Edge WebView2 Runtime** (nativo no Windows 11) para o modo Desktop

---

## Instalação e Execução

### 1. Configurar ambiente virtual
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Executar em Modo Web
```powershell
.\venv\Scripts\uvicorn app:app --host 127.0.0.1 --port 8000
```
Acesse `http://127.0.0.1:8000` no navegador.

### 3. Executar em Modo Desktop (Janela Nativa + Bandeja do Sistema)
```powershell
.\venv\Scripts\python.exe desktop.py
```
Para iniciar minimizado diretamente na bandeja do sistema:
```powershell
.\venv\Scripts\python.exe desktop.py --minimized
```

### 4. Instalar a Extensão de Navegador
1. Abra `edge://extensions` ou `chrome://extensions`.
2. Ative o **Modo do desenvolvedor** (*Developer mode*).
3. Clique em **Carregar sem compactação** (*Load unpacked*) e selecione a pasta `extension/`.

---

## Build do Executável Windows (PyInstaller)

Gere os ícones oficiais (se necessário) e compile o executável `onedir`:

```powershell
.\venv\Scripts\python.exe generate_assets.py

.\venv\Scripts\pyinstaller --noconsole --onedir --name "SentenceMiner" `
  --icon "assets\app.ico" `
  --add-data "static;static" `
  --add-data "extension;extension" `
  --add-data "assets;assets" `
  --collect-all trafilatura `
  --collect-all edge_tts `
  --collect-all webview `
  --collect-all pystray `
  desktop.py
```

O executável será gerado em `dist\SentenceMiner\SentenceMiner.exe`.

---

## Segurança Local

O Sentence Miner foi projetado para operar estritamente em rede local:
- **Binding exclusivo em loopback:** Uvicorn escuta exclusivamente em `127.0.0.1:8000` (nunca `0.0.0.0`).
- **CORS restrito:** Aceita apenas `http://127.0.0.1:8000`, `http://localhost:8000` e extensões Chromium/Edge (`^(chrome-extension|edge-extension)://[a-z]{32}$`).
- **Proteção anti-CSRF:** Todas as rotas mutáveis (`POST`, `PUT`, `PATCH`, `DELETE`) exigem o cabeçalho customizado `X-SM-Client: SentenceMiner`.
- **Isolamento de rotas do SO:** Rotas que interagem com o sistema operacional (`open-folder` e `autostart`) aceitam apenas `Origin: http://127.0.0.1:8000` e validam caminhos estritamente dentro do diretório base da aplicação.
- **Anti-SSRF e Anti-Path Traversal:** URLs externas são validadas com `urllib.parse` + `ipaddress` bloqueando esquemas não-HTTP(S) e endereços privados/loopback/link-local; arquivos servidos em cache são saneados com `os.path.basename()` e contenção de diretório (`is_relative_to`).
- **Prevenção contra XSS:** Todo conteúdo externo (artigos, legendas, definições e exemplos do Reverso) é escapado com `escapeHtml()` antes da inserção de tags de destaque.
